# 웹 출시 변경 서버 적용·검증 기록 — 2026-12-01

검증일: 2026-12-01. 시각은 UTC이며 발리는 +08:00이다. **코드·승인된 프록시 설정 적용과 API 재시작을 완료했다. 전체 격리 1,051개와 추가 로컬 MySQL 12개를 통과했고, 남은 조건부 검사 11개는 미검증으로 구분한다. 이미지 403은 사용자의 최소 조회 권한 추가 후 같은 객체의 새 서명 GET 200으로 복구됐다.**

## 코드와 적용 범위

| 항목 | 확인 결과 |
| --- | --- |
| 경로 | `/srv/nadree-api` |
| 적용 전 Git | `main`, `90e137b7412639ef5a74e39120fe2f4dc8c40143`, 작업 트리 깨끗함 |
| 코드 수신 | `git pull --ff-only origin main` 성공, 충돌·reset·stash 삭제 없음 |
| 받은 커밋 | `a03398710c40a63e885c8a162801fb1325007c0f` |
| 기준 | README `web-release-2026-12-01`, `availability-performance` 절 |
| 서비스 | `nadree-api.service`, `ec2-user`, 기존 `.venv`, 포트 8008 |
| 대상 DB | `RIDERLOG_V2_DATA_TEST` |
| 재시작 전 프로세스 | PID `2902741`, 시작 02:31:17 UTC |
| 실행 반영 | `a03398710c40a63e885c8a162801fb1325007c0f`로 API 재시작 완료 |
| 재시작 | 06:51:15 UTC(발리 14:51:15), PID `2902741` → `2986823` |
| 최종 상태 | `active/running`, `Result=success`, 새 프로세스 traceback·ERROR/CRITICAL 0건 |

공개 availability의 요청률·동시성 제한, SELECT 실행 제한과 처리 예산, 당일/과거 일반 예약의 신청 불가 표시, 이미지 진단 명령을 검토했다. 요청 간 재고 캐시나 동일 요청 병합은 이번 변경에 포함되지 않는다. 일반 예약·결제 등의 다른 경로에 공개 검색 제한을 확대하지 않는다.

DB 마이그레이션·Firebase 배포·S3 객체 변경·실제 예약 생성/승인/결제/푸시는 실행하지 않았다. `.env`는 수정하지 않았고 원래 소유권·600 권한과 파일 해시를 확인했다. 부모 명세 두 파일은 이 서버에 없어 새로 작성하지 않았다.

## 격리 전체 회귀

테스트 계정 `ec2-user`, 빈 HOME/작업 디렉터리, 허용 목록 환경변수와 임시 SQLite를 사용한다. 실제 서비스 DB·Firebase·S3·SMTP·PayPal 자격정보를 자동 테스트에 주입하지 않는다.

실제 실행 명령은 아래와 같다(`-rs`는 건너뜀 이유 출력용).

```bash
.venv/bin/python -m pytest tests -q -rs
```

- 테스트 extra의 `fakeredis[lua]`를 위해 `fakeredis 2.41.0`, `lupa 2.8`, `sortedcontainers 2.4.0`만 설치했다. 기존 운영 패키지 변경은 없다.
- 최초 ec2-user 설치는 `.venv` 쓰기 권한이 없어 중단됐다. 소유권을 바꾸지 않고 기존 소유 계정으로 설치했다.
- 첫 전체 실행은 새 패키지의 과도하게 제한된 읽기 권한 때문에 **186 passed / 23 skipped / 865 setup errors**였다. 신규 테스트 패키지의 통상 읽기 권한만 바로잡고 전체 재실행했다. 이 오류를 업무 코드 실패로 분류하지 않는다.
- 최종 전체 실행은 **1,051 passed / 23 skipped / 14 warnings, 실패·오류 0, exit 0**이다. 실행 06:31:12~06:40:26 UTC, pytest 집계 450.71초이며 준비·종료까지 외부 프로세스 554.268초다.
- 신규 public availability 22개·image check 11개·기존 optimization 22개가 포함된다. 요청률/동시성·해제·429/Retry-After, 당일/발리 경계·기존 가격/가용성, 처리 예산·이미지 모의 응답 분류를 검증했다.
- 이 실행의 건너뜀은 **MySQL 12개 / Firestore 에뮬레이터 8개 / S3 simulation 3개**다. 아래에서 MySQL 12개를 별도 보완했다. 남은 11개는 해당 에뮬레이터·시뮬레이터의 별도 실행 설정이 없어 미검증이다. 실제 S3 GET 성공이 시뮬레이터의 업로드·처리 검사 전체를 대신하는 것은 아니다.
- 경고 14건은 기존 TestClient/httpx·anyio 사용 중단 안내와 Google 인증 모의 세션 정리에서 발생했다. 실패로 집계하지 않았다.

