"""가산세 코드표와 기한후신고의 무신고·납부지연 가산세 계산.

코드는 국세청 설명서 「6) 부가가치세 가산세 신고서 레코드」, 율은 부가가치세법 제60조와 국세기본법 제47조의2~제47조의4 이다.
법 조문은 2026-12-25 에 국가법령정보센터 현행판(국세기본법 제21987호, 시행령 제36125호)으로 확인했다.
"""
from calendar import monthrange
from datetime import date, timedelta

from .issues import KrvatError, issue

# 코드: (이름, 법정 최고율 ‰). 최고율은 오타를 잡는 데만 쓴다. None 은 율을 확인하지 않은 코드나 날짜로 계산하는 코드
CODES = {
    "B1100": ("사업자미등록 등", 20),                       # 부가세법 60조 1항(미등록 1%, 타인명의 2%)
    "B3100": ("세금계산서 지연발급 등", 10),                 # 60조 2항 1·5호
    "B3200": ("세금계산서 지연수취", 5),                     # 60조 7항 1호
    "B3400": ("세금계산서 미발급 등", 20),                   # 60조 2항 2호
    "B3700": ("세금계산서 가공발급·수취 등", 40),             # 60조 3항. 설명서: 2026년 귀속분부터 B3400 에서 갈라짐
    "B4300": ("전자세금계산서 지연전송", 3),                  # 60조 2항 3호
    "B4100": ("전자세금계산서 미전송", 5),                   # 60조 2항 4호
    "B5100": ("세금계산서합계표 제출 불성실", 5),              # 60조 6항 1·2호, 7항 2·3호
    "B5300": ("세금계산서합계표 지연제출", 3),                 # 60조 6항 3호
    "A2110": ("무신고(일반)", 200),                       # 국기법 47조의2 1항 2호
    "A2210": ("무신고(부당)", 600),                       # 47조의2 1항 1호(40%, 역외거래 60%)
    "A3110": ("과소·초과환급신고(일반)", 100),               # 47조의3 1항
    "A3210": ("과소·초과환급신고(부당)", 600),
    "A9100": ("납부지연", None),                          # 47조의4
    "A4200": ("영세율 과세표준신고 불성실", 5),               # 47조의2 2항 2호, 47조의3 2항 2호
    "B7100": ("현금매출명세서 불성실", 10),                  # 부가세법 60조 8항
    "B7200": ("부동산임대공급가액명세서 불성실", 10),           # 60조 8항
    "B9100": ("매입자납부특례 거래계좌 미사용", None),
    "B9200": ("매입자납부특례 거래계좌 지연입금", None),
    "B8200": ("신용카드매출전표등 수령명세서 미제출·과다기재", 5),  # 60조 5항
}
NO_FILING = ("A2110", "A2210")

DAILY = 22                          # 1일 10만분의 22: 국세기본법 시행령 27조의4 1항
PAY_RULE_FROM = date(2026, 7, 1)    # 47조의4 1항 1호 개정(법률 21212호, 납부일의 "전날"까지)의 시행일
AMENDED_FROM = date(2027, 1, 1)     # 아래 두 규칙이 바뀌는 날. 국회예산정책처 「2026년 개정세법 심의 결과 및 주요 내용」(2026.12) 187·188·214쪽
NEAR = 7


def month_limit(due, months):
    """기한이 지난 뒤 n개월이 끝나는 날. 국세기본법 4조가 따르는 민법 160조: 다음 날부터 세고, 마지막 달에 그날이 없으면 말일."""
    start = due + timedelta(days=1)
    y, m = divmod(start.year * 12 + start.month - 1 + months, 12)
    last = monthrange(y, m + 1)[1]
    return date(y, m + 1, last) if start.day > last else date(y, m + 1, start.day) - timedelta(days=1)


def relief_percent(due, filed, final_due=None):
    """기한후신고의 무신고가산세 감면율(%). 국세기본법 48조 2항 2호, 예정신고는 확정신고기한(final_due)까지 50%(같은 항 3호 라목).

    감면 기한의 마지막 날이 토·일·공휴일이었는지는 여기서 알 수 없다. 그 직후에 신고했으면 짐작하지 않고 묻는다.
    """
    def ask(code, message, fix):
        raise KrvatError(issue(code, message, path="$.penalties.late_filing.relief_percent", fix=fix))

    if filed >= AMENDED_FROM and (filed - due).days <= NEAR:
        ask("RULE_EXPIRED", "2027년부터 1주일 안의 기한후신고는 감면율이 75%로 바뀝니다. 공포된 조문과 적용례를 아직 확인하지 못했습니다.",
            "국세기본법 제48조 제2항을 확인해 relief_percent 에 직접 넣으세요.")
    steps = [(final_due, 50)] if final_due else [(month_limit(due, 1), 50)]
    for limit, percent in [*steps, (month_limit(due, 3), 30), (month_limit(due, 6), 20)]:
        if filed <= limit:
            return percent
        if (filed - limit).days <= NEAR:
            ask("RELIEF_AMBIGUOUS", f"감면율이 바뀌는 날({limit})의 {(filed - limit).days}일 뒤 신고입니다. 그날이 토·일요일이나 공휴일이었으면 다음 평일까지 {percent}%입니다.",
                "그날이 쉬는 날이었는지 확인해 relief_percent 에 직접 넣으세요.")
    return 0


def no_filing(tax, zero_rated, relief, fraudulent=False):
    """무신고가산세. tax 는 가산세를 더하기 전의 납부할 세액(예정고지 등을 뺀 뒤), zero_rated 는 영세율 과세표준. 원 미만은 버린다."""
    out = []
    if tax > 0:
        rate = 40 if fraudulent else 20  # 47조의2 1항. 역외거래 부정행위(60%)는 직접 넣는다
        out.append({"code": "A2210" if fraudulent else "A2110", "base": tax, "amount": tax * rate * (100 - relief) // 10_000})
    if zero_rated > 0:
        out.append({"code": "A4200", "base": zero_rated, "amount": zero_rated * 5 * (100 - relief) // 100_000})
    return out


def late_payment(tax, due, paid):
    """납부고지를 받기 전에 스스로 내는 경우의 납부지연가산세(47조의4 1항 1호). 고지 뒤의 3%와 월 단위 가산은 다루지 않는다."""
    if due >= AMENDED_FROM or paid < PAY_RULE_FROM:
        raise KrvatError(issue("RULE_EXPIRED", "납부지연가산세의 날짜 세는 법은 2026년 7월 1일 이후에 내고 납부기한이 2026년 안인 경우만 확인했습니다.",
                               path="$.penalties.late_filing.paid_on",
                               fix="2027년 이후 기한은 납부일까지 세도록 바뀝니다. 홈택스에서 계산해 penalties.items 에 A9100 으로 넣고 paid_on 은 빼세요."))
    days = max(0, (paid - due).days - 1)  # 기한 다음 날부터 납부일의 전날까지
    amount = max(0, tax) * days * DAILY // 100_000
    return [{"code": "A9100", "base": tax, "amount": amount}] if amount else []
