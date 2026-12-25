import io
import json
import zipfile
from pathlib import Path

import pytest

from krvat import build_filing
from krvat.inputs import INPUT_SCHEMA, validate
from krvat.issues import KrvatError
from krvat.ledger import read_ledger, summarize

RAW = (Path(__file__).parent.parent / "examples/ledger.csv").read_bytes()
SCHEMA = INPUT_SCHEMA["properties"]["purchases"]["properties"]["cards"]
HEAD = "이용일,카드번호,가맹점명,가맹점사업자번호,공급가액,부가세,합계,공제여부,취소여부,증빙구분,승인번호"
CARD, OTHER = "0000-0000-0000-1111", "0000-0000-0000-2220"


def line(day="2026-08-01", card=CARD, shop="예제마트", brn="000-00-00034", supply=10000, tax=1000, total=None, mark="공제", cancel="", kind="사업용신용카드", no=""):
    return f"{day},{card},{shop},{brn},{supply},{tax},{supply + tax if total is None else total},{mark},{cancel},{kind},{no}"


def run(*lines, head=HEAD, business_no=None, **columns):
    return summarize(read_ledger("\n".join([head, *lines]).encode(), columns or None), business_no)


def found(r):
    return {(i["code"], i["severity"]) for i in r["issues"]}


def refused(raw, columns=None):
    with pytest.raises(KrvatError) as e:
        read_ledger(raw if isinstance(raw, bytes) else raw.encode(), columns)
    return e.value.issues


# ---- 예제 파일: 아래 숫자는 examples/ledger.csv 의 「공제」 줄을 손으로 더한 값이다 ----

def test_example_adds_up_by_hand():
    r = summarize(read_ledger(RAW), "000-00-00015")
    assert r["cards"] == {
        "business_card": {"count": 5, "supply": 165_455, "tax": 16_545},  # 100,000+45,455+20,000+70,000-70,000
        "cash_receipt": {"count": 2, "supply": 48_182, "tax": 4_818},
        "other_cards": [
            {"card_no": "0000000000002220", "supplier_business_no": "0000000126", "count": 2, "supply": 110_000, "tax": 11_000},
            {"card_no": "0000000000002220", "supplier_business_no": "0000000107", "count": 1, "supply": 9_091, "tax": 909}]}
    assert validate(r["cards"], SCHEMA) == []
    s = r["summary"]
    assert (s["rows"], s["period"]) == (14, ["2026-07-03", "2026-12-02"])
    assert s["deductible"] == {"count": 10, "supply": 332_728, "tax": 33_272}
    assert s["non_deductible"] == {"count": 1, "supply": 30_000, "tax": 3_000}
    assert s["review"] == {"count": 3, "supply": 102_000, "tax": 6_200}
    assert [(c["card"], c["kind"], c["deductible"]["tax"]) for c in s["by_card"]] == [
        ("1111", "business_card", 16_545), (None, "cash_receipt", 4_818), ("2220", "other_cards", 11_909)]
    assert [(i["code"], i["severity"], i["line"], i["got"]) for i in r["issues"]] == [("EXEMPT_MIXED", "warning", 5, 8_000)]


def test_example_goes_into_a_filing(data):
    data["purchases"]["cards"] = summarize(read_ledger(RAW))["cards"]
    b = build_filing(data)
    assert b["issues"] == []
    tail = next(r["fields"] for r in b["records"] if r["record"] == "CARD.TL")
    assert (tail["DATA건수"], tail["총거래건수"], tail["총공급가액"], tail["총세액"]) == (4, 10, 332_728, 33_272)


def test_full_card_numbers_stay_out_of_the_answer():
    r = summarize(read_ledger(RAW))
    r["cards"].pop("other_cards")
    assert "0000000000001111" not in json.dumps(r) and "0000000000002220" not in json.dumps(r)


# ---- 파일 모양 ----

