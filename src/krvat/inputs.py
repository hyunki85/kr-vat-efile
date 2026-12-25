"""신고 입력(JSON)의 모양. `krvat schema --input` 이 그대로 내보내는 JSON Schema 이자 검사 기준이다."""
import re

from .issues import issue
from .penalties import CODES

WON = {"type": "integer", "description": "원 단위 정수"}
COUNT = {"type": "integer", "minimum": 0}
BRN = {"type": "string", "pattern": r"^\d{3}-?\d{2}-?\d{5}$", "description": "사업자등록번호"}
DATE = {"type": "string", "pattern": r"^\d{4}-\d{2}-\d{2}$"}


def text(limit, desc=""):
    return {"type": "string", "minLength": 1, "description": f"{desc} (한글 {limit // 2}자 이내)".strip()}


def obj(props, required=(), desc=""):
    out = {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}
    if desc:
        out["description"] = desc
    return out


def arr(items, desc=""):
    return {"type": "array", "items": items, "description": desc}


E_TOTAL = obj({"partners": COUNT, "count": COUNT, "supply": WON, "tax": WON}, ("partners", "count", "supply", "tax"),
              "과세기간 종료 다음 달 11일까지 전송된 전자세금계산서 합계(홈택스 조회값)")


def paper(**extra):
    return arr(obj({"business_no": BRN, "name": text(30, "거래처 상호"), "count": COUNT, "supply": WON, "tax": WON, **extra},
                   ("business_no", "count", "supply", "tax")), "종이 세금계산서와 늦게 전송된 전자세금계산서. 거래처마다 한 줄")


PERSON = obj({"partners": COUNT, "count": COUNT, "supply": WON, "tax": WON}, ("partners", "count", "supply", "tax"), "주민등록번호로 주고받은 분 합계")
TI_SALES = obj({"electronic": E_TOTAL, "electronic_individuals": PERSON, "paper": paper(liquor={"type": "boolean", "description": "주류 매출"}),
                "paper_individuals": PERSON})
TI_BUYS = obj({"electronic": E_TOTAL, "electronic_individuals": PERSON, "paper": paper(), "paper_individuals": PERSON})
INV_TOTAL = obj({"partners": COUNT, "count": COUNT, "amount": WON}, ("partners", "count", "amount"))
INV = obj({"electronic": INV_TOTAL, "paper": arr(obj({"business_no": BRN, "name": text(40, "거래처 상호"), "count": COUNT, "amount": WON},
                                                      ("business_no", "count", "amount")))}, desc="면세 계산서")
RATES = ["2/102", "4/104", "6/106", "8/108", "9/109"]
# 설명서 15773줄부터의 「환급계좌 및 사업용계좌개설 은행 여부」가 O 이고 취소선이 아닌 은행(005 는 취소선, 대표코드 081)
BANKS = ["002", "003", "004", "007", "011", "012", "020", "023", "027", "030", "031", "032", "034", "035", "037", "039", "045", "048", "050", "064",
         "071", "072", "073", "074", "075", "081", "088", "089", "090", "092"]
