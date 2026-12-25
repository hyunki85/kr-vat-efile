"""카드·현금영수증 매입 내역(CSV·탭 구분·간단한 xlsx) → 신고 입력의 `purchases.cards`.

공제 여부와 갈래(사업용카드·현금영수증·그 밖의 카드)는 자료의 표시만 따른다. 표시가 없으면 정하지 않고 `review` 나 오류로 묻는다.
`read_ledger` 가 낸 줄에는 전체 카드번호가 들어 있다. `summarize` 의 답에서는 `cards.other_cards` 에만 남는다.
"""
import csv
import io
import re
import zipfile
from datetime import date, timedelta
from xml.etree import ElementTree

from .checks import brn_ok
from .issues import KrvatError, issue

# 칸 → 흔한 머리글(띄어쓰기와 「(원)」은 떼고 견준다)
ALIASES = {
    "date": "이용일 이용일자 이용일시 승인일 승인일자 승인일시 거래일 거래일자 거래일시 매입일 매입일자 매입일시 사용일 사용일자 사용일시 일자 날짜 date",
    "time": "이용시간 승인시간 거래시간 사용시간 매입시간 time",
    "merchant": "가맹점명 가맹점 가맹점상호 이용가맹점 이용가맹점명 거래처 거래처명 공급자상호 공급자명 상호 상호명 사용처 이용하신곳 merchant",
    "supplier_business_no": "가맹점사업자번호 가맹점사업자등록번호 사업자번호 사업자등록번호 공급자등록번호 공급자사업자번호 공급자사업자등록번호 "
                            "거래처사업자번호 거래처사업자등록번호 거래처등록번호 supplier_business_no",
    "card_no": "카드번호 카드회원번호 이용카드 이용카드번호 사용카드 사용카드번호 card_no",
    "supply": "공급가액 공급가 supply",
    "tax": "부가세 부가세액 부가가치세 부가가치세액 세액 vat tax",
    "exempt": "면세 면세금액 면세액 면세공급가액 비과세 비과세금액 exempt",
    "tip": "봉사료 tip",
    "total": "합계 합계금액 총금액 총액 이용금액 승인금액 거래금액 결제금액 사용금액 매입금액 total",
    "deductible": "공제여부 공제여부결정 공제구분 공제 공제대상여부 매입세액공제여부 부가세공제여부 공제/비공제 공제/불공제 deductible",
    "canceled": "취소여부 승인취소여부 취소구분 거래구분 승인구분 거래상태 승인상태 취소일 취소일자 취소일시 canceled",
    "kind": "kind 갈래 증빙구분 증빙종류 매입구분 카드구분 결제수단",
    "approval_no": "승인번호 approval_no",
}
HEADERS = {name: field for field, names in ALIASES.items() for name in names.split()}
MONEY = ("supply", "tax", "exempt", "tip", "total")
SHORT_YES, SHORT_NO = ("y", "o", "○", "예", "1", "true"), ("n", "x", "×", "아니오", "0", "false")
# 홈택스의 「선택불공제」는 사업에 썼는지 사람이 정하라는 표시라서 일부러 넣지 않았다(확인 목록으로 간다).
DEDUCTIBLE = {**dict.fromkeys(("공제", "공제대상", "공제가능", *SHORT_YES), True),
              **dict.fromkeys(("비공제", "불공제", "당연불공제", "공제불가", "공제안됨", "공제제외", *SHORT_NO), False)}
# 「법인카드」「신용카드」처럼 국세청 등록 여부를 알 수 없는 말은 넣지 않는다.
KINDS = {**dict.fromkeys(("business_card", "사업용신용카드", "사업용카드", "홈택스등록카드"), "business_card"),
         **dict.fromkeys(("cash_receipt", "현금영수증", "지출증빙", "지출증빙용현금영수증", "현금영수증(지출증빙)"), "cash_receipt"),
         **dict.fromkeys(("freight_card", "화물운전자복지카드", "화물운송복지카드", "화물복지카드"), "freight_card"),
         **dict.fromkeys(("other_cards", "other_card", "그밖의카드", "그밖의신용카드", "기타카드", "일반카드", "일반신용카드"), "other_cards")}
KIND_FIX = ("줄마다 kind 를 business_card(국세청에 등록한 사업용 신용카드)·cash_receipt·freight_card·other_cards(그 밖의 카드) 로 정하세요. "
            '파일 전체가 한 갈래면 columns={"kind": "=business_card"} 처럼 넣습니다.')

