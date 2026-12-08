# 지점별 대여 현황 홈페이지 — 2026-12-08

기존 API 서버에 함께 제공하는 조회 전용 페이지다. **로컬 구현, 서버 적용 전**이다.

## 화면과 집계

- 접속 경로: `/rental-stats`. 서버 반영 후 `https://na-dree.com/rental-stats`로 접속한다.
- 고정 아이디 `admin`으로 별도 로그인한 뒤 `spot_master_id`를 입력한다. 요청한 비밀번호는 서버의 비공개 설정에 bcrypt 해시로 저장한다. 프론트 소스·문서·Git에는 비밀번호를 넣지 않는다.
- 총 렌트: `MSP_RENTAL_CONTRACT`의 전체 계약 수. 출고 지점 `pickup_spot_master_id` 기준이며 반납 지점에서 다시 세지 않는다. 취소된 계약도 전체 계약 수에 포함한다.
- 총 예약: `MSP_RESERVATION`의 전체 예약 수. 취소·거절·만료·미응답을 포함하며 현장 요청도 예약 행이 생성된 경우 포함한다.
- 완료 렌트: 계약의 `contract_status = RETURNED`인 수. 예약·인계만 완료된 것은 포함하지 않는다.
- 입력 지점 자체와 같은 계약/조직의 모든 하위 지점을 집계하며 비활성 지점의 이력도 포함한다. 문자열 접두어가 비슷한 형제 지점이나 다른 계약/조직은 제외한다.
- 조회 시점의 전체 기간 기준이다. 예약 후 렌트로 이어진 건은 두 항목에 각각 포함되므로 두 총계를 합산하지 않는다. 이력을 저장하지 않는 간편대여는 제외한다.
- 고객 탈퇴 후 고객 연결이 제거된 운영 이력도 집계한다. 고객 개인정보·결제 ID·사진·영상은 응답하지 않는다.
- SQL은 지점/하위 지점 조회 2회와 예약/계약 집계 2회다. 예약/계약 원문을 가져오지 않으며 지점별 반복 조회·차량 조회·상태 변경을 하지 않는다. 서로 다른 MySQL 문자 비교 규칙의 지점 ID 컬럼을 직접 JOIN하지 않는다.

## API 계약

| 메서드·경로 | 입력 | 응답/인증 |
| --- | --- | --- |
| `GET /rental-stats` | 없음 | 로그인 화면 HTML. 집계 정보 미포함 |
| `POST /rental-stats/api/login` | JSON `username`, `password` | HTTP 200 `status: success`와 전용 쿠키 |
| `GET /rental-stats/api/session` | 전용 쿠키 | HTTP 200 `status: success`. 유효하지 않으면 401 |
| `POST /rental-stats/api/logout` | 없음 | 전용 쿠키 제거, HTTP 200 `status: success` |
| `GET /rental-stats/api/summary` | query `spot_master_id` 필수, 1~36자 | 전용 쿠키 필요. 아래 집계 응답 |

로그인 세션은 1시간이며 `HttpOnly`, `SameSite=Strict`, 경로 `/rental-stats`를 사용한다. 운영환경 또는 HTTPS 접속에서는 `Secure`를 적용한다. 기존 JWT 비밀키로부터 전용 서명키를 구분하고 별도 audience를 검사하므로 고객/앱 관리자 토큰과 교환해서 사용할 수 없다. 비밀번호 해시를 바꾸면 기존 통계 세션도 무효가 된다.

통계 로그인은 기존 앱 관리자 계정·FCM·로그인 세션을 생성하거나 폐기하지 않는다. 이 고정 계정은 **입력한 모든 지점의 집계를 읽을 수 있는 운영 조회 계정**이다. 기존 앱 관리자의 소속 지점 권한을 사용하는 API가 아니다. 로그인은 IP당 분당 5회 제한을 사용한다. 모든 응답은 기존 `Cache-Control: no-store` 정책을 따른다. 로그아웃은 브라우저 쿠키를 제거하며 서버에 별도 세션 테이블은 만들지 않는다.

아래는 격리 시험 데이터의 집계 응답 예시다. 지점별 `items`는 해당 지점 자체의 건수이며 하위 지점 소계를 반복해서 넣지 않는다.

```json
{
  "status": "success",
  "spotMasterId": "root",
  "spotName": "root",
  "spotCount": 3,
  "totalRentals": 6,
  "totalReservations": 6,
  "completedRentals": 3,
  "generatedAt": "2026-12-08T06:00:00+00:00",
  "items": [
    {"spotMasterId": "root", "spotName": "root", "unitCode": "CT1-ORG01", "isActive": true, "totalRentals": 2, "totalReservations": 3, "completedRentals": 1},
    {"spotMasterId": "child", "spotName": "child", "unitCode": "CT1-ORG01-SP01", "isActive": true, "totalRentals": 3, "totalReservations": 2, "completedRentals": 1},
    {"spotMasterId": "grandchild", "spotName": "Grandchild", "unitCode": "CT1-ORG01-SP01-SP01", "isActive": false, "totalRentals": 1, "totalReservations": 1, "completedRentals": 1}
  ]
}
```

