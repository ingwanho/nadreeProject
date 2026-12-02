# 승인 보증금 서버 적용·검증 결과 — 2026-12-02

**서버 적용 완료.** 실제 테스트 DB에 인계 보증금 컬럼·CHECK를 추가하고 API를 재시작했다. 관련 격리 pytest **63개 통과**, 별도 로컬 MySQL DDL·경계값 검증도 통과했다. 실제 예약 승인·결제·푸시를 시험하지 않았으며, 양 앱·실기기 연동과 구분한다. 시각은 UTC(발리 +08:00) 기준이다.

## 적용 커밋과 서버

| 항목 | 실제 결과 |
| --- | --- |
| 적용 경로 | `/srv/nadree-api` |
| 적용 전 | `main`, `21b25c255a7c8a3f8c7104fcb2c6505b9b63279d`, 작업 트리 깨끗함 |
| 최신 코드 | `git pull --ff-only origin main` 성공, 충돌·reset·기존 변경 삭제 없음 |
| 적용 커밋 | `505d70db4c5264d09fb263e3b5d756d89ef26044` |
| 기준 문서 | [승인 보증금 인계서](approval-deposit-handoff-2026-12-02.md) |
| 서비스 | `nadree-api.service`, 실행 사용자 `ec2-user`, 기존 `.venv` |
| 실제 연결 DB | `RIDERLOG_V2_DATA_TEST`, MySQL 8.0.45 |
| API 재시작 | 08:19:20 UTC(발리 16:19:20), PID `2986823` → `3906254` |
| 최종 상태 | active/running, Result=success, startup complete |

실행 중 프로세스의 DB 환경과 마이그레이션 설정이 일치하는지 비밀값 없이 대조했다. `.env` 내용·소유권·600 권한, 기존 신뢰 프록시 옵션·서비스 설정, Firebase 설정 파일의 해시를 전후 비교해 유지됨을 확인했다. env·암호화 키·Firebase·S3/IAM 변경은 필요하지 않았고 실행하지 않았다.

## 실제 DB 적용

### 읽기 전용 계획과 비공개 백업

서비스 계정으로 다음 읽기 전용 명령을 먼저 실행했다.

```bash
sudo -u ec2-user -H bash -lc '
cd /srv/nadree-api
.venv/bin/python -m app.migrate
'
```

계획은 아래 두 항목뿐이었다. 다른 마이그레이션·데이터 이관은 없었다.

```text
PENDING add MSP_RENTAL_HANDOVER.deposit_amount
PENDING check MSP_RENTAL_HANDOVER.deposit_amount
Read-only plan; no database writes.
```

08:14:50 UTC 실제 인계 테이블의 24행·35컬럼과 스키마를 비공개 백업했다.

- 디렉터리: `/home/ec2-user/.nadree-private/approval-deposit-20261202T081450657890Z/`.
- `handover-table.sql`: **54,857바이트**, mysqldump 정상 종료·완료 표식·SHA-256 확인.
- 기존 행과 스키마의 전후 비교용 비공개 JSON도 보관했다.
- 디렉터리 700·파일 600, ec2-user 소유. DB 자격정보는 메모리 전용 설정으로 전달했고 명령 인자·출력·문서에 기록하지 않았다.
- 대상 테이블 백업이며 전체 DB 백업 또는 실제 복구 시험을 수행했다는 의미는 아니다.

### 적용과 재계획

관련 격리 검사 통과와 백업 무결성·설정 보존·허용된 두 작업만 존재함을 확인한 뒤, ec2-user로 실제 CLI를 호출했다.

```bash
.venv/bin/python -m app.migrate --apply --confirm-database RIDERLOG_V2_DATA_TEST
.venv/bin/python -m app.migrate
```

08:18:06~08:18:12 UTC 결과:

| 항목 | 기대 | 실제·판정 |
| --- | --- | --- |
| 새 컬럼 | `deposit_amount INTEGER NULL`, 기본 NULL | 확인, 인계 **35→36컬럼** |
| 제약 | `ck_handover_deposit` | 생성·**ENFORCED=YES** |
| CHECK 본문 | NULL 또는 `0 <= deposit_amount <= final_price` | information_schema에서 실제 식 확인 |
| 적용 CLI | exit 0 | 통과 |
| 재계획 | 잔여 0 | **No pending changes.** |
| 기존 인계 행 | 24행 보존 | 24행 모두 존재 |
| 기존 35개 필드 | 변경 없음 | 24행 전체 값 일치 |
| 기존 보증금 | 일괄 채움 없음 | 새 컬럼 24행 모두 **NULL 유지** |
| 전체 테이블 수 | 새 테이블 없음 | 전후 78개 |