# 카드 영수증으로 매입세액을 공제받지 못하는 업종(부가가치세법 제46조 제3항, 같은 법 시행령 제88조 제5항). 이름만 보고 알리는 힌트일 뿐이다.
NO_CREDIT = (
    ("여객 운송(대중교통·택시·항공)", r"택시|(?<!전세)버스|지하철|교통공사|철도|코레일|korail|\bsrt\b|티머니|캐시비|이비카드|항공|진에어|에어부산|에어서울|터미널|여객"),
    ("입장권", r"영화|시네마|cgv|메가박스|극장|공연|티켓|입장|놀이공원|에버랜드|롯데월드|아쿠아리움|박물관|미술관"),
    ("목욕·이발·미용", r"목욕|사우나|찜질|이발|이용원|미용|헤어|네일"),
)
AGENCY = re.compile(r"페이먼츠|이니시스|나이스페이|nice\s*pay|\bkcp\b|케이씨피|다날|모빌리언스|갤럭시아|스마트로|헥토파이낸셜|세틀뱅크|ksnet|케이에스넷|올앳|이지페이|"
                    r"카카오페이|네이버페이|네이버파이낸셜|페이코|쿠팡페이|토스페이|paypal|페이팔|결제대행|한국사이버결제|한국결제네트웍스|한국정보통신", re.IGNORECASE)
# 과세 상품과 면세 상품(농축수산물·책)을 함께 파는 곳. 카드 내역에는 면세분이 나뉘지 않고 합계÷11 로 들어오는 일이 많다.
MIXED_SELLER = re.compile(r"쿠팡(?!페이)|지마켓|gmarket|옥션|11번가|십일번가|위메프|티몬|컬리|오아시스마켓|이마트|트레이더스|홈플러스|롯데마트|코스트코|하나로마트|농협유통|ssg|에스에스지|교보문고|예스이십사|yes24|알라딘",
                          re.IGNORECASE)


# ---- 읽기 ----

def read_ledger(raw, columns=None):
    """카드 내역 파일(bytes) → 줄 목록. columns={"date": "머리글"} 로 칸을 정하고, None 이면 그 칸을 쓰지 않는다."""
    columns = columns or {}
    unknown = [k for k in columns if k not in ALIASES]
    if unknown:
        raise KrvatError([issue("COLUMN_UNKNOWN", f"columns 의 {k} 는 없는 항목입니다.", path=f"columns.{k}", fix=f"가능한 항목: {', '.join(ALIASES)}") for k in unknown])
    fixed = {k: v[1:] for k, v in columns.items() if isinstance(v, str) and v.startswith("=")}
    if set(fixed) - {"kind"}:
        raise KrvatError(issue("COLUMN_UNKNOWN", "「=값」으로 파일 전체를 한 값으로 정하는 것은 kind 만 됩니다.", path="columns"))
    names = {**HEADERS, **{norm(v): k for k, v in columns.items() if v and k not in fixed}}
    table, at = max((find_header(t, names) for t in tables(raw)), key=lambda x: x[2])[:2]
    if not table:
        raise KrvatError(issue("LEDGER_EMPTY", "빈 파일입니다."))
    head = [norm(c) for c in table[at][1]]
    where = pick_columns(table[at], head, columns, fixed)

    rows, bad = [], []
    for line, cells in table[at + 1:]:
        cells = [clean(c) for c in cells]
        first = cells[where["date"]] if where["date"] < len(cells) else ""
        if not any(cells) or (not re.match(r"\d", first) and any(re.match("(합|총합|소|총|누)계", norm(c)) for c in cells)):  # 맨 아래 합계 줄
            continue
        if any(cells[len(head):]):
            bad.append(issue("ROW_SHIFTED", f"{line}번째 줄의 칸이 머리글보다 많습니다.", line=line, fix="쉼표가 든 금액이나 상호를 따옴표로 감싸 다시 저장하세요."))
            continue
        got = {f: cells[i] if i < len(cells) else "" for f, i in where.items()}
        row = {"line": line, **dict.fromkeys(ALIASES)}
        for f, text in got.items():
            try:
                row[f] = PARSE.get(f, lambda t: t or None)(text)
            except ValueError as e:
                bad.append(issue("VALUE_INVALID", f"{line}번째 줄의 {f}: {e}", line=line, field=f, got=mask(text)))
        if row["date"]:
            row["date"], rest = row["date"]
            row["time"] = row["time"] or rest
        if norm(got.get("deductible", "")) in SHORT_YES + SHORT_NO and re.search("[불비]공제", head[where["deductible"]]):
            bad.append(issue("VALUE_INVALID", f"{line}번째 줄: 「{head[where['deductible']]}」 칸의 {got['deductible']} 이(가) 공제인지 비공제인지 알 수 없습니다.", line=line,
                             field="deductible", got=got["deductible"], fix="공제/비공제 로 바꿔 적으세요."))
        if row["canceled"] and "취소" not in head[where["canceled"]] + got["canceled"]:  # 「거래구분」의 1·Y 는 취소라는 뜻이 아니다
            row["canceled"] = False
        row["kind"] = as_kind(fixed["kind"]) if "kind" in fixed else row["kind"]
        fill_amounts(row)
        if row["total"] is None and not any(b.get("line") == line for b in bad):
            bad.append(issue("VALUE_INVALID", f"{line}번째 줄의 금액이 비어 있습니다.", line=line, field="total"))
        rows.append(row)
    if bad:
        raise KrvatError(bad)
    if not rows:
        raise KrvatError(issue("LEDGER_EMPTY", "머리글 아래에 거래 줄이 없습니다."))
    return rows


