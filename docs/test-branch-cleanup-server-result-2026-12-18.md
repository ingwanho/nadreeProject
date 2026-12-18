# 2026-12-18 테스트 지점 정리·고객 검색 제외 결과

## 승인 범위와 현재 상태

사용자는 다음 **3개 지점만** 선택한 뒤, 연결된 테스트 계정·차량·예약·렌트·결제 이력도 남기지 않고 삭제하도록 승인했다. `mailtest` 조직은 데이터 삭제 대상에서 제외하고 고객 렌트 가능 검색에서만 숨기도록 확정했다.

| 삭제 지점 | spot_master_id |
| --- | --- |
| Nadree 테스트 최상위 조직 | `00000000-0000-4000-8000-000000000101` |
| Nadree 테스트 2호점 | `7da0fa0c-af0e-4785-9068-3616f6383828` |
| iOS Test | `cfdfb6ba-d50c-4b66-b7e1-28ff430d9095` |

**실제 적용 완료:** 위 3개 지점의 SQL·해당 채팅·전용 관리자 Firebase Auth·인계 S3 자료 정리, miner 조직 검색 제외, API 재시작.

**추가 차량 사진 확인 완료:** 사용자가 향후 차량 사진 정리용 `vehicles/*` 최소 정책을 콘솔에 추가했다. 실제 S3 버전 목록 조회가 성공했고, 지정 4개 키는 객체 버전·삭제 마커가 모두 없어 잔여 0건임을 확인했다. 이 4개 키에서 실제 파일을 삭제한 것은 아니며, 차량 사진 삭제 API 권한의 실제 삭제 동작은 대상 부재로 미검증이다.

시작 커밋은 `ea1ca9b`이며 작업 시작 당시 미커밋 변경은 없었다. 이번 요청에는 Git 업데이트가 없어 pull하지 않았고, 필요한 소스만 수정했다. MySQL 스키마·서버 env·암호화 키·Firebase Functions/Rules/인덱스 변경은 없다.

## 실제 데이터 정리

대상 DB는 서비스 계정 `ec2-user`로 **RIDERLOG_V2_DATA_TEST**임을 확인했다. 관리자 타 지점 권한·타 서비스 역할/세션, 차량의 타 지점 현재/과거 소속, 다른 지점 예약·인계·반납, 같은 계약의 외부 지점 참조는 모두 0건이었다. 실제 FK 32규칙과 FK로 선언되지 않은 관리자 감사 필드 23개 테이블도 조사했다. 관리자 감사 필드·예약 JSON의 관련 256행은 모두 지정 삭제 계획 안에 있었다.

| 대상 | 실제 결과 |
| --- | --- |
| SQL 정리 | 03:20:01 UTC 커밋, **32테이블·1,246행** 삭제. 지정 키 잔여 0 |
| 지점·관리자·차량 | 지점 3개·관리자 4명·차량 20대, 연결 센서 2개·QR 13개·QR 이력 16개 포함 |
| 예약·렌트·인계 | 예약 80건·렌트 26건·인계 26건과 관련 이력 정리 |
| 결제·관련 기록 | 저장 결제 13건·웹훅 기록 7건, 지점 알림함 등 관련 행 정리 |
| 보존 검사 | 같은 트랜잭션에서 비대상 행의 지문 동일. 고객 **44명**, 공용 모델 **119개**, 글로벌 BASE **5행** 지문·건수 보존 |
| Firestore | `bail-472405` / `(default)`. 대상 지점 채팅방 82개와 메시지·읽음·예약 연결·문의키·푸시 작업·차단 원본·전용 관리자 세션을 선별 정리, 범위 재조회 잔여 0 |
| 관리자 Auth | 전용 `nadree-admin-…` 계정 3개 삭제, 나머지 대상 1개는 기존 부재. 고객 Firebase Auth 삭제 0 |
| 인계 S3 자료 | 인계 26건의 정확한 임시/확정 52개 prefix에서 **85개 버전·61,732,772바이트**를 원문 백업 후 삭제. 객체 버전·삭제 마커 잔여 0, 03:21:45 UTC 확인 |

실제 결제 취소·환불·시험 푸시·메일은 호출하지 않았다. 외부 PayPal의 거래 기록을 변경하지 않고, 승인된 테스트 DB의 관련 행을 삭제했다. 다른 지점·공유 고객·공용 모델 사진은 삭제 대상에 넣지 않았다.

재생성을 막기 위해 기존 작업의 advisory lock 9개를 확보하고 대상 master/admin 행을 잠갔다. SQL 삭제 전에 대상 채팅 매장을 비활성화하고 전용 관리자 세션을 회수했다. SQL 커밋 후 해당 Firestore 문서·하위 컬렉션과 인계 S3 자료를 정리한 뒤 작업 잠금을 해제했다. 기존 타이머·cron 설정은 변경하지 않았다. FK 검사 해제·DDL·상태를 가짜 반납/결제로 바꾸는 처리는 사용하지 않았다.

## miner 조직의 검색 제외

