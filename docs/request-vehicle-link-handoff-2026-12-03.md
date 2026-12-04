# 예약 신청 차량 정보·승인 이후 점유 — 프론트 전달 및 서버 적용

2026-12-03 사용자 확정 정책을 반영했고 **`ee1985c` 서버 적용·재시작을 완료했다.** 지정 격리79개·추가 로컬 MySQL 동시 승인1개와 동일 격리 데이터의 성능 반복 비교를 통과했다. [서버 적용·성능·실제/격리/미검증 구분](request-vehicle-link-server-verification-2026-12-03.md)을 참고한다. 아래 전체 로컬 회귀 수치는 코드 작성 당시 기록이며, 실제 앱·기기 연동과 별도다. 12월2일 보증금 서버 적용 결과와도 구분한다.

## 변경된 동작

| 단계 | 예약 상태 / 배정 상태 | 차량 정보 | 같은 기간의 다른 예약·현장대여 |
| --- | --- | --- | --- |
| 일반 예약·현장대여 신청 | REQUESTED / SOFT_HOLD | 실제 차량 ID·번호·모델·이미지 조회 가능 | 대기 요청 자체로 막지 않음 |
| 관리자 승인 | APPROVED / PROVISIONAL | 승인된 차량을 점유 | 그 차량과 기간이 겹치면 불가 |
| 관리자 거절 또는 승인 중 차량 충돌 | REJECTED / RELEASED | 신청 차량 연결과 조회 정보 보존 | 거절 요청은 점유하지 않음 |

일반 예약은 기존처럼 지점·모델·요금 옵션·기간을 전송한다. 서버가 그 조건과 현재 승인·대여·정비 상황에 맞는 차량 한 대를 신청 시점에 연결한다. 현장대여는 고객이 선택한 차량을 연결한다. 추가 필수 요청 필드는 없다.

**최종금액을 입력한 APPROVE가 성공하면 인계 시작 전(NOT_STARTED)부터 해당 기간을 점유한다. 고객 폼·사진·영상·서명·관리자 검토 완료를 기다리지 않는다.** 예약이 승인된 상태를 기준으로 기간 중 예약·현장대여를 차단한다. 차량의 전역 상태를 기간과 무관하게 비활성화하는 기능은 추가하지 않는다.

여러 승인 대기 요청이 같은 차량·기간을 가리킬 수 있다. 실제 점유 순서는 **관리자 승인이 성공한 순서**다. 승인된 차량의 기간이 겹치지 않는 다른 예약은 가능하며, 기존 렌트·연체·정비·인계/회수 잠금 등도 계속 검사한다. 승인된 차량을 다른 요청 때문에 자동 이동하지 않는다. 기존 명시적 차량 변경 API는 유지한다.

`SOFT_HOLD`는 기존 앱 호환을 위해 이름을 유지한다. 이제 이 값은 신청 정보 연결 상태이며 수량 점유를 뜻하지 않는다. 차량 ID가 있거나 달력에 REQUESTED 이벤트가 있어도 사용 불가로 판단하면 안 된다. 달력 `isBlocking`과 서버의 가용성 결과를 사용한다.

## 차량 정보 응답

- POST `/api/v1/nadree/rental/request`: 최상위 `vehicleId`, `vehicleNo`, `requestedVehicleId`, `vehicle` 추가.
- 현장 신청 결과와 고객 예약 상세·진행/완료 목록: `item` 또는 `items[]`의 같은 필드로 제공.
- POST `/nadreego/booking/select`: 기존 `items[].vehicle`, `items[].reservation.assignedVehicleId/assignedVehicleNo`에 대기·거절 차량도 제공하며 `items[].requestedVehicleId`로 최초 신청 차량을 확인한다.
- `vehicleId`는 현재 배정·조회 차량이다. `requestedVehicleId`는 최초 신청 차량이며, 승인 후 명시적 차량 교체를 해도 원래 값을 보존한다.

고객 응답의 관련 필드 예시다. ID·차량번호는 형식 예시이며 실제 테스트 예약의 응답값을 사용한다.

```json
{
  "reservationStatus": "REQUESTED",
  "vehicleAssignmentStatus": "SOFT_HOLD",
  "vehicleId": "NRTEST-WEB-BASIC-125",
  "vehicleNo": "TEST-125",
  "requestedVehicleId": "NRTEST-WEB-BASIC-125",
  "vehicle": {
    "vehicleId": "NRTEST-WEB-BASIC-125",
    "vehicleNo": "TEST-125",
    "modelId": "NRTEST-WEB-MODEL-125",
    "modelName": "Vario Web Test 125",
    "brand": "Honda",
    "cc": 125,
    "vehicleImageKey": "vehicles/test-vehicle/front.jpg",
    "vehicleImageUrl": null
  }
}
```

고객 `model` 필드도 계속 제공한다. 사진은 기존 차량 사진 우선·모델 사진 대체 정책과 서명 URL 만료 규칙을 따른다. 관리자의 기존 `vehicle`에는 차량 상태 등 운영 정보도 포함된다.

과거 일반 예약에서 신청 차량을 기록하지 않은 경우 임의 차량을 채우지 않는다. 당시 차량 ID가 남아 있으면 이를 조회하고, 정보가 없는 과거 행의 차량 필드는 null/빈 객체일 수 있다. 기존 데이터 일괄 수정은 없다. 차량 식별값과 현재 차량 테이블을 연결하는 방식이며 차량번호·사진의 과거 버전 전체를 복제 저장하는 기능은 추가하지 않는다.