@pytest.mark.parametrize("raw", [
    b"\xef\xbb\xbf" + RAW, RAW.decode().encode("cp949"), RAW.decode().replace("\n", "\r\n").encode("cp949"),
])
def test_encodings_give_the_same_rows(raw):
    assert read_ledger(raw) == read_ledger(RAW)


def test_bom_before_a_quoted_header():
    raw = '"이용일","가맹점명","부가세","합계"\n"2026-12-05","예제마트","1,000","11,000"'.encode("utf-8-sig")
    assert (raw[:3], read_ledger(raw)[0]["date"]) == (b"\xef\xbb\xbf", "2026-12-05")


@pytest.mark.parametrize("encoding", ["utf-8", "cp949", "utf-16"])
def test_tab_separated(encoding):
    rows = read_ledger("승인일자\t가맹점명\t공급가액(원)\t세 액\t합계금액\n2026-12-05\t예제마트\t1,000,000\t100,000\t1,100,000\n".encode(encoding))
    assert [(r["date"], r["merchant"], r["supply"], r["tax"], r["total"], r["line"]) for r in rows] == [("2026-12-05", "예제마트", 1_000_000, 100_000, 1_100_000, 2)]


def sheet(rows):
    cells = "".join("<row>" + "".join(f'<c t="inlineStr"><is><t>{v}</t></is></c>' if isinstance(v, str) else f"<c><v>{v}</v></c>" for v in r) + "</row>" for r in rows)
    return f'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>{cells}</sheetData></worksheet>'


def book(*sheets):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for n, rows in enumerate(sheets, 1):
            z.writestr(f"xl/worksheets/sheet{n}.xml", sheet(rows))
    return out.getvalue()


def test_simple_xlsx():
    head = ["이용일", "카드번호", "가맹점명", "부가세", "합계"]
    rows = read_ledger(book([head, [46361, "0000000000001111", "예제마트", 1000, 11000]], []))  # 46361 = 2026-12-05
    assert [(r["date"], r["card_no"], r["supply"], r["tax"], r["total"]) for r in rows] == [("2026-12-05", "0000000000001111", 10_000, 1_000, 11_000)]
    issues = refused(book([head, [46361, 1234567890123450, "예제마트", 1000, 11000]]))
    assert [(i["code"], i["field"]) for i in issues] == [("VALUE_INVALID", "card_no")]
    assert refused(book([head], [head]))[0]["code"] == "LEDGER_FORMAT"


@pytest.mark.parametrize("raw,code", [
    (b"", "LEDGER_EMPTY"), (HEAD.encode(), "LEDGER_EMPTY"), (b"\xd0\xcf\x11\xe0" + bytes(8), "LEDGER_FORMAT"), (b"<html><table>", "LEDGER_FORMAT"),
    (b"PK\x03\x04broken", "LEDGER_FORMAT"), (b"\xff\x00\x81", "LEDGER_ENCODING"),
])
def test_unreadable_files(raw, code):
    assert [i["code"] for i in refused(raw)] == [code]


# ---- 머리글 ----

def test_ambiguous_and_missing_columns_are_asked_together():
    raw = "이용일,승인일자,가맹점명,이용금액\n2026-12-05,2026-12-06,예제마트,11000"
    assert {(i["code"], i["field"]) for i in refused(raw)} == {("COLUMN_AMBIGUOUS", "date"), ("COLUMN_NOT_FOUND", "tax")}


def test_columns_settle_the_question():
    raw = "이용일,승인일자,산 곳,부가세,이용금액\n2026-12-05,2026-12-06,예제마트,1000,11000".encode()
    row = read_ledger(raw, {"date": "승인일자", "merchant": "산 곳", "kind": "=business_card"})[0]
    assert (row["date"], row["merchant"], row["kind"], row["supply"]) == ("2026-12-06", "예제마트", "business_card", 10_000)
    assert {i["code"] for i in refused(raw, {"date": "없는 칸", "merchant": "산 곳"})} == {"COLUMN_NOT_FOUND"}
    assert refused(raw, {"shop": "산 곳"})[0]["code"] == refused(raw, {"deductible": "=공제"})[0]["code"] == "COLUMN_UNKNOWN"


