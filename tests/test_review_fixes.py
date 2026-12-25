"""독립 검수에서 나온 항목마다 하나 이상. 줄 번호는 spec/nts-vat-2026-11.txt 기준이다."""
import copy

import pytest

from krvat import build_filing, check_file
from krvat.issues import KrvatError

CARD = "4000-0000-0000-0002"  # 지어낸 번호. 검증번호는 맞다: 4×2=8, 8+2=10


def fields(built, rid):
    return next(r["fields"] for r in built["records"] if r["record"] == rid)


def rows(built, rid):
    return [r["fields"] for r in built["records"] if r["record"] == rid]


def refused(data):
    with pytest.raises(KrvatError) as e:
        build_filing(data)
    return {i["code"] for i in e.value.issues}


def found(raw):
    return {(i["code"], i["severity"]) for i in check_file(raw)}


def patch(built, prefix, start, new):
    lines = built["bytes"].split(b"\r\n")
    n = next(n for n, x in enumerate(lines) if x.startswith(prefix))
    lines[n] = lines[n][:start] + new + lines[n][start + len(new):]
    return b"\r\n".join(lines)


def drop(built, *prefixes):
    return b"\r\n".join(x for x in built["bytes"].split(b"\r\n") if not x.startswith(prefixes))


@pytest.fixture
def shop(data):
    """소매업. 매출 5,000만(세금계산서 20장), 매입 1,000만"""
    data["taxpayer"].update(business_type="소매", business_item="잡화", industry_code="523131")
    for k in ("premises", "exempt_invoices", "credits", "prepaid"):
        data.pop(k)
    data["sales"] = {"tax_invoices": {"electronic": {"partners": 5, "count": 20, "supply": 50_000_000, "tax": 5_000_000}}}
    data["purchases"] = {"tax_invoices": {"electronic": {"partners": 3, "count": 9, "supply": 10_000_000, "tax": 1_000_000}}}
    return data


# 1. 환급계좌는 금액과 상관없이 적는다(21줄은 취소선, 17452줄에서 한도 삭제)
def test_large_refund_keeps_the_account(shop):
    shop["purchases"]["tax_invoices"]["electronic"].update(supply=600_000_000, tax=60_000_000)
    shop["refund_account"] = {"bank_code": "088", "account_no": "000-000-000000"}
    f = fields(build_filing(shop), "I103200.17")
    assert (f["차감납부할세액"], f["은행코드(국세환급금)"], f["계좌번호(국세환급금)"]) == (-55_000_000, "088", "000000000000")


# 2. 카드로 산 고정자산도 취득명세서에(5306·5307줄)
def test_assets_bought_by_card_are_in_the_asset_statement(shop):
    shop["purchases"]["fixed_assets"] = {"machinery": {"count": 1, "supply": 3_000_000, "tax": 300_000}}
    shop["purchases"]["cards"] = {"business_card": {"count": 4, "supply": 5_000_000, "tax": 500_000},
                                  "fixed_assets": {"machinery": {"count": 1, "supply": 1_000_000, "tax": 100_000}, "other": {"count": 2, "supply": 800_000, "tax": 80_000}}}
    b = build_filing(shop)
    line = next(x for x in b["bytes"].split(b"\r\n") if x.startswith(b"17I103800"))
    a = fields(b, "I103800.17")
    assert (a["건수_합계_고정자산"], a["공급가액_합계_고정자산"], a["세액_합계_고정자산"]) == (4, 4_800_000, 480_000) and b"000000004800000" in line
    assert (a["건수_기계장치"], a["공급가액_기계장치"], a["공급가액_기타감가상각"]) == (2, 4_000_000, 800_000) and b["issues"] == []
    assert [(r["공제감면코드"], r["공제감면금액"], r["공제감면세액"]) for r in rows(b, "VAT.14")] == [("211", 3_200_000, 320_000), ("212", 1_800_000, 180_000)]
    assert ("ATTACHMENT_MISSING", "error") in found(drop(b, b"17I103800"))
    at = line.index(b"000000004800000")
    assert ("ATTACHMENT_SUM", "error") in found(patch(b, b"17I103800", at, b"000000009800000"))


