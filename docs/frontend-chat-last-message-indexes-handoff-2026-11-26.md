# 프론트 전달 — 관리자 채팅 lastMessageAt 정렬 인덱스

**2026-11-26 서버 적용·검증 완료.** 관리자 앱에서 현재 지점의 채팅을 `lastMessageAt` 최신순으로 조회할 수 있도록 신규 복합 인덱스 4개를 배포했다. 기존 운영 인덱스 11개를 보존했고 전체 15개가 READY다.

대상은 **Firebase 프로젝트 bail-472405 / Firestore (default) / chatRoomAccess / COLLECTION**이다. 적용 코드는 **27a78a7**, 서버 결과 문서는 **fde3f54**다. 신규 4개의 최초 READY 관측 시각은 **2026-11-26 03:51:07 UTC / 한국 12:51:07 / 발리 11:51:07**이며 내부 빌드 완료 시각을 뜻하지는 않는다. 아래 내용은 [서버 적용·검증 보고](chat-last-message-indexes-server-verification-2026-11-26.md)를 기준으로 작성했다. 이번 문서 작성에서 서버를 재배포하거나 새 업무 요청을 실행하지 않았다.

## 적용한 인덱스

| 조회 조건 | 정렬·필터 필드 | 인덱스 ID | 상태 |
| --- | --- | --- | --- |
| 지점 전체 대화 | shopId ASC → lastMessageAt DESC → __name__ DESC | CICAgNjaxJEK | READY |
| 유형 선택 | shopId ASC → kind ASC → lastMessageAt DESC → __name__ DESC | CICAgNjaxJEJ | READY |
| 상태 선택 | shopId ASC → status ASC → lastMessageAt DESC → __name__ DESC | CICAgOi36pgK | READY |
| 유형·상태 선택 | shopId ASC → kind ASC → status ASC → lastMessageAt DESC → __name__ DESC | CICAgOi36pgJ | READY |

정식 설정은 [chat/firestore.indexes.json](../chat/firestore.indexes.json)이다. 기존 updatedAt 기반 인덱스와 고객 앱용 인덱스, fieldOverrides를 보존했다. 앞선 로컬 작업에서 발생한 생성 권한 403은 승인된 기존 Firebase 배포 계정으로 적용해 해결했다.

새 REST API·SQL 마이그레이션·API 재시작·Functions/Rules 재배포·env/키/IAM 변경은 없다. `updatedAt` 갱신 로직도 유지한다. 관리자 목록은 아래 새 조회 계약을 사용한다.

## 관리자 앱 조회·페이지 처리

- 지점 조건은 **선택한 직접 소속 지점 하나의 shopId**로 제한한다.
- 정렬은 **lastMessageAt DESC → 문서 ID DESC**다. 페이지당 최대 50건을 조회한다.
- 다음 페이지에는 마지막 문서의 **원래 lastMessageAt 값과 문서 ID를 함께** 커서로 전달한다.
- kind/status의 전체 선택은 해당 where 조건을 생략한다.

| 화면 선택 | Firestore 조건 |
| --- | --- |
| Bookings | kind == booking |
| Inquiries | kind == inquiry |
| Open | status == open |
| Closed | status == read_only |

다음은 Web SDK 형태의 예시이며 다른 SDK에서도 같은 필터·정렬·커서 순서를 사용한다.

```javascript
import {
  collection, query, where, orderBy, documentId, limit, startAfter
} from 'firebase/firestore';

const filters = [where('shopId', '==', selectedShopId)];
if (selectedKind) filters.push(where('kind', '==', selectedKind));
if (selectedStatus) filters.push(where('status', '==', selectedStatus));

const constraints = [
  ...filters,
  orderBy('lastMessageAt', 'desc'),
  orderBy(documentId(), 'desc'),
  limit(50)
];
if (lastDocument) {
  constraints.push(startAfter(lastDocument.get('lastMessageAt'), lastDocument.id));
}
const roomsQuery = query(collection(db, 'chatRoomAccess'), ...constraints);
```

`lastMessageAt`의 명시적 null은 조회에 포함되며 메시지 시각이 있는 방 뒤에 정렬된다. null을 updatedAt·createdAt·현재 시각으로 대체하지 않는다. Timestamp는 원래 SDK 값을 사용하고 커서를 만들 때 초 단위 문자열 등으로 정밀도를 줄이지 않는다. 같은 시각에서도 문서 ID를 함께 사용해 중복·누락을 방지한다.

lastMessageAt 필드가 아예 없는 문서는 정렬 조회에서 제외된다. 이번 요청은 모든 방에 해당 필드가 있다는 가정으로 진행했고 과거 데이터 보완은 하지 않았다. 검증 지점의 운영 56개 방에는 필드 누락이 없었다. 지점·유형·상태를 바꿀 때 기존 목록과 커서를 초기화하고 새 조건의 첫 페이지부터 조회한다.

## 실제 운영 조회 결과

