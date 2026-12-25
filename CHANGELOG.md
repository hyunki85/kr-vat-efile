# 바뀐 것

## 0.2.0 (아직 내지 않음)

- 간이과세자 신고: 입력 최상위에 `"taxpayer_type": "simplified"`, 모양은 `krvat schema --input simplified`
- 기한후신고(무신고·납부지연 가산세 계산), 가산세 직접 입력, 월별 조기환급, 영세율 매출과 수출실적명세서, 부동산임대공급가액명세서
- 검사 강화: 꼭 내야 하는 첨부서류, 10% 가 아닌 세액, 업종별 의제매입 공제율, 환급 은행, 카드번호, 서식 사이의 합계
- **입력이 바뀜**: `purchases.cards.fixed_assets` 는 건물·기계·차량·기타로 나누어 받고, `credits.e_invoice.available` 은 없앰(건수×200원으로 계산)
- 고침: 환급 5천만원 이상이면 환급계좌가 빠지던 것, 카드로 산 고정자산이 취득명세서에 안 들어가던 것, 의제매입이 한도를 넘을 때의 매입금액
- `krvat ledger`: 카드·현금영수증 매입 내역(CSV·xlsx)을 `purchases.cards` 로 모으기
- `krvat mcp`: MCP 서버(stdio). `parse` 는 주민등록번호·계좌번호·카드번호를 가려서 준다
- 파이썬에서 쓰는 짧은 이름: `build`, `check`, `parse`, `encode`, `schema`, `records`, `record_schema`, `card_purchases`, `errors`, `KrvatError`. 예전 이름도 그대로 된다
- 타입 정보(`py.typed`)
- `krvat schema <레코드>` 의 첫 칸에 `start: 0` 이 빠지던 것을 고침

## 0.1.0

- 일반과세자 예정·확정 정기신고 파일 만들기, 파일 읽기·검사, 서식 찾기
