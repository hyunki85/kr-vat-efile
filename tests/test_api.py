import json
import sys
from importlib import resources
from types import SimpleNamespace

import pytest

import krvat
from krvat.cli import main


def run(capsys, *args):
    code = main([str(a) for a in args])
    return code, json.loads(capsys.readouterr().out)


def code_of(fn, *args):
    with pytest.raises(krvat.KrvatError) as e:
        fn(*args)
    return e.value.issues[0]["code"]


def test_build_check_parse_encode(data, tmp_path):
    r = krvat.build(data)
    assert krvat.errors(r["issues"]) == [] and r["summary"]["차감납부할세액"] == 4_490_000
    path = tmp_path / r["filename"]
    path.write_bytes(r["bytes"])
    assert krvat.check(path) == krvat.check(str(path)) == krvat.check(r["bytes"]) == []
    assert krvat.encode(krvat.parse(path)["records"]) == r["bytes"]
    head = krvat.parse(path, full=False)["records"][0]["fields"]
    assert head["상호(법인명)"] == "예제식당" and 0 not in head.values() and "" not in head.values()
    assert code_of(krvat.check, tmp_path / "none.101") == "FILE_READ"


def test_general_is_the_default(data):
    assert krvat.build({"taxpayer_type": "general", **data})["bytes"] == krvat.build(data)["bytes"]
    assert krvat.schema() == krvat.schema("general") and "taxpayer" in krvat.schema()["properties"]


def test_wrong_input_is_a_krvat_error(data):
    assert code_of(krvat.build, {**data, "taxpayer_type": "corporation"}) == "INPUT_INVALID"
    assert code_of(krvat.build, []) == "INPUT_INVALID"


def test_simplified_goes_to_its_own_module(data, monkeypatch, capsys, tmp_path):
    seen = []
    result = {"filename": "x.101", "bytes": b"", "records": [], "summary": {"납부세액": 1}, "issues": []}
    fake = SimpleNamespace(SIMPLIFIED_SCHEMA={"title": "간이"}, build_simplified=lambda d: seen.append(d) or result)
    monkeypatch.setitem(sys.modules, "krvat.simplified", fake)
    data["taxpayer_type"] = "simplified"
    assert krvat.build(data) is result and seen == [data]
    assert run(capsys, "schema", "--input", "simplified") == (0, {"title": "간이"})
    (tmp_path / "in.json").write_text(json.dumps(data), encoding="utf8")
    assert run(capsys, "build", tmp_path / "in.json", "--dry-run")[1]["summary"] == {"납부세액": 1}


def test_ledger_passes_columns_and_business_no(monkeypatch, capsys, tmp_path):
    def summarize(rows, business_no=None):
        return {"cards": {"rows": rows}, "review": [], "summary": {"business_no": business_no}, "issues": []}
    monkeypatch.setitem(sys.modules, "krvat.ledger", SimpleNamespace(read_ledger=lambda raw, columns=None: [raw.decode(), columns], summarize=summarize))
    (tmp_path / "a.csv").write_text("내역", encoding="utf8")
    code, out = run(capsys, "ledger", tmp_path / "a.csv", "--business-no", "0000000015", "--columns", '{"supply": "금액"}')
    assert code == 0 and out["cards"]["rows"] == ["내역", {"supply": "금액"}] and out["summary"]["business_no"] == "0000000015"
    for bad, want in [("{", "JSON_INVALID"), ("5", "INPUT_INVALID"), ('{"supply": 5}', "INPUT_INVALID")]:
        code, out = run(capsys, "ledger", tmp_path / "a.csv", "--columns", bad)
        assert code == 1 and out["issues"][0]["code"] == want


def test_missing_modules_are_reported_kindly(monkeypatch, data):
    monkeypatch.setitem(sys.modules, "krvat.simplified", None)
    monkeypatch.setitem(sys.modules, "krvat.ledger", None)
    assert code_of(krvat.schema, "simplified") == code_of(krvat.build, {**data, "taxpayer_type": "simplified"}) == "NOT_IMPLEMENTED"
    assert code_of(krvat.card_purchases, b"") == "NOT_IMPLEMENTED"


def test_ships_type_marker():
    assert (resources.files("krvat") / "py.typed").is_file()