### 추가 로컬 MySQL 격리 검사

```bash
.venv/bin/python -m pytest tests -m mysql -q -rs
```

- 06:43:43~06:44:16 UTC: **12 passed / 0 failed / 0 skipped / 1062 deselected / 2 warnings**, pytest 19.02초.
- MySQL 8.4.6 바이너리를 새 `/tmp/nadree-web-mysql-20261201-ass39hy3/`의 datadir·Unix socket에서만 실행했다. `skip_networking=true`이며 기존 서버 설정·원격 DB 자격정보·기존 datadir를 사용하지 않았다.
- 새 테스트 DB `nadree_w02_test_web_release_064343`의 시작·종료 테이블은 모두 0개다. 완료 후 테스트 MySQL은 정상 종료(exit 0)했고 socket·PID 파일도 제거됐다.
- 예약/삭제 경합, 현장 중복 신청·고객 인수 원자성, refresh 단일 소비, 역할 이전 잠금, 하위 코드·이메일 변경 경합, 승인/거절 단일 처리, 중복 소속, close/신청 경합, 예약 이력 FK 보존을 통과했다.
- 실제 서비스 MySQL은 8.0.45이므로 동일 버전 검사라고 표시하지 않는다. 경고 2건은 해당 실행에서 별도로 집계했다.
- 기존 전체 검사에서 건너뛴 MySQL 12개를 보완한 **고유 통과 사례 합계는 1,063개**다. 전체 pytest를 두 번 통과했다고 합산한 수치가 아니다.

### 요구사항별 판정

| 요구사항 | 검증과 판정 |
| --- | --- |
| IP 요청률·IP/전체 동시성 | 격리 Redis/Lua에서 제한·다중 worker·만료 임대·실패 시 해제 통과. 실제 IP별 제한은 아래 HTTP 검증으로 보완 |
| 429·Retry-After | 격리 통과, 실제 서비스/Redis에서 121번째 429·58초 확인 |
| 제한·Redis 장애 시 DB 차단 | 격리에서 DB 접근 0회 단언 통과. 운영 Redis 장애를 유발하지 않았으며 운영 DB 호출 수를 직접 계측한 결과와 구분 |
| 당일/과거 신청 불가 | 격리 발리 경계 통과, 실제 조회 항목도 false/RESERVATION_START_PASSED 확인 |
| 당일 일반 예약 거절 후 업무 행 미생성 | 격리에서 예약·인계·렌트·결제 행 0개 확인. 운영 예약 신청은 실행하지 않음 |
| 기존 현장 당일렌트·가격·예약 원자성 | 전체 격리 및 로컬 MySQL 경합 검사 통과. 운영 인계/렌트/결제 쓰기는 제외 |
| 이미지 진단 비밀값 비노출 | 합성 성공·403/404/만료·네트워크 실패와 SDK/HTTP 로그 검사 통과, 실제 진단도 URL·인증값 없이 기록 |

## 실제 서버 사전 확인

06:14 UTC 로컬·공개 `/health/live`, `/health/ready` 모두 200이다. DB 연결이 정상이며 기존 `MFA_FLOW_NOT_IMPLEMENTED` 안내는 유지된다.

06:29:59 UTC 재확인에서도 로컬·공개 health·ready·`/docs`·`/openapi.json` 모두 200이다. OpenAPI는 105경로·111메서드·131스키마다. 이 시점에는 재시작 전 프로세스이며, availability의 `Retry-After` 헤더 문서가 없어 새 릴리스 반영 완료로 표시하지 않는다.

### 재시작 전 실제 조회

