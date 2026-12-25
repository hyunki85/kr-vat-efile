"""기한후신고와 가산세. 금액은 모두 법 조문의 율로 손으로 계산한 값이다."""
import copy
import json
from datetime import date
from pathlib import Path

import pytest

from krvat import build_filing, check_file
from krvat.issues import KrvatError
from krvat.penalties import late_payment, month_limit, no_filing, relief_percent

LATE = json.loads((Path(__file__).parent.parent / "examples/late.json").read_text(encoding="utf8"))


@pytest.fixture
def late():
    return copy.deepcopy(LATE)


def line(built, start):
    return [x for x in built["bytes"].split(b"\r\n") if x.startswith(start)]


def refused(data):
    with pytest.raises(KrvatError) as e:
        build_filing(data)
    return {i["code"] for i in e.value.issues}


def test_late_example_checked_by_hand(late):
    # 매출세액 500만 - 매입세액 290만 - 카드공제 28.6만 - 예정고지 30만 = 1,514,000
    # 무신고 1,514,000 × 20% × 50% = 151,400 / 납부지연 7.28~8.19 의 23일 × 0.022% = 7,660.84
    b = build_filing(late)
    assert b["issues"] == [] and check_file(b["bytes"]) == []
    assert b["summary"]["가산세"] == {"무신고(일반)(A2110)": 151_400, "납부지연(A9100)": 7_660}
    assert b["summary"]["차감납부할세액"] == 1_514_000 + 151_400 + 7_660


def test_late_bytes_at_positions_from_the_manual(late):
    b = build_filing(late)
    head, form = line(b, b"11I103200")[0], line(b, b"17I103200")[0]
    assert b["filename"] == "000000001520260820.103"
    assert (head[24:26], head[26:28], head[28:34], head[34:37]) == (b"01", b"03", b"202601", b"C07")
    assert (form[850:863], form[863:878], form[964:966], form[1039:1040]) == (b"0000000159060", b"000000001673060", b"ZZ", b"Y")
    rows = line(b, b"13I103200")
    assert [(r[9:19], r[19:31], r[31:46], r[46:61]) for r in rows] == [
        (b"A2110     ", b"000000000001", b"000000001514000", b"000000000151400"), (b"A9100     ", b"000000000001", b"000000001514000", b"000000000007660")]
    order = [r["record"] for r in b["records"]]
    assert order[:6] == ["HEAD", "I103200.17", "VAT.15", "VAT.15", "VAT.14", "VAT.14"] and order[6:8] == ["VAT.13", "VAT.13"]


def test_regular_filing_stays_regular(built):
    head, form = built["bytes"].split(b"\r\n")[:2]
    assert (head[24:28], form[1039:1040], form[850:863]) == (b"0101", b"N", b"0" * 13) and built["filename"].endswith(".101")


@pytest.mark.parametrize("due,months,limit", [
    (date(2026, 7, 27), 1, date(2026, 8, 27)), (date(2026, 4, 30), 1, date(2026, 5, 31)),  # 5월 1일부터 한 달은 5월 31일까지
    (date(2027, 1, 30), 1, date(2027, 2, 28)), (date(2026, 7, 27), 6, date(2027, 1, 27)), (date(2026, 11, 30), 1, date(2026, 12, 31))])
def test_month_limits_follow_the_civil_code(due, months, limit):
    assert month_limit(due, months) == limit


@pytest.mark.parametrize("filed,percent", [(date(2026, 7, 28), 50), (date(2026, 8, 27), 50), (date(2026, 9, 15), 30), (date(2026, 10, 27), 30),
                                           (date(2026, 12, 1), 20), (date(2027, 1, 27), 20), (date(2027, 3, 1), 0)])
def test_relief_steps(filed, percent):
    assert relief_percent(date(2026, 7, 27), filed) == percent


@pytest.mark.parametrize("due,filed,code", [
    (date(2026, 7, 27), date(2026, 8, 28), "RELIEF_AMBIGUOUS"),  # 8월 27일이 쉬는 날이었는지 모른다
    (date(2027, 1, 25), date(2027, 1, 29), "RULE_EXPIRED")])     # 2027년부터 1주일 안은 75%
def test_relief_is_asked_when_dates_cannot_tell(due, filed, code):
    with pytest.raises(KrvatError) as e:
        relief_percent(due, filed)
    assert e.value.issues[0]["code"] == code


def test_preliminary_return_filed_before_the_final_deadline_keeps_half():
    assert relief_percent(date(2026, 4, 27), date(2026, 7, 10), date(2026, 7, 25)) == 50
    assert relief_percent(date(2026, 4, 27), date(2026, 9, 1), date(2026, 7, 25)) == 20


def test_no_filing_and_late_payment_amounts():
    assert no_filing(1_000_001, 0, 30) == [{"code": "A2110", "base": 1_000_001, "amount": 140_000}]
    assert no_filing(1_000_000, 0, 0, fraudulent=True) == [{"code": "A2210", "base": 1_000_000, "amount": 400_000}]
    assert no_filing(-5, 10_000_000, 50) == [{"code": "A4200", "base": 10_000_000, "amount": 25_000}]
    assert late_payment(10_000_000, date(2026, 7, 27), date(2026, 8, 6)) == [{"code": "A9100", "base": 10_000_000, "amount": 19_800}]  # 9일
    assert late_payment(10_000_000, date(2026, 7, 27), date(2026, 7, 28)) == []
    for due, paid in ((date(2026, 4, 27), date(2026, 6, 30)), (date(2027, 1, 25), date(2027, 2, 1))):
        with pytest.raises(KrvatError) as e:
            late_payment(1, due, paid)
        assert e.value.issues[0]["code"] == "RULE_EXPIRED"


