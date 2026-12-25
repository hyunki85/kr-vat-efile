"""레코드 ↔ 바이트. 규칙은 설명서 'Ⅰ. 5. 수록시 유의사항'과 '8. 서식 수록 순서 및 주의사항'을 따른다.

- 한글은 KSC-5601 2바이트 완성형(EUC-KR), 줄 끝은 CR/LF
- 문자는 왼쪽부터 쓰고 남는 자리는 공백, 숫자는 앞을 0 으로 채운다
- 음수는 맨 앞 '-' 이고, 세금계산서합계표·수출실적명세서만 Multi-Key(끝자리 글자)로 쓴다
"""
from decimal import Decimal, InvalidOperation

from .issues import KrvatError, issue
from .spec import fixed_value, get_record, load_spec

ENC = "euc-kr"
MULTIKEY = "}JKLMNOPQR"


def in_charset(char):
    """파이썬 euc-kr 은 완성형에 없는 글자('뷁')를 오류 없이 자모 8바이트로 풀어 쓰므로 길이로 가려낸다."""
    try:
        return len(char.encode(ENC)) <= 2
    except UnicodeEncodeError:
        return False


def encode_field(field, value, rid):
    where = {"record": rid, "field": field["name"]}
    length = field["length"]
    if value is None or value == "":
        value = fixed_value(field)
    if field["type"] == "NUMBER":
        if value is None:
            blank = "SPACE" in field.get("check", "") or "공란" in field.get("check", "") or field.get("null", "").startswith("Null")
            return (b" " if blank else b"0") * length
        return _number(field, value, where).encode("ascii")
    text = "" if value is None else str(value)
    if "\n" in text or "\r" in text or "\t" in text:
        raise KrvatError(issue("TEXT_CONTROL", f"{field['name']}에 줄바꿈이나 탭이 있습니다.", fix="한 줄로 바꾸세요.", got=text, **where))
    bad = next((c for c in text if not in_charset(c)), None)
    if bad:
        raise KrvatError(issue("TEXT_CHARSET", f"{field['name']}의 '{bad}' 글자는 국세청 한글 코드(KSC-5601)에 없습니다.",
                               fix="소리나는 대로 한글로 바꾸거나 그 글자를 빼세요.", got=text, **where))
    raw = text.encode(ENC)
    if len(raw) > length:
        raise KrvatError(issue("TEXT_TOO_LONG", f"{field['name']}이(가) {len(raw)}바이트라 {length}바이트 칸을 넘습니다.",
                               fix=f"한글은 2바이트입니다. 한글 {length // 2}자 안으로 줄이세요.", got=text, expected=f"{length}바이트 이하", **where))
    return raw.ljust(length)


def _number(field, value, where):
    length, scale = field["length"], field.get("scale", 0)
    try:
        num = Decimal(str(value).replace(",", "") if isinstance(value, str) else str(value))
        shifted = num.scaleb(scale)
        if not num.is_finite() or shifted != shifted.to_integral_value():
            raise InvalidOperation
    except InvalidOperation:
        raise KrvatError(issue("NUMBER_FORMAT", f"{field['name']}은(는) " + (f"소수 {scale}자리까지의 숫자" if scale else "정수") + "여야 합니다.",
                               got=value, **where)) from None
    n = int(shifted)
    digits = str(abs(n))
    if field["sign"] == "multikey":
        text = digits.zfill(length)
        if n < 0:
            text = text[:-1] + MULTIKEY[int(text[-1])]
    else:
        text = "-" + digits.zfill(length - 1) if n < 0 else digits.zfill(length)
    if len(text) > length:
        raise KrvatError(issue("NUMBER_TOO_LONG", f"{field['name']} 값이 {length}자리를 넘습니다.", got=value, **where))
    return text


def decode_field(field, raw, rid=""):
    text = raw.decode(ENC)
    if field["type"] == "CHAR":
        return text.rstrip(" ")
    if not text.strip():
        return None
    last = text[-1]
    if field["sign"] == "multikey" and last in MULTIKEY:
        text = "-" + text[:-1] + str(MULTIKEY.index(last))
    digits = text.removeprefix("-")
    if not (digits.isascii() and digits.isdigit()):
        raise ValueError(text)
    if field.get("scale"):
        return str(Decimal(text).scaleb(-field["scale"]))
    return int(text)


