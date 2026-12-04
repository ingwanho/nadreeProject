# 인계 S3 자료 — 실제 렌트 종료 후90일 자동 삭제

**2026-12-04 후속 정책·서버 적용 전:** 개인정보 보관 요청과 사용자 확정에 따라 인계 개인정보도 함께 정리하고 프로필 자동 갱신을 중단한다. 취소/만료 종료 시각·만료 조회 차단·탈퇴/재가입 분리·날짜 축소·최소 결제 보관은 [최신 확정 계약](rental-history-privacy-2026-12-04.md)을 따른다. 아래 서버 보고와 “폼 보존”은 후속 변경 전 이력이다.

**2026-12-04 서버 반영 결과:** 코드·API·일일 타이머 적용과 관련 격리 48개 검사를 완료했다. 실제 MySQL 지점 비교 오류1267은 스키마를 바꾸지 않고 조회 조건에서 보완했다. 사용자 IAM 정책 추가 후 두 인계 경로 목록200을 확인했으며 첫 배치와 재계획은 대상0건이었다. 실제 S3 영구삭제·운영 만료 응답은 대상이 없어 미검증이다. [서버 결과·현재 일정·후속 확인](handover-media-retention-server-verification-2026-12-04.md)을 우선한다. 아래 로컬·미실행 표시는 최초 작성 당시 상태를 보존한 기록이다.

2026-12-04 사용자 확정 정책. 최신 서버 보고 ece5c92의 신청 차량 연결·목록 최적화 반영 내용을 확인한 뒤 진행한다. 이 문서의 삭제 기능은 로컬 작업이며 실제 S3/DB 삭제·IAM 변경·배치 활성화는 아직 실행하지 않았다.

## 기준과 범위

- 채팅과 같은 실제 종료 기준을 재사용한다. 예약과 계약 모두 RETURNED, 실제 반납 시각 actual_end_time 존재, 고객·지점 일치가 필요하다. 예정 반납일이나 예약 취소일을 기준으로 삭제하지 않는다.
- 실제 반납 후90일이 지난 첫 일일 배치에서 원본을 삭제하고 인계의 사진/영상 키·업로드 메타데이터를 제거한다.
- 사용자가 서버에서 백업 없음으로 확인해 이번 작업에서 백업 정리는 제외했다. 추후 백업이 생기면 별도 백업의 삭제 기준은 실제 반납 후120일이다.
- 대상은 연결된 모든 인계의 여권·면허·추가사진·차량 영상과 임시 업로드 원본이다. 수정 거부/차량 교체로 취소된 이전 인계도 포함한다.
- 모델/차량 대표 이미지, 예약/계약/금액·보증금·폼/서명 기록·회원 프로필은 이 작업에서 삭제하지 않는다. 새 테이블·컬럼은 만들지 않는다.

## 저장소와 백업 확인

대상 namespace는 `handover-media/{spot}/{handover}/` 및 `handover-upload-tmp/{handover}/`이다. 완료 실패·재업로드의 잔여 객체도 해당 인계 prefix에서 찾는다. 모델·차량 대표 이미지 prefix는 목록·삭제 권한에 포함하지 않는다.

최초 로컬 AWS 조회는 STS InvalidClientTokenId로 실패했다. 이후 사용자가 서버에서 **현재 백업 데이터가 없음을 확인**하고 백업 작업을 제외하도록 지시했다. 따라서 이번 구현은90일 인계 원본·임시 객체 정리만 수행하며 별도 백업 검색/생성/삭제나 AWS Backup 권한은 추가하지 않는다. 향후 별도 백업을 도입하면 종료 후120일 정책을 해당 백업 저장소에 연동해야 한다.

S3의 일반 DELETE는 버전이 남을 수 있으므로 대상 객체의 버전(null 버전 포함)과 삭제 마커를 함께 정리한다. 버전 삭제가 실패하면 이를 숨기는 삭제 마커는 제거하지 않는다. 이는 현재 별도 백업 없음 전제의 만료 파일 영구 삭제다. 버전 관리 버킷의 비현재 버전을 백업으로 운용할 계획이면 활성화 전에120일 보관 방식으로 변경해야 한다.

## DB 정리·재시도

