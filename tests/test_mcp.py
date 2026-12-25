"""MCP 서버를 실제 하위 프로세스로 띄워 주고받는다."""
import inspect
import json
import subprocess
import sys

import pytest

from krvat.mcp import TOOLS

META = {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}
OLD = {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}


class Client:
    def __init__(self, *cmd):
        self.p = subprocess.Popen(cmd or (sys.executable, "-m", "krvat", "mcp"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.n = 0

    def raw(self, line):
        self.p.stdin.write(line + b"\n")
        self.p.stdin.flush()

    def read(self):
        return json.loads(self.p.stdout.readline())

    def ask(self, method, params=None):
        self.n += 1
        self.raw(json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method, **({"params": params} if params is not None else {})}).encode())
        reply = self.read()
        assert reply["jsonrpc"] == "2.0" and reply["id"] == self.n
        return reply

    def start(self):
        reply = self.ask("initialize", OLD)["result"]
        self.raw(b'{"jsonrpc":"2.0","method":"notifications/initialized"}')
        return reply

    def call(self, name, **args):
        r = self.ask("tools/call", {"name": name, "arguments": args})["result"]
        assert json.loads(r["content"][0]["text"]) == r["structuredContent"]
        return r["isError"], r["structuredContent"]


@pytest.fixture
def client():
    c = Client()
    yield c
    out, err = c.p.communicate(timeout=20)  # 입력을 닫으면 스스로 끝나야 한다
    assert (c.p.returncode, out, err) == (0, b"", b"")


def codes(body):
    return [i["code"] for i in body["issues"]]


def test_handshake_and_tool_list(client):
    hello = client.start()
    assert hello["protocolVersion"] == "2025-11-25" and "tools" in hello["capabilities"] and hello["serverInfo"]["name"] == "krvat"
    assert client.ask("ping")["result"] == {}  # initialized 알림에는 답이 없었다는 확인이기도 하다
    tools = client.ask("tools/list")["result"]["tools"]
    assert {t["name"] for t in tools} == {"build", "check", "parse", "ledger", "list_records", "record_schema", "input_schema"}
    assert [t["name"] for t in tools if not t["annotations"]["readOnlyHint"]] == ["build"]


def test_unknown_old_version_gets_ours(client):
    assert client.ask("initialize", {**OLD, "protocolVersion": "1.0"})["result"]["protocolVersion"] == "2025-11-25"


def test_build_preview_then_write_then_check(client, data, tmp_path):
    client.start()
    failed, body = client.call("build", input=data)
    # 매출 15,500,000 - 매입 (4,050,000 + 카드 640,000 + 의제 2,700,000 - 불공제 30,000) = 8,140,000. 공제 2,150,000 과 예정고지 1,500,000 을 뺀다
    assert not failed and body["ok"] and body["written"] is None
    assert body["summary"]["납부(환급)세액"] == 8_140_000 and body["summary"]["차감납부할세액"] == 4_490_000
    assert list(tmp_path.iterdir()) == []

    src = tmp_path / "in.json"
    src.write_text(json.dumps(data), encoding="utf8")
    failed, body = client.call("build", input_path=str(src), out_dir=str(tmp_path))
    path = tmp_path / body["filename"]
    assert not failed and body["written"] == str(path.resolve())
    raw = path.read_bytes()
    assert client.call("check", path=str(path)) == (False, {"ok": True, "issues": [], "note": "홈택스의 형식·내용검증을 대신하지 않습니다."})
    _, body = client.call("parse", path=str(path))
    assert body["records"][0]["fields"]["상호(법인명)"] == "예제식당"

    data["taxpayer"]["trade_name"] = "다른식당"
    failed, body = client.call("build", input=data, out_dir=str(tmp_path))
    assert failed and codes(body) == ["FILE_EXISTS"] and "--force" not in body["issues"][0]["fix"] and path.read_bytes() == raw

    path.write_bytes(raw.replace(b"\r\n", b"\n"))
    failed, body = client.call("check", path=str(path))
    assert not failed and not body["ok"] and "LINE_END" in codes(body)


def test_bad_arguments_are_tool_errors(client, data, tmp_path):
    client.start()
    del data["written_on"]
    failed, body = client.call("build", input=data)
    assert failed and codes(body) == ["INPUT_MISSING"] and body["issues"][0]["path"] == "$.written_on"
    for args, code in [({}, "INPUT_INVALID"), ({"input": "x"}, "INPUT_INVALID"), ({"inputs": {}}, "INPUT_UNKNOWN"),
                       ({"input": data, "out_dir": "out"}, "PATH_RELATIVE"), ({"input": data, "out_dir": str(tmp_path / "none")}, "DIR_NOT_FOUND")]:
        failed, body = client.call("build", **args)
        assert failed and codes(body) == [code], args
    assert list(tmp_path.iterdir()) == []
    assert codes(client.call("check")[1]) == ["INPUT_MISSING"]
    assert codes(client.call("check", path="a.101")[1]) == ["PATH_RELATIVE"]
    assert codes(client.call("check", path=str(tmp_path))[1]) == ["FILE_READ"]