예약 90건·렌트 계약 32건·결제 13건·회원 38건의 **행 수**도 전후 동일했다. 이들 테이블의 모든 필드를 전수 비교했다는 의미는 아니다. 이번 적용 명령은 두 ALTER뿐이며 업무 행 INSERT/UPDATE/DELETE·수동 DROP·과거 데이터 backfill을 실행하지 않았다. 검토용 `014_handover_deposit.sql`은 중복 실행하지 않았다.

MySQL DDL은 자동 커밋되므로 두 ALTER가 하나의 롤백 가능한 트랜잭션이라는 주장은 하지 않는다. 실제 두 작업은 모두 성공했고 컬럼·제약·재계획을 각각 확인했다. DB 복원이나 컬럼 삭제는 실행하지 않았다.

## 관련 격리 API·회귀 검사

실행은 ec2-user, 빈 HOME·작업 디렉터리, 허용 목록 환경변수·임시 SQLite를 사용했다. 실제 서비스 DB·Firebase·S3·SMTP·PayPal·푸시 자격정보를 주입하지 않았다. 사용자 지시에 따라 변경과 직접 연결된 검사만 실행했으며 전체 저장소 회귀를 다시 실행하지 않았다.

```bash
.venv/bin/python -m pytest \
  tests/test_approval_deposit.py \
  tests/test_handover_v2.py \
  tests/test_pending_reservation_approval.py \
  tests/test_handover_contract.py \
  tests/test_rental_v2_changes.py::test_replacement_preserves_price_and_restarts_only_handover \
  tests/test_external_reservations.py::test_request_approval_qr_handover_return_without_paypal \
  tests/test_external_reservations.py::test_external_customer_cancel_never_creates_refund \
  tests/test_external_reservations.py::test_external_admin_cancel_has_no_fictitious_refund_percentage \
  tests/test_external_reservations.py::test_external_booking_ownership_and_cross_spot_guards \
  tests/test_nadri_flow.py -q -rs
```

실행 08:09:51~08:11:11 UTC, pytest 61.41초. 결과는 **63 passed / 0 failed / 0 errors / 0 skipped / 2 warnings**다.

| 범위 | 통과 |
| --- | ---: |
| 보증금 전용 전체 | 23 |
| 인계 v2 전체 | 12 |
| 대기 예약 승인 전체 | 8 |
| 인계 OpenAPI 예시 | 1 |
| 차량 변경 | 1 |
| EXTERNAL 승인·취소·반납·소유권 관련 선택 사례 | 14 |
| 기존 예약·모의 결제·반납 흐름 | 4 |
| **합계** | **63** |

경고 2건은 기존 Starlette TestClient/httpx 및 anyio BlockingPortal alias 사용 중단 안내다. 결제 사례는 모의 검증이며 실제 결제·환불 성공으로 분류하지 않는다.

### 정책별 결과

| 정책 | 격리 검증 결과 | 실제 서버 확인 범위 |
| --- | --- | --- |
| 일반·현장 승인 95/20 | 저장·응답 95/20, 차감 대여분 75 통과 | 공개 승인 스키마·95/20 예시 확인. 업무 승인은 실행하지 않음 |
| 보증금 재합산 금지 | 고객 `price.finalTotal=95`, 115로 증가하지 않음 | 인계서·공개 명세 반영 확인 |
| 생략/null→0 | 신규 승인 0 저장·응답 통과 | nullable 입력·기본값 0 명세 확인 |
| 총액 초과·잘못된 입력 | 422 및 미승인·행 미생성 통과. 음수·소수·문자열·bool·정수 상한 포함 | 실제 DB CHECK 정의·ENFORCED 확인 |
| 동일 승인 재시도 | 기존 인계 재사용·성공 | 운영 업무 재시도는 제외 |
| 확정 보증금 변경 | 409 `DEPOSIT_AMOUNT_ALREADY_CONFIRMED` | 공개 설명 반영 확인 |
| 총액 변경 | 409 `FINAL_PRICE_ALREADY_CONFIRMED` | 실제 업무 쓰기 제외 |
| 관리자·고객 상세/이력 | 두 금액·총액 유지 통과 | 응답 스키마 depositAmount 확인 |
| 취소·반납·차량 변경·인계 재준비 | 승인 금액 두 값 보존 통과 | 기존 실제 인계 값 보존만 확인 |
| 기존 DB NULL | 조회·같은 승인 재요청 뒤에도 NULL, 응답만 0 통과 | 실제 기존 24행의 NULL 유지 확인 |

**`finalPrice`는 보증금이 포함된 합계다.** 대여 금액 75는 `95 - 20`으로 표시하며 별도 `rentalAmount` 저장 컬럼·응답 필드는 추가하지 않았다. 기존 EXTERNAL 정책의 금액 기록 기능이며 보증금 자동 청구·자동 반환·별도 환불 규칙은 새로 추가하지 않는다.

