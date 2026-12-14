# Nadree DB 변경 안내

2026-12-03 신청 차량 연결·승인 이후 점유 변경은 기존 컬럼/JSON을 사용하므로 신규 마이그레이션이 없다. 아래 12월2일 보증금 테스트 DB 적용 결과를 유지한다. [최신 적용 안내](../docs/request-vehicle-link-handoff-2026-12-03.md).

## 2026-12-02 승인 보증금 — 테스트 DB 서버 적용 완료

2026-12-02 `505d70d`를 실제 `RIDERLOG_V2_DATA_TEST`에 적용했다. 컬럼·CHECK ENFORCED, 기존24행의 기존35개 필드·새 NULL 보존, 재계획0·API 재시작을 확인했다. 이 환경에서는 중복 적용하지 않는다. 별도 운영 DB는 미검증이다. [서버 적용 결과](../docs/approval-deposit-server-verification-2026-12-02.md). 아래는 새 환경 적용 시의 절차다.

`app.migrate`에 `MSP_RENTAL_HANDOVER.deposit_amount` nullable INTEGER와 `ck_handover_deposit` 0 <= deposit_amount <= final_price CHECK 계획을 추가했다. 기존 행은 NULL을 보존하고 신규 승인 생략/null은 앱에서0을 저장하고 기존 NULL은 조회에서0으로 반환한다. final_price는 보증금 포함 합계다. 기존 인계 테이블 백업 후 read-only plan → `--apply --confirm-database` → 재계획 → API 재시작 순서다. `014_handover_deposit.sql`과 중복 실행하지 않는다. [API 계약·적용 안내](../docs/approval-deposit-handoff-2026-12-02.md).

## 2026-11-24 인계 개정 — 서버 미적용

신규 인계1테이블·사용자3컬럼·계약 handover_id·차량 untracked_rent_until 및 관련 제약을 app.migrate에서 검사/적용한다. 구 사용자 passport_img_key는 non-NULL 참조가 남아 있으면 삭제를 거절한다. [적용서](../docs/handover-server-apply-2026-11-24.md)의 백업·계획·실행·재계획 절차를 따른다. [013 SQL](013_handover.sql)은 비교용 부분 DDL이며 실제 CHECK/콜레이션을 반영하는 app.migrate와 중복 실행하지 않는다.


## 2026-11-06 관리자 개인정보 요청 — 1컬럼, 서버 적용 완료

신규 SQL 테이블 없이 `MSP_SPOT_RENT.deletion_request_id VARCHAR(80) NULL`만 추가한다. 대표 삭제 대기 중 신규 예약/가입 유입을 같은 지점 잠금 아래 차단하는 포인터이며 작업은 기존 FCM Firestore에 보관한다. `app.migrate`로 계획/적용/재계획한다. [012_account_deletion_gate.sql](012_account_deletion_gate.sql)은 같은 ALTER의 검토용이라 중복 실행하지 않는다. 컬럼 적용 후 API 재시작·배치 설치가 필요하며 [전체 적용서](../docs/admin-privacy-server-apply-2026-11-06.md)를 따른다. 완료 최소 기록은 30일, 미완료는 보존한다. 여권 라우트 등록 중단은 스키마 변경·이미지 삭제를 포함하지 않는다.

**2026-11-06 08:16 UTC 실제 적용:** 사용자 승인 후 RIDERLOG_V2_DATA_TEST의 대상 테이블을 접근 제한 백업하고 ec2-user로 승인된 컬럼 1개만 적용했다. 기존 2행의 모든 값은 동일하고 새 컬럼은 NULL이다. 재계획 **No pending changes.**·API 재시작·5분 배치 최초 실행 완료. 아래 수동 SQL을 다시 실행할 필요는 없다. [실제 결과·백업](../docs/admin-privacy-server-result-2026-11-06.md).

## 2026-11-03 추가 계약 — 요청 결과 1테이블, 서버 미적용

