"""MCP 서버(stdio). `krvat mcp` 로 띄운다. 한 줄에 JSON-RPC 2.0 글 하나씩 주고받는다.

규격은 modelcontextprotocol.io 의 2026-07-28 판이다. 그 판은 initialize·ping 을 없애고 요청마다 `_meta` 에 판 번호를 싣는다.
아직 많이 쓰이는 2025-11-25 이하 클라이언트(initialize 로 시작)도 함께 받는다(규격의 Backward Compatibility, dual-era).
"""
import json
import sys
import traceback
from pathlib import Path

import krvat

from .cli import CHECK_NOTE, load_json, write
from .issues import KrvatError, issue

MODERN = "2026-07-28"
LEGACY = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
META = "io.modelcontextprotocol/"
TYPES = {"string": str, "object": dict, "boolean": bool}
INSTRUCTIONS = (
    "국세청 홈택스 부가가치세 「파일변환신고」 파일을 만들고 읽고 검사한다. "
    "순서: input_schema → 사용자 자료로 입력을 채움(모르는 값은 짐작하지 말고 묻는다) → build 로 미리보기 → summary 를 사용자에게 보이고 확인 → out_dir 을 넣어 build. "
    "결과의 issues[] 는 code 로 갈래를 나누고 path 나 line·record·field 를 고친다. 숫자가 안 맞으면 맞는 값으로 바꿔 넣지 말고 빠진 자료를 묻는다. "
    "아직 홈택스 검증을 통과한 기록이 없는 시험판이다. 홈택스에 올리고 제출하는 일은 사람이 한다. "
    "입력과 파일에는 주민등록번호와 거래처 정보가 있으니 다른 서비스로 보내지 않는다."
)


def full_path(text, kind):
    """서버가 어느 폴더에서 떴는지 에이전트는 모르므로 전체 경로만 받는다."""
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise KrvatError(issue("PATH_RELATIVE", "전체 경로를 넣으세요.", got=text, fix="예: /Users/me/vat/in.json"))
    if kind == "file" and not path.is_file():
        raise KrvatError(issue("FILE_READ", "그런 파일이 없습니다.", path=str(path)))
    if kind == "dir" and not path.is_dir():
        raise KrvatError(issue("DIR_NOT_FOUND", "그런 폴더가 없습니다.", path=str(path), fix="있는 폴더를 사용자에게 물어 넣으세요. 이 도구는 폴더를 만들지 않습니다."))
    return path


def build(input=None, input_path=None, out_dir=None):
    if (input is None) == (input_path is None):
        raise KrvatError(issue("INPUT_INVALID", "input 과 input_path 가운데 하나만 넣으세요."))
    out = full_path(out_dir, "dir") if out_dir is not None else None
    if input is None:
        path = full_path(input_path, "file")
        input = load_json(krvat.read_source(path), path)
    r = krvat.build(input)
    ok = not krvat.errors(r["issues"])
    written = write(r["bytes"], out / r["filename"], fix="사용자에게 다른 폴더를 묻거나 있던 파일을 옮겨 달라고 하세요.") if ok and out else None
    return {"ok": ok, "written": written, "filename": r["filename"], "summary": r["summary"], "records": len(r["records"]), "issues": r["issues"]}


def check(path):
    issues = krvat.check(full_path(path, "file"))
    return {"ok": not krvat.errors(issues), "issues": issues, "note": CHECK_NOTE}


def mask(record):
    """주민등록번호·계좌번호·여권번호처럼 AI 서비스로 넘길 필요가 없는 값을 가린다. 앞 6자리 뒤는 *, 계좌와 카드는 끝 4자리만."""
    out = {}
    for k, v in record["fields"].items():
        text = str(v or "")
        if text and k != "공란":
            if any(w in k for w in ("계좌번호", "카드회원번호", "여권")):
                v = "*" * (len(text) - 4) + text[-4:] if len(text) > 4 else "*" * len(text)
            elif len(text) == 13 and text.isdigit() and ("주민" in k or k == "납세자번호"):
                v = text[:6] + "*" * 7
        out[k] = v
    return {**record, "fields": out}


def parse(path, full=False, show_ids=False):
    r = krvat.parse(full_path(path, "file"), full=full)
    if not show_ids:
        r = {**r, "records": [mask(x) for x in r["records"]]}
    return {"ok": not krvat.errors(r["issues"]), **r}


def ledger(path, business_no=None, columns=None):
    r = krvat.card_purchases(full_path(path, "file"), business_no, columns)
    return {"ok": not krvat.errors(r["issues"]), **r}


def list_records(find=""):
    return {"ok": True, "records": krvat.records(find)}


def record_schema(record):
    return {"ok": True, **krvat.record_schema(record)}


def input_schema(taxpayer_type="general"):
    return krvat.schema(taxpayer_type)


def text(desc, **more):
    return {"type": "string", "description": desc, **more}