def test_card_numbers_are_masked_when_the_header_is_missing():
    assert "1234-5678-9012" not in json.dumps(refused("2026-12-05,1234-5678-9012-3456,예제마트,11000"))


# ---- 값 ----

@pytest.mark.parametrize("text,day", [
    ("2026-12-05", "2026-12-05"), ("2026.12.5", "2026-12-05"), ("2026/12/05 13:22:11", "2026-12-05"), ("20261205", "2026-12-05"), ("20261205132211", "2026-12-05"),
    ("2026년 12월 5일", "2026-12-05"), ("26.12.05", "2026-12-05"), ("2026. 12. 5. 오후 1:22", "2026-12-05"), ("46361", "2026-12-05"),
    ("12/05", None), ("2026-13-01", None), ("12/05/2026", None), ("", None),
])
def test_dates(text, day):
    raw = f"이용일,가맹점명,부가세,합계\n{text},예제마트,1000,11000"
    if day:
        assert read_ledger(raw.encode())[0]["date"] == day
    else:
        assert [(i["code"], i["field"], i["line"]) for i in refused(raw)] == [("VALUE_INVALID", "date", 2)]


@pytest.mark.parametrize("text,won", [
    ("1,000", 1_000), ("1000원", 1_000), ("₩1,000", 1_000), ("(1,000)", -1_000), ("-1,000", -1_000), ("△1,000", -1_000), ("-", 0), ("1000.00", 1_000),
    ("1,00", None), ("10.5", None), ("(1,000", None), ("천원", None),
])
def test_amounts(text, won):
    raw = f'이용일,가맹점명,부가세,합계\n2026-12-05,예제마트,"{text}",11000'
    if won is None:
        assert [(i["code"], i["field"]) for i in refused(raw)] == [("VALUE_INVALID", "tax")]
    else:
        assert read_ledger(raw.encode())[0]["tax"] == won


def test_bad_rows_are_reported_together():
    issues = refused("이용일,가맹점명,부가세,합계\n12/05,예제마트,백원,11000\n2026-12-05,예제마트,1000,11,000")
    assert [(i["code"], i["line"]) for i in issues] == [("VALUE_INVALID", 2), ("VALUE_INVALID", 2), ("ROW_SHIFTED", 3)]


def test_card_number_ruined_by_excel():
    assert refused(HEAD + "\n" + line(card="1.23457E+15"))[0]["field"] == "card_no"


# ---- 공제 표시 ----

@pytest.mark.parametrize("mark,bucket", [
    ("공제", "deductible"), ("Y", "deductible"), ("불공제", "non_deductible"), ("비공제", "non_deductible"), ("당연불공제", "non_deductible"), ("N", "non_deductible"),
    ("", "review"), ("선택불공제", "review"), ("미정", "review"),
])
def test_marks_are_followed_and_never_invented(mark, bucket):
    r = run(line(mark=mark))
    assert r["summary"][bucket] == {"count": 1, "supply": 10_000, "tax": 1_000}
    assert r["cards"] == ({"business_card": {"count": 1, "supply": 10_000, "tax": 1_000}} if bucket == "deductible" else {})
    assert len(r["review"]) == (bucket == "review") and r["issues"] == []
    if bucket == "review":
        assert (f"「{mark}」" if mark else "표시가 없습니다") in r["review"][0]["hint"][0]


def test_yes_under_a_non_deductible_header_is_refused():
    raw = "이용일,가맹점명,부가세,합계,불공제여부\n2026-12-05,예제마트,1000,11000,Y"
    assert refused(raw, {"deductible": "불공제여부"})[0]["field"] == "deductible"


def test_marks_typed_back_by_another_tool():
    rows = json.loads(json.dumps(read_ledger((HEAD + "\n" + line(mark="")).encode())))
    for mark, n in (("공제", 1), (True, 1), ("비공제", 0), (False, 0), (None, 0)):
        assert summarize([{**rows[0], "deductible": mark}])["summary"]["deductible"]["count"] == n
    with pytest.raises(KrvatError):
        summarize([{**rows[0], "tax": "1,000"}])