## 승인 시 차량이 사용 불가한 경우

관리자가 APPROVE를 요청했더라도 신청 차량이 다른 승인·렌트·정비 등으로 해당 기간에 사용 불가하면 **그 예약을 자동 거절**한다. 동일 모델의 다른 차량으로 자동 교체하지 않는다. 거절 이력을 저장하고 기존 거절 알림 경로를 사용한다. 기기 도달 여부는 별도 확인 대상이다.

이 처리는 업무상 거절 성공이므로 **HTTP 200**이며 `errorCode`는 null이다. 프론트는 HTTP 성공만 보고 승인 완료로 표시하지 말고 **`currentState`와 `data.reservationStatus`**를 확인한다.

```json
{
  "status": true,
  "errorCode": null,
  "message": "success",
  "currentState": "REJECTED",
  "data": {
    "bookedNo": "BO<실제 예약 ID>",
    "reservationStatus": "REJECTED",
    "vehicleAssignmentStatus": "RELEASED",
    "vehicleId": "NRTEST-WEB-BASIC-125",
    "rejectionReasonCode": "VEHICLE_UNAVAILABLE"
  }
}
```

위 응답은 관련 필드 발췌다. 자동 거절 시 인계 준비를 만들거나 입력한 최종금액·보증금을 확정 저장하지 않는다. 승인 금액·보증금 입력 검증 자체는 기존과 같으며 정상 승인 때만 인계에 저장한다.

시간 초과·DB/상태 불일치·권한 오류는 기존 HTTP 오류로 반환하고 요청을 자동 거절하지 않는다. 이미 거절된 예약에 다시 APPROVE하면 기존 상태 오류 계약을 따르므로 상세를 다시 조회하고 필요한 경우 새 요청을 만든다.

## 프론트 테스트 순서

1. 일반 예약과 현장 신청에서 승인 전 차량 ID·번호·이미지를 확인한다. 관리자 업무 조회와 고객 상세의 차량 ID가 같은지 확인한다.
2. 같은 차량·기간의 다른 고객 요청도 승인 대기까지 만들 수 있는지 확인한다. 대기만으로 예약 가능 조회와 현장 견적에서 차량을 숨기면 안 된다.
3. 첫 요청을 승인하면 같은 기간의 새 예약·현장대여가 막히는지 확인한다. 다른 기간은 계속 가능해야 한다.
4. 이미 대기 중인 겹치는 요청에 APPROVE하면 HTTP200/REJECTED와 `rejectionReasonCode`를 확인한다. 빈 차량이 다른 곳에 있어도 자동 교체하지 않는다.
5. 수동·자동 거절 후 관리자·고객 이력에서 신청 차량이 계속 표시되고, 거절 요청이 차량을 점유하지 않는지 확인한다.
6. 정상 인계·반납과 명시적 차량 교체, 기존 보증금95/20 계약도 확인한다. 차량 교체 시 `requestedVehicleId`는 원래 값이다.

## 서버 적용

새 테이블·컬럼·마이그레이션·env·Firebase·S3/IAM 변경은 없다. 기존 `assigned_vehicle_id`와 `required_criteria_json.requestedVehicleId`를 사용하고 현장 요청은 기존 `onsiteVehicleId`도 유지한다. 거절 시 배정 상태는 RELEASED로 바꾸면서 식별값은 보존한다. 새 HTTP 경로는 없다.

최신 코드 수신 후 API를 재시작하고 헬스·Swagger를 확인한다. `app.migrate` 읽기 전용 계획에서 이번 변경 때문에 생긴 작업이 없는지 확인하고, 이미 적용한 보증금 마이그레이션을 중복 실행하지 않는다.

서버 검증은 격리 데이터에서 먼저 진행한다. 실제 서비스 DB의 예약을 새 정책으로 시험하거나 과거 행을 채우는 작업은 이번 로컬 변경에 포함하지 않는다.

## 검증 상태

- 전체 격리 회귀: **1,084 passed / 23 skipped / 14 warnings**, 실패0. 건너뜀은 통과로 집계하지 않는다. 경고는 기존 TestClient 의존성과 Google 인증 모의 세션 정리에서 발생했다.
- 신규 요청 차량 관련9개 검사에서 대기/거절 차량 정보·이력 보존, 일반/현장 대기 요청의 비점유, 인계 NOT_STARTED에서 승인 즉시 점유, 승인 충돌 자동 거절·모의 거절 알림·인계 미생성, 다른 차량 자동 교체 금지, 비중첩 기간 허용, 일시 오류의 대기 상태 보존을 확인했다.
- 최종 차량/이미지/OpenAPI 관련23개 검사를 추가 통과했다. 과거 미기록 예약에 신청 차량을 소급 생성하지 않고 승인 재요청의 차량 ID가 유지되는 것도 확인했다.
- API 엑셀의 OpenAPI 타입 계약이 있는 요청·응답 예시139개와 통합 시트 일치를 검증했다. 기존 조회 최적화의 SELECT10회 검사 및 기존 보증금·회원탈퇴·인계·결제 회귀도 통과했다. HTTP 경로105개/메서드111개를 유지한다.
- 실제 공유 MySQL 동시 승인·서버 배포·프론트/기기 연동·실제 푸시 도달은 별도 확인 대상이다. 이번 작업은 로컬 격리 SQL과 기존 외부 서비스 모의 객체를 사용했으며 실제 DB/env/Firebase를 변경하지 않았다.