# 3. 업종 때문에 꼭 있어야 하는 첨부(4597~4599줄, 7029~7061줄)
def test_cash_sales_statement_is_required_for_professionals(shop):
    shop["taxpayer"]["industry_code"] = "741101"
    assert "UNSUPPORTED" in refused(shop)
    shop["penalties"] = {"items": [{"code": "B7100", "base": 50_000_000, "amount": 500_000}]}  # 명세서 대신 가산세를 내는 신고
    b = build_filing(shop)
    assert b["issues"] == [] and ("ATTACHMENT_MISSING", "error") in found(patch(b, b"13I103200", 9, b"B7200"))


@pytest.mark.parametrize("code", ["702002", "741106", "741109", "742102", "930913"])
def test_struck_out_industries_need_no_cash_sales_statement(shop, code):
    shop["taxpayer"]["industry_code"] = code
    assert build_filing(shop)["issues"] == []


def test_landlord_file_without_the_rental_statement(shop):
    b = build_filing(shop)
    raw = b["bytes"].replace(b"523131", b"701201")
    assert ("ATTACHMENT_MISSING", "error") in found(raw)
    shop["taxpayer"]["industry_code"] = "701201"
    assert "RENTALS_REQUIRED" in refused(shop)
    shop["sales"] = {}
    assert build_filing(shop)["issues"] == []  # 공실이라 매출이 없으면 없어도 된다


# 4. 카드 매입 합계가 음수(취소가 더 많은 달)여도 고정자산이 없으면 문제없다
def test_negative_card_purchases(shop):
    shop["purchases"]["cards"] = {"business_card": {"count": 2, "supply": -1_000_000, "tax": -100_000}}
    b = build_filing(shop)
    assert b["issues"] == [] and b["summary"]["매입세액"] == 900_000
    shop["purchases"]["cards"]["fixed_assets"] = {"other": {"count": 1, "supply": -1_000_001, "tax": -100_000}}
    assert "ASSET_EXCEEDS_PURCHASES" in refused(shop)


# 5. 세율 10%
@pytest.mark.parametrize("sales,ok", [
    ({"tax_invoices": {"electronic": {"partners": 1, "count": 20, "supply": 50_000_000, "tax": 4_999_880}}}, True),    # 20장 + 100원
    ({"tax_invoices": {"electronic": {"partners": 1, "count": 20, "supply": 50_000_000, "tax": 4_999_879}}}, False),
    ({"tax_invoices": {"electronic": {"partners": 1, "count": 20, "supply": 50_000_000, "tax": 0}}}, False),
    ({"other": {"supply": 1_000_000, "tax": 1_000_000}}, False),
    ({"other": {"supply": -1_000_000, "tax": -100_000}}, True),
    ({"card_cash": {"supply": 10_000_000, "tax": 900_000, "gross": {"card": 10_900_000}}}, False)])
def test_output_tax_is_ten_percent(shop, sales, ok):
    shop["sales"] = sales
    if ok:
        assert build_filing(shop)["issues"] == []
    else:
        assert refused(shop) == {"TAX_RATE"}


# 6. 의제매입이 한도를 넘어도 신고서 금액은 매입가액 그대로
def test_deemed_amount_on_the_form_is_the_purchase_amount(data):
    data["sales"], data["credits"] = {"other": {"supply": 100_000_000, "tax": 10_000_000}}, {}
    data["purchases"]["deemed_input"].update(by_invoice={"partners": 5, "count": 48, "amount": 90_000_000}, sales_base={"preliminary": 0, "final": 100_000_000})
    data["exempt_invoices"]["purchases"]["electronic"]["amount"] = 90_000_000
    b = build_filing(data)  # 한도 1억 × 75% = 7,500만, 세액 7,500만 × 9/109 = 6,192,660.5
    row = next(r for r in rows(b, "VAT.14") if r["공제감면코드"] == "230")
    assert (row["공제감면금액"], row["공제감면세액"]) == (90_000_000, 6_192_660) and b["issues"] == []


# 7. 전자세금계산서 발급세액공제(8124~8132줄)
def test_e_invoice_credit_boxes(shop):
    shop["credits"] = {"e_invoice": {"count": 20, "credit": 3_000, "already_used": 997_000, "limit": 1_000_000, "small_business": True}}
    b = build_filing(shop)
    f = fields(b, "I103100.17")
    assert (f["공제가능세액"], f["해당공제세액"], f["기공제세액"]) == (4_000, 3_000, 997_000) and b["issues"] == []
    at = next(x for x in b["bytes"].split(b"\r\n") if x.startswith(b"17I103100")).index(b"0004000")
    assert ("ATTACHMENT_SUM", "error") in found(patch(b, b"17I103100", at, b"0004200"))