def fill_amounts(row):
    """빈 칸은 나머지 칸의 뺄셈·덧셈으로만 채운다. 세액은 어떤 경우에도 만들지 않는다."""
    if row["total"] is None and row["supply"] is not None and row["tax"] is not None:
        row["total"] = row["supply"] + row["tax"] + (row["exempt"] or 0) + (row["tip"] or 0)
    elif row["supply"] is None and row["total"] is not None and row["tax"] is not None:
        row["supply"] = row["total"] - row["tax"] - (row["exempt"] or 0) - (row["tip"] or 0)
        row["supply_from_total"] = True


def norm(text):
    return re.sub(r"\((원|원화|krw|₩)\)|[\s\ufeff*]", "", clean(text).lower())


def clean(text):
    m = re.fullmatch(r'="?(.*?)"?', text.strip(), re.DOTALL)  # 엑셀이 글자를 지키려고 쓰는 ="0012"
    return (m[1] if m else text).strip().lstrip("'").strip()


def mask(text):
    return re.sub(r"[\d*][\d*\s-]{8,}(?=[\d*]{4})", "…", str(text))


def find_header(table, names):
    scores = [len({names[c] for c in map(norm, cells) if c in names}) for _, cells in table[:30]] or [0]
    best = max(scores)
    return table, scores.index(best), best


def pick_columns(header, head, columns, fixed):
    line, shown = header[0], [mask(clean(c)) for c in header[1] if clean(c)]
    where, bad = {}, []
    for f, known in ALIASES.items():
        if f in fixed or (f in columns and not columns[f]):
            continue
        want = [norm(columns[f])] if f in columns else known.split()
        taken = [norm(v) for k, v in columns.items() if v and k != f]
        hits = [i for i, c in enumerate(head) if c in want and c not in taken]
        if len(hits) > 1:
            bad.append(issue("COLUMN_AMBIGUOUS", f"{f} 칸으로 볼 수 있는 머리글이 여럿입니다: {', '.join(head[i] for i in hits)}", line=line, field=f,
                             fix=f'columns={{"{f}": "{head[hits[0]]}"}} 처럼 하나를 정하세요. 머리글이 똑같으면 파일에서 이름을 바꾸세요.'))
        elif hits:
            where[f] = hits[0]
        elif f in columns:
            bad.append(issue("COLUMN_NOT_FOUND", f"머리글 「{columns[f]}」 이(가) 파일에 없습니다.", field=f, got=shown))
    asked = {b["field"] for b in bad}
    need = [f for f in ("date", "merchant", "tax") if f not in where and f not in asked]
    if not {"total", "supply"} & (set(where) | asked):
        need.append("total")
    for f in need:
        why = " 부가세를 합계÷11 로 짐작하지 않습니다. 부가세 칸이 있는 자료(홈택스 매입 내역 등)를 쓰세요." if f == "tax" else ""
        bad.append(issue("COLUMN_NOT_FOUND", f"{f} 칸({', '.join(ALIASES[f].split()[:4])} 등)을 찾지 못했습니다.{why}", field=f, got=shown,
                         fix=f'columns={{"{f}": "파일의 머리글"}} 로 정하세요.'))
    if bad:
        raise KrvatError(bad)
    return where


