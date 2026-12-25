"""홈택스에 올리기 전에 할 수 있는 검사. 홈택스의 형식검증·내용검증을 대신하지는 못한다."""
import re
from datetime import datetime
from decimal import Decimal

from .codec import decode_file
from .inputs import BANKS, ZERO_OTHER_ACT, ZERO_VAT_ACT
from .issues import issue
from .penalties import CODES
from .spec import fixed_value, load_spec

ZERO_FIELDS = ("매출영세율세금계산서발급금액", "매출영세율기타금액", "예정누락매출영세율세금계산서금액", "예정누락매출영세율기타금액")
RENTAL_SUMS = {"임대계약내용보증금합계": "임대계약보증금", "임대계약내용월세등합계": "임대계약월세금액", "임대료수입보증금이자합계": "임대료보증금이자금액",
               "임대료수입월세등합계": "임대료수입월세금액"}
PENALTY_CODES = {*CODES, "A7100"}  # A7100(납부불성실)은 2019년 귀속분까지만 쓴 코드
# 현금매출명세서(I103700)가 필수인 업종. 설명서 7029~7061줄에서 취소선이 그어진 702002·741106·741109·742102·930913 은 뺐다.
CASH_SALES = {"702001", "741101", "741104", "741107", "741110", "741201", "741202", "741203", "741204", "741401", "742101", "742105", "742106", "742202",
              "749904", "749906", "851101", "851102", "851103", "851113", "851114", "851211", "851212", "851219", "852000", "930901", "921505"}
ASSET_KINDS = ("건물_구축물", "기계장치", "차량운반구", "기타감가상각")
DEEMED_FROM, CARD_KINDS = ("계산서", "신용카드", "농어민"), ("신용카드등", "현금영수증", "직불․기명식선불전자지급수단")
SALE_KINDS = ("과세매출분", "면세매출분", "봉사료")
# 레코드 안의 합계 = 부분의 합. 앞에 - 가 붙은 칸은 뺀다.
SUMS = {
    "I102300.17": {  # 설명서 3035~3101줄
        **{f"{c}_합계": [f"{c}_{x}" for x in DEEMED_FROM] for c in ("거래처수", "매입건수", "매입금액", "매입의제매입세액")},
        "과세표준_합계": ["과세표준_예정분", "과세표준_확정분"], "이미공제받은세액_합계": ["이미공제받은세액_예정신고분", "이미공제받은세액_월별조기분"],
        "공제(납부)할세액": ["공제대상세액_공제대상세액", "-이미공제받은세액_합계"],
        "1역년과세표준합계(제조업)": ["제1기_과세표준(제조업)", "제2기_과세표준(제조업)"], "1역년매입액합계(제조업)": ["제1기_매입액(제조업)", "제2기_매입액(제조업)"],
        "제2기_이미공제받은세액_합계(제조업)": ["제2기_이미공제받은세액_예정분(제조업)", "제2기_이미공제받은세액_월별조기분(제조업)"],
        "이미공제받은세액_총합계(제조업)": ["제1기_이미공제받은세액(제조업)", "제2기_이미공제받은세액_합계(제조업)"],
        "공제(납부)할세액(제조업)": ["공제대상세액(제조업)", "-이미공제받은세액_총합계(제조업)"]},
    "I103400.17": {  # 설명서 2580~2590줄
        "전체발행금액_합계": [f"{k}발행금액_합계" if k != CARD_KINDS[2] else f"{k}_합계" for k in CARD_KINDS],
        **{f"발행금액합계_{x}": [f"{k}발행금액_{x}" if k != CARD_KINDS[2] else f"{k}_{x}" for k in CARD_KINDS] for x in SALE_KINDS},
        **{f"{k}_합계": [f"{k}_{x}" for x in SALE_KINDS] for k in ("신용카드등발행금액", "현금영수증발행금액", CARD_KINDS[2])}},
    "I103800.17": {f"{c}_합계_고정자산": [f"{c}_{x}" for x in ASSET_KINDS] for c in ("건수", "공급가액", "세액")},
    "I104400.14": {"월기본경비계": ["월세", "전기_가스료", "수도료", "인건비", "기타경비"]},
    "I103200.17": {
        **{f"그밖의공제매입명세합계{c}": [f"매입기타공제매입{c}"] for c in ("금액", "세액")},
        **{f"공제받지못할매입합계{c}": [f"공제받지못할{x}{c}" for x in ("매입", "공통매입면세사업", "대손처분")] for c in ("금액", "세액")},
        **{f"공제받지못할매입명세합계{c}": [f"공제받지못할매입합계{c}"] for c in ("금액", "세액")},
        "차감합계금액": ["매입세액합계금액", "-공제받지못할매입합계금액"]},
}
BODY = ["HEAD", "I103200.17", "I106000.17", "VAT.15", "VAT.14", "VAT.13", "VAT.16"]
TI_ORDER = "7135246"
CARD_ONLY = ("카드회원번호", "공급자(가맹점)사업자등록번호")