## 별도 로컬 MySQL DDL·CHECK 검증

08:11:38~08:11:54 UTC 새 폐기용 datadir·Unix socket·`skip_networking=true`의 MySQL 8.4.6을 사용했다. 실제 서비스 MySQL 8.0.45와 버전이 다르므로 동일 버전 검사로 표시하지 않는다. 서비스 `.env`·원격 DB 자격·기존 datadir를 사용하지 않았다.

- 격리 기준 인계를 35컬럼으로 준비하고 정확히 add/check 두 작업만 계획됨을 확인했다.
- 실제 CLI plan → apply → replan → reapply 모두 exit 0, 35→36컬럼·nullable·CHECK ENFORCED·재계획 0을 확인했다.
- 기존 35개 필드와 새 보증금 NULL을 보존했다.
- 총액 95에서 NULL·0·20·95를 허용했고, -1·96은 실제 MySQL **3819**로 거절했다.
- 각 경계값 진단 후 롤백해 원본 값이 동일한지 확인했다. 실제 서비스 DB에 이 시험 UPDATE를 실행하지 않았다.
- 시작·종료 테이블 0개, 테스트 서버 정상 종료(exit 0), socket·PID 정리를 확인했다.
- 최초 진단 하네스가 3819를 IntegrityError로만 잡아 중단됐으나 하네스의 예외 분류만 수정한 뒤 새 격리 서버에서 재검증했다. 제품 코드 수정은 없다.

이는 독립 DDL/경계값 진단이며 **pytest 63개 통과 수에 합산하지 않는다**.

## 재시작·공개 Swagger 확인

DB 적용·보존 검증 후 `sudo systemctl restart nadree-api.service`를 실행했다. 08:21:31 UTC 확인 결과:

| 경로/항목 | 로컬 `127.0.0.1:8008` | 공개 `https://na-dree.com` |
| --- | --- | --- |
| `/health/live` | 200 / ok | 200 / ok |
| `/health/ready` | 200 / ok | 200 / ok |
| `/docs` | 200 | 200 |
| `/openapi.json` | 200 | 200 |
| 경로·메서드·스키마 | 105 / 111 / 131 | 105 / 111 / 131 |
| 승인 `depositAmount` | 정수/null·기본 0·상한 2147483647 | 동일 |
| 95/20 승인 예시 | 있음 | 있음 |
| 고객 기록·인계 응답 보증금 필드 | 있음 | 있음 |

양쪽 OpenAPI 본문 해시도 동일했다. 기존 readiness의 `MFA_FLOW_NOT_IMPLEMENTED` 안내는 유지됐다. 새 프로세스의 startup complete를 확인했고 점검 시점까지 traceback·ERROR/CRITICAL 0건이었다. 기존 ALB 신뢰 프록시 옵션도 유지됐다.

## 미검증과 후속 작업

- 이번 실행 범위의 미해결 실패·건너뜀은 없다. 초기 로컬 진단 하네스 오류는 수정 후 통과했다.
- 전체 저장소 회귀·Firestore/외부 서비스 전체 회귀는 이번에 재실행하지 않았다. 인계서의 로컬 전체 1,074 passed/23 skipped는 코드 작성 당시 기록이며 이번 서버의 63개 결과와 구분한다.
- 실제 DB에서 신규 보증금 승인·취소·반납·차량 변경은 시험하지 않았다. 해당 동작은 승인된 격리 데이터 검증 근거다.
- 양 앱·실기기에서 관리자 승인 입력과 고객 상세 표시, 기존 앱의 생략 요청 호환, 알림·실결제/보증금 정산 연동은 별도 확인 대상이다.
- 관리자 앱은 서버 반영 후 양수 보증금 승인 입력을 사용할 수 있다. 고객 앱은 총액/보증금을 나누어 표시하고 대여 금액을 차감 계산해야 한다. 반납 완료를 실제 보증금 반환 완료로 표시하지 않는다.
- 추가 env·Firebase 배포·S3/IAM 설정은 없다. 기존 NULL을 채우거나 새 테이블을 생성할 후속 작업도 없다.

## 비공개 증빙

- 실제 DB 백업·계획·적용/재계획 로그·전후 비교·서비스 확인: `/home/ec2-user/.nadree-private/approval-deposit-20261202T081450657890Z/`.
- 관련 pytest: `/tmp/nadree-approval-deposit-tests-20261202-wymoh5r9/`의 result·JUnit·로그.
- 로컬 MySQL: `/tmp/nadree-deposit-mysql-20261202-xox8dmfk/`의 summary·CLI 로그.

디렉터리 700·증빙 파일 600이다. DB 비밀번호·토큰·암호화 키·서명 URL·개인정보 원문을 출력하거나 결과 문서에 기록하지 않았다. 인계 원본 데이터는 승인된 비공개 백업에만 보관한다.