def tables(raw):
    """[(줄 번호, 칸들)] 후보. 쉼표와 탭 가운데 머리글이 더 많이 맞는 쪽을 쓴다."""
    if raw[:4] == b"PK\x03\x04":
        return [xlsx(raw)]
    if raw[:4] == b"\xd0\xcf\x11\xe0" or raw.lstrip(b"\xef\xbb\xbf \r\n\t")[:1] == b"<":
        raise KrvatError(issue("LEDGER_FORMAT", "옛 엑셀(xls)이나 웹 문서 모양의 파일은 읽지 못합니다.", fix="엑셀에서 열어 CSV UTF-8 로 다시 저장하세요."))
    for enc in ("utf-16",) if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig", "cp949"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            pass
    else:
        raise KrvatError(issue("LEDGER_ENCODING", "글자 부호를 알 수 없습니다.", fix="UTF-8 또는 CP949(EUC-KR) CSV 로 저장하세요."))
    out = []
    for d in ",\t":
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=d)
        try:
            out.append([(reader.line_num, cells) for cells in reader])
        except csv.Error as e:
            raise KrvatError(issue("LEDGER_FORMAT", f"CSV 를 읽지 못했습니다: {e}", line=reader.line_num)) from None
    return out


def xlsx(raw):
    """값만 든 한 장짜리 표. 병합·서식은 보지 않고, 자료가 든 시트가 여럿이면 고르지 않는다."""
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"

    def words(node):
        return "".join(t.text or "" for r in [node, *node.findall(ns + "r")] for t in r.findall(ns + "t"))  # rPh(발음 표시)는 뺀다

    def value(c):
        kind, v = c.get("t"), c.findtext(ns + "v") or ""
        if kind == "inlineStr":
            return words(c.find(ns + "is"))
        if kind == "s":
            return shared[int(v)]
        if kind is None and re.fullmatch(r"-?[\d.]+E[+-]?\d+", v, re.IGNORECASE) and abs(float(v)) < 1e15 and float(v).is_integer():
            return str(int(float(v)))
        # 숫자로 저장된 16자리 카드번호는 엑셀이 끝자리를 0 으로 바꾼 값이다. 지수 표기로 남겨 as_card() 가 오류로 잡게 한다.
        return f"{float(v):.5E}" if kind is None and re.fullmatch(r"\d{16,}", v) else v

    def number(ref):
        n = 0
        for ch in re.match(r"[A-Z]+", ref)[0]:
            n = n * 26 + ord(ch) - 64
        return n - 1

    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            if sum(i.file_size for i in z.infolist()) > 200_000_000:
                raise ValueError("파일이 너무 큽니다")
            shared = [words(si) for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml"))] if "xl/sharedStrings.xml" in z.namelist() else []
            sheets = []
            for name in sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/[^/]+\.xml", n)):
                table = []
                for n, r in enumerate(ElementTree.fromstring(z.read(name)).iter(ns + "row"), 1):
                    cells = {number(c.get("r")) if c.get("r") else i: value(c) for i, c in enumerate(r.findall(ns + "c"))}
                    table.append((int(r.get("r", n)), [cells.get(i, "") for i in range(max(cells, default=-1) + 1)]))
                if any(any(c) for _, c in table):
                    sheets.append(table)
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, IndexError, ValueError, TypeError, AttributeError, RuntimeError) as e:
        raise KrvatError(issue("LEDGER_FORMAT", f"xlsx 를 읽지 못했습니다: {e}", fix="CSV UTF-8 로 저장해 다시 넣으세요.")) from None
    if len(sheets) != 1:
        raise KrvatError(issue("LEDGER_FORMAT", f"자료가 든 시트가 {len(sheets)}장입니다.", fix="카드 내역 시트 하나만 남기거나 CSV 로 저장하세요."))
    return sheets[0]


def as_date(text):
    m = re.match(r"(\d{4}|\d{2})\s*[-./년]\s*(\d{1,2})\s*[-./월]\s*(\d{1,2})(?!\d)", text) or re.match(r"(\d{4})(\d\d)(\d\d)(?=\D|\d{4}$|\d{6}$|$)", text)
    try:
        if m:
            d = date(int(m[1]) + (2000 if len(m[1]) == 2 else 0), int(m[2]), int(m[3]))
            rest = text[m.end():].strip(" .일T")
        else:
            days, _, part = text.partition(".")  # 엑셀 날짜값
            d, rest = date(1899, 12, 30) + timedelta(int(days) if re.fullmatch(r"[45]\d{4}", days) else 0), part
        if not 2020 <= d.year < 2100:
            raise ValueError
    except ValueError:
        raise ValueError("날짜를 알 수 없습니다. 2026-12-05 처럼 연도까지 적으세요." if text else "날짜가 비어 있습니다.") from None
    return d.isoformat(), rest if re.search(r"\d", rest) else None


