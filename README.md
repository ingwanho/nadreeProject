# Nadree API 구현 안내

앱 전달: [고객·관리자 채팅 차단·해제 및 신고](docs/frontend-chat-block-handoff-2026-12-14.md). 실제 서버 반영 결과, callable 요청·응답, 화면 상태·재시도 처리와 남은 앱 검증을 정리했다.

2026-12-18 **테스트 지점 정리·공개 검색 제외 적용 완료**: 사용자 지정 Nadree 테스트 최상위·2호점·iOS Test 3개 지점의 관련 **32테이블·1,246행**, 해당 채팅·전용 관리자 Auth·인계 S3 자료를 비공개 백업 후 정리했다. 고객44명·공용모델119개·BASE5행과 다른 지점은 보존했다. `miner`의 `mailtest` 최상위와 하위 **총8개 지점·차량16대**는 보존하고, 안정적인 master ID·계약/조직·UNIT_CODE 경계로 고객 availability에서만 제외하며 새 하위에도 적용한다. 관련 격리 **63 passed**, 실제 로컬/공개 조회 **70→61항목·대상0·나머지 JSON 동일·SQL10회**, API 재시작·헬스/Swagger 정상이다. 사용자가 `vehicles/*` 전용 정리 권한을 콘솔에 추가한 뒤 남은 차량 사진 키4개의 실제 버전 목록도 모두0건임을 확인했다. [실제 삭제·보존·검증·IAM 적용과 미검증](docs/test-branch-cleanup-server-result-2026-12-18.md).