CARD_SUM = obj({"count": COUNT, "supply": WON, "tax": WON}, ("count", "supply", "tax"))
ASSET = obj({"count": COUNT, "supply": WON, "tax": WON}, ("count", "supply", "tax"))
ASSETS = obj({"buildings": ASSET, "machinery": ASSET, "vehicles": ASSET, "other": ASSET})
MONEY = {"type": "string", "pattern": r"^\d{1,12}(\.\d{1,2})?$", "description": "외화 금액. 글자로 넣는다(예: \"12500.50\")"}
FX = {"type": "string", "pattern": r"^\d{1,5}(\.\d{1,4})?$", "description": "환율. 글자로 넣는다(예: \"1385.2000\")"}
CURRENCY = {"type": "string", "pattern": r"^[A-Z]{3}$", "description": "통화코드(예: USD)"}
# 영세율매출명세서(I104000)의 칸. 앞 묶음은 부가가치세법, 뒤 묶음은 조세특례제한법 제105조·제107조 등
ZERO_VAT_ACT = {
    "direct_export": "직접수출", "intermediary_trade": "중계무역위탁판매..", "local_letter_of_credit": "내국신용구매확인", "koica_etc": "한국국제협력단",
    "consigned_processing": "수탁가공무역", "overseas_services": "국외에서제공하는용역", "international_transport": "선박항공기외국항행",
    "multimodal_transport": "국제복합운송계약", "nonresident_services": "국내비거주외국법인", "export_processing": "수출재화임가공용역",
    "foreign_vessels": "외국항행선박항공기등", "diplomatic_missions": "국내주재외교공관등", "tourism": "관광진흥법에따른",
    "foreigner_only_shops": "외국인전용판매장또는", "diplomats": "외교관등에게공급", "foreign_patients": "외국인환자유치용역",
}
ZERO_OTHER_ACT = {
    "defense": "방위산업물자및비상대비자원관리", "military_fuel": "군부대공급석유류", "urban_railway": "도시철도건설용역",
    "public_infrastructure": "국가지방자치단체에공급사회기반시설등", "disability_equipment": "장애인용보장구및장애인용정보통신기기등",
    "farm_equipment": "농민또는임업종사자에게공급하는농축임업용기자재", "fishing_equipment": "어민에게공급하는어업용기자재",
    "foreign_tourists": "외국인관광객등에게공급하는재화", "jeju_duty_free": "제주특별자치도면세품판매장",
}
ZERO_AMOUNT = obj({"supply": COUNT, "tax": {**WON, "description": "영세율이므로 0 이어야 한다. 넣지 않아도 된다"}}, ("supply",))
ZERO_RATED = obj({
    "tax_invoices": {**ZERO_AMOUNT, "description": "영세율 세금계산서분. sales.tax_invoices 합계 안에 이미 들어 있는 금액이다"},
    "other": {**ZERO_AMOUNT, "description": "세금계산서가 없는 영세율 매출(직접 수출 등)"},
    "by_law": obj({k: {**COUNT, "description": v} for k, v in (ZERO_VAT_ACT | ZERO_OTHER_ACT).items()},
                  desc="영세율매출명세서. 합계가 tax_invoices + other 와 같아야 한다"),
    "exports": obj({
        "goods": arr(obj({"declaration_no": {"type": "string", "pattern": r"^(?=(-*[0-9A-Z]){14,15}-*$)[0-9A-Z-]+$", "description": "수출신고번호 14~15자리"},
                          "shipped_on": DATE, "currency": CURRENCY, "rate": FX, "foreign": MONEY, "won": COUNT},
                         ("declaration_no", "shipped_on", "currency", "rate", "foreign", "won")), "수출하는 재화. 수출신고 한 건에 한 줄"),
        "other": obj({"count": COUNT, "foreign": MONEY, "won": COUNT}, ("count", "foreign", "won"), "기타 영세율 적용분 합계"),
    }, desc="수출실적명세서. 원화 합계는 other.supply 안에 들어 있어야 한다"),
    "documents": arr(obj({
        "reason": {"enum": ["01", "02"], "description": "01=개별소비세 신고 때 이미 냄, 02=전산매체나 전자무역기반사업자를 통해 냄"},
        "reason_text": text(60, "제출사유"), "name": text(40, "서류명"), "issuer": text(20, "발급자"), "issued_on": DATE, "shipped_on": DATE,
        "currency": CURRENCY, "rate": FX, "submitted_foreign": MONEY, "submitted_won": COUNT, "current_foreign": MONEY, "current_won": COUNT},
        ("reason", "reason_text", "name", "issuer", "issued_on", "shipped_on", "currency", "rate", "submitted_foreign", "submitted_won", "current_foreign",
         "current_won")), "영세율첨부서류제출명세서. 위 두 사유에 해당할 때만"),
}, ("by_law",), "영세율 매출. 세액은 늘 0")
RENTALS = obj({
    "address": text(70, "임대 부동산 소재지"),
    "deposit_rate": {"type": "string", "pattern": r"^\d(\.\d{1,2})?$", "description": "간주임대료 정기예금이자율(%). 2026년은 넣지 않으면 3.1"},
    "units": arr(obj({
        "floor": {"type": "string", "pattern": r"^[BML\d,-]{1,10}$", "description": "층. 지하 1층=B1, 1~3층=1-3"}, "building": text(30, "동"), "unit": text(10, "호"),
        "area_m2": {"type": "string", "pattern": r"^\d{1,7}(\.\d{1,2})?$", "description": "면적. 글자로 넣는다(예: \"85.5\")"},
        "tenant": text(30, "임차인 상호나 이름"), "tenant_no": {"type": "string", "pattern": r"^(\d{3}-?\d{2}-?\d{5}|\d{6}-?\d{7})$",
                                                         "description": "임차인 사업자등록번호나 주민등록번호"},
        "moved_in": {**DATE, "description": "과세기간 도중에 임차인이나 계약이 바뀌었을 때만"},
        "moved_out": {**DATE, "description": "과세기간 도중에 임차인이나 계약이 바뀌었을 때만"},
        "changed_on": {**DATE, "description": "계약 갱신일. 넣으면 moved_in·moved_out 도 필요하고, 갱신 전후를 두 줄로 나눈다"},
        "deposit": COUNT, "monthly_rent": COUNT, "rent": {**COUNT, "description": "이 신고 기간의 월세 수입 합계(부가세 제외)"}},
        ("floor", "area_m2", "tenant", "tenant_no", "deposit", "monthly_rent", "rent"))),
}, ("address", "units"), "부동산임대공급가액명세서. 업종코드 701101~701700, 921404 는 필수. 간주임대료는 계산해 주지만 sales.other 에도 직접 넣어야 한다")
PENALTIES = obj({
    "items": arr(obj({"code": {"enum": list(CODES), "description": ", ".join(f"{k}={v[0]}" for k, v in CODES.items())},
                      "base": {**COUNT, "description": "가산세를 매기는 공급가액이나 세액"}, "amount": {**COUNT, "description": "감면을 뺀 가산세액"}},
                     ("code", "base", "amount")), "직접 확인한 가산세. 코드마다 한 줄"),
    "late_filing": obj({
        "due_date": {**DATE, "description": "법정신고·납부기한. 25일이 토·일·공휴일이면 그다음 평일(국세기본법 제5조)"},
        "filed_on": {**DATE, "description": "기한후신고를 하는 날"},
        "paid_on": {**DATE, "description": "세금을 내는(낼) 날. 납부지연가산세를 items 에 직접 넣으면 뺀다"},
        "relief_percent": {"enum": [0, 20, 30, 50, 75], "description": "무신고가산세 감면율. 보통 날짜로 정해지므로 넣지 않는다. "
                           "감면 기한 끝이 휴일이었거나, 세무서가 결정할 것을 미리 알고 신고하면(0) 직접 넣는다"},
        "fraudulent": {"type": "boolean", "description": "부정행위로 신고하지 않은 경우(40%)"},
    }, ("due_date", "filed_on"), "기한후신고의 무신고(A2110·A2210·A4200)·납부지연(A9100) 가산세를 계산한다. 세금을 한 번에 낼 때만"),
})

INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "krvat 일반과세자 부가가치세 신고 입력(정기·기한후·조기환급)",
    **obj({
        "taxpayer_type": {"enum": ["general"], "description": "일반과세자"},
        "taxpayer": obj({
            "business_no": BRN,
            "owner_id_no": {"type": "string", "pattern": r"^\d{6}-?\d{7}$", "description": "개인은 주민등록번호, 법인은 법인등록번호"},
            "entity": {"enum": ["individual", "corporation"]},
            "trade_name": text(30, "상호"), "owner_name": text(15, "대표자 이름"),
            "business_address": text(70, "사업장 주소. 세금계산서합계표에는 앞 45바이트만 들어간다"), "business_phone": {"type": "string", "pattern": r"^[\d-]{7,14}$"},
            "owner_address": text(70, "사업자 주소"), "mobile": {"type": "string", "pattern": r"^[\d-]{9,14}$"}, "email": {"type": "string"},
            "business_type": text(20, "업태(예: 음식)"), "business_item": text(30, "종목(예: 한식)"),
            "industry_code": {"type": "string", "pattern": r"^\d{6}$", "description": "주업종코드 6자리"},
            "hometax_id": {"type": "string", "minLength": 1, "description": "파일을 올릴 홈택스 사용자 ID"},
        }, ("business_no", "owner_id_no", "entity", "trade_name", "owner_name", "business_address", "business_phone", "business_type",
            "business_item", "industry_code", "hometax_id")),
        "period": obj({"year": {"type": "integer", "minimum": 2026}, "half": {"enum": [1, 2]}, "stage": {"enum": ["preliminary", "final"]},
                       "filing": {"enum": ["regular", "late"], "description": "regular=정기신고(기본), late=기한후신고"},
                       "early_refund_month": {"enum": [1, 2], "description": "월별 조기환급신고. 예정·확정 석 달 가운데 첫 달까지면 1, 둘째 달까지면 2. 둘째 달만 신고하면 start 도 넣는다"},
                       "start": {**DATE, "description": "기본값과 다를 때만(예: 개업일, 예정신고를 한 뒤의 확정신고)"}},
                      ("year", "half", "stage"), "preliminary=예정신고, final=확정신고"),
        "written_on": {**DATE, "description": "작성일"},
        "sales": obj({
            "tax_invoices": TI_SALES,
            "card_cash": obj({
                "supply": WON, "tax": WON,
                "gross": obj({"card": WON, "cash_receipt": WON, "prepaid": WON}, desc="부가세를 포함한 과세 발행금액"),
                "exempt": obj({"card": WON, "cash_receipt": WON, "prepaid": WON}, desc="면세 발행금액"),
                "tips": obj({"card": WON, "cash_receipt": WON, "prepaid": WON}, desc="봉사료"),
                "invoiced_gross": {**WON, "description": "카드로 받고 세금계산서도 끊은 금액(부가세 포함). 신고서 (3)란에서 빠진다"},
            }, ("supply", "tax", "gross"), "신용카드·현금영수증 매출"),
            "other": obj({"supply": WON, "tax": WON}, ("supply", "tax"), "세금계산서·카드·현금영수증이 아닌 과세 매출(순수 현금 등)"),
            "zero_rated": ZERO_RATED,
            "by_industry": arr(obj({"business_type": text(30, "업태"), "business_item": text(50, "종목"),
                                    "industry_code": {"type": "string", "pattern": r"^\d{6}$"}, "amount": WON},
                                   ("business_type", "business_item", "industry_code", "amount")),
                               "과세표준명세. 합계 + excluded_from_income 이 과세표준과 같아야 한다. 없으면 주업종 한 줄로 만든다"),
            "excluded_from_income": {**WON, "description": "수입금액 제외(고정자산 매각 등)"},
        }),
        "purchases": obj({
            "tax_invoices": TI_BUYS,
            "fixed_assets": {**ASSETS, "description": "세금계산서로 산 고정자산. tax_invoices 합계 안에 이미 들어 있는 금액이다"},
            "non_deductible": arr(obj({"reason": {"enum": ["01", "02", "03", "04", "05", "06", "07", "08"]}, "count": COUNT, "supply": WON, "tax": WON},
                                      ("reason", "count", "supply", "tax")),
                                  "공제받지 못할 매입. 사유마다 한 줄이고 tax_invoices 합계 안에 이미 들어 있는 금액이다. 03=비영업용 승용차, 04=기업업무추진비, 05=면세사업 관련"),
            "cards": obj({
                "business_card": CARD_SUM, "cash_receipt": CARD_SUM, "freight_card": CARD_SUM,
                "other_cards": arr(obj({"card_no": {"type": "string", "pattern": r"^(\d-?){9,18}\d$", "description": "카드번호 10~19자리"}, "supplier_business_no": BRN, "count": COUNT,
                                        "supply": WON, "tax": WON}, ("card_no", "supplier_business_no", "count", "supply", "tax"))),
                "fixed_assets": {**ASSETS, "description": "카드·현금영수증으로 산 고정자산. 위 카드 매입 안에 이미 들어 있는 금액이다"},
            }, desc="공제 대상인 카드·현금영수증 매입만 넣는다"),
            "deemed_input": obj({
                "rate": {"enum": RATES, "description": "개인 음식점: 과세기간 매출 2억원(1년 4억원) 이하 9/109, 초과 8/108. "
                         "법인 음식점 6/106. 제조업 4/104(개인 과자점·떡방앗간 등 6/106), 그 밖 2/102"},
                "by_invoice": {**INV_TOTAL, "description": "계산서로 산 면세농산물 등. 확정신고는 예정신고분까지 포함한 당기 매입액"},
                "by_card": {**INV_TOTAL, "description": "카드로 산 면세농산물 등. 확정신고는 예정신고분까지 포함한 당기 매입액"},
                "sales_base": obj({"preliminary": WON, "final": WON}, ("preliminary", "final"),
                                  "면세농산물 등으로 만든 음식의 과세표준. 확정신고에 필수"),
                "already_claimed": obj({"preliminary": WON, "monthly": WON}),
            }, ("rate",), "의제매입세액(면세 농·축·수산물)"),
        }),
        "exempt_invoices": obj({"sales": INV, "purchases": INV}, desc="면세 계산서 합계표"),
        "exempt_sales": arr(obj({"business_type": text(30), "business_item": text(50), "industry_code": {"type": "string", "pattern": r"^\d{6}$"},
                                 "amount": WON}, ("business_type", "business_item", "industry_code", "amount")), "면세사업 수입금액"),
        "credits": obj({
            "e_invoice": obj({"count": COUNT, "credit": COUNT, "already_used": COUNT, "limit": COUNT, "small_business": {
                "type": "boolean", "description": "직전 연도 매출이 기준금액 미만인 개인사업자인지"}},
                ("count", "credit", "limit", "small_business"), "전자세금계산서 발급세액공제(개인만). credit 은 count × 200원과 limit - already_used 가운데 적은 금액까지"),
            "efiling": {"type": "boolean", "description": "본인이 직접 하는 확정신고의 전자신고 세액공제 5,000원"},
            "card_sales": {**COUNT, "description": "신용카드매출전표등 발행세액공제(개인만). 한도와 율은 직접 확인해 금액으로 넣는다"},
        }),
        "prepaid": obj({"preliminary_notice": {**WON, "description": "예정고지세액"},
                        "preliminary_unrefunded": {**WON, "description": "예정신고 미환급세액"}}, desc="확정신고에만 넣는다"),
        "penalties": PENALTIES,
        "rentals": RENTALS,
        "decline_early_refund": {"type": "boolean", "description": "영세율·고정자산 매입이 있어도 조기환급을 받지 않고 일반환급으로 한다"},
        "refund_account": obj({"bank_code": {"enum": BANKS, "description": "환급계좌로 쓸 수 있는 은행코드 3자리"}, "account_no": {"type": "string", "pattern": r"^[\d-]{6,20}$"}},
                              ("bank_code", "account_no")),
        "premises": obj({
            "owned": {"type": "boolean"}, "land_m2": COUNT, "floors_below": COUNT, "floors_above": COUNT, "floor_area_m2": COUNT, "total_area_m2": COUNT,
            "rooms": COUNT, "tables": COUNT, "chairs": COUNT, "parking": {"type": "boolean"}, "employees": COUNT, "cars": COUNT, "trucks": COUNT,
            "monthly_thousand_won": obj({"deposit": COUNT, "rent": COUNT, "electricity_gas": COUNT, "water": COUNT, "labor": COUNT, "other": COUNT},
                                        desc="천원 단위"),
        }, ("owned", "tables", "chairs", "employees"), "사업장현황명세서. 음식·숙박·일부 서비스업은 필수"),
    }, ("taxpayer", "period", "written_on")),
}