def brn_ok(no):
    if not re.fullmatch(r"\d{10}", no):
        return False
    d = [int(c) for c in no]
    s = sum(a * b for a, b in zip(d, (1, 3, 7, 1, 3, 7, 1, 3, 5))) + d[8] * 5 // 10
    return (10 - s % 10) % 10 == d[9]


def is_food(code):
    return "552100" <= code <= "553999"


def is_rental(code):
    """부동산임대공급가액명세서가 필수인 업종(설명서 4597~4599줄)"""
    return "701101" <= code <= "701700" or code == "921404"


def needs_cash_sales(code):
    return code in CASH_SALES or "851201" <= code <= "851209"


def luhn_ok(no):
    return sum(sum(divmod(int(c) * 2, 10)) if n % 2 else int(c) for n, c in enumerate(reversed(no))) % 10 == 0


def needs_premises(codes):
    def one(c):
        return "551000" <= c <= "553999" or "930100" <= c <= "930902" or "930908" <= c <= "930912" or c in ("930917", "930919")
    return any(one(c) for c in codes)


def order_key(rid):
    """첨부서류끼리의 순서는 회계프로그램마다 달라서 보지 않는다. 본문은 첨부보다 앞이어야 한다."""
    return BODY.index(rid) if rid in BODY else len(BODY)


def check_file(data, edition=None):
    records, problems = decode_file(data, edition)
    return problems + check_records(records, edition)


def check_records(records, edition=None):
    spec = load_spec(edition) if edition else load_spec()
    out = []
    for r in records:
        out += check_fields(spec["records"][r["record"]], r)
    groups, cur = [], None
    for r in records:
        if r["record"] == "HEAD":
            cur = []
            groups.append(cur)
        if cur is None:
            out.append(issue("ORDER", "파일은 신고서 머리(HEAD)로 시작해야 합니다.", line=r["line"], record=r["record"]))
            break
        cur.append(r)
    if not records:
        out.append(issue("EMPTY", "읽을 수 있는 레코드가 없습니다."))
    for g in groups:
        out += check_group(g)
    return out


def check_fields(rec, r):
    out, where = [], {"line": r["line"], "record": r["record"]}
    for f in rec["fields"]:
        v, name, chk = r["fields"].get(f["name"]), f["name"], f.get("check", "")
        if name == "공란" or (r["record"] == "CARD.DL" and name in CARD_ONLY):
            continue
        empty = v is None or v == ""
        if f.get("required") and f["type"] == "CHAR" and empty and fixed_value(f) is None:
            if "default" not in f.get("null", ""):
                out.append(issue("REQUIRED", f"{name} 이(가) 비어 있습니다.", field=name, **where))
            continue
        if empty:
            continue
        fixed = fixed_value(f)
        if fixed is not None and str(v).zfill(len(fixed)) != fixed:
            out.append(issue("FIXED_VALUE", f"{name} 은(는) '{fixed}' 이어야 합니다.", field=name, got=v, expected=fixed, **where))
        text = str(v).zfill(f["length"]) if f["type"] == "NUMBER" else str(v)
        if "일자형식" in chk and f["length"] == 8 and not is_date(text, "%Y%m%d"):
            out.append(issue("DATE", f"{name} 이(가) 날짜 형식(YYYYMMDD)이 아닙니다.", field=name, got=v, **where))
        person = name == "임차인사업자등록번호" and len(text) == 13  # 사업자가 아닌 임차인은 주민등록번호
        if "사업자번호" in chk and not person and not brn_ok(text):
            out.append(issue("BRN_INVALID", f"{name} 의 검증번호가 맞지 않습니다.", field=name, got=v, fix="사업자등록번호를 다시 확인하세요.", **where))
        if "양수점검" in chk and f["type"] == "NUMBER" and isinstance(v, int) and v < 0:
            out.append(issue("NEGATIVE", f"{name} 은(는) 음수일 수 없습니다.", field=name, got=v, **where))
    return out


def is_date(text, fmt):
    try:
        datetime.strptime(text, fmt)
        return True
    except ValueError:
        return False


class Group:
    def __init__(self, records):
        self.rows, self.out = records, []

    def all(self, rid):
        return [r for r in self.rows if r["record"] == rid]

    def one(self, rid):
        rows = self.all(rid)
        return rows[0] if rows else None

    def same(self, code, message, got, expected, row=None, **kw):
        if got != expected:
            where = {"line": row["line"], "record": row["record"]} if row else {}
            self.out.append(issue(code, message, got=got, expected=expected, **where, **kw))

    def near(self, code, message, got, expected, row=None, **kw):
        """금액 합계. 다른 회계프로그램은 끝수를 버리는 방법이 달라서 10원 미만 차이는 경고만 한다."""
        end = 0 < abs(got - expected) < 10
        self.same(code, message + ("(원 단위 끝수로 보입니다)" if end else ""), got, expected, row, severity="warning" if end else "error", **kw)


