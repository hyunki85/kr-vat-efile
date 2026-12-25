# krvat

[English](README.en.md)

국세청 홈택스 부가가치세 **파일변환신고** 파일(`.101` 등)을 만들고, 읽고, 검사하는 도구입니다. 파이썬에서 불러 쓰거나, 명령줄로 돌리거나, MCP 서버로 AI 에이전트에 연결합니다. 입력과 출력은 모두 JSON 이고 외부 패키지를 쓰지 않습니다(파이썬 3.10 이상).

> **아직 홈택스에서 확인하지 않은 시험판입니다.** 국세청 설명서(2026년 11월판)대로 만들었고 시중 회계프로그램이 만든 실제 신고 파일과 칸마다 비교했지만, 이 도구로 만든 파일이 홈택스의 형식검증·내용검증을 통과한 기록은 아직 없습니다. 신고 내용의 책임은 신고하는 사람에게 있습니다.

아직 PyPI 에 올리지 않았습니다. 아래 예는 이 저장소를 내려받은 폴더에서 돌립니다.

## 파이썬

```python
import json
import krvat

with open("examples/restaurant.json", encoding="utf-8") as f:
    data = json.load(f)

try:
    result = krvat.build(data)                 # 계산과 검사만 한다. 파일은 쓰지 않는다
except krvat.KrvatError as e:
    raise SystemExit(json.dumps(e.issues, ensure_ascii=False, indent=2))   # 고칠 것이 모두 들어 있다

print(result["summary"]["차감납부할세액"])        # 4490000
if not krvat.errors(result["issues"]):
    with open(result["filename"], "xb") as f:
        f.write(result["bytes"])
```

| 함수 | 하는 일 |
|---|---|
| `build(data)` | 신고 입력 → `filename`·`bytes`·`records`·`summary`·`issues`. 최상위 `taxpayer_type` 이 `simplified` 면 간이과세자, 없으면 일반과세자 |
| `schema("general" \| "simplified")` | `build` 입력의 JSON Schema |
| `check(파일)` | 문제 목록. 파일은 경로나 바이트 |
| `parse(파일)` | 파일 → `records`·`issues` |
| `encode(records)` | 레코드 목록 → 파일 내용. 계산은 하지 않는다 |
| `card_purchases(내역 파일)` | 카드·현금영수증 매입 내역 → `purchases.cards` 에 넣을 값과 사람이 고를 줄 |
| `records(찾을 말)` · `record_schema(이름)` | 서식 목록 · 서식 한 개의 칸 |
| `errors(issues)` | 반드시 고칠 것만 |

## 명령줄

결과는 표준출력에 JSON 하나로 나오고, 끝남 코드는 `0` 문제없음 · `1` 고칠 오류 있음 · `2` 명령을 잘못 씀입니다.

```bash
uvx --from . krvat schema --input                             # 입력 모양 (간이과세자는 --input simplified)
uvx --from . krvat ledger examples/ledger.csv                 # 카드 매입 내역 모으기
uvx --from . krvat build examples/restaurant.json --dry-run   # 계산과 검사만
uvx --from . krvat build examples/restaurant.json -o out      # 파일 만들기
uvx --from . krvat check out/*.101                            # 이미 있는 파일 검사
uvx --from . krvat parse out/*.101                            # 파일을 JSON 으로 읽기
uvx --from . krvat records 의제매입                             # 서식 찾기
uvx --from . krvat schema I102300.17                          # 서식의 칸 보기
```

## MCP 서버

`krvat mcp` 는 표준입출력으로 도는 MCP 서버입니다. `/전체/경로/kr-vat-efile` 을 이 저장소를 내려받은 폴더로 바꿔 넣으세요.

Claude Code:

```bash
claude mcp add krvat -- uvx --from /전체/경로/kr-vat-efile krvat mcp
```

`mcpServers` 설정을 쓰는 다른 프로그램:

```json
{
  "mcpServers": {
    "krvat": {
      "command": "uvx",
      "args": ["--from", "/전체/경로/kr-vat-efile", "krvat", "mcp"]
    }
  }
}
```

