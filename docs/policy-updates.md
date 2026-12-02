# 정책 변경 관리 시스템 — Django 개발 및 운영 가이드

작성일: 2026-12-02 | 대상: 전체 팀원 | 상태: Django 구현 및 로컬 검증 완료, 외부 자동화·실제 이메일 수신 미검증

## 1. 목적 및 담당 범위

공공데이터 복지정책의 신규·수정·삭제 후보를 외부 수집기가 감지하면 Django가 변경 내역을 저장하고 관리자에게 알린다. 관리자는 원본 비교 및 승인·반려를 수행한다. 승인 자체는 RAG 갱신을 실행하지 않는다.

| 담당 | 작업 | 상태 |
|---|---|---|
| Django | 수신 API, 인증, 검증, PostgreSQL, Admin, 알림, SMTP 설정 | 로컬 검증 완료 |
| GitHub Actions | 원본 API 수집, Snapshot 보관 및 비교, 정기 실행, API 전송 | 인수인계 |
| AWS | 서버 HTTPS 접근, 비밀값 주입, SES SMTP 및 실제 수신 | 인수인계 |
| RAG | 승인 데이터 반영, 청킹, 임베딩, Qdrant·Neo4j 갱신 및 롤백 | 후속 이슈 |

Snapshot은 외부 수집기의 비교 기준이다. Django Snapshot Model은 만들지 않는다. 변경된 정책의 before_data/after_data는 Django에 보존한다. Snapshot 저장 위치(S3 등)는 수집 담당자가 확정한다.

## 2. 아키텍처

```mermaid
flowchart TD
    A[GitHub Actions] --> B[공공데이터 수집 및 검증]
    S[(외부 Snapshot)] --> C[ID 및 Hash 비교]
    B --> C
    C --> D[POST /api/policy-updates/ingest/]
    D --> E[Bearer 인증 및 Serializer]
    E --> F[Ingestion Service / PostgreSQL transaction]
    F --> G[(검사 이력 / 변경 이력 / 알림)]
    G --> H[Django Admin 검토]
    F -->|commit 이후| I[Email Backend / SES 예정]
    D -->|수집 및 전송 성공 확인| S
    H -. 후속 이슈 .-> J[Qdrant / Neo4j 갱신]
```

기존 profiles 앱과 FastAPI 채팅 API는 유지한다. 정책 변경 수신은 LLM을 호출하지 않는다. PostgreSQL 전용 advisory lock을 사용한다.

## 3. DB 설계

```mermaid
erDiagram
    POLICY_CHECK_RUN ||--o{ POLICY_CHANGE : detects
    POLICY_CHANGE ||--o{ NOTIFICATION : generates
    AUTH_USER ||--o{ NOTIFICATION : receives
    AUTH_USER o|--o{ POLICY_CHANGE : reviews
```

| 테이블 | 주요 필드 | 제약조건 |
|---|---|---|
| policy_updates_policycheckrun | UUID id, source, external_run_id, started_at, completed_at, status, collection_complete, total_count, added_count, modified_count, deleted_count, error_message, created_at | source+external_run_id 유일, 시간 순서, 실패 시 변경 0건, 불완전 수집 시 삭제 후보 금지 |
| policy_updates_policychange | UUID id, check_run FK, policy_id, policy_name, change_type, before_data, after_data, changed_fields, fingerprint, review_status, reviewed_by FK, reviewed_at, review_note, detected_at, created_at | 실행별 policy_id 및 fingerprint 유일, 변경 유형별 JSON null 조건, 검토 담당자·시간 일관성 |
| policy_updates_notification | UUID id, policy_change FK, recipient FK, title, message, is_read, created_at, read_at | 변경+수신자 유일, 읽음 상태·시간 일관성 |

FK는 PROTECT를 사용한다. source는 검사 이력에서 참조한다. 지역은 삭제 후보의 before_data.region 또는 그 외 after_data.region에서 추출하며 없으면 미확인이다. 변경 요약은 화면에서 계산한다. review_note 필드는 있지만 현재 관리자 입력 UI는 별도 구현하지 않았다.

## 4. 파일 구조 및 책임