def val(row, name):
    return (row["fields"].get(name) or 0) if row else 0


def total(rows, name):
    return sum(val(r, name) for r in rows)


def check_group(records):
    g = Group(records)
    keys = [order_key(r["record"]) for r in records]
    for a, b, r in zip(keys, keys[1:], records[1:]):
        if b < a:
            g.out.append(issue("ORDER", f"{r['record']} 의 순서가 설명서의 수록 순서와 다릅니다.", severity="warning", line=r["line"], record=r["record"]))
    seq = [TI_ORDER.index(r["record"][3]) for r in records if r["record"].startswith("TI.")]
    if seq != sorted(seq):
        g.out.append(issue("ORDER", "세금계산서합계표는 7-1-3-5-2-4-6 순서여야 합니다."))
    main = g.one("I103200.17")
    if main:
        general(g, main)
    elif g.one("I106000.17"):
        from .simplified import check_simplified
        check_simplified(g, g.one("I106000.17"))
    else:
        g.out.append(issue("MAIN_MISSING", "신고서 본문(I103200.17 또는 I106000.17)이 없습니다."))
    inner_sums(g)
    income(g)
    card_purchases(g)
    invoices(g, main)
    exempt_invoices(g)
    deemed(g, main)
    if main:
        attachments(g, main)
        filing_kind(g, main)
        penalties(g, main)
        zero_rated(g, main)
    exports(g, main)
    rentals(g)
    return g.out


def general(g, m):
    def v(name):
        return val(m, name)

    def eq(name, expected, how):
        g.same("FORM_SUM", f"{name} 이(가) 계산과 다릅니다({how}).", v(name), expected, m, field=name)

    eq("과세표준금액", sum(v(n) for n in ("매출과세세금계산서발급금액", "매출과세매입자발행세금계산서금액", "매출과세카드현금발행금액", "매출과세기타금액",
                                    "매출영세율세금계산서발급금액", "매출영세율기타금액", "매출예정누락합계금액")), "(1)~(7) 금액의 합")
    eq("산출세액", sum(v(n) for n in ("매출과세세금계산서발급세액", "매출과세매입자발행세금계산서세액", "매출과세카드현금발행세액", "매출과세기타세액",
                                  "매출예정누락합계세액", "매출대손세액가감세액")), "(1)~(8) 세액의 합")
    for kind in ("금액", "세액"):
        minus = v("수출기업수입납부유예") if kind == "세액" else 0
        eq(f"매입세액합계{kind}", sum(v(n + kind) for n in ("매입세금계산서수취일반", "매입세금계산서수취고정자산", "매입예정신고누락합계",
                                                    "매입자발행세금계산서매입", "매입기타공제매입")) - (minus if kind == "세액" else 0), "(10)~(15) 의 합")
    eq("차감합계세액", v("매입세액합계세액") - v("공제받지못할매입합계세액"), "(16)-(17)")
    eq("납부(환급)세액", v("산출세액") - v("차감합계세액"), "매출세액-매입세액")
    eq("그밖의경감공제세액", v("그밖의경감공제명세합계세액"), "(19)=(63)")
    eq("차감납부할세액", v("납부(환급)세액") - sum(v(n) for n in (
        "경감공제합계세액", "소규모개인사업자부가가치세감면세액", "예정신고미환급세액", "예정고지세액", "수시부과세액", "사업양수자의대리납부기납부세액",
        "매입자납부특례기납부세액", "신용카드업자의대리납부기납부세액")) + v("가산세액계"), "(다)-(라)-(마)-…+(타)")
    eq("과세표준명세합계수입금액", v("과세표준금액"), "과세표준명세 합계=(9)")
    credits = {}
    for r in g.all("VAT.14"):
        credits[r["fields"]["공제감면코드"]] = val(r, "공제감면세액")
    etc = sum(t for c, t in credits.items() if c in ("211", "212", "230", "270", "281", "291", "292", "293", "294"))
    eq("매입기타공제매입세액", etc, "공제감면 레코드 211~294 의 합")
    lines = sum(t for c, t in credits.items() if c in ("310", "321", "331", "341", "351", "361", "371"))
    eq("그밖의경감공제세액", lines, "공제감면 레코드 310~371 의 합")
    eq("경감공제합계세액", lines + credits.get("410", 0), "(19)+(20)")
    if credits.get("410", 0) > max(0, v("납부(환급)세액") - lines):
        g.out.append(issue("CREDIT_LIMIT", "신용카드 발행세액공제가 납부할 세액보다 큽니다.", severity="warning", line=m["line"], record=m["record"],
                           got=credits["410"], expected=f"{max(0, v('납부(환급)세액') - lines)} 이하", fix="납부할 세액까지만 공제되는지 확인하세요."))
    refund = m["fields"].get("환급구분코드")
    if (v("차감납부할세액") < 0) == (refund in ("ZZ", "", None)):  # 납부일 때 비워 두는 프로그램도 있다
        g.out.append(issue("REFUND_CODE", "환급일 때만 환급구분코드(10·20·30 …)를 쓰고 납부면 ZZ 나 빈칸이어야 합니다.", line=m["line"], record=m["record"], got=refund))
    if bool(m["fields"].get("은행코드(국세환급금)")) != bool(m["fields"].get("계좌번호(국세환급금)")):
        g.out.append(issue("REFUND_ACCOUNT", "은행코드와 계좌번호는 둘 다 있거나 둘 다 없어야 합니다.", line=m["line"], record=m["record"]))
    bank = m["fields"].get("은행코드(국세환급금)")
    if bank and bank not in BANKS:
        g.out.append(issue("REFUND_BANK", "환급계좌로 쓸 수 없는 은행코드입니다.", line=m["line"], record=m["record"], got=bank, fix="대표코드가 따로 있는 은행은 대표코드를 쓰세요."))
    nd = g.one("I103300.17")
    g.same("ATTACHMENT_SUM", "공제받지 못할 매입세액이 명세서와 다릅니다.", v("공제받지못할매입합계세액"),
           val(nd, "매입세액합계_세금계산서") + val(nd, "불공제매입세액합계_안분계산") + val(nd, "가산·공제매입세액합계_정산내역")
           + val(nd, "가산·공제매입세액합계_납부재계산"), m)
    card = g.one("CARD.TL")
    g.same("ATTACHMENT_SUM", "카드 매입 공제세액이 수령명세서 합계와 다릅니다.", credits.get("211", 0) + credits.get("212", 0),
           -val(card, "총세액") if card and card["fields"].get("총세액_음수표시") == "-" else val(card, "총세액"), card or m)