@pytest.mark.parametrize("change,word", [
    ({"tax": 0}, "0원"), ({"supply": 14000}, "합계÷11 과 다릅니다"), ({"shop": "예제고속버스"}, "여객 운송"), ({"shop": "예제시네마"}, "입장권"), ({"shop": "예제사우나"}, "목욕"),
    ({"shop": "예제페이먼츠"}, "결제대행사"), ({"shop": "(주)한국사이버결제"}, "결제대행사"), ({"shop": "쿠팡(쿠페이)"}, "주문 내역"),
])
def test_review_hints(change, word):
    hint = run(line(mark="", **change))["review"][0]["hint"]
    assert len(hint) == 2 and word in hint[1]


def test_chartered_bus_is_not_public_transport():
    assert len(run(line(mark="", shop="예제전세버스"))["review"][0]["hint"]) == 1


def test_tax_that_looks_calculated():
    lines = [line(day=f"2026-08-0{n}", supply=10_000 * n, tax=1_000 * n) for n in range(1, 6)]
    r = run(*lines, line(day="2026-08-09", mark="", supply=909, tax=91))
    assert found(r) == {("TAX_MAYBE_ESTIMATED", "warning")} and "모든 줄" in r["review"][0]["hint"][1]
    assert found(run(*lines, line(day="2026-08-09", mark="비공제", supply=5_000, tax=0))) == set()


def test_deductible_without_tax_is_left_out():
    r = run(line(tax=0), line(day="2026-08-02"))
    assert r["cards"]["business_card"] == {"count": 1, "supply": 10_000, "tax": 1_000}
    assert found(r) == {("DEDUCTIBLE_WITHOUT_TAX", "warning")} and r["summary"]["excluded"]["count"] == 1


def test_exempt_goods_inside_a_deductible_row():
    assert found(run(line(supply=14_000))) == {("EXEMPT_SUSPECTED", "warning")}
    assert found(run("2026-08-01,예제마트,1000,15000,공제", head="이용일,가맹점명,부가세,합계,공제여부", kind="=business_card")) == {("EXEMPT_SUSPECTED", "error")}


def test_blank_tax_is_not_filled_in():
    r = run("2026-08-01,예제마트,,11000,공제", head="이용일,가맹점명,부가세,합계,공제여부", kind="=business_card")
    assert found(r) == {("TAX_MISSING", "error")} and r["cards"] == {} and r["review"][0]["tax"] is None


# ---- 갈래 ----

def test_kind_is_asked_not_guessed():
    r = run(line(kind="신용"), line(day="2026-08-02", kind="신용"), line(day="2026-08-03", kind="", mark="비공제"))
    assert [(i["code"], i["severity"], i["lines"], i["got"]) for i in r["issues"]] == [("KIND_UNKNOWN", "error", [2, 3], "신용")]
    assert r["cards"] == {} and r["summary"]["review"]["count"] == 2


def test_freight_card():
    assert run(line(kind="화물운전자 복지카드"))["cards"] == {"freight_card": {"count": 1, "supply": 10_000, "tax": 1_000}}


@pytest.mark.parametrize("change,code", [
    ({"card": "0000-****-****-2220"}, "CARD_NUMBER"), ({"card": ""}, "CARD_NUMBER"), ({"brn": ""}, "SUPPLIER_MISSING"), ({"brn": "000-00-00035"}, "BRN_INVALID"),
])
def test_other_cards_need_both_numbers(change, code):
    r = run(line(**{"card": OTHER, "kind": "그 밖의 카드", **change}))
    assert found(r) == {(code, "error")} and r["cards"] == {} and r["summary"]["review"]["count"] == 1


# ---- 겹침·취소·금액 ----

