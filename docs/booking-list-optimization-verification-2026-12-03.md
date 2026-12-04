# 고객·관리자 예약 목록 조회 최적화 검증 — 2026-12-03

## 범위와 적용 상태

- 기준 커밋: `ee1985cdd045ad7149b720250a99dd48d7927b46`.
- 최적화 코드는 이 커밋 위의 미커밋 변경이다. 기존 README·신청 차량 연결 문서의 서버 작업 기록은 보존했다.
- 대상: 고객 `GET /api/v1/nadree/rental/ongoing`, 관리자 `POST /nadreego/booking/select`와 이들이 공유하는 고객 완료 목록·로그인 회원 응답·관리자 대시보드의 읽기 경로.
- 사용자 승인 후 **2026-12-03 06:54:48 UTC**에 `nadree-api.service`를 재시작해 최적화 코드를 반영했다. 로컬·공개 헬스와 Swagger/OpenAPI를 확인했으며, 실제 업무 조회의 성능은 별도 미검증이다.
- 서비스 DB·업무 데이터·env·키·Firebase·의존성·DB 스키마 변경은 없다. 실제 예약·승인·렌트 시작·결제·푸시를 실행하지 않았다.

## 변경 내용

| 부분 | 이전 | 변경 |
| --- | --- | --- |
| 고객 페이지 | 전체 이력의 상세 응답을 만든 뒤 정렬·페이지 선택 | 기존 정렬 키로 페이지 대상을 먼저 고르고 선택된 항목만 상세 구성 |
| 고객 결제 | 항목마다 최신 결제 조회 | 페이지 식별자 CTE와 window rank로 일괄 조회; 예약 또는 계약 연결·현재 결제 환경·payment_id 내림차순 유지 |
| 고객 결제 기한 | 항목마다 최초 승인 시각 조회 | 선택된 온라인 예약의 최초 승인 이벤트를 일괄 조회; 누락·NULL의 기존 fallback 유지 |
| 인계 표시 | 같은 예약의 인계를 반복 조회 | 요청 내부에서 활성 인계·명시 포인터·최신 취소 인계·계약 직결 인계를 구분해 일괄 조회; 없는 결과도 재사용 |
| 관리자 실행 가능 여부 | 동일 예약의 상태 판정과 인증·차량·요금·관련 예약 조회 반복 | 이미 검증된 관리자와 요청 내부 인계/모델/배정 입력 재사용 |
| 이미지 | 같은 차량·모델의 서명 URL 반복 생성 | 요청 내부에서 같은 차량/모델·이미지 조합을 재사용 |

고객 결제 선택과 관리자 결제 선택의 기존 우선순위는 서로 다르므로 통일하지 않았다. 관리자 목록은 기존 `paid_at` 유무·생성 시각·결제 ID 순서를 유지한다. 페이지 수·정렬·필터·지점 및 소유권 검사는 유지한다. 고객 목록에 개인 인계 폼을 추가하지 않았다.

캐시는 요청 사이에 공유하지 않는다. 실제 승인·렌트 시작 등 쓰기 API에는 읽기 컨텍스트를 전달하지 않으며, 기존 잠금·최신 데이터 검사·배정 검사를 유지한다. 가용성 계산 결과를 전역 캐시하거나 생략하지 않는다.

## 검증 결과

격리 회귀는 실제 서비스 DB·자격정보를 읽지 않는 `ec2-user` 환경에서 수행했다. HOME/cwd를 비운 임시 경로와 환경변수 허용 목록을 사용하고, SQLite·대역 Redis/FCM/PayPal·합성 고객/차량 데이터를 사용했다. 실제 서비스 재시작 이후의 기본 동작 확인은 아래 별도 항목으로 구분한다.