def attachments(g, m):
    """있어야 하는 첨부서류와, 신고서 칸과 이어지는 첨부서류의 합계"""
    def v(name):
        return val(m, name)

    def missing(text):
        g.out.append(issue("ATTACHMENT_MISSING", text))

    kinds, credits, codes = {}, {}, set()
    for r in g.all("VAT.15"):
        kind = r["fields"]["수입금액종류구분코드"]
        kinds[kind] = kinds.get(kind, 0) + val(r, "수입금액")
        if kind == "01" and val(r, "수입금액"):
            codes.add(r["fields"].get("업종코드") or "")
    for r in g.all("VAT.14"):
        credits[r["fields"]["공제감면코드"]] = {"금액": val(r, "공제감면금액"), "세액": val(r, "공제감면세액")}
    for kind, got, name in (("02", v("과세표준명세수입금액제외금액"), "과세표준명세수입금액제외금액"), ("04", credits.get("410", {}).get("세액", 0), "신용카드 발행세액공제"),
                            ("07", v("그밖의경감공제세액"), "그밖의경감공제세액"), ("14", v("면세사업수입금액제외금액"), "면세사업수입금액제외금액")):
        g.near("INCOME_MISMATCH", f"수입금액 레코드 {kind} 이(가) 신고서의 {name}과 다릅니다.", kinds.get(kind, 0), got, m)
    g.near("INCOME_MISMATCH", "면세사업합계수입금액이 수입금액 레코드 08·14 의 합과 다릅니다.", v("면세사업합계수입금액"), kinds.get("08", 0) + kinds.get("14", 0), m)

    if v("매출과세카드현금발행금액") and not g.one("I103400.17"):
        missing("카드·현금영수증 매출이 있는데 발행금액등집계표(I103400.17)가 없습니다.")
    assets, form = g.one("I103800.17"), {c: v(f"매입세금계산서수취고정자산{c}") + credits.get("212", {}).get(c, 0) for c in ("금액", "세액")}
    if assets:  # 설명서 5306~5307줄
        for c, col in (("금액", "공급가액"), ("세액", "세액")):
            g.near("ATTACHMENT_SUM", f"고정자산 취득명세서의 {col}이 신고서의 고정자산 {c}((11)+(41))과 다릅니다.", val(assets, f"{col}_합계_고정자산"), form[c], assets)
    elif form["금액"] or form["세액"]:
        missing("고정자산 매입이 있는데 취득명세서(I103800.17)가 없습니다.")
    if any(is_rental(c) for c in codes) and not g.one("I103600.17"):
        missing("부동산임대업 매출이 있는데 부동산임대공급가액명세서(I103600.17)가 없습니다.")
    if any(needs_cash_sales(c) for c in codes) and not g.one("I103700.17") and "B7100" not in {r["fields"].get("가산세코드") for r in g.all("VAT.13")}:
        missing("현금매출명세서(I103700.17)를 내야 하는 업종입니다.")
    lost = g.one("I103300.17")
    for c, col in (("금액", "공급가액"), ("세액", "매입세액")):
        g.near("ATTACHMENT_SUM", f"신고서의 공제받지못할매입{c}이 명세서와 다릅니다.", v(f"공제받지못할매입{c}"), val(lost, f"{col}합계_세금계산서"), m)
    e = g.one("I103100.17")
    g.near("ATTACHMENT_SUM", "전자세금계산서 발급세액공제가 공제신고서와 다릅니다.", credits.get("321", {}).get("세액", 0), val(e, "해당공제세액"), e or m)


