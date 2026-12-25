"""사업자가 아는 숫자 → 간이과세자 정기 확정신고(1.1~12.31) 레코드. 신고서는 I106000, 파일 확장자는 .102 다(설명서 1300줄).

줄 번호는 spec/nts-vat-2026-11.txt, 「서식」은 부가가치세법 시행규칙 별지 제44호서식(2026.3.20 개정)의 작성방법이다.
일반과세자와 같은 첨부서류는 filing.Filing 의 것을 그대로 쓴다.
"""
from .checks import check_records, total, val
from .codec import encode_file
from .filing import Filing, digits
from .inputs import DATE, INPUT_SCHEMA, WON, arr, obj, text, validate
from .issues import KrvatError, issue

# 업종별 부가가치율(%) → 신고서 칸 번호. 시행령 제111조 제2항, 설명서 1916~1937줄. 칸의 부가가치율코드는 39~43.
SLOTS = {15: 5, 20: 6, 25: 7, 30: 8, 40: 9}
SLOT_CODE = {5: "39", 6: "40", 7: "41", 8: "42", 9: "43"}
RATE_HELP = ("업종별 부가가치율(%). 15=소매업·재생용 재료수집 및 판매업·음식점업, 20=제조업·농임어업·소화물 전문 운송업, 25=숙박업, "
             "30=건설업·운수 및 창고업(소화물 전문 운송업 제외)·정보통신업·그 밖의 서비스업, "
             "40=금융 및 보험 관련 서비스업·전문과학기술서비스업(인물사진 및 행사용 영상 촬영업 제외)·사업시설관리·사업지원 및 임대서비스업·"
             "부동산 관련 서비스업·부동산임대업. 헷갈리면 국세청 「간이 업종별 부가율」 표에서 업종코드로 찾는다")
# 업종코드만 보고 부가가치율을 알 수 있는 업종(설명서 1779~1834줄의 코드 범위). 나머지는 국세청 엑셀표에만 있어 견주지 않는다.
KNOWN_RATES = (("521100", "521992", 15), ("522011", "525910", 15), ("552100", "553999", 15), ("150000", "389999", 20),
               ("551000", "551999", 25), ("450000", "459999", 30), ("701101", "701700", 40))
SALES_KINDS = {"tax_invoices_gross": "세금계산서발급금액", "card_cash_gross": "신용카드.현금영수증금액", "other_gross": "기타매출금액"}
EXEMPT_BELOW = 48_000_000  # 법 제69조 제1항, 설명서 2207줄: 공급대가 4,800만원 미만은 납부의무 면제
EFILING_CREDIT = 5000      # 서식 (19)란, 설명서 2174~2216줄. 조세특례제한법 제104조의8 제2항

P = INPUT_SCHEMA["properties"]
SALES, BUYS = P["sales"]["properties"], P["purchases"]["properties"]


def without(schema, *names):
    return {**schema, "properties": {k: v for k, v in schema["properties"].items() if k not in names},
            "required": [k for k in schema["required"] if k not in names]}


