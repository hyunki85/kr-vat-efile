"""영세율 매출, 조기환급, 부동산임대. 자리 위치는 설명서의 누적길이에서 옮긴 값이다."""
import pytest

from krvat import build_filing, check_file
from krvat.issues import KrvatError


@pytest.fixture
def exporter(data):
    """영세율 세금계산서 1,000만(내국신용장), 직접수출 5,000만, 국내 매출 2,000만"""
    data["taxpayer"].update(business_type="도매", business_item="전자제품", industry_code="515050")
    for k in ("premises", "exempt_invoices", "credits", "prepaid"):
        data.pop(k)
    data["purchases"].pop("deemed_input")
    data["sales"] = {
        "tax_invoices": {"electronic": {"partners": 3, "count": 6, "supply": 30_000_000, "tax": 2_000_000}},
        "zero_rated": {
            "tax_invoices": {"supply": 10_000_000}, "other": {"supply": 50_000_000},
            "by_law": {"direct_export": 50_000_000, "local_letter_of_credit": 10_000_000},
            "exports": {"goods": [
                {"declaration_no": "12345-26-123456X", "shipped_on": "2026-08-03", "currency": "USD", "rate": "1400", "foreign": "20000.50", "won": 28_000_700},
                {"declaration_no": "123452612345671", "shipped_on": "2026-11-20", "currency": "USD", "rate": "1420.55", "foreign": "10000", "won": 14_205_500}],
                "other": {"count": 1, "foreign": "5500.25", "won": 7_793_800}},
        }}
    return data


def fields(built, rid):
    return next(r["fields"] for r in built["records"] if r["record"] == rid)


def row(built, start, size=None):
    return next(x for x in built["bytes"].split(b"\r\n") if x.startswith(start) and size in (None, len(x)))


def refused(data):
    with pytest.raises(KrvatError) as e:
        build_filing(data)
    return {i["code"] for i in e.value.issues}


def test_zero_rated_boxes(exporter):
    b = build_filing(exporter)
    assert b["issues"] == [] and check_file(b["bytes"]) == []
    form = row(b, b"17I103200")
    # (1) 과세 세금계산서 2,000만, (5) 영세율 세금계산서 1,000만, (6) 영세율 기타 5,000만, (9) 8,000만과 세액 200만
    assert (form[9:24], form[24:37], form[119:132], form[132:147]) == (b"000000020000000", b"0000002000000", b"0000010000000", b"000000050000000")
    assert (form[290:305], form[305:320], form[964:966], form[1056:1057]) == (b"000000080000000", b"000000002000000", b"20", b"0")
    law = row(b, b"17I104000")
    assert (law[9:24], law[39:54], law[249:264], law[384:399]) == (b"000000050000000", b"000000010000000", b"000000060000000", b"000000060000000")


def test_export_statement_bytes(exporter):
    b = build_filing(exporter)
    a, total, c = row(b, b"A2026124", 180), row(b, b"B2026124", 180), row(b, b"C2026124", 180)
    assert (a[8:18], a[150:166], a[166:174]) == (b"0000000015", b"2026070120261231", b"20270120")
    # 외화 20000.50 + 10000 + 5500.25 = 35500.75, 원화 28,000,700 + 14,205,500 + 7,793,800 = 50,000,000
    assert (total[18:25], total[25:40], total[40:55]) == (b"0000003", b"000000003550075", b"000000050000000")
    assert (total[55:62], total[62:77], total[77:92], total[92:99]) == (b"0000002", b"000000003000050", b"000000042206200", b"0000001")
    assert (c[18:25], c[25:40], c[40:48], c[48:51]) == (b"0000001", b"1234526123456X ", b"20260803", b"USD")
    assert (c[51:60], c[60:75], c[75:90]) == (b"014000000", b"000000002000050", b"000000028000700")


def test_won_far_from_the_rate_gives_a_warning(exporter):
    goods = exporter["sales"]["zero_rated"]["exports"]["goods"]
    goods[1].update(currency="JPY", rate="950.12", foreign="1000000", won=9_501_200)  # 100엔에 950.12원
    assert build_filing(exporter)["issues"] == []
    goods[1]["won"] = 9_600_000
    assert [(i["code"], i["severity"]) for i in build_filing(exporter)["issues"]] == [("EXPORT_AMOUNT", "warning")]


