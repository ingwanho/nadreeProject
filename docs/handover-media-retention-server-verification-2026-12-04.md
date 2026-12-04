# 인계 사진·영상 90일 보관 — 서버 적용·검증 결과

검증일: **2026-12-04 UTC**. 기준: [인계 자료 90일 정책·적용서](handover-media-retention-2026-12-04.md).

**새 코드와 MySQL 조회 보정을 적용하고 API 재시작·일일 자동삭제 활성화를 완료했다.** 사용자의 IAM 정책 추가 후 실제 EC2 역할로 인계 두 prefix의 버전 목록 HTTP 200을 확인했다. 실제 SQL 계획, 수동 최초 `--apply`, 설치한 oneshot 실행은 모두 대상 **0건**으로 정상 종료했다. 관련 격리 검사는 서로 다른 검사 기준 **48개 통과**다. 실제 보관 만료 자료의 S3 영구 삭제와 운영 API의 `DELETED`·빈 자료 목록은 대상이 없어 검증하지 않았다.

## 승인 범위와 적용 소스

사용자는 위 적용서에 따른 실제 인계 자료의 90일 영구 삭제, 인계 prefix에 한정한 IAM 권한 추가, 일일 배치 설치·활성화, API 재시작을 승인했다. 백업은 사용자가 현재 없다고 확인해 조회·생성·삭제 모두 제외했다. DB 마이그레이션·스키마 변경·env 변경·Firebase 배포는 승인 범위에 포함하지 않았고 실행하지 않았다.

| 항목 | 확인 결과 |
| --- | --- |
| 구현 경로 | `/srv/nadree-api` |
| 적용 전 | `ece5c92`, 작업 트리 깨끗함 |
| 코드 갱신 | `git pull --ff-only`, `f454cf9902eb247ac592b5bc18fb37600d4f063f`로 갱신 |
| 추가 현장 보정 | `app/handover_retention.py`의 MySQL 인계 지점 비교에만 명시적 collation 적용 |
| 보정 후 파일 SHA-256 | `dc97b339e356b1999b6450d028d619d0bac69ef57a35722dd0089aa86ffff287` |
| 실행 사용자 | `ec2-user`, UID 1000 |
| 실제 연결 DB | `RIDERLOG_V2_DATA_TEST` |
| 실제 S3 대상 | 기존 `nadree-vehicle-img`, `ap-northeast-2` |
| 환경 파일 | 기존 소유자·0600 권한 유지, 내용 변경 없음. 최종 05:26:35 UTC UID 1000·0600 확인 |

적용 소스는 위 커밋에 현장 조회 보정을 더한 상태다. 보정까지 원격 커밋에 포함되어 있다고 표시하지 않는다. 서버에 `/srv/rental-project-master.md`와 `/srv/rental-api-review-decisions.md`가 없어 부모 정본을 대조하거나 수정하지 못했다.

## 실제 MySQL 계획 실패와 최소 조회 보정

최초 SQL-only 계획은 MySQL `OperationalError 1267`의 collation 혼합으로 실패했다. 이 단계는 SQL 조회였으며 S3 삭제와 DB 변경은 없었다.

실제 컬럼 메타데이터와 비교 조건별 읽기 조회로 원인을 좁혔다.

| 컬럼·조건 | 실제 확인 |
| --- | --- |
| `MSP_RENTAL_HANDOVER.spot_master_id` | `utf8mb4_0900_ai_ci` |
| `MSP_RESERVATION.spot_master_id` | `utf8mb4_unicode_ci` |
| `MSP_RENTAL_CONTRACT.pickup_spot_master_id` | `utf8mb4_unicode_ci` |
| 예약 연결·고객 ID 비교 대상 | 기존 `utf8mb4_unicode_ci` |
| 개별 비교 실행 | 인계 지점과 예약 지점 비교만 1267, 나머지 비교 성공 |