@pytest.mark.parametrize("edit,code", [
    (lambda d, e: e.update(credit=4_001), "CREDIT_LIMIT"), (lambda d, e: e.update(already_used=999_000), "CREDIT_LIMIT"),
    (lambda d, e: d["taxpayer"].update(entity="corporation"), "CREDIT_NOT_ALLOWED"),
    (lambda d, e: (d["period"].update(year=2028), d.update(written_on="2029-01-20")), "RULE_EXPIRED")])
def test_e_invoice_credit_limits(shop, edit, code):
    e = {"count": 20, "credit": 4_000, "limit": 1_000_000, "small_business": True}
    shop["credits"] = {"e_invoice": e}
    edit(shop, e)
    assert refused(shop) == {code}


# 8. 과세기간, 작성일, 예정고지(1556~1558줄)
@pytest.mark.parametrize("edit,code", [
    (lambda d: d["period"].update(start="2026-06-30"), "PERIOD_RANGE"), (lambda d: d["period"].update(start="2027-01-01"), "PERIOD_RANGE"),
    (lambda d: d["period"].update(stage="preliminary", start="2026-10-01"), "PERIOD_RANGE"),
    (lambda d: d["period"].update(start="2026-02-30"), "DATE"), (lambda d: d.update(written_on="2027-02-30"), "DATE"),
    (lambda d: d.update(written_on="2026-12-30"), "WRITTEN_TOO_EARLY"),
    (lambda d: (d["period"].update(stage="preliminary"), d.update(prepaid={"preliminary_notice": 1_000})), "INPUT_CONFLICT")])
def test_period_rules(shop, edit, code):
    edit(shop)
    assert refused(shop) == {code}


def test_final_return_after_a_preliminary_return(shop):
    shop["period"]["start"] = "2026-10-01"
    b = build_filing(shop)
    assert b["bytes"][429:445] == b"2026100120261231" and b["issues"] == []


# 9. 카드번호(15387줄), 같은 카드·가맹점(15394줄)
def cards(*numbers):
    return {"other_cards": [{"card_no": n, "supplier_business_no": "000-00-00029", "count": 1, "supply": 10_000, "tax": 1_000} for n in numbers]}


@pytest.mark.parametrize("numbers,code", [(["4000-0000-0"], "INPUT_INVALID"), (["4" * 20], "INPUT_INVALID"), ([CARD, CARD.replace("-", "")], "CARD_DUPLICATE")])
def test_bad_card_numbers(shop, numbers, code):
    shop["purchases"]["cards"] = cards(*numbers)
    assert refused(shop) == {code}


def test_card_check_digit_is_a_warning(shop):
    shop["purchases"]["cards"] = cards(CARD)
    assert build_filing(shop)["issues"] == []
    shop["purchases"]["cards"] = cards(CARD[:-1] + "3")
    (i,) = build_filing(shop)["issues"]
    assert (i["code"], i["severity"], i["got"]) == ("CARD_CHECKSUM", "warning", "끝 4자리 0003")


# 10. 환급할 수 있는 은행(15774줄부터)
@pytest.mark.parametrize("code,ok", [("004", True), ("081", True), ("092", True), ("001", False), ("005", False), ("056", False), ("209", False), ("999", False)])
def test_refund_banks(shop, code, ok):
    shop["refund_account"] = {"bank_code": code, "account_no": "000-000-000000"}
    if ok:
        assert fields(build_filing(shop), "I103200.17")["은행코드(국세환급금)"] == code
    else:
        assert refused(shop) == {"INPUT_INVALID"}


def test_check_refuses_other_banks(shop):
    shop["refund_account"] = {"bank_code": "004", "account_no": "000-000-000000"}
    b = build_filing(shop)
    assert next(x for x in b["bytes"].split(b"\r\n") if x.startswith(b"17I103200"))[966:969] == b"004"
    assert ("REFUND_BANK", "error") in found(patch(b, b"17I103200", 966, b"005"))


# 11. 불공제 매입(5495줄)
@pytest.mark.parametrize("lost,code", [([("04", 10_000_001, 1_000_000)], "NON_DEDUCTIBLE_EXCEEDS"), ([("04", 100, 10), ("04", 200, 20)], "REASON_DUPLICATE")])
def test_non_deductible_rules(shop, lost, code):
    shop["purchases"]["non_deductible"] = [{"reason": r, "count": 1, "supply": s, "tax": t} for r, s, t in lost]
    assert refused(shop) == {code}