SIMPLIFIED_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "krvat 간이과세자 부가가치세 정기 확정신고 입력(1년 치). gross 가 붙은 금액은 모두 부가세를 포함한 공급대가다",
    **obj({
        "taxpayer_type": {"enum": ["simplified"]},
        "taxpayer": P["taxpayer"],
        "period": obj({"year": P["period"]["properties"]["year"],
                       "start": {**DATE, "description": "1월 1일이 아닐 때만(그해 개업일, 일반과세자에서 간이과세자로 바뀐 날)"},
                       "preliminary_filed": {"type": "boolean", "description": "7월에 예정신고를 했는지. 상반기에 세금계산서를 발급했으면 예정신고 의무가 있다"}},
                      ("year",)),
        "written_on": P["written_on"],
        "sales": obj({
            "by_industry": arr(obj({
                "business_type": text(30, "업태"), "business_item": text(50, "종목"), "industry_code": {"type": "string", "pattern": r"^\d{6}$"},
                "value_added_rate": {"enum": list(SLOTS), "description": RATE_HELP},
                "tax_invoices_gross": {**WON, "description": "세금계산서를 발급한 매출(공급가액+세액)"},
                "card_cash_gross": {**WON, "description": "신용카드·현금영수증 매출. 세금계산서도 끊은 금액은 뺀다"},
                "other_gross": {**WON, "description": "그 밖의 매출(순수 현금 등)"},
                "excluded_from_income": {**WON, "description": "위 매출 가운데 소득세 수입금액에서 빠지는 금액(고정자산 매각 등)"},
            }, ("business_type", "business_item", "industry_code", "value_added_rate")), "업종마다 한 줄. 주업종코드가 한 줄은 있어야 한다"),
            "tax_invoices": {**SALES["tax_invoices"], "description": "매출 세금계산서합계표. 영세율 세금계산서는 지원하지 않는다"},
            "card_cash": {**without(SALES["card_cash"], "supply", "tax"), "description": "신용카드매출전표등 발행금액 집계표"},
        }, ("by_industry",)),
        "exempt_sales": P["exempt_sales"],
        "purchases": obj({
            "tax_invoices": BUYS["tax_invoices"],
            "cards": without(BUYS["cards"], "fixed_assets"),
            "non_deductible": obj({"supply": WON, "tax": WON}, ("supply", "tax"), "tax_invoices 안에 든 공제받지 못할 매입(법 제39조)의 합계"),
        }),
        "credits": obj({
            "efiling": {"type": "boolean", "description": "본인이 직접 전자신고하는지. 공제액(최대 5,000원)은 납부할 세액에 맞춰 계산한다"},
            "card_sales": {**WON, "description": "신용카드매출전표등 발행세액공제. 율과 연간 한도를 직접 확인해 금액으로 넣는다"},
        }),
        "prepaid": obj({"preliminary_notice": {**WON, "description": "예정부과(고지)세액"}}),
        "refund_account": P["refund_account"],
        "premises": P["premises"],
    }, ("taxpayer_type", "taxpayer", "period", "written_on")),
}


def cut(n, over):
    """1원 미만은 0 쪽으로 버린다."""
    return n // over if n >= 0 else -(-n // over)


def months(start, end):
    """과세기간 개월수. 1개월 미만의 끝수는 1개월로 한다(법 제69조 제3항, 설명서 2193~2195줄)."""
    a, b = [int(start[k:k + n]) for k, n in ((0, 4), (4, 2), (6, 2))], [int(end[k:k + n]) for k, n in ((0, 4), (4, 2), (6, 2))]
    return (b[0] - a[0]) * 12 + b[1] - a[1] + (b[2] >= a[2])


def below_threshold(sales, start, end):
    return sales * 12 < EXEMPT_BELOW * months(start, end)


def payable(base, stock, below):
    """전자신고 세액공제를 빼기 전 납부할 세액. 기준세액 base 는 0 이하이거나 납부면제면 없는 것으로 본다(설명서 2207~2258줄)."""
    return (base if base > 0 and not below else 0) + stock