def test_late_filing_in_2027_with_own_late_payment_amount(late):
    late["period"]["half"], late["written_on"] = 2, "2027-02-10"
    late["penalties"] = {"items": [{"code": "A9100", "base": 1_514_000, "amount": 5_329}],
                         "late_filing": {"due_date": "2027-01-25", "filed_on": "2027-02-10"}}
    b = build_filing(late)
    assert b["issues"] == [] and b["summary"]["가산세"] == {"납부지연(A9100)": 5_329, "무신고(일반)(A2110)": 151_400}


def test_invoice_penalties_on_a_regular_final_return(data):
    data["penalties"] = {"items": [{"code": "B3100", "base": 1_000_000, "amount": 10_000}, {"code": "B4300", "base": 2_000_000, "amount": 6_000}]}
    b = build_filing(data)
    assert b["issues"] == [] and b["summary"]["차감납부할세액"] == 4_490_000 + 16_000
    assert [r[9:14] for r in line(b, b"13I103200")] == [b"B3100", b"B4300"]


def test_refund_return_still_pays_the_zero_rate_penalty(late):
    late["sales"] = {"zero_rated": {"other": {"supply": 40_000_000}, "by_law": {"direct_export": 40_000_000}}}
    late["credits"], late["prepaid"] = {}, {}
    b = build_filing(late)  # 4,000만 × 0.5% × 50% = 100,000, 환급 290만
    assert b["summary"]["가산세"] == {"영세율 과세표준신고 불성실(A4200)": 100_000} and b["summary"]["차감납부할세액"] == -2_800_000
    assert line(b, b"17I103200")[0][964:966] == b"20"


def test_paper_invoices_filed_late_give_a_warning(late):
    late["sales"]["tax_invoices"]["paper"] = [{"business_no": "000-00-00029", "count": 1, "supply": 1_000_000, "tax": 100_000}]
    assert [(i["code"], i["severity"]) for i in build_filing(late)["issues"]] == [("PENALTY_CHECK", "warning")]


@pytest.mark.parametrize("edit,code", [
    (lambda d: d["credits"].update(efiling=True), "CREDIT_NOT_ALLOWED"),
    (lambda d: d.pop("penalties"), "PENALTY_REQUIRED"),
    (lambda d: d["penalties"]["late_filing"].pop("paid_on"), "INPUT_MISSING"),
    (lambda d: d["penalties"]["late_filing"].update(due_date="2026-07-25"), "DUE_DATE"),
    (lambda d: d["penalties"]["late_filing"].update(due_date="2026-06-25"), "DUE_DATE"),
    (lambda d: d["penalties"]["late_filing"].update(filed_on="2026-07-27"), "NOT_LATE"),
    (lambda d: d["penalties"]["late_filing"].update(filed_on="2026-08-32"), "DATE"),
    (lambda d: d["penalties"].update(items=[{"code": "A2110", "base": 1, "amount": 0}]), "PENALTY_DUPLICATE"),
    (lambda d: d["penalties"].update(items=[{"code": "B5100", "base": 1000, "amount": 6}]), "PENALTY_RATE"),
    (lambda d: d["penalties"].update(items=[{"code": "A7100", "base": 1, "amount": 1}]), "INPUT_INVALID"),
    (lambda d: d["period"].update(filing="regular"), "INPUT_CONFLICT"),
    (lambda d: d["period"].update(early_refund_month=1), "UNSUPPORTED"),
])
def test_bad_late_input_is_refused(late, edit, code):
    edit(late)
    assert code in refused(late)


def test_preliminary_return_has_no_penalty(late):
    late["period"].update(stage="preliminary", filing="regular")
    late["prepaid"], late["penalties"] = {}, {"items": [{"code": "B3100", "base": 100, "amount": 1}]}
    late["written_on"] = "2026-04-20"
    assert "PENALTY_NOT_ALLOWED" in refused(late)


def patch(raw, prefix, start, new):
    return b"\r\n".join(x[:start] + new + x[start + len(new):] if x.startswith(prefix) else x for x in raw.split(b"\r\n"))


@pytest.mark.parametrize("damage,code", [
    (lambda b: patch(b, b"13I103200A9100", 46, b"000000000007661"), "FORM_SUM"), (lambda b: patch(b, b"13I103200A9100", 9, b"A2110"), "PENALTY_DUPLICATE"),
    (lambda b: patch(b, b"13I103200A9100", 9, b"Z9999"), "PENALTY_CODE"), (lambda b: patch(b, b"11I103200", 26, b"01"), "FILING_KIND"),
    (lambda b: patch(b, b"14I103200410", 9, b"310"), "CREDIT_NOT_ALLOWED")])
def test_check_finds_damaged_penalties(late, damage, code):
    assert code in {i["code"] for i in check_file(damage(build_filing(late)["bytes"]))}