정확한 최상위 master ID `168c53cb-7d42-47ea-b5c4-33e5dd01753b`를 기준으로, 같은 `contract_id`·`org_id`이고 UNIT_CODE가 본인 또는 `상위코드-`로 이어지는 지점을 제외한다. 현재 `mailtest` 최상위와 하위 7개, **총 8개 지점**이 해당한다. 앞으로 만드는 하위 지점에도 같은 조건이 적용된다.

`app/availability_visibility.py`의 예외 조건을 공개 `POST /api/v1/nadree/rental/availability`의 최초 지점 SELECT에만 추가했다. 이메일·이름의 test 문자열·최하위 spot_id로 판정하지 않는다. 다른 계약/조직의 유사 코드·동명 지점은 검색 대상에 유지한다. 관리자 조직 조회·기존 예약 이력·직접 지점 지정 견적·현장 기능은 그대로 사용할 수 있다.

요청·응답 JSON 필드와 가격·가용성 계산은 유지했다. 별도 SQL 호출을 추가하지 않으며, 삭제된 시드를 현재 테스트 재고로 안내하던 Swagger 설명을 현재 조회 결과에서 식별자를 선택하도록 일반화했다.

## 검증 결과

### 격리 검증 — 통과

서비스 .env·실제 DB URL·Firebase/AWS 자격정보를 제외한 빈 작업 폴더·빈 HOME·임시 SQLite에서 관련 검사만 실행했다.

| 검사 파일 | 결과 |
| --- | ---: |
| `tests/test_availability_visibility.py` | 12 passed |
| `tests/test_availability_optimization.py` | 22 passed |
| `tests/test_public_availability.py` | 22 passed |
| `tests/test_foundation.py` | 7 passed |
| 합계 | **63 passed, failed/skipped 0** |

현재·신규 하위 제외, 코드 경계·다른 계약/조직·동명 일반 지점 보존, 정상 응답/가격과 **SQL 10회** 유지, 명시 지점 업무 견적 유지, 기존 IP/Redis 보호를 확인했다. 경고 2건은 기존 Starlette/httpx·AnyIO 의존성 안내다. 최초 sandbox 실행은 SQL 진입 전 TestClient 이벤트 루프에서 대기해 종료했고, 동일한 격리 런너를 제한 밖에서 실행해 위 결과를 얻었다.

별도 SQL 삭제 도구의 합성 SQLite 안전 검사 **8개**도 통과했다. 정확한 키·FK 순서·호출자 rollback·비대상 보존, 신규 범위/참조 및 금액 변경 차단, updated_at만 변경된 최신 백업을 확인했다. 이 수치는 앞의 격리 API 회귀 63개와 구분한다.

### 실제 API 검증 — 통과

API는 `ec2-user` / `/srv/nadree-api` / `nadree-api.service`임을 확인하고 03:16:50 UTC에 1회 재시작했다. 로컬·공개 `/health/live`, `/health/ready`, `/docs`, `/openapi.json`은 모두 HTTP200이었다.

같은 미래 날짜·50~500cc·배송 없음 조건으로 읽기 전용 조회를 비교했다. S3 서명 쿼리만 정규화하고 JSON을 비교했다.

| 조회 | 변경 전 | 변경 후 | 결과 |
| --- | --- | --- | --- |
| 로컬 | 70항목 / 1,058.09ms | 61항목 / 514.57ms | 삭제/숨김 대상 0, 나머지 61항목 JSON 동일 |
| 공개 | 70항목 / 1,436.19ms | 61항목 / 539.24ms | 삭제/숨김 대상 0, 나머지 61항목 JSON 동일 |

대상 9개 검색 항목만 제거됐고 나머지 가격·가용 여부는 동일했다. 단일 요청 관측값이며 반복 부하 측정은 별도다. 실제 예약 생성·승인·결제는 검증을 위해 실행하지 않았다.

03:33:52 UTC 독립 최종 읽기 전용 검사도 **통과**했다. 32테이블의 지정 키와 추가 범위 참조는 0건, 모든 비대상 행 지문 및 고객/모델/BASE 지문은 삭제 직전 백업과 같았다. 총 master 행은 46→43개이며 miner 조직 8개 지점·활성 7개·차량 16대와 나머지 35개 지점이 남았다. 실제 SQL에서 검색 예외 조건이 제외하는 master 집합도 miner의 정확한 8개와 일치했다.

Firestore 대상 방·매장·관리자 세션·차단 pair·푸시 이벤트는 모두 0건이고, 전용 관리자 Auth 4개 UID의 부재를 다시 확인했다. 고객 Auth 조회/수정은 하지 않았다. API는 PID 4112794 / active / enabled / Result=success였으며 로컬·공개 헬스·문서·명세가 다시 모두 HTTP200, OpenAPI **110경로/116메서드**였다. 개인정보·채팅 정리·채팅 동기화·인계 보관·정비·lifecycle의 활성 타이머 6개는 enabled/active다. legacy receipts는 disabled/inactive, payment maintenance 유닛은 미설치 상태이며 이번 작업에서 활성화하거나 설치하지 않았다.