MySQL에서 인계 지점 식에 예약 지점 컬럼의 실제 반영된 `type.collation`을 적용하도록 보정했다. SQLite 분기는 기존 비교를 유지한다. 기존 예약·계약의 식별자 비교 규칙과 예약 ID 인덱스 조인 형태를 유지하며, 스키마·DB 기본 collation·연결 환경은 바꾸지 않았다. 새로운 대소문자 구별 정책을 전체 식별자에 도입한 변경은 아니다.

보정 후 실제 MySQL SQL-only 계획은 정상 종료했다.

```text
mode=plan
cutoffUtc=2026-09-05T05:11:17.746943
eligibleHandovers=0
```

실제 반납 완료 계약은 29건이며, `actual_end_time`의 범위는 **2026-09-20T12:59:13 ~ 2026-12-04T04:02:44 UTC**였다. 가장 오래된 반납도 이번 90일 기준일보다 최근이므로 대상 0건과 일치한다. 실제 자료를 시험 대상으로 만들기 위해 반납 시각이나 예약·계약 상태를 변경하지 않았다.

## 삭제 정책과 데이터 보존 확인

| 항목 | 구현·검토 결과 |
| --- | --- |
| 대상 | 예약과 계약 모두 `RETURNED`, 실제 반납 시각 존재·실행 시각에서 90일 이전 또는 같은 시각 |
| 고객·지점 | 계약·예약·인계의 고객 및 소유 지점 일치 확인 |
| 삭제 전 재판정 | 연결 SQL 행을 `FOR UPDATE`로 다시 조회한 뒤 namespace 검증 |
| S3 범위 | `handover-media/{spot}/{handover}/`, `handover-upload-tmp/{handover}/` |
| 이전 인계 | 같은 반납 완료 예약의 취소된 이전 인계도 대상에 포함 |
| 버전 정리 | 모든 페이지의 버전·null 버전 수집, 버전 삭제 성공 후 삭제 마커 제거 |
| 부분 실패 | 실패 건수 기록·비밀값 없는 오류 종류만 로그, DB 참조 유지·후속 실행 재시도 |
| 성공 후 DB 변경 | 사진·영상 키 4개를 NULL로 하고 파일 메타데이터를 자료별 `DELETED`와 최소 삭제 시각으로 정리 |
| 보존 | 폼·서명·금액·보증금·예약·계약·회원 프로필·기존 채팅 작업 |
| 제외 | 미반납·진행·연체·취소 예약, 모델·차량 대표 이미지, 백업 |

최초 실제 `--apply`는 **05:15:46 UTC**에 대상 0건으로 정상 종료했다.

```text
mode=apply
cutoffUtc=2026-09-05T05:15:46.293175
eligibleHandovers=0
```

대상 0건 분기에서는 S3 목록·삭제 호출과 인계 갱신을 수행하지 않는다. 따라서 이 실행을 실제 S3 삭제 성공이나 삭제 권한 검증으로 분류하지 않는다.

05:26:36 UTC의 최종 SQL-only 재계획도 정상 종료했다.

```text
mode=plan
cutoffUtc=2026-09-05T05:26:36.256728
eligibleHandovers=0
```

전후 비교에서 다음 행 수와 보호 컬럼의 내용 지문이 일치했다.

| 테이블 | 전후 행 수 | 비교한 보호 컬럼 수 | 결과 |
| --- | ---: | ---: | --- |
| `MSP_RENTAL_HANDOVER` | 29 / 29 | 31 | 내용 지문 동일 |
| `MSP_RENTAL_CONTRACT` | 37 / 37 | 16 | 내용 지문 동일 |
| `MSP_RESERVATION` | 97 / 97 | 24 | 내용 지문 동일 |

선택한 보호 컬럼의 전후 비교이며 모든 테이블·모든 컬럼을 전수 비교했다는 뜻은 아니다. 내용은 메모리에서 비교했고 인계 원본이나 개인정보가 담긴 비교 파일·새 백업을 생성하지 않았다.

## 관련 격리 검사