- 예약/계약을 다시 확인하고 인계 행 잠금을 잡은 상태에서 S3 삭제를 실행한다. 고객·지점이 일치하지 않거나 참조 키가 해당 인계 prefix 밖이면 삭제하지 않는다.
- S3 객체의 버전·삭제 마커 정리가 모두 성공한 뒤 `video_key`, `passport_photo_key`, `driver_license_photo_key`, `extra_photo_key`를 NULL로 바꾼다.
- `media_state_json`의 파일 키·임시 키·업로드 ID·MIME·크기·해시/버전 ID 등 파일 정보를 없애고, 각 자료의 `status: DELETED`와 재실행 방지용 최소 삭제 시각만 남긴다.
- 실패하면 해당 인계 DB 참조를 유지하고 실패 건수와 비밀값 없는 오류 종류를 기록한다. 이미 일부 S3 객체가 삭제됐어도 다음 실행에서 남은 버전을 다시 찾아 처리한다. 성공한 인계는 재삭제하지 않는다.
- 예약·계약·최종금액·보증금·인계 폼/서명·회원 프로필·기존 채팅 작업은 유지한다. 예정 반납일만 지난 진행/연체/취소 건은 대상이 아니다.

## API·프론트

공개 경로는 추가하지 않는다. 고객/관리자 인계 상세의 `media` 상태에 **DELETED**를 추가한다. 보관기간이 끝난 자료는 “보관 기간 종료”로 표시하고 재업로드를 유도하지 않는다.

- GET `/api/v1/nadree/rental/handovers/{handover_id}`
- GET `/nadreego/handovers/{handover_id}`

위 상세는 기존 폼과 금액을 유지하고, 자료별로 다음 상태를 반환한다.

```json
{"required": true, "status": "DELETED", "contentType": null, "sizeBytes": null, "durationSeconds": null}
```

예약/렌트 상세에 포함되는 인계 자료 요약에도 같은 상태가 적용된다. `DELETED`는 정상 조회 결과이며 새 오류 코드는 아니다. 기존 정상 예시는 유지하고 Swagger의 `retentionDeleted`와 API 엑셀의 두 번째 응답 예시에 보관 만료 사례를 추가했다.

아래 자료 조회 API는 정상 HTTP200과 `items: []`를 반환하며 삭제된 파일의 새 URL을 발급하지 않는다.

- GET `/api/v1/nadree/rental/handovers/{handover_id}/media`
- GET `/nadreego/handovers/{handover_id}/media`

URL 유효기간(기본15분)은 보관기간과 별개다. 삭제 전 발급 URL도 실제 S3 객체가 제거되면 원본을 읽을 수 없다.

## 서버 적용

이번 코드는 로컬 구현이다. 실제 S3 삭제·IAM 변경·서버 배치 활성화는 실행하지 않았다. 새 테이블·컬럼·DB 마이그레이션·env·Firebase 배포는 없다.

1. 최신 코드와 이 문서를 확인한다. [최소 IAM 정책](../deployment/s3-handover-retention-policy.json)의 버킷 자리표시자를 실제 버킷으로 바꾸어 EC2 역할에 추가한다. 현재 업로드/조회 정책은 보존한다.
2. 추가 권한은 두 인계 prefix에 한정한 `s3:ListBucketVersions`, `s3:DeleteObject`, `s3:DeleteObjectVersion`이다. 객체 잠금·보존 잠금이 있다면 우회하지 않고 실패로 보고한다.
3. 서비스 계정으로 읽기 전용 계획을 확인한다. 이 명령은 S3에 접속하거나 데이터를 삭제하지 않는다.

```bash
sudo -u ec2-user -H bash -lc '
cd /srv/nadree-api
.venv/bin/python -m app.handover_retention
'
```

4. 실제 DB·버킷·기준일·대상 건수를 검토한 뒤 첫 삭제를 실행한다. 과거90일 경과 자료도 대상이며 영구 삭제 후 코드 복구만으로 파일을 되살릴 수 없다. 백업을 새로 생성하는 작업은 추가하지 않는다.

```bash
sudo -u ec2-user -H bash -lc '
cd /srv/nadree-api
.venv/bin/python -m app.handover_retention --apply
'
```

5. 새 API 스키마를 반영하도록 `nadree-api.service`를 재시작한다. 일일 자동 실행은 아래 두 파일을 설치·활성화한다. 기존 채팅 삭제 타이머는 그대로 둔다.