def as_won(text):
    s = re.sub(r"[\s원₩\\]", "", text)
    if not s:
        return None
    if s in ("-", "−"):  # 회계 서식의 0
        return 0
    minus = bool(re.match(r"[-−△▲(]", s))
    m = re.fullmatch(r"(?:[-−△▲+]|(\())?(\d{1,3}(?:,\d{3})+|\d+)(?:\.0+)?(\))?", s)
    if not m or bool(m[1]) != bool(m[3]):
        raise ValueError("원 단위 금액이 아닙니다.")
    n = int(m[2].replace(",", ""))
    return -n if minus else n


def as_brn(text):
    no = re.sub(r"[\s-]", "", text)
    return no if no.strip("0") else None


def as_card(text):
    if re.search(r"\d[.,]?\d*e[+]?\d", text, re.IGNORECASE):
        raise ValueError("엑셀이 카드번호를 숫자로 바꿔 끝자리를 잃었습니다. 카드번호 칸을 텍스트로 해서 다시 받으세요.")
    return re.sub(r"[^\d*]", "", re.sub(r"[xX●•＊]", "*", text)) or None


def as_mark(text):
    """공제 True · 비공제 False · 빈 칸 None. 모르는 말은 그대로 둔다(확인 목록으로 간다)."""
    return DEDUCTIBLE.get(norm(text), text or None) if isinstance(text, str) else text


def as_kind(text):
    return KINDS.get(norm(text), mask(text) or None) if isinstance(text, str) else text


def as_cancel(text):
    t = norm(text)
    if "부분취소" in t:
        return "부분취소"
    return "취소" in t and "취소안" not in t and "미취소" not in t or t in SHORT_YES or bool(re.match(r"\d{4}\D?\d\d", t) and t.strip("0-./:"))


PARSE = {"date": as_date, **dict.fromkeys(MONEY, as_won), "supplier_business_no": as_brn, "card_no": as_card, "deductible": as_mark, "canceled": as_cancel,
         "kind": as_kind}


# ---- 합치기 ----