보정 후 최종 관련 SQL·SDK·채팅 검사는 **45 passed / 3 skipped**, 실패 0이었다. 건너뛴 3개는 별도 로컬 HTTP S3 대역을 연결해 **3 passed / 0 skipped**로 확인했다. 두 실행의 서로 다른 검사 기준 **48개 통과**이며, 보정 전 같은 검사를 실행한 결과를 다시 합산하지 않는다.

검사 파일은 `tests/test_handover_retention.py`, `tests/test_handover_retention_storage.py`, `tests/test_chat_retention.py`다. 실제 서비스 DB·S3·Firebase를 시험 대상으로 쓰지 않은 임시 SQL·SDK Stubber·로컬 HTTP 대역 검사다.

- 90일 경계와 실제 반납 완료 조건, 고객·지점 불일치 제외, 잠금 후 재확인.
- 이전 취소 인계 정리, 다른 렌트 보존, 범위 밖 참조 거부.
- S3 버전·null 버전·삭제 마커, 목록 페이지 처리, 1,000개 분할, 부분 실패와 재시도.
- 폼·서명·금액·보증금 보존, 고객·관리자 API의 `DELETED`와 HTTP 200·`items: []`.
- 기존 채팅 삭제 계약과 SQL 보존.

최종 검사 요약은 `/tmp/nadree-retention-isolated-20261204-1t7ro_jh/result.json`이다. 적용서의 로컬 전체 회귀 1,114개 기록은 작성 당시 결과이며 이번 서버에서 전체 회귀를 재실행한 결과로 표시하지 않는다.

## IAM 권한 — 정책 추가 후 실제 목록 확인

추가 정책은 다음 세 동작과 두 prefix로 한정한다. 기존 모델·차량 이미지 및 인계 업로드·조회 권한은 유지한다.

| 구분 | 범위 |
| --- | --- |
| 목록 | `s3:ListBucketVersions`, 버킷 리소스의 `s3:prefix` 조건으로 인계 두 prefix만 허용 |
| 삭제 | `s3:DeleteObject`, `s3:DeleteObjectVersion`, 인계 두 객체 prefix만 허용 |
| 제외 | 모델·차량 이미지 prefix, 버킷 전체 삭제, 보존 잠금 우회, AWS Backup 권한 |

실제 버킷 이름을 반영한 정책은 `build/test-runtime/s3-handover-retention-policy-resolved-2026-12-04.json`에 준비했다. 대상 역할은 `aws-elasticbeanstalk-ec2-role`, 준비한 정책 이름은 `NadreeHandoverRetention20261204-d5434b7e86`이다.

최초 EC2 역할의 IAM 정책 추가 요청은 403이었고, 두 prefix의 실제 버전 목록 요청도 각각 403이었다. 이후 사용자가 콘솔에서 정책 추가를 완료했고, **05:23:32 UTC 동일 EC2 역할로 두 prefix의 `ListObjectVersions`를 재조회해 각각 HTTP 200**을 확인했다.

각 요청은 `MaxKeys=1`로 제한했고, 두 결과 모두 버전 1개·삭제 마커 0개·추가 페이지 있음으로 응답했다. 객체·버전 이름은 출력하지 않았다. 이는 두 namespace의 실제 목록 권한 확인이며 만료 대상의 존재를 의미하지 않는다.

실제 `DeleteObject`·`DeleteObjectVersion` 호출은 대상 0건으로 실행하지 않았다. 따라서 삭제 권한과 실제 영구 삭제는 미검증이다. 최초 `--apply`의 대상 0건 성공과 IAM 목록 성공을 구분한다.

실제 객체·버전 이름, 고객 ID, 서명 URL, 자격정보와 오류 원문은 결과서에 기록하지 않는다.

## API 재시작·헬스·명세

`nadree-api.service`를 **05:20:55 UTC**에 재시작했다. PID **766273 → 1810782**, 최종 상태는 **active/running, Result=success, NRestarts=0**였다.