def test_documents_are_numbered_within_each_reason(exporter):
    doc = {"reason_text": "전자무역기반사업자 제출", "name": "구매확인서", "issuer": "예제은행", "issued_on": "2026-09-01", "shipped_on": "2026-09-01", "currency": "USD",
           "rate": "1400", "submitted_foreign": "100.5", "submitted_won": 140_700, "current_foreign": "100.5", "current_won": 140_700}
    exporter["sales"]["zero_rated"]["documents"] = [{"reason": "02", **doc}, {"reason": "01", **doc}, {"reason": "02", **doc}]
    b = build_filing(exporter)
    lines = [x for x in b["bytes"].split(b"\r\n") if x.startswith(b"17I105800")]
    assert [x[9:11] + x[71:77] for x in lines] == [b"02000001", b"01000001", b"02000002"]
    assert (lines[0][156:165], lines[0][165:180], lines[0][180:195]) == (b"014000000", b"000000000010050", b"000000000140700")


@pytest.mark.parametrize("edit,code", [
    (lambda z: z["other"].update(tax=1), "ZERO_RATED_TAX"), (lambda z: z["tax_invoices"].update(tax=1_000_000), "ZERO_RATED_TAX"),
    (lambda z: z["tax_invoices"].update(supply=31_000_000), "ZERO_RATED_EXCEEDS_INVOICES"), (lambda z: z["by_law"].update(diplomats=1), "ZERO_RATED_MISMATCH"),
    (lambda z: z.pop("by_law"), "INPUT_MISSING"), (lambda z: z["exports"]["other"].update(won=7_793_801), "EXPORTS_EXCEED_SALES"),
    (lambda z: z["exports"]["goods"][0].update(rate="1400.12345"), "INPUT_INVALID"), (lambda z: z["exports"]["goods"][0].update(declaration_no="123"), "INPUT_INVALID"),
    (lambda z: z["exports"]["goods"][0].update(shipped_on="2026-02-30"), "DATE")])
def test_bad_zero_rated_input(exporter, edit, code):
    edit(exporter["sales"]["zero_rated"])
    assert code in refused(exporter)


@pytest.mark.parametrize("prefix,start,new,code", [
    (b"17I104000", 384, b"000000060000001", "ATTACHMENT_SUM"), (b"B2026124", 77, b"000000042206201", "ATTACHMENT_SUM"),
    (b"17I103200", 964, b"30", "REFUND_CODE"), (b"17I103200", 1056, b"1", "REFUND_CODE")])
def test_check_finds_damaged_zero_rated_forms(exporter, prefix, start, new, code):
    raw = b"\r\n".join(x[:start] + new + x[start + len(new):] if x.startswith(prefix) else x for x in build_filing(exporter)["bytes"].split(b"\r\n"))
    assert code in {i["code"] for i in check_file(raw)}


# ── 조기환급 ────────────────────────────────────────────

@pytest.mark.parametrize("half,stage,month,codes,start,end,card,months", [
    (2, "preliminary", 1, b"03C15", b"20260701", b"20260731", b"1", b"1"), (2, "preliminary", 2, b"03C16", b"20260701", b"20260831", b"2", b"2"),
    (2, "final", 1, b"01C05", b"20261001", b"20261031", b"4", b"1"), (1, "final", 2, b"01C06", b"20260401", b"20260531", b"5", b"2"),
    (1, "preliminary", 2, b"03C16", b"20260101", b"20260228", b"2", b"2")])
def test_monthly_early_refund(exporter, half, stage, month, codes, start, end, card, months):
    exporter["period"] = {"year": 2026, "half": half, "stage": stage, "early_refund_month": month}
    exporter["written_on"] = "2027-01-20"
    b = build_filing(exporter)
    head = row(b, b"11I103200")
    assert (head[24:26] + head[34:37], head[26:28], head[429:437], head[437:445]) == (codes, b"01", start, end)
    assert row(b, b"HL")[7:8] == card and b["issues"] == []
    assert row(b, b"C", 180)[1:8] == end[:6] + months