| 검사 | 결과 | 근거·범위 |
| --- | --- | --- |
| 관련 격리 회귀 | **180 passed / 0 failed / 0 skipped** | 2026-12-03 06:34:24~06:37:18 UTC, pytest 138.49초. 기존 Starlette/httpx·AnyIO deprecation 경고 2개 |
| 변경 전후 전체 응답 | **통과** | 변경 전 `ee1985c` 소스의 HTTP 35개와 OpenAPI 1개의 전체 JSON hash를 변경 후 소스와 비교. S3 만료 서명 쿼리만 정규화; OpenAPI 105경로/111메서드 유지 |
| 읽기 무변경 | **통과** | 테스트 로그인 완료 후 조회 전후 모든 합성 업무 테이블의 내용 hash 불변; 대역 FCM 발송 없음 |
| 페이지별 SQL 상한 | **통과** | 페이지 1건과 50건 비교; 항목 수에 비례하는 결제·인계 조회 재발 방지 |
| 인계 선택·권한·금액 | **통과** | 활성 우선, 명시 포인터, 잘못된 포인터, 취소 최신 fallback, 계약 직결, READY 담당자, 고객/다른 지점/무인증, NULL 보증금과 95/20 금액 |
| MySQL 신규 결제 CTE 실실행 | **통과, 10개 경우** | 새 임시 MySQL 8.4.6·TCP 비활성·비공개 Unix socket·합성 결제 테이블 1개. 0/1/6/50/100건 페이지, 4종 연결 collation과 `utf8mb4_bin` 테이블의 대소문자 구분, 결제 환경 분리. 기존 항목별 함수의 모든 반환 컬럼과 대조 |
| 실제 서비스 전환·기본 동작 | **통과** | 승인된 API 재시작 후 로컬·공개 health/live·health/ready·Swagger·OpenAPI HTTP 200 확인 |
| 실제 업무 조회·앱 화면 | **미검증** | 실제 계정 로그인·업무 목록 조회·앱 화면의 속도는 이번 변경 검증에 사용하지 않음 |

새 테스트는 `tests/test_booking_list_optimization.py`, `tests/test_handover_reads.py`이며 비교 기준은 `tests/fixtures/booking-list-before-optimization.json`에 비밀값 없는 상태/hash만 보관했다. 이전 소스의 캡처 실행에서 최적화 전 SQL 상한 검사 1개를 의도적으로 건너뛴 것은 기준 응답 생성 절차이며, 변경 후 180개 검사에는 건너뜀이 없다.

관련 검사 실행 목록(빈 HOME/cwd·비공개 결과 경로를 설정하는 격리 래퍼에서 실행):

```bash
.venv/bin/python -m pytest \
  tests/test_booking_list_optimization.py tests/test_handover_reads.py \
  tests/test_handover_v2.py tests/test_handover_contract.py \
  tests/test_external_reservations.py tests/test_approval_deposit.py \
  tests/test_customer_images.py tests/test_request_vehicle_link.py \
  tests/test_rental_v2_changes.py tests/test_nadri_flow.py \
  tests/test_payment_deadline_policy.py tests/test_customer_auth_contract.py \
  tests/test_customer_consents.py tests/test_customer_profile_numbers.py \
  tests/test_pending_reservation_approval.py -q -rs
```

최초 MySQL 시도는 sandbox의 Unix socket 생성 제한으로 중단됐다. 이후 검토한 동일 격리 스크립트를 확장 실행해 10개 경우를 완료했다. 임시 MySQL 종료·socket 제거·임시 datadir 제거도 확인했다. 공유 서비스 DB와 기존 datadir은 사용하지 않았다. 서비스 MySQL 8.0.45에서의 실행 계획·실제 데이터 성능은 별도 미검증이다.

## 실제 서버 반영 확인

- 반영 시각: **2026-12-03 06:54:48 UTC**. 기본 동작 확인 시각: **06:55 UTC**.
- 서비스: `nadree-api.service`, 실행 사용자 `ec2-user`, 코드 경로 `/srv/nadree-api`.
- 프로세스: PID `494734` → `766273`. 재시작 후 `ActiveState=active`, `SubState=running`, `Result=success`, `NRestarts=0`.
- 이번 전환에서 추가 코드·DB·env·Firebase 변경은 없다. 아래 확인에는 실제 업무 예약·결제·푸시를 사용하지 않았다.

| 확인 경로 | 로컬 `http://127.0.0.1:8008` | 공개 `https://na-dree.com` | 확인 결과 |
| --- | --- | --- | --- |
| `/health/live` | HTTP 200 | HTTP 200 | 두 응답 모두 `status=ok` |
| `/health/ready` | HTTP 200 | HTTP 200 | 두 응답 모두 `status=ok` |
| `/docs` | HTTP 200 | HTTP 200 | Swagger 제공 정상 |
| `/openapi.json` | HTTP 200 | HTTP 200 | 105경로·111메서드, 고객 ongoing GET·관리자 booking/select POST 존재 |

