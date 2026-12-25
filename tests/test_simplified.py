"""기대값은 손으로 계산했고, 칸 위치는 설명서 1746줄(간이과세자 신고서 레코드)의 누적길이에서 옮겼다."""
import copy
import json
from pathlib import Path

import pytest

from krvat import check_file
from krvat.issues import KrvatError
from krvat.simplified import SIMPLIFIED_SCHEMA, build_simplified, months

EXAMPLE = json.loads((Path(__file__).parent.parent / "examples/simplified.json").read_text(encoding="utf8"))


@pytest.fixture
def data():
    return copy.deepcopy(EXAMPLE)


def fields(built, rid):
    return next(r["fields"] for r in built["records"] if r["record"] == rid)


def rows(built, rid, key, value):
    return {r["fields"][key]: r["fields"][value] for r in built["records"] if r["record"] == rid}


def codes(issues):
    return {i["code"] for i in issues}


def refused(data):
    with pytest.raises(KrvatError) as e:
        build_simplified(data)
    return codes(e.value.issues)


def small(data):
    """연 매출 4,700만원: 납부의무 면제"""
    data["sales"]["by_industry"][0] |= {"other_gross": 0, "card_cash_gross": 47_000_000}
    data["sales"]["card_cash"]["gross"] = {"card": 47_000_000}
    data["credits"]["card_sales"] = 611_000
    return data


def test_example_checked_by_hand(data):
    """96,000,000×15%×10%=1,440,000. 매입 15,400,000+660,000+3,300,000+220,000=19,580,000 의 0.5%=97,900.
    1,440,000-97,900-728,000=614,100 이라 전자신고 5,000 전액 → 공제 830,900, 낼 세금 609,100-500,000=109,100"""
    b = build_simplified(data)
    assert b["summary"] == {"과세표준": 96_000_000, "매출세액": 1_440_000, "공제세액": 830_900, "예정고지세액": 500_000,
                            "차감납부할세액": 109_100, "납부의무면제": False, "실차감납부할세액": 109_100}
    assert b["issues"] == [] and check_file(b["bytes"]) == []
    assert rows(b, "VAT.15", "수입금액종류구분코드", "수입금액") == {"01": 96_000_000, "04": 728_000, "07": 5_000}
    assert rows(b, "VAT.14", "공제감면코드", "공제감면세액") == {"310": 5_000, "421": 728_000}


def test_bytes_at_positions_from_the_manual(data):
    b = build_simplified(data)
    lines = b["bytes"].split(b"\r\n")
    head, form = lines[0], lines[1]
    assert b["filename"] == "0000000015" + "20270120" + ".102"
    assert (len(head), head[:9], head[22:28], head[28:34], head[34:37]) == (600, b"12I106000", b"410101", b"202601", b"C03")
    assert head[429:445] == b"2026010120261231"
    assert (len(form), form[:9]) == (1000, b"17I106000")
    assert form[174:204] == b"000000096000000" + b"000000001440000"         # (13) 금액, (가)
    assert form[256:271] == b"000000000830900"                                # (나)
    assert form[297:312] == b"000000000500000"                                # (라)
    assert form[325:340] == b"000000000109100" == form[457:472]               # (29), 실차감납부할세액
    assert form[481:514] == b"39" + b"0000096000000" + b"01500" + b"0000001440000"
    assert form[540:566] == b"0000056000000" + b"0000040000000"               # (40), (41)
    assert form[566:568] == b"  " and form[581:586] == b"00000"             # 쓰지 않는 업종은 코드 빈칸
    assert form[919:945] == b"0000019580000" + b"0000000097900"               # (15)
    assert form[403:404] == b"N" and form[472:473] == b"0" and form[971:972] == b"N"


