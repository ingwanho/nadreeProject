# 나드리 신규 채팅 연동 계약

## 2026-12-14 고객·매장별 차단·해제

사용자 승인으로 구현하고 **2026-12-14 07:42 UTC 서버·Firebase 배포와 기존 방 이관·보존 대조를 완료했다. 실제 앱의 Auth+App Check 종단·실기기 검증은 별도다.** 정본은 이 저장소의 `chat/firebase.json`에 지정한 Python `functions`/`nadree-chat` 코드베이스다. 승인된 배포 계정으로 실제 대상 `bail-472405` / Firestore `(default)` / `asia-southeast2` / `python312`를 확인했다. 함수 이름만으로 판단하지 않고 배포된 소스 아카이브와 저장소 파일을 대조했다. 아래 [실제 서버 적용·검증](#2026-12-14-실제-서버-적용검증)이 이전 로컬 구현 단계의 미배포 설명보다 우선한다. Node.js 프리뷰를 배포하거나 별도 코드베이스를 생성하지 않았다.

| callable | 호출자 | data |
| --- | --- | --- |
| `blockChatShop` | 현재 채팅 세션의 본인 고객 | `roomId`, `blocked` |
| `blockChatCustomer` | 방과 동일한 지점의 활성 대표관리자 | `roomId`, `blocked` |

고객·관리자 앱의 호출 예시·화면 상태·남은 실기기 확인은 [앱 전달 문서](../docs/frontend-chat-block-handoff-2026-12-14.md)를 따른다. 서버 적용 근거는 아래 실제 서버 결과가 정본이다.

기존 FCM/Auth 프로젝트·`asia-southeast2`·Firebase Auth·App Check를 사용한다. `blocked`는 JSON bool만 받으며, 고객/지점/예약/직원 ID나 사유를 요청에서 받지 않는다. 방 ID는 UUID, 소문자 64자리 hex, `inquiry_`+영숫자20자리 또는 소문자 hex64자리다. 현재 세션과 활성 계정·직접 소속·대표 답장 권한을 같은 Firestore 트랜잭션에서 검증한다. 일반관리자는 열람·읽음·앱 이메일 신고를 유지하며 매장 차단은 할 수 없다.

응답과 방 문서는 `customerBlocked`, `shopBlocked`, `blocked`, `status`, `accessRevision`을 일치시킨다. 응답에는 `roomId`, `shopId`도 있다. `blocked`는 고객·매장·기존 미분류/운영 차단의 합이고, `status`는 차단 외의 예약 종료·문의 만료·삭제 제한까지 고려한다. 자신의 차단만 해제하며 다른 쪽 차단이나 종료를 풀지 않는다. 같은 목표 상태는 반전하지 않고 현재 버전을 반환한다. 버전은 방마다 1부터 시작하고 소유자별 설정이나 전송 가능 상태가 바뀔 때만 증가하며 메시지·읽음으로 증가시키지 않는다.

서버 전용 원본은 `customerChatBlocks/{customerUid}/shops/{shopId}`, `shopChatBlocks/{shopId}/customers/{customerUid}`다. `chatBlockPairs/{SHA256(customerUid+개행+shopId)}`에 최신 변경 버전·차단 세대·후속 반영 위치를, 그 하위 `changes/{revision}`에 재처리 신호를 저장한다. 클라이언트 직접 읽기/쓰기는 기존 Rules의 기본 거절을 유지한다. 조회는 기존 shopId/customerUid 인덱스를 재사용한다.

원본과 요청한 방을 한 트랜잭션으로 갱신한다. `applyChatBlockChange`는 같은 쌍의 다른 방을 100개씩 최신 원본 기준으로 반영하고 `retryChatBlockChanges`가 매분 누락을 재시도한다. 구버전 작업과 중복 트리거는 최신 설정을 덮어쓰거나 방 버전을 불필요하게 올리지 않는다. 새 문의·기존 문의 재사용·예약 전환·예약 동기화도 같은 원본을 읽는다. `baseOpen`, `otherBlocked`는 기존 종료와 미분류 차단을 보존하는 내부 근거이며 해제 시 현재 status만으로 방을 열지 않는다.

전송 직전 같은 트랜잭션에서 양측 원본을 확인한다. 차단 후 새 메시지·카운터·채팅 푸시 이벤트를 만들지 않는다. 이미 저장된 동일 메시지 ID/내용의 응답은 기존 멱등성을 유지한다. `lastMessageAt`, 읽음 위치, 문의 만료, 원래 보관기간은 차단으로 갱신하지 않는다. 이전 메시지 열람·읽음은 원래 권한 범위에서 유지한다.

채팅 푸시는 알림함 저장 전과 외부 발송 직전에 다시 확인한다. 차단 세대가 바뀐 이전 대기 이벤트는 영구 억제하며 해제 후 재발송하지 않는다. 필수 예약·결제·인계·반납 알림은 이 채팅 전용 검사와 분리한다. 이미 FCM에 인계한 요청은 회수할 수 없으며 발송 이후 단말 도착 시점까지 보장하는 계약이 아니다.

유효한 차단은 개별 방의 90일 삭제와 분리해 유지한다. 양측 차단과 운영 제한이 모두 해제되고 남은 방도 없으면 원본·후속 작업을 함께 정리한다. 고객 탈퇴 시 채팅 세션을 먼저 회수하고 두 방향 원본과 작업을 지운다. 대표관리자의 지점 삭제는 해당 지점의 관계를 지우며, 일반 직원 탈퇴·대표 교체로 매장 소유 차단을 지우지 않는다. 차단 중 재가입을 연결하는 별도 개인 식별키는 만들지 않는다.

구버전의 새 필드 누락은 앱에서 버전0으로 읽되 서버 이관 전부터 해제 권한으로 해석하지 않는다. `python -m app.chat_policy_migrate`는 읽기 전용 계획이고 `--apply`에서 보수적으로 초기화·동기화한다. 출처 불명 차단은 고객/매장 소유로 추정하지 않고 보존하며 같은 쌍의 새 방에도 반영한다. 일부 필드만 있거나 타입이 틀리면 `failed-precondition / CHAT_DATA_INVALID`로 차단하고 운영 확인 대상으로 남긴다. 삭제 표시·기존 본문·순서·읽음·마지막 메시지 시각은 보존한다.

인증 없음/만료는 `unauthenticated`, 잘못된 입력은 `invalid-argument`, 역할/대화 권한 없음은 기존 `permission-denied`, 없는/삭제/만료된 대상은 `not-found`, 전송 제한은 `failed-precondition / CHAT_READ_ONLY`다. 트랜잭션 경합·일시 장애는 `unavailable / CHAT_RETRY_REQUIRED`이며 앱은 최신 방 상태 확인 후 수동 재시도한다. 응답 유실 후 자동 메시지 전송은 하지 않는다.

신고는 앱이 `support_fms@star-pickers.com`의 메일 초안을 열고 사용자가 직접 전송한다. 고객 제목은 `Nadree chat report`, 관리자 제목은 `NadreeGo chat report`다. 서버 신고 API·사유 저장·자동 제재는 추가하지 않는다. 메시지 본문·사진·개인 문서·토큰을 자동 첨부하지 않는다.

이 절은 아래 초기 구축 당시의 차단 필드·구버전 방 미지원 설명보다 우선한다. MySQL 테이블/컬럼, 새 비밀키, 차량 위치 Firebase 변경은 없다.

구현 단계의 기존 로컬 기록은 전체 Python **1,235 passed / 30 skipped**, 별도 demo Firestore 에뮬레이터 **9 passed**, Rules **25 passed**다. 차단 소유권·동시 요청·다른 방 반영·문의 승격·구버전 보존·전송/푸시 억제·탈퇴 정리를 확인했다. 이 수치는 이번 서버 작업에서 전체 검사를 재실행한 결과가 아니다. 이번에는 변경과 연결된 검사만 실행했으며 그 결과와 실제 배포·데이터 이관·미검증 항목을 아래에 구분한다.

### 적용 순서

1. 서버에서 최신 코드를 받고 API를 재시작해 채팅 푸시의 원본/세대 검사와 새 예약 동기화를 먼저 적용한다. 기존 채팅 세션·FCM 프로젝트/리전·App Check 설정을 보존한다.
2. 배포 계정에서 실제 함수 목록·Python 런타임·`nadree-chat` 원본을 확인한 뒤 기존 `ensureInquiryChat`, `ensureBookingChat`, `sendChatMessage`, `markChatRead`, `getChatUnreadSummary`, `expireInactiveInquiries`를 먼저 선택 배포한다. 이 단계에는 새 차단 callable을 공개하지 않는다.
3. `/srv/nadree-api`에서 서비스 계정으로 `.venv/bin/python -m app.chat_policy_migrate` 계획을 확인하고, 승인된 대상에 `--apply`를 실행한다. 이관은 본문을 바꾸지 않으며 미분류 차단을 보존하고 모든 관련 방의 후속 반영까지 처리한다. `invalid`가 있으면 출처를 확인해 해결한 뒤 재실행한다.
4. `chat` 디렉터리에서 `firebase deploy --project bail-472405 --only functions:nadree-chat`로 새 두 callable·문서 작업자·매분 복구 스케줄을 포함한 정식 코드베이스를 배포한다. 기존 함수 삭제·별도 코드베이스 생성·자격증명 교체를 하지 않는다. 기존 `dispatchChatPushEvent`의 서비스 신원·재시도 정책도 배포 후 대조한다.
5. 승인된 고객/대표/일반관리자와 같은 지점의 문의·예약방에서 양쪽 차단, 반대편 차단 유지, 다른 방/새 예약, 대표 교체, 전송 경쟁, 역순 후속 처리, 응답 유실, 대기 푸시 취소, 탈퇴 정리를 검증한다. 메일 작성기·실제 App Check/실기기는 앱과 공동 확인한다.

이관 전 Firestore 원본의 비공개 백업과 적용 대상·실제 프로젝트를 배포 계정으로 확인한다. 실패 시 신규 차단 callable 사용을 중지하고 상태를 조사하며 차단 이후에 만든 원본을 구버전으로 덮어쓰지 않는다. 구버전 전송/동기화 코드는 차단 원본을 검사하지 않으므로 단순 코드 롤백으로 차단 보장을 유지할 수 없다. 원본·후속 작업·메시지를 임의 일괄 삭제하지 않는다.

### 2026-12-14 실제 서버 적용·검증

적용 커밋은 `b19d43664da95ab02f69a62a73197b37384dd894`다. 시작 커밋 `7f8a5c9`에서 작업 트리가 깨끗한 것을 확인하고 `git pull --ff-only origin main`으로 갱신했다. 기존 관리자 연결 이력·임시 비밀번호 변경은 시작 커밋에 포함돼 보존됐고, 이전 문서 stash도 유지했다. MySQL 마이그레이션·서버 env·키·Auth 사용자·Rules·인덱스 변경은 실행하지 않았다. 최종 원격 대조 시각은 07:42:07 UTC다.

| 구분 | 실행·확인한 결과 |
| --- | --- |
| 실제 API 전환 | 07:20:54 UTC `nadree-api.service` 재시작. `ec2-user`, `/srv/nadree-api`, PID 299084 확인. `.env` 소유자 `ec2-user`·600 유지 |
| 배포 전 실제 원본 | 전 리전 함수 목록에서 기존 7개 모두 Jakarta/Python 3.12/`nadree-chat` 확인. 기존 소스 ZIP·상세 설정·스케줄·invoker 정책을 비공개 보관하고 소스를 이전 저장소 원본과 대조 |
| 기존 6개 먼저 배포 | 07:23:53~07:25:47 UTC `ensureInquiryChat`, `ensureBookingChat`, `sendChatMessage`, `markChatRead`, `getChatUnreadSummary`, `expireInactiveInquiries`만 선택 배포. 이 시점 신규 4개는 없었고 기존 dispatch 설정·스케줄·서비스 신원은 보존 |
| Firestore 이관 | 아래 비공개 백업·계획·적용·보존 대조를 마친 후에만 전체 배포 진행 |
| 전체 코드베이스 배포 | `chat`에서 `npx firebase deploy --project bail-472405 --only functions:nadree-chat --non-interactive` 실행. 기존 7개와 신규 `blockChatShop`, `blockChatCustomer`, `applyChatBlockChange`, `retryChatBlockChanges`의 11개 ACTIVE 확인. 다른 함수 삭제·별도 코드베이스 생성 없음 |
| 최종 배포 소스 | 11개 모두 `ACTIVE` / `python312` / `asia-southeast2` / `nadree-chat`. 각 소스 ZIP의 `main.py`, `chat_core.py`, `chat_policy.py`, `chat_push_dispatch.py`, `requirements.txt` 5개 파일이 적용 커밋과 byte 일치 |
| 기존 설정·App Check | 기존 7개의 사용자 env 키 삭제/값 변경 0건, runtime 서비스 계정·invoker IAM 보존. callable 7개의 소스 강제 검사와 실제 runtime App Check 활성 설정 확인. `ensureBookingChat`에 SDK 관리 필드 `FUNCTION_SIGNATURE_TYPE` 1개가 추가된 사실은 사용자 설정 변경과 구분 |
| 기존 푸시 트리거 | 전체 배포 도구가 바꾼 `dispatchChatPushEvent`의 `eventTrigger.retryPolicy` 1필드만 07:39:06 UTC 기존 `RETRY_POLICY_RETRY`로 복원. 최종 trigger·서비스 신원·env는 배포 전과 일치 |
| 후속 작업·스케줄 | `applyChatBlockChange`의 `chatBlockPairs/{pairId}/changes/{revision}` 생성 트리거 확인. 자체 재시도 기본값은 바꾸지 않고 매분 복구로 보완. `retryChatBlockChanges`는 `* * * * *` / UTC / ENABLED / retryCount 3 / maxInstances 1. 강제 실행 없이 07:41:04 UTC 자연 호출의 status.code 0 확인. 대상 pair가 없었으므로 실제 차단 fanout 실행 증명과는 구분 |
| 기존 스케줄·인덱스 | 기존 문의 만료 every 15 minutes/UTC 설정 유지. 기존 인덱스 15개 모두 READY·fieldOverrides 0 전후 일치 |
| 실제 HTTP 확인 | 07:38:35 UTC 로컬·공개 `/health/live`, `/health/ready`, `/docs`, `/openapi.json` 모두 200. 기존 OpenAPI 110경로/116메서드 유지. 새 두 callable에 인증·App Check 없이 빈 data 요청 시 각각 HTTP401/`UNAUTHENTICATED`; 업무 쓰기 없음 |

Firestore 백업은 서비스 계정으로 `/srv/nadree-api/build/private-backups/chat-policy-20261214-zr5q7w5x`에 저장했다. 디렉터리 700·파일 600이며 이관 대상 문서를 native Firestore 형식으로 보관했다. 메시지·읽음은 변경 대상이 아니므로 원문을 출력하지 않고 보존 대조용 지문을 기록했다. 백업은 API 전환 후, 명시적 이관 적용 전에 확보한 시점 자료다.

기존 `chat_sync`와 이관이 동시에 방을 갱신하지 않도록 동일한 SQL advisory lock(`nadree:job:chat-sync`)을 사용했다. 진행 중 동기화 종료를 기다려 잠금을 확보한 뒤 백업→계획→적용→재계획→보존 대조를 수행하고 07:36 UTC에 해제했다. 타이머를 끄거나 일정을 바꾸지 않았으며 07:38:32 UTC 새 동기화 실행과 성공 상태를 확인했다. 이 잠금은 고객의 Firebase 접근을 차단하는 장치가 아니며, 작업 중 API·배포된 기존 함수의 원본 차단 검사는 계속 동작했다.

| 이관·보존 검사 | 실제 결과 |
| --- | --- |
| 대상 | `bail-472405` / Firestore `(default)`; 채팅방 117개·예약 연결 115개 |
| `ec2-user` 읽기 전용 계획 | `python -m app.chat_policy_migrate`: unchanged 115 / changed 2 / invalid 0 |
| 명시적 적용 | 동일 계정 `--apply`: unchanged 115 / changed 2 / invalid 0 |
| 적용 후 재계획 | unchanged 117 / changed 0 / unknownBlock 0 / invalid 0 |
| 보호 필드·종료 보존 | 117개 방의 정책 외 필드 동일, 기존 read_only 105개 유지, 보존 문제 0건 |
| 본문·읽음·예약 연결 | 기존 메시지 61건·읽음 41건의 지문과 예약 연결 115건 동일. 비교 중 새 메시지·읽음 0건 |
| 차단 원본·후속 작업 | 소유자 원본 변경 없음, 버전 후퇴·차단 유실 없음, pending pair 0건. 실제 백업에 기존 blocked=true·미분류 차단 사례는 0건이므로 해당 사례의 이전·보존은 아래 격리 검사 근거로 구분 |

이번 관련 격리 결과는 **Python 고유 140 passed / 1 skipped, Rules 25 passed, 실패 0건**이다. 별도 demo 프로젝트의 Firestore 에뮬레이터만 사용했으며 서비스 DB·운영 Firebase 자격정보를 테스트 대상으로 사용하지 않았다.

| 검사 | 통과 | 확인 범위 |
| --- | ---: | --- |
| `tests/test_chat_blocks.py` | 43 | 고객·대표 차단/해제, 일반관리자·타 고객 거절, 상대편·종료·미분류 차단 보존, 기존/새 방·문의 승격, 멱등성·역순/중복 후속 처리·201개 방, 대표 교체·탈퇴 |
| `tests/test_chat_block_callable.py` | 3 | 설치된 Functions SDK의 인증 누락·신원 주입 거절, 정책/경합 오류 변환. 실제 앱 HTTP 성공 검증은 아님 |
| `tests/test_chat_push_recovery.py` | 37 | 알림함 저장 전/발송 직전 원본 재확인, 이전 세대 대기 푸시 영구 억제, 일시 실패·백오프·수신자별 재시도 |
| `tests/test_chat_retention.py` | 18 | 기존 보관 정책·본문/읽음/이벤트 정리·부분 실패 복구·업무 SQL 보존 |
| `tests/test_account_deletions.py` | 19 | 기존 관리자 탈퇴·채팅 회수·실패 복구·공유 서비스 보존 회귀 |
| `tests/test_chat.py` | 11 | 기존 생성/승격·메시지 멱등성·읽음/미읽음·만료·직원 답장 제한 |
| `tests/test_chat_block_firestore.py` | 4 | 실제 demo Firestore 트랜잭션의 동시 양측 차단/중복 요청·동시 전송 거절·기존 푸시 억제·105개 방 후속/재시도·정리 |
| `tests/test_chat_firestore.py` | 5 | 실제 demo Firestore 트랜잭션의 기존 생성/전송·전환·종료·읽음/이벤트·보관 회귀 |
| `chat/tests/rules.test.cjs` | 25 | demo Rules의 서버 전용 원본/후속 작업 직접 접근 거절, 기존 메시지 열람·소유/직접 지점/세션·목록/페이지 |

**미검증:** 실제 Firebase Auth와 유효 App Check를 모두 통과하는 고객·대표·일반관리자 앱 호출, 운영 후속 트리거의 실제 차단 변경 처리, 실기기 FCM 수신·메일 작성기다. 실제 계정의 차단/해제·탈퇴·시험 메시지·푸시 발송은 검증을 위해 수행하지 않았다. HTTP401 확인은 인증된 정상 업무 호출의 통과를 의미하지 않는다. 남은 조건부 건너뜀 1개는 기존 MySQL 예약·대표 탈퇴 동시성 검사이며 이번 변경에 대한 전체 실연동 완료로 계산하지 않는다. App Check·인증 검사를 비활성화하지 않았다.

**차단된 적용 항목:** 없음. invalid 데이터·미확보 권한 때문에 남겨둔 배포/이관은 없다. 남은 작업은 유효한 앱 App Check 자료와 테스트 계정을 사용하는 고객/대표/일반관리자 종단 확인, 실제 후속 반영·단말 푸시·메일 작성기 확인이다. 이 확인을 위해 운영 보안을 해제하지 않는다.

**비공개 근거:** 배포 전/후 원격 자료는 `build/test-runtime/chat-block-policy-2026-12-14/`, 이관 실행 요약은 `/tmp/nadree-chat-policy-migration-20261214-kold713k/result.private.json`, 격리 결과는 `/tmp/nadree-chat-block-isolated-tests-20261214-k5njxele/`, `/tmp/nadree-chat-core-regression-20261214-ogzfz6st/`, `/tmp/nadree-chat-block-emulator-20261214-7p8b_snc/`에 있다. 소스·백업 원문·식별자·토큰을 이 문서에 복사하지 않는다.

2026-11-06 사용자 요청·**04:08 UTC 서버 적용 완료**: **반납 완료 시각에서 90일 지난 렌트의 예약 채팅을 일일 배치로 삭제**한다. SQL 계약/예약 RETURNED와 actual_end_time으로 판정하며 messages·reads·연결 push 이벤트까지 정리하고, 기존 bookingChatAccess에 내용 없는 삭제 표시를 남겨 재생성을 막는다. 문의·취소/거절/만료·진행/연체는 이번 범위에서 제외한다. callable 4개 업데이트·API/chat_sync 전환·발리 04:15 타이머 활성화 완료, 최초 대상/삭제/실패는 모두 0건이다. 아래 2026-10-18 본문 정리 제외 결정은 당시 기록이다. [정책·배포 순서](../docs/chat-retention-90-days-2026-11-06.md), [실제 적용·미검증 결과](../docs/chat-retention-server-result-2026-11-06.md).

2026-10-18 정정: 개인정보 전용 테이블·자동 정리 타이머·채팅 본문 삭제 및 privacyStatus 추가는 사용자 결정으로 제외한다. 기존 탈퇴 시 계정 삭제·채팅 세션 회수를 검증하며 Functions/Rules 경로는 유지한다. scripts/verify_app_check.py 디버그 검증 도구는 유지하고 실제 검증은 미실행이다. [최신 인수 문서](../docs/nadree-full-change-handoff.md) 참조.



작성: 2026-10-12. 사용자 결정 반영: 2026-10-13. **채팅은 백지에서 신규 구축하며 이 계약과 현재 Python 구현을 정본으로 사용한다. 기존 데이터 이전·구버전 앱 호환·Node.js 호환 코드는 만들지 않는다.** 조회된 기존 Node.js 채팅 함수 7개는 별도 승인 후 정리한다. **소스 작성·격리 검증과 실제 배포·앱 인수 완료는 별개다.**

함수별 정리 대상·적용 순서·보존 범위는 [신규 구축 실행안](../docs/chat-new-build-deployment-plan-2026-10-13.md), 고객·관리자 앱 요구사항은 [앱 연동 안내](../docs/chat-app-integration-requirements-2026-10-13.md)를 따른다. 기존 FCM·Authentication 사용자·차량 위치 기능과 채팅 외 데이터·규칙은 보존한다. 신규 구축 결정은 기존 함수나 데이터의 무승인 삭제를 허용하지 않는다.

2026-10-13 적용 상태: 사용자 승인 후 Node.js 채팅 7개 정리, Python 6개·Rules/인덱스·만료 스케줄·API/동기화 적용을 완료했다. 실제 계정·유효 App Check·실기기 앱 인수는 미검증이며 [실제 적용 결과](../docs/chat-new-build-deployment-result-2026-10-13.md)를 따른다.

## 프로젝트·리전

- 기존 고객 Authentication·FCM 프로젝트를 사용한다. 실제 ID는 운영 `NADREE_FCM_PROJECT_ID`에서 확인하여 앱에 전달한다. 서비스 계정 비밀키는 앱/문서에 넣지 않는다.
- Functions 리전은 사용자 지정 **인도네시아 자카르타 `asia-southeast2`**. 앱 Functions 인스턴스에도 같은 값을 지정한다.
- 위치 추적 `NADREE_FIRESTORE_PROJECT` / `NADREE_LOCATION_FIREBASE_*`는 사용하지 않는다.
- Firestore `(default)` 데이터베이스를 사용한다. 함수 리전 설정은 이미 존재하는 Firestore의 위치를 변경하지 않는다.
- App Check는 기본 강제다. 출시 앱의 App Check 등록을 완료하고 개발은 에뮬레이터를 사용한다.

## 1. 채팅 로그인

관리자 앱 설정: `CHAT_SESSION_PATH=/nadreego/chat/session`.

```http
POST /nadreego/chat/session
Authorization: Bearer <관리자 access token>
```

본문 없음. 현재 업무 세션·역할·직접 manage 소속·활성 지점·유효 계약을 검증한다. Firebase 사용자와 membership 동기화 성공 후 custom token을 반환한다. 상위 조직의 매장 관리 권한을 하위지점 채팅에 상속하지 않는다.

```json
{
  "firebaseCustomToken": "<Firebase 로그인 교환용 토큰>",
  "firebaseUid": "nadree-admin-<관리자 ID SHA256>",
  "managerId": "<영구 관리자 ID>",
  "shops": [{"shopId": "<spotMasterId>", "spotCode": "<unit_code>"}],
  "region": "asia-southeast2"
}
```

Firebase SDK `signInWithCustomToken`으로 로그인한 후 callable/Firestore를 사용한다. UID·지점·역할을 요청 본문으로 보내지 않으며 토큰을 로그·분석 이벤트에 남기지 않는다.

고객 앱은 `POST /api/v1/nadree/user/chat/session`을 사용한다. 본문 없이 고객 access token과 `X-Refresh-Token`에 **현재 고객 refresh token**을 함께 보낸다. 응답 형식은 같고 firebaseUid는 기존 고객 UID, managerId=null, shops=[]다. 반환 custom token으로 로그인한다. 현재 refresh 검증으로 이전 기기의 access token이 새 채팅 세션을 발급받는 것을 방지한다.

새 채팅 세션 발급 시 이전 채팅 세션은 무효다. 앱의 여러 화면에서 중복 발급하지 말고 로그인/재연결 담당 한 곳에서 수행한다. FCM 토큰을 업무 API에 저장한 **다음** 채팅 세션을 발급한다. FCM 변경·대표 교체 후에도 세션을 다시 발급한다.

| HTTP | 의미 |
| --- | --- |
| 401 | 업무 세션 만료/폐기, 고객 refresh 불일치 |
| 403 | 업무 역할·소속 거절, CHAT_MEMBERSHIP_REQUIRED, CHAT_USER_DISABLED |
| 429 | 세션 발급 요청 제한 |
| 503 | CHAT_NOT_CONFIGURED 또는 CHAT_SYNC_FAILED, 성공으로 처리하지 말고 재시도 |

## 2. Callable

Firebase SDK의 인증된 callable 호출을 사용한다. 표의 반환값은 SDK 응답의 data다.

| 이름 | 입력 | 반환 |
| --- | --- | --- |
| ensureInquiryChat | shopId, 선택 productId | roomId, bookingId:null |
| ensureBookingChat | bookingId | roomId, bookingId |
| sendChatMessage | roomId, messageId, text | messageId, sequence |
| markChatRead | roomId, messageId | position |
| getChatUnreadSummary | shopId | unreadMessages, unreadRooms |

- 문의 생성은 고객이 수행한다. 직원은 직접 소속 지점의 문의 목록을 조회한다. 관리자가 임의의 고객 UID를 입력해 문의방을 만드는 API는 없다.
- bookingId는 reservationId 원문이다. BO 접두어가 붙은 bookedNo가 아니다. productId는 해당 지점에서 대여 가능한 모델의 modelId다.
- 고객+지점의 열린 문의 하나를 재사용한다. 다른 상품 문의는 같은 방의 최근 productId/displayName만 갱신한다.
- 첫 예약 요청 동기화 시 유효한 문의를 예약방으로 전환하고 roomId·메시지·읽음 위치를 유지한다. 복수 예약은 별도 방이다. 재시도로 다른 문의를 추가 소비하지 않는다.
- 메시지는 UTF-8 1~2000바이트의 텍스트만 허용하고 공백만 있는 본문은 거절한다. messageId는 소문자 표준 UUID 문자열이다. 앱에서 전송 전에 한 번 생성하고 재시도에서도 동일 ID·본문을 보낸다.
- 같은 ID·본문 재시도는 기존 sequence를 반환한다. 다른 본문/발신자로 재사용하면 MESSAGE_ID_CONFLICT다. 전송 성공 시 발신자의 읽음 위치도 새 sequence가 된다.
- 일반관리자는 목록·내용·알림을 볼 수 있지만 답변할 수 없다. 고객 본인과 직접 소속 대표만 전송할 수 있다.
- 읽음 위치는 사용자별 누적 sequence이며 뒤로 이동하지 않는다. 알림함의 지점 공통 읽음과 별개다.
- 문의는 마지막 새 메시지 저장 후 168시간 무대화 시 read_only다. 메시지가 없으면 생성 시각 기준이다. 진입·읽음·중복 전송은 기한을 갱신하지 않는다. 예약방에는 무대화 만료가 없다.
- 취소·거절·만료·반납은 read_only이며 재개 API는 없다. 종료 후 새 문의는 새 방을 만들고 다른 진행 예약방은 닫지 않는다.

주요 callable 오류: unauthenticated/CHAT_SESSION_REQUIRED, permission-denied/CHAT_ACCESS_DENIED 또는 CUSTOMER_REQUIRED, not-found/CHAT_SHOP_NOT_FOUND·CHAT_PRODUCT_NOT_FOUND·CHAT_NOT_FOUND·MESSAGE_NOT_FOUND, failed-precondition/BOOKING_CHAT_SYNC_PENDING·CHAT_READ_ONLY, already-exists/MESSAGE_ID_CONFLICT, invalid-argument/INVALID_MESSAGE·INVALID_IDENTIFIER·INVALID_INPUT.

BOOKING_CHAT_SYNC_PENDING이면 예약을 다시 만들지 말고 같은 bookingId로 잠시 후 재시도한다. 90일 보관 기간 정리로 삭제 중/삭제 완료된 예약방은 권한 검증 후 CHAT_NOT_FOUND다. 이 경우 방을 자동 재생성하지 않고 보관 기간 종료를 안내한다. 목록의 삭제 이벤트를 반영하고 과거 알림에서 사라진 방에 진입하는 경우를 처리한다. 해당 callable 소스는 2026-11-06 적용됐으며 실제 앱 화면·App Check 종단 검증은 별도다.

## 3. Firestore 읽기 계약

| 경로 | 용도/접근 |
| --- | --- |
| chatUsers/{firebaseUid} | 활성/업무 세션 연결, 본인 get |
| chatShops/{shopId}/members/{firebaseUid} | active/canReply, 본인 get |
| chatShops/{shopId}/products/{modelId} | active/displayName, 활성 상품 조회 |
| chatRoomAccess/{roomId} | 방 목록/상태 |
| chatRoomAccess/{roomId}/messages/{messageId} | senderUid/text/sequence/createdAt |
| chatRoomAccess/{roomId}/reads/{firebaseUid} | 본인 position |
| bookingChatAccess/{SHA256(bookingId)} | 서버 전용 예약 매핑 |
| chatInquiryKeys/{SHA256(uid+개행+shopId)} | 서버 전용 문의 중복 방지 |
| chatPushTokens, chatPushTokenOwners, chatPushEvents | 서버 전용 토큰/최근 채팅 세션 토큰 소유권/알림 중복 방지 이벤트 |

방 필드: customerUid, shopId, bookingId(null 가능), kind(inquiry/booking), status(open/read_only), blocked, createdAt, updatedAt, lastMessageAt(null 가능), expiresAt(예약방 null), lastSequence, productId/productDisplayName(null 가능). 시각은 Firestore Timestamp다.

2026-11-06 보관 정리: 서버 전용 bookingChatAccess의 retentionDeletingAt/retentionDeletedAt은 삭제 재시도·재생성 방지 표시다. 앱이 직접 조회/쓰기하거나 TTL로 제거하지 않는다. 삭제 시작 직후 방 문서를 먼저 제거하고 하위 메시지/읽음을 배치로 정리한다. 기존 문의 무대화 168시간 read_only와 별개이며 예약방의 expiresAt을 TTL 삭제 기준으로 바꾸지 않는다.

관리자 신규 목록 조회는 `where(shopId == 선택한 직접 지점)`과 선택 `kind`·`status` 일치 조건에 `orderBy(lastMessageAt, descending)`·`orderBy(documentId, descending)`·`limit(50)`을 사용한다. 다음 페이지는 마지막 문서의 `lastMessageAt`과 문서 ID를 함께 `startAfter` 커서로 전달한다. 같은 시각과 null에서도 문서 ID를 포함해 중복·누락을 방지한다. 2026-11-26 03:51:07 UTC 운영 신규4개 모두READY·전체15개READY를 확인했다. 승인된 대표/일반관리자의 실제 Firebase ID 토큰으로9개 조합과50건 페이지·타 지점 차단도 검증했다. [프론트 전달·조회 순서](../docs/frontend-chat-last-message-indexes-handoff-2026-11-26.md), [설정·검증·배포 안내](../docs/chat-last-message-indexes-2026-11-26.md), [실제 서버 결과·미검증](../docs/chat-last-message-indexes-server-verification-2026-11-26.md)를 따른다.

`lastMessageAt`의 명시적 null은 정렬에 포함되며 내림차순에서 메시지가 있는 방 뒤에 온다. 필드가 아예 없는 문서는 정렬 조회에서 제외된다. 이번 변경은 모든 방에 필드가 있다는 사용자 가정에 따라 과거 문서 보완·시각 추정·데이터 이관을 하지 않는다. `updatedAt`은 기존 예약 동기화 때도 바뀌므로 새 관리자 목록의 메시지 정렬 기준으로 사용하지 않는다.

고객 목록의 `where(customerUid == 본인 UID)`·기존 `updatedAt` 정렬과 기존 인덱스는 유지한다. 고객 앱의 별도 필터/lastMessageAt용 운영 인덱스도 정식 파일에 보존한다. 목록은 지점 하나씩 조회하며 전역 목록은 거절된다. 메시지는 해당 방의 messages를 sequence 오름차순·limit/startAfter로 조회한다.

대표를 포함한 모든 클라이언트의 직접 쓰기는 금지한다. 읽음도 callable로만 변경한다. 서버 Admin SDK에는 Rules가 적용되지 않으므로 callable 내부에서도 접근 권한을 검증한다. [Firebase 보안 쿼리 안내](https://firebase.google.com/docs/firestore/security/rules-query)

## 4. 업무 동기화·알림

- 예약 API는 SQL 커밋 후 즉시 동기화를 시도한다. 실패해도 예약 성공은 유지하며 `python -m app.chat_sync`가 SQL 최신 상태를 다시 읽어 복구한다.
- 종료는 SQL 커밋 전에 Firestore 쓰기 차단 표식을 저장한다. Firebase 장애로 차단 실패 시 503이며 해당 업무 변경은 커밋하지 않는다. SQL 롤백 후 일시 차단은 재동기화로 해제되지만 이미 확정된 read_only 방은 다시 열지 않는다.
- 이 서버의 로그아웃·다른 기기 로그인·탈퇴·대표 교체·직원 제거는 먼저 채팅 세션을 무효화한다. Firebase ID Token이 아직 만료되지 않아도 Rules/callable에서 차단한다.
- **공유 DB를 다른 서버나 SQL로 직접 수정하면 즉시 회수를 보장하지 않는다.** 해당 변경 주체에도 채팅 무효화를 연결해야 한다. 현재 재동기화 작업은 발견 후 차단하므로 주기만큼 지연될 수 있다.
- 기존 알림함에 eventType=CHAT_MESSAGE, targetType=CHAT, targetId=roomId로 저장한다. 목록·지점 공통 읽음은 기존 API를 사용한다.
- 푸시는 업무 서버 한 곳에서만 발송하며 Functions는 중복 방지 이벤트만 저장한다. 개인정보·메시지 본문·여권을 푸시에 넣지 않는다. 앱은 eventId로 중복 표시를 방지한다.
- 채팅 푸시는 새 메시지와 함께 생성되는 `chatPushEvents/{eventId}`마다 `dispatchChatPushEvent`가 Google OIDC로 인증된 `POST /internal/chat/push-events`를 호출해 발송을 시도한다. 생성 이벤트만 감지하므로 읽음·방 상태·전송 결과 수정은 다시 발송을 유발하지 않는다. 기존 30초 작업은 실패·미처리 복구와 전체 동기화를 유지한다.
- HTTP 호출과 주기 작업 모두 같은 이벤트별 MySQL named lock을 사용하고 잠금 획득 후 원본을 다시 읽는다. 호출 주체는 서명·발급자·만료·audience와 허용 서비스 계정 이메일·고유 subject로 검증한다. 발송 직전 SQL 계약·역할·직접 소속·업무 세션과 Firestore 세션·토큰 소유권을 확인한다. 앱의 Firebase Auth·App Check 검사와 callable 계약은 유지한다.
- 기존 서버 전용 `chatPushEvents` 문서의 `pushDelivery`(version, expiresAt, recipients)·`pushPending`에 수신자별 전송 상태를 저장한다. `inboxSynced`는 SQL 알림함 반영이며 FCM 접수 완료와 별개다. 원문 FCM 토큰이나 메시지 본문은 전송 상태에 추가 저장하지 않는다. 새 SQL 테이블·컬렉션·앱 요청 필드는 없다.
- 일시 실패는 최초 수신자의 동일 업무/채팅 세션·토큰에 한해 최초 발송 포함 최대 5회, 메시지 생성 후 1시간 이내 재시도한다. 기본 대기는 30·60·120·240초이며 공급자의 더 긴 대기 요구를 따른다. 이미 FCM이 접수한 수신자는 재시도하지 않는다. 로그아웃·만료·토큰/소유권/역할/지점 권한 변경 시 전송을 중단하며, 처음부터 수신 자격이 없었던 계정이나 이전 처리 완료 이벤트를 로그인 후 다시 발송하지 않는다.
- FCM 접수 직후 상태 저장 전에 프로세스가 종료되면 같은 eventId가 다시 전달될 수 있다. **정확히 한 번 표시를 보장하지 않으므로 앱은 eventId로 중복 표시를 막고 알림함으로 복구한다.** FCM 접수는 실기기 수신·화면 표시 성공을 뜻하지 않는다. 전송 결과는 accepted/failed/skipped, 대기는 pending이며 개수만 서버 로그에 남긴다.
- 기존 데이터·구버전 앱의 이전/호환 없이 신규로 시작한다. 적용 직전 동명 컬렉션의 충돌을 읽기 전용 확인한다. 충돌 문서가 발견되면 이전 코드를 추가하지 않고 대상과 처리 범위를 보고한다. 함수 정리 승인만으로 기존 문서를 일괄 삭제하지 않는다.

## 5. 배포 담당자 작업

아래는 승인된 배포 시 수행하는 절차다. 코드 작성 중 운영 Firebase/DB에는 실행하지 않았다.

1. 기존 FCM 프로젝트 ID·Firestore 기본 DB·서비스 활성화·배포 권한·과금 설정 확인. 위치 프로젝트를 선택하지 않는다.
2. 기존 Firestore Rules를 내보내 비교하고 제공된 채팅 전용 Rules와 병합한다. **기존 전체 허용 catch-all이 채팅에도 적용되면 deny 규칙으로 막을 수 없으므로 기존 허용 범위를 좁혀야 한다.**
3. chat/functions에 Python 3.12 `venv`를 만들고 requirements.txt를 설치한다. CLI와 같은 환경에서 소스 분석을 확인한다.
4. chat 폴더에서 프로젝트를 명시하여 배포한다.

```sh
firebase deploy --project YOUR_FCM_PROJECT_ID --only functions:nadree-chat,firestore:rules,firestore:indexes
```

5. 자카르타 리전에 다섯 callable과 expireInactiveInquiries가 배포되었는지 확인한다. 만료 스케줄은 15분 간격이다. 앱 App Check를 등록한다.
6. 백엔드 의존성/이전 DB 마이그레이션 적용 후 `NADREE_FCM_CHAT_ENABLED=true`로 설정하고 API 재시작. 기존 NADREE_FCM_* 계정에 Firestore 읽기/쓰기·Firebase Auth 사용자/토큰 발급 권한이 필요하다. 별도 위치 계정이나 새 프로젝트 자격증명은 필요 없다.
7. 백엔드 폴더에서 아래 동기화를 실행한다. 업무 데이터의 Firestore 복제 및 알림함 쓰기가 발생한다.

```sh
.venv/bin/python -m app.chat_sync
```

8. `deployment/nadree-chat-sync.timer`의 매분 00초·30초 일정과 `AccuracySec=1s`를 적용하고 단일 systemd 실행 주체로 관리한다. 장시간 실행 시 같은 서비스는 겹쳐 실행하지 않으며 다음 일정에서 처리한다. 현재 예약/카탈로그는 전량 재확인 방식이므로 실행시간과 `Chat push pass`의 retry/failed/deferred 건수를 감시한다. `pushPending == true` 단일 필드 쿼리를 사용하며 Rules·복합 인덱스·함수 배포 변경은 없다.
9. 프론트에 실제 프로젝트 ID, 자카르타 리전, 이 문서, 배포된 OpenAPI를 전달한다. 컬렉션/문서는 콘솔에서 미리 만들 필요 없이 최초 서버 쓰기에서 생성된다.

채팅을 중단할 때는 환경변수만 false로 바꾸지 않는다. 먼저 채팅 접근 Rules/Functions를 차단하고 활성 chatUsers를 무효화한 뒤 동기화·API 연결을 끈다. 이미 발급된 Firebase 세션이 환경변수 변경만으로 자동 폐기되지는 않는다.

## 6. 검증

2026-10-12 확인: 전체 Python 213개 통과/9개 건너뜀, Rules 에뮬레이터 4개 통과, Firestore 트랜잭션 에뮬레이터 3개 통과. 운영 Firebase/DB에는 쓰지 않았다. Python 테스트의 건너뜀 중 Firestore 3개는 위 별도 실행 결과로 확인했고 MySQL 6개는 아직 미실행이다. 마지막 채팅 세션 만료 보완 후 해당 테스트 11개도 다시 통과했다.

로컬 Python 단위 테스트와 demo Firestore Rules 테스트를 제공한다. chat 폴더에서 `npm ci`, `npm test`로 Rules를 검증하며 `npm run test:transactions`는 동시 문의 생성·메시지 재시도·예약 전환·종료를 실제 Firestore 에뮬레이터 트랜잭션으로 검증한다. demo-nadree-chat 외의 프로젝트에는 이 테스트를 실행하지 않는다. 테스트 도구 의존성은 앱/함수 운영 배포 대상이 아니다.

운영 인수는 별도: 실제 MySQL 잠금과 Firebase 간 경합, custom token 교환, App Check, 실제 FCM, IAM, 재동기화 실패 복구, 공유 서버 소속 변경 즉시 회수 연동. 기기에 이미 내려받은 오프라인 내용은 원격 삭제를 보장하지 않으므로 앱 로그아웃 시 로컬 채팅 캐시를 정리한다.

공식 참고: [Callable](https://firebase.google.com/docs/functions/callable), [스케줄 함수](https://firebase.google.com/docs/functions/schedule-functions), [리전](https://firebase.google.com/docs/functions/locations).