def inner_sums(g):
    """레코드 하나 안의 합계와, 합계 줄과 세부 줄이 있는 명세서"""
    for r in g.rows:
        for name, parts in SUMS.get(r["record"], {}).items():
            want = sum(-val(r, p[1:]) if p[0] == "-" else val(r, p) for p in parts)
            compare = g.same if name.startswith(("건수", "거래처수", "매입건수")) else g.near
            compare("ATTACHMENT_SUM" if r["record"] != "I103200.17" else "FORM_SUM", f"{r['record']} 의 {name} 이(가) 계산과 다릅니다.", val(r, name), want, r, field=name)
    r = g.one("I102300.17")
    if r:
        g.near("ATTACHMENT_SUM", "의제매입 공제대상금액은 한도액과 당기매입액 가운데 적은 금액입니다.", val(r, "공제대상금액"),
               min(val(r, "대상액한도계산_한도액"), val(r, "당기매입액")), r)
        if val(r, "당기매입액"):
            g.near("ATTACHMENT_SUM", "의제매입 당기매입액이 매입금액 합계와 다릅니다.", val(r, "당기매입액"), val(r, "매입금액_합계"), r)
    r, rows = g.one("I103300.17"), g.all("I103300.18")
    if r or rows:
        g.same("ATTACHMENT_SUM", "불공제 명세서의 매수가 사유별 합과 다릅니다.", val(r, "매수합계_세금계산서"), total(rows, "세금계산서매수"), r or rows[0])
        for c in ("공급가액", "매입세액"):
            g.near("ATTACHMENT_SUM", f"불공제 명세서의 {c}이 사유별 합과 다릅니다.", val(r, f"{c}합계_세금계산서"), total(rows, c), r or rows[0])
    r = g.one("I103100.17")
    if r:  # 설명서 8124~8126줄
        g.same("ATTACHMENT_SUM", "전자세금계산서 공제가능세액은 발급건수 × 200원입니다.", val(r, "공제가능세액"), val(r, "전자세금계산서발급건수") * 200, r)
        top = max(0, min(val(r, "공제가능세액"), val(r, "해당과세기간공제한도액") - val(r, "기공제세액")))
        if val(r, "해당공제세액") > top:
            g.out.append(issue("CREDIT_LIMIT", "전자세금계산서 해당공제세액이 공제가능세액이나 남은 한도보다 큽니다.", line=r["line"], record=r["record"],
                               got=val(r, "해당공제세액"), expected=f"{top} 이하"))
    r = g.one("I104400.14")
    if r and r["fields"].get("자가타가구분") == "02" and not val(r, "보증금") and not val(r, "월세"):  # 설명서 2423줄
        g.out.append(issue("PREMISES_RENT", "빌린 사업장(타가)인데 보증금과 월세가 모두 0원입니다.", severity="warning", line=r["line"], record=r["record"],
                           fix="둘 가운데 하나는 0보다 커야 합니다. 무상으로 빌렸으면 그대로 두세요."))


def filing_kind(g, m):
    """정기·기한후 구분이 머리와 본문에서 같은지, 환급구분이 매출·매입과 맞는지"""
    head, where = g.rows[0], {"line": m["line"], "record": m["record"]}
    late = head["fields"].get("신고구분상세코드") == "03"
    g.same("FILING_KIND", "기한후(과세표준)여부가 신고구분상세코드와 다릅니다.", m["fields"].get("기한후(과세표준)여부"), "Y" if late else "N", m)
    if late and any(r["fields"]["공제감면코드"] == "310" and val(r, "공제감면세액") for r in g.all("VAT.14")):
        g.out.append(issue("CREDIT_NOT_ALLOWED", "기한후신고는 전자신고 세액공제를 받을 수 없습니다.", record="VAT.14"))
    refund, zero = m["fields"].get("환급구분코드"), any(val(m, n) for n in ZERO_FIELDS)
    if refund == "20" and not zero:
        g.out.append(issue("REFUND_CODE", "영세율 환급(20)인데 영세율 매출이 없습니다.", got=refund, **where))
    if refund == "30" and zero:
        g.out.append(issue("REFUND_CODE", "영세율 매출이 있으면 시설투자 환급(30)이 아니라 영세율 환급(20)입니다.", got=refund, expected="20", **where))
    if m["fields"].get("조기환급취소구분") == "1" and refund not in ("10", "41"):
        g.out.append(issue("REFUND_CODE", "조기환급을 취소하면 환급구분은 일반환급(10·41)이어야 합니다.", got=refund, expected="10", **where))