def tool(fn, title, description, required=(), writes=False, **props):
    return fn, {
        "name": fn.__name__, "title": title, "description": description,
        "inputSchema": {"type": "object", "properties": props, "required": list(required), "additionalProperties": False},
        "annotations": {"title": title, "readOnlyHint": not writes, "destructiveHint": False, "idempotentHint": not writes, "openWorldHint": False},
    }


TOOLS = {spec["name"]: (fn, spec) for fn, spec in [
    tool(input_schema, "신고 입력 모양",
         "build 에 넣을 입력의 JSON Schema. 신고 파일을 만들기 전에 가장 먼저 부른다. 필요한 자료가 무엇인지, 사용자에게 무엇을 물을지 여기서 안다.",
         taxpayer_type=text("general=일반과세자(기본), simplified=간이과세자", enum=krvat.TAXPAYER_TYPES)),
    tool(build, "신고 파일 만들기",
         "입력으로 부가가치세 신고서를 계산하고 검사한다. out_dir 이 없으면 미리보기라서 파일을 만들지 않는다. 먼저 미리보기로 summary(납부할 세액 등)를 사용자에게 보이고, "
         "확인을 받은 뒤 out_dir 을 넣어 다시 부른다. 오류가 있으면 파일을 만들지 않고, 이미 있는 파일은 덮어쓰지 않는다. 홈택스에 제출하지 않는다.",
         writes=True,
         input={"type": "object", "description": "input_schema 가 알려 주는 모양의 신고 입력. 간이과세자는 taxpayer_type 을 simplified 로 넣는다"},
         input_path=text("입력이 이미 JSON 파일로 있으면 input 대신 그 전체 경로"),
         out_dir=text("파일을 만들 폴더의 전체 경로. 사용자가 정한, 이미 있는 폴더만 넣는다. 파일 이름은 홈택스 규칙대로 붙는다")),
    tool(check, "신고 파일 검사",
         "이미 있는 홈택스 신고 파일(.101 등)의 형식·합계·첨부서류를 검사한다. 이 도구나 다른 회계프로그램이 만든 파일을 올리기 전에 쓴다. "
         "ok 가 true 여도 홈택스 검증을 통과했다는 뜻은 아니다.",
         ["path"], path=text("검사할 파일의 전체 경로")),
    tool(parse, "신고 파일 읽기",
         "신고 파일의 내용을 서식·칸 이름이 붙은 JSON 으로 읽는다. 지난 신고 금액을 확인하거나 두 파일을 견줄 때 쓴다. 잘못된 곳을 찾으려면 check 를 쓴다. "
         "주민등록번호·계좌번호·카드번호는 가려서 준다. 거래처 이름과 금액은 그대로 나온다.",
         ["path"], path=text("읽을 파일의 전체 경로"), full={"type": "boolean", "description": "true 면 0 과 빈칸도 모두 보여 준다(길다)"},
         show_ids={"type": "boolean", "description": "true 면 가리지 않는다. 사용자가 번호를 직접 보자고 했을 때만 쓴다"}),
    tool(ledger, "카드 매입 내역 모으기",
         "카드·현금영수증 매입 내역(CSV·xlsx)을 모아 build 입력의 purchases.cards 에 그대로 넣을 cards 를 만든다. review 는 공제 여부를 사용자가 골라야 하는 줄이니 하나씩 묻는다.",
         ["path"], path=text("내역 파일의 전체 경로"), business_no=text("신고하는 사업자의 등록번호"),
         columns={"type": "object", "description": '머리글이나 갈래를 알 수 없다는 오류가 났을 때만 그 오류의 fix 대로 넣는다. 예: {"supply": "공급가액"}, {"kind": "=business_card"}'}),
    tool(list_records, "서식 찾기",
         "설명서에 있는 서식(레코드)을 찾는다. parse·check 결과의 record 이름이 무슨 서식인지 알고 싶을 때나 build 가 다루지 않는 서식을 볼 때 쓴다.",
         find=text("이름이나 제목에 들어간 말. 예: 의제매입. 없으면 모두")),
    tool(record_schema, "서식의 칸 보기",
         "서식 한 개의 칸 이름·위치·길이·점검 규칙. check 가 알려 준 field 의 뜻을 볼 때 쓴다.",
         ["record"], record=text("list_records 가 알려 주는 이름. 예: I103200.17")),
]}


class RpcError(Exception):
    def __init__(self, code, message, data=None):
        self.body = {"code": code, "message": message, **({"data": data} if data else {})}


def arg_issues(args, spec):
    props, out = spec["properties"], []
    for k in spec["required"]:
        if k not in args:
            out.append(issue("INPUT_MISSING", f"{k} 가 필요합니다.", path=k, fix=props[k]["description"]))
    for k, v in args.items():
        if k not in props:
            out.append(issue("INPUT_UNKNOWN", f"{k} 는 없는 항목입니다.", path=k, fix=f"가능한 항목: {', '.join(props)}"))
        elif not isinstance(v, TYPES[props[k]["type"]]):
            out.append(issue("INPUT_INVALID", f"{k} 는 {props[k]['type']} 이어야 합니다.", path=k))
    return out