# 12. 의제매입 공제율(3102~3107줄, 부가세법 42조 1항의 표)
@pytest.mark.parametrize("industry,entity,rate,ok", [
    ("552101", "individual", "8/108", True), ("552101", "individual", "6/106", False), ("552101", "corporation", "6/106", True),
    ("552101", "corporation", "9/109", False), ("552201", "individual", "4/104", True), ("552201", "individual", "2/102", True), ("552201", "individual", "9/109", False),
    ("154100", "individual", "4/104", True), ("154100", "individual", "6/106", True), ("154100", "corporation", "2/102", True), ("154100", "individual", "2/102", False),
    ("523131", "individual", "2/102", True), ("523131", "individual", "9/109", False)])
def test_deemed_rates_by_industry(data, industry, entity, rate, ok):
    data["taxpayer"].update(industry_code=industry, entity=entity)
    data["credits"] = {}
    data["purchases"]["deemed_input"]["rate"] = rate
    if ok:
        assert build_filing(data)["issues"] == []
    else:
        assert refused(data) == {"DEEMED_RATE"}


def test_side_business_may_be_a_restaurant(data):
    data["taxpayer"]["industry_code"] = "523131"
    data["sales"]["by_industry"] = [{"business_type": "소매", "business_item": "잡화", "industry_code": "523131", "amount": 100_000_000},
                                    {"business_type": "음식", "business_item": "한식", "industry_code": "552101", "amount": 55_000_000}]
    data["purchases"]["deemed_input"]["sales_base"]["final"] = 55_000_000
    f = fields(build_filing(data), "I102300.17")
    assert (f["대상액한도계산_한도율"], f["대상액한도계산_한도액"]) == ("6", 41_250_000)  # 5,500만 × 75%


def test_deemed_base_and_expiry(data):
    big = copy.deepcopy(data)
    big["purchases"]["deemed_input"]["sales_base"] = {"preliminary": 55_000_001, "final": 100_000_000}
    assert refused(big) == {"DEEMED_BASE"}
    big["period"]["start"] = "2026-10-01"  # 예정신고를 따로 했으면 예정분은 이 신고서의 과세표준에 없다
    assert build_filing(big)["issues"] == []
    data["period"].update(year=2027, half=1)
    data["written_on"] = "2027-07-20"
    assert refused(data) == {"RULE_EXPIRED"}
    data["purchases"]["deemed_input"]["rate"] = "8/108"
    assert build_filing(data)["issues"] == []


def test_nine_percent_above_the_threshold_gives_a_warning(data):
    data["sales"], data["credits"] = {"other": {"supply": 200_000_001, "tax": 20_000_000}}, {}
    data["purchases"]["deemed_input"]["sales_base"]["final"] = 200_000_001
    assert [(i["code"], i["severity"]) for i in build_filing(data)["issues"]] == [("DEEMED_RATE", "warning")]


# 13. 신용카드 발행세액공제(부가세법 46조)
@pytest.mark.parametrize("edit,code", [
    (lambda d: d["taxpayer"].update(entity="corporation"), "CREDIT_NOT_ALLOWED"), (lambda d: d["sales"].pop("card_cash"), "CREDIT_NOT_ALLOWED"),
    (lambda d: d["credits"].update(card_sales=-1), "INPUT_INVALID"),
    (lambda d: d["credits"].update(card_sales=8_135_001), "CREDIT_LIMIT")])  # 납부세액 8,140,000 - 전자신고 5,000
def test_card_sales_credit_rules(data, edit, code):
    edit(data)
    assert code in refused(data)


def test_card_sales_credit_up_to_the_tax(data):
    data["credits"]["card_sales"] = 8_135_000
    b = build_filing(data)
    assert b["issues"] == [] and b["summary"]["차감납부할세액"] == -1_500_000  # 예정고지만 돌려받는다


# 14. check 가 보는 합계
@pytest.fixture
def full(data):
    data["sales"]["excluded_from_income"] = 1_000_000
    data["exempt_sales"] = [{"business_type": "음식", "business_item": "농산물", "industry_code": "552101", "amount": 3_000_000}]
    data["exempt_invoices"]["sales"] = {"electronic": {"partners": 1, "count": 3, "amount": 3_000_000},
                                        "paper": [{"business_no": "000-00-00029", "name": "갑", "count": 1, "amount": 70_000}]}
    data["credits"]["e_invoice"] = {"count": 4, "credit": 800, "limit": 1_000_000, "small_business": True}
    data["purchases"]["deemed_input"]["already_claimed"] = {"preliminary": 1_000}
    data["purchases"]["cards"]["other_cards"] = cards(CARD)["other_cards"]
    return data


