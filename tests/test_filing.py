import pytest

from krvat import build_filing, check_file
from krvat.checks import brn_ok
from krvat.issues import KrvatError


def fields(built, rid):
    return next(r["fields"] for r in built["records"] if r["record"] == rid)


def codes(exc):
    return {i["code"] for i in exc.value.issues}


def test_restaurant_numbers_checked_by_hand(built):
    assert built["summary"] == {"과세표준": 155_000_000, "매출세액": 15_500_000, "매입세액": 7_360_000, "납부(환급)세액": 8_140_000,
                                "공제세액": 2_150_000, "예정고지·미환급": 1_500_000, "차감납부할세액": 4_490_000}
    assert built["issues"] == []


def test_file_bytes_at_positions_from_the_manual(built):
    lines = built["bytes"].split(b"\r\n")
    head, form = lines[0], lines[1]
    assert built["filename"] == head[9:19].decode() + "20270120.101"
    assert (head[:9], head[22:24], head[24:28], head[28:34], head[34:37]) == (b"11I103200", b"41", b"0101", b"202602", b"C07")
    assert (head[422:429], head[429:437], head[437:445], head[468:472]) == (b"552101 ", b"20260701", b"20261231", b"9000")
    assert (form[:9], form[63:78], form[290:305], form[863:878]) == (b"17I103200", b"000000150000000", b"000000155000000", b"000000004490000")
    assert lines[-1] == b"" and check_file(built["bytes"]) == []


def test_record_order(built):
    order = [r["record"] for r in built["records"]]
    assert order[:3] == ["HEAD", "I103200.17", "VAT.15"]
    assert [r for r in order if r.startswith("TI.")] == ["TI.7", "TI.5", "TI.2", "TI.4", "TI.6"]
    assert [r for r in order if r.startswith("INV.")] == ["INV.A", "INV.B", "INV.C18", "INV.E18"]


@pytest.mark.parametrize("base,code,limit,up", [(100_000_000, "6", 75_000_000, 9), (200_000_000, "5", 140_000_000, 9), (200_000_001, "4", 120_000_000, 8)])
def test_deemed_input_limit_for_restaurants(data, base, code, limit, up):
    data["sales"], data["credits"] = {"other": {"supply": base, "tax": base // 10}}, {}  # 의제매입 과세표준은 신고서의 과세표준을 넘을 수 없다
    d = data["purchases"]["deemed_input"]
    d["rate"] = f"{up}/{100 + up}"
    d["sales_base"], d["by_invoice"]["amount"] = {"preliminary": 0, "final": base}, 218_000_000
    data["exempt_invoices"]["purchases"]["electronic"]["amount"] = 218_000_000
    f = fields(build_filing(data), "I102300.17")
    assert (f["대상액한도계산_한도율"], f["대상액한도계산_한도액"], f["공제대상금액"]) == (code, limit, limit)
    assert f["공제(납부)할세액"] == limit * up // (100 + up)


def test_refund_uses_refund_code_and_account(data):
    data["sales"] = {"other": {"supply": 1_000_000, "tax": 100_000}}
    data["credits"], data["prepaid"], data["purchases"].pop("deemed_input") and None, data["purchases"].pop("fixed_assets")
    data["credits"], data["prepaid"] = {}, {}
    data["refund_account"] = {"bank_code": "004", "account_no": "123456-01-000000"}
    f = fields(build_filing(data), "I103200.17")
    assert f["차감납부할세액"] < 0 and (f["환급구분코드"], f["은행코드(국세환급금)"], f["계좌번호(국세환급금)"]) == ("10", "004", "12345601000000")


def test_negative_paper_invoice_uses_multikey(data):
    data["purchases"]["tax_invoices"]["paper"][0] |= {"supply": -500_000, "tax": -50_000}
    b = build_filing(data)
    assert b"0000000050000}000000005000}" in next(x for x in b["bytes"].split(b"\r\n") if x[:1] == b"2" and len(x) == 170)
    assert check_file(b["bytes"]) == []


def test_e_invoice_credit_adds_to_other_credits(data):
    data["credits"]["e_invoice"] = {"count": 7, "credit": 1400, "limit": 1_000_000, "small_business": True}
    b = build_filing(data)
    f = fields(b, "I103200.17")
    assert (f["그밖의경감공제세액"], b["summary"]["차감납부할세액"], b["issues"]) == (6_400, 4_488_600, [])
    assert fields(b, "I103100.17")["해당공제세액"] == 1_400


def test_long_address_fits_the_narrow_invoice_cover(data):
    data["taxpayer"]["business_address"] = "서울특별시 중구 예제로 100, 예제빌딩 10층 1001호 (예제동)"
    b = build_filing(data)
    assert fields(b, "HEAD")["사업장소재지"] == data["taxpayer"]["business_address"]
    cover = fields(b, "TI.7")["보고자사업장소재지"]
    assert data["taxpayer"]["business_address"].startswith(cover) and 40 < len(cover.encode("euc-kr")) <= 45


def test_no_activity(data):
    for k in ("sales", "purchases", "exempt_invoices", "credits", "prepaid"):
        data.pop(k)
    b = build_filing(data)
    assert [r["record"] for r in b["records"]] == ["HEAD", "I103200.17", "VAT.15", "I104400.14"] and b["issues"] == []


@pytest.mark.parametrize("edit,code", [
    (lambda d: d.pop("premises"), "PREMISES_REQUIRED"),
    (lambda d: d["sales"]["card_cash"].update(tax=1), "CARD_SALES_MISMATCH"),
    (lambda d: d["sales"].update(by_industry=[{"business_type": "음식", "business_item": "한식", "industry_code": "552101", "amount": 1}]), "INCOME_MISMATCH"),
    (lambda d: d["purchases"]["tax_invoices"]["paper"][0].update(business_no="111-11-11111"), "BRN_INVALID"),
    (lambda d: d["purchases"]["fixed_assets"]["machinery"].update(supply=99_000_000), "ASSET_EXCEEDS_PURCHASES"),
    (lambda d: d["period"].update(stage="preliminary"), "CREDIT_NOT_ALLOWED"),
    (lambda d: d["purchases"]["deemed_input"].pop("sales_base"), "INPUT_MISSING"),
    (lambda d: d["period"].update(year=2028), "RULE_EXPIRED"),
    (lambda d: d["taxpayer"].update(trade_name="뷁식당"), "TEXT_CHARSET"),
    (lambda d: d["sales"]["other"].update(supply="2,000,000"), "INPUT_INVALID"),
    (lambda d: d["sales"].update(cash=1), "INPUT_UNKNOWN"),
    (lambda d: d.pop("taxpayer"), "INPUT_MISSING"),
])
def test_bad_input_is_refused_with_a_code(data, edit, code):
    edit(data)
    with pytest.raises(KrvatError) as e:
        build_filing(data)
    assert code in codes(e)
    assert all(i["message"] and i["severity"] for i in e.value.issues)


def test_many_errors_are_reported_together(data):
    data.pop("premises")
    data["sales"]["card_cash"]["tax"] = 1
    with pytest.raises(KrvatError) as e:
        build_filing(data)
    assert {"PREMISES_REQUIRED", "CARD_SALES_MISMATCH"} <= codes(e)


def test_brn_checksum():
    assert brn_ok("1248100998") and not brn_ok("1248100999") and not brn_ok("12481")