| 도구 | 하는 일 |
|---|---|
| `input_schema` | 신고 입력의 모양 |
| `build` | 미리보기. `out_dir` 을 넣을 때만 파일을 만든다 |
| `check` · `parse` | 이미 있는 신고 파일 검사 · 읽기 |
| `ledger` | 카드·현금영수증 매입 내역 모으기 |
| `list_records` · `record_schema` | 서식 찾기 · 서식의 칸 보기 |

- 도구에 넣은 전체 경로만 읽고 씁니다. 있던 파일을 덮어쓰지 않고 폴더를 새로 만들지 않습니다.
- 홈택스에 제출하는 도구는 없습니다.
- 도구가 돌려준 내용은 연결한 AI 서비스로 갑니다. `parse` 는 주민등록번호·계좌번호·카드번호를 가려서 주지만(`show_ids` 로 풀 수 있음) 거래처 이름과 금액은 그대로 나갑니다. 입력을 대화에 붙이지 않으려면 `build` 에 `input_path` 로 파일 경로를 넣으세요.
- MCP 2026-07-28 판과, `initialize` 로 시작하는 2025-11-25 이하 판을 모두 받습니다.

에이전트는 [AGENTS.md](AGENTS.md) 부터 읽으면 됩니다.

## 되는 것

| | 범위 |
|---|---|
| 일반과세자 (`build`) | 예정·확정 정기신고, 월별 조기환급, 기한후신고(무신고·납부지연 가산세 계산): 신고서, 과세표준명세, 공제감면, 사업장현황명세서, 카드매출 집계표, 의제매입, 전자세금계산서 발급세액공제, 카드 수령명세서, 공제받지 못할 매입, 세금계산서·계산서 합계표, 고정자산 취득명세서, 영세율 매출과 수출실적명세서, 부동산임대공급가액명세서 |
| 간이과세자 (`build`) | 1년 치 정기 확정신고 |
| 카드 매입 내역 (`ledger`) | 카드·현금영수증 매입 내역(CSV·xlsx)을 모아 `build` 입력으로 |
| 쓰기·읽기 (`encode`·`parse`) | 설명서의 레코드 116개 가운데 115개 |

## 안 되는 것

- 수정신고와 과세기간 도중 폐업 신고, 간이과세자의 예정·기한후신고
- 현금매출명세서를 꼭 내야 하는 업종(전문직·예식장 등), 내국신용장 전자발급명세서, 영세율 상호주의, 예정신고 누락분
- 2027년에 바뀔 수 있는 계산. 9/109 의제매입 공제율과 2027년분 납부지연·기한후 감면은 바뀐 법을 확인하기 전까지 `RULE_EXPIRED` 로 막습니다.
- 홈택스 제출. 파일은 사람이 올립니다.
- 공제를 받을 수 있는지 판단하는 일
- 파일 암호화. 설명서에 암호화를 언급한 줄이 있지만, 비교한 회계프로그램의 신고 파일은 모두 암호화되지 않은 글자 파일이었습니다. 이 도구도 그렇게 만듭니다.
- `M120900.18`(고금 매입 명세): 설명서의 길이 표기가 서로 맞지 않아 막아 두었습니다.

## 서식이 바뀌면

홈택스 → 자료실에서 「부가가치세 전자신고 파일설명서」를 받아 다시 뽑습니다. 원본은 저장소에 넣지 않습니다.

```bash
uv run --with olefile python tools/extract_spec.py spec/파일설명서.doc 2027-03
```

표마다 길이의 합과 누적길이를 견주어 어긋난 곳을 알려 줍니다. 그다음 `src/krvat/spec.py` 의 `LATEST` 를 바꾸고 테스트를 돌립니다.

## 라이선스

MIT. 국세청 공개 설명서와 법령만 보고 새로 작성했습니다. 고치는 데 참여하려면 [CONTRIBUTING.md](CONTRIBUTING.md) 를 보세요.