def test_attachments_use_the_yearly_form(data):
    b = build_simplified(data)
    assert [r["record"] for r in b["records"]] == [
        "HEAD", "I106000.17", "VAT.15", "VAT.15", "VAT.15", "VAT.14", "VAT.14", "I104400.14", "I103400.17",
        "CARD.HL", "CARD.DL", "CARD.DL", "CARD.TL", "TI.7", "TI.2", "TI.4", "TI.6"]
    lines = b["bytes"].split(b"\r\n")
    assert next(x for x in lines if x[:2] == b"HL")[2:8] == b"202616"         # 귀속년도, 반기구분은 늘 1, 확정 6
    assert next(x for x in lines if x[:1] == b"7")[143:155] == b"260101261231"
    assert next(x for x in lines if x[:9] == b"14I104400")[81:83] == b"12"
    assert all(x[2:9] == b"I106000" for x in lines[2:7])


def test_no_tax_below_the_threshold(data):
    """47,000,000×1.5%=705,000 < 공제 611,000+97,900=708,900 이라 공제는 705,000 까지. 면제라 전자신고 공제는 0, 예정고지는 환급"""
    b = build_simplified(small(data))
    s = b["summary"]
    assert (s["매출세액"], s["공제세액"], s["납부의무면제"], s["실차감납부할세액"]) == (705_000, 705_000, True, -500_000)
    assert "310" not in rows(b, "VAT.14", "공제감면코드", "공제감면세액") and b["issues"] == []


def test_exempt_taxpayer_keeps_the_form_total_but_pays_nothing(data):
    """공제가 적으면 (29)에는 계산대로 남고 실제 낼 세금만 0: 705,000-97,900=607,100"""
    small(data)
    data["credits"], data["prepaid"] = {"efiling": True}, {}
    b = build_simplified(data)
    f = fields(b, "I106000.17")
    assert (f["차감납부할세액(환급받을세액)"], f["실차감납부할세액"], b["issues"]) == (607_100, 0, [])


@pytest.mark.parametrize("sales,exempt", [(47_999_999, True), (48_000_000, False)])
def test_threshold_edge(data, sales, exempt):
    small(data)["sales"]["by_industry"][0]["other_gross"] = sales - 47_000_000
    assert build_simplified(data)["summary"]["납부의무면제"] is exempt


def test_new_business_is_annualized(data):
    """7월 15일 개업이면 6개월: 24,000,000 이 연 48,000,000 이라 면제가 아니다"""
    data["period"]["start"] = "2026-07-15"
    data["sales"] = {"by_industry": [{"business_type": "음식", "business_item": "분식", "industry_code": "552101", "value_added_rate": 15,
                                      "other_gross": 24_000_000}]}
    data["credits"], data["prepaid"] = {}, {}
    b = build_simplified(data)
    assert b["summary"]["납부의무면제"] is False and fields(b, "HEAD")["과세기간시작일자"] == "20260715"
    data["sales"]["by_industry"][0]["other_gross"] -= 1
    assert build_simplified(data)["summary"]["납부의무면제"] is True


@pytest.mark.parametrize("start,end,n", [("20170101", "20170315", 3), ("20170101", "20170115", 1), ("20260101", "20261231", 12), ("20260331", "20261231", 10)])
def test_months_from_the_manual(start, end, n):
    assert months(start, end) == n


def test_efiling_credit_is_cut_to_the_tax_left(data):
    """1,440,000-97,900-1,340,000=2,100 이라 전자신고 공제는 2,100"""
    data["credits"]["card_sales"] = 1_340_000
    b = build_simplified(data)
    assert rows(b, "VAT.14", "공제감면코드", "공제감면세액")["310"] == 2_100
    assert (b["summary"]["공제세액"], b["summary"]["실차감납부할세액"], b["issues"]) == (1_440_000, -500_000, [])


def test_credits_never_exceed_the_tax(data):
    data["credits"]["card_sales"], data["prepaid"] = 1_400_000, {}
    b = build_simplified(data)
    assert (b["summary"]["공제세액"], b["summary"]["차감납부할세액"], b["summary"]["실차감납부할세액"], b["issues"]) == (1_440_000, 0, 0, [])


