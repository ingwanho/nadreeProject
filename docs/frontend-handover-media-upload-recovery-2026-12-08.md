# 고객·관리자 앱 전달: 인계 사진·영상 업로드 상태와 복구

작성일: 2026-12-08 UTC. 확인 기준: 서버 코드 `5fd07df17b452b1dae9f6eb946e531a16a4777f7`.

기존 [인계 앱 전달 문서의 사진·영상 절](backend-branch-feedback-handoff-2026-11-24.md#네이티브-앱-사진영상)을 보완한다. 현재 구현된 계약의 설명이며, 새 API·필드·서버 설정을 추가하는 변경은 아니다. 이번 문서 작성에서 실제 업로드·앱 시험은 실행하지 않았다.

## 1. 앱이 조회할 값

DB의 `MSP_RENTAL_HANDOVER.media_state_json` 원문은 앱에 전달하지 않는다. 인계 상세의 **`item.media`**로 종류별 상태 요약을 받고, 완료된 파일의 표시 주소는 별도 **`GET /media`**로 받는다.

| 구분 | 고객 앱 기준 경로 | 관리자 앱 기준 경로 |
| --- | --- | --- |
| 인계 기준 경로 | `/api/v1/nadree/rental/handovers/{handover_id}` | `/nadreego/handovers/{handover_id}` |
| 상세·진행 상태 | 기준 경로 `GET` | 기준 경로 `GET` |
| 업로드 준비 | 기준 경로 + `/media/uploads` `POST` | 동일 접미 경로 `POST` |
| 업로드 확정 | 기준 경로 + `/media/uploads/{upload_id}/complete` `POST` | 동일 접미 경로 `POST` |
| 완료 자료의 표시 주소 | 기준 경로 + `/media` `GET` | 동일 접미 경로 `GET` |

위 API는 기존 백엔드 인증을 사용한다. S3 직접 전송에는 준비 응답의 주소·폼 필드를 사용한다.

### 상세 응답 예시

아래는 가상 파일 정보로 작성한 **상세 응답의 일부**다. 실제 상세에는 다른 인계 필드도 있다.

```json
{
  "status": "success",
  "item": {
    "personalDataStatus": "AVAILABLE",
    "personalDataExpiresAt": null,
    "media": {
      "vehicleVideo": {
        "required": true,
        "status": "READY",
        "contentType": "video/mp4",
        "sizeBytes": 1048576,
        "durationSeconds": 8.5
      },
      "extraPhoto": {
        "required": true,
        "status": "UPLOADING",
        "contentType": "image/jpeg",
        "sizeBytes": 102400,
        "durationSeconds": null
      },
      "passportPhoto": {
        "required": false,
        "status": "NOT_UPLOADED",
        "contentType": null,
        "sizeBytes": null,
        "durationSeconds": null
      },
      "driverLicensePhoto": {
        "required": false,
        "status": "SKIPPED",
        "contentType": null,
        "sizeBytes": null,
        "durationSeconds": null
      }
    }
  }
}
```

`item.media`에는 `uploadId`, `clientFileId`, S3 객체 키, 업로드 주소·폼 필드가 없다. 상세만 재조회해서 미완료 업로드 식별자를 복원할 수 있다고 가정하지 않는다.

### 자료 종류·업로드 주체

| 준비 요청 `kind` | 상세 `item.media`의 키 | 업로드 주체 | 조건 |
| --- | --- | --- | --- |
| `VEHICLE_VIDEO` | `vehicleVideo` | 본인 고객 | 필수, MP4, 50 MiB 이하, 실제 길이 0초 초과·10초 이하 |
| `EXTRA_PHOTO` | `extraPhoto` | 해당 인계 담당 관리자 | 필수, 고객이 차량 옆에 서 있는 사진 |
| `PASSPORT_PHOTO` | `passportPhoto` | 해당 인계 담당 관리자 | 선택 |
| `DRIVER_LICENSE_PHOTO` | `driverLicensePhoto` | 해당 인계 담당 관리자 | 선택 |

사진은 JPEG·PNG·WebP, 10 MiB 이하로 보낸다. MIME은 `image/jpeg`, `image/png`, `image/webp`, 영상은 `video/mp4`다. 확장자·선언 MIME만 바꿔 보내면 안 되며 서버가 실제 파일을 검사한다. 사진 장면 자체는 자동 판별하지 않는다.

## 2. 상태의 의미

| `status` | 서버가 보장하는 의미 | 앱 처리 |
| --- | --- | --- |
| `NOT_UPLOADED` | 해당 슬롯의 업로드 준비 기록이 없음 | 필요한 자료 촬영·선택 |
| `UPLOADING` | 업로드 준비 기록이 있음 | 앱의 S3 전송·완료 요청 기록과 함께 복구 판단 |
| `READY` | 서버 complete의 파일 검증·확정 저장이 완료됨 | 해당 슬롯 업로드 완료로 표시 |
| `SKIPPED` | 관리자가 선택 서류 사진을 생략 처리함 | 선택 자료 생략 표시 |
| `DELETED` | 보관 정책·탈퇴 등에 따라 자료 접근이 차단됨 | 재업로드·무한 조회 대신 보관 정책 안내 |

**S3 전송 성공만으로 `UPLOADING`이 `READY`로 바뀌지 않는다.** 서버의 complete가 성공해야 한다. `UPLOADING`에는 전송 전·실패·S3 저장 후 complete 전·완료 요청 실패가 모두 포함될 수 있다. 별도의 `FAILED` 상태는 없다.

상세 조회와 `GET /media`는 매번 S3 존재 여부를 검사하는 API가 아니다. `DELETED`도 모든 S3 버전의 물리 삭제가 끝났다는 증거로 쓰지 않는다. 개인정보 접근 차단이 외부 정리보다 먼저 적용될 수 있다.

`GET /media`는 조회 가능한 `READY` 자료만 `items`로 반환한다. `items: []`만으로 업로드 실패를 단정하지 않는다. 함께 받은 `personalDataStatus`가 `EXPIRED`·`DELETED`·`UNAVAILABLE`이면 HTTP 200이어도 자료가 숨겨진 상태이므로 재업로드로 해결하려 하지 않는다. [자료 보관·조회 정책](rental-history-privacy-2026-12-04.md)도 함께 적용한다.

## 3. 정상 업로드 순서

1. 최신 인계 상세와 본인 역할·담당자를 확인한다. 고객은 폼 제출 후, 서명 완료 전에 영상을 올린다. 관리자는 담당자 선점 후, 검토 확정 전에 사진을 올린다. 종료·취소된 인계에는 새 업로드를 시도하지 않는다.
2. 압축·영상 변환을 먼저 끝내고, 실제 전송할 파일의 MIME·바이트 수를 확정한다. 같은 시도 도중 파일을 바꾸지 않는다.
3. 아래 형식으로 업로드 준비를 요청하고 반환된 `uploadId`와 임시 전송 정보를 보관한다.

   ```json
   {
     "clientFileId": "photo_20261208_001",
     "kind": "EXTRA_PHOTO",
     "contentType": "image/jpeg",
     "sizeBytes": 102400
   }
   ```

   `clientFileId`는 16~64자의 소문자 영문·숫자·`_`·`-`이며, 같은 파일 업로드 의도의 재시도 동안 유지한다. 예시 크기는 가상 값이므로 실제 파일 크기로 대체한다.

4. 준비 응답의 `upload` 형태를 구분한다.

   | 응답 형태 | 필드 | 처리 |
   | --- | --- | --- |
   | 새 업로드 또는 미완료 업로드 재준비 | `uploadId`, `kind`, `method`, `url`, `fields`, `expiresAt` | 반환된 주소로 S3 전송 |
   | 같은 파일이 이미 완료됨 | `uploadId`, `status: "READY"` | 전송 생략 후 상세·자료 조회 |

   정상 준비 형태에는 `upload.status`가 없고, 이미 완료된 형태에는 `url`·`fields`가 없다. 두 형태를 모두 처리해야 한다. 단, 업로드 준비는 현재 쓰기 조건부터 검사하므로 서명·검토 확정·종료 후에도 READY 응답이 항상 반환된다고 가정하지 않는다. 상세에서 READY를 확인했다면 다시 준비할 필요가 없다.

5. **반환된 `method=POST`·`url`에 `fields` 전체와 바이너리 `file`을 multipart로 전송한다.** 필드값을 변경하거나 일부를 생략하지 않는다. 전송 라이브러리가 multipart boundary를 만들도록 하고, 백엔드 Authorization 헤더를 S3에 붙이지 않는다. 버킷·키·주소를 앱에서 조립하지 않는다.
6. S3의 **최종 HTTP 성공 응답**을 확인한다. 전송률 100%는 서버 수신 성공과 다르다. 성공 응답이 본문 없는 204일 수도 있으므로 JSON 본문이 없다는 이유로 실패 처리하지 않는다.
7. 같은 `uploadId`의 complete에 JSON `{}`를 전송한다. 성공 응답의 `item.media.<해당 슬롯>.status == "READY"`를 확인한다.
8. 표시가 필요하면 `GET /media`에서 `items[].kind`, `assetId`, `url`, `expiresAt`를 받아 사용한다. 업로드 POST 주소를 이미지·영상 표시 주소로 쓰지 않는다.

슬롯의 READY는 인계 전체 READY·렌트 시작 완료를 뜻하지 않는다. 기존 서명·관리자 검토·필수 자료·담당자·기간 등의 조건은 유지하며, 전체 진행은 `handoverStatus`, `canStartRental`, `startBlockedReasons`로 판단한다.

네이티브 HTTP 전송과 브라우저/WebView JavaScript 전송을 구분한다. 웹 방식의 직접 S3 전송에는 실제 프론트 origin의 CORS 설정이 필요하며 네이티브 전송 성공만으로 WebView도 검증됐다고 보지 않는다.

## 4. 앱이 보관할 복구 정보

아래는 **앱 내부 관리 정보**다. 서버에 새 필드를 보내거나 새로운 상태 enum을 추가하라는 뜻이 아니다.

| 정보 | 목적 |
| --- | --- |
| `handoverId`, `kind`, 안정된 `clientFileId` | 같은 인계·같은 파일 의도 식별 |
| 실제 파일의 앱 전용 로컬 참조, 확정 MIME·`sizeBytes` | 재시도 때 같은 바이트 전송 |
| 준비 응답의 `uploadId`, `expiresAt` | 올바른 complete 호출·업로드 주소 만료 판단 |
| S3 최종 성공 응답 수신 여부, complete 응답 수신 여부 | 전송 재시도와 complete 재시도 구분 |

화면 이탈·앱 재실행 시 복구할 수 있도록 보관하되 로컬 파일·임시 인증정보는 앱의 비공개 영역에서 관리한다. `url`·`fields`는 임시 인증정보를 포함하므로 분석·크래시 로그나 공유 저장소에 남기지 않는다. 장기 보관한 주소의 재사용보다 같은 식별자로 재준비하는 방식을 사용한다.

미완료 식별자를 잃으면 `item.media`나 `GET /media`에서 되찾을 수 없다. 기존 `clientFileId`와 파일 메타데이터를 보존했다면 같은 준비 요청으로 기존 업로드 ID를 다시 받을 수 있다. 이 정보까지 잃은 경우에는 최신 상세를 확인하고 사용자가 파일을 다시 선택하는 복구 절차가 필요하다.

## 5. 재시도·재발급 판단

| 현재 확인 결과 | 다음 처리 |
| --- | --- |
| 상세의 해당 슬롯 READY | 업로드 종료. 표시 주소만 필요하면 `GET /media` |
| UPLOADING, S3 성공 확인됨, complete 응답 유실·실패 | 상세 재조회 후 같은 `uploadId`의 complete를 제한적으로 재시도 |
| UPLOADING, S3 응답 유실로 저장 여부 불명 | 미저장으로 단정하지 않음. 보관한 ID로 complete 결과 확인을 시도하거나 같은 파일 의도로 재준비·재전송 |
| UPLOADING, S3 실패 확인·아직 전송 전, POST 주소 만료 | 같은 `clientFileId`·kind·MIME·크기로 준비 재요청 → 새 임시 정보로 전송 → 같은 ID로 complete |
| 표시용 GET 주소만 만료 | `GET /media` 재조회. 파일 재업로드 불필요 |
| 쓰기 권한 상실·종료·개인정보 접근 차단 | 자동 재시도 종료, 최신 상세와 권한·보관 상태 표시 |

같은 kind·`clientFileId`·MIME·크기의 미완료 준비 재요청은 기존 `uploadId`와 임시 키를 유지하고 POST 서명 정보를 갱신한다. 반면 같은 ID로 MIME·크기를 바꾸거나 다른 종류에 재사용하면 `409 REQUEST_KEY_REUSED`다. 서버는 준비 단계에서 파일 내용 해시까지 비교하지 않으므로 앱이 같은 파일을 유지해야 한다.

새 파일을 선택해 다른 `clientFileId`를 보내면, 아직 UPLOADING인 슬롯은 새 업로드 ID로 교체될 수 있다. 교체된 옛 ID의 complete는 `409 MEDIA_UPLOAD_NOT_FOUND`가 된다. 준비·전송·완료를 중복 실행하거나 이전 파일의 늦은 응답이 최신 화면을 덮지 않도록 작업을 구분한다. 이미 READY인 슬롯을 새 파일로 교체하는 일반 API는 없다.

재시도는 횟수 제한과 대기 간격을 두며, 현재 인계가 업로드 가능한 동안에만 수행한다. URL 재발급으로 서명 완료·관리자 검토 확정·종료 등 업무 제한을 연장할 수 없다.

### 서로 다른 세 가지 만료

| 필드 | 의미 | 만료 후 처리 |
| --- | --- | --- |
| 준비 응답 `upload.expiresAt` | S3 POST 서명 유효기한 | 아직 전송해야 한다면 같은 파일 의도로 재준비 |
| 자료 응답 `items[].expiresAt` | 표시용 S3 GET 서명 유효기한 | `GET /media`에서 재발급 |
| `personalDataExpiresAt` | 개인정보 자료 조회의 정책상 기한 | 재발급·재업로드로 연장하지 않음 |

**POST 주소의 만료 자체가 저장된 파일을 삭제하거나 complete를 자동 거절하는 조건은 아니다.** 만료 전에 S3 저장을 마쳤다면, 인계 쓰기 조건과 원본 존재 조건을 충족하는 동안 이후 complete가 가능하다. 업로드 주소 만료만 보고 이미 저장한 파일을 무조건 다시 올리지 않는다.

## 6. 오류 처리

| HTTP·errorCode | 앱 처리 |
| --- | --- |
| 401 인증 오류 | 기존 로그인·갱신 후 상세 확인. 새 인계를 자동 생성하지 않음 |
| 403 `PERMISSION_DENIED`·`HANDOVER_ASSIGNEE_REQUIRED` | 종류·역할·담당자 확인. 동일 요청 자동 반복 중지 |
| 404 `HANDOVER_REQUIRED` 등 | 인계 ID·소유/지점 범위 확인. 반복 중지 |
| 409 `CUSTOMER_FORM_NOT_SUBMITTED` | 고객 폼 제출부터 완료 |
| 409 `HANDOVER_CLOSED` | 최신 상세 확인. 서명·검토 확정·종료 상태에서 강제 업로드 금지 |
| 409 `REQUEST_KEY_REUSED` | 재시도 파일과 최초 MIME·크기·종류 확인 |
| 409 `MEDIA_UPLOAD_NOT_FOUND` | 현재 슬롯이 교체됐거나 원본이 없을 수 있음. 이전 ID를 무한 반복하지 않음 |
| 413 `MEDIA_TOO_LARGE` 또는 크기 입력검증 422 | 제한 안으로 파일을 확정한 뒤 준비. 50 MiB 초과 입력은 스키마 단계 422일 수도 있음 |
| 422 `MEDIA_SIZE_MISMATCH`·`MEDIA_TYPE_NOT_ALLOWED`·`VIDEO_DURATION_EXCEEDED` | 실제 파일·MIME·크기·길이 수정. 동일 오류 파일 반복 전송 금지 |
| 503 `MEDIA_STORAGE_UNAVAILABLE` | S3 전송 결과·상세·같은 업로드 ID 확인 후 제한 재시도. 지속 시 서버 확인 요청 |
| 503 `MEDIA_VALIDATION_UNAVAILABLE` | 서버 파일 검증 도구 문제일 수 있음. 파일 무한 재전송 대신 운영자 확인 |
| 그 밖의 503 | 서버 설정·DB·응답 생성 실패도 가능. 저장 여부를 단정하지 말고 상세로 복구 확인 |

없는 S3 객체의 확인 요청도 권한 구성에 따라 404 대신 403으로 숨겨져 서버가 `503 MEDIA_STORAGE_UNAVAILABLE`을 반환할 수 있다. 따라서 **503 하나만으로 Redis 장애·요청 폭주·S3 권한 부족·미업로드 중 어느 하나를 확정하지 않는다.** 운영자에게 API 경로·발생 시각·HTTP 상태·errorCode·handoverId·uploadId를 비공개로 전달하되 파일·폼 개인정보·서명 주소·폼 인증 필드는 로그에 남기지 않는다.

## 7. 앱 연동 확인 항목

아래는 앱에서 실행해야 할 확인 목록이며, 이번 문서 작성으로 통과한 항목이 아니다. 승인된 테스트 인계·가상 자료만 사용한다.

- 고객 영상·관리자 필수 사진 각각 준비 → S3 최종 성공 → complete → 상세 READY → GET 표시.
- S3 성공 전 complete를 보내지 않고, 본문 없는 S3 성공 응답도 정상 처리.
- S3 성공 후 complete 응답 유실 시 같은 ID로 복구하고 중복 인계를 만들지 않음.
- POST 만료 후 같은 파일 ID 재발급, GET 만료 후 표시 주소만 재발급.
- 앱 종료·화면 이탈 후 복구 정보 유지, 이전 파일의 늦은 응답·중복 탭 차단.
- 파일 크기·형식·10초 초과, 타 고객·다른 담당자·종료 상태에서 자동 반복 중지.
- 선택 서류 생략과 필수 자료 미완료를 구분하고, 개인정보 접근 차단 시 정상 200/빈 목록 처리.
- 네이티브 앱과 웹/WebView 직접 업로드·재생을 각각 확인.
- 앱 로그·분석·크래시 보고에 서명 URL·S3 폼 인증정보·서류 개인정보가 남지 않음.

## 확인 근거와 적용 범위

- [요청 입력·종류·파일 크기](../app/handover_inputs.py): `PrepareMedia`.
- [상태 요약·권한·준비·완료·조회](../app/handover.py): `media_summary`, `_media_write`, `prepare_media`, `complete_media`, `get_media`.
- [S3 파일 검증·확정 복사·서명 주소](../app/handover_media.py): `HandoverMedia`.
- [응답 모델](../app/responses.py): `HandoverMediaState`, `HandoverUploadResult`, `HandoverMediaResult`.
- [90일 자료 보관 정책](handover-media-retention-2026-12-04.md) 및 [개인정보 조회 제한](rental-history-privacy-2026-12-04.md).

확인 완료 범위는 현재 코드·응답 모델·기존 전달 문서 대조다. 실제 고객·관리자 앱의 구현 여부, 실기기 재시도·CORS·재생 동작은 별도 검증 대상이다. 이 문서 작성으로 코드·DB·S3·IAM·서비스 실행 상태는 변경하지 않았다.
