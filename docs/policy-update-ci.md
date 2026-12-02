# GitHub Actions 담당자 인수인계 — 정책 변경 감지 및 Django API

작성일: 2026-12-02 | Django 수신 API 로컬 구현 완료 | Workflow 및 외부 연동은 담당자 작업

## 1. 구현할 흐름

1. 중앙부처/지자체 등 출처별 원본 API 수집 코드와 페이지·상세 조회 범위, 호출 제한, 오류 응답을 확인한다. 기존 수집 산출물에서 최초 비교 기준을 구성한다.
2. 출처별 Snapshot을 영속 저장한다. AWS S3 버전 관리 권장(저장 위치는 미확정). GitHub-hosted runner의 로컬 파일 및 Cache만을 유일한 기준으로 사용하지 않는다.
3. 정책 ID를 안정적으로 유지하고 필드 순서, 공백, 지역 표기 등 정규화 규칙을 확정한다. 수집 시간 등 비교와 무관한 변동 필드는 제외한다. 원본 보존 및 비교 규칙 버전을 권장한다.
4. 기존/최신 ID 집합 차이와 공통 ID의 내용 Hash를 비교해 added/modified/deleted 후보를 만든다. Hash는 임베딩이 아니다. 전체 페이지 및 상세 조회가 성공했을 때만 삭제 후보를 생성한다. 부분 수집은 확인된 신규·수정만 허용하되 기준 Snapshot을 통째로 교체하지 않는다.
5. 실행별 payload를 고정하여 Django API로 전송한다. 변경이 0건이어도 검사 이력을 보낸다. 실패 실행은 changes=[] 및 변경 건수 0으로 보고한다.
6. 전체 수집과 Django 저장이 모두 성공한 경우에만 비교 기준을 갱신한다. 관리자 승인 여부와 관찰 Snapshot 갱신은 별개다. RAG 반영 상태는 후속 시스템에서 관리한다.
7. 같은 출처의 실행이 겹치지 않도록 Workflow concurrency 및 저장소 잠금/조건부 쓰기를 고려한다. API 성공 후 Snapshot 저장 실패 시 같은 payload를 재전송할 수 있도록 보존한다. 과거 실행을 뒤늦게 전송하지 않는다.

## 2. API 계약

- Method: POST
- Path: `/api/policy-updates/ingest/` (끝 슬래시 포함)
- Local: `http://localhost:8001/api/policy-updates/ingest/` (로컬에서만)
- 운영: `https://<배포호스트>/api/policy-updates/ingest/` (AWS 담당자와 협의; GitHub runner의 localhost는 Django 서버가 아님)
- Content-Type: application/json
- Authorization: Bearer + 공백 + POLICY_UPDATE_API_TOKEN
- Django 로그인이나 CSRF 토큰은 필요 없음. HTTPS 필수. API 토큰은 GitHub Secrets와 Django 환경에 동일 값으로 주입한다. 실제 값 출력 금지.

### 요청 예시 (가상 정책)

```json
{
  "external_run_id": "github-123456789-local-welfare",
  "source": "local_welfare",
  "started_at": "2026-12-02T09:00:00+09:00",
  "completed_at": "2026-12-02T09:05:00+09:00",
  "status": "success",
  "collection_complete": true,
  "total_count": 100,
  "added_count": 1,
  "modified_count": 1,
  "deleted_count": 1,
  "error_message": "",
  "changes": [
    {"policy_id":"EXAMPLE-001","policy_name":"신규 예시 정책","change_type":"added","before_data":null,"after_data":{"region":"서울특별시","support_amount":100000},"changed_fields":[]},
    {"policy_id":"EXAMPLE-002","policy_name":"수정 예시 정책","change_type":"modified","before_data":{"region":"경기도","support_amount":300000},"after_data":{"region":"경기도","support_amount":350000},"changed_fields":["support_amount"]},
    {"policy_id":"EXAMPLE-003","policy_name":"삭제 후보 예시 정책","change_type":"deleted","before_data":{"region":"전라남도","support_amount":200000},"after_data":null,"changed_fields":[]}
  ]
}
```

### 상위 필드

| 필드 | 규칙 |
|---|---|
| source | 필수, 문자열 최대 100, 출처 식별값 고정 (local_welfare 등은 제안값) |
| external_run_id | 필수, 문자열 최대 200, source 내 고유; 재시도 시 동일 값과 동일 payload |
| started_at / completed_at | 필수, 시간대 포함 ISO 8601 문자열; 종료 >= 시작 |
| status | success / partial / failed |
| collection_complete | 필수 Boolean; true는 success만 허용 |
| total_count | 검사 대상 건수(수집기 보고값); 0~2147483647 |
| added_count / modified_count / deleted_count | 각 유형의 실제 changes 건수와 일치, 0~2147483647 |
| error_message | 선택, 기본 빈 문자열, 최대 10000자; 토큰·개인정보·원본 예외 비밀값 제외 |
| changes | 필수 배열, 0~10000건, 동일 policy_id 중복 금지 |