가장 최근 실제 `availability_search` 관측은 `outcome=success`, `total_ms=349.47`, **sql_count=10**, `sql_ms=106.67`, `assignment_count=61`, `assignment_ms=128.06`, `items=61`이었다. 요청 내용·IP·인증값·서명 URL은 결과 문서에 복사하지 않았다.

## 차량 사진 확인과 IAM 정책

삭제 차량 20대 중 사진 키가 있었던 차량은 11대다. `vehicles/*` 4개와 외부 HTTPS 주소 7개이며, 다른 차량·공용 모델이 같은 키를 참조하는 경우는 없었다. 외부 주소 7개는 현재 S3 버킷 주소가 아니므로 외부 서버에 요청하지 않고 DB 연결만 제거했다.

최초 `vehicles/*` 키 4개는 EC2 역할의 HEAD에서 모두 HTTP403이었다. 당시에는 객체 존재 여부를 확정하지 않았다. 정책 추가 후 정확한 키 일치 조건으로 현재·과거 버전과 삭제 마커를 조회해 **4개 모두 부재**를 확인했다. 접두어만 같은 다른 객체는 수집하지 않았고, 다른 차량/공용 모델의 재참조도 0건이었다. 빈 원문 백업 manifest와 최종 재조회 근거를 남겼으며, 실제 차량 사진 삭제 건수는 0이다.

사용자 후속 지시에 따라 향후 차량 사진 정리를 위한 `deployment/s3-vehicle-image-cleanup-policy.json`을 추가했다. 실제 버킷을 반영한 정책은 `vehicles/*`의 `GetObject`, `GetObjectVersion`, `DeleteObject`, `DeleteObjectVersion` 및 같은 prefix의 `ListBucketVersions`만 허용한다. `models/*`·다른 폴더·버킷 공개 설정은 대상이 아니다. 이 파일은 AWS 권한 정의이며 자동 삭제 배치를 새로 설치하는 변경은 아니다.

실제 사용 자격은 AWS 계정 `476249346677`의 `aws-elasticbeanstalk-ec2-role`이었다. 서버의 `iam:GetRolePolicy`가 HTTP403/`AccessDenied`여서 서버에서는 **IAM 변경 0건**이고 `iam:PutRolePolicy`도 시도하지 않았다. 이후 사용자가 콘솔에서 아래 인라인 정책 추가를 완료했다고 알려줬고, 실제 EC2 자격의 S3 버전 목록 조회 성공으로 작업을 재개했다. 콘솔 적용 사실·서버의 IAM 메타데이터 조회·실제 S3 작업 성공을 구분한다.

- 역할: `aws-elasticbeanstalk-ec2-role`
- 정책 이름: `NadreeVehicleImageCleanup20261218-5f5ea5414c`
- 실제 버킷 반영 JSON: `/srv/nadree-api/build/private-backups/test-branch-cleanup-20261218-ptwp3cl0/vehicle-image-cleanup-policy-resolved.private.json`
- 실제 작업: 지정 4개 키의 모든 버전·마커 조회 성공, 모두 0건. 빈 백업 manifest 확정과 잔여 재조회까지 진행했으며 다른 키는 삭제하지 않았다.

**차단된 필수 적용 항목은 없다.** 실제 차량 사진 DeleteObject/DeleteObjectVersion 동작은 대상 부재로 미검증이고, 앱 화면의 캐시 갱신·실기기 화면은 별도다. 이 정책은 향후 차량 사진 정리에 필요한 AWS 권한이며 자동 삭제 기준·배치를 새로 설치한 것은 아니다. 앞의 인계 자료 85개 버전 삭제 성공은 해당 차량 사진 4개 키의 삭제 동작 검증으로 합산하지 않는다.

## 비공개 근거·복구 자료

- SQL·Firestore·정확한 키 계획·최신 쓰기 직전 백업·적용 결과: `/srv/nadree-api/build/private-backups/test-branch-cleanup-20261218-ptwp3cl0/`
- 인계 S3 원문·버전 manifest·삭제 결과: `/srv/nadree-api/build/private-backups/test-branch-media-20261218-pryckk3_/`
- 차량 사진 4개 키의 버전 부재 확인·빈 백업·잔여 결과: `/srv/nadree-api/build/private-backups/test-vehicle-images-20261218-r5v69hpc/`
- 격리 검사: `/tmp/nadree-availability-visibility-20261218-qtff_j_9/result.json`
- 실제 조회 전후: `/tmp/nadree-test-visibility-http-20261218-_l107bfv/`

백업 디렉터리는 700, 파일은 600으로 보관했다. SQL은 날짜·금액·바이트의 타입과 생성 컬럼·실제 DDL을, Firestore는 native 문서 형태를, S3는 원본 버전별 파일·크기·SHA256을 보관했다. 복구가 필요하면 이 정확한 범위의 연결 순서·새 데이터 충돌을 검토한 뒤 복원해야 한다. 공용 고객·모델·다른 지점 전체를 일괄 복원하는 자료로 사용하지 않는다. 비밀번호·토큰·개인정보·서명 URL·실제 객체 키는 이 문서에 기록하지 않았다.