def test_discovery_tools(client):
    client.start()
    assert client.call("input_schema")[1]["required"] == ["taxpayer", "period", "written_on"]
    assert client.call("list_records", find="의제매입")[1]["records"][0]["record"] == "I102300.17"
    assert client.call("record_schema", record="I102300.17")[1]["fields"][0]["start"] == 0
    failed, body = client.call("record_schema", record="TI.9")
    assert failed and "TI.7" in body["issues"][0]["fix"]


def test_ledger_result_goes_into_build(client, data, tmp_path):
    client.start()
    src = tmp_path / "card.csv"
    src.write_text("이용일,가맹점명,카드번호,공급가액,부가세,합계,공제여부\n2026-07-03,예제마트,0000-0000-0000-0001,6000000,600000,6600000,공제\n"
                   "2026-07-04,예제문구,0000-0000-0000-0001,50000,5000,55000,선택불공제\n", encoding="utf8")
    failed, body = client.call("ledger", path=str(src), business_no="0000000015", columns={"kind": "=business_card"})
    assert not failed and body["cards"]["business_card"] == {"count": 1, "supply": 6_000_000, "tax": 600_000} and len(body["review"]) == 1
    data["purchases"]["cards"] = body["cards"]
    # 예제에서 현금영수증 세액 40,000 이 빠졌으므로 낼 세금이 그만큼 는다
    assert client.call("build", input=data)[1]["summary"]["차감납부할세액"] == 4_530_000


def test_protocol_errors_do_not_stop_the_server(client):
    client.raw(b"{")
    assert client.read() == {"jsonrpc": "2.0", "error": {"code": -32700, "message": "Parse error"}}
    client.raw(b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]')
    assert client.read()["error"]["code"] == -32600
    client.raw(b'{"jsonrpc":"2.0","id":null,"method":"ping"}')
    assert client.read()["error"]["code"] == -32600
    assert client.ask("tools/list")["error"]["code"] == -32602  # initialize 도 _meta 도 없음
    client.start()
    assert client.ask("resources/list")["error"]["code"] == -32601
    assert client.ask("tools/call", {"name": "submit"})["error"]["code"] == -32602
    assert client.ask("tools/call", {"name": "check", "arguments": []})["error"]["code"] == -32602
    assert client.ask("ping")["result"] == {}


def test_stateless_2026_07_28(client, data):
    found = client.ask("server/discover", {"_meta": META})["result"]
    assert found["supportedVersions"][0] == "2026-07-28" and found["resultType"] == "complete" and found["cacheScope"] == "public"
    listed = client.ask("tools/list", {"_meta": META})["result"]
    assert len(listed["tools"]) == 7 and listed["ttlMs"] >= 0 and listed["resultType"] == "complete"
    done = client.ask("tools/call", {"_meta": META, "name": "build", "arguments": {"input": data}})["result"]
    assert done["structuredContent"]["summary"]["차감납부할세액"] == 4_490_000
    assert done["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "krvat"
    assert client.ask("ping", {"_meta": META})["error"]["code"] == -32601  # 이 판에서 없어졌다
    assert client.ask("tools/list", {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}})["error"]["code"] == -32602
    wrong = client.ask("tools/list", {"_meta": {**META, "io.modelcontextprotocol/protocolVersion": "1900-01-01"}})["error"]
    assert wrong["code"] == -32022 and wrong["data"]["requested"] == "1900-01-01" and "2026-07-28" in wrong["data"]["supported"]


def test_prints_never_reach_stdout(tmp_path):
    c = Client(sys.executable, "-c", "import krvat, krvat.mcp\nkrvat.check = lambda p: print('noise') or []\nkrvat.mcp.serve()")
    c.start()
    (tmp_path / "x.101").write_bytes(b"")
    assert c.call("check", path=str(tmp_path / "x.101"))[1]["ok"]
    out, err = c.p.communicate(timeout=20)
    assert out == b"" and b"noise" in err


def test_tool_schemas_match_functions():
    for fn, spec in TOOLS.values():
        params = inspect.signature(fn).parameters
        assert set(params) == set(spec["inputSchema"]["properties"]), spec["name"]
        assert [k for k, p in params.items() if p.default is p.empty] == spec["inputSchema"]["required"]


def test_parse_hides_personal_numbers_unless_asked(client, tmp_path, built):
    client.start()
    path = tmp_path / "a.101"
    path.write_bytes(built["bytes"])
    raw = built["bytes"].decode("euc-kr")
    head = next(r["fields"] for r in built["records"] if r["record"] == "HEAD")
    secret = head["납세자번호"]
    assert len(secret) == 13 and secret in raw
    _, hidden = client.call("parse", path=str(path), full=True)
    text = json.dumps(hidden, ensure_ascii=False)
    assert secret not in text and hidden["records"][0]["fields"]["납세자번호"] == secret[:6] + "*" * 7
    cards = [r["fields"]["카드회원번호"] for r in hidden["records"] if r["record"] == "CARD.DL" and r["fields"]["카드회원번호"]]
    assert all(set(c[:-4]) == {"*"} for c in cards)
    assert head["납세자ID"] in text  # 사업자번호는 그대로
    _, shown = client.call("parse", path=str(path), show_ids=True)
    assert shown["records"][0]["fields"]["납세자번호"] == secret