### 개별 변경 필드

| 필드 | 규칙 |
|---|---|
| policy_id | 필수 최대 255자; 동일 출처에서 안정적인 정책 ID |
| policy_name | 필수 최대 500자 |
| change_type | added / modified / deleted (삭제 확정 아님) |
| before_data / after_data | 두 키 모두 필수, JSON 객체 또는 null |
| changed_fields | 선택 배열(기본 []), 중복 없는 비어 있지 않은 문자열 최대 500자; modified에서는 최소 1개 |

added: before=null, after=객체. modified: 둘 다 객체이며 달라야 함. deleted: before=객체, after=null. 실제 변경 필드와 목록의 정확한 일치는 수집기가 보장한다. region은 JSON 최상위에 정규화한 문자열로 포함 권장(전국/시도 등 표기 합의 필요). 정의되지 않은 상위/개별 입력 필드와 review_status, reviewed_by, fingerprint 등 서버 관리 필드는 금지된다. JSON에는 NaN/Infinity 사용 금지. failed에서는 changes가 비어 있어야 한다. 삭제 후보는 success + collection_complete=true에서만 허용된다.

## 3. 응답과 재시도

```json
{
  "status": "success",
  "check_run_id": "00000000-0000-4000-8000-000000000001",
  "received_changes": 3,
  "created_changes": 3,
  "duplicate_changes": 0,
  "notifications_created": 6,
  "replayed": false
}
```

위는 수신 관리자 2명인 예시. 응답 status는 저장 성공을 나타내며 수집 결과 status와 다르다. notifications_created는 DB 알림 건수이며 이메일 성공 수가 아니다. 실행 이력의 건수는 수집기가 보고한 값이다.

| HTTP | 의미 | 처리 |
|---|---|---|
| 201 | 신규 검사 저장 | 성공 처리 |
| 200 | 동일 실행 재전송 | 성공 처리, replayed=true |
| 400 | 검증 실패 | 데이터 수정 및 원인 확인, 무조건 재시도 금지 |
| 403 | 토큰 누락/불일치 | Secret 확인 |
| 405 / 415 | Method / Content-Type 오류 | 요청 수정 |
| 409 | 실행 ID 충돌 감지 | 중단 및 담당자 확인 |
| 503 / 네트워크 오류 / 일시적 5xx | 일시 장애 가능 | 동일 payload·ID로 제한된 backoff 재시도 |

새 실행에서도 최근 저장 변경과 동일 fingerprint이면 검사만 저장되고 변경/알림은 생략될 수 있다. 재전송의 전체 payload 동일성 검사는 현재 부분적이므로 반드시 원본 요청을 보존한다. 실패/부분 수집 보고가 201이어도 Snapshot 전체 갱신 금지.

## 4. 호출 예시 (Workflow에 넣을 수집기 측 코드)

```python
import os
import requests

# payload는 수집/비교 단계에서 생성 후 고정해 둔 dict
response = requests.post(
    os.environ['POLICY_UPDATE_API_URL'],
    json=payload,
    headers={'Authorization': 'Bearer ' + os.environ['POLICY_UPDATE_API_TOKEN']},
    timeout=(10, 120),
    allow_redirects=False,
)
if response.status_code not in (200, 201):
    raise RuntimeError(f'Policy ingestion HTTP {response.status_code}')
result = response.json()
if result.get('status') != 'success' or not result.get('check_run_id'):
    raise RuntimeError('Unexpected ingestion response')
# 전체 수집 성공 조건까지 확인한 뒤에만 Snapshot 갱신
```

requests 설치 필요. 예시는 재시도·Snapshot 저장·수집 자체를 구현하지 않는다. Workflow에서 공공데이터 API 키 및 POLICY_UPDATE_API_TOKEN은 Secrets, URL은 환경별 변수로 주입한다. 최초 실행은 기준 Snapshot 확보 전략을 합의해 대량 신규 알림을 방지한다. 정기 실행 시간은 팀 합의 후 cron 설정(시간대 명시/확인), workflow_dispatch도 지원한다.

## 5. 인수인계 완료 기준

- [ ] 기존 수집 코드 및 정책 ID/region 규격 합의
- [ ] Snapshot 저장 위치 및 갱신/복구 전략 확정
- [ ] 완전 수집 검증과 신규·수정·삭제 후보 감지 단위 테스트
- [ ] GitHub Actions 정기/수동 실행, 출처별 순서 보장
- [ ] HTTPS 운영 URL 및 Secrets 설정
- [ ] 신규·변경 없음·부분 실패·실패·재전송 외부 연동 테스트
- [ ] Django Admin에 검사 이력·변경·알림 표시 확인
- [ ] API 실패 시 Snapshot 미갱신 및 재시도 검증

Django 구현 및 로컬 테스트는 완료됐으나 실제 GitHub runner→배포 서버 연결은 아직 검증하지 않았다.