def penalties(g, m):
    rows = g.all("VAT.13")
    g.same("FORM_SUM", "가산세액계가 가산세 레코드의 합과 다릅니다.", val(m, "가산세액계"), total(rows, "가산세액"), m, field="가산세액계")
    codes = [r["fields"].get("가산세코드") for r in rows]
    for r in rows:
        code = r["fields"].get("가산세코드")
        if code not in PENALTY_CODES:
            g.out.append(issue("PENALTY_CODE", "일반과세자 신고서의 가산세코드가 아닙니다.", line=r["line"], record="VAT.13", field="가산세코드", got=code))
        elif codes.count(code) > 1:
            g.out.append(issue("PENALTY_DUPLICATE", "같은 가산세코드가 두 줄입니다.", line=r["line"], record="VAT.13", field="가산세코드", got=code, fix="한 줄로 합치세요."))


def zero_rated(g, m):
    amount, r = sum(val(m, n) for n in ZERO_FIELDS), g.one("I104000.17")
    if amount and not r:
        g.out.append(issue("ATTACHMENT_MISSING", "영세율 매출이 있는데 영세율매출명세서(I104000.17)가 없습니다.", severity="warning"))
    if r:
        a, b = "부가세법에따른합계", "조특법및그밖의법률에따른합계"
        g.same("ATTACHMENT_SUM", "영세율매출명세서가 신고서의 영세율 매출과 다릅니다.", val(r, "영세율적용공급실적총합계"), amount, r)
        g.same("ATTACHMENT_SUM", "영세율매출명세서의 총합계가 두 합계의 합과 다릅니다.", val(r, "영세율적용공급실적총합계"), val(r, a) + val(r, b), r)
        for name, parts in ((a, ZERO_VAT_ACT), (b, ZERO_OTHER_ACT)):
            g.same("ATTACHMENT_SUM", f"영세율매출명세서의 {name}가 명세의 합과 다릅니다.", val(r, name), sum(val(r, n) for n in parts.values()), r)


def exports(g, main):
    a, b, rows = g.one("EXP.A"), g.one("EXP.B"), g.all("EXP.C")
    if not (a or b or rows):
        return
    if not (a and b):
        g.out.append(issue("ATTACHMENT_MISSING", "수출실적명세서는 A·B 가 모두 있어야 합니다."))
        return

    def num(*pairs):  # 외화는 소수 둘째 자리까지라 글자로 견준다
        return f"{sum((Decimal(str(val(r, name))) for r, name in pairs), Decimal(0)):.2f}"

    for col in ("건수", "외화금액", "원화금액"):
        head = "건수합계_수출" if col == "건수" else col + "_합계"
        g.same("ATTACHMENT_SUM", f"수출실적명세서의 {col} 합계가 재화와 기타의 합과 다릅니다.", num((b, head)), num((b, col + "_재화"), (b, col + "_기타")), b)
    g.same("ATTACHMENT_SUM", "수출실적명세서의 수출 재화 건수가 자료 줄 수와 다릅니다.", val(b, "건수_재화"), len(rows), b)
    for col in ("외화금액", "원화금액"):
        g.same("ATTACHMENT_SUM", f"수출실적명세서의 수출 재화 {col} 이(가) 자료 합과 다릅니다.", num((b, col + "_재화")), num(*((r, col) for r in rows)), b)
    if main and val(b, "원화금액_합계") > val(main, "매출영세율기타금액"):
        g.out.append(issue("ATTACHMENT_SUM", "수출실적명세서의 원화 합계가 신고서의 영세율 기타 매출보다 큽니다.", line=b["line"], record="EXP.B",
                           got=val(b, "원화금액_합계"), expected=f"{val(main, '매출영세율기타금액')} 이하"))


def rentals(g):
    covers, rows = g.all("I103600.17"), g.all("I103600.18")
    for c in covers:
        mine = [r for r in rows if r["fields"].get("일련번호구분") == c["fields"].get("일련번호구분")]
        g.same("ATTACHMENT_SUM", "부동산임대공급가액명세서의 임대건수가 줄 수와 다릅니다.", val(c, "임대건수"), len(mine), c)
        for name, col in RENTAL_SUMS.items():
            g.same("ATTACHMENT_SUM", f"부동산임대공급가액명세서의 {name}가 줄의 합과 다릅니다.", val(c, name), total(mine, col), c)
        g.same("ATTACHMENT_SUM", "임대료수입금액합계가 보증금이자와 월세의 합과 다릅니다.", val(c, "임대료수입금액합계"),
               val(c, "임대료수입보증금이자합계") + val(c, "임대료수입월세등합계"), c)