조건은 **2026-12-02~12-03, minCc=maxCc=125, deliveryRequested=false**다. 로그인이나 업무 쓰기 요청 없이 공개 조회만 실행했다.

| 대상 | 시각 UTC | HTTP | 실제 HTTP 시간 | 항목 | SQL 횟수/시간 | 배정 횟수/시간 |
| --- | --- | ---: | ---: | ---: | --- | --- |
| 로컬 | 06:15:55 | 200 | 0.155933초 | 13 | 10 / 86.64ms | 14 / 20.22ms |
| 공개 | 06:15:55 | 200 | 0.173426초 | 13 | 10 / 86.41ms | 14 / 22.32ms |

대응 `availability_search.total_ms`는 로컬 131.17ms, 공개 136.01ms다. 양쪽 전체 응답의 정규화 해시가 동일하고 13개 모두 `canRequest=true`다. 비교에서는 S3 서명 URL의 동적 쿼리만 제거하고 이미지 경로·필드·항목 순서·가격·가용 여부를 유지했다.

SQL 지표는 요청 연결의 커서 기준이며 연결 확인·별도 스키마 반영 조회를 포함한 전체 DB 활동량과 같지 않다. 배정 시간은 함수 전체 시간이며 순수 solver 시간과 다르다. 핸들러 시간에는 응답 직렬화·전송 시간이 포함되지 않는다.

## Redis와 실제 MySQL 실행 제한

Redis는 기존 TLS 연결의 PING이 성공했다. 실제 프로세스와 점검에 사용한 Redis 설정이 동일함을 비밀값 없이 비교했다. Redis 7.2.4, 확인 시점 메모리 18.77MB/최대 9.80GB, eviction·rejected connection 0건이다. EVAL/TIME/INCR/TTL/EXPIRE/ZADD/ZCARD/ZREM/ZREMRANGEBYSCORE의 ACL DRYRUN이 모두 허용됐다. 이후 새 API 실제 요청도 성공했다. 임의 키 삭제·flush·Redis 설정 변경은 없다.

실제 설정은 기본값 그대로다.

| 설정 | 값 |
| --- | ---: |
| IP당 분당 요청 | 120 |
| IP당 동시 검색 | 4 |
| 전체 동시 검색 | 8 |
| SELECT 실행 제한 | 2000ms |
| 조회 처리 예산 | 15초 |

06:19:07 UTC 실제 MySQL 8.0.45에서 **업무 테이블을 읽지 않는 SELECT-only 진단**을 수행했다. 진단 프로세스 안에서만 힌트 100ms와 최대 0.3초 SLEEP을 사용했고 서비스 설정은 바꾸지 않았다. 단순 SLEEP은 약 106ms에 중단됐고, 두 상수 행의 집계 쿼리 실행 제한은 `AVAILABILITY_CHECK_TIMEOUT` / 503으로 매핑됐다. 이후 SELECT 1은 정상이며 세션 `max_execution_time` 값은 전후 동일했다. 이 결과는 격리 MySQL DDL 회귀나 실제 잠금 대기·장애 시 HTTP 전체 시간 보장을 검증한 결과가 아니다.

## 신뢰 프록시 설정

기존 구성은 Nginx 없이 ALB → Uvicorn 직접 연결이다. 공개 요청의 ASGI client가 10.50.* 프록시 주소였고 기본 신뢰 대상은 127.0.0.1뿐이었다. 이 상태로 새 제한을 적용하면 여러 고객이 같은 ALB 주소의 분당 120회·동시 4회 제한을 공유한다.

사용자가 AWS 콘솔에서 다음을 확인하고 설정 변경을 승인했다.

- ALB 보안 그룹: `sg-0150a82f713ebfc75`.
- ALB 서브넷: `10.50.0.0/20`, `10.50.16.0/20`.
- EC2 보안 그룹: `sg-0000d227a0e0becad`, `sg-06b26734de2047eb1`.
- 8008 인바운드 출처는 해당 ALB 보안 그룹.

설치된 Uvicorn 0.52.4의 CIDR 신뢰 지원과 기존 실행 옵션을 확인했다. 준비한 drop-in은 기존 실행 명령을 유지하고 아래 두 옵션만 추가한다.

```text
--proxy-headers
--forwarded-allow-ips=127.0.0.1,10.50.0.0/20,10.50.16.0/20
```