def validate(value, schema=INPUT_SCHEMA, path="$"):
    """이 파일이 쓰는 만큼의 JSON Schema 만 검사한다(외부 패키지 없이)."""
    out = []

    def bad(msg, fix=""):
        out.append(issue("INPUT_INVALID", f"{path}: {msg}", path=path, got=value if not isinstance(value, (dict, list)) else None, fix=fix))

    if "enum" in schema:
        if value not in schema["enum"] or isinstance(value, bool):
            bad("허용되지 않는 값입니다.", f"가능한 값: {schema['enum']}")
        return out
    kind = schema.get("type")
    py = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool}[kind]
    if not isinstance(value, py) or (kind == "integer" and isinstance(value, bool)):
        bad(f"{kind} 이어야 합니다.", "금액은 쉼표 없는 정수로 넣으세요." if kind == "integer" else "")
        return out
    if kind == "object":
        for k in schema["required"]:
            if k not in value:
                out.append(issue("INPUT_MISSING", f"{path}.{k} 가 필요합니다.", path=f"{path}.{k}", fix=schema["properties"][k].get("description", "")))
        for k, v in value.items():
            if k not in schema["properties"]:
                out.append(issue("INPUT_UNKNOWN", f"{path}.{k} 는 없는 항목입니다.", path=f"{path}.{k}", fix=f"가능한 항목: {', '.join(schema['properties'])}"))
            else:
                out += validate(v, schema["properties"][k], f"{path}.{k}")
    elif kind == "array":
        for n, v in enumerate(value):
            out += validate(v, schema["items"], f"{path}[{n}]")
    elif kind == "string":
        if len(value) < schema.get("minLength", 0) or ("pattern" in schema and not re.match(schema["pattern"], value)):
            bad("형식이 맞지 않습니다.", schema.get("description", "") or f"형식: {schema.get('pattern', '')}")
    elif value < schema.get("minimum", value):
        bad(f"{schema['minimum']} 이상이어야 합니다.")
    return out
