import json
from functools import lru_cache
from importlib import resources

from .issues import KrvatError, issue

LATEST = "2026-11"


@lru_cache
def load_spec(edition=LATEST):
    path = resources.files(__package__) / "specs" / f"{edition}.json"
    if not path.is_file():
        known = sorted(p.name[:-5] for p in (resources.files(__package__) / "specs").iterdir() if p.name.endswith(".json"))
        raise KrvatError(issue("SPEC_NOT_FOUND", f"{edition} 판 서식 정의가 없습니다.", fix=f"가능한 판: {', '.join(known)}"))
    return json.loads(path.read_text(encoding="utf8"))


def get_record(spec, rid):
    rec = spec["records"].get(rid)
    if rec is None:
        near = [r for r in spec["records"] if r.split(".")[0] == rid.split(".")[0]]
        raise KrvatError(issue("RECORD_UNKNOWN", f"'{rid}' 레코드가 없습니다.", record=rid,
                               fix=f"비슷한 이름: {', '.join(near)}" if near else "`krvat records` 로 목록을 보세요."))
    if rec["anomalies"]:
        raise KrvatError(issue("RECORD_UNSUPPORTED", f"'{rid}' 는 국세청 설명서의 길이 표기가 서로 맞지 않아 지원하지 않습니다.",
                               record=rid, expected=rec["anomalies"]))
    return rec


def fixed_value(field):
    """항상 같은 값을 넣는 칸이면 그 값. 고를 수 있거나 자유 입력이면 None."""
    import re
    if field["name"] in ("자료구분", "서식코드", "레코드구분", "권번호"):
        text = field.get("check") or field.get("null") or ""
        found = re.findall(r"[A-Z]\d{6}|\d+|\b[A-Z]{1,2}\b", text.replace("Fix", ""))
        if len(set(found)) == 1:
            return found[0]
    return None
