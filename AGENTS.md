# 에이전트용 안내

`krvat` 은 홈택스 부가가치세 「파일변환신고(회계프로그램)」에 올릴 파일을 만든다. 모든 명령은 표준출력에 JSON 하나를 내고, 끝남 코드는 `0` 문제없음 · `1` 고칠 오류 있음 · `2` 명령을 잘못 씀이다.

파이썬에서는 `krvat.build(data)`, MCP 로는 `krvat mcp` 가 같은 일을 한다. MCP 도구 이름은 `input_schema`·`build`·`check`·`parse`·`ledger`·`list_records`·`record_schema` 이고 `build` 는 `out_dir` 을 넣을 때만 파일을 만든다.

## 순서

1. 일반과세자인지 간이과세자인지 사용자에게 묻는다. 매출로 짐작하지 않는다.
2. `krvat schema --input`(일반) 또는 `krvat schema --input simplified`(간이)로 입력 JSON Schema 를 읽는다. 채운 예는 `examples/`(`restaurant` 정기신고, `late` 기한후신고, `simplified` 간이과세자, `ledger.csv` 카드 내역). 간이과세자는 입력 최상위에 `"taxpayer_type": "simplified"` 를 넣는다.
3. 사용자의 자료로 입력을 만든다. 모르는 값은 짐작하지 말고 묻는다. 카드·현금영수증 매입 내역(CSV·xlsx)이 있으면 `krvat ledger 파일.csv --business-no 번호` 로 모은다. `cards` 는 입력의 `purchases.cards` 에 넣고, `review` 의 줄은 공제 여부를 사용자에게 묻는다. 답은 내역 파일 사본의 공제 여부 칸에 적고 다시 모은다. 합계를 손으로 더하지 않는다.
4. `krvat build 입력.json --dry-run` → `summary` 를 사용자에게 보이고 확인받는다.
5. `krvat build 입력.json -o 폴더` → 파일을 만든다.
6. 사람이 홈택스에 로그인해 파일을 올리고 형식검증·내용검증·제출을 한다. 에이전트가 대신 제출하지 않는다. 이 도구의 파일이 홈택스 검증을 통과한 기록은 아직 없으니 그 사실도 알린다.

## 오류 읽기

`issues[]` 의 `code` 로 갈래를 나누고, `path`(입력 위치) 또는 `line`·`record`·`field`(파일 위치)를 고친다. `got`·`expected`·`fix` 가 있으면 그대로 따른다. 오류는 한 번에 모아서 나온다.

숫자가 안 맞으면(`*_MISMATCH`, `*_SUM`) 맞는 값으로 바꿔치기하지 말고 어느 자료가 빠졌는지 사용자에게 묻는다.

## 사용자에게 꼭 물을 것

- 신용카드 발행세액공제(`credits.card_sales`): 율과 한도가 해마다 바뀐다. 이 도구는 금액을 계산하지 않는다.
- 의제매입 공제율(`deemed_input.rate`): 연매출 4억원 기준은 사용자만 안다.
- 공제받지 못할 매입(`non_deductible`): 승용차·기업업무추진비 등은 자료만 보고 단정하지 않는다.
- `hometax_id`: **파일을 올릴 때 로그인하는 바로 그 홈택스 ID.** 실제 신고 이력에서 전송에 실패한 파일과 다시 만든 파일이 이 칸 하나만 다른 경우가 있었다. 회계프로그램 ID 를 넣지 않도록 꼭 묻는다.
- 전자세금계산서 발급세액공제(`credits.e_invoice`): 한도와 대상 여부는 사용자가 확인한 값을 넣는다. 공제가능세액은 건수×200원으로 계산하고, 넘으면 오류가 난다.
- 신고 기한이 지났는지: 지났으면 `period.filing` 을 `late` 로 하고 `penalties.late_filing` 에 기한·신고일·납부일을 묻는다. 가산세를 짐작하지 않는다.
- 카드로 산 고정자산(`purchases.cards.fixed_assets`): 카드 내역만으로는 알 수 없다. 기계·차량·비품을 샀는지 묻는다.
- 간이과세자의 업종별 부가가치율과, 상반기에 세금계산서를 발급해 7월에 예정신고를 했는지.

## 개인정보

입력에는 주민등록번호와 거래처 정보가 들어간다. 저장소에 커밋하지 말고(`private/` 는 무시됨) 외부 서비스로 보내지 않는다. MCP 의 `parse` 는 주민등록번호·계좌번호·카드번호를 가리지만 명령줄 `krvat parse` 는 가리지 않으니, 필요할 때만 읽고 답에 옮겨 적지 않는다.

## 지원하지 않는 신고서를 다룰 때

`krvat records [찾을 말]` → `krvat schema <레코드>` → 레코드 배열을 만들어 `krvat encode`. 레코드 배열은 `krvat parse 파일 --full` 이 내는 `records` 와 같은 모양이다.

## 코드를 고칠 때

- 칸의 위치와 길이는 `src/krvat/specs/*.json` 에만 있고 `tools/extract_spec.py` 가 만든다. 손으로 고치지 않는다.
- 근거는 국세청 설명서뿐이다. 다른 프로그램의 코드를 옮기지 않는다.
- `uv run pytest` 와 `uv run ruff check` 를 통과시킨다.