def test_same_purchase_on_a_reissued_card():
    r = run(line(), line(card=OTHER), line(day="2026-08-02"))
    assert [(i["code"], i["severity"], i["lines"], i["rows"]) for i in r["issues"]] == [("DUPLICATE_ACROSS_CARDS", "warning", [2, 3], [0, 1])]
    assert run(line(), line(card=OTHER, mark="비공제"))["issues"] == []


def test_identical_rows():
    assert found(run(line(), line())) == {("DUPLICATE_ROW", "warning")}
    assert found(run(line(no="77"), line(no="77"))) == {("DUPLICATE_ROW", "error")}
    assert found(run(line(no="77"), line(no="78"))) == set()


def test_cancelled_pair_nets_to_zero():
    r = run(line(), line(day="2026-08-03", supply=-10_000, tax=-1_000, cancel="취소"))
    assert (r["cards"]["business_card"]["supply"], r["cards"]["business_card"]["tax"], r["issues"]) == (0, 0, [])


@pytest.mark.parametrize("cancel_line", [
    line(day="2026-08-03", cancel="취소"), line(day="2026-08-03", supply=-10_000, tax=-1_000, mark="비공제"), line(day="2026-08-03", supply=-10_000, tax=-1_000, mark=""),
])
def test_original_left_after_a_cancel(cancel_line):
    r = run(line(), cancel_line)
    assert [(i["code"], i["severity"], i["lines"]) for i in r["issues"]] == [("CANCEL_ORIGINAL_LEFT", "warning", [2, 3])]
    assert r["cards"]["business_card"] == {"count": 1, "supply": 10_000, "tax": 1_000}


def test_each_cancel_uses_one_original():
    minus = line(day="2026-08-03", supply=-10_000, tax=-1_000)
    assert found(run(line(no="1"), minus + "2", minus + "3")) == {("CANCEL_WITHOUT_ORIGINAL", "warning")}
    r = run(line(cancel="취소"), minus)  # 원거래는 취소 표시로 빠졌는데 음수 줄만 남은 경우
    assert found(r) == {("CANCEL_WITHOUT_ORIGINAL", "warning")} and r["cards"]["business_card"]["tax"] == -1_000


def test_partial_cancel_is_for_a_person():
    r = run(line(cancel="부분취소"))
    assert r["cards"] == {} and "부분취소" in r["review"][0]["hint"][0]


def test_approval_codes_are_not_cancels():
    raw = "이용일,가맹점명,부가세,합계,거래구분\n2026-12-05,예제마트,1000,11000,{}"
    assert [read_ledger(raw.format(v).encode())[0]["canceled"] for v in ("1", "승인거래", "취소거래")] == [False, False, True]


def test_amounts_that_do_not_add_up():
    r = run(line(total=12_000))
    assert [(i["code"], i["severity"], i["got"], i["expected"]) for i in r["issues"]] == [("AMOUNT_MISMATCH", "error", 12_000, 11_000)]


def test_business_numbers():
    assert found(run(line(brn="000-00-00035"))) == {("BRN_INVALID", "warning")}
    assert found(run(line(brn="000-00-00015"), business_no="000-00-00015")) == {("OWN_BUSINESS_NO", "error")}
    assert found(run(line(), business_no="000-00-00016")) == {("BRN_INVALID", "error")}


def test_marketplace_rows_marked_deductible_warn_once_per_shop():
    rows = [line(day=f"2026-08-0{n}", shop="쿠팡(쿠페이)", supply=10_000 * n, tax=1_000 * n, kind="사업용신용카드") for n in (1, 2, 3)]
    r = run(*rows, line(day="2026-08-08", tax=0, supply=7_000, mark="비공제"))
    hit = [i for i in r["issues"] if i["code"] == "EXEMPT_NOT_SHOWN"]
    assert len(hit) == 1 and hit[0]["severity"] == "warning" and len(hit[0]["lines"]) == 3
    assert r["summary"]["deductible"] == {"count": 3, "supply": 60_000, "tax": 6_000}  # 알리기만 하고 빼지 않는다
