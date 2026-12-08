# 인계·회원 개인정보 정책 서버 적용 결과 — 2026-12-04

## 적용 완료

- 적용 전 `4e78b9cc292d2d0caea4a2c3dd6c7bdff43415a5`, 작업 트리 깨끗함. `git pull --ff-only origin main`으로 **`5fd07df17b452b1dae9f6eb946e531a16a4777f7`** 수신.
- 기준 문서: [정책·서버 적용서](rental-history-privacy-2026-12-04.md). 사용자 요청에 따라 관련 검사와 필수 적용만 수행했다.
- 실제 서비스: `nadree-api.service`, `ec2-user`, `/srv/nadree-api`. 실제 DB: **`RIDERLOG_V2_DATA_TEST`**.
- 기존 백업 없음·별도 백업 제외 정책을 유지했다. 새 백업·env/키 수정·Firebase 배포·테스트 계정 탈퇴·시험 결제/환불/푸시는 실행하지 않았다.

## 마이그레이션

읽기 전용 계획에서 아래 **4개만** 확인하고 `ec2-user`로 적용했다.

1. `MSP_RESERVATION.uid_token` NULL 허용.
2. `MSP_RENTAL_CONTRACT.uid_token` NULL 허용.
3. `MSP_RENTAL_HANDOVER.uid_token` NULL 허용.
4. `MSP_RENTAL_USER.account_deleted_at` nullable DATETIME 추가.

명령: `.venv/bin/python -m app.migrate --apply --confirm-database RIDERLOG_V2_DATA_TEST`. 문서의 짧은 예시와 달리 CLI가 요구하는 DB명 확인 옵션을 포함했다. 적용 후 읽기 전용 재계획 **0개**, UID 세 컬럼 nullable 확인, 새 탈퇴 시각의 비NULL 행 **0건**이다. 기존 탈퇴 여부나 개인정보 출처를 추정해 데이터를 바꾸지 않았다.

| 테이블 | 보존된 기존 행 | 최종 컬럼 |
| --- | ---: | ---: |
| 회원 | 42 | 16 |
| 예약 | 98 | 24 |
| 렌트 계약 | 37 | 16 |
| 인계 | 30 | 36 |

기존 컬럼의 전체 행을 메모리에서 지문으로 비교해 **전후 동일**함을 확인했다. 새 컬럼의 NULL도 별도로 확인했다. 개인정보 원문·암호문·토큰을 비교 파일이나 결과서에 저장하지 않았다. 위 데이터 검증과 스키마 변경을 개인정보 일괄 삭제로 해석하면 안 된다.

## 필수 검사

- **관련 격리 검사 117 passed / 실패 0 / 건너뜀 0**. 지정 9파일만 `ec2-user`로 실행했다. 빈 HOME/cwd·환경변수 허용 목록·서비스 설정/자격정보 및 외부 접속 차단·임시 SQLite/대역 저장소를 사용했다.
- 대상: `test_handover_v2`, `test_handover_privacy`, `test_handover_retention`, `test_customer_privacy`, `test_customer_chat_erasure`, `test_payment_privacy`, `test_nadri_auth`, `test_customer_consents`, `test_schema`.
- 별도 격리 **MySQL 8.4.6**에서 동일 DDL 4개 적용과 기존 합성 데이터·프로필·UID 타입/문자 비교·FK/인덱스 보존을 확인했다. NULL 저장 3개와 고아 FK 거절 3개를 확인했고 임시 서버를 종료했다. 공유 DB에서 삭제 시험은 하지 않았다.
- 근거: `/tmp/nadree-privacy-isolated-20261204-xppanh6l/result.json`, `/tmp/nadree-privacy-ddl-mysql-20261204-gpprlywa/summary.private.json`.

## API·배치 복구

마이그레이션 중 account-deletions·handover-retention·chat-retention·chat-sync·lifecycle·maintenance 타이머를 일시 중지했다. 종료가 지연된 chat-sync와 API를 정상 중지한 뒤 DB 변경을 적용했다. **07:29:55 UTC** API를 기동했고 PID는 **1810782 → 1910888**, `active/running/enabled`다. **07:29:56 UTC** 기존 타이머 6개를 모두 `active/enabled`로 복구했다. 기존 일정과 실행 명령을 바꾸거나 새 타이머를 만들지 않았다. 변경된 service 파일의 설명 문구 재설치는 기능 적용에 필요하지 않아 생략했다.

로컬 `127.0.0.1:8008`·공개 `https://na-dree.com`에서 `/health/live`, `/health/ready`, `/docs`, `/openapi.json` **모두 HTTP 200**을 확인했다. 명세는 **105경로/111메서드**, 새 `personalDataStatus` 계약이 반영됐다.

## 미검증·남은 확인

- 실제 고객 탈퇴·같은 UID 재가입·Firebase Auth/채팅/S3 삭제·실제 PayPal 식별자 정리는 운영 데이터로 시험하지 않았다. 해당 동작은 격리 검사 결과다.
- 기존 자동 배치는 새 코드로 다음 주기에 실행한다. 실제 외부 삭제 실패/재시도와 정시 자동 실행 결과는 이후 로그 확인 대상이다.
- 앱 화면의 만료/탈퇴 상태 표시와 실제 테스트 계정의 전체 연동은 별도다. 기존 요청 경로는 유지하고 프론트는 `personalDataStatus`·`personalDataExpiresAt`에 따라 만료 개인정보와 URL을 표시하지 않아야 한다.
- 전체 회귀와 추가 HTTP S3 검사·동시 부하 시험은 빠른 필수 적용 요청에 따라 늘리지 않았다.
