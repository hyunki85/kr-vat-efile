"""국세청 「부가가치세 전자신고 파일설명서」(.doc) → src/krvat/specs/<판>.json

    uv run --with olefile python tools/extract_spec.py spec/파일설명서.doc 2026-11

표마다 '길이'의 합이 '누적길이'와 같은지 검사한다. 어긋난 레코드는 anomalies 에 적고,
krvat 은 그 레코드로 파일 만들기를 거부한다(추측해서 맞추지 않는다).
"""
import hashlib
import json
import re
import sys
from pathlib import Path

from doc_text import doc_text

TYPE = re.compile(r"^(CHAR|NUMBER|NUM)$", re.IGNORECASE)
SIZE = re.compile(r"^(\d+)(?:\s*[,.]\s*(\d+))?$")
FORM_NO = re.compile(r"^\(\s*[0-9가-힣]+\s*\)$")
GROUP = re.compile(r"\((합계분|사업자번호발행분|주민번호발행분|사업자번호수취분|주민번호수취분|[^()]{2,12}(?:발행|수취|발급)분)\)")


def clean(s):
    return " ".join(s.replace("\u00a0", " ").replace("\x08", " ").split())


def rows(cells):
    """(번호, 이름, 신고서항목, 종류, 길이, 소수, 누적, 비고, 점검, 앞쪽 원문) 을 차례로 낸다."""
    i, last = 0, 0
    while i < len(cells) - 4:
        size, cum = SIZE.match(clean(cells[i + 2]).strip("()")), clean(cells[i + 3])
        if TYPE.match(clean(cells[i + 1])) and size and cum.isdigit():
            name, form_no, back = clean(cells[i].split("\r\r")[-1]), "", i
            while (not name or FORM_NO.match(name)) and back > last:
                form_no = form_no or name
                back -= 1
                name = clean(cells[back])
            yield {
                "name": name, "form_no": form_no.strip("() "), "type": "NUMBER" if clean(cells[i + 1]).upper().startswith("NUM") else "CHAR",
                "length": int(size[1]), "scale": int(size[2] or 0), "end": int(cum),
                "null": clean(cells[i + 4]), "check": clean(cells[i + 5]) if i + 5 < len(cells) else "",
            }, "\x07".join(cells[last:i])
            i += 4
            last = i + 1
        else:
            i += 1


def extract(path):
    text = doc_text(path)
    titles = dict(re.findall(r"([^\x07\r]{3,60})\x07([A-Z]\d{6})\x07", text))
    by_code = {}
    for title, code in titles.items():
        by_code.setdefault(code, clean(title))
    records, cur, group = [], None, ""
    for f, before in rows(text.split("\x07")):
        if cur is None or f["end"] == f["length"]:
            cur, group = {"fields": []}, ""
            records.append(cur)
        found = GROUP.findall(before)
        if found and cur["fields"]:
            group = found[-1]
        if group and f["name"] != "공란":
            f["name"] = f"{group}_{f['name']}"
        cur["fields"].append(f)
    return [finish(r, by_code) for r in records]


def finish(rec, by_code):
    fields, seen, total, bad = rec["fields"], {}, 0, []
    for n, f in enumerate(fields):
        if f["name"] == "음수표시":
            f["name"] = fields[n + 1]["name"] + "_음수표시"
        key = re.sub(r"\s+", "", f["name"])
        seen[key] = seen.get(key, 0) + 1
        f["name"] = key if seen[key] == 1 else f"{key}_{seen[key]}"
        total += f["length"]
        if total != f["end"]:
            bad.append(f"{f['name']}: 길이 합 {total}, 표의 누적길이 {f['end']}")
            total = f["end"]
        f["start"] = f["end"] - f["length"]
        f["required"] = f["null"].lower().replace(" ", "").startswith("notnull")
        f["sign"] = "multikey" if "Multi-Key" in f["check"] else "minus"
    code = next((re.search(r"[A-Z]\d{6}", f["check"] + f["null"]) for f in fields[:3] if "서식코드" in f["name"]), None)
    codes = re.findall(r"[A-Z]\d{6}", fields[1]["check"]) if "서식코드" in fields[1]["name"] else []
    mark = fields[0]["check"] or fields[0]["null"]
    first = re.search(r"\d+", mark) or re.search(r"[A-Z]+", mark)
    kind = first[0] if first else ""
    return {"kind": kind, "codes": codes, "code": code[0] if code else "", "title": by_code.get(code[0], "") if code else "",
            "length": total, "anomalies": bad, "fields": fields}