2026-12-14 **고객·매장 채팅 차단/해제 서버·Firebase 적용 완료**: `b19d436`으로 fast-forward 갱신하고 API 재시작 → 기존 6개 함수 선택 배포 → 비공개 Firestore 백업·정책 이관 → 전체 `nadree-chat` 배포를 순서대로 수행했다. 대상은 `bail-472405` / `(default)` / `asia-southeast2` / Python 3.12이며 기존 7개와 신규 4개 모두 ACTIVE, 배포 소스는 적용 커밋과 일치한다. 이관은 117개 방 중 2개 보완, 재계획 변경/invalid 0건이며 종료 상태 105개·메시지 61건·읽음 41건·예약 연결 115건을 보존했다. 관련 격리 **Python 140 passed / MySQL 조건부 1 skipped**, Rules **25 passed**다. 로컬·공개 헬스/Swagger 200, 신규 두 callable의 무인증 요청은 401이다. 기존 푸시 재시도 설정을 보존했고 매분 복구 스케줄의 07:41 UTC 자연 호출 성공을 확인했다. 실제 앱 Auth+App Check 통과·차단/해제 종단·실기기 FCM은 미검증이다. MySQL 마이그레이션·서버 env·Rules·인덱스 변경은 없다. 원격 SDK 관리 필드 추가 1건을 포함한 [실제 적용·검증 결과](chat/chat-contract.md#2026-12-14-실제-서버-적용검증)를 따른다.

2026-12-14 **관리자 임시 비밀번호 8자리 서버 반영**: 비밀번호 찾기(`/nadreego/admin/findpswd`)에서 영문 대문자·소문자·숫자를 각각 포함한 8자리 임시 비밀번호를 생성한다. 특수문자는 사용하지 않으며 암호학적 난수 생성기를 사용한다. 직접 비밀번호 변경 정책·세션 토큰·기존 메일 처리 흐름은 유지한다. 관련 격리 **46 passed**로 임시 비밀번호 로그인·기존 세션 회수·메일 실패 시 롤백·문자 조합을 확인했다. API 재시작 후 로컬/공개 헬스·Swagger 정상이며 실제 계정 재설정·메일 발송은 실행하지 않았다. DB·env 변경은 없다.

2026-12-14 **관리자·지점 연결 이력 서버 반영**: 초대 가입·관리자 승인 시 기존 `MSP_ADMIN_SPOT_HISTORY`에 동일 트랜잭션으로 기록하고 중복 열린 이력을 방지한다. 공유 연결을 실제로 제거할 때만 이력을 종료한다. 테스트 DB의 유효 scope 누락 **39건**을 실제 부여 시각으로 백필해 **25→64건**, 재계획 0건·기존 이력/권한 보존을 확인했다. 관련 격리 고유 **177개 통과 / MySQL 조건부 1개 건너뜀**, API 재시작·로컬/공개 헬스/Swagger 정상이다. 잘못된 참조 scope7행·주 소속1건은 보존·제외했다. DB 구조·env·Firebase 배포 변경은 없다. [적용·검증·제외·복구 범위](docs/admin-spot-history-server-result-2026-12-14.md).

2026-12-09 **영문 지점별 차량 보유 페이지 서버 추가 완료**: 기존 `/rental-stats`는 유지하고 `/branch-fleet`를 별도로 제공한다. 기존 관리자 로그인 후 `GET /nadreego/organizations/fleet`가 해당 관리자의 소속 master·unit code를 기준으로 자신과 같은 계약·조직의 하위 지점을 자동 조회한다. 지점별 현재 등록 차량 수와 합계를 표시하며 렌트·정비 여부로 보유수를 줄이지 않는다. 차량이 없는 지점도 포함하고 수동 지점 입력은 받지 않는다. 기존 관리자 로그인·세션 회수 정책을 사용하며 비밀값·토큰은 페이지에 포함하거나 브라우저 영구 저장소에 보관하지 않는다. 관련 격리 **79 passed**, 토큰 갱신 중 로그아웃 JS 대역 검사 통과. API 재시작 후 로컬·공개 헬스/Swagger/두 페이지 200, 기존 승인 시드 관리자 실제 로그인·자동 범위·2개 지점/20대 SQL 일치·로그아웃 토큰 차단을 확인했다. DB·env·Firebase 배포 변경과 업무 예약·결제 시험은 없다. 실제 브라우저 화면·실기기 검증은 별도다.

2026-12-08 **인계 영상 최대 20초·로컬 구현, 서버 적용 전**: 고객 MP4 영상의 실제 길이를 0초 초과~20초 이하로 허용한다. 50MiB·업로드/완료 API·권한·보관기간은 유지한다. 앱 촬영/길이 안내도 20초로 맞추며 서버는 코드 반영·재시작만 필요하다. 아래 과거 서버 보고의 10초/10.1초 결과는 당시 정책의 이력이다.

2026-12-08 **지점별 대여 현황 홈페이지·로컬 구현, 서버 적용 전**: `/rental-stats`에서 별도 고정 관리자 로그인 후 spot_master_id의 하위 지점 포함 전체기간 예약/렌트/반납 완료 건수를 조회한다. 고객 정보 없이 집계와 지점별 건수만 반환하며 기존 앱 로그인·DB 구조는 유지한다. 비공개 `NADREE_STATS_PASSWORD_HASH` 설정과 API 재시작이 필요하다. [화면·API 계약·서버 적용](docs/spot-statistics-server-apply-2026-12-08.md).

2026-12-04 **인계·회원 개인정보 정책 서버 반영 완료**: `5fd07df` 수신, 테스트 DB의 UID3컬럼 NULL 허용·회원 `account_deleted_at` 추가 4개 적용·잔여0을 확인했다. 기존 회원42/예약98/계약37/인계30행 내용 지문 동일, 관련 격리 **117 passed**, 별도 MySQL DDL/FK 보존 리허설 통과. API 재기동·배치6개 복구·로컬/공개 헬스/Swagger 200·105경로/111메서드다. 실제 고객 탈퇴·외부 삭제는 시험하지 않았다. [서버 결과·미검증](docs/rental-history-privacy-server-verification-2026-12-04.md). 아래 로컬·미적용 표시는 최초 작성 당시 이력이다.

[최신 프론트 전달 — 인계 개인정보·프로필 분리·고객 탈퇴](docs/frontend-rental-history-privacy-handoff-2026-12-04.md): API 요청·보관 상태 응답·탈퇴 후 화면/캐시 처리와 테스트 순서를 정리했다. 로컬 구현 완료이며 이번 후속 정책은 서버 적용 전이다.

2026-12-04 **인계·프로필 분리 및 고객 탈퇴 정책 후속·로컬 구현, 서버 적용 전**: 프로필의 선택 여권/면허/SNS는 인계 시작 때 초기값으로만 복사하고 폼 저장·수락으로 갱신하지 않는다. 인계 개인정보·주소/수정안 사본을 S3와 함께90일 정리하며 만료 조회/URL을 차단한다. 탈퇴는 SQL 개인 정보·고객 연결을 먼저 없애고 기존 Firestore 작업과5분 배치에서 Auth·채팅·S3를 재시도한다. 같은 UID 재가입은 과거 이력 없이 새 회원으로 처리한다. 완료한 탈퇴 이력은 날짜만, 진행 건은 업무 완료 후 축소한다. 미완료 PayPal 처리의 최소 식별자만 제한 보관하고 완료 후 제거한다. 신규 테이블 없이 UID3컬럼 NULL 허용·회원 account_deleted_at 1컬럼 추가가 필요하다. 기존 값은 출처 불명으로 보존한다. [확정 계약·프론트·서버 명령·검증](docs/rental-history-privacy-2026-12-04.md). 아래 미디어만 삭제하는 서버 보고는 이번 후속 변경 전 이력이다.

2026-12-04 **인계 사진·영상 90일 보관 서버 반영**: `f454cf9` 수신 후 실제 MySQL의 지점 collation 비교 오류1267을 조회 조건만 보완하고 API를 재시작했다. 관련 격리 **45 passed / 3 skipped**와 건너뛴 로컬 HTTP S3 **3 passed**로 고유48개를 통과했다. 실제 계획·최초 배치는 대상 **0건**, 인계29·렌트37·예약97행의 보호 데이터 지문은 동일했다. 사용자가 최소 IAM 정책을 추가한 뒤 두 인계 prefix의 실제 버전 목록200을 확인하고 **매일 발리04:30** 타이머를 enabled/active로 전환했다. 로컬·공개 헬스/Swagger 정상·105경로/111메서드·DELETED enum 반영을 확인했다. 폼·서명·금액·보증금·업무 이력을 보존하며 DB 마이그레이션·env·Firebase 변경과 백업 작업은 없다. 실제 S3 영구삭제·운영 만료 응답은 대상이 없어 미검증이다. [실제 적용·검증·후속 확인](docs/handover-media-retention-server-verification-2026-12-04.md), [정책·프론트 계약·IAM·서버 명령](docs/handover-media-retention-2026-12-04.md).

2026-12-04 **최신 서버 보고 확인**: `ece5c92`의 신청 차량 연결·승인 점유 적용과 목록 일괄 조회 최적화 보고를 확인했다. 목록 최적화 관련180개 통과·35개 업무 HTTP 응답 일치, 격리50행 고객 진행 목록 SQL248→9회·관리자 목록176→26회다. 현재90일 자료 삭제 작업과 서버 적용 상태를 구분한다. [최신 목록 최적화 서버 근거](docs/booking-list-optimization-verification-2026-12-03.md).

2026-12-03 **신청 차량 연결·승인 이후 점유 서버 적용 완료**: `ee1985c`, 마이그레이션 잔여0·API 재시작·로컬/공개 헬스·105경로/111메서드 확인. 지정 격리 **79 passed**, 추가 로컬 MySQL 동시 승인 **1 passed**(1승인/1자동거절). 대기는 비점유, 승인 즉시 기간 점유, 충돌은 자동 교체 없이 HTTP200/REJECTED·사유 코드로 처리한다. 동일 격리 데이터 18표본/버전의 신청 중앙값은 소규모21.813→30.625ms(+8.812), 이력31.286→34.242ms(+2.955), SQL31→43회다. 측정 조건에서 1초 이상 증가 없음. 실제 업무 예약/결제/푸시 및 DB/env/Firebase 변경 없음. [실제 서버·성능·미검증 결과](docs/request-vehicle-link-server-verification-2026-12-03.md), [프론트 계약](docs/request-vehicle-link-handoff-2026-12-03.md).

2026-12-02 **승인 보증금 서버 반영 완료**: `505d70d`, RIDERLOG_V2_DATA_TEST 인계 `deposit_amount`·CHECK 적용(35→36컬럼), 기존24행·기존값·NULL 보존·잔여계획0·API 재시작 완료. 관련 격리 **63 passed**, 별도 로컬 MySQL DDL·경계값 검사 통과. 총액95/보증금20이면 대여75이며 재합산하지 않는다. 로컬/공개 헬스·Swagger 정상·105경로/111메서드. env·키·Firebase·S3 변경과 실제 업무 승인/결제 시험 없음. [실제 서버 결과·미검증](docs/approval-deposit-server-verification-2026-12-02.md), [서버 결과 포함 프론트 전달·앱 테스트 순서](docs/approval-deposit-handoff-2026-12-02.md).

[최신 프론트 전달 — 웹 출시 요청 처리 결과](docs/frontend-web-release-handoff-2026-12-01.md): 공개 조회 제한·429/Retry-After, 당일/과거 일반 예약 판정, 이미지403 복구의 실제 서버 근거와 브라우저/WebView·인증 예약 연계 확인 순서를 정리했다.

2026-12-01 **웹 출시 보완 서버 적용 완료**: `a033987`·승인된 ALB 신뢰 프록시 설정 반영 후 API 재시작. 전체 격리 **1,051 passed / 23 skipped**에 별도 로컬 MySQL **12 passed**로 건너뜀을 보완해 고유 통과 **1,063개**, 남은 조건부 미검증 11개다. 공개 IP 위조 차단·실제 서비스/Redis의 121번째 429/Retry-After·당일/과거 신청 불가·SQL 10회·105경로/111메서드를 확인했다. 이미지 403은 사용자가 역할의 models/vehicles GetObject를 추가한 뒤 동일 이미지의 새 서명 GET·실제 API URL GET 200으로 복구됐다. 브라우저/WebView는 미검증이며 서비스 DB/env/Firebase 변경은 없다. [서버 적용·결과·미검증](docs/web-release-server-verification-2026-12-01.md), [계약·설정](#web-release-2026-12-01).

2026-11-30 **예약 가능 차량 조회 최적화 서버 적용 완료**: `81b55d7` 적용·API 재시작, 지정 관련 격리 검사 **56 passed**, 실패·건너뜀 0. 125cc·2일·배송 없음 실제 조회는 로컬 **6.26→0.15초**, 공개 **6.28→0.27초**, 적용 후 요청당 SQL **10회**이며 가격·가용 여부와 응답 순서가 일치했다(S3 서명 쿼리만 정규화). 전후 예약·인계 데이터가 일부 달라 고정 데이터 부하 실험과 구분한다. DB/env/Firebase 변경 없음. [서버 적용 결과·측정 한계](docs/availability-server-verification-2026-11-30.md), [구현·프론트 확인 항목](#availability-performance).

2026-11-26 **관리자 lastMessageAt 인덱스 운영 적용 완료**: `27a78a7`, bail-472405/(default)/chatRoomAccess 신규4개 **READY**, 기존11개와 fieldOverrides 보존·전체15 READY. 정식15개 설정으로 인덱스만 배포했고 실제 Firebase 사용자 토큰의 대표/일반9조합씩·50+6/null 커서·타 지점403을 확인했다. 별도 Admin SDK9조합과 격리TAP24도 통과. API 재시작/DB마이그레이션/Functions·Rules·env·과거 데이터 보완·시험 메시지 없음. [서버 결과 포함 프론트 전달](docs/frontend-chat-last-message-indexes-handoff-2026-11-26.md), [실제 적용·인덱스 ID·조회 결과·미검증](docs/chat-last-message-indexes-server-verification-2026-11-26.md). 아래 권한 대기·미적용 표시는 최초 로컬 작업 당시 이력이다.

2026-11-26 **관리자 채팅 lastMessageAt 인덱스 병합·운영 생성 권한 대기**: 요청 4개와 운영에서 확인한 기존 11개를 정식 chat/firestore.indexes.json 15개로 병합했다. 기존 고객/관리자 조회·Rules·함수·데이터는 보존한다. 에뮬레이터 TAP24개(상위6+하위18) 통과, 실제 운영 생성은 서비스 계정 403으로 신규0개/4개 MISSING이며 기존11개 READY 보존을 확인했다. 승인된 인덱스 배포 계정으로 인덱스만 적용·READY 확인·실제 앱 권한 조회가 필요하다. [설정·검증·서버 명령](docs/chat-last-message-indexes-2026-11-26.md).

2026-11-26 **회원 번호 null 삭제 서버 반영 완료**: `d82a8c1` 적용·API 재시작. 프로필 번호 생략 유지/문자열 등록·변경/JSON null 삭제와 국제운전면허 필드 설명을 확인했다. 관련 격리 **67 passed**, 실제 HTTP **63개 기대 결과 충족**, 기존 인계8건/서명·회원 동의 보존 및 시험 후 원래 번호 복구를 확인했다. DB/env/키/Firebase/S3 변경 없음. 로컬/공개 헬스·Swagger 정상·105경로/111메서드. [서버 결과 포함 프론트 전달](docs/frontend-profile-numbers-handoff-2026-11-26.md), [서버 적용·검증·미검증 결과](docs/profile-numbers-server-verification-2026-11-26.md). 아래 로컬 적용 전 표시는 작성 당시 이력이다.

2026-11-26 **회원 번호 null 삭제·로컬 구현·서버 적용 전**: PATCH `/api/v1/nadree/user/profile`의 여권번호/국제운전면허 번호를 생략하면 유지, 유효 문자열이면 등록·수정, JSON null이면 해당 회원 번호만 삭제한다. 기존 인계 당시 값·동의 시각은 보존한다. `driverLicenseNumber`는 국제운전면허 번호로 확정했고 정책 버전별 동의는 추후 작업이다. 관련 **71 passed**, Swagger·API 엑셀·통합 명세를 동기화했으며 DB/env 변경 없이 API 새 코드 적용·재시작이 필요하다. [최신 프론트 전달](docs/frontend-profile-numbers-handoff-2026-11-26.md).

[최신 프론트 전달 — 회원가입·프로필의 정책 동의](docs/frontend-member-policy-consents-2026-11-25.md): 서버 적용 결과, 요청·응답, 인계용 API 제거와 앱 테스트 순서를 정리했다.

2026-11-25 **최종 회원 정책 동의 서버 반영 완료**: `4a8ba54` + 이관 실행 순서 보완. 테스트 DB 전체 비공개 백업·회원 최초 실제 시각 이관 검증 후 인계2컬럼 삭제·잔여 0개·API 전환을 완료했다. 회원15/인계35컬럼·105경로/111메서드, 인계11행/서명 보존·회원27명 NULL 유지다. 관련 격리 **91 passed**, 실제 HTTP **41개 기대 결과 충족**. 기존 승인 고객의 이관값 보존은 실제 확인했고 신규 NULL 회원 최초 저장은 격리 근거로 구분한다. env/키/Firebase 변경 없음. [최신 적용·검증·프론트 안내](docs/member-policy-consents-server-verification-2026-11-25.md). 아래 인계 단위 보고는 이전 계약 이력이다.

2026-11-25 **최종 정정·회원 정책 동의 로컬 구현·서버 미적용**: 두 동의 시각을 회원정보에 저장하도록 변경했다. 가입/로그인 POST `/api/v1/nadree/user/login`과 기존 PATCH/GET `/api/v1/nadree/user/profile`에서 처리한다. 인계용 consents API·인계 응답의 두 필드를 제거하고, 실제 기존 시각을 회원별 최초 값으로 이관 검증 후 인계2컬럼을 삭제한다. 회원15컬럼·인계35컬럼·로컬 105경로/111메서드다. [최신 프론트 계약·안전한 이관·서버 적용](docs/member-policy-consents-2026-11-25.md). 아래 인계 단위 배포 보고는 변경 이전의 이력이다.

2026-11-25 **인계별 개인정보처리방침·이용약관 동의 서버 반영 완료**: `2ccd9c0`, 테스트 DB 비공개 전체 백업 후 nullable DATETIME 2컬럼 적용·잔여 0개·API 재시작을 확인했다. 기존 인계 7건의 두 값은 NULL·나머지 필드는 동일하며 env/키/Firebase 변경은 없다. 관련 격리 **68 passed**, 실제 HTTP **50개 기대 결과 충족**, 로컬/공개 헬스·Swagger 정상·**106경로/112메서드**다. [실제 적용·미검증](docs/handover-policy-consents-server-verification-2026-11-25.md), [프론트 전달용 문서](docs/frontend-handover-policy-consents-2026-11-25.md).

2026-11-25 **인계 정책 동의 기록 로컬 추가·서버 미적용**: 인계에 `privacy_policy_agreed_at`·`terms_agreed_at` nullable 2컬럼과 고객 본인 POST `/api/v1/nadree/rental/handovers/{handover_id}/consents`를 추가했다. 서버 최초 동의 시각을 보존하며 두 항목을 함께/따로 저장한다. 기존 서명·렌트 시작 조건과 과거 행은 유지한다. 로컬 명세 106경로/112메서드, 인계37컬럼. [프론트 계약·서버 적용](docs/handover-policy-consents-2026-11-25.md). 아래 11월24일 서버 결과는 이 추가 배포의 근거가 아니다.

2026-11-24 **후속 변경 서버 전환 완료**: `7217997`로 갱신하고 테스트 DB 전체 비공개 백업 후 마이그레이션 17개·재계획 0개·별도 `NADREE_HANDOVER_ENCRYPT_KEY` 최초 설정·API 전환을 완료했다. 기존 전화번호 키/암호문을 보존했고 Firebase 기존 7개 소스 28/28 일치, 무알림 보정 19건, lifecycle/maintenance 단일 타이머와 NO_RESPONSE 채팅 5건 종료를 확인했다. 로컬/공개 헬스·Swagger 정상, **105경로/111메서드**, 격리 고유 **979 passed**다. 실제 예약/Walk-in→인계→QR 반납과 무이력 간편대여를 포함한 **108개 검사 기록도 기대 결과를 충족**했고 시험 미완료 0건이다. 실제/격리/남은 미검증은 [최신 서버 결과](docs/backend-branch-feedback-server-verification-2026-11-24.md)를 따른다. 아래 배포 보류 보고는 별도 키 분리 승인 전 이력이다.

2026-11-24 후속 프론트 요청 **로컬 구현·전체 956 passed / 23 skipped**. 종료일 포함·NO_RESPONSE/회수/OVERDUE, 09시 배치, 인계 무알림, SNS/동의 이력, 별도 인계 암호화 키, 직접 차량 수·최근 3건을 반영했다. **간편대여는 이력 저장 없이 실제 QR 반납 전까지 점유**한다. [프론트 전달](docs/backend-branch-feedback-handoff-2026-11-24.md), [이 파일만 보고 서버 적용](docs/backend-branch-feedback-server-apply-2026-11-24.md). 아래 서버 보고·초기 구현 내용은 각 시점의 기록이다.

2026-11-24 서버 점검: 최신 `7cb44ec` 수신, 고유 격리 검사 **961 passed**, 실제 S3 사진/10초 영상 업로드·검증·복사·조회와 10.1초 거절을 확인했다. ffprobe 설치와 경로 설정·테스트 DB 백업·스키마 리허설을 완료했으나, 공유 DB 암호문 **1,825건**을 읽을 기존 정상 키가 없어 **서비스 DB 마이그레이션·API 재시작·실제 인계 업무 검증은 보류**했다. [실제 적용·격리/실연동 구분·남은 설정](docs/handover-server-verification-2026-11-24.md).

2026-11-24 **인계·예약 개정 로컬 구현**: 신규 승인에 USD finalPrice만 입력(currency 제거), 필수 추가 사진1장·선택 서류 사진2장, 여권/숙소/헬멧 필수(0 허용), 수정안 거부는 인계만 재시작·예약/금액 유지로 반영했다. cc 범위·고객 현장 신청·전역 QR·이미지 정상화·폼 상세·예약 차량 교체·기간 직접렌트·숙소 이력도 포함한다. Swagger 104경로·110메서드. **DB/S3/IAM·ffprobe·서버 배포는 별도**이며 [이 적용서](docs/handover-server-apply-2026-11-24.md)를 먼저 따른다. 아래 11월11일 이미지 교환 활성 내용은 당시 서버 이력으로, 새 코드는 env 값과 관계없이 Key=저장키/Url=표시주소다.


2026-11-11 **Generic 10개 추가·기존 테스트 모델 정리 완료**: `Scooter`·`Motorcycle` 각각 110/125/150/160/200cc를 추가했고 모델명에는 Generic을 넣지 않았다. 참조 없는 etc 2개 삭제 후, 사용자 승인으로 **15:38 UTC 차량 14대·예약 38건을 Generic / Scooter 125cc로 이전·재고 120→60 병합·기존 테스트 모델 2개 삭제**까지 완료했다. 수량·예약/결제/QR 이력을 보존했고 현재 모델은 **119개**다. 관련 격리 **32 passed**, 로컬/공개 헬스·실제 예약 가능 조회와 자동 채팅 상품 반영을 확인했다. 재시작 없이 반영되며 배송은 Generic 기본값 0을 유지한다. [실제 결과·프론트 안내·미검증·복구](docs/nadree-full-change-handoff.md#2026-11-11-연결-모델-이전기존-테스트-모델-삭제-적용-완료).

2026-11-11 **TEMP TEST — 이미지 KEY/URL 값 교환 활성**: 현재 서버는 `NADREE_IMAGE_RESPONSE_TEST_SWAP=true`로 고객·관리자 이미지 응답의 **`...ImageKey=표시 URL`, `...ImageUrl=저장 키`**를 반환한다. 차량 사진 우선·모델 기본 사진 선택과 필드명은 유지한다. 조회 응답만 바꾸며 등록 입력·DB/S3 값은 바꾸지 않는다. 기본값은 false이며, 테스트 후 **false로 변경하고 API를 재시작하면 정상 배치로 복구**된다. 관련 **54 passed**, **14:46 UTC API 반영·로컬/공개 실제 Key URL GET 200**을 확인했다. Swagger에도 임시 모드가 표시된다. [활성 상태·테스트·원복 방법](docs/nadree-full-change-handoff.md#2026-11-11-temp-test--이미지-keyurl-응답-값-교환).

2026-11-11 **고객·관리자 차량 사진 우선 조회 반영 완료**: 기존 `vehicleImageKey/Url`·`modelImageKey/Url` 필드명을 유지하고 차량 지정 조회는 자체 차량 사진 우선, 없으면 모델 사진으로 키·URL을 함께 반환한다. 브랜드·예약 가능 모델은 모델 사진을 유지한다. DB/S3/env 변경 없이 관련 **109 passed / MySQL 경합 2 skipped**, **13:42 UTC API 재시작·로컬/공개 헬스/명세 200·79경로/고객 모델 7필드 유지**를 확인했다. [선택 규칙·실제 확인·미검증 범위](docs/nadree-full-change-handoff.md#2026-11-11-고객관리자-차량-사진-우선기존-이미지-필드-유지).

2026-11-11 **S3 모델 이미지·기본 이미지 서버 적용 완료**: 공용 모델 113개를 실차 사진 44개·공통 기본 이미지 69개로 연결했고 기존 이미지 4개도 교체했다. 비공개 S3 객체 45개의 실제 GET·체크섬·서명 URL을 검증했다. 차량 자체 사진이 없으면 모델 사진을 `vehicleImageUrl`로 제공하고, `modelImageKey`/`vehicleImageKey`는 저장 키로 유지한다. 관련 격리 **33 passed**, **13:15 UTC API 재시작·로컬/공개 헬스/명세 200**, 실제 고객 조회·응답 이미지 GET 통과다. DB 스키마/env/IAM/Firebase 변경은 없으며 앱 표시·사진 크레딧·차량 사진 업로드 연동은 별도다. [실제 적용·검증·남은 범위](docs/nadree-full-change-handoff.md#2026-11-11-s3-모델-대표-이미지공통-기본-이미지-적용-완료), [모델별 사진·출처](docs/model-image-catalog-2026-11-11.json), [설정 절차](#s3-이미지-설정).

2026-11-10 **지점 계층·이름 규칙 및 기존 데이터 반영 완료**: 부모 master ID로 `org → region → local → spot`을 결정하며 모든 신규 지점에 정규 계층·master·렌탈 설정을 함께 생성한다. `unit_name`이 본인 지점명이고 `spot_name`은 leaf 전용이다. 프론트 필드·관리자 `spotMasterId`는 유지한다. 테스트 DB를 비공개 백업 후 **신규 5행·수정 28행** 적용, master **27→30개**, 잔여 수정 **0건**, 업무 참조 검증 17테이블 동일을 확인했다. 관련 격리 고유 **153개 통과**, **10:37 UTC** API 전환 후 로컬/공개 헬스·명세 정상·79경로 유지. [적용 내용·기존 코드 변경·앱 안내·검증 한계](docs/nadree-full-change-handoff.md#2026-11-10-지점-계층master-idunit_name--기존-데이터-정리-완료).

2026-11-10 **회원가입 10회 제한·공개 영어 표기 반영 완료**: 가입 이메일별 1시간 10회/IP별 5분 10회로 유지하며 11번째부터 429다. 남은 API/Swagger/스키마 고정 예시·PayPal 복귀 안내를 영어로 바꿨고 공개 명세의 한글 0개를 확인했다. 관련 격리 **31 passed**, 09:54 UTC API 재시작·로컬/공개 상태/명세/정적 페이지 정상·79경로·오류 0이다. 사용자 입력·실제 DB값·기존 Redis 기록·다른 요청 제한은 유지한다. [정책·실제 적용·검증 범위](docs/nadree-full-change-handoff.md#2026-11-10-회원가입-10회-제한공개-영어-표기--서버-반영-완료).

2026-11-10 **Honda 모델 3개 추가 완료**: 사용자 확정값 PCX 125cc·Scoopy 110cc·BeAT 110cc를 기존 모델 보존·접근 제한 백업 후 공용 카탈로그에 추가했다. 실제 DB 재조회에서 신규 활성 3개·전체 7개를 확인했으며 실차/QR/가격은 추가하지 않았다. 브랜드 API 새 조회부터 사용 가능하고 재시작은 필요 없다. [모델 ID·필드·실제 적용](docs/nadree-full-change-handoff.md#2026-11-10-honda-모델-3개-데이터-추가-완료).

2026-11-10 **전체 브랜드·모델 카탈로그 반영 완료**: POST /nadreego/brand는 보유 차량과 무관하게 전체 활성 브랜드/모델을 반환한다. 브랜드는 페이지와 무관한 전체 목록이고 모델만 페이지 처리하며, 수량·BASIC 가격은 직접 지점 기준을 유지한다. 관련 격리 **21 passed**, 08:24 UTC API 재시작·공개/로컬 헬스/명세 정상·79경로 유지·오류 0 확인. DB/env/Firebase 변경 없음. 앱은 vehicleCount=0도 등록용 모델로 표시한다. [응답 계약·검증·실제 적용 범위](docs/nadree-full-change-handoff.md#2026-11-10-브랜드-api--공용-활성-모델-카탈로그).

2026-11-10 **초대 코드 8자리 적용·지정 지점 대표 가입 완료**: 신규 코드를 8자리 대문자/숫자로 발급하며 중복 재시도·실패 롤백·일회 소진을 유지한다. 관련 격리 **19 passed**, 07:48 UTC API 재시작·로컬/공개 헬스·명세 정상이다. 지정 PUTU'S PLANET의 미사용 코드를 교체한 뒤 후속 사용자 요청으로 정상 가입 API **201 ACTIVE**·대표 권한·초대 코드 NULL을 확인했다. 해당 이메일의 누적 제한 기록 1개만 별도 승인으로 제거했고 전역 제한은 유지했다. 기존 다른 지점 코드·DB 스키마/env/Firebase 변경 없음. [정책·검증·실제 적용](docs/nadree-full-change-handoff.md#2026-11-10-신규-초대-코드-8자리지정-하위-지점-가입--서버-적용-완료).

2026-11-10 **알림 영어 통일 서버 반영 완료**: 예약·결제·인수·채팅 푸시와 알림함 고정 문구를 영어로 변경했다. 임시 비밀번호·삭제 접수/완료 이메일은 이미 영어임을 확인했다. 관련 격리 **58 passed**, 03:24 UTC API 재시작·공개/로컬 헬스/명세 정상·79경로·오류 0을 확인했다. 기존 알림함은 재조회 시 영어가 되며 이미 발송한 푸시/메일은 재발송하지 않는다. DB/env/Firebase 변경·시험 실제 발송 없음. [문구·적용·검증·앱 확인 사항](docs/nadree-full-change-handoff.md#2026-11-10-알림이메일-영어-통일--서버-반영-완료).

2026-11-10 **차량 QR 실제 삭제·재연결 반영 완료**: QR 삭제는 현재 연결 행을 제거하며 과거 이력과 관계없이 해제 원문을 재사용한다. 기존 차량에 QR만 연결하는 POST /nadreego/vehicle/qr/link(vehicleNumber, qrToken)를 추가했다. 관련 격리 **96 통과/3 건너뜀**, 02:47 UTC API 재시작·공개/로컬 헬스/명세 정상·79경로를 확인했다. 승인된 testlisence의 INACTIVE 연결 1행은 02:50 UTC 백업 후 삭제했고 차량/센서/예약/결제는 보존했다. DB 스키마/env/Firebase 변경 없음. [프론트 전달](docs/frontend-vehicle-qr-reassignment-2026-11-10.md), [실제 서버 결과·남은 검증](docs/vehicle-qr-reassignment-server-result-2026-11-10.md).

2026-11-09 **개인정보 완료 처리 반영·기존 시험 3건 모두 완료**: 실제 탈퇴·SQL·채팅·관리자 Auth 정리가 끝나면 보관 정책 확인 대기로 멈추지 않고 personalDataState=COMPLETED로 마무리한다. 보관 검토는 별도 PENDING/VERIFIED 기록으로 분리한다. 관련 격리 검사 **117 passed / 1 skipped**, 11:45 UTC API 재시작·헬스/OpenAPI 정상, 12:11 UTC 실제 요청 3건 완료·대기 0건을 확인했다. 공유 사업 정보는 실제 검토 후 보존했고 로그/백업 설정은 이번 우선 범위에서 보류했다. [최종 구현·검증·실제 요청 결과](docs/account-deletion-completion-2026-11-09.md).

2026-11-09 **09:41 UTC 일반관리자 첫 접수 탈퇴 반영 완료**: 일반 SELF 개인정보 요청은 첫 정상 POST에서 업무 인계·렌탈 역할/로그인/채팅/FCM 회수 후 REVOKED를 반환한다. 개인정보 정리는 같은 요청의 배치가 이어가며 추가 POST/DELETE는 필요 없다. 요청별 MySQL 잠금으로 HTTP/배치의 중복 처리를 막고 대표 업무 검사·메일 선택 발송·중복 보호는 유지한다. 관련 격리 검사 **99 passed / 1 skipped**, API 재시작·타이머 복구·로컬/공개 헬스/Swagger/OpenAPI 정상, health 제외 78개 경로다. 기존 요청은 렌탈 회수 완료·개인정보 보관 검토 대기이며 실제 새 계정 탈퇴 시험은 하지 않았다. [구현·앱 전달·검증 결과](docs/general-deletion-first-request-2026-11-09.md).

2026-11-09 **08:56 UTC 후속 새 접수 준비 완료**: 사용자 추가 승인으로 기존 branch2 일반 SELF의 미실행 CONTACT_OPERATOR 요청·owner 연결 2문서만 타입 보존 백업 후 제거했다. 계정·권한·세션·예약·렌트·결제와 SQL gate는 그대로이며 새 요청 가능 상태·로컬/공개 헬스 200을 확인했다. API 재시작·실제 탈퇴·메일/푸시 발송 없음. 앱은 새 확인 토큰·요청 키·영수증으로 접수한다. [백업·검증·새 요청 안내](docs/deletion-notice-best-effort-2026-11-09.md).

2026-11-09 **08:31 UTC 삭제 안내 메일 선택 발송 정책 반영**: 접수·완료 메일은 시도 결과를 기록하고 성공/실패와 관계없이 탈퇴·개인정보 처리를 계속한다. 주소 누락은 SKIPPED로 기록한다. 일반 업무 인계·대표 미완료 검사·중복/권한/보관 검토는 유지한다. 관련 격리 검사 **75 passed / 1 skipped**, 개인정보 타이머 복구·첫 배치 정상 종료·로컬/공개 헬스 200을 확인했다. 기존 CONTACT_OPERATOR 요청은 재개하지 않았다. [변경·검사·실제 반영 결과](docs/deletion-notice-best-effort-2026-11-09.md).

2026-11-09 **04:00 UTC 중복 차단 원복·SMTP 설정 반영 완료**: 사용자 후속 지시에 따라 DELETE의 기존 개인정보 요청·범위 중복·지점 gate 검사를 `91d6be9` 기준으로 복구했다. 일반의 업무 인계와 대표의 전체 하위 미완료 업무 검사는 유지한다. 전달받은 발신 정보와 SSL/465를 실제 env 항목에 반영했고, 무발송 SMTP 인증 235·관련 격리 검사 **63 passed / 1 skipped**·API 재시작·로컬/공개 헬스 정상 확인을 완료했다. 기존 CONTACT_OPERATOR 요청은 재개/삭제하지 않았다. [변경 이력·최종 원복·검증 결과](docs/admin-delete-pending-request-change-2026-11-09.md).

2026-11-09 탈퇴 정책 보완 **발리 01:03 / 11월 8일 17:03 UTC 서버 적용 완료**: `05f5e12` + 실제 반납 완료 판정 1줄 보완으로 대표의 하위 전체 미완료 업무 차단·일반의 본인 승인 업무 대표 인계를 적용했다. ec2-user의 지정 6파일 **110 passed/1 skipped**, 보완 후 인계 검사 **17 passed**(기존 8개 중복)다. API 1회 재시작·로컬/공개 헬스/Swagger 200·78개 경로, 개인정보 배치 새 코드 실행·원래 일정 복구와 기존 작업 보존을 확인했다. DB/env/Firebase 변경 없음. 지정 branch2 지점의 미완료 렌트·예약·환불은 이미 0건이라 데이터 변경은 없고 기존 CONTACT_OPERATOR 요청은 보존했다. 실제 탈퇴/SMTP/Auth·앱·MySQL 경합은 미검증이다. [확정 계약](docs/admin-withdrawal-handover-2026-11-09.md), [실제 적용·테스트 지점 결과](docs/admin-withdrawal-server-result-2026-11-09.md).

**후속 테스트 준비, 17:29 UTC:** 사용자 별도 지시에 따라 branch2의 미실행 실패 요청·owner 문서 2개와 SQL 차단 표시 1개만 백업 후 제거했다. 새 요청 시작 가능 상태를 확인했으며 계정·로그인 세션·예약/렌트/차량/결제는 유지했다. [정리 범위·검증·새 요청 시작 방법](docs/admin-withdrawal-server-result-2026-11-09.md#7-후속-승인--테스트-요청만-제거하여-새-접수-준비).

**11월 9일 02:31 UTC 재검증:** 새로 접수돼 RETRYING에 남은 branch2 요청만 추가 지시로 정리하고, 해당 대표로 정상 로그인해 공개/로컬 검수 API **미완료 6종 0·canExecuteWithdrawal=true·activeRequestId=null**을 실제 확인했다. 기존 DELETE/신규 삭제 요청은 실행하지 않았다. 확인용 로그인으로 대표 앱은 재로그인해야 한다. [최신 실제 응답·시험 순서](docs/admin-withdrawal-server-result-2026-11-09.md#8-추가-요청--실제-검수-api와-기존-delete-호출-준비-확인).

2026-11-06 관리자 개인정보 요청 **08:16 UTC 서버 적용 완료**: `73564d4` + 서버 로컬의 탈퇴 우회/범위 중첩·하위 지점 차단 보완을 적용했다. 테스트 DB에 nullable 포인터 1컬럼을 백업 후 추가했고 미적용 변경은 없다. API 1회 재시작·5분 자동 처리 활성화 완료, 최초 처리 **0건**, 공개/로컬 헬스·준비·Swagger 정상·**78개 경로**, 여권 PUT/GET은 **404**다. 관련 검사만 실행했으며 최종 보완 검사 **46 passed/1 skipped**, 별도 Firestore **3 passed**다. 실제 탈퇴·메일/Auth 삭제·앱 공동 인수와 운영 보관 정책 확인은 별도다. 새 env·Firebase 배포는 없다. [실제 적용 결과](docs/admin-privacy-server-result-2026-11-06.md), [처리·운영 도구](docs/admin-privacy-server-apply-2026-11-06.md), [프론트 전달](docs/frontend-admin-privacy-handoff-2026-11-06.md).

최종 수정일: 2026-09-28

기존 DB를 공유하는 독립 Python 3.12·FastAPI 서버다. 기존 RiderLog 소스·환경 설정·배포는 변경하지 않는다. 모든 후속 구현 자료는 이 폴더에서 관리한다.

## 현재 상태

2026-11-06 반납 완료 90일 채팅 정리 **04:08 UTC 서버 적용 완료**: `167f25b`의 네 채팅 callable을 bail-472405/asia-southeast2에 업데이트하고 원격 소스 해시 12/12 일치·보존 함수 3개 설정 유지를 확인했다. API·chat_sync를 새 코드로 전환하고 발리 **04:15** 일일 자동삭제 타이머를 활성화했다. 최초 --apply는 **대상 0·삭제 0·실패 0**, 로컬/공개 헬스·준비·Swagger/OpenAPI 200·76개 경로다. SQL RETURNED 계약/예약·actual_end_time으로 재검사하며 예약방·메시지·읽음·연결 이벤트만 정리하고 삭제 표시로 재생성을 막는다. 전체 격리 회귀 **622 passed/16 skipped**, 별도 Firestore 5개 통과; 남은 MySQL 검사 11개·실제 만료 채팅 삭제·앱/App Check 종단은 미검증이다. 스키마/env/Rules/인덱스 변경 없음. [정책·명령](docs/chat-retention-90-days-2026-11-06.md), [실제 적용 결과](docs/chat-retention-server-result-2026-11-06.md), [앱 전달](docs/frontend-chat-retention-handoff-2026-11-06.md).

관리자 탈퇴 프론트 전달용: [권한별 삭제 범위·호출·화면 처리·공동 시험](docs/frontend-admin-account-deletion-handoff-2026-11-05.md).

2026-11-05 관리자 본인 요청 탈퇴 **11:16 UTC 서버 반영 완료**: `DELETE /nadreego/admin/account`. 일반관리자는 본인만, 대표관리자는 본인과 본인 지점·모든 하위 지점의 렌탈 관리자 전원을 탈퇴시키고 해당 지점을 논리 삭제한다. 기존 공유 식별 행·업무 이력은 보존하고 세션·채팅·FCM을 회수한다. 격리 관련 검사 16개·전체 회귀 **604 passed/15 skipped**, 실패 0. API 1회 재시작 후 로컬/공개 헬스·준비·Swagger 정상과 실제 OpenAPI 76개 경로를 확인했다. DB/env/Firebase 변경과 실제 탈퇴 요청은 없으며 MySQL 경합·실제 Firebase 회수·앱 화면은 미검증이다. [계약·앱 전달](docs/admin-account-deletion-handoff-2026-11-05.md), [실제 적용·검증 결과](docs/admin-account-deletion-server-result-2026-11-05.md).

2026-11-03 추가 인수서 반영 — **07:35 UTC 실제 서버 전환 완료**: 사용자 양 앱 준비 확인·배포 승인 후 구 API를 정상 종료하고 새 백업·요청 결과 테이블 1개 적용·구 OFF env 항목 제거·새 API 시작을 완료했다. 인수 절차는 상시 필수이며 NDR 원문·요청 결과 4상태·영속 거절·close·관리자 응답을 제공한다. 실제 공개 OpenAPI 75개 경로와 close, 헬스/준비/Swagger 정상·잔여 마이그레이션 0개·기존 데이터/결제/채팅/receipts 작업 보존을 확인했다. QR_ONLY 시험 차량 2대 등록·실제 QR 조회도 완료했다. 동일 소스의 격리 회귀 **588 passed/15 skipped**, 실패 0. 실제 고객 업무 왕복·실기기 인수는 별도다. [최신 계약](docs/qr-onsite-followup-contract-2026-11-03.md), [서버 적용 실행서](docs/qr-onsite-final-server-apply-2026-11-03.md), [실제 배포·시험 QR·미검증 결과](docs/qr-onsite-final-server-deployment-result-2026-11-03.md). 아래 false 유지 기록은 이전 코드의 적용 이력이다.

2026-11-03 공용 QR 현장 신청·고객 인수 확인 **서버 적용 완료·기능 비활성 유지**. 관리자 인계는 HANDOVER_PENDING, 고객 인수 성공 후 HANDED_OVER/ON_RENT로 전환하며 자정 이후 미인수 차량은 실물 회수까지 보호한다. 테스트 DB 전체 백업 후 예약 nullable 3컬럼·인덱스 2개·상태 CHECK를 적용했고 미적용 변경은 없다. API 재시작·로컬/공개 헬스/준비/Swagger 200·전용 receipts 타이머 정상 실행을 확인했다. `NADREE_CUSTOMER_RECEIPT_ENABLED=false`를 명시해 유지하고 기존 예약 29건·결제/채팅 작업을 보존했다. 격리 전체 회귀 **572 passed/14 skipped**. 앱 공동 검증·실기기 수신·MySQL/Firestore 별도 검증은 남아 있다. [API·QR 정책·배포/복구 안내](docs/qr-onsite-receipt-handoff-2026-11-03.md), [실제 적용·격리 테스트·남은 작업](docs/qr-onsite-receipt-server-result-2026-11-03.md).

2026-10-28 현장·외부 결제 전환 적용: 신규 예약에 결제 방식을 저장하고 관리자 승인으로 확정하며, EXTERNAL 예약은 온라인 결제 없이 기존 기간·QR·권한·재고 검사로 인계한다. 주문/capture/재시도/온보딩은 중단하고 과거 거래·정산·환불을 보존한다. 추가 마이그레이션 없음. 전체 격리 회귀 **550 passed/12 skipped**, **07:50 UTC 최신 env 중복 정리·배포 채팅 인증 설정 일치·API 재시작 완료·공개 헬스/준비/Swagger 200·실제 조회 EXTERNAL/온라인 중단 확인**. 기존 테스트 계정으로 신규 예약 테스트 가능하며 실제 요청~인계/반납·앱 인수는 별도다. [앱 전달 문서와 테스트 예시](docs/external-payment-app-handoff-2026-10-28.md), [구현·실제 적용·검증 결과](docs/external-payment-implementation-result-2026-10-28.md).

2026-10-27 채팅 즉시 호출 적용: 신규 Python 함수 `dispatchChatPushEvent`가 메시지별 이벤트 생성을 감지해 OIDC 인증된 백엔드를 호출하고, 30초 작업은 복구를 유지한다. 기존 6개 함수·Rules·인덱스·만료 스케줄·결제 복구를 보존했다. 전체 격리 회귀 508 passed/12 skipped, 배포 소스 3개 일치, 무발송 이벤트의 실제 트리거→백엔드 응답 약 2.24초·SQL 알림/FCM 0건을 확인했다. 실기기 표시는 미검증이다. 10월 28일 08:17에는 수동 테스트 권한 추가 후 실제 Google OIDC 콜백 200을 무발송·데이터 쓰기 없이 추가 확인했다. [실제 적용·검증 기록](docs/chat-push-trigger-deployment-result-2026-10-27.md).

2026-10-27 채팅 푸시 개선 적용: 실제 약 2분이던 실행 간격을 30초 일정·1초 정확도로 변경하고, 푸시를 전체 동기화보다 먼저 처리한다. 기존 서버 전용 이벤트에 수신자별 상태를 저장해 일시 실패를 제한 재시도하며 세션·토큰·권한 변경 시 중단한다. 별도 작업 경로의 격리 회귀 454 passed/12 skipped(MySQL 8·Firestore 에뮬레이터 4), 실제 연속 간격 29.999초·30.000초·작업 오류 0·API 헬스 200을 확인했다. 실제 기기 수신은 미검증이며 [채팅 계약](chat/chat-contract.md)과 [앱 전달 사항](docs/chat-session-fcm-app-handoff-2026-10-22.md)을 따른다.

2026-10-22 자동 정산 복구: 사용자 승인으로 완료 캡처만 API_QUERY로 반영하는 매분 cron을 등록했다. 실제 첫 cron에서 결제 8번 PAID 반영 및 고객 상태 API PAID/DONE을 확인했다. Sandbox/테스트 DB 고정·flock/공유 DB 잠금, 격리 회귀 398 passed/12 skipped. API 재시작·추가 청구·환불·만료·푸시 실행은 없다. 실제 서명 웹훅 전달은 별도 미검증이다. [설치·실제 결과·운영 방법](docs/payment-recovery-cron-deployment-2026-10-22.md).

2026-10-20 고객 PayPal 결제 복귀: 신규 주문에 확정 HTTPS 복귀 주소와 취소 구분(cancelled=true)을 전달하고 payer-action 링크를 지원한다. 기본 주소는 `/api/v1/nadree/rental/payment/return`, 선택 설정은 `NADREE_PAYPAL_PAYMENT_RETURN_URL`이다. 최신 로컬 회귀 352 passed/12 skipped 및 로컬 HTTP 주문 계약 검증 통과. 실제 서버 적용·PayPal/앱 왕복 인수는 별도다. [최신 적용·프론트 계약](docs/nadree-full-change-handoff.md).

2026-10-19 현재 서버 검증: 읽기 전용 마이그레이션 pending 없음, 기본 회귀 314 passed/10 skipped 재현. MySQL 포함 320 passed/4 skipped 및 별도 Firestore 4개 통과. 실제 가격 수정/원복·권한/state 차단은 통과했으나 현재 Sandbox OAuth는 401 invalid_client이며 복귀 URL은 설정 대기다. 실제 PG/탈퇴/App Check 종단과 결제 복구 운영 등록은 별도 확인이 필요하다. [요구사항 검증 결과](docs/server-requirements-verification-2026-10-19.md).

2026-10-18 온보딩 테이블까지 제외한 뒤 로컬 회귀는 314개 통과·10개 건너뜀(MySQL 6·Firestore 4)이다. 신규 기능은 아직 운영 배포/실 PG·Firebase 인수 전이다.

2026-10-18: BASE/BASIC 부분 구간 우선·배열 저장, 가격 옵션 스냅샷, 지점 귀책 당일 관리자 취소, 기존 예약 중복 검증, 종료 내역/직접 조회, PayPal URL 연결·기존 지점 컬럼 저장, 기존 탈퇴 처리 검증, App Check 디버그 검증 도구를 추가했다. 이메일 가입은 승인 대기, 일회성 지점 가입코드는 대표 즉시 활성화로 유지한다. 배송 주소 자동 구역 판정은 사용자 결정으로 제외했다. 요청 결과·개인정보·온보딩 신규 테이블 3개와 전용 타이머는 모두 제외했다. 기존 판매자 컬럼 변경만 유지하며 서버 미적용이다. **최신 계약·프론트 예시·서버 적용은 [전체 인수 문서의 2026-10-18 절](docs/nadree-full-change-handoff.md)을 우선한다.** 실제 MySQL/Firebase/PayPal 연동 인수는 별도다.

2026-10-16 지점별 Platform 판매자 연결: 별도 GET/PUT `/nadreego/shop/paypal-merchant`, 지점별 중복 허용 Merchant ID·환경 저장, 미설정 지점 승인 차단/거절 허용, 결제 당시 판매자 보존 및 판매자별 주문·캡처·환불·웹훅 처리를 추가했다. DB 컬럼 3개·Platform 설정·판매자 연결 확인이 필요하며 **서버 미적용/실제 PG 미검증**이다. [변경 전달서](docs/spot-paypal-platform-handoff-2026-10-16.md).

PayPal Sandbox 후속 검증: 인증·주문 생성/조회 연결 확인, 자동 회귀 59개·격리 API 11개·실제 서비스 오류 응답 4개 통과. Merchant ID 설정과 실제 구매자 승인(APPROVED)이 없어 캡처·환불/정산 성공은 아직 미검증이다. [PayPal 검증 결과](docs/paypal-sandbox-verification-2026-10-13.md).

QR 후속 적용 완료: 사용자 설정 키를 변경하지 않고 테스트 차량 2대·센서 1개와 QR/연결 이력을 추가했다. 대표·일반관리자의 QR_ONLY/QR_WITH_SENSOR 실제 조회와 오류/인증 검사 등 15개가 통과했다. 실제 타 지점 QR 차단은 별도 승인 계정이 없어 보류했다. [최신 QR 적용 결과](docs/server-apply-verification-2026-10-13.md).

2026-10-13 최신 서버 적용: 테스트 DB 컬럼 4개와 API 재시작 완료. 파일별 격리 자동 테스트 272개, 별도 Firestore 4개·Rules 4개·함수 업무 핸들러 통과. 실제 API 검사 54개(임시 QR 키 설정 차단 2개 포함)·웹 읽기 3개는 기대 응답과 일치했다. 실제 QR 성공·결제 타이머/외부 PG·App Check/앱 화면 인수는 보류·미검증이다. [최신 서버 결과](docs/server-apply-verification-2026-10-13.md).

### 2026-10-13 추가 보완 — 로컬 구현, 서버 미적용

QR은 센서 코드가 아니라 차량 식별값이다. 프론트는 `testQr123123` 같은 QR 원문을 기존 `POST /nadreego/vehicle/qr/validate`의 `qrCode`로 전달한다. 서버는 기존 HMAC-SHA256으로 `MSP_VEHICLE_QR.qr_code_hash`를 조회한다. 응답은 차량 정보와 `QR_ONLY`/`QR_WITH_SENSOR`, 선택 센서 ID를 제공한다. 센서 코드 조회 API는 잘못된 가정으로 추가했던 것이므로 제거했다. 차량 생성의 qrToken은 필수·sensorId는 선택이며 센서 없이도 QR 조회·변경이 가능하다. 새 매핑 테이블·컬럼·env·Firebase 변경은 없다.

결제 주문/캡처 전에 예약의 모든 결제 시도와 PG 상태를 확인한다. 외부 호출 전 요청 식별자·시각을 DB에 남겨 응답 유실에도 같은 주문/캡처 요청을 사용한다. 결과 불명 결제는 확정 실패로 취급하거나 예약 만료·새 청구를 허용하지 않는다. 늦은 실제 청구·중복 추가 청구는 전액 환불하며, 단순 웹훅 지연은 기존 고객 90%/0%·관리자 100% 정책을 유지한다. 역순 웹훅은 선행 결제가 확인되기 전 판정을 보류한다.

환불 요청 금액·식별자를 저장하고 자동 복구 작업에서 제한 재시도한다. 응답 불명은 같은 요청만 재전송하며, 확정 실패는 PG 조회로 확인한 뒤 새 시도를 만든다. 최대 5회 후 운영 확인 표시와 알림을 남긴다. 기본 읽기 전용인 `app.refund_recovery`로 건별 확인·안전 재시도가 가능하며 임의 환불액 입력은 제공하지 않는다.

대표관리자의 인계 전 예약 위치 정정·이력 조회 API를 추가했다. 매장 실제 이전은 기존 예약에 전파하지 않고 배송 목적지·금액은 유지한다. 퇴사 직원 제거와 대표권한 양도의 기존 채팅 회수 경로에 실패 롤백 테스트를 추가했다. 장기 미접속 자동 퇴사나 직접 SQL 변경 감시는 추가하지 않는다.

DB 컬럼 4개 추가 및 결제 복구 타이머 적용이 필요하다. 상세 API·예외·서버 명령·남은 검증은 [인수 문서 최신 절](docs/nadree-full-change-handoff.md#2026-10-13-추가-보완--배포-전-확인)에 정리했다. 실제 MySQL 동시성·PayPal Sandbox 실결제·Firebase 종단 검증은 별도다. 아래 과거 미완료 목록 중 이 절에 명시한 구현 항목만 대체한다.

### 이전 배포·검증 기록

2026-10-13 백엔드 실제 검증: 사용자 env 수정과 승인된 API 재시작 후 이전 로그인 503은 해결됐다. 실제 인증·고객/관리자 로그인·채팅 세션·refresh·권한·오류 응답 검사 48개가 모두 통과했다. 격리 API 회귀 219개, Firestore 통합 4개·Rules 4개와 Python 6개 함수의 업무 핸들러도 통과했다. 실제 예약 생성/취소는 격리 검증으로 구분하며 App Check 종단·앱 화면·기기 푸시는 별도 미검증이다. [백엔드 검증 결과](docs/backend-api-verification-2026-10-13.md).

2026-10-13 신규 채팅 실제 적용: 승인된 Node.js 함수 7개를 정리하고 Python callable 5개를 재생성·만료 함수 1개를 갱신했다. bail-472405/asia-southeast2의 Python 6개 ACTIVE, Rules 일치·인덱스 4개 READY, 15분 만료 실행과 API 재시작·단일 동기화 타이머를 확인했다. 최초 동기화는 지점 24개·예약방 8개 생성 성공이다. 전체 Python 회귀 219개 및 별도 Firestore 3개·Rules 4개가 통과했다. 실제 계정·유효 App Check·실기기 푸시/앱 인수는 아직 미검증이다. [실제 적용 결과](docs/chat-new-build-deployment-result-2026-10-13.md)에 완료·잔여 항목을 구분했다.

2026-10-13 채팅 방향 확정: [채팅 계약](chat/chat-contract.md)과 현재 Python 구현을 정본으로 신규 구축한다. 기존 데이터 이전·구버전 호환 코드는 만들지 않는다. 기존 Node.js 채팅 함수 7개의 정리와 Python 함수 6개의 적용은 [신규 구축 실행안](docs/chat-new-build-deployment-plan-2026-10-13.md)의 정확한 목록으로 별도 승인을 받는다. 현재는 운영 적용·실제 앱 연동 인수 전이며 기존 FCM/Auth·차량 위치·채팅 외 데이터와 규칙을 보존한다.

2026-10-12 채팅 추가: 기존 소스가 없다는 사용자 확인에 따라 [채팅 연동 계약](chat/chat-contract.md), 자카르타 `asia-southeast2` Functions·Rules·인덱스, 관리자/고객 채팅 세션 API 및 업무 동기화 코드를 신규 작성했다. 아래 과거 “채팅 소스 미제공” 상태를 대체한다. 기본 비활성이며 실제 Firebase 배포·운영 실연동은 별도다.

### 2026-10-12 변경분 — 부분 구현, 전체 출시 인수 전

이 절의 최신 정책이 아래 과거 진행 기록보다 우선한다. 운영 배포·실제 DB 변경·Firebase/PayPal 실연동 테스트는 실행하지 않았다.

| 취소 실행자 | 시작일 전 | 시작일 당일부터 |
| --- | --- | --- |
| 관리자 | 인계 전 APPROVED 예약 취소, 100% 환불 | 취소 불가 |
| 고객 | 인계 전 REQUESTED/APPROVED 예약 취소, 90% 환불 | 인계 전 취소 가능, 0% 환불·PG 환불 요청 없음 |

날짜 경계는 업무 시간대(기본 Asia/Makassar)다. 기존 결제 행에 `cancellation_requested_by_type`, `cancellation_requested_by_id`, `refund_percentage`를 저장한다. 클라이언트가 요청자·환불률을 지정할 수 없으며 과거 데이터는 추정하여 채우지 않는다.

로컬 코드 반영 범위:

- 결제 기한은 최초 승인+72시간과 렌탈 시작 중 빠른 시각. 확정 예약의 저장된 견적을 사용하고 취소 정책에 맞춰 FCM 문구를 수정했다.
- 지점 생성 시 발급한 일회성 초대코드 가입은 해당 지점의 대표관리자(rental_primary_admin)로 즉시 ACTIVE이며 승인 요청을 만들지 않는다. 대표 이메일만 입력하면 해당 대표 지점의 일반관리자 가입 요청으로 승인 대기하며 승인 후 rental_manager가 된다. 상위 회사 권한은 부여하지 않는다.
- 차량 생성 시 외부 QR은 필수, 센서는 선택이다. 응답의 QR·센서 연결 상태를 구분한다.
- 관리자 고객 목록·상세·이력: `GET /nadreego/customers`, `GET /nadreego/customers/{customer_id}`, `GET /nadreego/customers/{customer_id}/history`. Bearer 인증, `spotMasterId` 조회 범위, 목록/이력 `page`·`pageSize` 페이지 방식이다. 일반 직원은 직접 소속 지점, 대표는 허용 하위 지점의 거래 고객만 조회한다. 연락처는 원천 데이터가 없어 null이며 여권·FCM·세션 정보는 노출하지 않는다.
- 지점 공통 알림: `GET /nadreego/notifications`, `GET /nadreego/notifications/unread-count`, `POST /nadreego/notifications/{notification_id}/read`. 목록/개수는 `shopId` 필수, 목록은 `page`·`pageSize`와 `isRead`·`eventType` 선택 필터다. 읽음은 직원 간 공통이며 반복 요청 시 최초 readAt을 유지한다. 예약·결제·환불·인계·반납 이벤트를 저장한다. 채팅은 활성화 후 app.chat_sync 작업으로 연결한다.
- `GET /nadreego/shop/profile` 전체 매장 조회, 기존 매장 수정에 대상 지점·주소/좌표·선택 정보 명시적 null 삭제를 추가했다. hierarchy에 회사·부모·작업 권한 정보를 추가했다. 지점 생성에 이메일·주소·좌표를 검증한다.
- 예약 시 위치를 저장하고 계약에 복사한다. 위치 없는 지점은 상품 조회를 유지하되 신규 예약만 제한한다. 기존 예약의 위치·금액은 매장 설정 변경으로 덮어쓰지 않는다.
- 지점 가격·배송 설정은 일반 직원의 직접 지점과 대표의 허용 하위 지점에 한정한다. 회사 공통 BASE 가격은 현재 테스트 값을 유지하며 회사별 운영 정책은 실데이터 이전 시 확정한다.
- 여권 업로드는 인계 필수 조건이 아니다. 기존 파일을 삭제하거나 신규 여권 기능을 추가하지 않았다.

추가 DB 변경은 [마이그레이션 안내](migrations/README.md)의 2026-10-12 항목을 따른다. 새 알림 테이블을 업무 트랜잭션에서 사용하므로 스키마 적용 없이 코드만 재시작하면 안 된다. 이전 전달 문서의 “추가 마이그레이션 없음”은 이번 변경에는 해당하지 않는다.

남은 작업(전체 완료로 판정하지 않음):

- 신규 채팅의 실제 Firebase 배포·연동, 공유 서버에서 직접 변경하는 소속/권한의 즉시 회수 연결은 남아 있다. 설정·운영 제한·검증은 [채팅 계약](chat/chat-contract.md)을 따른다.
- PG 상태 불명확 결제의 만료 전 확인, 뒤늦은 실제 결제·중복 청구의 자동 전액 환불, 실패 환불 자동 재시도·최종 실패 운영 재처리 보완. 기존 환불 처리를 이 요구사항 전체의 완료로 간주하지 않는다.
- 같은 장소의 위치 정정과 실제 이전을 구분하는 예약 위치 정정 계약·이력, 차량 QR 해시 조회 및 선택 센서 연결 계약(상단 최신 구현·정정 참조), 차량 이동/재배정 상세 시나리오 검증.
- 실제 공유 MySQL의 조직 생성 제약·중첩 지점 및 동시성 검증, 실제 Firebase·PayPal·탈퇴 후 문의/환불 연속성 인수. 기존 여권 파일 정리는 저장소·보존 범위를 확인한 별도 운영 절차가 필요하다.

수정된 API 스키마는 실제 라우터에서 OpenAPI로 생성한다. 2026-10-12 채팅 추가 후 로컬 테스트는 213개 통과, 9개 건너뜀(MySQL 6개, 별도 Firestore 에뮬레이터 3개)이다. Firestore 트랜잭션 3개는 별도 실행에서 통과했고 Rules 에뮬레이터 4개도 통과했다. 운영 전체 인수 완료를 뜻하지 않는다.

### 과거 진행 기록

- W00 실행·설정·DB 트랜잭션·인증·권한·테스트 기반 및 이번 범위의 마이그레이션 준비.
- W01·W02 기존 15개 경로와 관리자 가입 접수 1개 경로의 기본 기능 구현·로컬 검증을 완료했다. API 05 전화번호 암호문 저장을 위한 phone VARCHAR(200), API 23 소개·연락 이메일의 지점 컬럼 추가를 반영했으며 운영 DB에서는 승인된 컬럼·인덱스 적용 상태를 별도로 확인한다.
- W03~W08 차량·QR·가격·배송·예약·렌트·조회·PayPal 웹훅 라우터로 기존 관리자·조직 API 38개를 유지하고 관리자 가입 신청 1개를 추가했다. 나드리 고객 API 14개 경로(로그아웃·refresh GET 호환 포함 16개 메서드)는 별도 네임스페이스로 제공한다. 예약 요청·승인/거절·결제 기한·결제 확정의 FCM 발송과 활성 렌탈의 비식별 여권 이미지 업로드·보호 조회를 추가했으며 토큰은 계정별 현재 기기 값 1개를 기존 공유 DB에 저장한다. 예약·결제 응답에는 `shopId=spotMasterId`, `bookingId=reservationId` 매핑을 명시하고, 응답 유실 복구용 결제 상태 조회를 제공한다. 캘린더는 상태 필터가 없는 일반 요청에서 SQL로 차량 ID·페이지를 먼저 선별하고 상세 정보는 해당 페이지만 읽는다. 전체 로컬 테스트는 164개 통과, 6개는 별도 MySQL이 없어 건너뛴다.
- API 32·33의 신청 조회·승인·거절 구현과 `POST /nadreego/admin/signup` 가입 접수를 완료했다. 가입 API는 RiderLog 호환 `MSP_ADMIN` 계정을 만들고 대표 이메일·초대코드로 지점을 검증한 뒤 REQUESTED 신청만 저장한다. 승인 전에는 렌탈 role/scope를 부여하지 않는다. 하위지점 생성은 `MSP_SPOT_RENT.invite_code`를 발급하고 성공한 가입 신청에서 소비한다.
- 렌탈 사용자 영역은 MSP_DRIVER와 분리했다. MSP_RENTAL_USER는 uid_token을 기본키로 사용하고 name·gender·age·nationality를 보관하며, MSP_RESERVATION·MSP_RENTAL_CONTRACT도 uid_token으로 연결한다. 기존 legacy_user_code와 렌탈 영역의 driver_id는 003 마이그레이션에서 정리한다.
- 나드리 고객 앱의 UID 로그인·신규 사용자 생성, 1시간 access token 발급, 프로필 갱신, 렌탈 차량 가용성·가격 조회, 렌트 요청, PayPal 결제 주문·캡처, 진행·완료 렌트 목록 조회와 결제 전 예약 취소·고객 로그아웃 API를 구현했다. 관리자 앱에는 활성 렌탈의 비식별 여권 이미지 업로드·보호 조회를 추가했다. 고객 API 명세와 운영 전 확인 항목은 [사용자 API 설계](docs/nadri-user-api-design.md)에 별도로 정리했다. 관리자용 나드리고 API와 기존 RiderLog 운전자 API에는 영향을 주지 않는다.
- 정비 만료·승인 후 결제 기한 알림·PayPal 미결제 예약 만료·6개월 일별 재고를 `python -m app.jobs {maintenance|payments|inventory|all}`로 실행할 수 있다. PayPal Sandbox·FCM 서비스 계정·Redis·SMTP·MFA·앱 흐름·기존 서버 회귀는 운영 환경에서 별도로 확인해야 한다. 테스트 통과는 코드·로컬 검증 결과이며 외부 서비스 통합 완료를 뜻하지 않는다.

상세 진행표·제한사항·검증 결과: [W00~W02 구현 기록](docs/w00-w02-implementation.md). 전체 범위: [API 작업 구분](docs/api-work-groups.md).

<a id="availability-performance"></a>

## 예약 가능 차량 조회 최적화 (2026-11-30)

서버 적용과 관련 검사·실제 조회 결과는 [2026-11-30 서버 검증 기록](docs/availability-server-verification-2026-11-30.md)에 정리했다. 아래 전체 회귀 수치는 코드 작성 당시 로컬 실행 이력이며 이번 서버에서는 지정한 관련 검사 56개를 실행했다.

대상은 POST `/api/v1/nadree/rental/availability`다. 기존 cc 범위·날짜·배송 입력, 성공/오류 응답·HTTP 상태·가격 옵션·이미지 정보·가용 여부 판단을 유지한다. OpenAPI 전체 비교에서 **105경로/111메서드가 변경 없이 동일**하다. 프론트의 요청 생성과 응답 파서는 그대로 사용할 수 있다. DB 마이그레이션·새 env·라이브러리·Firebase 배포는 필요하지 않다.

활성 계약·지점 설정을 묶어 읽고, 해당 지점들이 실제 보유한 활성 모델만 cc 범위로 조회한다. 보유 차량·상태·전체 관련 계약·예약 점유·회수 보호·요금과 배송 지역을 한 번씩 읽는다. 가격 옵션별 배정 판단은 계속 따로 실행하며 예약 날짜 범위를 임의로 잘라 배정에 필요한 다른 예약을 누락하지 않는다. 현재 대여/정비 중이어도 요청 날짜에 사용 가능하면 후보에 남는다. 조회 데이터는 한 요청 안에서만 재사용한다. 예약 생성·승인의 잠금과 최신 데이터 재검사는 기존 경로를 사용한다.

로컬 격리 DB에서 변경 전 응답을 저장한 뒤 BASE/BASIC/PREMIUM·cc 범위·배송·주소 누락·미래/조기 반납·정비·간편대여·연체·회수 보호·REQUESTED 점유·시작한 인계·중복 소속·상태 불일치·폐점 중 지점을 비교했다. **16개 상황의 HTTP 상태와 전체 응답 JSON이 동일**하다. 대표 데이터(4개 활성 지점·차량 4대·카탈로그 모델 3개)는 **SELECT 63→10회**이며 미보유 모델 50개 또는 보유 모델 5개를 추가해도 10회를 유지한다. 실제 서버 지연 감소율이나 부하 한계는 이 검사로 확정하지 않는다.

최종 로컬 전체 회귀는 `.venv/bin/python -m pytest -q`로 **1,018 passed / 23 skipped / 14 warnings**, 실패 0이다. 격리 MySQL 등 조건을 충족하지 못한 검사는 통과로 집계하지 않았다. 경고는 기존 TestClient 의존성 및 채팅 푸시 테스트의 Google 인증 모의 세션 정리에서 발생했다. 전후 응답·조회 횟수·다음 요청의 최신 가격/재고 반영·성공/실패 로그 검증은 `tests/test_availability_optimization.py`에 있다. 기존 오류 코드 316종은 유지하고 같은 소속 오류 검사의 새 위치를 오류 목록에 추가했다.

API 로그의 `availability_search`는 `outcome`, `total_ms`, `sql_count`, `sql_ms`, `assignment_count`, `assignment_ms`, `items`를 기록한다. `total_ms`는 핸들러 내 조회·판단 시간이며 응답 직렬화·전송/클라이언트 시간은 제외한다. SQL 횟수/시간은 해당 요청 연결의 실행문 기준이고 별도 연결의 최초 스키마 반영 조회는 제외한다. SQL 시간은 커서 실행 기준이며 결과 전송·가공 전체 시간은 total_ms에 포함된다. 요청 내용·SQL 본문·인증값·고객 개인정보는 기록하지 않는다. 가격 옵션 수·유효 인계 잠금/배송 선택에 따라 조회/판단 횟수는 달라질 수 있다. 입력 검증이나 DB 의존성 단계에서 핸들러 진입 전에 거절된 요청은 이 로그 대상이 아니다.

서버에서 최신 커밋을 pull한 뒤 기존 API 서비스를 재시작한다. 실제 서비스 이름이 `nadree-api.service`라면:

```bash
cd /srv/nadree-api
.venv/bin/python -m pytest tests/test_availability_optimization.py tests/test_pending_reservation_approval.py tests/test_rental_v2_changes.py tests/test_pricing_batch.py tests/test_nadri_flow.py -q
sudo systemctl restart nadree-api.service
sudo journalctl -u nadree-api.service --since '10 minutes ago' --no-pager | rg 'availability_search'
```

서버 테스트는 기존 실행 계정/테스트 환경에서 실행하고, SQL 반영이나 실제 예약 생성 없이 조회 요청의 결과·로그부터 비교한다. 운영 MySQL 실행 계획·실제 데이터 응답시간·동시 부하는 별도 검증 항목이다. 문제가 생기면 배포 전 커밋으로 코드를 복구하고 서비스를 재시작한다. 이 변경에 따른 DB 복구는 없다.

프론트 담당 확인 항목: 같은 조건의 진행 중 요청은 합쳐 처리하고, 화면 진입·필터 변경의 중복 호출을 확인한다. 조건 변경 시 이전 응답이 최신 화면을 덮어쓰지 않게 하고, 성공·HTTP 오류·네트워크 실패·시간 초과·취소 모두에서 해당 요청의 로딩을 종료한다. 과거 요청의 종료가 새 요청의 로딩을 끄지 않도록 현재 요청을 구분한다. 빈 목록은 정상 완료로 처리하고 오류 시 즉시 무한 재시도하지 않는다. 앱 소스가 이 저장소에 없어 해당 변경과 실기기 검증은 프론트에서 진행한다.

## 고객·관리자 예약 목록 조회 최적화 (2026-12-03)

고객 `GET /api/v1/nadree/rental/ongoing`과 관리자 `POST /nadreego/booking/select`의 항목별 결제·인계 조회를 줄였다. 고객은 기존 순서와 총건수를 유지하면서 페이지를 먼저 선택한 뒤 해당 항목의 최신 결제·최초 승인 시각·인계를 일괄 조회한다. 관리자는 기존 DB 페이지·필터·정렬을 유지하고, 이미 검증된 관리자·인계·차량·요금·배정 입력과 이미지 서명 결과를 같은 요청 안에서 재사용한다. 고객 완료 목록·로그인 응답과 관리자 대시보드도 공유 읽기 경로를 사용한다.

기존 응답 필드·권한·금액/보증금·인계 선택·차량 이미지 우선순위는 유지한다. 고객과 관리자의 결제 선택 우선순위는 각각 기존 규칙을 보존한다. 요청 사이의 캐시는 없으며 실제 승인·렌트 시작의 최신 데이터 재검사·잠금은 그대로다. DB 마이그레이션·env·추가 의존성·Firebase 변경은 필요 없다. 변경 전후 격리 응답 비교·관련 회귀·성능 측정과 서비스 반영 여부는 [검증 기록](docs/booking-list-optimization-verification-2026-12-03.md)을 따른다.

관련 격리 회귀 **180 passed**, HTTP 35개와 OpenAPI 전체 동일, 새 결제 SQL의 격리 MySQL 검사 10개 경우를 통과했다. 동일 SQLite 데이터의 50건 목록은 고객 **158→32ms / SQL 248→9회**, 관리자 **132→48ms / SQL 176→26회**다. 사용자 승인 후 **2026-12-03 06:54:48 UTC**에 `nadree-api.service`를 재시작해 반영했으며, 로컬·공개 health/live·health/ready·Swagger·OpenAPI HTTP 200과 **105경로/111메서드**를 확인했다. 실제 업무 조회·앱 화면의 속도는 별도 미검증이다.

<a id="web-release-2026-12-01"></a>

## 2026-12-01 웹 출시 요청 보완

서버 적용과 실제 Redis·신뢰 프록시·이미지 권한 복구 결과는 [2026-12-01 서버 검증 기록](docs/web-release-server-verification-2026-12-01.md)에 정리했다. [프론트 전달 문서](docs/frontend-web-release-handoff-2026-12-01.md)에 실제 GET 200 복구·응답/오류 처리·연동 확인 순서를 수록했다. 아래 로컬 회귀와 이미지 미확인 표시는 코드 작성 당시 근거이며, 실제 확인 결과와 미검증은 서버 기록을 우선한다.

[프론트 요청 원본](../BACKEND_INTEGRATED_HANDOFF-2026-12-01.md)을 기준으로 기존 API의 자원 보호와 신청 가능 여부를 보완했다. 이번 웹은 `deliveryRequested=false`로 매장 픽업/반납만 사용한다. 기존 앱 배송 기능과 `minCc/maxCc` 양 끝 포함·null 상한 없음 계약은 유지한다. 배송 목록 API 추가와 DB 변경은 없다.

- 일반 예약: 발리 현지 오늘/과거 시작일은 조회 항목을 `canRequest=false`, `cannotRequestReason=RESERVATION_START_PASSED`로 반환한다. 그 외 날짜에서 지점 위치가 없으면 `SHOP_LOCATION_REQUIRED`다. 기존 일반 예약 신청은 같은 날짜에 HTTP 409로 거절하며 예약/인계/렌트/결제 행을 만들지 않는다. 현장 당일렌트는 전용 API로 계속 처리한다. 조회 결과는 예약 확정이 아니며 요청 시 최신 재고·가격·잠금을 다시 검사한다.
- 공개 조회 보호: DB 연결을 얻기 전에 기존 Redis에서 요청률과 IP/전체 동시성을 원자적으로 검사한다. 한 Redis를 공유하는 API 프로세스들에 공통 적용되며, 초과는 기존 오류 JSON `{"status":"fail","errorCode":"RATE_LIMITED"}`와 HTTP 429·`Retry-After` 초를 반환한다. 요청률 초과는 남은 분당 제한 창의 초, 동시성 초과는 1초를 안내한다. Redis 미설정/장애는 기존 `RATE_LIMIT_NOT_CONFIGURED`/`RATE_LIMIT_UNAVAILABLE` 503으로 거절한다. `availability_admission` 로그에 거절 종류를 기록하며 IP·인증값은 기록하지 않는다.
- DB/처리 보호: 이 조회 연결의 읽기 SELECT에만 MySQL `MAX_EXECUTION_TIME` 힌트를 붙인다. 별도 세션/서버 설정을 바꾸지 않으며 다음 요청에는 남지 않는다. MySQL 실행 시간 초과와 조회 처리 예산 초과는 기존 `AVAILABILITY_CHECK_TIMEOUT` 503으로 반환한다. 처리 예산은 SQL·배정 단계 경계와 완료 시 확인하고 남은 예산을 배정 계산에 전달한다. 네트워크 장애나 결과 전송까지 강제 종료하는 HTTP 전체 시간 제한은 아니다. 동시성 임대는 정상 종료 시 해제하고 비정상 종료 시 60초 후 정리한다.

초기 제한값은 실제 정상·공유 IP 부하를 측정한 확정 정책이 아니다. 서버 관측 후 아래 기존 Settings/env 입력으로 조정한다. 새 값을 입력하지 않아도 기본값이 적용되며 기존 Redis 연결 설정을 사용한다.

| env | 기본값 | 의미 |
| --- | ---: | --- |
| NADREE_AVAILABILITY_REQUESTS_PER_MINUTE | 120 | 같은 IP의 분당 검색 시도 |
| NADREE_AVAILABILITY_PER_IP_CONCURRENCY | 4 | 같은 IP의 진행 중 검색 |
| NADREE_AVAILABILITY_TOTAL_CONCURRENCY | 8 | Redis를 공유하는 전체 API 프로세스의 진행 중 검색 |
| NADREE_AVAILABILITY_QUERY_TIMEOUT_MS | 2000 | 읽기 SELECT 실행 제한(ms) |
| NADREE_AVAILABILITY_REQUEST_TIMEOUT_SECONDS | 15 | 조회 처리 예산(초) |

앞단 프록시가 있다면 기존 Nginx/로드밸런서/Uvicorn의 신뢰 프록시 설정이 실제 고객 IP를 ASGI client에 전달하는지 확인해야 한다. 앱은 임의 `X-Forwarded-For` 헤더를 직접 신뢰하지 않는다. 서버 앞단의 기존 제한과 Redis 전용 계정의 EVAL/TIME/INCR/TTL/EXPIRE/ZADD/ZCARD/ZREM/ZREMRANGEBYSCORE 권한도 함께 확인한다. 일반 예약/결제 등 다른 경로에는 이 조회 제한을 적용하지 않는다.

이미지 응답은 `modelImageKey=저장 값`, `modelImageUrl=표시 HTTPS URL`을 유지한다. 키 없음·잘못된 키·S3 설정/서명 실패 시 URL은 null이다. S3 URL의 기본 유효기간은 900초이며 IAM 임시 자격증명이 먼저 만료하면 더 일찍 만료될 수 있다. 같은 API를 다시 조회해 새 URL을 받고 URL을 디코딩·재조합하지 않는다. URL 발급만으로 객체 존재/GetObject 권한까지 검증하지 않으며 일반 조회 중 S3 원격 확인 요청을 추가하지 않았다.

실제 이미지 403은 서버 역할·객체 키·리전·버킷/KMS 정책·임시 자격증명·서버 시각을 확인해야 한다. 아래 명령은 이미지 키가 있는 활성 모델 최대 2개를 SELECT하고 API와 같은 S3 서명 방식으로 즉시 GET한다. 객체 지문·모델 ID·HTTP 상태·S3 오류 코드·Content-Type만 출력하며 서명 URL/인증정보/오류 원문은 출력하지 않는다. DB/객체/IAM 변경은 없고 임의 외부 HTTPS 저장 값은 서버에서 조회하지 않는다.

```bash
sudo -u ec2-user -H bash -lc '
cd /srv/nadree-api
.venv/bin/python -m app.image_check --limit 2
'
```

대상 모델이 없으면 통과로 처리하지 않는다. 특정 모델은 `--model-id 모델ID`를 추가한다. `AccessDenied`는 역할·버킷·KMS 정책 및 정확한 객체 키를, `ExpiredToken`은 임시 자격증명을, `SignatureDoesNotMatch`/`RequestTimeTooSkewed`는 리전·원문 URL·서버 시각을 확인한다. 403은 누락 객체가 접근 거부처럼 보이는 경우도 있어 권한 문제로만 단정하지 않는다. SDK 서명 방식 자체의 결함은 현재 확인되지 않았으며, 서버 즉시 GET 성공과 실제 브라우저/WebView 표시 성공을 각각 기록해야 한다. 이번 로컬 진단 테스트는 합성 응답 분류만 검증했으며 운영 S3 접근 성공의 근거가 아니다.

서버 적용은 코드 갱신·API 재시작 후 기존 조회 조건으로 응답/SQL 10회 유지·429/Retry-After·동시 제한·정상 공유 IP 요청·발리 자정 경계·현재 MySQL 실행 제한을 확인한다. 기존 이미지 2개의 실제 GET과 외부 브라우저/WebView 검증은 미완료다. 기존 서명 URL이나 인증정보를 결과 문서에 넣지 않는다. 인덱스는 기존 예약/차량 소속 조회용 인덱스의 실행 계획을 확인하고, 별도 인덱스 생성이나 요청 간 재고 캐시는 이번 변경에 추가하지 않았다.

최종 로컬 전체 회귀는 **1,051 passed / 23 skipped / 14 warnings**, 실패 0이다. 경고는 기존 TestClient 의존성과 Google 인증 모의 세션 정리에서 발생했다. 전후 16개 응답·대표 SQL 10회 유지와 기존 가격/예약 검사, 발리 자정·당일 거절 후 예약/인계/렌트/결제 행 0개, 429/Retry-After와 거절 시 DB 접근 0회, Redis 공유 동시성·만료 임대·실패 시 해제, 조회 처리 예산과 SQL 힌트 적용/해제를 검증했다. SQL 힌트 검사는 SQLite가 허용하는 주석의 생성/범위 확인이며 실제 MySQL의 강제 취소·잠금 대기는 서버에서 검증한다. 이미지 진단은 합성 HTTP 200/403/404/만료·네트워크 실패·비이미지 분류와 명령 실행 시 SDK/HTTP 로그의 비밀값 비노출을 확인했다. 실제 S3/IAM·브라우저 접근을 검증한 결과가 아니다. OpenAPI **105경로/111메서드/131스키마**, 엑셀 통합/개별 시트와 예시 스키마 일치 및 오류 소스/해시를 확인했다. 기존 REST 오류 정의316종은 유지하며 CLI 진단 태그는 별도 범위다.

프론트는 기존 요청/응답 필드를 유지하고 `canRequest/cannotRequestReason`을 표시한다. 429에서는 Retry-After 이후 사용자의 재시도나 지연 재시도를 제공하며 성공·오류·취소 모두에서 현재 요청의 로딩을 끝낸다. 접수 여부가 불명확한 기존 예약은 자동 재전송하지 않는다. API 자동화 검사에만 test extra의 fakeredis/Lua가 필요하고 런타임 추가 라이브러리는 없다.

## 실행

이 폴더를 작업 디렉터리로 사용한다. `.venv`는 기존 서버와 공유하지 않는다.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8008 --no-access-log
```

- Swagger UI: <http://127.0.0.1:8008/docs> (운영: <https://na-dree.com/docs>)
- ReDoc: <http://127.0.0.1:8008/redoc>
- 실행 확인: <http://127.0.0.1:8008/health/live>

FCM 토큰은 앱이 전달한 현재 기기의 최신 값 1개를 계정별로 저장한다. 예약·결제 확정 알림은 해당 지점에 직접 연결된 활성 관리자에게, 승인·거절·기한 알림은 고객에게 DB 트랜잭션 커밋 뒤 기존 FCM Firebase 프로젝트로 발송한다. 고객 인증·채팅도 같은 프로젝트를 사용하고 차량 위치 Firebase만 별도 프로젝트로 분리한다. 동일 토큰은 한 번만 발송한다. 발송 장애는 업무 API를 실패시키지 않으며, 일시 오류는 프로세스 내부에서 최대 5회·1시간 범위로 제한 재시도한다. 로그아웃에 현재 기기의 `X-FCM-Token`을 보내 저장값과 일치하면 토큰을 삭제하고, 헤더가 없으면 유지한다. 알림 큐 테이블이나 Firebase 데이터베이스는 사용하지 않는다.
- 의존 서비스·스키마 확인: <http://127.0.0.1:8008/health/ready>
- 실제 라우터에서 생성되는 OpenAPI JSON: <http://127.0.0.1:8008/openapi.json>

8008 포트를 다른 프로세스가 사용하면 빈 포트로 변경한다. 설정 없이도 개발 서버와 문서 화면은 열리지만 업무 API는 503으로 차단된다. 샘플 DB·로그인 계정을 운영 앱에 자동 생성하지 않는다.

`.env.example`의 항목을 환경 변수 또는 이 폴더의 비공개 `.env`로 설정한다. DB URL은 `mysql+pymysql://USER:PASSWORD@HOST:3306/DB?charset=utf8mb4` 형식이다. 실제 비밀값을 이 문서·엑셀·소스에 넣지 않는다.

| 설정 | 용도 |
| --- | --- |
| `NADREE_DATABASE_URL` | 기존 스키마와 승인된 렌탈 확장이 적용된 MySQL |
| `NADREE_REDIS_URL` | 서버 간 공통 요청 제한. 운영 환경에서는 인증·TLS 적용 |
| `NADREE_JWT_SECRET` | 새 서버 전용 무작위 서명 키, 최소 32바이트 |
| `NADREE_BUSINESS_TIMEZONE` | 기본 `Asia/Makassar` |
| `NADREE_FIELD_ENCRYPT_KEY` | 기존 전화번호 암호화와 호환되는 Fernet 키. 평문 대체 금지 |
| `NADREE_PAYPAL_*` | Sandbox/Live 환경, Client ID·Secret, Webhook ID, Merchant ID. 비공개 환경변수로 주입 |
| `NADREE_FCM_*` | FCM 발송·고객 인증·채팅용 기존 Firebase 서비스 계정. 차량 위치용 `NADREE_LOCATION_FIREBASE_*`와 분리 |
| `NADREE_FIRESTORE_PROJECT` / `NADREE_LOCATION_FIREBASE_*` | 차량 위치 조회용 Firestore 프로젝트·서비스 계정. 위치 어댑터는 `driving/{sensor_code}` 문서의 `g.geopoint`를 읽으며 FCM 발송 프로젝트와 분리하며, 서비스 계정이 없으면 ADC/workload identity를 사용 |
| `NADREE_SMTP_*` | 임시 비밀번호 메일 발송. 인증서 검증을 하는 STARTTLS 또는 SSL |
| `NADREE_ENV` | `development`, `test`, `production` |

JWT 키·issuer·audience는 기존 서버와 분리한다. 전화번호 키는 공유 데이터와의 호환성이 필요하므로 배포 환경에서 안전하게 주입한다. 기존 `.env` 전체를 복제하지 않는다.

## S3 이미지 설정

같은 AWS 계정의 비공개 S3 일반 목적 버킷과 EC2 IAM 역할을 사용하는 기준이다. 서버는 읽기만 하며 사진은 운영자가 S3 콘솔에서 업로드한다. 이 변경은 업로드 API나 AWS 리소스를 생성하지 않는다.

1. **S3 → 버킷 만들기**에서 일반 목적 버킷을 생성한다. `nadreeVehicleImg`는 대문자가 있어 사용할 수 없고 `nadree-vehicle-img`는 예시 이름이다. 이미 사용 중이면 다른 고유한 소문자 이름을 선택하고 아래 정책·env에도 실제 이름을 사용한다. AWS 리전은 EC2와 같은 리전을 권장하며 **실제 버킷 리전**을 기록한다. 서울은 `ap-northeast-2`다. Firebase 리전과 별도다.
2. **객체 소유권: ACL 비활성화**, **모든 퍼블릭 액세스 차단: 켜짐**, **기본 암호화: SSE-S3**를 사용한다. 버킷 공개·정적 웹 사이트 호스팅 설정은 필요 없다.
3. 버킷에 `models`와 `vehicles` 폴더를 만들고 사진을 업로드한다. 예를 들어 `models/honda/vario-125.jpg`, `vehicles/차량ID/front.jpg`다. 객체의 Content-Type을 실제 파일에 맞게 `image/jpeg`, `image/png`, `image/webp` 등으로 설정한다. 키는 대소문자·하위 경로까지 정확히 일치해야 한다.
4. **EC2 → 인스턴스 → 보안 → IAM 역할**에서 현재 역할을 연다. **IAM → 해당 역할 → 권한 추가 → 인라인 정책 생성 → JSON**에 [이미지 읽기 정책](deployment/s3-image-read-policy.json)을 붙여 넣는다. 정책의 두 버킷 이름을 실제 이름으로 바꾼다. 이 정책은 이미지 두 경로에만 `s3:GetObject`를 허용한다. 기존 SSM 등 권한을 유지한다. EC2 역할이 없다면 신뢰할 서비스 EC2로 역할을 만든 뒤 **인스턴스 → 작업 → 보안 → IAM 역할 수정**으로 연결한다. 이 읽기 정책은 콘솔 업로드용 권한과 별개다.
5. 서버 `/srv/nadree-api/.env`에 아래 세 값을 설정한다. 리전 예시는 서울이므로 다른 리전에 만들었다면 반드시 변경한다. 액세스 키·시크릿 키를 추가하지 않고 EC2 역할의 임시 자격 증명을 사용한다.

```dotenv
NADREE_S3_IMAGE_BUCKET=nadree-vehicle-img
NADREE_S3_IMAGE_REGION=ap-northeast-2
NADREE_S3_IMAGE_URL_TTL_SECONDS=900
```

기존 이미지 컬럼에 **버킷 내부 객체 키**를 저장한다. `s3://…`, 버킷 이름, 콘솔 URL, 만료되는 서명 URL을 저장하지 않는다. 기존 스키마를 그대로 사용하며 마이그레이션은 없다. 아래는 운영자가 실제 ID와 업로드 키를 확인한 뒤 실행할 예시이며 자동 실행하지 않는다. 기존 Star Pickers 모델 시드는 이미지가 NULL이므로 사진 업로드만으로 연결되지 않는다.

```sql
UPDATE MSP_VEHICLE_MODEL
SET model_image_key = 'models/honda/vario-125.jpg'
WHERE model_id = 'SPCAT-HONDA-VARIO-125';

UPDATE MSP_RENTAL_VEHICLE
SET vehicle_image_key = 'vehicles/실제차량ID/front.jpg'
WHERE vehicle_id = '실제차량ID';
```

새 코드를 pull한 후 서비스 실행 계정 기준으로 의존성을 설치하고 API를 재시작한다. 현재 서비스 이름이 `nadree-api.service`인 경우:

```sh
sudo -u ec2-user -H /srv/nadree-api/.venv/bin/python -m pip install -r /srv/nadree-api/requirements.lock
sudo systemctl restart nadree-api.service
sudo systemctl status nadree-api.service --no-pager
```

| 조회 | 이미지 필드 |
| --- | --- |
| `POST /nadreego/brand` | `vehicle[].modelImageKey` / `modelImageUrl` |
| `POST /nadreego/vehicle/select` | `items[].modelImageKey` / `modelImageUrl`, `items[].vehicle.vehicleImageKey` / `vehicleImageUrl` |
| `POST /nadreego/main/calendar` | `items[].vehicleImageKey` / `vehicleImageUrl` |
| 관리자 QR·예약·홈의 차량 객체 | `vehicleImageKey` / `vehicleImageUrl` |
| 고객 availability·예약/렌트 내역·QR의 모델 객체 | `modelImageKey` / `modelImageUrl` |

**현재는 임시 테스트 모드다.** `NADREE_IMAGE_RESPONSE_TEST_SWAP=true`이면 위 쌍의 값만 서로 교환해 Key 필드에 URL, Url 필드에 저장 키가 들어간다. 아래 설명은 기본값 false인 정상 모드 기준이다. 차량 등록 입력은 교환하지 않으며 임시 응답의 서명 URL을 등록용 키로 재사용하지 않는다.

앱·웹은 URL 필드를 이미지 주소로 사용한다. 기존 필드명은 유지하며, 관리자 차량 객체의 `vehicleImageKey`·`vehicleImageUrl`은 **차량 자체 사진 우선, 없으면 모델 사진**으로 같은 선택 이미지를 반환한다. 차량이 정해진 고객 QR·예약·렌트 응답은 기존 `modelImageKey`·`modelImageUrl` 필드에 같은 우선순위를 적용한다. 고객 기록은 실제 계약 차량→배정 차량→현장 신청의 지정 차량 순서로 확인하고, 차량이 미정이면 모델 사진을 사용한다. 브랜드 카탈로그·예약 가능 모델·관리자 목록의 별도 모델 이미지 필드는 모델 사진을 유지한다. 표시 선택으로 DB의 차량/모델 이미지 키를 변경하지 않는다. 기존 공개 HTTPS 키는 URL에도 그대로 반환한다. 모델 사진도 없으면 URL은 null이다. 비어 있지 않은 잘못된 차량 키·지원하지 않는 경로·S3 설정 누락·서명 실패는 기존처럼 URL만 null이고 조회는 유지한다. 객체가 원격에서 삭제된 경우를 감지하는 추가 조회는 하지 않는다. URL은 기본 900초(설정 가능 범위 60~3600초)이며 EC2 임시 자격 증명 만료에 따라 더 일찍 만료될 수도 있다. 만료되면 업무 API를 다시 조회한다. 조회 응답의 키는 선택된 표시 사진의 키이며, 차량 등록의 `vehicleImageKey` 입력에는 직접 올린 차량 사진 키만 사용한다. S3 URL이나 서명 쿼리를 로그·공유 문서에 기록하지 않는다.

URL 생성은 S3 객체 존재/권한을 조회하지 않는다. 실제로 이미지가 열리는지 GET으로 확인해야 한다. API에서 방금 받은 이미지 URL을 브라우저로 열거나, EC2에 AWS CLI가 있다면 다음 명령으로 역할·키 접근부터 검사한다. GET으로 서명한 URL에 `curl -I`의 HEAD를 보내지 않는다.

```sh
sudo -u ec2-user -H aws s3api get-object --bucket nadree-vehicle-img --key models/honda/vario-125.jpg --region ap-northeast-2 /tmp/nadree-model-test.jpg
```

웹에서 fetch/canvas 등으로 사진을 읽는 경우 **S3 → 해당 버킷 → 권한 → CORS**에 실제 프론트 origin을 추가한다. 단순 이미지 표시·네이티브 앱은 상황에 따라 CORS가 필요 없으며 FastAPI CORS와 S3 CORS는 별도다. 예시 origin은 실제 웹 주소로 교체한다.

```json
[
  {
    "AllowedOrigins": ["https://실제-프론트-도메인"],
    "AllowedMethods": ["GET"],
    "AllowedHeaders": ["*"],
    "MaxAgeSeconds": 3600
  }
]
```

로컬에서는 가짜 자격 증명으로 실제 SDK 서명·키 보존·오류 격리와 관리자/고객 응답을 검증한다. 실제 AWS IAM·객체 GET·브라우저 표시는 AWS 설정 후 별도 검증한다. AWS 공식 문서: [버킷 생성](https://docs.aws.amazon.com/AmazonS3/latest/userguide/create-bucket-overview.html), [버킷 이름](https://docs.aws.amazon.com/AmazonS3/latest/userguide/bucketnamingrules.html), [EC2 역할](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/iam-roles-for-amazon-ec2.html), [서명 URL](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-presigned-url.html), [S3 CORS](https://docs.aws.amazon.com/AmazonS3/latest/userguide/cors.html).

## 테스트와 DB 변경

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m app.migrate
```

테스트는 임시 SQLite 데이터를 사용한다. MySQL 동시성 테스트는 별도 설정 없으면 건너뛴다. `app.migrate`는 기본 읽기 전용 계획 조회이며, 누락된 렌탈 조회 복합 인덱스도 계획에 표시한다. **공유 운영 DB 변경은 승인된 SQL·적용 주체·백업 절차를 확인한 뒤에만** 실행한다. [마이그레이션 안내](migrations/README.md)를 먼저 확인한다.

## 정본과 파일

| 경로 | 역할 |
| --- | --- |
| [통합 문서](../rental-project-master.md) | 프로젝트·API·추가 DB·업무 규칙 |
| [검토 문서](../rental-api-review-decisions.md) | 사용자 결정과 남은 정책 |
| [엑셀 API 명세](<../나드리고 api 마무리.xlsx>) | 관리자·가입·나드리 고객 API의 표·JSON 예시 및 통합 목록 |
| [ERD SQL](../erdcloud-current-plus-rental.sql) | 시각화용, 운영 실행 금지 |
| `app/` | 새 서비스 코드, 기존 조직 URL도 직접 구현 |
| `tests/` | 단위·권한·롤백·선택 MySQL 동시성 테스트 |
| `migrations/` | 승인 범위의 실행 SQL과 적용 안내 |
| `docs/` | 구현 진행·의존성·검증 기록 |

서비스 시작 시 `create_all`이나 마이그레이션을 자동 실행하지 않는다. 기존 웹 권한을 넓히거나 관리자를 자동 배정하지 않는다. 실제 운영에서는 HTTPS, 접근 로그 비밀값 제외, 신뢰하는 프록시 범위, DB 권한·백업·마이그레이션 실행 주체를 별도로 설정한다.
