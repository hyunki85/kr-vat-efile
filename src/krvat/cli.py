"""명령줄 도구. 결과는 언제나 표준출력에 JSON 한 덩어리다.

끝남 코드: 0 = 문제없음, 1 = 고쳐야 할 오류 있음, 2 = 명령을 잘못 씀
"""
import argparse
import json
import sys
from pathlib import Path

import krvat

from .issues import KrvatError, issue

CHECK_NOTE = "홈택스의 형식·내용검증을 대신하지 않습니다."


def show(ok, **body):
    print(json.dumps({"ok": ok, **body}, ensure_ascii=False, indent=2))
    return 0 if ok else 1


def read(path):
    return sys.stdin.buffer.read() if path == "-" else krvat.read_source(path)


def load_json(raw, name):
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise KrvatError(issue("JSON_INVALID", f"JSON 을 읽지 못했습니다: {e}", path=str(name))) from None


def write(raw, path, force=False, fix="다른 이름을 쓰거나 --force 를 붙이세요."):
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb" if force else "xb") as f:
            f.write(raw)
    except FileExistsError:
        raise KrvatError(issue("FILE_EXISTS", f"{path} 파일이 이미 있습니다.", path=str(path), fix=fix)) from None
    except OSError as e:
        raise KrvatError(issue("FILE_WRITE", f"파일을 쓰지 못했습니다: {e}", path=str(path))) from None
    return str(path.resolve())


def cmd_build(a):
    r = krvat.build(load_json(read(a.input), a.input))
    bad = krvat.errors(r["issues"])
    body = {"summary": r["summary"], "records": len(r["records"]), "issues": r["issues"]}
    if a.dry_run or bad:
        return show(not bad, written=None, **body)
    out = Path(a.out) if a.out else Path(".")
    return show(True, written=write(r["bytes"], out / r["filename"] if out.is_dir() or not out.suffix else out, a.force), **body)


def cmd_check(a):
    issues = krvat.check(read(a.file), a.edition)
    return show(not krvat.errors(issues), issues=issues, note=CHECK_NOTE)


def cmd_parse(a):
    r = krvat.parse(read(a.file), a.edition, full=a.full)
    return show(not krvat.errors(r["issues"]), **r)


def cmd_encode(a):
    raw = krvat.encode(load_json(read(a.input), a.input), a.edition)
    issues = krvat.check(raw, a.edition)
    return show(not krvat.errors(issues), written=write(raw, a.out, a.force), issues=issues)


def cmd_ledger(a):
    columns = load_json(a.columns.encode(), "--columns") if a.columns else None
    r = krvat.card_purchases(read(a.file), a.business_no, columns)
    return show(not krvat.errors(r["issues"]), **r)


def cmd_records(a):
    spec = krvat.load_spec(a.edition) if a.edition else krvat.load_spec()
    return show(True, edition=spec["edition"], source=spec["source"], records=krvat.records(a.find or "", a.edition))


def cmd_schema(a):
    if a.input:
        print(json.dumps(krvat.schema(a.input), ensure_ascii=False, indent=2))
        return 0
    if not a.record:
        raise KrvatError(issue("USAGE", "레코드 이름이나 --input 이 필요합니다.", fix="예: krvat schema I103200.17 / krvat schema --input"))
    return show(True, **krvat.record_schema(a.record, a.edition))


def cmd_mcp(a):
    from .mcp import serve
    return serve()


def main(argv=None):
    p = argparse.ArgumentParser(prog="krvat", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=krvat.__version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, fn, text, edition=True):
        s = sub.add_parser(name, help=text, description=text)
        s.set_defaults(fn=fn)
        if edition:
            s.add_argument("--edition", help="서식 판(기본: 최신)")
        return s

    s = add("build", cmd_build, "신고 입력(JSON) → 홈택스 파일. 오류가 있으면 파일을 만들지 않는다. 간이과세자는 입력에 taxpayer_type: simplified", edition=False)
    s.add_argument("input", help="입력 JSON, - 는 표준입력")
    s.add_argument("-o", "--out", help="폴더나 파일 이름(기본: 지금 폴더에 규칙대로 이름을 붙인다)")
    s.add_argument("--dry-run", action="store_true", help="계산과 검사만 한다")
    s.add_argument("--force", action="store_true")
    s = add("check", cmd_check, "이미 있는 파일을 검사한다")
    s.add_argument("file")
    s = add("parse", cmd_parse, "파일을 JSON 으로 읽는다")
    s.add_argument("file")
    s.add_argument("--full", action="store_true", help="0 과 빈칸도 보여 준다")
    s = add("encode", cmd_encode, "레코드 목록(JSON)을 그대로 파일로 쓴다(모든 서식)")
    s.add_argument("input")
    s.add_argument("-o", "--out", required=True)
    s.add_argument("--force", action="store_true")
    s = add("ledger", cmd_ledger, "카드·현금영수증 매입 내역(CSV·xlsx)을 모아 build 입력의 purchases.cards 를 만든다", edition=False)
    s.add_argument("file", help="CSV 나 xlsx 파일, - 는 표준입력")
    s.add_argument("--business-no", help="신고하는 사업자의 등록번호")
    s.add_argument("--columns", help='머리글을 알아보지 못할 때 짝지어 주는 JSON. 예: {"supply": "공급가액"}')
    s = add("records", cmd_records, "지원하는 서식 목록")
    s.add_argument("find", nargs="?", help="이름이나 제목에 들어간 말")
    s = add("schema", cmd_schema, "서식 한 개의 칸 정의, 또는 --input 으로 신고 입력의 JSON Schema")
    s.add_argument("record", nargs="?")
    s.add_argument("--input", nargs="?", const="general", choices=krvat.TAXPAYER_TYPES, help="general=일반과세자(기본), simplified=간이과세자")
    add("mcp", cmd_mcp, "MCP 서버를 표준입출력으로 띄운다(에이전트 프로그램이 실행한다)", edition=False)
    a = p.parse_args(argv)
    try:
        return a.fn(a)
    except KrvatError as e:
        return show(False, issues=e.issues)


if __name__ == "__main__":
    sys.exit(main())