def test_equipment_refund_and_giving_up_early_refund(exporter):
    exporter["sales"] = {"other": {"supply": 1_000_000, "tax": 100_000}}
    assert row(build_filing(exporter), b"17I103200")[964:966] == b"30"
    exporter["decline_early_refund"] = True
    form = row(build_filing(exporter), b"17I103200")
    assert (form[964:966], form[1056:1057]) == (b"10", b"1")


def test_monthly_early_refund_needs_a_reason(exporter):
    exporter["period"]["early_refund_month"] = 1
    exporter["sales"] = {"other": {"supply": 1_000_000, "tax": 100_000}}
    exporter["purchases"].pop("fixed_assets")
    assert "EARLY_REFUND_NOT_ALLOWED" in refused(exporter)


# ── 부동산임대공급가액명세서 ────────────────────────────

@pytest.fixture
def landlord(data):
    """보증금 1억(6개월), 2층은 9월 말에 나감(보증금 5,000만, 92일)"""
    data["taxpayer"].update(business_type="부동산업", business_item="비주거용 건물 임대업", industry_code="701201")
    for k in ("premises", "exempt_invoices", "credits", "prepaid", "purchases"):
        data.pop(k)
    data["sales"] = {"tax_invoices": {"electronic": {"partners": 2, "count": 9, "supply": 15_000_000, "tax": 1_500_000}},
                     "other": {"supply": 1_953_424, "tax": 195_342}}
    data["rentals"] = {"address": "서울특별시 중구 예제로 1", "units": [
        {"floor": "B1,1", "area_m2": "100", "tenant": "예제카페", "tenant_no": "000-00-00029", "deposit": 100_000_000, "monthly_rent": 2_000_000, "rent": 12_000_000},
        {"floor": "2", "unit": "201", "area_m2": "85.5", "tenant": "홍길동", "tenant_no": "000000-0000000", "moved_out": "2026-09-30", "deposit": 50_000_000,
         "monthly_rent": 1_000_000, "rent": 3_000_000}]}
    return data


def test_rental_statement(landlord):
    # 1억 × 3.1% × 184/365 = 1,562,739.7 / 5,000만 × 3.1% × 92/365 = 390,684.9
    b = build_filing(landlord)
    assert b["issues"] == [] and check_file(b["bytes"]) == []
    cover, units = row(b, b"17I103600"), [x for x in b["bytes"].split(b"\r\n") if x.startswith(b"18I103600")]
    assert cover[9:15] == b"000001" and (cover[85:100], cover[130:145], cover[145:160]) == (b"000000150000000", b"000000001953423", b"000000015000000")
    assert (cover[115:130], cover[160:170], cover[170:176], cover[176:180]) == (b"000000016953423", b"0000000015", b"000002", b"0000")
    assert [(u[21:31], u[71:81], u[179:192], u[166:179]) for u in units] == [
        (b"B1,1      ", b"0000000100", b"0000001562739", b"0000013562739"), (b"2         ", b"0000085.50", b"0000000390684", b"0000003390684")]
    assert units[1][111:140] == b"0000000000000" + b" " * 8 + b"20260930"


@pytest.mark.parametrize("edit,code", [
    (lambda d: d.pop("rentals"), "RENTALS_REQUIRED"), (lambda d: d["sales"]["other"].update(supply=1_953_422), "DEEMED_RENT_MISSING"),
    (lambda d: d["period"].update(year=2027), "RULE_EXPIRED"), (lambda d: d["rentals"]["units"][1].update(moved_out="2027-01-02"), "RENTAL_PERIOD"),
    (lambda d: d["rentals"]["units"][0].update(tenant_no="000-00-00028"), "BRN_INVALID"),
    (lambda d: d["rentals"]["units"][0].update(changed_on="2026-09-01"), "INPUT_MISSING")])
def test_bad_rental_input(landlord, edit, code):
    edit(landlord)
    assert code in refused(landlord)