def test_two_industries_and_asset_sale(data):
    """음식 90,000,000×1.5%=1,350,000, 서비스 6,000,000×3%=180,000. 차량 매각 1,000,000 은 수입금액 제외"""
    data["sales"]["by_industry"][0]["other_gross"] = 34_000_000
    data["sales"]["by_industry"].append({"business_type": "서비스", "business_item": "수리", "industry_code": "922101", "value_added_rate": 30,
                                         "other_gross": 6_000_000, "excluded_from_income": 1_000_000})
    b = build_simplified(data)
    f = fields(b, "I106000.17")
    assert (f["과표과세세액-5"], f["과표과세세액-8"], f["과표과세부가가치율코드-8"], f["산출세액"]) == (1_350_000, 180_000, "42", 1_530_000)
    assert [(r["fields"]["업종코드"], r["fields"]["수입금액"]) for r in b["records"] if r["record"] == "VAT.15"][:3] == [
        ("552101", 90_000_000), ("922101", 5_000_000), ("552101", 1_000_000)]
    assert (f["과세수입금액합계"], f["기타수입금액합계"], b["issues"]) == (96_000_000, 1_000_000, [])


def test_sales_invoices(data):
    """하반기에만 세금계산서를 발급한 간이과세자. 5,000,000+500,000 이 (38)란에 공급대가로 들어간다"""
    data["period"]["preliminary_filed"] = False
    data["sales"]["tax_invoices"] = {"electronic": {"partners": 1, "count": 2, "supply": 5_000_000, "tax": 500_000}}
    data["sales"]["by_industry"][0] |= {"tax_invoices_gross": 5_500_000, "other_gross": 34_500_000}
    b = build_simplified(data)
    assert b["bytes"].split(b"\r\n")[1][514:527] == b"0000005500000"
    assert "TI.5" in {r["record"] for r in b["records"]} and check_file(b["bytes"]) == []


def test_non_deductible_purchases(data):
    """(19,580,000-660,000)×0.5%=94,600"""
    data["purchases"]["non_deductible"] = {"supply": 600_000, "tax": 60_000}
    b = build_simplified(data)
    assert fields(b, "I106000.17")["매입세금계산서등공제세액_21.7.1.이후"] == 94_600
    assert [(i["code"], i["severity"]) for i in b["issues"]] == [("PURCHASES_NOT_CREDITED", "warning")]


def test_no_activity(data):
    for k in ("sales", "purchases", "prepaid"):
        data.pop(k)
    data["credits"] = {"efiling": True}
    b = build_simplified(data)
    assert [r["record"] for r in b["records"]] == ["HEAD", "I106000.17", "VAT.15", "I104400.14"]
    assert b["issues"] == [] and b["bytes"].split(b"\r\n")[1][481:514] == b"  " + b"0" * 31


@pytest.mark.parametrize("edit,code", [
    (lambda d: d.pop("premises"), "PREMISES_REQUIRED"),
    (lambda d: d["sales"]["card_cash"]["gross"].update(card=1), "SALES_MISMATCH"),
    (lambda d: d["sales"]["by_industry"][0].update(tax_invoices_gross=1), "SALES_MISMATCH"),
    (lambda d: d["sales"]["by_industry"][0].update(industry_code="552102"), "MAIN_INDUSTRY_MISSING"),
    (lambda d: d["sales"]["by_industry"][0].update(value_added_rate=10), "INPUT_INVALID"),
    (lambda d: d["taxpayer"].update(entity="corporation"), "INPUT_INVALID"),
    (lambda d: d["period"].update(start="2025-07-01"), "INPUT_INVALID"),
    (lambda d: d["period"].update(preliminary_filed=True), "UNSUPPORTED"),
    (lambda d: d["sales"].update(tax_invoices={"electronic": {"partners": 1, "count": 1, "supply": 10, "tax": 1}}), "INPUT_MISSING"),
    (lambda d: d["sales"].update(tax_invoices={"electronic": {"partners": 1, "count": 1, "supply": 10, "tax": 0}}), "UNSUPPORTED"),
    (lambda d: d["purchases"].update(non_deductible={"supply": 99_000_000, "tax": 0}), "NON_DEDUCTIBLE_EXCEEDS"),
    (lambda d: d["sales"].update(card_cash={"gross": {}}, by_industry=[{**d["sales"]["by_industry"][0], "card_cash_gross": 0}]), "CREDIT_NOT_ALLOWED"),
    (lambda d: d["purchases"]["tax_invoices"]["paper"][0].update(business_no="111-11-11111"), "BRN_INVALID"),
    (lambda d: d["purchases"].update(deemed_input={}), "INPUT_UNKNOWN"),
    (lambda d: d.pop("taxpayer_type"), "INPUT_MISSING"),
])
def test_bad_input_is_refused_with_a_code(data, edit, code):
    edit(data)
    assert code in refused(data)