| 점검 | 로컬 `127.0.0.1:8008` | 공개 `https://na-dree.com` |
| --- | --- | --- |
| `/health/live` | 200 | 200 |
| `/health/ready` | 200 | 200 |
| `/docs` | 200 | 200 |
| `/openapi.json` | 200 | 200 |
| 경로 / 메서드 | 105 / 111 | 105 / 111 |
| 자료 상태 `DELETED` enum | 확인 | 확인 |
| `retentionDeleted` 예시 4개 | 확인 | 확인 |

이는 명세·헬스 확인이다. 실제 만료 인계가 없으므로 운영의 자료 상세·자료 목록에서 `DELETED`·빈 목록을 직접 관찰한 결과로 표시하지 않는다.

기본 journal namespace의 재시작 이후 API 로그 43건에서 오류 0건과 `Application startup complete`를 확인했다. 해당 확인 구간의 결과이며 향후 실행의 무오류를 보증하는 수치는 아니다.

## 일일 배치 — 설치·활성화·최초 oneshot 실행 확인

새 `nadree-handover-retention.service`와 `.timer`를 설치했고, 설치된 두 unit의 바이트가 배포 원본과 일치함을 확인했다. 실행 계정은 `ec2-user`, 실행 명령은 `.venv/bin/python -m app.handover_retention --apply`다.

`systemctl enable --now nadree-handover-retention.timer`가 성공했고 최종 상태와 일정을 확인했다.

| 항목 | 실제 결과 |
| --- | --- |
| 타이머 상태 | loaded / active / waiting / enabled |
| 일정 | `*-*-* 20:30:00 UTC`, 매일 다음 날 발리 04:30 |
| 누락 실행 보완 | `Persistent=true` |
| 다음 정시 실행 | **2026-12-04 20:30:00 UTC = 12월 5일 발리 04:30** |
| 설치한 oneshot 최초 실행 | **05:22:27 UTC**, 종료 상태 0·정상 완료 |
| oneshot 최종 상태 | static / inactive(dead), `ExecMainStatus=0` |

oneshot은 작업 완료 후 종료하는 서비스이므로 `inactive(dead)`가 정상이며 실행 중으로 표시하지 않는다. 05:15:46 UTC의 수동 최초 실행과 05:22:27 UTC의 설치한 서비스 실행을 구분한다. 설치한 서비스 로그 결과는 다음과 같다.

```text
mode=apply
cutoffUtc=2026-09-05T05:22:27.384357
eligibleHandovers=0
```

기본 journal namespace에서 새 retention 서비스 로그 5건·오류 0건을 확인했다. 실제 종료 90일이 지난 첫 일일 배치에서 삭제하며, 다음 정시 실행은 확인 시점 이후이므로 아직 관찰하지 않았다.

기존 chat-retention·chat-sync·account-deletions·booking-lifecycle·maintenance 작업의 active/enabled 상태는 유지됨을 확인했다. 새 인계 작업은 기존 채팅 작업과 별도 unit·named lock을 사용한다.

## 검증 한계와 후속 확인

- 실제 삭제 대상이 0건이므로 서비스 S3의 버전·삭제 마커 영구 삭제와 실제 삭제 권한, Object Lock이 있는 객체의 실패 처리는 미검증이다.
- 운영 API의 만료 인계 `DELETED`·HTTP 200 빈 자료 목록은 격리 API 검사만 통과했다.
- 실제 MySQL에서 후보를 잠근 상태의 동시 삭제·업무 갱신 경합은 시험하지 않았다. SQL 계획의 실제 MySQL 실행 성공과 동시성 검증을 구분한다.
- 첫 정시 자동 실행, 브라우저·양 앱·실기기의 보관 만료 표시 및 캐시 정리는 별도 확인 대상이다.
- 사용자 확인에 따라 백업 작업은 제외했다. 향후 별도 백업이 생기면 적용서의 실제 반납 후 120일 정책을 별도로 연결해야 한다.

자동 실행을 중지해야 하면 새 인계 retention 타이머를 중지한다. 이미 영구 삭제된 원본은 코드 되돌리기나 타이머 중지만으로 복구되지 않는다. 이번 최초 실행에서는 대상이 없어 실제 파일 삭제·복구 대상이 없었다.