def summarize(rows, business_no=None):
    """줄 목록 → 신고 입력에 넣을 합계(cards), 사람이 볼 줄(review), 건수·금액(summary), 문제(issues)."""
    own = re.sub(r"\D", "", business_no or "")
    out, issues, rows = [], [], [normal(r, i) for i, r in enumerate(rows)]

    def tell(code, msg, *rs, severity="warning", **kw):
        many = {"lines": [r["line"] for r in rs], "rows": [r["i"] for r in rs]} if len(rs) > 1 else {}
        issues.append(issue(code, msg, severity=severity, path=f"$[{rs[0]['i']}]" if rs else None, line=rs[0]["line"] if rs else None, **many, **kw))

    if business_no and not brn_ok(own):
        tell("BRN_INVALID", "business_no 의 검증번호가 맞지 않습니다.", severity="error", field="business_no", got=business_no)
    estimated = looks_estimated(rows)
    if estimated:
        tell("TAX_MAYBE_ESTIMATED", "부가세가 모든 줄에서 정확히 합계÷11 입니다. 영수증의 값이 아니라 계산해 넣은 값일 수 있습니다.",
             fix="면세 상품을 파는 가게의 영수증 몇 장과 견주어 보세요.")

    nameless = {}
    for r in rows:
        r["hint"], bucket = [], "deductible"
        if r["canceled"] and r["canceled"] != "부분취소" and r["total"] >= 0:
            bucket = "excluded"
        elif r["deductible"] is False:
            bucket = "non_deductible"
        elif r["canceled"] == "부분취소":
            r["hint"].append("부분취소 표시가 있습니다. 취소하고 남은 금액인지 확인하세요.")
        elif r["deductible"] is None:
            r["hint"].append("공제 여부 표시가 없습니다.")
        elif r["deductible"] is not True:
            r["hint"].append(f"「{r['deductible']}」 표시만으로는 공제인지 정할 수 없습니다.")
        elif r["tax"] is None or r["supply"] is None:
            tell("TAX_MISSING", "공제로 표시했는데 부가세나 공급가액이 비어 있습니다.", r, severity="error", fix="영수증을 보고 채우세요.")
            r["hint"].append("부가세나 공급가액이 비어 있습니다.")
        elif r["tax"] == 0:
            bucket = "excluded"
            tell("DEDUCTIBLE_WITHOUT_TAX", "공제로 표시했지만 부가세가 0원이라 합계에서 뺐습니다.", r, fix="면세 매입이면 비공제로 바꾸세요.")
        elif r["kind"] not in KINDS.values():
            nameless.setdefault((r["card_no"], r["kind"]), []).append(r)
            r["hint"].append("사업용카드·현금영수증·그 밖의 카드 가운데 어느 것인지 모릅니다.")
        elif r["kind"] == "other_cards" and not usable(r, tell):
            r["hint"].append("그 밖의 카드는 전체 카드번호와 가맹점 사업자번호가 있어야 합니다.")
        r["bucket"] = "review" if r["hint"] else bucket
        if r["bucket"] == "review":
            r["hint"] += hints(r, estimated)
        if r["bucket"] in ("deductible", "review"):
            check_row(r, own, tell)
    for (card, kind), rs in nameless.items():
        tell("KIND_UNKNOWN", f"{label(card)} 카드의 {len(rs)}줄이 어느 갈래인지 모릅니다.", *rs, severity="error", got=kind, fix=KIND_FIX)

    live = [r for r in rows if r["bucket"] in ("deductible", "review")]
    check_repeats(live, tell)
    check_mixed_sellers(live, tell)
    check_cancels(rows, tell)

    cards, others = {}, {}
    for r in rows:
        if r["bucket"] == "deductible" and r["kind"] == "other_cards":
            key = (r["card_no"], r["supplier_business_no"])
            add(others.setdefault(key, {"card_no": key[0], "supplier_business_no": key[1], **zero()}), r)
        elif r["bucket"] == "deductible":
            add(cards.setdefault(r["kind"], zero()), r)
        elif r["bucket"] == "review":
            out.append({"row": r["i"], "line": r["line"], "date": r["date"], "merchant": r["merchant"], "supplier_business_no": r["supplier_business_no"],
                        "card": last4(r["card_no"]), "kind": r["kind"], **{k: r[k] for k in MONEY}, "hint": r["hint"]})
    if others:
        cards["other_cards"] = list(others.values())
    return {"cards": cards, "review": out, "summary": totals(rows), "issues": issues}


def normal(r, i):
    """다른 도구가 고쳐 넘긴 줄도 받는다."""
    r = {"line": None, **dict.fromkeys(ALIASES), **r, "i": i}
    fill_amounts(r)
    wrong = [k for k in MONEY if r[k] is not None and type(r[k]) is not int]
    if wrong or r["total"] is None or not r["date"]:
        raise KrvatError(issue("ROW_INVALID", f"{i}번째 줄의 {', '.join(wrong) or 'date·total'} 이(가) 맞지 않습니다.", path=f"$[{i}]", line=r["line"],
                               fix="read_ledger 가 낸 모양 그대로(금액은 정수) 넣으세요."))
    card = r["card_no"]
    return {**r, "deductible": as_mark(r["deductible"]), "kind": as_kind(r["kind"]), "exempt": r["exempt"] or 0, "tip": r["tip"] or 0,
            "canceled": as_cancel(r["canceled"]) if isinstance(r["canceled"], str) else r["canceled"], "card_no": as_card(card) if card else None,
            "supplier_business_no": as_brn(r["supplier_business_no"] or ""), "shop": as_brn(r["supplier_business_no"] or "") or norm(r["merchant"] or "")}


def zero():
    return {"count": 0, "supply": 0, "tax": 0}


def add(to, r):
    to["count"] += 1
    to["supply"] += r["supply"] or 0
    to["tax"] += r["tax"] or 0


def last4(card):
    m = re.search(r"\d{4}$", card or "")
    return m[0] if m else None


def label(card):
    return f"끝번호 {last4(card)}" if last4(card) else "번호를 모르는"


def totals(rows):
    out = {"rows": len(rows), "period": [min((r["date"] for r in rows), default=None), max((r["date"] for r in rows), default=None)]}
    buckets, by_card = ("deductible", "non_deductible", "review", "excluded"), {}
    out.update({b: zero() for b in buckets})
    for r in rows:
        add(out[r["bucket"]], r)
        card = by_card.setdefault((r["card_no"], r["kind"]), {"card": last4(r["card_no"]), "kind": r["kind"]})
        add(card.setdefault(r["bucket"], zero()), r)
    return {**out, "by_card": list(by_card.values())}