FIXED_TITLES = {
    "HEAD": "신고서 머리(공통)", "VAT.15": "수입금액 등(과세표준명세·면세수입금액)", "VAT.14": "공제감면", "VAT.13": "가산세",
    "VAT.16": "영세율 상호주의",
    "TI.7": "세금계산서합계표 표지", "TI.1": "매출 자료(전자 외)", "TI.3": "매출 합계(전자 외)", "TI.5": "매출 합계(전자)",
    "TI.2": "매입 자료(전자 외)", "TI.4": "매입 합계(전자 외)", "TI.6": "매입 합계(전자)",
    "INV.A": "계산서합계표 제출자", "INV.B": "계산서합계표 제출의무자", "INV.C17": "매출 집계(전자 외)", "INV.D17": "매출처별 명세(전자 외)",
    "INV.E17": "매출 집계(전자)", "INV.C18": "매입 집계(전자 외)", "INV.D18": "매입처별 명세(전자 외)", "INV.E18": "매입 집계(전자)",
    "EXP.A": "수출실적명세서 표지", "EXP.B": "수출실적명세서 합계", "EXP.C": "수출실적명세서 자료",
    "CARD.HL": "신용카드매출전표등 수령명세서 제출자", "CARD.DL": "신용카드매출전표등 수령명세서 자료", "CARD.TL": "신용카드매출전표등 수령명세서 합계",
}


def name_records(recs):
    out = {}
    for n, r in enumerate(recs):
        kind, length = r["kind"], r["length"]
        second = next((f["check"] for f in r["fields"][1:2] if f["name"] == "자료구분"), "")
        if n == 0:
            rid = "HEAD"
        elif len(r["codes"]) > 1:
            rid = f"VAT.{kind}"
        elif r["code"]:
            rid = f"{r['code']}.{kind}"
        elif length == 170:
            rid = f"TI.{kind}"
        elif length == 230:
            rid = f"INV.{kind}{second}"
        elif length == 180:
            rid = f"EXP.{kind}"
        elif length == 140:
            rid = "CARD." + r["fields"][0]["null"]
        else:
            rid = f"OLD{n}.{kind}"
        if rid in ("INV.A18", "INV.B18"):
            continue  # 설명서: 매출 A·B 레코드와 공동으로 쓰면서 삭제됨
        if rid in out:
            raise SystemExit(f"레코드 이름이 겹친다: {rid}")
        if rid == "EXP.C":  # 표에는 없고 「공통유의사항」에 적혀 있다: 금액란의 음수는 Multi-Key
            for f in r["fields"]:
                if f["name"] in ("외화금액", "원화금액"):
                    f["sign"] = "multikey"
        r["title"] = FIXED_TITLES.get(rid, r["title"])
        out[rid] = {"title": r["title"], "length": length, "anomalies": r["anomalies"], "fields": [
            {k: f[k] for k in ("name", "form_no", "type", "start", "length", "scale", "required", "sign", "null", "check") if f[k] not in ("", 0) or k in ("start", "length")}
            for f in r["fields"]]}
    return out


if __name__ == "__main__":
    src, edition = sys.argv[1], sys.argv[2]
    recs = name_records(extract(src))
    spec = {"edition": edition, "source": {
        "title": "부가가치세 전자신고 파일설명서", "publisher": "국세청", "where": "홈택스 > 자료실",
        "sha256": hashlib.sha256(Path(src).read_bytes()).hexdigest()}, "records": recs}
    dst = Path(__file__).parent.parent / "src/krvat/specs" / f"{edition}.json"
    dst.write_text(json.dumps(spec, ensure_ascii=False, indent=1) + "\n", encoding="utf8")
    print(f"레코드 {len(recs)} · 항목 {sum(len(r['fields']) for r in recs.values())} → {dst}")
    for rid, r in recs.items():
        if r["anomalies"]:
            print("  확인 필요", rid, r["title"], r["anomalies"])