`ec2:DescribeInstances`는 UnauthorizedOperation, `elasticloadbalancing:DescribeLoadBalancers`는 AccessDenied로 거절됐다. 권한을 확대하지 않았다. 서브넷·인바운드와 ALB의 `routing.http.xff_header_processing.mode=append`는 모두 사용자 콘솔 확인을 근거로 한다. `*`나 임의의 넓은 신뢰 범위는 적용하지 않는다.

06:51:15 UTC `/etc/systemd/system/nadree-api.service.d/40-trusted-proxy.conf`에 승인된 옵션을 적용했다. 기존 원본 유닛은 비공개 백업했고 변경하지 않았다. `systemd-analyze verify` exit 0 → daemon-reload → API 재시작 순서로 진행했다. `.env` 변경은 없다. 재현 가능한 설정은 [deployment/nadree-api-trusted-proxy.conf](../deployment/nadree-api-trusted-proxy.conf)에 보관했다. 새 프로세스의 실제 인자와 DB/Redis 환경을 비밀값 없이 대조해 승인한 옵션·대상과 일치함을 확인했다.

### 공개 경로의 IP 귀속·위조 차단

06:52:14.716~14.922 UTC 새 PID `2986823`의 공개 health 요청을 접근 로그와 대조했다. 무 XFF·위조 단일 XFF·위조 체인 3건 모두 200, 각각 해당 프로세스 로그 1건이며 같은 실제 client 해시로 귀속됐다. 승인된 ALB CIDR·loopback·주입한 문서용 IP가 선택되지 않았다. 원문 IP는 결과·비공개 증빙에도 저장하지 않았다.

이는 공개 경로에서 ALB와 실제 요청 클라이언트가 구분되고 해당 위조 헤더로 client를 바꿀 수 없음을 확인한 결과다. 실제 여러 고객 단말·호텔 Wi-Fi·통신사 NAT 조합 전체를 검사한 결과는 아니다. ALB Append 속성 자체는 AWS API 조회 성공이 아니라 사용자 콘솔 확인 근거다.

### 실제 서비스·Redis의 IP별 429 확인

06:53:11~13 UTC 신뢰된 loopback에서 **문서용 IP 두 개를 모사**했다. 공개 인터넷의 두 실제 고객 IP를 사용한 시험과 구분한다. 두 테스트 IP의 기존 rate key가 없는지 읽기 전용으로 확인하고, 첫 요청 직후 해당 테스트 버킷 귀속을 확인했다. 고객 IP의 제한 창을 소진하지 않았다.

- 필수 필드가 없는 `{}` JSON 본문의 순차 요청 120건은 422, **121번째는 429 / RATE_LIMITED / Retry-After: 58**이었다.
- 다른 문서용 IP는 422여서 첫 IP의 제한을 공유하지 않았다.
- 검증 후 두 IP의 active lease는 모두 0이었다. rate key는 삭제하지 않고 기존 60초 만료 정책을 유지했다.
- 잘못된 입력이라도 admission 통과 요청은 FastAPI의 DB 의존성을 해결할 수 있으므로 이 120건을 DB 접근 0회라고 표시하지 않는다. 업무 핸들러의 예약 생성 등은 실행하지 않았다.
- 실제 동시 부하나 운영 Redis 중단은 유발하지 않았다. IP 동시 4/전체 8의 경합·장애 시 DB 미접근은 격리 검사 근거다.

### 초기 제한값 운영 판단

현재 기본값 120회/분·IP 동시 4·전체 동시 8을 유지했다. 정상 사용자·공유 NAT의 트래픽 자료가 없어 임의로 올리지 않았다. 호텔/회사 Wi-Fi·통신사 NAT에서는 여러 사용자가 한 IP 제한을 공유하므로 `rate_limited/ip_concurrency/global_concurrency` 발생과 정상 조회 지연을 관측해 조정해야 한다. 이번 단일 조건·순차 검증으로 정상 최대 처리량이나 동시 부하 한계를 확정하지 않는다. 프론트는 진행 중 동일 요청 공유와 Retry-After 준수, 오래된 응답 무시·로딩 종료를 확인해야 한다.