정상 백엔드 로그인 → 채팅 세션 발급 → Firebase custom token 교환으로 발급한 **실제 Firebase 사용자 ID 토큰**을 사용했다. 대표·일반관리자 각각 9개 조합에서 Firestore Rules가 적용되는 양성 페이지 요청 **총 38회 모두 200**이었다. 서비스 계정 Admin SDK의 별도 9개 조합과 결과 건수·순서를 대조했으며 두 검증을 구분했다. 채팅 messages/본문은 읽지 않았다.

| 유형 | 상태 | 대표관리자 | 일반관리자 |
| --- | --- | --- | --- |
| 전체 | 전체 | 56건 / 50+6 | 56건 / 50+6 |
| 전체 | Open | 4건 | 4건 |
| 전체 | Closed | 52건 / 50+2 | 52건 / 50+2 |
| Bookings | 전체 | 56건 / 50+6 | 56건 / 50+6 |
| Bookings | Open | 4건 | 4건 |
| Bookings | Closed | 52건 / 50+2 | 52건 / 50+2 |
| Inquiries | 전체 | 0건 | 0건 |
| Inquiries | Open | 0건 | 0건 |
| Inquiries | Closed | 0건 | 0건 |

조회 건수는 보고서의 승인된 검증 지점·시점 기준이며 다른 지점이나 이후 조회의 고정 기대값이 아니다. 각 조합에서 마지막 커서 뒤 결과가 비는 종료 조건까지 확인했다. 빈 종료 페이지를 화면에 추가하라는 의미는 아니다.

운영 56건은 **실제 시각 8건·명시적 null 48건·필드 누락 0건**이었다. null 그룹이 50건 페이지 경계를 넘는 상황에서 문서 ID DESC, 중복·누락 0건을 확인했다. 18개 역할/필터 조합 전부 별도 Admin SDK의 전체 결과 순서와 일치했다.

## 실제 접근 권한 확인

- 대표·일반관리자 각각 타 지점의 9개 조합, 총 **18개 모두 403 PERMISSION_DENIED**.
- 지점 조건 없는 전역 목록은 두 역할 모두 **403 PERMISSION_DENIED**.
- 무인증 조회도 **403 PERMISSION_DENIED**.
- 대표 답변 가능·일반관리자 답변 불가 멤버십은 유지했다. 이번 실제 시험에서는 메시지를 발송하지 않았다.

일반관리자도 본인 지점 채팅 내용을 읽을 수 있으며 답변 권한은 기존 대표관리자 제한을 유지한다. 권한 오류를 해결하기 위해 Rules나 App Check를 완화하지 않았다.

## 격리 검증과 남은 앱 확인

서버에서도 Firestore 에뮬레이터의 **TAP 24개 통과 / 실패·건너뜀 0개**를 확인했다. 상위 6개 검사와 하위 18개 조합을 포함한 수다. booking/inquiry × open/read_only의 440개 가상 방을 사용해 같은 시각·null 각 55개가 페이지 경계를 넘는 상황, 필드 누락 제외, 직접 쓰기 금지·이전 세션/다른 사용자 접근 차단을 검증했다. 이 결과를 운영 인덱스 빌드 증거로 사용하지 않았으며 운영 READY와 사용자 토큰 조회는 별도 확인했다.

수행한 범위에 미해결 실패는 없다. 아래 항목은 실제 운영 시험과 구분한다.

- 운영 Inquiries는 0건이었다. 문의 필터·권한·빈 결과는 실제 검증했고, 문의 데이터가 있는 정렬·페이지 경계는 격리 검증 근거다.
- 비null 동일 시각 그룹이 50건 경계를 넘는 조건과 lastMessageAt 필드 없는 문서 제외는 격리에서 확인했다. 운영 null 그룹의 페이지 경계는 실제 통과했다.
- 실제 iOS/Android 앱 화면·기기가 제공한 토큰·기기 App Check·푸시 수신은 이번 검증에 포함하지 않았다. 정상 발급 사용자 ID 토큰의 서버 REST 조회와 구분한다.

프론트는 실제 기기에서 로그인·채팅 연결 후 9개 필터 조합, 스크롤 추가 로딩, 지점/필터 전환 시 커서 초기화, null 시각 처리, 마지막 페이지 종료, 다른 지점 차단을 확인하면 된다. 새로운 시험 메시지나 과거 시각 보완 없이 현재 승인된 시험 데이터로 확인한다.

서버 시험에서 승인 관리자 로그인·채팅 세션 발급에 따른 세션/멤버십/푸시 토큰 문서 갱신은 있었다. 시험 계정 앱의 기존 세션이 끊겼다면 기존 로그인·채팅 세션 발급·Firebase 로그인 흐름으로 다시 연결하고 필요 시 FCM 등록을 갱신한다. 키 교체나 재배포는 필요 없다.

운영 방·메시지·읽음·예약 상태의 직접 수정, 과거 lastMessageAt 보완, 시험 메시지 발송은 하지 않았다. 상세 실행 근거와 미검증은 [서버 반영 문서](chat-last-message-indexes-server-verification-2026-11-26.md), 쿼리·권한의 전체 계약은 [chat/chat-contract.md](../chat/chat-contract.md)를 따른다.
