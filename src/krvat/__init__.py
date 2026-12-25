"""국세청 홈택스 부가가치세 파일변환신고 파일을 만들고, 읽고, 검사한다.

    import krvat
    r = krvat.build(data)                # 입력 dict → 파일 내용·요약·문제 목록 (파일은 쓰지 않는다)
    if not krvat.errors(r["issues"]):
        open(r["filename"], "xb").write(r["bytes"])

입력을 읽을 수 없거나 계산을 못 하면 `KrvatError` 가 나고, `.issues` 에 고칠 것이 모두 들어 있다.
"""
import os
from pathlib import Path
from typing import Any, TypedDict

from .checks import check_file
from .codec import decode_file, encode_file
from .filing import build_filing
from .inputs import INPUT_SCHEMA
from .issues import KrvatError, issue
from .spec import fixed_value, get_record, load_spec

__version__ = "0.2.0"
__all__ = [
    "KrvatError", "build", "build_filing", "card_purchases", "check", "check_file", "decode_file", "encode", "encode_file", "errors", "load_spec",
    "parse", "record_schema", "records", "schema",
]

Issue = dict[str, Any]
Source = bytes | str | os.PathLike[str]
TAXPAYER_TYPES = ["general", "simplified"]


class Record(TypedDict):
    record: str
    fields: dict[str, Any]


class BuildResult(TypedDict):
    filename: str
    bytes: bytes
    records: list[Record]
    summary: dict[str, Any]
    issues: list[Issue]


class ParseResult(TypedDict):
    records: list[dict[str, Any]]
    issues: list[Issue]


class CardPurchases(TypedDict):
    cards: dict[str, Any]
    review: list[dict[str, Any]]
    summary: dict[str, Any]
    issues: list[Issue]


def read_source(source: Source) -> bytes:
    """바이트는 그대로, 경로는 읽어서 돌려준다."""
    if isinstance(source, bytes):
        return source
    try:
        return Path(source).read_bytes()
    except OSError as e:
        raise KrvatError(issue("FILE_READ", f"파일을 읽지 못했습니다: {e}", path=str(source))) from None


def missing_part(what):
    return KrvatError(issue("NOT_IMPLEMENTED", f"이 버전({__version__})에는 {what} 기능이 없습니다.", fix="krvat 을 새 버전으로 바꾸세요."))


def schema(taxpayer_type: str = "general") -> dict[str, Any]:
    """`build` 입력의 JSON Schema. taxpayer_type 은 general(일반과세자) 또는 simplified(간이과세자)."""
    if taxpayer_type == "general":
        return INPUT_SCHEMA
    if taxpayer_type != "simplified":
        raise KrvatError(issue("INPUT_INVALID", "taxpayer_type 은 general 이나 simplified 여야 합니다.", path="$.taxpayer_type", got=taxpayer_type,
                               expected=TAXPAYER_TYPES))
    try:
        from .simplified import SIMPLIFIED_SCHEMA
    except ImportError:
        raise missing_part("간이과세자 신고") from None
    return SIMPLIFIED_SCHEMA


def build(data: dict[str, Any]) -> BuildResult:
    """신고 입력 → 파일 내용과 요약. 최상위 taxpayer_type 이 simplified 면 간이과세자, 없거나 general 이면 일반과세자 신고."""
    kind = data.get("taxpayer_type") if isinstance(data, dict) else None
    if kind in (None, "general"):
        return build_filing({k: v for k, v in data.items() if k != "taxpayer_type"} if isinstance(data, dict) else data)
    schema(kind)  # 모르는 값이거나 아직 없는 기능이면 여기서 알린다
    from .simplified import build_simplified
    return build_simplified(data)


def check(source: Source, edition: str | None = None) -> list[Issue]:
    """파일(경로나 바이트)을 검사해 문제 목록을 돌려준다. 빈 목록이어도 홈택스 검증을 통과했다는 뜻은 아니다."""
    return check_file(read_source(source), edition)


def parse(source: Source, edition: str | None = None, *, full: bool = True) -> ParseResult:
    """파일(경로나 바이트) → 레코드 목록. full=False 면 0 과 빈칸을 뺀다. full=True 의 records 는 `encode` 에 그대로 넣을 수 있다."""
    found, issues = decode_file(read_source(source), edition)
    if not full:
        found = [{**r, "fields": {k: v for k, v in r["fields"].items() if v not in ("", 0, None)}} for r in found]
    return {"records": found, "issues": issues}


def encode(records: list[Record], edition: str | None = None) -> bytes:
    """레코드 목록 → 파일 내용. 계산은 하지 않는다. `build` 가 만들지 못하는 서식을 직접 채울 때 쓴다."""
    return encode_file(records, edition)


def records(find: str = "", edition: str | None = None) -> list[dict[str, Any]]:
    """서식(레코드) 목록. find 를 주면 이름이나 제목에 그 말이 든 것만."""
    spec = load_spec(edition) if edition else load_spec()
    return [{"record": k, "title": r["title"], "bytes": r["length"], "supported": not r["anomalies"]}
            for k, r in spec["records"].items() if find in k or find in r["title"]]


def record_schema(record: str, edition: str | None = None) -> dict[str, Any]:
    """레코드 한 개의 칸 정의(이름·위치·길이·늘 같은 값)."""
    rec = get_record(load_spec(edition) if edition else load_spec(), record)
    return {"record": record, "title": rec["title"], "bytes": rec["length"], "fields": [
        {k: v for k, v in {**f, "fixed": fixed_value(f)}.items() if v is not False and v not in (None, "")} for f in rec["fields"] if f["name"] != "공란"]}


def card_purchases(source: Source, business_no: str | None = None, columns: dict[str, str | None] | None = None) -> CardPurchases:
    """카드·현금영수증 매입 내역(CSV·xlsx 경로나 바이트)을 모은다. cards 는 `build` 입력의 purchases.cards 에 넣고, review 는 사람이 공제 여부를 고른다.

    머리글을 알아보지 못하면 columns 로 짝지어 준다: {"supply": "파일의 머리글"}. 파일 전체가 한 갈래면 {"kind": "=business_card"}.
    """
    if columns is not None and not (isinstance(columns, dict) and all(v is None or isinstance(v, str) for v in columns.values())):
        raise KrvatError(issue("INPUT_INVALID", "columns 는 칸 이름과 머리글을 짝지은 것이어야 합니다.", path="columns", fix='예: {"supply": "공급가액"}'))
    try:
        from .ledger import read_ledger, summarize
    except ImportError:
        raise missing_part("매입 내역 모으기") from None
    return summarize(read_ledger(read_source(source), columns), business_no)


def errors(issues: list[Issue]) -> list[Issue]:
    """문제 가운데 반드시 고쳐야 하는 것(severity 가 error)만."""
    return [i for i in issues if i["severity"] == "error"]