사용자 승인으로 `MSP_RENTAL_ONSITE_REQUEST`만 추가한다. 신규 코드의 `app.migrate`가 생성/호환성을 검사하며, [011_onsite_request.sql](011_onsite_request.sql)은 같은 CREATE TABLE의 별도 확인용이다. 둘을 중복 적용하지 않는다. 기존 예약 3컬럼·인덱스·CHECK는 이전 서버에 적용됐고 이번에 다시 변환하지 않는다. 고객 인수 OFF 설정이 제거되므로 [서버 적용 실행서](../docs/qr-onsite-final-server-apply-2026-11-03.md)에 따라 양 앱 전환 준비 후 배포한다. QR 시험 데이터는 [등록 요청 파일](../deployment/onsite-qr-test-requests.json)을 사용하며 실제 등록은 별도 승인된 테스트 환경에서 수행한다.

## 2026-10-18 PayPal 연결 단순화 — 서버 미적용

온보딩·요청 결과·개인정보 작업 테이블을 모두 제외했다. 판매자 연결은 기존 MSP_SPOT_RENT.paypal_merchant_id 및 paypal_environment를 사용하며 결제 당시 판매자 보존 컬럼도 유지한다. 해당 컬럼이 이미 적용되어 있다면 이번 단순화로 추가할 DB 항목은 없다. 이전 미적용 변경은 app.migrate 계획에 출력될 수 있으므로 대상 DB/백업/계획을 먼저 확인한다. 기존 서버의 테이블은 자동 삭제하지 않는다. [서버 적용 안내](../docs/nadree-full-change-handoff.md) 참조.

## 2026-10-16 지점별 PayPal 판매자 — 서버 미적용

`app.migrate`가 MSP_SPOT_RENT.paypal_merchant_id VARCHAR(13), paypal_environment VARCHAR(10), MSP_RENTAL_PAYMENT.paypal_merchant_id VARCHAR(13)을 nullable로 추가한다. 판매자 ID는 지점 간 중복 가능하며 UNIQUE를 추가하지 않는다. 기존 행은 NULL 유지, env/현재 지점으로 과거 결제 판매자를 추정하지 않는다. 기존 결제는 원거래 확인 후 별도 이관해야 하며 미설정 지점 승인은 차단된다. [설정 API·안전 적용 순서](../docs/spot-paypal-platform-handoff-2026-10-16.md) 확인 후 적용한다.

QR 후속 적용: 새 서버 키 조건 확인·백업·API 재시작 후 테스트 차량 2대/센서 1개·QR 이력을 추가했다. 실제 대표/일반관리자 조회는 성공했으며 전체 후속 검사 15개 통과다. MSP_SENSOR.sensor_code는 실제 생성 컬럼이므로 SQL은 직접 값을 넣지 않고, 전달 해시 세션 변수의 collation을 정규화한다. 키 변경·기존 행 덮어쓰기는 하지 않았다. 아래 “QR 미적용”은 이전 기록이며 [최신 QR 결과](../docs/server-apply-verification-2026-10-13.md)를 따른다.

2026-10-13 실제 서버 반영: RIDERLOG_V2_DATA_TEST에서 접근 제한 백업 후 결제 복구·위치 정정 nullable 컬럼 4개를 적용하고 No pending changes를 확인했다. QR 시드는 임시 키 조건으로 미적용이며 실제 MSP_SENSOR의 spot_master_id에 맞춰 SQL만 정정했다. 아래 과거 “미적용”은 작성 당시 기록이다. [서버 적용·검증 결과](../docs/server-apply-verification-2026-10-13.md).

## 차량 QR 테스트 데이터 추가 (위치 조회 제외)

[test_seed_vehicle_qr.sql](test_seed_vehicle_qr.sql)은 기존 테스트 지점·모델을 재사용해 다음 데이터를 추가한다. 실제 DB에는 아직 실행하지 않았다.

| 차량 ID | 구성 | QR 원문 예시 |
| --- | --- | --- |
| NRTEST-QR-ONLY-001 | QR 전용, 센서 없음 | testQr123123 |
| NRTEST-QR-SENSOR-001 | QR + 센서 NRTEST-SENSOR-QR-001 | testQr456456 |