class Simplified(Filing):
    def __init__(self, data):
        problems = validate(data, SIMPLIFIED_SCHEMA)
        if problems:
            raise KrvatError(problems)
        year, sales = data["period"]["year"], data.get("sales", {})
        self.card = sales.get("card_cash")
        self.issued = sum(self.card["gross"].values()) if self.card else 0
        self.card_net = self.issued - (self.card or {}).get("invoiced_gross", 0)
        common = {k: data[k] for k in ("taxpayer", "written_on", "premises", "exempt_sales", "refund_account") if k in data}
        super().__init__({
            **common, "period": {"year": year, "half": 2, "stage": "final", "start": data["period"].get("start", f"{year}-01-01")},
            "sales": {**({"tax_invoices": sales["tax_invoices"]} if "tax_invoices" in sales else {}),
                      **({"card_cash": {**self.card, "supply": self.card_net, "tax": 0}} if self.card else {})},
            "purchases": {k: v for k, v in data.get("purchases", {}).items() if k != "non_deductible"}})
        self.input = data
        t = self.t
        self.rows = sales.get("by_industry") or [{"business_type": t["business_type"], "business_item": t["business_item"],
                                                  "industry_code": t["industry_code"], "value_added_rate": 15}]  # 무실적: 금액이 0 이라 율은 쓰이지 않는다
        self.industries = {r["industry_code"] for r in self.rows if any(r.get(k) for k in SALES_KINDS)}  # 매출이 있는 업종만 명세서를 요구한다(설명서 2427줄)

    def build(self):
        s_inv, b_inv = self.invoice_totals("sales"), self.invoice_totals("purchases")
        self.cards = self.card_totals()
        self.refuse(s_inv)
        g = self.main_form(s_inv, b_inv)
        self.head()
        self.records.append({"record": "I106000.17", "fields": g})
        self.income(g)
        self.credits(g)
        self.premises()
        self.card_sales()
        self.card_purchases()
        self.tax_invoices(s_inv, b_inv)
        if self.errors:
            raise KrvatError(self.errors)
        return self.records

    def refuse(self, s_inv):
        """간이과세자 신고가 아니거나, 설명서만으로 만들 수 없는 신고를 막는다."""
        p = self.input["period"]
        if self.t["entity"] != "individual":
            self.err("INPUT_INVALID", "간이과세자는 개인사업자만 될 수 있습니다(법 제61조).", "$.taxpayer.entity", got=self.t["entity"], expected="individual")
        if self.start[:4] != str(p["year"]):
            self.err("INPUT_INVALID", "과세기간 시작일이 신고하는 해 안에 있어야 합니다.", "$.period.start", got=p["start"], expected=p["year"])
        if p.get("preliminary_filed"):
            self.err("UNSUPPORTED", "7월에 예정신고를 한 간이과세자의 확정신고는 만들 수 없습니다. 예정신고 때 낸 합계표를 확정신고에 다시 넣는지 설명서에 없습니다.",
                     "$.period.preliminary_filed", fix="홈택스에서 직접 작성하세요.")
        elif s_inv["any"] and "preliminary_filed" not in p:
            self.err("INPUT_MISSING", "세금계산서를 발급했으면 7월에 예정신고를 했는지 알려 주어야 합니다.", "$.period.preliminary_filed",
                     fix="상반기(1~6월)에 세금계산서를 발급했으면 예정신고 의무가 있습니다(법 제66조 제3항).")
        if any(r["supply"] and not r["tax"] for r in [s_inv["e"], s_inv["ep"], s_inv["pp"], *s_inv["rows"]]):
            self.err("UNSUPPORTED", "세액이 0 인 매출 세금계산서(영세율)는 지원하지 않습니다.", "$.sales.tax_invoices", fix="영세율 매출이 있으면 홈택스에서 직접 작성하세요.")

    def head(self):
        super().head()
        # 설명서 1515~1560줄: 간이 확정신고는 자료구분 12, 종류코드 C03. 1년 과세기간의 '기'는 다른 서식의 「간이는 항상 1」(12890·15281줄)을 따른다.
        self.records[-1]["fields"] |= {"자료구분": "12", "서식코드": "I106000", "신고서종류코드": "C03", "과세기간_년기(월)": f"{self.p['year']}01"}

    def match(self, kind, got, expected, other):
        if got != expected:
            self.err("SALES_MISMATCH", f"업종별 매출의 {kind} 합계가 {other} 와 다릅니다(부가세 포함).", "$.sales.by_industry", got=got, expected=expected,
                     fix=f"차이 {expected - got:,}원이 어느 쪽에서 빠졌는지 확인하세요.")

    def main_form(self, s_inv, b_inv):
        sums = {k: sum(r.get(k, 0) for r in self.rows) for k in SALES_KINDS}
        self.match("tax_invoices_gross", sums["tax_invoices_gross"], s_inv["supply"] + s_inv["tax"], "sales.tax_invoices")
        self.match("card_cash_gross", sums["card_cash_gross"], self.card_net, "sales.card_cash 의 gross - invoiced_gross")
        g, base, out_tax = {}, sum(sums.values()), 0
        for rate, n in SLOTS.items():
            part = {k: sum(r.get(k, 0) for r in self.rows if r["value_added_rate"] == rate) for k in SALES_KINDS}
            amount = sum(part.values())
            tax = cut(amount * rate, 1000)  # 공급대가 × 부가가치율 × 10%(법 제63조 제2항)
            out_tax += tax
            if amount:
                g |= {f"과표과세부가가치율코드-{n}": SLOT_CODE[n], f"과표과세금액-{n}": amount, f"과표과세부가가치율-{n}": rate, f"과표과세세액-{n}": tax,
                      **{f"{name}-{n}": part[k] for k, name in SALES_KINDS.items()}}
        lost = self.input.get("purchases", {}).get("non_deductible", {"supply": 0, "tax": 0})
        for k in ("supply", "tax"):
            if abs(lost[k]) > abs(b_inv[k]):
                self.err("NON_DEDUCTIBLE_EXCEEDS", "공제받지 못할 매입이 매입 세금계산서 합계보다 큽니다.", f"$.purchases.non_deductible.{k}", got=lost[k],
                         expected=f"{b_inv[k]} 이하")
        bought = b_inv["supply"] + b_inv["tax"] + self.cards["supply"] + self.cards["tax"] - lost["supply"] - lost["tax"]
        in_credit = cut(bought * 5, 1000)  # 공급대가 × 0.5%(법 제63조 제3항 제1호, 서식 (15)란)
        c = self.input.get("credits", {})
        self.card_credit = c.get("card_sales", 0)
        if self.card_credit and not self.issued:
            self.err("CREDIT_NOT_ALLOWED", "카드·현금영수증 매출이 없는데 발행세액공제가 있습니다.", "$.credits.card_sales", got=self.card_credit)
        self.exempt = below_threshold(base, self.start, self.end)
        left = payable(out_tax - in_credit - self.card_credit, 0, self.exempt)
        self.efile = min(EFILING_CREDIT, left) if c.get("efiling") else 0
        credit = min(in_credit + self.card_credit + self.efile, out_tax)  # 서식 (24)란: (13)란 세액을 한도로(법 제63조 제6항)
        notice = self.input.get("prepaid", {}).get("preliminary_notice", 0)
        acct = self.input.get("refund_account", {})
        excluded = sum(r.get("excluded_from_income", 0) for r in self.rows)
        return g | {
            "과세표준금액": base, "산출세액": out_tax, "매입세금계산서등공제금액_21.7.1.이후": bought, "매입세금계산서등공제세액_21.7.1.이후": in_credit,
            "공제세액": credit, "예정부과(신고)세액": notice, "차감납부할세액(환급받을세액)": out_tax - credit - notice,
            "실차감납부할세액": left - self.efile - notice, "과세수입금액합계": base, "기타수입금액합계": excluded,
            "면세수입금액합계": sum(r["amount"] for r in self.input.get("exempt_sales", [])),
            "기한후(과세표준)여부": "N", "납부면제구분": "0", "영세율상호주의여부": "N",
            "은행코드(국세환급금)": acct.get("bank_code"), "계좌번호(국세환급금)": digits(acct.get("account_no", ""))}

    def income(self, g):
        t = self.t
        if t["industry_code"] not in {r["industry_code"] for r in self.rows}:
            self.err("MAIN_INDUSTRY_MISSING", "업종별 매출에 주업종코드가 한 줄은 있어야 합니다.", "$.sales.by_industry", expected=t["industry_code"])

        def put(code, amount, r=t):
            self.add("VAT.15", 자료구분="15", 서식코드="I106000", 수입금액종류구분코드=code, 업태명=r["business_type"], 종목명=r["business_item"],
                     업종코드=r["industry_code"], 수입금액=amount)

        for r in self.rows:
            put("01", sum(r.get(k, 0) for k in SALES_KINDS) - r.get("excluded_from_income", 0), r)
        for code, amount in (("02", g["기타수입금액합계"]), ("04", self.card_credit), ("07", self.efile)):  # 설명서 1992~2030줄
            if amount:
                put(code, amount)
        for r in self.input.get("exempt_sales", []):
            put("08", r["amount"], r)

    def credits(self, g):
        for code, amount, tax in (("310", 0, self.efile), ("421", self.issued, self.card_credit)):
            if tax:
                self.add("VAT.14", 자료구분="14", 서식코드="I106000", 공제감면코드=code, 등록일련번호=1, 공제감면금액=amount, 공제감면세액=tax)

    def card_purchases(self):
        self.p = {**self.p, "half": 1}  # 설명서 15281줄: 간이과세자의 반기구분은 '1' 로만
        super().card_purchases()