def income(g):
    head, rows = g.rows[0], g.all("VAT.15")
    main = [r for r in rows if r["fields"]["수입금액종류구분코드"] == "01"]
    if not main:
        g.out.append(issue("INCOME_MISSING", "업종별 수입금액(01) 레코드가 한 줄은 있어야 합니다(무실적이면 0원).", record="VAT.15"))
        return
    code = head["fields"].get("업종코드")
    if code not in {r["fields"]["업종코드"] for r in main}:
        g.out.append(issue("MAIN_INDUSTRY_MISSING", "주업종코드로 된 수입금액 레코드가 없습니다.", record="VAT.15", expected=code))
    form = g.one("I103200.17")
    if form:
        g.same("INCOME_MISMATCH", "과세표준명세 합계가 신고서와 다릅니다.",
               total([r for r in rows if r["fields"]["수입금액종류구분코드"] in ("01", "02")], "수입금액"), val(form, "과세표준명세합계수입금액"), main[0])
    if needs_premises({r["fields"]["업종코드"] for r in main if val(r, "수입금액")}) and not g.one("I104400.14"):
        g.out.append(issue("PREMISES_REQUIRED", "음식·숙박·일부 서비스업은 사업장현황명세서(I104400.14)가 필요합니다."))


def card_purchases(g):
    rows, tail = g.all("CARD.DL"), g.one("CARD.TL")
    if not (rows or tail or g.one("CARD.HL")):
        return
    if not (tail and g.one("CARD.HL")):
        g.out.append(issue("ATTACHMENT_MISSING", "신용카드 수령명세서는 HL·DL·TL 이 모두 있어야 합니다."))
        return

    for r in rows:
        ordinary = r["fields"].get("카드구분") == "1"
        for name in CARD_ONLY:
            if bool(r["fields"].get(name)) != ordinary:
                g.out.append(issue("CARD_NUMBER", f"{name} 은(는) 카드구분 1(일반 신용·직불카드)일 때만 씁니다.", line=r["line"], record="CARD.DL", field=name,
                                   fix="카드구분 2·3·4 는 비우고, 1 은 반드시 채우세요."))
    seen = set()
    for r in rows:
        no, shop = (str(r["fields"].get(n) or "") for n in CARD_ONLY)
        where = {"line": r["line"], "record": "CARD.DL"}
        if not no:
            continue
        if not re.fullmatch(r"\d{10,19}", no):  # 설명서 15387줄
            g.out.append(issue("CARD_NUMBER", "카드번호는 숫자 10~19자리여야 합니다.", field=CARD_ONLY[0], got=f"{len(no)}자리", **where))
        elif not luhn_ok(no):
            g.out.append(issue("CARD_CHECKSUM", "카드번호의 검증번호가 맞지 않습니다.", severity="warning", field=CARD_ONLY[0], got=f"끝 4자리 {no[-4:]}",
                               fix="잘못 옮겨 적은 자리가 없는지 확인하세요. 검증번호 규칙을 따르지 않는 카드도 드물게 있습니다.", **where))
        if (no, shop) in seen:
            g.out.append(issue("CARD_DUPLICATE", "같은 카드와 같은 가맹점이 두 줄로 나뉘어 있습니다.", got=shop, fix="한 줄로 합치세요.", **where))
        seen.add((no, shop))

    def signed(r, name):
        return -val(r, name) if r["fields"].get(name + "_음수표시") == "-" else val(r, name)

    g.same("ATTACHMENT_SUM", "카드 수령명세서의 줄 수가 다릅니다.", val(tail, "DATA건수"), len(rows), tail)
    g.same("ATTACHMENT_SUM", "카드 수령명세서의 거래건수 합이 다릅니다.", val(tail, "총거래건수"), total(rows, "거래건수"), tail)
    for a in ("공급가액", "세액"):
        g.same("ATTACHMENT_SUM", f"카드 수령명세서의 {a} 합이 다릅니다.", signed(tail, "총" + a), sum(signed(r, a) for r in rows), tail)