두 차량 모두 AVAILABLE, PREMIUM 일 가격 45이며 QR·지점 연결 이력도 함께 생성한다. 센서 코드는 QR과 별개이며 Firebase 위치 데이터는 생성하지 않는다. 기존 예약·결제·계정·권한·재고는 변경하지 않는다.

선행 조건은 `test_seed_top_level.sql`의 지점/관리자와 `test_seed_web_requirements.sql`의 `NRTEST-WEB-MODEL-125`다. 이미 적용했다면 이전 시드를 다시 실행할 필요가 없다. 대상은 `RIDERLOG_V2_DATA_TEST`, 서버는 MySQL 8.0.16 이상이다. 실제 DB 구조가 저장소 스키마와 같은지 먼저 확인한다.

### 1. 서버에서 QR 해시 계산

프론트는 QR 원문을 전송하지만 DB에는 서버 키로 계산한 HMAC-SHA256을 저장한다. 아래 예시 원문을 테스트에 사용할 값으로 바꾸면 된다. `.env`의 키 자체를 복사하거나 출력하지 않는다. 키가 변경되면 기존 QR 검증에도 영향을 주므로 테스트 때문에 키를 변경하지 않는다.

```sh
cd /srv/nadree-api
sudo -u ec2-user .venv/bin/python - <<'PY'
import hashlib
import hmac
from app.config import Settings

key = Settings().qr_hash_key.get_secret_value().encode()
if len(key) < 32:
    raise SystemExit("NADREE_QR_HASH_KEY 설정을 확인하세요 (최소 32바이트).")
for label, raw in (("QR_ONLY", "testQr123123"), ("QR_WITH_SENSOR", "testQr456456")):
    print(label, hmac.new(key, raw.encode(), hashlib.sha256).hexdigest())
PY
```

### 2. 승인된 테스트 DB에 추가

아래 두 자리표시자를 위에서 출력한 각각의 64자리 해시로 바꾼다. DB 비밀번호는 프롬프트에서 입력한다.

```sh
cd /srv/nadree-api
mysql -h www.riderlog-lte.com -P 50020 -u Datateam -p \
  --init-command="SET @nr_qr_only_hash='QR_ONLY_64자리_해시', @nr_qr_sensor_hash='QR_WITH_SENSOR_64자리_해시'" \
  RIDERLOG_V2_DATA_TEST < migrations/test_seed_vehicle_qr.sql
```

반드시 위처럼 배치 입력으로 실행하며 `--force`나 개별 문장 실행을 사용하지 않는다. 선행 데이터 누락·잘못된 해시 형식·기존 식별자 충돌이면 중단한다. 업무 테이블은 모두 InnoDB인지 확인하며, 배치 오류로 연결이 종료되면 미완료 트랜잭션은 롤백된다. 재실행도 충돌로 중단하므로 기존 행을 삭제하거나 덮어써서 반복하지 않는다.

성공하면 마지막 조회에 차량 2대와 각각 `QR_ONLY`, `QR_WITH_SENSOR`가 출력된다. 이후 해당 지점 권한을 가진 관리자로 `POST /nadreego/vehicle/qr/validate`에 각각의 원문을 `qrCode`로 전달해 차량/센서 연결 응답을 확인한다. 이 시드는 위치 조회나 예약·결제 전체 시나리오의 검증 완료를 의미하지 않는다.

## 2026-10-13 결제 복구·위치 정정 — 서버 미적용

`app.migrate`가 다음 nullable 컬럼을 없을 때만 추가한다. 과거 결제 요청 정보를 추정해서 채우지 않는다.

| 테이블 | 컬럼 | 목적 |
| --- | --- | --- |
| MSP_RENTAL_PAYMENT | order_requested_at DATETIME | 주문 외부 호출 전 시각·재전송 가능 기간 |
| MSP_RENTAL_PAYMENT | capture_requested_at DATETIME | 캡처 외부 호출 의도 기록·결과 불명 보호 |
| MSP_RENTAL_PAYMENT | refund_attempt_state JSON | 환불 요청 식별자·불변 금액·시도 횟수·PG 상태·운영 확인 표시 |
| MSP_RESERVATION_HISTORY | details JSON | 위치 정정 전후 스냅샷·정정 대상 |