def build_simplified(data):
    """입력 dict → {"filename", "bytes", "records", "summary", "issues"}. filing.build_filing 과 같은 모양"""
    f = Simplified(data)
    records = f.build()
    raw = encode_file(records)
    g = next(r["fields"] for r in records if r["record"] == "I106000.17")
    return {
        "filename": f"{f.brn}{f.written}.102", "bytes": raw, "records": records,
        "issues": check_records([{"line": n, **r} for n, r in enumerate(records, 1)]),
        "summary": {"과세표준": g["과세표준금액"], "매출세액": g["산출세액"], "공제세액": g["공제세액"], "예정고지세액": g["예정부과(신고)세액"],
                    "차감납부할세액": g["차감납부할세액(환급받을세액)"], "납부의무면제": f.exempt, "실차감납부할세액": g["실차감납부할세액"]},
    }


def check_simplified(g, m):
    """checks.check_group 이 간이과세자 신고서(I106000.17)가 있을 때 부른다. 문제는 g.out 에 넣는다."""
    where = {"line": m["line"], "record": m["record"]}
    head = g.rows[0]["fields"]
    start, end = head.get("과세기간시작일자") or "", head.get("과세기간종료일자") or ""

    def v(name):
        return val(m, name)

    def both(name):
        return sum(v(f"{name}-{n}") for n in range(5, 10))

    def eq(name, expected, how, code="FORM_SUM", product=False):
        near = product and 0 < abs(v(name) - expected) < 10  # 끝수를 버리는 방법은 프로그램마다 다를 수 있다
        g.same(code, f"{name} 이(가) 계산과 다릅니다({how}).", v(name), expected, m, field=name, severity="warning" if near else "error")

    def warn(code, message, **kw):
        g.out.append(issue(code, message, severity="warning", **where, **kw))

    g.same("HEAD_MISMATCH", "간이과세자 신고서의 머리는 12I106000 이어야 합니다.", f"{head.get('자료구분')}{head.get('서식코드')}", "12I106000", g.rows[0])
    for rate, n in SLOTS.items():
        amount = v(f"과표과세금액-{n}")
        eq(f"과표과세금액-{n}", sum(v(f"{k}-{n}") for k in (*SALES_KINDS.values(), "매입자발행세금계산서금액")), "발급분별 금액의 합")
        eq(f"과표과세세액-{n}", cut(amount * rate, 1000), f"금액×{rate}%×10%", product=True)
        if amount:
            g.same("RATE_CODE", f"과표과세부가가치율-{n} 이(가) 맞지 않습니다.", float(v(f"과표과세부가가치율-{n}")), float(rate), m)
            g.same("RATE_CODE", f"과표과세부가가치율코드-{n} 이(가) 맞지 않습니다.", v(f"과표과세부가가치율코드-{n}"), SLOT_CODE[n], m)
    zero = v("과표영세율금액-세금계산서발급분") + v("과표영세율금액-기타")
    stock, tax = v("과표재고납부세액"), v("산출세액")
    eq("과세표준금액", sum(v(f"과표과세금액-{n}") for n in range(1, 10)) + zero, "(1)~(11) 금액의 합")
    eq("산출세액", sum(v(f"과표과세세액-{n}") for n in range(1, 10)) + stock, "(1)~(12) 세액의 합")
    eq("매입세금계산서등공제세액_21.7.1.이후", cut(v("매입세금계산서등공제금액_21.7.1.이후") * 5, 1000), "금액×0.5%", product=True)

    lines = {}
    for r in g.all("VAT.14"):
        code = r["fields"]["공제감면코드"]
        lines[code] = lines.get(code, 0) + val(r, "공제감면세액")
    if start >= "20210701" and (lines.get("230") or g.one("I102300.17")):  # 설명서 17478~17479줄
        g.out.append(issue("CREDIT_NOT_ALLOWED", "간이과세자는 2021년 7월 1일부터 의제매입세액공제를 받을 수 없습니다.", record="I102300.17"))
    efile = lines.get("310", 0)
    before = sum(v(f"{a}세액_{b}") for a in ("매입세금계산서등공제", "매입매입자발행") for b in ("21.6.30.이전", "21.7.1.이후")) + sum(
        lines.get(c, 0) for c in ("230", "321", "361", "420", "421"))
    if v("공제세액") == before + efile > tax:
        warn("CREDIT_LIMIT", "공제세액이 매출세액보다 큽니다. 서식 (24)란은 (13)란의 세액을 한도로 적습니다.", got=v("공제세액"), expected=tax)
    else:
        eq("공제세액", min(before + efile, tax), "(14)~(23) 의 합, 매출세액이 한도")
    minus = sum(v(n) for n in ("매입자납부특례기납부세액", "예정부과(신고)세액", "수시부과세액"))
    eq("차감납부할세액(환급받을세액)", tax - v("공제세액") - minus + v("가산세액세액합계"), "(가)-(나)-(다)-(라)-(마)+(바)")
    eq("가산세액세액합계", total(g.all("VAT.13"), "가산세액"), "가산세 레코드의 합")
    if len(start) == len(end) == 8 and (start + end).isdigit():
        left = payable(tax - stock - before, stock, below_threshold(v("과세표준금액"), start, end))
        eq("실차감납부할세액", left - efile + v("가산세액세액합계") - minus, "설명서의 실제납부할세액 계산. 4,800만원 미만이면 납부 면제")
        if efile > left:
            warn("CREDIT_LIMIT", "전자신고 세액공제가 납부할 세액보다 큽니다.", got=efile, expected=f"{max(0, left)} 이하")
    if v("매입자납부특례기납부금액") or v("매입자납부특례기납부세액"):  # 설명서 1897줄
        g.out.append(issue("FIXED_VALUE", "매입자납부특례 기납부 칸은 0 이어야 합니다.", expected=0, **where))
    if bool(m["fields"].get("은행코드(국세환급금)")) != bool(m["fields"].get("계좌번호(국세환급금)")):
        g.out.append(issue("REFUND_ACCOUNT", "은행코드와 계좌번호는 둘 다 있거나 둘 다 없어야 합니다.", **where))

    income = {}
    for r in g.all("VAT.15"):
        code = r["fields"]["수입금액종류구분코드"]
        income[code] = income.get(code, 0) + val(r, "수입금액")
    eq("과세수입금액합계", v("과세표준금액"), "(33)=(13)")
    for name, codes, how in (("과세수입금액합계", ("01", "02"), "수입금액 레코드 01+02"), ("기타수입금액합계", ("02",), "수입금액 레코드 02"),
                             ("면세수입금액합계", ("08", "14"), "수입금액 레코드 08+14"), ("면세기타수입금액합계", ("14",), "수입금액 레코드 14")):
        eq(name, sum(income.get(c, 0) for c in codes), how, "INCOME_MISMATCH")
    for code, credits, how in (("04", ("420", "421"), "신용카드 발행세액공제"), ("07", ("310", "321"), "전자신고·전자세금계산서 세액공제")):
        g.same("INCOME_MISMATCH", f"수입금액 레코드 {code} 이(가) {how}와 다릅니다.", income.get(code, 0), sum(lines.get(c, 0) for c in credits), m)
    known = {}
    for r in g.all("VAT.15"):
        for low, high, rate in KNOWN_RATES:
            if r["fields"]["수입금액종류구분코드"] == "01" and low <= (r["fields"].get("업종코드") or "") <= high:
                known[rate] = known.get(rate, 0) + val(r, "수입금액")
    for rate, amount in known.items():
        if amount > v(f"과표과세금액-{SLOTS[rate]}"):
            warn("RATE_GROUP", f"업종코드로 보면 부가가치율 {rate}% 인 매출이 신고서의 그 칸보다 큽니다.", got=v(f"과표과세금액-{SLOTS[rate]}"),
                 expected=f"{amount} 이상", fix="업종마다 부가가치율을 맞게 골랐는지 확인하세요.")

    def invoices(*ids):
        return sum(val(g.one(i), f"합계분_{c}") for i in ids for c in ("공급가액", "세액"))

    def attached(what, got, expected):
        near = 0 < abs(got - expected) < 10
        g.same("ATTACHMENT_SUM", f"신고서의 {what}이 첨부서류와 다릅니다(부가세 포함).", got, expected, m, severity="warning" if near else "error")

    attached("세금계산서 발급분", both("세금계산서발급금액") + v("과표영세율금액-세금계산서발급분"), invoices("TI.3", "TI.5"))
    issued, cards = g.one("I103400.17"), g.one("CARD.TL")
    if issued and not v("과표영세율금액-기타"):
        attached("카드·현금영수증 발행분", both("신용카드.현금영수증금액"), val(issued, "발행금액합계_과세매출분") - val(issued, "세금계산서교부금액(집계표)"))
    elif both("신용카드.현금영수증금액") and not issued:
        warn("ATTACHMENT_MISSING", "카드·현금영수증 매출이 있는데 발행금액등집계표(I103400.17)가 없습니다.")
    have = invoices("TI.4", "TI.6") + sum(-val(cards, n) if cards and cards["fields"].get(n + "_음수표시") == "-" else val(cards, n)
                                          for n in ("총공급가액", "총세액"))
    used = v("매입세금계산서등공제금액_21.7.1.이후")
    if used < have:
        warn("PURCHASES_NOT_CREDITED", "합계표·수령명세서보다 적은 금액만 공제받습니다.", got=used, expected=have, fix="차이가 공제받지 못할 매입이면 그대로 두세요.")
    else:
        attached("매입 공제 대상 금액", used, have)
    if any("701101" <= (r["fields"].get("업종코드") or "") <= "701700" for r in g.all("VAT.15")) and not g.one("I103600.17"):
        warn("ATTACHMENT_MISSING", "부동산임대업은 부동산임대공급가액명세서(I103600)를 함께 내야 합니다(시행규칙 제74조).")