def damaged(built, rid, name, by, spare=0):
    from krvat.checks import check_records
    from krvat.codec import decode_file
    records, _ = decode_file(built["bytes"])
    row = [r for r in records if r["record"] == rid][spare]
    row["fields"][name] = (row["fields"].get(name) or 0) + by
    return [(i["code"], i["severity"]) for i in check_records(records)]


@pytest.mark.parametrize("rid,name", [
    ("I103200.17", "매입기타공제매입금액"), ("I103200.17", "그밖의공제매입명세합계세액"), ("I103200.17", "공제받지못할매입합계금액"), ("I103200.17", "공제받지못할매입세액"),
    ("I103200.17", "공제받지못할매입명세합계금액"), ("I103200.17", "차감합계금액"), ("I103200.17", "면세사업합계수입금액"), ("I103200.17", "과세표준명세수입금액제외금액"),
    ("I102300.17", "매입금액_합계"), ("I102300.17", "과세표준_합계"), ("I102300.17", "공제대상금액"), ("I102300.17", "이미공제받은세액_합계"),
    ("I102300.17", "매입의제매입세액_합계"), ("I103400.17", "전체발행금액_합계"), ("I103400.17", "현금영수증발행금액_과세매출분"), ("I103400.17", "발행금액합계_봉사료"),
    ("I103300.17", "공급가액합계_세금계산서"), ("I103300.18", "매입세액"), ("I103800.17", "세액_합계_고정자산"), ("I103800.17", "공급가액_기계장치"),
    ("I104400.14", "월기본경비계"), ("INV.C17", "매출(수입)금액합계"), ("INV.D17", "매출(수입)금액"), ("INV.E17", "사업자등록번호발행분매출(수입)금액"),
    ("INV.C18", "매입금액합계")])
def test_check_adds_up_every_total(full, rid, name):
    if rid == "INV.C18":
        full["exempt_invoices"]["purchases"]["paper"] = [{"business_no": "000-00-00029", "name": "갑", "count": 1, "amount": 70_000}]
    b = build_filing(full)
    assert b["issues"] == [] and check_file(b["bytes"]) == []
    assert "error" in {s for _, s in damaged(b, rid, name, 1_000)}
    assert "warning" in {s for _, s in damaged(b, rid, name, 1)}  # 다른 회계프로그램의 1원 끝수


@pytest.mark.parametrize("rid,name", [("INV.C17", "매출처수합계"), ("INV.C17", "사업자등록번호발행분계산서매수"), ("INV.E17", "계산서매수합계"), ("INV.D17", "계산서매수"),
                                      ("I102300.17", "매입건수_합계"), ("I103300.17", "매수합계_세금계산서"), ("I103800.17", "건수_합계_고정자산"),
                                      ("I103100.17", "전자세금계산서발급건수")])
def test_check_counts_must_match_exactly(full, rid, name):
    assert ("ATTACHMENT_SUM", "error") in damaged(build_filing(full), rid, name, 1)


@pytest.mark.parametrize("kind", ["02", "04", "07", "08"])
def test_income_lines_match_the_form(full, kind):
    b = build_filing(full)
    n = [r["수입금액종류구분코드"] for r in rows(b, "VAT.15")].index(kind)
    assert ("INCOME_MISMATCH", "error") in damaged(b, "VAT.15", "수입금액", 5_000, n)


# 15. 무실적 음식점과, 빌린 사업장의 보증금·월세(2423·2427줄)
def test_restaurant_without_sales_needs_no_premises(data):
    for k in ("sales", "purchases", "exempt_invoices", "credits", "prepaid", "premises"):
        data.pop(k)
    b = build_filing(data)
    assert [r["record"] for r in b["records"]] == ["HEAD", "I103200.17", "VAT.15"] and b["issues"] == [] and check_file(b["bytes"]) == []


def test_rented_premises_without_rent_give_a_warning(data):
    data["premises"]["monthly_thousand_won"].update(deposit=0, rent=0)
    assert [(i["code"], i["severity"]) for i in build_filing(data)["issues"]] == [("PREMISES_RENT", "warning")]