## 적용 후 실제 조회·헬스

재시작 전과 같은 12/02~12/03·125cc·배송 없음 조건의 전체 정규화 응답이 로컬·공개 모두 동일했다. 가격·가용 여부·순서·이미지 경로를 포함하며 동적인 서명 URL 쿼리만 제외했다. 측정 간 DB 전체를 고정한 부하 실험은 아니다.

| 대상·조건 | UTC | HTTP | HTTP 시간 | 항목/신청 가능 | total_ms | SQL 횟수/시간 | 배정 횟수/시간 |
| --- | --- | ---: | ---: | --- | ---: | --- | --- |
| 로컬 미래, 재시작 후 첫 측정 | 06:52:15~16 | 200 | 0.793510초 | 13/13 | 512.31 | 10/82.88ms | 14/32.10ms |
| 공개 미래 | 06:52:16 | 200 | 0.375305초 | 13/13 | 342.75 | 10/77.33ms | 14/227.53ms |
| 공개 당일 12/01~12/02 | 06:52:16~17 | 200 | 0.163161초 | 13/0 | 138.70 | 10/76.88ms | 14/26.55ms |
| 공개 과거 11/30~12/01 | 06:52:17 | 200 | 0.155446초 | 12/0 | 127.90 | 10/72.28ms | 14/23.37ms |
| 공개 미래 재측정 | 06:54:30 | 200 | 0.173708초 | 13/13 | 126.10 | 10/84.89ms | 14/18.46ms |

당일·과거 항목은 모두 `canRequest=false`, `cannotRequestReason=RESERVATION_START_PASSED`다. 잘못된 cc 범위는 422 / INVALID_INPUT(0.018935초)이었다. 모든 성공 조회의 `sql_count=10`을 확인했다. 초기화·배정 시간과 네트워크 등의 변동이 있어 재시작 직후 한 값만으로 정상 응답시간을 일반화하지 않는다.

06:54:45 UTC 최종 로컬·공개 확인:

| 항목 | 로컬 | 공개 |
| --- | --- | --- |
| `/health/live` | 200 / ok | 200 / ok |
| `/health/ready` | 200 / ok | 200 / ok |
| `/docs` | 200 | 200 |
| `/openapi.json` | 200 | 200 |
| 경로·메서드·스키마 | 105 / 111 / 131 | 105 / 111 / 131 |
| availability 429·Retry-After 헤더 정의 | 있음 | 있음 |

기존 readiness의 MFA 미구현 안내를 유지한다. 새 프로세스 로그에서 traceback·ERROR/CRITICAL은 0건이며, 의도한 `availability_admission outcome=rate_limited retry_after=58` 1건을 확인했다. 최종 `.env` 내용·소유권·600 권한은 적용 전과 동일했다.

## 이미지 실제 검증과 복구

서버의 실제 AWS 자격 공급자는 `iam-role`, 역할은 `aws-elasticbeanstalk-ec2-role`이다. 기존 버킷 `nadree-vehicle-img`와 리전 `ap-northeast-2`는 11/24·11/25 설정 백업과 동일했다.

### 처음 확인한 실패

공식 `.venv/bin/python -m app.image_check --limit 2`는 06:14:00~04 UTC exit 1이었다. Generic Motorcycle 110/125 모델은 동일 기본 이미지를 참조하며 새 서명 GET이 모두 403 / AccessDenied였다. SDK HEAD·GET과 서로 다른 기본 PNG·PCX JPG의 즉시 서명 GET도 실패했다. S3 오류의 안전한 분류 결과 해당 객체의 `s3:GetObject`에 적용되는 identity-based Allow가 없었다. 토큰 만료나 서명 불일치 코드가 아니었다.

06:27:04 UTC 실제 API가 발급한 두 이미지 URL도 즉시 GET으로 재현했다.

| API 모델 | 객체 지문 | HTTP | S3 오류 |
| --- | --- | ---: | --- |
| `GENERIC-SCOOTER-125` | `34eb26c251628063` | 403 | AccessDenied |
| `NRTEST-MODEL-125` | `bef9e4d61b6ff328` | 403 | AccessDenied |