def encode_record(spec, rid, values):
    rec = get_record(spec, rid)
    names = {f["name"] for f in rec["fields"]}
    problems = [issue("FIELD_UNKNOWN", f"'{rid}' 에 '{k}' 칸이 없습니다.", record=rid, field=k,
                      fix=f"`krvat schema {rid}` 로 칸 이름을 확인하세요.") for k in values if k not in names]
    out = b""
    for f in rec["fields"]:
        try:
            out += encode_field(f, values.get(f["name"]), rid)
        except KrvatError as e:
            problems += e.issues
    if problems:
        raise KrvatError(problems)
    assert len(out) == rec["length"]
    return out


def encode_file(records, edition=None):
    """[{"record": "HEAD", "fields": {...}}, ...] → 파일 바이트. 오류는 모아서 한 번에 알린다."""
    spec = load_spec(edition) if edition else load_spec()
    lines, problems = [], []
    for n, r in enumerate(records, 1):
        try:
            lines.append(encode_record(spec, r["record"], r["fields"]))
        except KrvatError as e:
            problems += [dict(i, line=n) for i in e.issues]
    if problems:
        raise KrvatError(problems)
    return b"".join(line + b"\r\n" for line in lines)


def identify(spec, line):
    """한 줄이 어느 레코드인지 앞글자와 길이로 가린다."""
    head = line[:9].decode("ascii", "replace")
    kind, code = head[:2], head[2:9]
    recs = spec["records"]
    if kind in ("11", "12") and code in ("I103200", "I106000"):
        return "HEAD"
    if kind in ("13", "14", "15", "16") and code in ("I103200", "I106000"):
        return f"VAT.{kind}"
    if f"{code}.{kind}" in recs:
        return f"{code}.{kind}"
    if kind in ("HL", "DL", "TL"):
        return f"CARD.{kind}"
    size = len(line)
    for prefix, length in (("TI", 170), ("INV", 230), ("EXP", 180)):
        if abs(size - length) <= 5 and prefix == "INV" and head[0] in "CDE":
            return f"INV.{head[0]}{head[1:3]}" if f"INV.{head[0]}{head[1:3]}" in recs else None
        if abs(size - length) <= 5 and f"{prefix}.{head[0]}" in recs:
            return f"{prefix}.{head[0]}"
    return None


def decode_file(data, edition=None):
    """파일 바이트 → 레코드 목록. 읽을 수 없는 줄은 issues 에 남긴다."""
    spec = load_spec(edition) if edition else load_spec()
    records, problems = [], []
    lines = data.split(b"\r\n")
    for n, line in enumerate(lines[:-1] if lines[-1] == b"" else lines, 1):
        if b"\n" in line or b"\r" in line:
            problems.append(issue("LINE_END", "CR/LF 가 아닌 줄바꿈이 섞여 있습니다.", line=n, fix="모든 줄을 CR/LF 로 끝내세요."))
            continue
        rid = identify(spec, line)
        if rid is None:
            problems.append(issue("RECORD_UNKNOWN", "어느 서식인지 알 수 없는 줄입니다.", line=n, got=line[:9].decode(ENC, "replace")))
            continue
        rec = spec["records"][rid]
        if len(line) != rec["length"]:
            problems.append(issue("LINE_LENGTH", f"{rid} 줄은 {rec['length']}바이트여야 하는데 {len(line)}바이트입니다.", line=n, record=rid,
                                  expected=rec["length"], got=len(line), fix="편집기로 파일을 고치지 말고 다시 만드세요."))
            continue
        values = {}
        for f in rec["fields"]:
            raw = line[f["start"]:f["start"] + f["length"]]
            try:
                values[f["name"]] = decode_field(f, raw)
            except UnicodeDecodeError:
                problems.append(issue("TEXT_CHARSET", f"{f['name']}의 한글이 깨져 있습니다(EUC-KR 이 아님).", line=n, record=rid, field=f["name"]))
            except ValueError:
                problems.append(issue("NUMBER_FORMAT", f"{f['name']}은(는) 0 으로 채운 숫자여야 합니다.", line=n, record=rid, field=f["name"],
                                      got=raw.decode(ENC, "replace")))
        records.append({"line": n, "record": rid, "fields": values})
    return records, problems