# ---- 살펴보기 ----

def usable(r, tell):
    """신고 파일에는 카드번호가 숫자 10~19자리로, 가맹점 사업자번호와 함께 들어간다(설명서 카드 수령명세서 DL 7·8번)."""
    card, shop = r["card_no"] or "", r["supplier_business_no"]
    if not re.fullmatch(r"\d{10,19}", card):
        tell("CARD_NUMBER", "그 밖의 카드는 가리지 않은 전체 카드번호(10~19자리)가 필요합니다.", r, severity="error", field="card_no", got=label(card))
    if not shop:
        tell("SUPPLIER_MISSING", "그 밖의 카드는 가맹점 사업자번호가 필요합니다.", r, severity="error", field="supplier_business_no")
    elif not brn_ok(shop):
        tell("BRN_INVALID", "가맹점 사업자번호의 검증번호가 맞지 않습니다.", r, severity="error", field="supplier_business_no", got=shop)
    return re.fullmatch(r"\d{10,19}", card) and shop and brn_ok(shop)


def mixed(r):
    """세액이 (공급가액+세액)÷11 과 1원 넘게 다르면 면세 상품이 섞였을 수 있다(세율 10%, 부가가치세법 제30조)."""
    return bool(r["tax"]) and r["supply"] is not None and abs(r["tax"] * 11 - r["supply"] - r["tax"]) > 11