```text
django_backend/
  config/settings.py       # 앱, 인증 토큰, 이메일 환경변수
  config/urls.py           # API routing
  policy_updates/
    models.py              # DB 및 유효성 제약
    admin.py               # 읽기 전용 원본, 검색, 지역 필터, 승인/반려
    serializers.py         # 요청 데이터 검증
    permissions.py         # Bearer 토큰 검증
    views.py               # HTTP 응답 및 오류 처리
    urls.py                # ingest 경로
    services/
      __init__.py
      ingestion.py         # 원자적 저장, 실행별/실행 간 중복 방지
      notifications.py     # 관리자별 알림 및 commit 이후 이메일
    migrations/0001_initial.py
    tests.py
```

루트 `.env.example`에는 필요한 변수명과 안전한 예시값만 기록한다. `.env`와 실제 인증정보는 커밋 금지. Docker Compose의 django 서비스에 설정을 주입한다.

## 5. 관리자 운영

Superuser로 `/admin/`에 접속한다. Policy Managers 그룹에 다음 권한만 부여하고 활성 Staff 계정을 그룹에 추가한다. Superuser 권한 및 profiles/auth 관련 권한은 부여하지 않는다.

- policy_updates.view_policycheckrun
- policy_updates.view_policychange
- policy_updates.change_policychange
- policy_updates.view_notification
- policy_updates.change_notification

검사 이력과 변경 이력은 공유하고 알림은 본인 것만 조회한다. 검토 대기 건에 대해 목록 Action으로 승인/반려하면 검토 담당자 및 시간이 기록된다. 원본 추가·삭제·직접 수정은 제한된다. 알림 읽음 Action은 수신자별로 독립적이다. 기존 알림은 새 관리자에게 소급 생성되지 않는다. 그룹과 계정은 DB 설정이므로 배포 환경에서 다시 생성해야 한다.

## 6. 실행 및 검증

프로젝트 루트에서:

```powershell
docker compose up -d --build django
docker compose exec django python manage.py check
docker compose exec django python manage.py showmigrations policy_updates
docker compose exec django python manage.py test profiles policy_updates --verbosity 2
```

새 환경에서 미적용 Migration이 있다면 `docker compose exec django python manage.py migrate --plan` 확인 후 `migrate` 실행. 기존 DB 볼륨 삭제 금지.

개발자 보고 기준 profiles 20개 및 policy_updates 32개 테스트 OK. 두 앱을 함께 실행했다는 로그는 별도 보관 권장(예상 52개). 이번 문서 작성 환경에서 재실행하지 않았다. 신규 테스트 구성: Serializer 9, API 9, rollback 1, Model/DB 4, Notification 2, Email 2, Admin 5. 실제 PostgreSQL 스키마 직접 확인은 별도 완료 증빙이 필요하다.

```powershell
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

psql에서 `\dt`, `\d policy_updates_policycheckrun`, `\d policy_updates_policychange`, `\d policy_updates_notification` 확인. 기존 profiles_userprofile, chat_sessions, chat_messages 유지 확인. 테스트 DB는 별도로 생성된다. 수동 테스트의 source=test 데이터는 개발 DB에 남아 있을 수 있으므로 운영 DB에 복사하지 않는다. 삭제가 필요하면 백업 및 대상 확인 후 알림→변경→검사 순으로 한정하여 처리한다.

## 7. 알려진 한계 및 운영 확인

- 전체 요청 Hash가 없어 동일 실행 ID 재전송 충돌 검사가 완전하지 않다. 수집기는 동일 실행 ID에 반드시 동일 payload를 사용한다.
- 실행 간 중복은 가장 최근에 저장된 변경의 fingerprint 기준이다. 순서 역전이나 관찰되지 않은 중간 상태, 동일 전환의 재발을 완벽히 판별하지 못한다. 필요시 baseline/version ID와 요청 Hash 도입을 검토한다.
- 이메일은 commit 이후 동기적으로 best-effort 발송한다. 실패 시 DB는 유지되지만 자동 재시도/발송 상태 테이블은 없다. 성공 응답은 이메일 수신을 보장하지 않는다.
- 외부 HTTPS 연결, 실제 SES 수신, 동시 요청 부하 검증은 미완료다. 수집 순서 및 Snapshot 동시 갱신 방지는 수집기 책임이다.
- 운영 환경에서 DEBUG 비활성화, ALLOWED_HOSTS, HTTPS, 비밀값 보호, 요청 크기 제한 및 접근 로그의 개인정보/토큰 제외를 확인한다.

## 8. 인수인계 문서

- [GitHub Actions API 연동](policy-update-ci.md)
- [AWS SES 연동](policy-update-email.md)
- [사용자 프로필](user-profile.md) (기존 문서)