백업·대상 DB 확인 → 읽기 전용 계획 조회 → 승인된 마이그레이션 → API 재시작 → 결제 작업 1회 검증 → 단일 결제 타이머 적용 순서다. 이번 로컬 작업에서 서버 DB 변경은 수행하지 않았다. 기존 `FAILED/PENDING` 환불에 요청 금액·식별자 기록이 없으면 자동 새 환불을 만들지 않으며 PayPal 거래 내역으로 먼저 확인한다.

결제 행/감사 이력은 롤백 시에도 삭제하지 않는다. 구버전 결제 코드로 즉시 되돌리면 결과 불명 요청의 안전 장치를 잃으므로, 문제가 있으면 결제 처리를 중지하고 기록과 PG 결과를 대조한 뒤 복구한다. 명령은 [인수 문서](../docs/nadree-full-change-handoff.md)의 최신 절 참조.

## 2026-10-12 추가 변경 — 미적용

아래는 새 코드에 필요한 변경이며 운영 DB에는 실행하지 않았다. 과거 알림 테이블 제외·삭제 안내와 이전 취소 정책보다 이 절이 우선한다.

| 대상 | 추가 내용 |
| --- | --- |
| MSP_RENTAL_PAYMENT | cancellation_requested_by_type VARCHAR(20), cancellation_requested_by_id VARCHAR(36), refund_percentage INT, 모두 nullable |
| MSP_RENTAL_CONTRACT | pickup_location_snapshot, return_location_snapshot, nullable JSON |
| MSP_SPOT_RENT | address_detail VARCHAR(200), directions VARCHAR(500), nullable |
| MSP_RENTAL_NOTIFICATION | 지점 공통 알림·읽음, event_key UNIQUE, 지점/읽음/ID 인덱스 |

`app.migrate` 기본 실행은 읽기 전용 계획 조회다. 없는 컬럼·테이블·인덱스만 계획하며 과거 취소 요청자·환불률·위치를 추정해서 채우지 않는다. 기존 알림 테이블이 다른 구조라면 자동 덮어쓰기·삭제 없이 중단하므로 실제 DDL과 데이터 이전을 검토한다. 새 알림 테이블은 예약·결제 등 업무 트랜잭션에 필요하므로 승인된 스키마 적용 후 코드를 재시작한다. 아래 승인·백업 절차를 그대로 따른다.

환불 정책: 관리자 시작일 전 100%, 당일부터 취소 금지. 고객 시작일 전 90%, 당일부터 인계 전 취소 가능·0% 환불. 날짜는 업무 시간대 기준이다.

## 과거 변경 이력

DB 계획 v2.24는 지점 소개·연락 이메일 2컬럼과 기존 관리자 phone VARCHAR(200) 확장을 포함한다. 고객 refresh token 테이블을 포함한 전체 렌탈 계획은 18개 업무 테이블이며, 이 폴더는 승인된 공통 변경과 결제 환불·고객 인증에 필요한 부분을 다룬다. 알림 큐 테이블은 현재 제외하고, 새 Firebase 프로젝트 연결 후 별도로 설계한다.

