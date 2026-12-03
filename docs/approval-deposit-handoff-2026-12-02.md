# 예약 승인 보증금 — 서버 반영 결과·프론트 전달

**테스트 DB·공개 API 서버 반영 완료(2026-12-02).** 서버 보고 커밋 `5246656`에서 구현 커밋 `505d70d` 적용 결과를 확인했다. 일반 사전예약과 고객 주도 Walk-in의 보증금 입력·조회 연동을 시작할 수 있다. [서버 적용·검증 보고서](approval-deposit-server-verification-2026-12-02.md)를 근거로 갱신한 문서이며, 양 앱·실기기 및 별도 운영 DB 적용 완료를 뜻하지 않는다.

| 항목 | 확인 결과 |
| --- | --- |
| 적용 DB | `RIDERLOG_V2_DATA_TEST`, MySQL 8.0.45 |
| 스키마 | 인계 `deposit_amount` 1컬럼·CHECK 적용, 35→36컬럼, 잔여 마이그레이션 0 |
| 기존 데이터 | 기존 인계24행의 기존35개 필드 동일, 새 보증금은24행 모두 NULL 보존 |
| API | 재시작 완료, 로컬·공개 헬스/문서 200, OpenAPI 동일·105경로/111메서드 |
| 서버 관련 검사 | 격리63개 통과, 실패·건너뜀0. 별도 임시 MySQL DDL·경계값 검사 통과 |
| 남은 확인 | 실제 업무 DB의 신규 승인·취소·반납 시험, 양 앱·실기기 연동, 별도 운영 DB 배포 |

공개 [Swagger](https://na-dree.com/docs)와 [OpenAPI](https://na-dree.com/openapi.json)에 승인 `depositAmount`와 95/20 예시가 반영됐다. 추가 env·Firebase·S3/IAM 설정은 없다.

## 승인 요청·금액 의미

관리자 인증으로 `POST /nadreego/booking/action`을 호출한다.

아래 예약번호는 형식 예시다. 앱 테스트에서는 해당 테스트 고객이 새로 요청한 예약의 실제 `bookedNo`를 사용한다.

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

## DB 반영 상태

`MSP_RENTAL_HANDOVER.deposit_amount` INTEGER NULL **1컬럼**을 테스트 DB에 추가했다. CHECK는 NULL 또는 `0 <= deposit_amount <= final_price`이며 실제 MySQL에서 ENFORCED=YES를 확인했다. 새 테이블·예약/계약의 중복 금액 컬럼·과거 데이터 이관은 없다. 기존 테이블 백업 후 두 ALTER를 적용하고 재계획 0·API 재시작을 확인했다.

현재 테스트 환경에서 마이그레이션을 다시 실행할 필요는 없다. 별도 운영 환경은 이 보고서의 적용 대상이 아니므로 해당 환경 배포 시 DB 적용·재시작을 따로 확인한다. 명령·백업·실제 적용 근거는 [서버 보고서](approval-deposit-server-verification-2026-12-02.md)를 따른다. `014_handover_deposit.sql`을 중복 실행하거나 시각화 SQL을 적용하지 않는다.

## 프론트 적용·테스트 순서

1. 관리자 앱에서 대여 금액과 보증금을 입력하고 두 값을 더한 합계를 `finalPrice`, 보증금을 `depositAmount`로 전송한다. 서버 지원 대기 때문에 막아 둔 양수 보증금 승인은 이 테스트 환경에서 해제할 수 있다.
2. 관광객 앱에서 일반 사전예약 또는 Walk-in을 새로 요청한다. 해당 지점 관리자 계정으로 요청을 조회하고 실제 `bookedNo`를 확보한다. 두 예약 유형을 각각 확인한다.
3. 관리자 앱에서 합계95·보증금20으로 승인하고 성공 응답의 두 값과 인계 ID를 확인한다. `finalPrice=75, depositAmount=20`은 대여55·보증금20이라는 뜻이므로 대여75를 표시하려면 합계95를 전송해야 한다.
4. 관광객 예약 상세와 관리자 업무 조회에서 합계95·보증금20·대여75 표시를 확인한다. 고객 `price.finalTotal`도95이며115로 재합산하면 안 된다.
5. 승인 상태에서 같은95/20 재요청은 성공,95/21은409 `DEPOSIT_AMOUNT_ALREADY_CONFIRMED`,96/20은409 `FINAL_PRICE_ALREADY_CONFIRMED`인지 확인한다. 통신 재시도에도 원래 두 금액을 함께 보낸다.
6. **아직 승인되지 않은 별도 예약**으로 생략/null→0과 보증금96·합계95→422를 확인한다. 이미 보증금20으로 승인한 예약에서 생략/null로 재요청하면 입력이0으로 해석되어409가 되는 것이 정상이며, 저장된 보증금20은 유지된다.
7. 인계·렌트 시작·반납 후 고객 완료 이력과 관리자 조회에서95/20 보존을 확인한다. 취소와 차량 변경도 별도 테스트 예약으로 확인한다. 기존 미기록은0으로 표시하고 승인 전 `finalPrice=null`은 미확정으로 처리한다.
8. 테스트 DB 연동 확인 후 각 앱 릴리스·실제 기기 테스트를 진행한다. 보증금 생략 구 앱의 호환도 확인하고 별도 운영 환경 적용 상태는 따로 점검한다.

이번 작업은 EXTERNAL 금액 기록 기능이다. 앱에서 반납 완료를 보증금 반환 완료로 자동 표시하지 않는다.

## 검증 근거와 남은 범위

- **이번 서버 적용:** 관련 격리 **63 passed / 0 failed / 0 skipped / 2 warnings**. 보증금 전용23개, 인계v2·대기 승인·차량 변경·EXTERNAL 취소/반납·소유권·기존 모의 결제 흐름을 포함한다. 경고는 기존 TestClient 의존성 안내다.
- **별도 임시 MySQL:** 8.4.6에서 CLI 적용·재계획·재적용과 NULL/0/20/95 허용, -1/96 거절을 확인했다. 실제 서비스의8.0.45와 버전이 다르며 pytest63개에 더하지 않는다. 실제 테스트 DB에서는 컬럼·CHECK 활성화·기존 데이터 보존·잔여계획0을 확인했다.
- **코드 작성 당시 로컬 전체 회귀:** 1,074 passed / 23 skipped / 14 warnings. 이후 최종 예시 관련24개와 OpenAPI 타입 계약이 있는 엑셀 예시139개를 확인했다. 이번 서버에서 전체 회귀를 재실행했다는 의미가 아니며 서버63개와 합산하지 않는다.
- **아직 검증하지 않은 부분:** 실제 업무 DB에서 신규 보증금 예약 승인·취소·반납·차량 변경, 양 앱·실기기의 입력/표시·구 앱 호환·알림, 실제 결제·보증금 정산. 서버 적용 과정에서는 업무 승인·결제·푸시를 발생시키지 않았다.