def invoices(g, main):
    for data, paper, elec, form in (("TI.1", "TI.3", "TI.5", ("매출과세세금계산서발급금액", "매출영세율세금계산서발급금액", "매출과세세금계산서발급세액")),
                                    ("TI.2", "TI.4", "TI.6", ("매입세금계산서수취일반금액", "매입세금계산서수취고정자산금액", "매입세금계산서수취일반세액",
                                                             "매입세금계산서수취고정자산세액"))):
        rows, p, e = g.all(data), g.one(paper), g.one(elec)
        if rows and not p:
            g.out.append(issue("ATTACHMENT_MISSING", f"{data} 자료가 있는데 합계({paper})가 없습니다."))
        names = [n for n in (p or e or {"fields": {}})["fields"] if n.endswith(("_공급가액", "_세액"))]
        if p:
            biz = next(n for n in names if n.startswith("사업자번호")).rsplit("_", 1)[0]
            for col in ("공급가액", "세액", "세금계산서매수"):
                g.same("ATTACHMENT_SUM", f"{paper} 의 {biz} {col} 이(가) 자료 합과 다릅니다.", val(p, f"{biz}_{col}"), total(rows, col), p)
            g.same("ATTACHMENT_SUM", f"{paper} 의 거래처수가 자료 줄 수와 다릅니다.", val(p, f"{biz}_거래처수"), len(rows), p)
        for row in (p, e):
            for col in ("거래처수", "세금계산서매수", "공급가액", "세액"):
                parts = [n for n in (row["fields"] if row else {}) if n.endswith("_" + col) and not n.startswith("합계분")]
                if parts:
                    g.same("ATTACHMENT_SUM", f"{row['record']} 의 합계분 {col} 이(가) 맞지 않습니다.", val(row, f"합계분_{col}"), sum(val(row, n) for n in parts), row)
        if main:
            for col in ("금액", "세액"):
                want = sum(val(main, n) for n in form if n.endswith(col))
                unit = "공급가액" if col == "금액" else "세액"
                got = val(p, f"합계분_{unit}") + val(e, f"합계분_{unit}")
                g.near("ATTACHMENT_SUM", f"신고서의 {'매출' if data == 'TI.1' else '매입'} 세금계산서 {col}이 합계표와 다릅니다.", want, got, main)
    if main:
        for kind, name in (("17", "계산서교부금액"), ("18", "계산서수취금액")):
            money = "매출(수입)금액합계" if kind == "17" else "매입금액합계"
            s = sum((-1 if val(r, money + "음수표시") else 1) * val(r, money) for r in g.all(f"INV.C{kind}") + g.all(f"INV.E{kind}"))
            g.same("ATTACHMENT_SUM", f"신고서의 {name}이 계산서합계표와 다릅니다.", val(main, name), s, main)


def exempt_invoices(g):
    """계산서합계표의 C(합계)·D(거래처)·E(전자분). 설명서 12745~12765줄, 13720줄"""
    def signed(r, name):
        return -val(r, name) if val(r, name + "음수표시") else val(r, name)

    for kind, who, money in (("17", "매출처수", "매출(수입)금액"), ("18", "매입처수", "매입금액")):
        c, d = g.all(f"INV.C{kind}"), g.all(f"INV.D{kind}")
        if kind == "17":
            for r in c + g.all("INV.E17"):
                parts = ("사업자등록번호발행분", "주민등록번호발행분")
                for name in (who, "계산서매수"):
                    g.same("ATTACHMENT_SUM", f"{r['record']} 의 {name}합계가 부분의 합과 다릅니다.", val(r, name + "합계"), sum(val(r, p + name) for p in parts), r)
                g.near("ATTACHMENT_SUM", f"{r['record']} 의 {money}합계가 부분의 합과 다릅니다.", signed(r, money + "합계"), sum(signed(r, p + money) for p in parts), r)
        if c or d:
            head, tail = ("사업자등록번호발행분", "") if kind == "17" else ("", "합계")
            row, got = (c or d)[0], [sum(f(r, head + n + tail) for r in c) for f, n in ((val, who), (val, "계산서매수"), (signed, money))]
            g.same("ATTACHMENT_SUM", f"INV.C{kind} 의 {who}가 거래처 줄 수와 다릅니다.", got[0], len(d), row)
            g.same("ATTACHMENT_SUM", f"INV.C{kind} 의 계산서매수가 거래처 줄의 합과 다릅니다.", got[1], total(d, "계산서매수"), row)
            g.near("ATTACHMENT_SUM", f"INV.C{kind} 의 {money}이 거래처 줄의 합과 다릅니다.", got[2], sum(signed(r, money) for r in d), row)


def deemed(g, main):
    r = g.one("I102300.17")
    if not (r and main):
        return
    final = g.rows[0]["fields"].get("신고서종류코드") == "C07"  # 월별 조기환급(C05·C06)은 한도를 정산하지 않는다
    got = next((val(c, "공제감면세액") for c in g.all("VAT.14") if c["fields"]["공제감면코드"] == "230"), 0)
    want = (val(r, "공제(납부)할세액") or val(r, "공제(납부)할세액(제조업)")) if final else val(r, "매입의제매입세액_합계")
    g.same("ATTACHMENT_SUM", "의제매입세액이 공제신고서와 다릅니다.", got, want, r)