| 순서 | 변경 | 조건 |
| --- | --- | --- |
| 1 | `MSP_ADMIN.fcm_token VARCHAR(512) NULL` | 없을 때 추가 |
| 2 | `MSP_ADMIN.fcm_token_updated_at DATETIME NULL` | 없을 때 추가 |
| 3 | `MSP_ADMIN.fcm_token` 인덱스 | 동일 컬럼 인덱스가 없을 때 추가 |
| 4 | `MSP_SPOT_RENT` | 없을 때 기존 001 SQL의 6컬럼 생성 후 아래 소개·연락 이메일 2컬럼을 추가하여 최종 8컬럼. 물리 FK를 임의 추가하지 않음 |
| 5 | `MSP_RENTAL_ADMIN_REQUEST` | 없을 때 [002_rental_admin_request.sql](002_rental_admin_request.sql)의 8컬럼·중복/상태 제약 생성. 이미 있으면 필수 컬럼·지점별 이메일/계정 유일성 확인 |
| 6 | `MSP_ROLE` 대표/일반 코드 2행 | 없을 때만 삽입, 비활성 역할을 임의 재활성화하지 않음 |
| 7 | `MSP_SPOT_RENT.introduction VARCHAR(500) NULL` | 없을 때 추가, 기존 행은 NULL. 이미 있으면 타입·길이 검사 |
| 8 | `MSP_SPOT_RENT.contact_email VARCHAR(200) NULL` | 없을 때 추가, 기존 행은 NULL. 관리자 개인 이메일과 별개 |
| 9 | `MSP_ADMIN.phone VARCHAR(200)` | 기존 VARCHAR 길이가 200 미만일 때만 확장. 200 이상이면 축소하지 않음 |
| 10 | 렌탈 사용자 분리 | [003_rental_user_uid_token.sql](003_rental_user_uid_token.sql)로 MSP_RENTAL_USER를 MSP_DRIVER와 분리하고 렌탈 참조를 uid_token으로 전환 |
| 11 | PayPal 환불 상태 | [004_payment_refund.sql](004_payment_refund.sql)로 결제 행에 환불 요청·환불 ID·환불 상태를 저장 |
| 13 | 나드리 로그아웃 토큰 폐기 시각 | [006_rental_user_logout.sql](006_rental_user_logout.sql)로 고객 access token 폐기 시각을 저장. FCM 토큰은 보존 |
| 14 | 나드리 고객 refresh token | [008_rental_user_refresh_token.sql](008_rental_user_refresh_token.sql)로 관리자 토큰과 분리된 고객 세션을 저장. UID별 활성 토큰은 1개이며 로그인·갱신 시 이전 토큰을 폐기 |
| 15 | 렌탈 조회 복합 인덱스 | `MSP_VEHICLE_SPOT_HISTORY`, `MSP_RESERVATION`, `MSP_RENTAL_CONTRACT`에 캘린더·차량 가용성 조회용 인덱스를 없을 때만 추가 |
| 16 | 마스킹 여권 이미지 키 | `MSP_RENTAL_USER.passport_img_key VARCHAR(500) NULL`을 없을 때만 추가. 이미지 원문은 DB에 저장하지 않음 |
| 17 | 환불 정책 목표금액 | [010_refund_policy.sql](010_refund_policy.sql)로 환불 목표금액 저장. 고객 취소 90%, 관리자 취소 100%. 렌트 당일부터 고객 취소 자체 차단 |

기존 001·002 SQL은 수정하지 않는다. `app.migrate`가 신규 생성/이미 생성된 DB 모두를 검사하여 필요한 ALTER만 실행 계획에 추가한다. 소개·이메일 중 하나만 존재해도 나머지만 추가한다. 기존 phone의 NULL 여부·문자셋·collation·설명은 SQLAlchemy MySQL DDL 생성으로 유지하며, 특수 기본값/생성 컬럼 또는 예상과 다른 타입은 수동 검토를 요구한다. 기존 데이터 변환·재암호화·평문 저장은 하지 않는다. 실제 MySQL에서의 적용/재적용은 별도 검증한다.

복합 인덱스는 API 결과나 예약 규칙을 변경하지 않는다. `MSP_VEHICLE_SPOT_HISTORY`에는 현재 지점 차량 조회용 `idx_vehicle_spot_current(spot_master_id, released_at, vehicle_id)`, `MSP_RESERVATION`에는 전체 모델 캘린더용 `idx_reservation_calendar(spot_master_id, reservation_status, start_datetime, model_id)`, `MSP_RENTAL_CONTRACT`에는 지점·차량별 계약 조회용 `idx_rental_contract_calendar(pickup_spot_master_id, vehicle_id, contract_status, actual_start_time, actual_end_time)`를 추가한다. 기존 `ix_reservation_availability(spot_master_id, model_id, reservation_status, start_datetime)`는 모델 지정 가용성 계산용으로 유지한다. 같은 컬럼 순서의 인덱스가 다른 이름으로 이미 있으면 추가하지 않으며, 같은 이름에 다른 컬럼 구성이 있으면 자동 적용을 중단하고 수동 검토를 요구한다.

