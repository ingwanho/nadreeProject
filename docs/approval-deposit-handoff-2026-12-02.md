# 예약 승인 보증금 — 프론트 계약·서버 적용

**서버 반영 완료(2026-12-02):** `505d70d`, 인계 컬럼·CHECK 적용·API 재시작·관련 격리63개와 별도 MySQL 검증을 완료했다. [실제 적용·NULL 보존·미검증 결과](approval-deposit-server-verification-2026-12-02.md)를 참고한다. 아래 서버 미적용·전체 회귀 수치는 로컬 구현 작성 당시 기록이다. 양 앱·실기기 연동은 별도 확인 대상이다.

2026-12-02 요청서 `(2)` 기준으로 로컬 구현을 수정했다. 일반 사전예약과 고객 주도 Walk-in에 모두 적용한다. 실제 서버·테스트/운영 DB 적용, 양 앱 연동 및 기기 검증은 아직 실행하지 않았다.

## 승인 요청·금액 의미

관리자 인증으로 `POST /nadreego/booking/action`을 호출한다.

```json
{
  "bookedNo": "BONRTEST-RES-REQ-001",
  "action": "APPROVE",
  "finalPrice": 95,
  "depositAmount": 20
}
```

- 확정 필드명은 `depositAmount`다. `deposit`과 요청 `currency`는 받지 않는다.
- **`finalPrice`는 대여 금액과 보증금을 합한 총액**, `depositAmount`는 그 총액에 포함된 보증금이다. 위 예시는 대여 75달러 + 보증금 20달러 = 합계 95달러다. 서버가 보증금을 다시 더하지 않는다.
- 대여 금액은 `finalPrice - depositAmount`로 계산한다. 별도 저장 컬럼이나 `rentalAmount` 응답 필드는 추가하지 않는다.
- 승인 화면은 일일 금액 × 종료일 포함 일수로 대여 기본값을 제시하고 보증금 기본값은 0으로 둔다. 관리자는 할인·샵 조건을 반영한 금액을 직접 입력할 수 있다. 서버는 일일 요금과의 일치를 강제하지 않는다.
- USD 정수이며 두 금액 모두 0~2,147,483,647, **보증금 ≤ 총액**이다. 대여 금액 0도 허용한다. 현재 인계 흐름의 APPROVE에는 `finalPrice`가 필수다.
- 승인 시 `depositAmount` **생략 또는 JSON null은 0으로 저장**한다. 음수·소수·문자열·bool·상한 초과·총액보다 큰 보증금은 422 `INVALID_INPUT`이며 예약 승인이나 인계 생성이 이루어지지 않는다.
- `depositAmount`는 APPROVE 전용이다. REJECT/CANCEL에 명시하면 422다. 인계 흐름 이전의 예약은 기존 승인 절차를 유지하며 생략/null/0은 호환되고, 양수는 저장 경로가 없어 422로 거절한다.

## 응답 위치·예시

아래 금액 필드 발췌는 승인 이후의 값이다.

```json
{
  "finalPrice": 95,
  "depositAmount": 20,
  "currency": "USD"
}
```

| API | 금액 필드 위치 |
| --- | --- |
| POST `/nadreego/booking/action` APPROVE | `data.finalPrice`, `data.depositAmount` |
| POST `/nadreego/booking/select` 관리자 상세·업무/이력 조회 | `items[].finalPrice`, `items[].depositAmount` |
| GET `/api/v1/nadree/rental/reservations/{reservation_id}` | `item.finalPrice`, `item.depositAmount` |
| GET `/api/v1/nadree/rental/contracts/{rental_contract_id}` | `item.finalPrice`, `item.depositAmount` |
| GET `/api/v1/nadree/rental/ongoing` 및 `/completed` | `items[].finalPrice`, `items[].depositAmount` |
| GET `/nadreego/handovers/{handover_id}` 및 `/api/v1/nadree/rental/handovers/{handover_id}` | `item.finalPrice`, `item.depositAmount` |
| POST `/nadreego/rent/approve` | `data.finalPrice`, `data.depositAmount` |
| PATCH `/nadreego/booking/{booked_no}/vehicle` | `finalPrice`, `depositAmount` |

승인된 고객 레코드의 `price.finalTotal`도 **95**로 총액이다. 기본 견적·일일 요금과 할인 적용 후 총액은 다를 수 있다. 별도의 `deposit` 필드는 없다.

기존 보증금 미기록/NULL, 승인 전 또는 인계 없는 과거 레코드는 조회 시 `depositAmount: 0`이다. 승인 전·인계 없는 과거 기록의 `finalPrice`는 기존처럼 null일 수 있으므로 그때는 확정 대여 금액을 계산하지 않는다. DB의 기존 NULL 행은 일괄 수정하지 않는다.

## 저장·재시도·취소 정책

