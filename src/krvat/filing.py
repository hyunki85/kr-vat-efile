"""사업자가 아는 숫자 → 일반과세자 정기신고·기한후신고·월별 조기환급신고 레코드.

합계와 세액은 여기서 계산하지만, 공제를 받을 수 있는지는 판단하지 않는다.
받은 숫자끼리 맞지 않으면 고치지 않고 오류로 돌려준다.
"""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal

from .checks import brn_ok, check_records, is_food, is_rental, needs_cash_sales, needs_premises
from .codec import encode_file
from .inputs import ZERO_OTHER_ACT, ZERO_VAT_ACT, validate
from .issues import KrvatError, issue
from .penalties import CODES, NO_FILING, late_payment, no_filing, relief_percent

ASSETS = {"buildings": "건물_구축물", "machinery": "기계장치", "vehicles": "차량운반구", "other": "기타감가상각"}
RATE_CODE = {"2/102": "2", "4/104": "4", "6/106": "6", "8/108": "8", "9/109": "F"}
EFILING_CREDIT = 5000
E_INVOICE_CREDIT = 200  # 한 건에 200원(설명서 8125줄)
CLUBS = {"552201", "552202", "552203", "552204", "552206"}  # 과세유흥장소(설명서 3107줄)


def digits(s):
    return "".join(c for c in s if c.isdigit())


def day(text):
    return date(int(text[:4]), int(text[4:6]), int(text[6:]))


def won(n):
    return f"{n:,}원"


def deemed_rates(code, corporation):
    """업종코드와 법인 여부 → 쓸 수 있는 의제매입 공제율(설명서 3102~3107줄, 부가세법 42조 1항의 표)"""
    if code in CLUBS:
        return {"2/102", "4/104"}  # 법은 2/102, 설명서는 4/104 라고 적고 있어 둘 다 받는다
    if is_food(code):
        return {"6/106"} if corporation else {"8/108", "9/109"}
    if "150000" <= code <= "389999":  # 제조업(설명서 1779줄부터의 업종코드 범위). 개인 과자점·도정·제분·떡방앗간은 6/106, 중소기업이 아닌 법인은 2/102
        return {"4/104", "2/102"} if corporation else {"4/104", "6/106"}
    return {"2/102"}


def head_of(text, size):
    """같은 주소를 더 좁은 칸에 옮길 때만 쓴다. 온전한 주소는 신고서 머리에 있다."""
    return text.encode("euc-kr", "ignore")[:size].decode("euc-kr", "ignore").rstrip()