기본 동작 확인은 격리 성능 결과와 구분한다. 실제 계정의 목록 조회 시간·SQL 횟수·앱 화면 로딩은 아직 확인하지 않았다.

## 변경 전후 성능 — 격리 데이터

- 측정 시각: **2026-12-03 06:49:35~06:50:11 UTC**.
- ASGI TestClient·SQLite, `ssm-user`(UID 1001), 비운 HOME/cwd·허용 목록 환경·더미 AWS 자격으로 로컬 S3 URL 서명만 수행했다. 실제 S3/서비스/FCM/PayPal 요청은 없다. 위 180개 회귀는 `ec2-user` 실행이다.
- 동일한 차량 3대·모델 1개·예약 81개(REQUESTED 60·REJECTED 20·APPROVED 1)에서 페이지 50건을 조회했다.
- 변경 전→후→후→전 순서로 실행했다. 단계별 워밍업 2회 제외 후 API별·버전별 **18회**를 집계했다. 논리 입력과 14개 테이블의 의미 있는 데이터 hash가 모든 단계에서 일치하며, 각 조회 후 9개 업무 테이블의 행 수가 유지됐다.
- 변경 후 5개 소스 파일 hash는 최종 작업 트리와 일치한다. 비교 대상은 새 커밋이 아닌 `ee1985c` 위의 수정된 소스다. 전체 응답 동일성은 위 별도 35개 HTTP 검사에서 확인했다.

| API / 페이지 50건 | 전체 응답 중앙값 | p95 | SQL 횟수 | SQL 누적 중앙값 | 이미지 서명 횟수 | 중앙값 감소 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 고객 ongoing | 158.21 → **32.28ms** | 203.88 → 41.33ms | 248 → **9회** | 13.62 → 0.78ms | 61 → 1회 | **79.60%** |
| 관리자 booking/select | 132.27 → **47.66ms** | 151.29 → 50.74ms | 176 → **26회** | 9.84 → 2.05ms | 50 → 2회 | **63.97%** |

이 성능 시나리오의 배정 계산은 전후 모두 0회다. READY 인계의 실행 가능 판정은 회귀로 검증했지만 READY 항목이 다수인 경우의 CPU 성능은 측정하지 않았다. 실제 MySQL 왕복 지연·대규모 데이터 실행 계획·잠금 경합·동시 부하·앱 화면 속도는 미검증이다. SQLite SQL 시간은 커서 실행 시간이며 결과 처리와 직렬화 시간은 전체 응답시간에 포함된다. 고객 CTE는 `WITH`로 시작하므로 SELECT 문자열 수 대신 전체 `sql_count`를 사용했다.

비공개 실행 근거(디렉터리 700·결과 600, 비밀값·실제 응답 본문 없음):

- 관련 회귀: `/tmp/nadree-booking-list-tests-zhqwd3kg/summary.private.json`.
- 성능 집계: `/tmp/nadree-booking-list-validation-20261203-xqc9zvn1/controlled-20261203T064935Z/comparison.private.json`.
- MySQL SQL 호환: `/tmp/nadree-booking-payments-mysql-20261203-xprjo7nx/summary.private.json`.

## 배포 및 후속 확인

- 이 변경에 DB 마이그레이션·env 수정·Firebase 배포는 필요 없다.
- 승인된 API 서비스 재시작과 로컬·공개 기본 동작 확인은 완료했다. 실제 업무 조회·앱 화면의 속도 확인은 남아 있다.
- 실제 MySQL 데이터량·네트워크·동시 요청을 포함한 운영 지연과 앱 화면의 로딩은 격리 성능 수치만으로 확정하지 않는다.
- 프론트의 기존 요청·응답 필드는 그대로 사용할 수 있다. 앱의 중복 요청 억제·최신 응답 구분·오류 시 로딩 종료는 별도 확인 항목이다.
- 복구 시 이번 소스 변경만 되돌린 뒤 서비스를 재시작한다. DB·Firebase 복구는 필요하지 않으며, 기존 서버 작업 문서는 보존한다.