승인 트랜잭션에서 인계 준비 행에 총액과 보증금을 **함께 저장**한다. 같은 금액으로 승인 재요청하면 기존 인계를 반환한다. 총액 변경은 409 `FINAL_PRICE_ALREADY_CONFIRMED`, 총액은 같고 보증금만 변경하면 409 `DEPOSIT_AMOUNT_ALREADY_CONFIRMED`다. 범위를 벗어난 입력은 재요청에서도 먼저 422로 거절한다. 양수 보증금 승인 후 생략/null로 재요청하면 0으로 해석되어 409다.

승인 후 금액 수정 API는 제공하지 않는다. 고객 프로필·폼 수정은 승인 금액을 바꾸지 않는다. 폼 변경 거부 후 인계 재준비, 예약 차량 변경, 렌트 시작·취소·반납 후에도 승인 당시 금액을 보존한다. 과거 NULL 행을 읽거나 같은 금액으로 재승인해도 DB NULL을 0으로 덮어쓰지 않는다.

현재 EXTERNAL 흐름에서 이 기능은 **금액 기록**이다. 보증금 자동 청구·자동 반환·환불 처리나 보증금에 별도로 적용할 수수료 정책은 추가하지 않는다. 기존 PAYPAL 결제는 승인 총액을 결제 금액으로 사용하고 환불은 기존 실제 결제 레코드/취소 규칙을 따른다. 보증금을 환불 계산에서 분리하는 신규 규칙은 구현하지 않았으므로, 별도 보증금 정산이 필요하면 정책을 확정해야 한다. 앱은 금액 기록이나 반납 성공을 실제 보증금 반환 완료로 표시하면 안 된다.

## DB·배포 순서

`MSP_RENTAL_HANDOVER.deposit_amount` INTEGER NULL **1컬럼**을 추가한다. 인계35→36컬럼이며 기존 보증금 작업과 동일한 컬럼을 사용한다. CHECK는 NULL 또는 `0 <= deposit_amount <= final_price`다. 새 테이블·예약/계약의 중복 금액 컬럼·과거 데이터 이관은 없다.

1. 기존 인계 테이블을 비공개 백업하고 최신 코드를 받는다.
2. 서비스 실행 계정으로 아래 계획과 DB 이름을 확인한 뒤 적용한다. 예시 DB 이름은 테스트 환경 기준이다.
3. 재계획에 미적용 변경이 없는지 확인하고 API를 재시작한다. readiness가 새 컬럼을 검사하므로 DB를 먼저 반영한다.
4. 서버의 새 Swagger·승인/조회 계약을 검증한 뒤 관리자 앱의 양수 보증금 승인 제한을 해제한다. 관광객 앱은 총액/보증금을 구분하고 대여 금액은 차감해 표시한다. 서버가 먼저 배포되어야 한다.
5. 각 테스트/운영 환경의 DB 적용과 양 앱·실제 기기 검증을 따로 확인한다. 구 앱의 보증금 생략 요청은 0으로 호환된다. 보증금을 따로 입력하는 앱은 반드시 보증금을 포함한 합계를 `finalPrice`로 전송한다.

```bash
.venv/bin/python -m app.migrate
.venv/bin/python -m app.migrate --apply --confirm-database RIDERLOG_V2_DATA_TEST
.venv/bin/python -m app.migrate
```

예상 계획은 `add MSP_RENTAL_HANDOVER.deposit_amount`, `check MSP_RENTAL_HANDOVER.deposit_amount`다. 새 env·Firebase·S3/IAM 설정은 없다. `migrations/014_handover_deposit.sql`은 수동 검토용이며 app.migrate와 중복 실행하지 않는다. 이번 변경은 기존105경로/111메서드를 유지한다. 시각화 SQL은 실행하지 않는다.

## 검증

- 전체 격리 회귀: **1,074 passed / 23 skipped / 14 warnings**, 실패0. 건너뜀은 통과로 집계하지 않는다. 경고는 기존 TestClient 의존성과 Google 인증 모의 세션 정리에서 발생했다.
- 보증금 전용23개 검사: 생략/null/0/합계와 같은 금액/정수 최대값, 총액 초과·잘못된 타입422와 미승인·행 미생성, 일반/현장 승인, 같은 승인 재시도·변경409, 기존 DB NULL 보존·응답0, 인계 재준비·차량 변경·렌트 시작·반납 이력·취소 후 금액 보존, 과거 흐름의0 호환, 격리 SQLite 마이그레이션 재계획 및 CHECK 거절을 확인했다.
- 최종 Swagger 예시 갱신 후 관련24개 검사를 다시 통과했다. API 엑셀의 타입 계약이 있는 요청·응답 예시139개를 OpenAPI로 검증하고 통합 시트와의 일치를 확인했다.
- Swagger·API/DB 엑셀·통합 명세·시각화SQL을 동기화했다. 실제 공유 MySQL DDL·서버·앱·PayPal 실결제 검증은 별도다.