| HTTP / `errorCode` | 처리 |
| --- | --- |
| 401 `INVALID_CREDENTIALS` | 아이디/비밀번호 확인 |
| 401 `AUTH_REQUIRED` | 로그인 또는 세션 만료 후 재로그인 |
| 404 `SPOT_NOT_FOUND` | 입력한 지점 ID 확인 |
| 422 `INVALID_INPUT` | 입력 길이·형식 확인 |
| 429 `RATE_LIMITED` | 로그인 재시도 제한. 잠시 후 재시도 |
| 503 `STATISTICS_NOT_CONFIGURED` | 비밀번호 해시/기존 JWT 비밀키 설정 확인 |
| 503 `DATABASE_NOT_CONFIGURED` / `DATABASE_UNAVAILABLE` | 기존 DB 설정·연결 확인 |
| 503 `RATE_LIMIT_NOT_CONFIGURED` / `RATE_LIMIT_UNAVAILABLE` | 기존 Redis 설정·연결 확인 |

프론트는 중복 요청을 차단하고 20초 타임아웃·성공/실패 모두에서 로딩을 해제한다. 다른 지점 조회 시작·실패·로그아웃 시 과거 결과를 지운다. 지점명은 HTML로 삽입하지 않고 텍스트로 표시한다. 세션 토큰은 localStorage나 프론트 JS에 저장하지 않는다.

## 서버 적용

DB 테이블·컬럼·마이그레이션과 Firebase/S3 변경은 없다. 새 비공개 설정은 `NADREE_STATS_PASSWORD_HASH` 하나이며 기존 JWT·Redis·DB 설정을 사용한다. 같은 도메인으로 제공하므로 이 페이지를 위한 CORS 주소 추가는 필요 없다.

```bash
cd /srv/nadree-api
git pull --ff-only origin main
sudo -u ec2-user -H bash -lc 'cd /srv/nadree-api && .venv/bin/python -m app.statistics_password'
```

비밀번호 입력과 확인 입력에 요청한 동일한 비밀번호를 입력한다. 화면에는 표시되지 않는다. 도구는 `.env`의 다른 값과 기존 권한을 유지하고 해시만 추가하며, 이미 비어 있지 않은 설정이 있으면 덮어쓰지 않는다. 비밀값을 회신 문서나 로그에 붙이지 않는다.

```bash
sudo systemctl restart nadree-api.service
sudo systemctl status nadree-api.service --no-pager
curl -fsS http://127.0.0.1:8008/rental-stats -o /dev/null
```

포트는 실제 서비스 포트를 사용한다. 로그인 전 집계 API가 401인지 확인한 뒤 브라우저에서 로그인하여 승인된 지점 ID의 건수와 하위 포함 범위를 읽기 전용 SQL 결과와 비교한다. 공개 접속에서 쿠키 Secure/HttpOnly/SameSite와 로그인 제한·세션 만료를 확인한다. 운영 DB에 테스트 예약·대여를 만들지 않는다.

격리 회귀 명령:

```bash
.venv/bin/python -m pytest tests/test_spot_statistics.py -q
```

실제 운영 집계·ALB 경로·공개 HTTPS 로그인은 서버 적용 후 검증 대상이다. 이 문서는 로컬 구현이 운영에 배포됐음을 의미하지 않는다.

## 로컬 검증 결과

- 신규 로그인·집계·비공개 설정 도구 검사 **14 passed**. 깊은/비활성 하위 지점 포함, 형제/타 조직/타 계약 제외, 중복 집계 방지, UID 없는 이력 보존, 빈 지점 0건·없는 지점 404, 인증/만료/서명/audience/비밀번호 변경, HTTPS 쿠키, 로그인 제한과 기존 `.env` 보존을 확인했다.
- 전체 격리 회귀는 최초 **1,146 passed / 26 skipped / 1 failed**였다. 실패는 기존 경로 수 기대값(103)에 신규 통계 4경로가 반영되지 않은 것으로, 기대값 107 및 통계 쿠키 보호 경로를 명시한 뒤 foundation·신규 통계·기존 목록 회귀 **23 passed**, 실패 0을 확인했다. 수정은 기대 계약 검사만이며 기존 전체 통과 1,146개와 해당 재검증을 합쳐 **고유 1,147개 통과**다. 전체 명령을 수정 후 다시 실행한 수치로 표현하지 않는다. 기존 조건부 외부 검사 26개는 미실행이다.
- 기존 **111개 HTTP 메서드와 기존 스키마/인증 정의가 변경되지 않음**을 변경 전 OpenAPI와 대조했다. 신규 통계 4개를 더한 명세는 **109경로 / 115메서드**이며 HTML 화면은 JSON 명세에서 제외한다. 기존 업무 HTTP 응답의 기준 해시는 보존했다.
- API 엑셀에 신규 4개 개별 시트와 통합 구간을 추가하고 기존 개별 시트 내용은 보존했다. 오류 정적 목록은 **634 Problem 호출 / 321코드 / 78개 소스 해시**와 변경된 오류 위치를 대조했다.
- 실제 로컬 Chrome에서 로그인 전 차단, 틀린/요청한 올바른 비밀번호, HttpOnly 쿠키·localStorage 미사용, 격리 데이터 총 렌트6/예약6/완료3, 390px 모바일 화면, 잘못된 지점·네트워크 오류와 로딩 해제, 로그아웃 이후 401을 확인했다. Javascript 예외와 화면 가로 넘침은 없었다.
- 브라우저와 API 검사는 임시 SQLite 데이터로 수행했다. 서비스 DB·실제 예약·결제·FCM·S3·Firebase에 쓰기를 하지 않았으며 실제 운영 수치와 공개 서버 접속 검증은 남아 있다.