class Filing:
    def __init__(self, data):
        problems = validate(data)
        if problems:
            raise KrvatError(problems)
        self.d, self.errors, self.warnings, self.records = data, [], [], []
        self.t, self.p = data["taxpayer"], data["period"]
        self.brn = digits(self.t["business_no"])
        self.final = self.p["stage"] == "final"
        self.sales, self.buys = data.get("sales", {}), data.get("purchases", {})
        self.late, self.early = self.p.get("filing") == "late", self.p.get("early_refund_month", 0)
        self.closing = self.final and not self.early  # 과세기간을 마감하는 확정신고. 월별 조기환급은 한도 정산이나 전자신고 공제가 없다
        y, first = self.p["year"], self.p["half"] == 1
        month = (6 if first else 12) if self.final else (3 if first else 9)
        self.end = f"{y}{month:02}{'31' if month in (3, 12) else '30'}"
        self.start = digits(self.p.get("start", "")) or f"{y}{'0101' if first else '0701'}"
        if self.early:  # 조기환급기간은 예정신고기간이나 과세기간 최종 3개월 가운데 매월 또는 매 2월(부가세법 시행령 107조 4항)
            self.start = digits(self.p.get("start", "")) or f"{y}{month - 2:02}01"
            month += self.early - 3
            self.end = f"{y}{month:02}{monthrange(y, month)[1]}"
        self.month = month
        self.written = digits(data["written_on"])
        self.dates()

    def err(self, code, msg, path, **kw):
        self.errors.append(issue(code, msg, path=path, **kw))

    def add(self, rid, **fields):
        self.records.append({"record": rid, "fields": {k: v for k, v in fields.items() if v is not None}})

    def warn(self, code, msg, path, **kw):
        self.warnings.append(issue(code, msg, severity="warning", path=path, **kw))

    def dates(self):
        """모양만 맞고 달력에 없는 날짜(2027-02-30)를 막는다. 날짜로 계산하기 전에 본다."""
        def walk(v, path):
            if isinstance(v, dict):
                for k, x in v.items():
                    walk(x, f"{path}.{k}")
            elif isinstance(v, list):
                for n, x in enumerate(v):
                    walk(x, f"{path}[{n}]")
            elif isinstance(v, str) and len(v) == 10 and v[4] == v[7] == "-" and digits(v) == v.replace("-", ""):
                try:
                    day(digits(v))
                except ValueError:
                    self.err("DATE", "달력에 없는 날짜입니다.", path, got=v)
        for k in ("period", "written_on", "sales", "penalties", "rentals"):
            walk(self.d.get(k), f"$.{k}")
        if self.errors:
            raise KrvatError(self.errors)

    def period(self):
        """설명서 1556~1563줄의 과세기간 범위와, 확정신고에서만 쓰는 값"""
        y, month = self.p["year"], self.month
        first = f"{y}{month - self.early + 1:02}01" if self.early else f"{y}{'0101' if self.p['half'] == 1 else '0701'}"
        if not first <= self.start <= self.end:
            self.err("PERIOD_RANGE", "과세기간 시작일이 신고하는 기간 밖입니다.", "$.period.start", got=self.start, expected=f"{first}~{self.end}")
        if self.written < self.end:
            self.err("WRITTEN_TOO_EARLY", "작성일이 과세기간이 끝나기 전입니다.", "$.written_on", got=self.written, expected=f"{self.end} 이후",
                     fix="기간이 끝난 뒤에 신고합니다. 과세기간 도중의 폐업 신고는 지원하지 않습니다.")
        if not self.closing and any(self.d.get("prepaid", {}).values()):
            self.err("INPUT_CONFLICT", "예정고지세액과 예정신고 미환급세액은 확정신고에서만 뺍니다.", "$.prepaid", fix="확정신고 때 넣으세요(부가세법 제49조 제2항).")
        if self.early and self.late:
            self.err("UNSUPPORTED", "월별 조기환급신고는 기한후신고를 할 수 없습니다.", "$.period.filing",
                     fix="25일을 넘겼으면 예정신고나 확정신고에 넣으세요(부가세법 시행령 제107조 제4항).")

    def build(self):
        self.period()
        s_inv, b_inv = self.invoice_totals("sales"), self.invoice_totals("purchases")
        g = self.main_form(s_inv, b_inv)
        self.head()
        self.records.append({"record": "I103200.17", "fields": g})
        self.income(g)
        self.credits(g)
        self.penalty_rows()
        self.premises()
        self.card_sales()
        self.zero_documents()
        self.deemed(write=True)
        self.cash_sales()
        self.card_purchases()
        self.non_deductible()
        self.tax_invoices(s_inv, b_inv)
        self.exempt_invoices()
        self.exports()
        self.fixed_assets()
        self.e_invoice_credit()
        self.zero_statement()
        self.rentals()
        if self.errors:
            raise KrvatError(self.errors)
        return self.records

    def head(self):
        t = self.t
        kind = ("C0" if self.final else "C1") + str(4 + self.early if self.early else 7)  # 설명서 1531~1549줄: 조기는 C05·C06, C15·C16
        self.add("HEAD", 자료구분="11", 서식코드="I103200", 납세자ID=self.brn, 세목코드="41", 신고구분코드="01" if self.final else "03",
                 신고구분상세코드="03" if self.late else "01", **{"과세기간_년기(월)": f"{self.p['year']}0{self.p['half']}"}, 신고서종류코드=kind,
                 사용자ID=t["hometax_id"], 납세자번호=digits(t["owner_id_no"]), **{"상호(법인명)": t["trade_name"], "성명(대표자명)": t["owner_name"]},
                 사업장소재지=t["business_address"], 사업장전화번호=t["business_phone"], 사업자주소=t.get("owner_address"),
                 업태명=t["business_type"], 종목명=t["business_item"], 업종코드=t["industry_code"], 과세기간시작일자=self.start,
                 과세기간종료일자=self.end, 작성일자=self.written, 보정신고구분="N", 사업자휴대전화=t.get("mobile"),
                 세무프로그램코드="9000", 전자메일주소=t.get("email"))

    # ── 신고서 본문 ──────────────────────────────────────────
    def invoice_totals(self, side):
        ti = self.d.get(side, {}).get("tax_invoices", {})
        zero = {"partners": 0, "count": 0, "supply": 0, "tax": 0}
        out = {"e": ti.get("electronic", zero), "ep": ti.get("electronic_individuals", zero), "p": zero,
               "pp": ti.get("paper_individuals", zero), "rows": ti.get("paper", []), "any": bool(ti),
               "has_paper": bool(ti.get("paper") or ti.get("paper_individuals")), "has_e": "electronic" in ti or "electronic_individuals" in ti}
        seen = set()
        for n, r in enumerate(out["rows"]):
            path = f"$.{side}.tax_invoices.paper[{n}]"
            no = digits(r["business_no"])
            if not brn_ok(no):
                self.err("BRN_INVALID", "거래처 사업자등록번호의 검증번호가 맞지 않습니다.", path + ".business_no", got=no, fix="번호를 다시 확인하세요.")
            if no in seen:
                self.err("PARTNER_DUPLICATE", "같은 거래처가 두 줄로 나뉘어 있습니다.", path + ".business_no", got=no, fix="한 줄로 합치세요.")
            seen.add(no)
        out["p"] = {"partners": len(out["rows"]), **{k: sum(r[k] for r in out["rows"]) for k in ("count", "supply", "tax")}}
        for k in ("supply", "tax"):
            out[k] = sum(out[x][k] for x in ("e", "ep", "p", "pp"))
        return out

    def main_form(self, s_inv, b_inv):
        cc, other = self.sales.get("card_cash", {}), self.sales.get("other", {})
        zero_inv, zero_etc = self.zero_rated(s_inv)
        out_amt = s_inv["supply"] + cc.get("supply", 0) + other.get("supply", 0) + zero_etc
        out_tax = s_inv["tax"] + cc.get("tax", 0) + other.get("tax", 0)
        self.tax_rate(s_inv, zero_inv, cc, other)
        fa = {k: sum(a[k] for a in self.buys.get("fixed_assets", {}).values()) for k in ("supply", "tax")}
        for k in ("supply", "tax"):
            if abs(fa[k]) > abs(b_inv[k]):
                self.err("ASSET_EXCEEDS_PURCHASES", "고정자산 금액이 매입 세금계산서 합계보다 큽니다.", f"$.purchases.fixed_assets.*.{k}",
                         got=fa[k], expected=f"{b_inv[k]} 이하", fix="고정자산은 매입 세금계산서 합계 안에 포함된 금액이어야 합니다.")
        self.cards = self.card_totals()
        self.deemed_tax, self.deemed_amt = self.deemed(write=False)
        self.deemed_rules(out_amt)
        etc_amt, etc_tax = self.cards["supply"] + self.deemed_amt, self.cards["tax"] + self.deemed_tax
        nd = {k: sum(r[k] for r in self.buys.get("non_deductible", [])) for k in ("count", "supply", "tax")}
        for k in ("supply", "tax"):
            if abs(nd[k]) > abs(b_inv[k]):
                self.err("NON_DEDUCTIBLE_EXCEEDS", "공제받지 못할 매입이 매입 세금계산서 합계보다 큽니다.", f"$.purchases.non_deductible[*].{k}", got=nd[k],
                         expected=f"{b_inv[k]} 이하", fix="불공제 매입도 매입 세금계산서 합계 안에 넣어야 합니다.")
        in_amt, in_tax = b_inv["supply"] + etc_amt, b_inv["tax"] + etc_tax
        net_in = in_tax - nd["tax"]
        due = out_tax - net_in
        c = self.d.get("credits", {})
        self.efile = EFILING_CREDIT if c.get("efiling") else 0
        if self.efile and not self.closing:
            self.err("CREDIT_NOT_ALLOWED", "전자신고 세액공제는 확정신고에서만 받을 수 있습니다.", "$.credits.efiling", fix="false 로 바꾸세요.")
        if self.efile and self.late:  # 설명서 2259~2260줄
            self.err("CREDIT_NOT_ALLOWED", "기한후신고는 전자신고 세액공제를 받을 수 없습니다.", "$.credits.efiling", fix="false 로 바꾸세요.")
        if self.efile and not out_amt and not in_amt:
            self.err("CREDIT_NOT_ALLOWED", "무실적 신고는 전자신고 세액공제를 받을 수 없습니다.", "$.credits.efiling", fix="false 로 바꾸세요.")
        self.card_credit = c.get("card_sales", 0)
        self.e_invoice = c.get("e_invoice", {})
        other_credit = self.efile + self.e_invoice.get("credit", 0)
        self.credit_rules(due)
        pre = self.d.get("prepaid", {})
        total = due - other_credit - self.card_credit - pre.get("preliminary_unrefunded", 0) - pre.get("preliminary_notice", 0)
        self.fines = self.penalties(total, zero_inv + zero_etc)
        fine = sum(p["amount"] for p in self.fines)
        total += fine
        early = "20" if zero_inv or zero_etc else "30" if fa["tax"] or self.cards["asset_tax"] else "10"
        if self.early and early == "10":
            self.err("EARLY_REFUND_NOT_ALLOWED", "월별 조기환급신고는 영세율 매출이나 고정자산 매입이 있어야 합니다.", "$.period.early_refund_month",
                     fix="부가가치세법 제59조 제2항. 재무구조개선계획에 따른 조기환급은 지원하지 않습니다.")
        decline = total < 0 and early != "10" and self.d.get("decline_early_refund", False)
        if decline and self.early:
            self.err("INPUT_CONFLICT", "월별 조기환급신고를 하면서 조기환급을 받지 않을 수는 없습니다.", "$.decline_early_refund", fix="둘 가운데 하나만 고르세요.")
        acct = self.d.get("refund_account")
        excluded = self.sales.get("excluded_from_income", 0)
        exempt = sum(r["amount"] for r in self.d.get("exempt_sales", []))
        ex = self.d.get("exempt_invoices", {})
        g = {
            "매출과세세금계산서발급금액": s_inv["supply"] - zero_inv, "매출과세세금계산서발급세액": s_inv["tax"],
            "매출과세카드현금발행금액": cc.get("supply", 0), "매출과세카드현금발행세액": cc.get("tax", 0),
            "매출과세기타금액": other.get("supply", 0), "매출과세기타세액": other.get("tax", 0),
            "매출영세율세금계산서발급금액": zero_inv, "매출영세율기타금액": zero_etc, "과세표준금액": out_amt, "산출세액": out_tax,
            "매입세금계산서수취일반금액": b_inv["supply"] - fa["supply"], "매입세금계산서수취일반세액": b_inv["tax"] - fa["tax"],
            "매입세금계산서수취고정자산금액": fa["supply"], "매입세금계산서수취고정자산세액": fa["tax"],
            "매입기타공제매입금액": etc_amt, "매입기타공제매입세액": etc_tax, "그밖의공제매입명세합계금액": etc_amt, "그밖의공제매입명세합계세액": etc_tax,
            "매입세액합계금액": in_amt, "매입세액합계세액": in_tax,
            "공제받지못할매입합계금액": nd["supply"], "공제받지못할매입합계세액": nd["tax"], "공제받지못할매입금액": nd["supply"],
            "공제받지못할매입세액": nd["tax"], "공제받지못할매입명세합계금액": nd["supply"], "공제받지못할매입명세합계세액": nd["tax"],
            "차감합계금액": in_amt - nd["supply"], "차감합계세액": net_in, "납부(환급)세액": due,
            "그밖의경감공제세액": other_credit, "그밖의경감공제명세합계세액": other_credit, "경감공제합계세액": other_credit + self.card_credit,
            "예정신고미환급세액": pre.get("preliminary_unrefunded", 0), "예정고지세액": pre.get("preliminary_notice", 0), "가산세액계": fine, "차감납부할세액": total,
            "과세표준명세수입금액제외금액": excluded, "과세표준명세합계수입금액": out_amt, "면세사업합계수입금액": exempt,
            "계산서교부금액": self.inv_sum(ex.get("sales")), "계산서수취금액": self.inv_sum(ex.get("purchases")),
            "환급구분코드": "ZZ" if total >= 0 else "10" if decline else early,  # 설명서 1677~1710줄
            "은행코드(국세환급금)": acct and acct["bank_code"], "계좌번호(국세환급금)": acct and digits(acct["account_no"]),
            "기한후(과세표준)여부": "Y" if self.late else "N", "실차감납부할세액": 0, "일반과세자구분": "0", "조기환급취소구분": "1" if decline else "0", "영세율상호주의여부": "N",
        }
        return {k: v for k, v in g.items() if v is not None}

    def tax_rate(self, s_inv, zero_inv, cc, other):
        """과세 매출의 세율은 10%(부가세법 30조). 끝수는 세금계산서 한 장에 1원, 건수를 모르는 매출은 5,000원에 1원꼴까지 봐준다."""
        count = sum(s_inv[k]["count"] for k in ("e", "ep", "p", "pp"))
        for key, supply, tax, slack in (("tax_invoices", s_inv["supply"] - zero_inv, s_inv["tax"], count),
                                        *((k, r.get("supply", 0), r.get("tax", 0), abs(r.get("supply", 0)) // 5000) for k, r in (("card_cash", cc), ("other", other)))):
            if abs(tax * 10 - supply) > (slack + 100) * 10:
                self.err("TAX_RATE", "매출 세액이 공급가액의 10%와 다릅니다.", f"$.sales.{key}", got=tax, expected=f"{supply // 10}(끝수 차이 {slack + 100}원까지)",
                         fix="영세율 매출은 sales.zero_rated 에, 면세 매출은 exempt_sales 에 넣으세요.")

    def credit_rules(self, due):
        """발행세액공제와 전자세금계산서 발급세액공제가 넘을 수 없는 선(부가세법 46조·47조). 받을 자격은 판단하지 않는다."""
        path, e = "$.credits", self.e_invoice
        if self.t["entity"] == "corporation":
            for k in ("card_sales", "e_invoice"):
                if self.d.get("credits", {}).get(k):
                    self.err("CREDIT_NOT_ALLOWED", "법인은 받을 수 없는 세액공제입니다.", f"{path}.{k}", fix="빼고 신고하세요.")
        if self.card_credit and sum(self.sales.get("card_cash", {}).get("gross", {}).values()) <= 0:
            self.err("CREDIT_NOT_ALLOWED", "카드·현금영수증 매출이 없는데 발행세액공제가 있습니다.", path + ".card_sales", got=self.card_credit)
        if e:
            if self.end > "20271231":  # 부가세법 47조 1항
                self.err("RULE_EXPIRED", "전자세금계산서 발급세액공제는 2027년 12월 31일 발급분까지만 확인된 규칙입니다.", path + ".e_invoice")
            top = max(0, min(e["count"] * E_INVOICE_CREDIT, e["limit"] - e.get("already_used", 0)))  # 설명서 8125~8126줄
            if e["credit"] > top:
                self.err("CREDIT_LIMIT", "전자세금계산서 발급세액공제가 한도보다 큽니다.", path + ".e_invoice.credit", got=e["credit"], expected=f"{top} 이하",
                         fix=f"발급 건수 × {E_INVOICE_CREDIT}원과 남은 한도(limit - already_used) 가운데 적은 금액까지입니다.")
        got, top = self.card_credit + e.get("credit", 0), max(0, due - self.efile)
        if got > top:
            self.err("CREDIT_LIMIT", "세액공제가 납부할 세액보다 큽니다.", path + (".card_sales" if self.card_credit else ".e_invoice.credit"), got=got,
                     expected=f"{top} 이하", fix="납부할 세액을 넘는 공제는 없는 것으로 봅니다(부가세법 제46조 제2항·제47조 제2항). 넘는 만큼 줄이세요.")

    def zero_rated(self, s_inv):
        """영세율 매출 → (세금계산서분, 기타분) 공급가액"""
        z = self.sales.get("zero_rated", {})
        inv, etc = (z.get(k, {}).get("supply", 0) for k in ("tax_invoices", "other"))
        for k in ("tax_invoices", "other"):
            if z.get(k, {}).get("tax"):
                self.err("ZERO_RATED_TAX", "영세율 매출의 세액은 0 이어야 합니다.", f"$.sales.zero_rated.{k}.tax", got=z[k]["tax"], expected=0,
                         fix="세액이 있는 매출은 과세 매출(tax_invoices·card_cash·other)에 넣으세요.")
        if inv > max(0, s_inv["supply"]):
            self.err("ZERO_RATED_EXCEEDS_INVOICES", "영세율 세금계산서 금액이 매출 세금계산서 합계보다 큽니다.", "$.sales.zero_rated.tax_invoices.supply", got=inv,
                     expected=f"{s_inv['supply']} 이하", fix="영세율 세금계산서는 sales.tax_invoices 합계 안에도 들어 있어야 합니다.")
        got = sum(z.get("by_law", {}).values())
        if got != inv + etc:
            self.err("ZERO_RATED_MISMATCH", "영세율매출명세서 합계가 영세율 매출과 다릅니다.", "$.sales.zero_rated.by_law", got=got, expected=inv + etc,
                     fix=f"차이 {won(inv + etc - got)}이 어느 근거의 매출인지 확인하세요.")
        return inv, etc

    def penalties(self, tax, zero):
        """가산세 레코드로 쓸 줄. tax 는 가산세를 더하기 전의 차감납부할세액이다."""
        p, path = self.d.get("penalties"), "$.penalties"
        if p is None:
            if self.late and (tax > 0 or zero):
                self.err("PENALTY_REQUIRED", "기한후신고인데 가산세가 없습니다.", path,
                         fix="late_filing 에 기한·신고일·납부일을 넣으세요. 가산세가 면제되면 {\"items\": []} 로 적으세요.")
            return []
        rows, late = list(p.get("items", [])), p.get("late_filing")
        for n, r in enumerate(rows):
            name, top = CODES[r["code"]]
            if top and r["amount"] * 1000 > r["base"] * top:
                self.err("PENALTY_RATE", f"{name} 가산세가 법정 최고율({top / 10:g}%)보다 큽니다.", f"{path}.items[{n}].amount", got=r["amount"],
                         expected=f"{r['base'] * top // 1000} 이하", fix="base 에는 가산세를 매기는 금액, amount 에는 가산세를 넣으세요.")
            if r["code"] in NO_FILING and not self.late:
                self.err("INPUT_CONFLICT", "무신고가산세는 기한후신고에만 있습니다.", f"{path}.items[{n}].code", got=r["code"], fix='period.filing 을 "late" 로 바꾸세요.')
        if (rows or late) and not self.final and not self.late:
            self.err("PENALTY_NOT_ALLOWED", "기한 안에 하는 예정신고에는 가산세를 적지 않습니다.", path, fix="확정신고 때 적으세요(부가세법 시행령 제90조 제1항).")
        if late and not self.late:
            self.err("INPUT_CONFLICT", "late_filing 은 기한후신고에만 씁니다.", path + ".late_filing", fix='period.filing 을 "late" 로 바꾸세요.')
        elif late:
            rows += self.late_rows(late, tax, zero, {r["code"] for r in rows})
        codes = [r["code"] for r in rows]
        for code in sorted({c for c in codes if codes.count(c) > 1}):
            self.err("PENALTY_DUPLICATE", f"{CODES[code][0]}({code}) 가산세가 두 번 있습니다.", path, got=code,
                     fix="같은 코드는 한 줄로 합치세요. late_filing 이 계산하는 코드는 items 에서 빼세요.")
        for code, has, what in (("B5100", self.late and self.sales.get("tax_invoices", {}).get("paper"), "매출 세금계산서합계표(종이분)"),
                                ("B7200", self.late and self.d.get("rentals"), "부동산임대공급가액명세서")):
            if has and code not in codes:
                self.warn("PENALTY_CHECK", f"{what}를 기한 뒤에 냅니다. {CODES[code][0]}({code}) 가산세가 붙는지 확인하세요.", path + ".items")
        return [r for r in rows if r["amount"]]

    def late_rows(self, late, tax, zero, given):
        path = "$.penalties.late_filing"
        due, filed, paid = (day(digits(late[k])) if k in late else None for k in ("due_date", "filed_on", "paid_on"))
        earliest = day(self.end) + timedelta(days=25)
        if due.weekday() >= 5 or due < earliest:
            self.err("DUE_DATE", "법정신고기한이 될 수 없는 날입니다.", path + ".due_date", got=str(due), expected=f"{earliest} 이후의 평일",
                     fix="과세기간이 끝난 뒤 25일이고, 그날이 토·일·공휴일이면 다음 평일입니다(국세기본법 제5조).")
            return []
        if digits(late["filed_on"]) < self.written:
            self.err("INPUT_CONFLICT", "신고일이 작성일보다 빠릅니다.", path + ".filed_on", got=str(filed), expected=f"{self.d['written_on']} 이후")
        if filed <= due:
            self.err("NOT_LATE", "신고일이 기한 안이라 기한후신고가 아닙니다.", path + ".filed_on", got=str(filed), expected=f"{due} 이후",
                     fix='period.filing 을 "regular" 로 바꾸세요.')
            return []
        if tax > 0 and not paid and "A9100" not in given:
            self.err("INPUT_MISSING", "납부지연가산세를 계산할 납부일이 없습니다.", path + ".paid_on", fix="세금을 낼 날을 넣거나, 계산한 금액을 items 에 A9100 으로 넣으세요.")
        year, half = self.p["year"], self.p["half"]
        final_due = None if self.final else date(year, 7, 25) if half == 1 else date(year + 1, 1, 25)
        out = []
        try:
            if tax > 0 or zero:
                relief = late["relief_percent"] if "relief_percent" in late else relief_percent(due, filed, final_due)
                out += no_filing(tax, zero, relief, late.get("fraudulent", False))
            if tax > 0 and paid:
                out += late_payment(tax, due, paid)
        except KrvatError as e:
            self.errors += e.issues
        return out

    def penalty_rows(self):
        for r in self.fines:
            self.add("VAT.13", 자료구분="13", 서식코드="I103200", 가산세코드=r["code"], 등록일련번호=1, 가산세금액=r["base"], 가산세액=r["amount"])

    @staticmethod
    def inv_sum(side):
        side = side or {}
        return side.get("electronic", {}).get("amount", 0) + sum(r["amount"] for r in side.get("paper", []))

    def income(self, g):
        t, base = self.t, g["과세표준금액"]
        excluded = self.sales.get("excluded_from_income", 0)
        rows = self.sales.get("by_industry") or [{"business_type": t["business_type"], "business_item": t["business_item"],
                                                  "industry_code": t["industry_code"], "amount": base - excluded}]
        got = sum(r["amount"] for r in rows) + excluded
        if got != base:
            self.err("INCOME_MISMATCH", "업종별 수입금액 합계가 과세표준과 다릅니다.", "$.sales.by_industry", got=got, expected=base,
                     fix=f"차이 {base - got:,}원을 업종별 금액이나 excluded_from_income 에서 맞추세요.")
        if t["industry_code"] not in {r["industry_code"] for r in rows}:
            self.err("MAIN_INDUSTRY_MISSING", "업종별 수입금액에 주업종코드가 한 줄은 있어야 합니다.", "$.sales.by_industry", expected=t["industry_code"])
        self.industries = {r["industry_code"] for r in rows if r["amount"]}  # 매출이 있는 업종만 명세서를 요구한다(설명서 2427줄)
        main = {"업태명": t["business_type"], "종목명": t["business_item"], "업종코드": t["industry_code"]}

        def put(code, amount, who=main):
            self.add("VAT.15", 자료구분="15", 서식코드="I103200", 수입금액종류구분코드=code, 수입금액=amount, **who)

        def who(r):
            return {"업태명": r["business_type"], "종목명": r["business_item"], "업종코드": r["industry_code"]}

        for r in rows:
            put("01", r["amount"], who(r))
        if excluded:
            put("02", excluded)
        if self.card_credit:
            put("04", self.card_credit)
        if g["그밖의경감공제세액"]:
            put("07", g["그밖의경감공제세액"])
        for r in self.d.get("exempt_sales", []):
            put("08", r["amount"], who(r))

    def credits(self, g):
        def put(code, amount, tax):
            if amount or tax:
                self.add("VAT.14", 자료구분="14", 서식코드="I103200", 공제감면코드=code, 등록일련번호=1, 공제감면금액=amount, 공제감면세액=tax)

        c = self.cards
        put("211", c["supply"] - c["asset_supply"], c["tax"] - c["asset_tax"])
        put("212", c["asset_supply"], c["asset_tax"])
        put("230", self.deemed_amt, self.deemed_tax)
        put("310", 0, self.efile)
        put("321", 0, self.e_invoice.get("credit", 0))
        put("410", sum(self.sales.get("card_cash", {}).get("gross", {}).values()) if self.card_credit else 0, self.card_credit)

    # ── 첨부서류 ────────────────────────────────────────────
    def premises(self):
        p = self.d.get("premises")
        if not p:
            if needs_premises(self.industries):
                self.err("PREMISES_REQUIRED", "음식·숙박·일부 서비스업은 사업장현황명세서가 없으면 홈택스에서 오류가 납니다.", "$.premises",
                         fix="자가 여부, 탁자·의자 수, 종업원 수 등을 premises 에 넣으세요.")
            return
        m = p.get("monthly_thousand_won", {})
        yn = None if "parking" not in p else "Y" if p["parking"] else "N"
        self.add("I104400.14", 자료구분="14", 서식코드="I104400", 자가타가구분="01" if p["owned"] else "02", 사업장대지=p.get("land_m2", 0),
                 사업장건물_지하=p.get("floors_below", 0), 사업장건물_지상=p.get("floors_above", 0), 사업장건물바닥면적=p.get("floor_area_m2", 0),
                 사업장건물연면적=p.get("total_area_m2", 0), 객실수=p.get("rooms", 0), 탁자수=p["tables"], 의자수=p["chairs"], **{"주차장(유,무)": yn},
                 종업원수=p["employees"], **{"차량수(승용차)": p.get("cars", 0), "차량수(화물차)": p.get("trucks", 0)}, 월기준="06" if self.p["half"] == 1 else "12",
                 보증금=m.get("deposit", 0), 월세=m.get("rent", 0), 전기_가스료=m.get("electricity_gas", 0), 수도료=m.get("water", 0),
                 인건비=m.get("labor", 0), 기타경비=m.get("other", 0),
                 월기본경비계=sum(m.get(k, 0) for k in ("rent", "electricity_gas", "water", "labor", "other")))

    def card_sales(self):
        cc = self.sales.get("card_cash")
        if not cc:
            return
        path, kinds = "$.sales.card_cash", ("card", "cash_receipt", "prepaid")
        parts = {n: [cc.get(n, {}).get(k, 0) for k in kinds] for n in ("gross", "exempt", "tips")}
        want = sum(parts["gross"]) - cc.get("invoiced_gross", 0)
        if cc["supply"] + cc["tax"] != want:
            self.err("CARD_SALES_MISMATCH", "카드·현금영수증 매출의 공급가액+세액이 발행금액과 다릅니다.", path, got=cc["supply"] + cc["tax"], expected=want,
                     fix="supply + tax = gross 합계 - invoiced_gross 가 되어야 합니다.")
        col = [sum(parts[n][k] for n in parts) for k in range(3)]
        f = {"전체발행금액_합계": sum(col), "신용카드등발행금액_합계": col[0], "현금영수증발행금액_합계": col[1], "직불․기명식선불전자지급수단_합계": col[2]}
        for n, name in (("gross", "과세매출분"), ("exempt", "면세매출분"), ("tips", "봉사료")):
            f[f"발행금액합계_{name}"] = sum(parts[n])
            f[f"신용카드등발행금액_{name}"], f[f"현금영수증발행금액_{name}"], f[f"직불․기명식선불전자지급수단_{name}"] = parts[n]
        self.add("I103400.17", 자료구분="17", 서식코드="I103400", **f, **{"세금계산서교부금액(집계표)": cc.get("invoiced_gross", 0)})

    def e_invoice_credit(self):
        e = self.e_invoice
        if e:
            self.add("I103100.17", 자료구분="17", 서식코드="I103100", 전자세금계산서발급건수=e["count"], 공제가능세액=e["count"] * E_INVOICE_CREDIT,
                     해당공제세액=e["credit"], 기공제세액=e.get("already_used", 0), 해당과세기간공제한도액=e["limit"],
                     직전기3억미만개인사업자여부="Y" if e["small_business"] else "N")

    def cash_sales(self):
        if any(needs_cash_sales(c) for c in self.industries) and "B7100" not in {r["code"] for r in self.fines}:
            self.err("UNSUPPORTED", "이 업종은 현금매출명세서(I103700)를 내야 하는데 자동으로 만들지 못합니다.", "$.sales.by_industry",
                     fix="홈택스에서 직접 작성하세요(설명서 7029줄). 명세서를 내지 않고 가산세(B7100)를 적는 신고만 만들 수 있습니다.")

    def deemed_rules(self, out_amt):
        d, path = self.buys.get("deemed_input"), "$.purchases.deemed_input"
        if not d:
            return
        codes = {self.t["industry_code"], *(r["industry_code"] for r in self.sales.get("by_industry", []))}
        allowed = set().union(*(deemed_rates(c, self.t["entity"] == "corporation") for c in codes))
        if d["rate"] not in allowed:
            self.err("DEEMED_RATE", "업종과 법인 여부에 맞지 않는 의제매입 공제율입니다.", path + ".rate", got=d["rate"], expected=" 또는 ".join(sorted(allowed)))
        if d["rate"] == "9/109" and self.end > "20261231":  # 부가세법 42조 1항의 표: 2026년 12월 31일까지
            self.err("RULE_EXPIRED", "공제율 9/109 는 2026년 12월 31일까지만 확인된 값입니다.", path + ".rate", fix="연장된 법이 시행됐는지 확인하고 krvat 을 새 판으로 바꾸세요.")
        base = d.get("sales_base")
        if d["rate"] == "9/109" and self.closing and base and sum(base.values()) > 200_000_000:  # 같은 표: 과세표준 2억원 이하
            self.warn("DEEMED_RATE", "과세표준이 2억원을 넘으면 공제율은 9/109 가 아니라 8/108 입니다.", path + ".rate", got=sum(base.values()))
        if self.closing and base:
            whole = int(self.start[4:6]) < self.month - 2  # 예정신고 기간까지 한꺼번에 신고하면 예정분도 이 신고서의 과세표준 안에 있다
            got = base["final"] + (base["preliminary"] if whole else 0)
            if got > out_amt:
                self.err("DEEMED_BASE", "의제매입 과세표준이 신고서의 과세표준보다 큽니다.", path + ".sales_base", got=got, expected=f"{out_amt} 이하",
                         fix="예정신고를 따로 했으면 period.start 를 확정신고 기간의 첫날로 넣으세요.")

    def deemed(self, write):
        d = self.buys.get("deemed_input")
        if not d:
            return 0, 0
        path = "$.purchases.deemed_input"
        up = int(d["rate"].split("/")[0])
        zero = {"partners": 0, "count": 0, "amount": 0}
        inv, card = d.get("by_invoice", zero), d.get("by_card", zero)
        tax = {k: v["amount"] * up // (100 + up) for k, v in (("inv", inv), ("card", card))}
        amount = inv["amount"] + card["amount"]
        code, f = RATE_CODE[d["rate"]], {}
        credit = sum(tax.values())
        if self.closing:
            base = d.get("sales_base")
            if not base:
                if write:
                    self.err("INPUT_MISSING", "확정신고의 의제매입세액에는 과세표준이 필요합니다.", path + ".sales_base")
                return credit, amount
            total = base["preliminary"] + base["final"]
            limit_code, percent = self.deemed_limit(total, d["rate"])
            limit = total * percent // 100
            amt = min(limit, amount)
            gross_credit = amt * up // (100 + up)
            done = d.get("already_claimed", {})
            already = done.get("preliminary", 0) + done.get("monthly", 0)
            credit = gross_credit - already
            f = {"과세표준_예정분": base["preliminary"], "과세표준_확정분": base["final"], "과세표준_합계": total, "대상액한도계산_한도율": limit_code,
                 "대상액한도계산_한도액": limit, "당기매입액": amount, "공제대상금액": amt, "공제대상세액_공제율": code, "공제대상세액_공제대상세액": gross_credit,
                 "이미공제받은세액_예정신고분": done.get("preliminary", 0), "이미공제받은세액_월별조기분": done.get("monthly", 0), "이미공제받은세액_합계": already,
                 "공제(납부)할세액": credit}
        if write:
            for who, v, tx in (("계산서", inv, tax["inv"]), ("신용카드", card, tax["card"])):
                f |= {f"거래처수_{who}": v["partners"], f"매입건수_{who}": v["count"], f"매입금액_{who}": v["amount"], f"매입의제매입세액_{who}": tx,
                      f"공제율구분_{who}": code if v["amount"] else None}
            self.add("I102300.17", 자료구분="17", 서식코드="I102300", 거래처수_합계=inv["partners"] + card["partners"],
                     매입건수_합계=inv["count"] + card["count"], 매입금액_합계=amount, 공제율구분_합계=code, 매입의제매입세액_합계=sum(tax.values()), **f)
        return credit, amount  # 신고서 (46)란 금액은 한도를 매기기 전의 매입가액이다(시행규칙 별지 제21호서식)

    def deemed_limit(self, total, rate):
        """설명서 의제매입세액공제신고서 26번: 2027-12-31 까지의 한도율."""
        if self.end > "20271231":
            self.err("RULE_EXPIRED", "의제매입 한도율은 2027년 12월 31일까지만 확인된 값입니다.", "$.period", fix="새 파일설명서로 서식을 갱신하세요.")
        if self.t["entity"] == "corporation":
            return "3", 50
        if is_food(self.t["industry_code"]) or rate in ("8/108", "9/109"):  # 주업종이 아니어도 이 율은 음식점업에만 있다
            return ("6", 75) if total <= 100_000_000 else ("5", 70) if total <= 200_000_000 else ("4", 60)
        return ("5", 65) if total <= 200_000_000 else ("4", 55)

    def card_totals(self):
        c = self.buys.get("cards", {})
        rows = [c[k] for k in ("business_card", "cash_receipt", "freight_card") if k in c] + c.get("other_cards", [])
        fa = {k: sum(a[k] for a in c.get("fixed_assets", {}).values()) for k in ("supply", "tax")}
        out = {k: sum(r[k] for r in rows) for k in ("count", "supply", "tax")}
        for k in ("supply", "tax"):
            if abs(fa[k]) > abs(out[k]):
                self.err("ASSET_EXCEEDS_PURCHASES", "카드로 산 고정자산이 카드 매입 합계보다 큽니다.", f"$.purchases.cards.fixed_assets.*.{k}", got=fa[k],
                         expected=f"{out[k]} 이하", fix="고정자산은 카드 매입 합계 안에 포함된 금액이어야 합니다.")
        return {**out, "asset_supply": fa["supply"], "asset_tax": fa["tax"]}

    def card_purchases(self):
        c = self.buys.get("cards")
        if not c:
            return
        t = self.t
        base = {"귀속년도": str(self.p["year"]), "반기구분": str(self.p["half"]), "반기내월순번": str((self.month - 1) % 6 + 1),
                "수취자(제출자)사업자등록번호": self.brn}
        self.add("CARD.HL", 레코드구분="HL", **base, **{"상호(법인명)": t["trade_name"], "성명(대표자)": t["owner_name"],
                                                "주민(법인)등록번호": digits(t["owner_id_no"])}, 제출일자=self.written)
        n = 0

        def put(kind, r, card=None, supplier=None):
            nonlocal n
            n += 1
            self.add("CARD.DL", 레코드구분="DL", **base, 카드구분=kind, 카드회원번호=card, **{"공급자(가맹점)사업자등록번호": supplier}, 거래건수=r["count"],
                     공급가액_음수표시="-" if r["supply"] < 0 else None, 공급가액=abs(r["supply"]), 세액_음수표시="-" if r["tax"] < 0 else None, 세액=abs(r["tax"]))

        seen = set()
        for i, r in enumerate(c.get("other_cards", [])):
            no = digits(r["supplier_business_no"])
            key = digits(r["card_no"]), no
            if key in seen:  # 설명서 15394줄: 카드번호별 가맹점별로 합친다
                self.err("CARD_DUPLICATE", "같은 카드와 같은 가맹점이 두 줄로 나뉘어 있습니다.", f"$.purchases.cards.other_cards[{i}]", got=no, fix="한 줄로 합치세요.")
            seen.add(key)
            if not brn_ok(no):
                self.err("BRN_INVALID", "가맹점 사업자등록번호의 검증번호가 맞지 않습니다.", f"$.purchases.cards.other_cards[{i}].supplier_business_no", got=no)
            put("1", r, digits(r["card_no"]), no)
        for kind, key in (("2", "cash_receipt"), ("3", "freight_card"), ("4", "business_card")):
            if key in c:
                put(kind, c[key])
        s = self.cards
        self.add("CARD.TL", 레코드구분="TL", **base, DATA건수=n, 총거래건수=s["count"], 총공급가액_음수표시="-" if s["supply"] < 0 else None,
                 총공급가액=abs(s["supply"]), 총세액_음수표시="-" if s["tax"] < 0 else None, 총세액=abs(s["tax"]))

    def non_deductible(self):
        rows = self.buys.get("non_deductible")
        if not rows:
            return
        reasons = [r["reason"] for r in rows]
        for x in sorted({x for x in reasons if reasons.count(x) > 1}):  # 설명서 5495줄: 불공제사유마다 한 줄
            self.err("REASON_DUPLICATE", "같은 불공제 사유가 두 줄로 나뉘어 있습니다.", "$.purchases.non_deductible", got=x, fix="한 줄로 합치세요.")
        s = {k: sum(r[k] for r in rows) for k in ("count", "supply", "tax")}
        self.add("I103300.17", 자료구분="17", 서식코드="I103300", 매수합계_세금계산서=s["count"], 공급가액합계_세금계산서=s["supply"], 매입세액합계_세금계산서=s["tax"])
        for r in sorted(rows, key=lambda r: r["reason"]):
            self.add("I103300.18", 자료구분="18", 서식코드="I103300", 불공제사유구분=r["reason"], 세금계산서매수=r["count"], 공급가액=r["supply"], 매입세액=r["tax"])

    def tax_invoices(self, s_inv, b_inv):
        if not (s_inv["any"] or b_inv["any"]):
            return
        t = self.t
        self.add("TI.7", 자료구분="7", 보고자등록번호=self.brn, 보고자상호=t["trade_name"], 보고자성명=t["owner_name"], 보고자사업장소재지=head_of(t["business_address"], 45),
                 거래기간=self.start[2:] + self.end[2:], 작성일자=self.end[2:])
        for inv, data, paper, elec in ((s_inv, "1", "3", "5"), (b_inv, "2", "4", "6")):
            if not inv["any"]:
                continue
            for n, r in enumerate(inv["rows"], 1):
                self.add(f"TI.{data}", 자료구분=data, 보고자등록번호=self.brn, 일련번호=n, 거래자등록번호=digits(r["business_no"]), 거래자상호=r.get("name"),
                         세금계산서매수=r["count"], 공란수=0, 공급가액=r["supply"], 세액=r["tax"],
                         **({"주류여부": int(r.get("liquor", False)), "권번호": 7501} if data == "1" else {"신고자주류코드(도매)": 0, "권번호": 8501}))
            if inv["has_paper"]:
                self.total_row(paper, inv["p"], inv["pp"])
            if inv["has_e"]:
                self.total_row(elec, inv["e"], inv["ep"])

    def total_row(self, rid, biz, person):
        from .spec import load_spec
        cols = [f["name"] for f in load_spec()["records"][f"TI.{rid}"]["fields"] if f["name"] not in ("자료구분", "보고자등록번호", "공란")]
        both = {k: biz[k] + person[k] for k in biz}
        values = [part[k] for part in (both, biz, person) for k in ("partners", "count", "supply", "tax")]
        self.records.append({"record": f"TI.{rid}", "fields": {"자료구분": rid, "보고자등록번호": self.brn, **dict(zip(cols, values, strict=True))}})

    def exempt_invoices(self):
        ex = self.d.get("exempt_invoices")
        if not ex:
            return
        t = self.t
        self.add("INV.A", 레코드구분="A", 제출년월일=self.written, 제출자구분="3" if t["entity"] == "individual" else "2", 사업자등록번호=self.brn,
                 **{"법인명(상호)": t["trade_name"], "주민(법인)등록번호": digits(t["owner_id_no"]), "대표자(성명)": t["owner_name"],
                    "소재지(주소)": t["business_address"]}, 전화번호=digits(t["business_phone"]), 제출건수계=1, 사용한한글코드종류=101)
        self.add("INV.B", 레코드구분="B", 일련번호=1, 사업자등록번호=self.brn, **{"법인명(상호)": t["trade_name"], "대표자(성명)": t["owner_name"],
                 "사업장소재지(주소)": t["business_address"]})
        who = {"기구분": str(self.p["half"]), "신고구분": "2" if self.final else "1", "사업자등록번호": self.brn}
        when = {"귀속년도": self.p["year"], "거래기간시작년월일": self.start, "거래기간종료년월일": self.end, "작성일자": self.written}
        for side, kind, word in (("sales", "17", "매출"), ("purchases", "18", "매입")):
            v = ex.get(side)
            if not v:
                continue
            paper = v.get("paper", [])
            money = "매출(수입)금액" if kind == "17" else "매입금액"
            base = {"자료구분": int(kind), "일련번호": 1, **who, **when}
            self.exempt_total(f"INV.C{kind}", base, word, money, len(paper), sum(r["count"] for r in paper), sum(r["amount"] for r in paper))
            for n, r in enumerate(paper, 1):
                no = digits(r["business_no"])
                if not brn_ok(no):
                    self.err("BRN_INVALID", "거래처 사업자등록번호의 검증번호가 맞지 않습니다.", f"$.exempt_invoices.{side}.paper[{n - 1}].business_no", got=no)
                self.records.append({"record": f"INV.D{kind}", "fields": {
                    "레코드구분": "D", "자료구분": int(kind), "일련번호": n, **who, f"{word}처사업자등록번호": no, f"{word}처법인명(상호)": r.get("name"),
                    "계산서매수": r["count"], f"{money}음수표시": int(r["amount"] < 0), money: abs(r["amount"])}})
            e = v.get("electronic", {"partners": 0, "count": 0, "amount": 0})
            self.exempt_total(f"INV.E{kind}", base, word, money, e["partners"], e["count"], e["amount"])

    def exempt_total(self, rid, base, word, money, partners, count, amount):
        f = {"레코드구분": rid[4], **base, f"{word}처수합계": partners, "계산서매수합계": count, f"{money}합계음수표시": int(amount < 0), f"{money}합계": abs(amount)}
        if word == "매출":
            b = "사업자등록번호발행분"
            f |= {f"{b}매출처수": partners, f"{b}계산서매수": count, f"{b}{money}음수표시": int(amount < 0), f"{b}{money}": abs(amount)}
        if rid == "INV.E18":  # 이 서식만 칸 이름이 다르다
            f["제출의무자(사업자)사업자등록번호"] = f.pop("사업자등록번호")
        self.records.append({"record": rid, "fields": f})

    def zero_documents(self):
        seq = {}
        for r in self.sales.get("zero_rated", {}).get("documents", []):
            why = r["reason"]
            seq[why] = seq.get(why, 0) + 1  # 설명서 2607줄: 제출사유코드가 다르면 000001 부터
            self.add("I105800.17", 자료구분="17", 서식코드="I105800", 제출사유코드=why, 제출사유=r["reason_text"], 일련번호=f"{seq[why]:06}", 서류명=r["name"],
                     발급자=r["issuer"], 발급일자=digits(r["issued_on"]), 선적일자=digits(r["shipped_on"]), 수출통화코드=r["currency"], 환율=r["rate"],
                     **{"당기제출금액(외화)": r["submitted_foreign"], "당기제출금액(원화)": r["submitted_won"], "당기신고해당분(외화)": r["current_foreign"],
                        "당기신고해당분(원화)": r["current_won"]})

    def exports(self):
        """수출실적명세서. 금액이 음수인 줄은 서식 정의(EXP.C)의 음수 표기가 확인될 때까지 받지 않는다."""
        z = self.sales.get("zero_rated", {})
        x = z.get("exports")
        if not x:
            return
        t, path, goods = self.t, "$.sales.zero_rated.exports", x.get("goods", [])
        other = x.get("other", {"count": 0, "foreign": "0", "won": 0})
        kinds = {"재화": (len(goods), sum(Decimal(r["foreign"]) for r in goods), sum(r["won"] for r in goods)),
                 "기타": (other["count"], Decimal(other["foreign"]), other["won"])}
        whole = [a + b for a, b in zip(*kinds.values())]
        limit = z.get("other", {}).get("supply", 0)
        if whole[2] > limit:
            self.err("EXPORTS_EXCEED_SALES", "수출실적명세서의 원화 합계가 영세율 기타 매출보다 큽니다.", path, got=whole[2], expected=f"{limit} 이하",
                     fix="수출 금액은 sales.zero_rated.other.supply 안에 들어 있어야 합니다.")
        months = int(self.end[4:6]) - int(self.start[4:6]) + 1
        who = {"수출신고년월(귀속년월)": self.end[:6], "신고구분": str(min(months, 4)), "사업자등록번호": self.brn}
        self.add("EXP.A", 자료구분_표지="A", **who, **{"법인명(상호)": t["trade_name"], "성명(대표자명)_수출": t["owner_name"]},
                 사업장소재지_수출=head_of(t["business_address"], 45), 업태명_수출=head_of(t["business_type"], 17), 종목명_수출=head_of(t["business_item"], 25),
                 거래기간=self.start + self.end, 작성일자=self.written)
        f = {"건수합계_수출": whole[0], "외화금액_합계": str(whole[1]), "원화금액_합계": whole[2]}
        for k, (count, foreign, amount) in kinds.items():
            f |= {f"건수_{k}": count, f"외화금액_{k}": str(foreign), f"원화금액_{k}": amount}
        self.add("EXP.B", 자료구분_합계="B", **who, **f)
        for n, r in enumerate(goods, 1):
            value = Decimal(r["foreign"]) * Decimal(r["rate"])
            if all(abs(r["won"] - v) > 10 + Decimal(r["foreign"]) / 1000 for v in (value, value / 100)):  # 엔화는 100엔에 대한 환율로 적기도 한다
                self.warn("EXPORT_AMOUNT", "원화금액이 외화금액 × 환율과 다릅니다.", f"{path}.goods[{n - 1}].won", got=r["won"], expected=str(int(value)),
                          fix="선적일 전에 원화로 바꾼 금액이면 그대로 두세요(부가세법 시행령 제59조).")
            self.add("EXP.C", 자료구분_자료="C", **who, 수출일련번호=f"{n:07}", 수출신고번호=r["declaration_no"].replace("-", ""),
                     **{"선적(기)일자": digits(r["shipped_on"])}, 수출통화코드=r["currency"], 환율=r["rate"], 외화금액=r["foreign"], 원화금액=r["won"])

    def zero_statement(self):
        laws = self.sales.get("zero_rated", {}).get("by_law")
        if not laws:
            return
        a, b = (sum(laws.get(k, 0) for k in keys) for keys in (ZERO_VAT_ACT, ZERO_OTHER_ACT))
        self.add("I104000.17", 자료구분="17", 서식코드="I104000", **{(ZERO_VAT_ACT | ZERO_OTHER_ACT)[k]: v for k, v in laws.items()},
                 부가세법에따른합계=a, 조특법및그밖의법률에따른합계=b, 영세율적용공급실적총합계=a + b)

    def rentals(self):
        r = self.d.get("rentals")
        if not r:
            if any(is_rental(c) for c in self.industries):
                self.err("RENTALS_REQUIRED", "부동산임대업은 부동산임대공급가액명세서가 없으면 홈택스에서 오류가 납니다.", "$.rentals",
                         fix="임차인별 면적·보증금·월세를 rentals 에 넣으세요.")
            return
        rate = r.get("deposit_rate")
        if rate is None:
            if self.end > "20261231":
                self.err("RULE_EXPIRED", "간주임대료 이자율 3.1%는 2026년 과세기간까지만 확인한 값입니다.", "$.rentals.deposit_rate",
                         fix="부가가치세법 시행규칙 제47조의 이자율을 확인해 직접 넣으세요.")
            rate = "3.1"  # 시행규칙 47조 1,000분의 31(2025.3.21 개정), 설명서 4702줄 「2025년 귀속 분부터는 3.1%」
        year, rows = self.p["year"], []
        of_year = 366 if monthrange(year, 2)[1] == 29 else 365
        for n, u in enumerate(r["units"]):
            path = f"$.rentals.units[{n}]"
            begin, end = digits(u.get("moved_in", "")) or self.start, digits(u.get("moved_out", "")) or self.end
            if not self.start <= begin <= end <= self.end:
                self.err("RENTAL_PERIOD", "입주일·퇴거일이 신고 기간 밖이거나 순서가 바뀌었습니다.", path, got=f"{begin}~{end}", expected=f"{self.start}~{self.end} 안",
                         fix="신고 기간 전부터 살았거나 계속 살면 그 날짜는 빼세요.")
                continue
            if "changed_on" in u and not ("moved_in" in u and "moved_out" in u):
                self.err("INPUT_MISSING", "갱신일을 넣으면 입주일과 퇴거일도 넣어야 합니다.", path, fix="갱신일이 입주일, 과세기간 종료일이나 퇴거일이 퇴거일입니다.")
            no = digits(u["tenant_no"])
            if len(no) == 10 and not brn_ok(no):
                self.err("BRN_INVALID", "임차인 사업자등록번호의 검증번호가 맞지 않습니다.", path + ".tenant_no", got=no)
            days = (day(end) - day(begin)).days + 1
            interest = int(u["deposit"] * Decimal(rate) * days / (100 * of_year))  # 부가세법 시행령 65조 1항, 설명서 4700줄
            area = u["area_m2"] if "." not in u["area_m2"] else f"{Decimal(u['area_m2']):.2f}"
            rows.append({"층주소": u["floor"], "동주소": u.get("building"), "호주소": u.get("unit"), "건축물면적": area.zfill(10), "임차인상호(성명)": u["tenant"],
                         "임차인사업자등록번호": no, "임대계약입주일자": digits(u.get("moved_in", "")), "임대계약퇴거일자": digits(u.get("moved_out", "")),
                         "임대계약보증금": u["deposit"], "임대계약월세금액": u["monthly_rent"], "임대료수입합계금액(과세표준)": interest + u["rent"],
                         "임대료보증금이자금액": interest, "임대료수입월세금액": u["rent"], "종사업자일련번호": "0000",
                         "임대차내역변경일자": digits(u.get("changed_on", ""))})
        interest = sum(x["임대료보증금이자금액"] for x in rows)
        if interest > self.sales.get("other", {}).get("supply", 0):
            self.err("DEEMED_RENT_MISSING", "간주임대료가 기타 매출에 들어 있지 않습니다.", "$.sales.other", got=self.sales.get("other", {}).get("supply", 0),
                     expected=f"{interest} 이상", fix=f"보증금 이자 {won(interest)}을 sales.other.supply 에, 그 10%를 tax 에 더하세요.")
        same = {"서식코드": "I103600", "일련번호구분": "000001"}
        self.add("I103600.17", 자료구분="17", **same, 부동산소재지=r["address"], 임대계약내용보증금합계=sum(x["임대계약보증금"] for x in rows),
                 임대계약내용월세등합계=sum(x["임대계약월세금액"] for x in rows), 임대료수입금액합계=interest + sum(x["임대료수입월세금액"] for x in rows),
                 임대료수입보증금이자합계=interest, 임대료수입월세등합계=sum(x["임대료수입월세금액"] for x in rows), 임대인사업자등록번호=self.brn,
                 임대건수=len(rows), 종사업자일련번호="0000")
        for n, x in enumerate(rows, 1):
            self.add("I103600.18", 자료구분="18", **same, 일련번호=f"{n:06}", **x)

    def fixed_assets(self):
        """세금계산서로 산 것과 카드로 산 것을 함께 적는다. 합계는 신고서의 (11)·(41)란과 같아야 한다(설명서 5306~5307줄)."""
        both = [x for x in (self.buys.get("fixed_assets"), self.buys.get("cards", {}).get("fixed_assets")) if x]
        if not both:
            return
        f, s = {}, dict.fromkeys(("count", "supply", "tax"), 0)
        for kind, name in ASSETS.items():
            for k, col in (("count", "건수"), ("supply", "공급가액"), ("tax", "세액")):
                f[f"{col}_{name}"] = sum(x[kind][k] for x in both if kind in x)
                s[k] += f[f"{col}_{name}"]
        self.add("I103800.17", 자료구분="17", 서식코드="I103800", 건수_합계_고정자산=s["count"], 공급가액_합계_고정자산=s["supply"], 세액_합계_고정자산=s["tax"], **f)


def build_filing(data):
    """입력 dict → {"filename", "bytes", "records", "summary", "issues"}"""
    f = Filing(data)
    records = f.build()
    raw = encode_file(records)
    g = next(r["fields"] for r in records if r["record"] == "I103200.17")
    return {
        "filename": f"{f.brn}{f.written}.{'103' if f.late else '101'}", "bytes": raw, "records": records,  # 확장자는 설명서 1299~1303줄
        "issues": f.warnings + check_records([{"line": n, **r} for n, r in enumerate(records, 1)]),
        "summary": {"과세표준": g["과세표준금액"], "매출세액": g["산출세액"], "매입세액": g["차감합계세액"], "납부(환급)세액": g["납부(환급)세액"],
                    "공제세액": g["경감공제합계세액"], "예정고지·미환급": g["예정고지세액"] + g["예정신고미환급세액"],
                    **({"가산세": {f"{CODES[r['code']][0]}({r['code']})": r["amount"] for r in f.fines}} if f.fines else {}),
                    "차감납부할세액": g["차감납부할세액"]},
    }