def patch(raw, line, start, new):
    lines = raw.split(b"\r\n")
    lines[line] = lines[line][:start] + new + lines[line][start + len(new):]
    return b"\r\n".join(lines)


def drop(raw, prefix):
    return b"\r\n".join(x for x in raw.split(b"\r\n") if not x.startswith(prefix))


@pytest.mark.parametrize("damage,code,severity", [
    (lambda b: patch(b, 1, 457, b"000000000109101"), "FORM_SUM", "error"),
    (lambda b: patch(b, 1, 325, b"000000000609100"), "FORM_SUM", "error"),
    (lambda b: patch(b, 1, 501, b"0000001440001"), "FORM_SUM", "warning"),
    (lambda b: patch(b, 1, 496, b"01000"), "RATE_CODE", "error"),
    (lambda b: patch(b, 1, 481, b"40"), "RATE_CODE", "error"),
    (lambda b: patch(b, 1, 353, b"0000000000100"), "INCOME_MISMATCH", "error"),
    (lambda b: patch(b, 0, 0, b"11I103200"), "HEAD_MISMATCH", "error"),
    (lambda b: patch(b, 1, 404, b"004"), "REFUND_ACCOUNT", "error"),
    (lambda b: patch(b, 5, 9, b"230"), "CREDIT_NOT_ALLOWED", "error"),
    (lambda b: drop(b, b"14I106000310"), "FORM_SUM", "error"),
    (lambda b: drop(drop(drop(b, b"HL"), b"DL"), b"TL"), "ATTACHMENT_SUM", "error"),
    (lambda b: drop(b, b"17I103400"), "ATTACHMENT_MISSING", "warning"),
    (lambda b: drop(b, b"14I104400"), "PREMISES_REQUIRED", "error"),
    (lambda b: b.replace(b"552101 ", b"521991 "), "PREMISES_REQUIRED", None),
    (lambda b: b.replace(b"552101 ", b"551001 "), "RATE_GROUP", "warning"),
    (lambda b: b.replace(b"552101 ", b"701201 "), "ATTACHMENT_MISSING", "warning"),
])
def test_damage_is_found(data, damage, code, severity):
    found = {(i["code"], i["severity"]) for i in check_file(damage(build_simplified(data)["bytes"]))}
    assert ((code, severity) in found) if severity else (code not in {c for c, _ in found})


def test_schema_shares_names_with_the_general_input():
    from krvat.inputs import INPUT_SCHEMA
    for k in ("taxpayer", "premises", "refund_account", "exempt_sales"):
        assert SIMPLIFIED_SCHEMA["properties"][k] is INPUT_SCHEMA["properties"][k]


def test_restaurant_with_no_sales_needs_no_premises_form(data):
    """설명서 2427줄: 사업장현황명세서는 매출이 있는 경우에 낸다."""
    data["sales"] = {"by_industry": [{k: v for k, v in data["sales"]["by_industry"][0].items() if not k.endswith("_gross") and k != "excluded_from_income"}]}
    data.pop("premises", None)
    try:
        issues = build_simplified(data)["issues"]
    except KrvatError as e:
        issues = e.issues
    assert not [i for i in issues if "premises" in str(i.get("path")) or i.get("record") == "I104400.14"], issues