def call_tool(params):
    name, args = params.get("name"), params.get("arguments", {})
    if not isinstance(name, str) or name not in TOOLS:
        raise RpcError(-32602, f"Unknown tool: {name}")
    if not isinstance(args, dict):
        raise RpcError(-32602, "arguments must be an object")
    fn, spec = TOOLS[name]
    try:
        problems = arg_issues(args, spec["inputSchema"])
        if problems:
            raise KrvatError(problems)
        body = fn(**args)
        failed = name == "build" and not body["ok"]  # check·parse 가 파일의 문제를 찾은 것은 도구의 실패가 아니다
    except KrvatError as e:
        body, failed = {"ok": False, "issues": e.issues}, True
    return {"content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}], "structuredContent": body, "isError": failed}


class Server:
    def __init__(self):
        self.legacy = None  # initialize 로 정한 옛 판. 새 판은 요청마다 스스로 밝히므로 기억하지 않는다

    def handle(self, msg):
        """받은 글 하나 → 돌려줄 글. 알림에는 답하지 않는다(None)."""
        if isinstance(msg, list) and msg and self.legacy == "2025-03-26":  # 묶음은 이 판에만 있다
            return [r for r in map(self.handle, msg) if r] or None
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return {"jsonrpc": "2.0", "error": {"code": -32600, "message": "Invalid Request"}}
        if "id" not in msg:
            return None
        rid = msg["id"]
        if not isinstance(rid, (str, int)) or isinstance(rid, bool):
            return {"jsonrpc": "2.0", "error": {"code": -32600, "message": "id must be a string or an integer"}}
        try:
            return self.request(rid, msg["method"], msg.get("params", {}))
        except RpcError as e:
            return {"jsonrpc": "2.0", "id": rid, "error": e.body}
        except Exception as e:  # noqa: BLE001 - 한 요청이 잘못돼도 서버는 계속 돈다
            traceback.print_exc()
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32603, "message": f"Internal error: {type(e).__name__}"}}

    def request(self, rid, method, params):
        meta = params.get("_meta", {}) if isinstance(params, dict) else None
        if not isinstance(meta, dict):
            raise RpcError(-32602, "params and _meta must be objects")
        info = {"name": "krvat", "title": "부가가치세 신고 파일", "version": krvat.__version__}
        offer = {"capabilities": {"tools": {}}, "instructions": INSTRUCTIONS}
        version = meta.get(META + "protocolVersion")
        if version is None:
            if method == "initialize":
                asked = params.get("protocolVersion")
                self.legacy = asked if asked in LEGACY else LEGACY[0]
                result = {"protocolVersion": self.legacy, "serverInfo": info, **offer}
            elif method == "ping":
                result = {}
            elif self.legacy is None:
                raise RpcError(-32602, f"Missing _meta {META}protocolVersion ({MODERN}), or send initialize first ({', '.join(LEGACY)})")
            elif method == "tools/list":
                result = {"tools": [spec for _, spec in TOOLS.values()]}
            elif method == "tools/call":
                result = call_tool(params)
            else:
                raise RpcError(-32601, f"Method not found: {method}")
            return {"jsonrpc": "2.0", "id": rid, "result": result}
        if version != MODERN:
            raise RpcError(-32022, "Unsupported protocol version", {"supported": [MODERN, *LEGACY], "requested": version})
        if not isinstance(meta.get(META + "clientCapabilities"), dict):
            raise RpcError(-32602, f"Missing _meta {META}clientCapabilities")
        cache = {"ttlMs": 3600000, "cacheScope": "public"}
        if method == "server/discover":
            result = {"supportedVersions": [MODERN, *LEGACY], **offer, **cache}
        elif method == "tools/list":
            result = {"tools": [spec for _, spec in TOOLS.values()], **cache}
        elif method == "tools/call":
            result = call_tool(params)
        elif method == "subscriptions/listen":  # 바뀌는 것이 없어 알릴 종류도 없다. 받았다고만 하고 열어 둔다
            return {"jsonrpc": "2.0", "method": "notifications/subscriptions/acknowledged",
                    "params": {"_meta": {META + "subscriptionId": rid}, "notifications": {}}}
        else:
            raise RpcError(-32601, f"Method not found: {method}")
        return {"jsonrpc": "2.0", "id": rid, "result": {"resultType": "complete", **result, "_meta": {META + "serverInfo": info}}}


def serve():
    """표준입력이 닫힐 때까지 돈다. 표준출력에는 프로토콜 글만 나가도록 print 는 표준오류로 돌린다."""
    source, sink, server = sys.stdin.buffer, sys.stdout.buffer, Server()
    sys.stdout = sys.stderr
    try:
        for line in source:
            if not line.strip():
                continue
            try:
                reply = server.handle(json.loads(line.decode("utf8")))
            except (ValueError, RecursionError):
                reply = {"jsonrpc": "2.0", "error": {"code": -32700, "message": "Parse error"}}
            if reply:
                sink.write(json.dumps(reply).encode("ascii") + b"\n")
                sink.flush()
    except (KeyboardInterrupt, BrokenPipeError):
        pass
    return 0