IAM 정책 조회 자체도 AccessDenied라 전체 정책·조건·상위 거부·KMS 설정을 읽었다고 표시하지 않는다. 당시 객체 존재 여부도 403만으로 확정하지 않았다.

### 사용자 권한 적용 후 재검증

사용자가 역할에 인라인 정책 `nadree-web-image-read-2026-12-01`을 추가했다. 대상은 아래 두 경로의 `s3:GetObject`뿐이며 기존 정책·버킷 비공개 설정은 유지했다고 확인했다.

```text
arn:aws:s3:::nadree-vehicle-img/models/*
arn:aws:s3:::nadree-vehicle-img/vehicles/*
```

06:35:38~41 UTC 새 서명으로 재검증했다.

| 같은 객체 | 이전 서명 GET | 적용 후 HEAD | 적용 후 SDK GET | 적용 후 새 서명 GET |
| --- | --- | --- | --- | --- |
| 기본 오토바이 PNG | 403 / AccessDenied | 200 | 206 | 200 / image/png |
| Honda PCX JPG | 403 / AccessDenied | 200 | 206 | 200 / image/jpeg |

206은 bytes=0-15 Range 요청의 정상 응답이다. 공식 image_check도 exit 0 / passed=true, 모델 두 건 모두 200으로 바뀌었다. 키·버킷·리전·객체·서명 코드를 바꾸지 않고 조회 권한 적용 후 성공한 결과다.

06:52:16 UTC 새 프로세스의 실제 API 발급 URL도 즉시 GET했다. 앞서 실패한 `GENERIC-SCOOTER-125`는 **200 / image/png**, `NRTEST-MODEL-125`는 **200 / image/jpeg**였다. 기존/신규 미래 조회의 전체 정규화 응답 일치로 이미지 Key·경로 보존도 확인했다. 06:54:30 UTC 같은 두 객체의 **무서명 GET은 403 / AccessDenied**여서 인증 없는 접근과 구분됐다. 버킷 공개 설정을 바꾸지 않았다.

실제 브라우저·WebView 표시, 만료 후 재조회·CORS, 차량 고유 사진 경로의 실제 객체 GET은 이 결과에 포함하지 않는다. 모델 이미지 두 객체가 성공했다고 모든 객체를 검사했다고 표시하지 않는다.

## 비공개 증빙과 남은 작업

- 공통: `/home/ec2-user/.nadree-private/web-release-20261201T061403141768Z/`.
- 이미지 CLI: `/home/ec2-user/.nadree-private/web-release-image-20261201T061400Z/`.
- S3 전후: `/home/ec2-user/.nadree-private/web-release-s3-direct-20261201T061516Z/`.
- 테스트 설치: `/tmp/nadree-web-release-deps-20261201-05beil47/`.
- 최종 전체 pytest: `/tmp/nadree-web-release-tests-20261201-qdda7emw/`의 result·JUnit·로그.
- 로컬 MySQL: `/tmp/nadree-web-mysql-20261201-ass39hy3/`의 summary·JUnit·초기화/종료 로그.
- 증빙 디렉터리 700, 파일 600. 응답 본문·서명 URL·Authorization·실제 고객 개인정보·비밀키 원문을 기록하지 않았다.

완료: 최신 커밋 수신·의존성 추가·격리 전체/로컬 MySQL 검사·승인된 신뢰 프록시 설정·API 재시작·실제 조회/헬스/OpenAPI·공개 XFF 위조 차단·실제 서비스/Redis의 IP별 429·이미지 권한 복구 및 새 URL GET.

실패 이력은 테스트 의존성 읽기 권한과 S3 이미지 403이며, 각각 수정·사용자 정책 적용 후 재검증 통과했다. 현재 검사 범위의 미해결 실패는 없다.

미검증·후속 작업: Firestore 에뮬레이터 8개/S3 simulation 3개, 실제 브라우저·WebView, 차량 개별 사진 객체, 공유 IP의 정상 트래픽과 동시 부하, 운영 Redis 장애·잠금 대기·HTTP 전체 시간 강제 종료, 실제 고객 단말별 네트워크 경로다. ALB/IAM 정책 전체는 AWS API 직접 조회가 거절돼 콘솔 확인·실제 동작 근거와 구분했다. 운영 예약 생성·승인·결제·푸시는 요청대로 제외했다.
