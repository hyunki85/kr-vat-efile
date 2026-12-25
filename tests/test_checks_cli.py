import json
from pathlib import Path

import pytest

from krvat import check_file
from krvat.cli import main


def patch(raw, line, start, new):
    lines = raw.split(b"\r\n")
    lines[line] = lines[line][:start] + new + lines[line][start + len(new):]
    return b"\r\n".join(lines)


def drop(raw, prefix):
    return b"\r\n".join(x for x in raw.split(b"\r\n") if not x.startswith(prefix))


@pytest.mark.parametrize("damage,code", [
    (lambda b: patch(b, 1, 863, b"000000004490001"), "FORM_SUM"),
    (lambda b: patch(b, 1, 290, b"00000015500000X"), "NUMBER_FORMAT"),
    (lambda b: patch(b, 0, 9, b"1111111111"), "BRN_INVALID"),
    (lambda b: patch(b, 0, 429, b"20261301"), "DATE"),
    (lambda b: patch(b, 1, 964, b"10"), "REFUND_CODE"),
    (lambda b: b.replace(b"\r\n", b"\n"), "LINE_END"),
    (lambda b: b.replace("예제식당".encode("euc-kr"), "예제식".encode("euc-kr"), 1), "LINE_LENGTH"),
    (lambda b: b.decode("euc-kr").encode("utf8"), "LINE_LENGTH"),
    (lambda b: drop(b, b"14I104400"), "PREMISES_REQUIRED"),
    (lambda b: drop(b, b"15I103200"), "INCOME_MISSING"),
    (lambda b: drop(b, b"17I103400"), "ATTACHMENT_MISSING"),
    (lambda b: drop(b, b"17I103800"), "ATTACHMENT_MISSING"),
    (lambda b: drop(b, b"DL"), "ATTACHMENT_SUM"),
    (lambda b: drop(b, b"17I103300"), "ATTACHMENT_SUM"),
    (lambda b: b"\r\n".join(b.split(b"\r\n")[1:]), "ORDER"),
    (lambda b: b"ZZZ\r\n" + b, "RECORD_UNKNOWN"),
    (lambda b: b"", "EMPTY"),
])
def test_damage_is_found(built, damage, code):
    assert code in {i["code"] for i in check_file(damage(built["bytes"]))}


@pytest.mark.parametrize("change", [
    lambda b: b.removesuffix(b"\r\n"),             # 마지막 줄바꿈 없음
    lambda b: patch(b, 1, 964, b"  "),              # 납부인데 환급구분코드를 비움
])
def test_forms_seen_in_real_filings_are_not_errors(built, change):
    """실제로 쓰이는 회계프로그램 파일에서 본 모양."""
    assert check_file(change(built["bytes"])) == []


def test_one_won_rounding_is_only_a_warning(built):
    raw = built["bytes"]
    n = next(i for i, x in enumerate(raw.split(b"\r\n")) if x[:1] == b"5" and len(x) == 170)
    for start in (40, 83):  # 합계분 세액, 사업자번호발행분 세액
        raw = patch(raw, n, start, b"00000000300001")
    assert [(i["code"], i["severity"]) for i in check_file(raw)] == [("ATTACHMENT_SUM", "warning")]


def run(capsys, *args):
    code = main([str(a) for a in args])
    return code, json.loads(capsys.readouterr().out)


def test_cli_build_check_parse(tmp_path, data, capsys):
    src = tmp_path / "in.json"
    src.write_text(json.dumps(data), encoding="utf8")
    code, out = run(capsys, "build", src, "--dry-run")
    assert code == 0 and out["written"] is None and not list(tmp_path.glob("*.101"))
    code, out = run(capsys, "build", src, "-o", tmp_path)
    assert code == 0 and out["written"].endswith("20270120.101")
    path = out["written"]
    assert run(capsys, "check", path)[0] == 0
    code, parsed = run(capsys, "parse", path, "--full")
    again = tmp_path / "again.json"
    again.write_text(json.dumps(parsed["records"]), encoding="utf8")
    assert run(capsys, "encode", again, "-o", tmp_path / "copy.101")[0] == 0
    assert (tmp_path / "copy.101").read_bytes() == Path(path).read_bytes()
    code, out = run(capsys, "build", src, "-o", tmp_path)
    assert code == 1 and out["issues"][0]["code"] == "FILE_EXISTS"


def test_cli_errors_are_json(tmp_path, capsys):
    (tmp_path / "bad.json").write_text("{", encoding="utf8")
    assert run(capsys, "build", tmp_path / "bad.json")[1]["issues"][0]["code"] == "JSON_INVALID"
    assert run(capsys, "build", tmp_path / "none.json")[1]["issues"][0]["code"] == "FILE_READ"
    code, out = run(capsys, "schema", "TI.9")
    assert code == 1 and "TI.7" in out["issues"][0]["fix"]


def test_cli_discovery(capsys):
    assert run(capsys, "records", "의제매입")[1]["records"][0]["record"] == "I102300.17"
    _, out = run(capsys, "schema", "I103200.17")
    assert out["fields"][2] == {"name": "매출과세세금계산서발급금액", "form_no": "1", "type": "NUMBER", "start": 9, "length": 15, "required": True, "sign": "minus",
                                "null": "Not Null default 0", "check": "정수점검"}
    assert run(capsys, "schema", "--input")[1]["required"] == ["taxpayer", "period", "written_on"]