```bash
sudo install -m 0644 deployment/nadree-handover-retention.service /etc/systemd/system/
sudo install -m 0644 deployment/nadree-handover-retention.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl restart nadree-api.service
sudo systemctl enable --now nadree-handover-retention.timer
sudo systemctl list-timers nadree-handover-retention.timer --no-pager
```

매일 발리04:30(UTC 전날20:30)에 실행한다. 실제 종료 후90일이 지난 첫 배치에서 처리되므로 정확히90일째 같은 시각에 실행되는 것은 아니다. Persistent로 누락된 실행을 보완한다. 채팅의 일일04:15 작업과 독립이며 한쪽 실패가 다른 쪽을 막지 않는다.

6. 실행 결과의 실패 건수·서비스 로그·재계획에서 대상 감소와 API의 빈 자료 목록을 확인한다. 실패는 다음 실행에서 재시도하므로 정상 완료로 간주하지 않는다.

```bash
sudo systemctl status nadree-api.service --no-pager
sudo journalctl -u nadree-handover-retention.service -n 100 --no-pager
```

## 검증

- 최종 전체 격리 회귀: **1,114 passed / 26 skipped / 14 warnings**, 실패0. 조건부 실행과 경고는 별도 집계하며 실제 서비스 검증을 대신하지 않는다.
- 최종 관련 SQL·SDK·채팅 검사: **45 passed / 3 skipped**. 건너뛴3개는 별도 로컬 HTTP S3 실행이 필요한 조건부 검사이며 아래 대역 실행에서 통과했다.
- 기존 업로드와 새 보관 정리의 실제 boto3 HTTP 검사: **24 passed / 0 skipped**. Postman 로컬 S3 대역을 사용해 버전/null 버전·삭제 마커·부분 성공 응답·503 및 기존 업로드/복사 계약을 확인했다. 실제 AWS 인증·IAM·S3 삭제를 시험한 결과는 아니다.
- 90일 경계, 실제 반납 없음/진행/연체/취소 제외, 고객/지점 불일치 차단, 다른 렌트의 만료로 미만료 자료를 삭제하지 않음, 이전 취소 인계 정리, 범위 밖 키 거부, 잠금 후 재확인, 실패 재시도, 폼/금액/서명/업무 행 보존을 확인했다.
- 고객/관리자 자료 API의 HTTP200/빈 목록과 상세 DELETED를 격리 API에서 확인했다. 기존35개 업무 HTTP 응답 지문은 유지했고 OpenAPI 지문만 승인된 enum·예시 추가에 맞춰 갱신했다.
- API 엑셀의 형식 지정 JSON 예시 **143개**, 통합 시트 일치, Swagger 만료 예시4개·105경로/111메서드, DB 기존36컬럼·보관 설명5개 동기화를 검증했다. 추가 IAM JSON은 기존 인계 prefix의 목록·삭제 권한만 포함한다.

위 통과 수는 실행별 근거이며 중복 검사까지 합산한 고유 통과 수가 아니다. 실제 서비스 S3 삭제와 EC2 IAM 적용, 실제 MySQL 동시 실행, 앱 기기 표시는 별도 검증 대상이다.

관련 검사는 프로젝트 루트(`/srv/nadree-api`)에서 재실행할 수 있다.

```bash
.venv/bin/python -m pytest tests/test_handover_retention.py tests/test_handover_retention_storage.py tests/test_chat_retention.py -q
```

HTTP 대역 검사는 기존 `postman/simulations/handover-media.sim.yaml`을 실행하고 `NADREE_TEST_S3_ENDPOINT`를 로컬 `/s3` URL로 지정해 `tests/test_handover_media.py`·`tests/test_handover_retention_storage.py`를 실행한다. 실제 버킷/자격정보를 연결하지 않는다. 재현 계약과 실행 근거는 `postman/simulations/handover-media.context.yaml`에 기록했다.

## 구현 기준

[AWS 버전 삭제 계약](https://docs.aws.amazon.com/AmazonS3/latest/userguide/DeletingObjectVersions.html), [boto3 버전 목록·페이지](https://docs.aws.amazon.com/boto3/latest/reference/services/s3/client/list_object_versions.html)를 기준으로 구현했다. 읽기 전용 계획·임시 SQL·합성 S3 객체로 검증하며 실제 개인정보를 시험 데이터로 사용하지 않는다.