기존 DB에 `MSP_RENTAL_NOTIFICATION`이 이미 생성되어 있다면 삭제하지 않는다. 위 2026-10-12 구조와 비교하여 호환 여부·데이터 이전 필요성을 확인한다.


`MSP_RENTAL_USER`가 이미 있는 DB에는 `008_rental_user_refresh_token.sql`을 적용해 고객 세션 테이블을 추가한다. 기존 관리자 `MSP_REFRESH_TOKEN`이나 `MSP_DRIVER` 관련 테이블은 변경하지 않는다.

실행 순서는 도구가 출력하는 계획을 따른다. 사용자 계정의 역할·소속·MFA·초대 코드는 이 마이그레이션에서 변경하지 않는다. 기존 지점 전체에 렌탈 행이나 과거 계정의 신청을 자동 생성하지 않는다. 비밀번호 링크 저장용 테이블은 추가하지 않는다.

신청 테이블은 MSP_ADMIN 계정을 admin_id로 참조하며, `POST /nadreego/admin/signup`이 입력 이메일을 casefold 정규화해 RiderLog 호환 계정과 REQUESTED 신청을 함께 저장한다. 완료된 신청 행을 삭제하거나 REQUESTED로 재설정하지 않는다. 현재 email/action 계약에서 재신청·복수 이력은 후속 설계 대상이다. 상세는 [DB 계획](../../rental-project-master.md#db-msp_rental_admin_request)을 참조한다.

## 계획 확인

```sh
.venv/bin/python -m app.migrate
```

명시적으로 설정한 `NADREE_DATABASE_URL`만 읽는다. 기본값은 읽기 전용이다. 기존 업무 테이블·필수 컬럼이 없거나 알려진 충돌이 있으면 중단한다. 이는 모든 인덱스·제약·기존 데이터 호환성을 증명하는 검사는 아니므로 실제 `SHOW CREATE TABLE`과 선행 마이그레이션을 별도 검토한다.

## 승인 후 적용

백업·스테이징 테스트·공유 DB 담당자 승인을 받은 뒤에만 아래 명령을 실행한다. `DATABASE_NAME`은 설정한 실제 DB 이름과 같아야 한다. **이번 작업에서는 실행하지 않았다.**

```sh
.venv/bin/python -m app.migrate --apply --confirm-database DATABASE_NAME
.venv/bin/python -m app.migrate
```

- migration named lock으로 이 도구끼리의 동시 적용을 제한한다. 기존 배포 도구도 적용 주체를 하나로 조율해야 한다.
- MySQL DDL은 암묵적 COMMIT을 발생시킬 수 있으므로 전체 롤백을 보장하지 않는다. 실패하면 실제 적용된 스키마를 확인한 뒤 다시 계획을 조회한다.
- 재조회 결과 pending 없음과 실제 스키마·역할 상태를 확인한다. 현재 로컬에서는 MySQL 적용/재적용을 검증하지 못했다.
- 기존 데이터·테이블·컬럼을 자동 삭제하는 down migration은 제공하지 않는다. 복구는 백업 및 변경별 검증으로 진행한다.
- 스키마 변경 후에는 반영된 스키마를 읽도록 새 API 프로세스를 재시작한다.

## 배포 전 확인

`MSP_ADMIN.primary_spot_master_id`, 기존 역할·scope·refresh 테이블, 정규 조직 테이블, 계약 상태·기간이 실제 DB와 맞아야 한다. `unit_name`은 있는 경우에만 함께 기록한다.

관리자 phone은 저장용 200자이고 API 원문 입력 상한은 기존 20자다. 호환되는 `NADREE_FIELD_ENCRYPT_KEY` 설정이 필요하며 암호문이 저장 길이를 넘으면 잘라 저장하지 않고 거절한다. 샵 introduction/contact_email은 이번 계획에 추가했으므로 업무 API 사용 전 실제 DB 적용 여부를 확인한다.

ERDCloud SQL 전체를 운영 DB에 실행하지 않는다. `metadata.create_all/drop_all`은 `tests/`의 격리된 테스트에만 있으며 애플리케이션 시작 시 실행되지 않는다.

## 격리 테스트 계정·최상위 조직

별도 테스트 DB에서만 `test_seed_top_level.sql`을 실행하면 최상위 계약·L1 조직·`MSP_SPOT_MASTER`·`MSP_SPOT_RENT`·대표 관리자·렌탈 role/scope가 함께 생성된다. 테스트 계정은 `nadree.test.admin` / `Nadree-Test-123!`이며, 시드 SQL은 `NR_TEST_20260921` 식별자 행만 멱등적으로 갱신하고 기존 행을 삭제하지 않는다. 하위 region/local/spot은 대표 계정으로 로그인한 뒤 `POST /api/v1/organizations/spots`를 호출해 API가 RiderLog 계층 데이터를 생성하는지 검증한다. 운영 DB에서 실행하지 않는다.

그 다음 `test_seed_rental_scenarios.sql`을 실행하면 기존 테스트 지점을 기준으로 일반관리자·모델·차량·가격·재고·배송지역·관광객·예약 상태별 행·렌트 계약·결제 상태를 추가한다. 이 파일은 `NRTEST_*` 행만 정리 후 재생성하며, QR 해시는 서버의 `NADREE_QR_HASH_KEY`를 사용하므로 SQL에 넣지 않는다. 고객 API 화면 검증에는 이 파일까지 실행하고, QR 인계 테스트에는 관리자 API로 QR을 별도 발급한다.

웹 고객 API의 가격·배송·상세 응답을 추가 확인하려면 그 다음 `test_seed_web_requirements.sql`을 실행한다. 이 파일은 `NRTEST-WEB-*` 차량·모델과 Canggu 테스트 배송지역만 추가하며, 같은 모델의 BASIC/PREMIUM 가격, 배송지역 불일치, 배송 미지원 모델, 브라우저용 테스트 이미지 URL을 확인할 수 있게 한다. 이 파일도 별도 테스트 DB에서만 실행한다.
## 관리자·지점 연결 이력 백필 — 2026-12-14

기존 공유 `MSP_ADMIN_SPOT_HISTORY` 구조를 사용하며 새 DDL은 없다. 실제 scope의 권한·부여 시각을 사용하고 같은 열린 이력은 건너뛴다. 주 소속만 보고 관리 권한을 추정하지 않는다. 잘못된 참조·닫힌 이력 충돌·미래 시각은 별도 보고하며 원본 연결을 고치지 않는다. 부여 시각이 없는 scope는 관측 시각으로 기록한 건수를 구분한다.

기본값은 읽기 전용 계획이다. 적용에는 확인한 DB 이름과 접근 제한 백업 경로가 필요하다. 서비스 계정으로 실행하고 백업 부모 폴더는 해당 계정 소유·700 권한으로 미리 준비한다.

```bash
.venv/bin/python -m app.admin_spot_history_backfill
.venv/bin/python -m app.admin_spot_history_backfill --apply \
  --confirm-database RIDERLOG_V2_DATA_TEST \
  --backup-directory /srv/nadree-api/build/private-backups
.venv/bin/python -m app.admin_spot_history_backfill
```

백업600·SQL 트랜잭션·기존 행 보존·재계획 0건을 확인하며, 중복 배치 방지를 위해 MySQL advisory lock을 사용한다. 다른 서버의 직접 SQL 쓰기까지 강제하는 DB 트리거는 추가하지 않는다. [실제 적용 결과·제외 항목·복구 자료](../docs/admin-spot-history-server-result-2026-12-14.md).