def looks_estimated(rows):
    seen = [r for r in rows if r["total"]]
    if len(seen) < 5 or any(not r["tax"] or r["exempt"] for r in seen):  # 몇 줄 안 되면 우연히 맞을 수 있어 말하지 않는다
        return False
    pairs = [(abs(r["total"]), abs(r["tax"])) for r in seen]
    return any(all(tax == way(total) for total, tax in pairs) for way in (lambda t: t // 11, lambda t: (t * 2 + 11) // 22))


def hints(r, estimated):
    out, name = [], r["merchant"] or ""
    if r["tax"] is None:
        out.append("부가세 칸이 비어 있습니다.")
    elif r["tax"] == 0:
        out.append("부가세가 0원입니다. 면세 상품이거나 부가세를 따로 받지 않는 가게일 수 있습니다.")
    if r["exempt"]:
        out.append("면세 금액이 있습니다. 면세분은 공제되지 않습니다.")
    elif mixed(r):
        out.append("부가세가 합계÷11 과 다릅니다. 면세 상품이 섞였을 수 있습니다.")
    elif estimated:
        out.append("부가세가 모든 줄에서 정확히 합계÷11 이라 계산해 넣은 값일 수 있습니다.")
    out += [f"{what} 업종으로 보입니다. 카드 영수증으로는 공제가 안 되는 업종일 수 있습니다." for what, words in NO_CREDIT if re.search(words, name, re.IGNORECASE)]
    if AGENCY.search(name):
        out.append("결제대행사 이름입니다. 실제로 산 가게를 주문 내역에서 확인하세요.")
    if flat_mixed_seller(r):
        out.append("면세 상품도 파는 곳인데 전부 과세로 적혀 있습니다. 주문 내역에서 농축수산물·책이 섞였는지 확인하세요.")
    return out


def flat_mixed_seller(r):
    return bool(r["tax"]) and not r["exempt"] and not mixed(r) and MIXED_SELLER.search(r["merchant"] or "")


def check_mixed_sellers(rows, tell):
    """공제로 정한 줄을 가게마다 한 번만 알린다. 줄마다 알리면 수백 개가 된다."""
    shops = {}
    for r in rows:
        if r["bucket"] == "deductible" and flat_mixed_seller(r):
            shops.setdefault(r["merchant"], []).append(r)
    for name, rs in shops.items():
        tell("EXEMPT_NOT_SHOWN", f"「{name}」 {len(rs)}줄이 전부 과세로 적혀 있습니다. 면세 상품도 파는 곳이라 카드 내역만으로는 섞였는지 알 수 없습니다.", *rs,
             fix="주문 내역이나 영수증에서 면세 상품(농축수산물·책)이 든 결제를 찾아 면세 금액을 나누거나 비공제로 바꾸세요.")


def check_row(r, own, tell):
    counted, shop = r["bucket"] == "deductible", r["supplier_business_no"]
    level = "error" if counted else "warning"
    if None not in (r["supply"], r["tax"]):
        want = r["supply"] + r["tax"] + r["exempt"] + r["tip"]
        if want != r["total"]:
            tell("AMOUNT_MISMATCH", "공급가액+부가세+면세+봉사료가 합계와 다릅니다.", r, severity=level, got=r["total"], expected=want, fix="면세·봉사료 칸이 빠졌는지 보세요.")
        elif counted and r["exempt"]:
            tell("EXEMPT_MIXED", "공제로 표시한 줄에 면세 금액이 있습니다. 과세분만 합계에 넣었습니다.", r, got=r["exempt"])
        elif counted and mixed(r):
            guess = r.get("supply_from_total")
            tell("EXEMPT_SUSPECTED", "부가세가 공급가액의 10%가 아닙니다. 면세 상품이 섞였을 수 있습니다." + (" 공급가액 칸이 없어 과세분을 알 수 없습니다." if guess else ""), r,
                 severity="error" if guess else "warning", got=r["tax"], fix="영수증에서 과세분 공급가액과 면세 금액을 나눠 적으세요.")
    if shop and not brn_ok(shop) and r["kind"] != "other_cards":
        tell("BRN_INVALID", "가맹점 사업자번호의 검증번호가 맞지 않습니다.", r, field="supplier_business_no", got=shop)
    if own and shop == own:
        tell("OWN_BUSINESS_NO", "가맹점이 신고하는 사업자 자신입니다.", r, severity=level, fix="자기 가게에서 긁은 거래는 매입이 아닙니다. 비공제로 바꾸거나 사업자번호를 확인하세요.")


def check_repeats(rows, tell):
    """비공제로 정한 줄은 보지 않는다. 겹친 줄 하나를 비공제로 바꾸면 경고가 사라진다."""
    same, across = {}, {}
    for r in rows:
        same.setdefault(tuple(r[k] for k in ("date", "time", "card_no", "kind", "shop", *MONEY, "approval_no")), []).append(r)
        if r["card_no"]:
            across.setdefault((r["date"], r["total"], r["shop"]), {}).setdefault(r["card_no"], r)
    for rs in same.values():
        if len(rs) > 1:
            sure = bool(rs[0]["approval_no"])
            tell("DUPLICATE_ROW", "완전히 같은 줄이 있습니다." + (" 승인번호도 같습니다." if sure else " 같은 날 두 번 산 것인지 확인하세요."), *rs,
                 severity="error" if sure else "warning", fix="겹친 줄을 지우세요.")
    for by_card in across.values():
        if len(by_card) > 1:
            tell("DUPLICATE_ACROSS_CARDS", f"날짜·금액·가맹점이 같은 거래가 서로 다른 카드({', '.join(str(last4(c)) for c in by_card)})에 있습니다.", *by_card.values(),
                 fix="카드를 재발급받아 옛 번호와 새 번호로 두 번 수집된 거래면 하나를 지우거나 비공제로 바꾸세요.")


def check_cancels(rows, tell):
    """취소 줄마다 원거래를 하나씩 찾아, 둘 가운데 하나만 합계에 들어갔으면 알린다. 음수 줄을 먼저 짝짓는다."""
    used = set()
    for c in sorted((r for r in rows if r["total"] < 0 or r["canceled"] is True), key=lambda r: r["total"] >= 0):
        minus = c["total"] < 0
        found = [o for o in rows if o["total"] == abs(c["total"]) > 0 and o["i"] not in used | {c["i"]} and o["date"] <= c["date"]
                 and (o["card_no"], o["shop"]) == (c["card_no"], c["shop"])]
        o = max(found, key=lambda o: (bool(o["approval_no"]) and o["approval_no"] == c["approval_no"], o["bucket"] == "deductible", o["date"]), default=None)
        if o:
            used.add(o["i"])
        if o and o["bucket"] == "deductible" and c["bucket"] != "deductible":
            tell("CANCEL_ORIGINAL_LEFT", "취소 줄은 합계에서 빠졌는데 금액이 같은 원거래는 들어 있습니다.", o, c, fix="취소된 거래가 맞으면 원거래를 비공제로 바꾸세요.")
        elif minus and c["bucket"] == "deductible" and not (o and o["bucket"] == "deductible"):
            tell("CANCEL_WITHOUT_ORIGINAL", "취소(음수) 줄만 합계에 들어갔고 원거래는 없습니다.", c, fix="원거래를 지난 신고에서 공제받았는지 확인하세요.")
