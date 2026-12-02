# 사용자 프로필 관리 기능 — 개발 및 API 명세

- 프로젝트: 실버talk (노인 복지 Hybrid RAG 챗봇)
- 작성 기준: 2026-12-02 로컬 개발 및 테스트 결과
- 범위: Django `profiles` 앱, PostgreSQL, React ‘우리 집 정보’ 연동
- 관련 선행 작업: #48 Django 초기 환경 구축

## 1. 목적 및 범위

사용자가 ‘우리 집 정보’를 입력하면 서버에 저장하고, 같은 브라우저 세션에서 조회·수정·삭제할 수 있도록 한다. 일반 사용자 회원가입 및 로그인은 도입하지 않는다. Django Admin은 관리자 인증 및 권한에 따라 프로필을 관리한다. 기존 FastAPI의 채팅 API와 RAG 검색 구조는 유지한다.

기존 localStorage 기반 저장 방식은 Django REST API 기반으로 전환하였다. 정책 변경 감지, GitHub Actions 알림, `policy_updates` 앱 및 RAG 재적재는 별도 이슈에서 진행한다.

## 2. 시스템 구조

```mermaid
flowchart TD
    A[React: Home / ProfileSheet] --> B[profileStorage.ts]
    C[Chat.tsx] --> B
    B --> D[profile.ts]
    D --> E[Vite Proxy :5173]
    E -->|/api/profile/| F[Django :8001]
    F --> G[URL routing / UserProfileView]
    G --> H[UserProfileSerializer]
    H --> I[UserProfile / ORM]
    G --> S[Django Session]
    I --> P[(PostgreSQL welfare_db)]
    S --> P
    C -->|기존 chat 요청 + profile| E
    E -->|기타 /api 요청| K[FastAPI :8000]
    K --> R[LLM / RAG]
    K --> P
    M[Django Admin] --> I
```

프로필 CRUD는 FastAPI, LLM, Qdrant, Neo4j 없이 독립 실행 가능하다. 채팅 요청 시에는 Django에서 최신 프로필을 읽어 기존 FastAPI 요청 구조에 전달한다. 실제 개인화 답변 생성은 LLM 실행 문제 해결 후 별도로 검증한다.

## 3. 파일 구성 및 책임

| 경로 | 역할 |
|---|---|
| `django_backend/profiles/models.py` | 프로필 모델, 검증 함수, DB 제약조건 |
| `django_backend/profiles/migrations/0001_initial.py` | 프로필 테이블 생성 명세 |
| `django_backend/profiles/admin.py` | 관리자 목록, 검색, 필터, 권한 |
| `django_backend/profiles/serializers.py` | 직렬화·역직렬화, 입력 검증, PUT/PATCH 처리 |
| `django_backend/profiles/views.py` | CRUD, 세션 식별, CSRF, 응답 처리 |
| `django_backend/profiles/urls.py` | 앱 URL 연결 |
| `django_backend/config/urls.py` | 프로젝트 URL 연결 |
| `django_backend/config/settings.py` | 기존 PostgreSQL·세션 설정 유지, 한국어 및 시간대 설정 |
| `django_backend/profiles/tests.py` | 20개 자동화 테스트 |
| `frontend/vite.config.ts` | 프로필 요청은 Django, 기타 API는 FastAPI로 전달 |
| `frontend/src/api/profile.ts` | HTTP 요청, CSRF, camelCase/snake_case 변환 |
| `frontend/src/lib/profileStorage.ts` | 서버 기반 저장·조회·삭제 공통 로직 |
| `frontend/src/pages/Home.tsx` | 프로필 비동기 조회 및 저장 상태 관리 |
| `frontend/src/components/ProfileSheet.tsx` | 프로필 입력 및 서버 저장 안내 |
| `frontend/src/pages/Chat.tsx` | 질문 전 프로필 조회 및 기존 채팅 요청에 전달 |

## 4. 데이터베이스 설계

기존 PostgreSQL `welfare_db`에 `profiles_userprofile` 테이블을 추가한다. `chat_sessions`, `chat_messages`는 기존 FastAPI 관리 대상으로 유지한다.

| 필드 | PostgreSQL 자료형 | 제약 / 의미 |
|---|---|---|
| `id` | UUID | PK, 자동 생성 |
| `household` | VARCHAR(20) | NULL 허용, 가구 유형 |
| `household_size` | SMALLINT | NULL 허용, 1~10 |
| `birth_year` | SMALLINT | NULL 허용, 1900~현재 연도 (모델 상한 2100) |
| `income_statuses` | JSONB | 기본값 `[]`, 복수 수급 상태 |
| `created_at` | TIMESTAMPTZ | 최초 생성 시각 |
| `updated_at` | TIMESTAMPTZ | 마지막 수정 시각 |

```mermaid
erDiagram
    django_session ||..o| profiles_userprofile : "session_data 내 profile_id (논리적 연결)"
    django_session {
        varchar session_key PK
        text session_data
        datetime expire_date
    }
    profiles_userprofile {
        uuid id PK
        varchar household
        smallint household_size
        smallint birth_year
        jsonb income_statuses
        datetime created_at
        datetime updated_at
    }
```

위 관계는 설계상의 연결이며 실제 FK나 DB 수준의 1:1 제약은 아니다. 서버 세션의 `profile_id`로 조회 대상을 결정한다.

### 허용 값 및 검증

- 가구 유형: `alone`(독거), `elderly_couple`(노인 부부), `with_family`(가족 동거), `with_grandchild`(손주 동거), `null`.
- 가구원 수: 미입력 가능. 독거 1명, 노인 부부 2명, 가족·손주 동거 2~10명(입력한 경우).
- 출생 연도: 미입력 가능. 1900년 이상, 현재 연도 이하, 2100년 이하.
- 수급 상태: `basic_livelihood`, `near_poverty`, `basic_pension`, `none`, `unknown`의 배열. 중복 금지, `none` 또는 `unknown`은 단독 선택. 미입력은 `[]`.
- DB CheckConstraint는 가구 유형, 인원 범위, 출생 연도 1900~2100, 가구 유형과 인원 일치 여부를 검사한다. 현재 연도 및 JSON 배열 세부 규칙은 Python 모델 검증에서 처리한다.
- `UserProfile.save()`는 `full_clean()`을 호출한다. `bulk_create`, `QuerySet.update`, Raw SQL은 이 검증을 우회할 수 있으므로 주의한다.

## 5. REST API 명세

- 직접 접속: `http://localhost:8001/api/profile/`
- Frontend 개발 환경: `http://localhost:5173/api/profile/` (Vite Proxy)
- JSON 요청: `Content-Type: application/json`, 응답 요청: `Accept: application/json`
- 소유자 식별: Django 세션 쿠키 (`sessionid`, 기본 설정 기준). 프로필 ID를 URL이나 요청 본문으로 전달하지 않는다.
- 변경 요청: CSRF 쿠키(`csrftoken`)의 값을 `X-CSRFToken` 헤더로 전달한다. 먼저 GET 요청으로 쿠키를 발급받는다.

| Method | 요청 | 성공 응답 | 동작 |
|---|---|---|---|
| GET | 본문 없음 | 200 | 현재 세션 프로필 조회, 없으면 `{"profile":null}` |
| PUT | 전체 입력 데이터 | 201 / 200 | 최초 생성 / 전체 교체. 생략 필드는 기본값으로 초기화 |
| PATCH | 변경할 필드만 | 200 | 기존 값과 합쳐 검증 후 일부 변경. 프로필이 없으면 404 |
| DELETE | 본문 없음 | 204 | 현재 프로필 및 세션 연결 삭제. 이미 없어도 204 |

### 요청 예시 (PUT)

```json
{
  "household": "alone",
  "household_size": 1,
  "birth_year": 1950,
  "income_statuses": ["basic_pension"]
}
```

### 응답 예시 (201 Created / 200 OK)

```json
{
  "profile": {
    "id": "00000000-0000-4000-8000-000000000001",
    "household": "alone",
    "household_size": 1,
    "birth_year": 1950,
    "income_statuses": ["basic_pension"],
    "created_at": "2026-12-02T10:00:00+09:00",
    "updated_at": "2026-12-02T10:00:00+09:00"
  }
}
```

위 UUID와 시간은 예시이다. `id`, `created_at`, `updated_at`은 읽기 전용이며 요청 본문에 포함하면 400 응답을 반환한다. 정의되지 않은 필드도 거부한다. PUT/PATCH 결과가 네 입력 항목 모두 비어 있으면 프로필을 생성하지 않거나 기존 프로필을 삭제하고 200 및 `{"profile":null}`을 반환한다.

### 오류 응답

| 코드 | 의미 |
|---|---|
| 400 | 입력값 또는 필드 검증 실패 |
| 403 | CSRF 검증 실패 (Django 기본 HTML 오류 페이지일 수 있음) |
| 404 | PATCH 대상 프로필 없음 |
| 405 | 지원하지 않는 HTTP Method |
| 415 | 지원하지 않는 요청 Content-Type |

400 응답 예시:

```json
{"household_size": ["혼자 사는 경우 함께 사는 사람 수는 1명입니다."]}
```

## 6. 개인정보 보호 및 관리자 권한

- 서버 세션에 UUID를 저장하고 요청자가 제시한 ID로 다른 프로필을 조회하지 않는다.
- 비로그인 요청에도 `csrf_protect`를 적용하고 `ensure_csrf_cookie`로 토큰 발급을 지원한다.
- `never_cache`로 개인정보 응답의 캐싱을 제한한다.
- 변경 요청에는 `transaction.atomic`, 기존 프로필 조회에는 `select_for_update()`를 적용한다.
- 기존 localStorage 데이터는 자동 업로드하지 않으며 성공한 저장·삭제 후 기존 키를 제거하도록 시도한다.
- 프로필 조회에 실패하면 채팅에서는 프로필 없이 요청하도록 한다. 저장·삭제 실패 후 오래된 정보 전송 억제는 현재 페이지 실행 범위에 한정된다.

| 관리자 기능 | Superuser | 일반 Staff |
|---|---|---|
| 프로필 목록 및 상세 조회 | 가능 | 조회 권한 필요 |
| 프로필 생성·수정 | 가능 | 불가 |
| 개별 삭제 | 가능 | 삭제 권한 필요 |
| 일괄 작업 | 불가 | 불가 |

관리자 목록에는 가구 유형, 인원, 출생 연도, 수급 상태가 표시된다. `actions=None`으로 일괄 작업을 차단한다. 향후 정책 관리 담당자에게는 프로필 조회·삭제 권한을 부여하지 않는 것을 권장한다. 권한 테스트는 구현 범위 내에서 통과했으나 운영 담당자 그룹의 실제 구성은 별도 작업이다.

## 7. 로컬 실행 및 테스트

Windows PowerShell, 저장소 최상위 경로 기준. 기존 `.env`와 DB 볼륨을 유지한다. 최초 환경 구축은 기존 Django 실행 가이드를 참고한다.

```powershell
docker compose up -d --build postgres django
docker compose exec django python manage.py check
docker compose exec django python manage.py migrate --plan
docker compose exec django python manage.py migrate profiles
docker compose exec django python manage.py showmigrations profiles
```

최초 설치에서 Django 기본 Migration이 아직 적용되지 않았다면 계획을 확인하고 `python manage.py migrate` 전체 적용이 필요하다. 이미 적용된 Migration은 재실행할 필요가 없으며 기존 `0001_initial.py`는 Git에 포함한다.

별도 터미널:

```powershell
cd frontend
npm install
npx tsc --noEmit -p tsconfig.app.json
npm run dev
```

Frontend: `http://localhost:5173/`, Django Admin: `http://localhost:8001/admin/`. 기존 관리자 계정을 사용하며 필요한 경우에만 `createsuperuser`를 실행한다.

### 자동화 테스트

```powershell
docker compose exec django python manage.py test profiles --verbosity 2
```

기본 설정 기준 별도 `test_welfare_db`를 생성·삭제하므로 기존 서비스 데이터는 변경하지 않는다. DB 계정에는 테스트 DB 생성 권한이 필요하다. `Found 0 test(s)`가 나오면 로컬 `tests.py` 저장 및 Docker 재빌드 여부를 확인한다.

### DB 직접 확인

```powershell
docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

```sql
\dt
\d profiles_userprofile
SELECT id, household, household_size, birth_year, income_statuses, updated_at
FROM profiles_userprofile ORDER BY updated_at DESC;
SELECT COUNT(*) FROM chat_sessions;
SELECT COUNT(*) FROM chat_messages;
\q
```

개인정보 조회 결과는 공개 PR 또는 로그에 첨부하지 않는다. `docker compose down -v` 및 기존 DB 디렉터리 삭제는 금지한다.

## 8. 검증 결과 (2026-12-02)

사용자 로컬 실행 결과 및 보고 기준이며, 문서 작성 시 운영 환경에 재접속하여 독립적으로 재실행한 것은 아니다.

| 검증 | 결과 |
|---|---|
| Django System Check | 통과 |
| profiles.0001_initial | 적용 완료 |
| Admin 메뉴 및 프로필 저장 | 확인 |
| GET / PUT / PATCH / DELETE | 수동 검증 통과 |
| 잘못된 입력, 세션 격리, CSRF | 수동 검증 통과 보고 |
| Vite Proxy GET | 200 OK 확인 |
| Frontend 저장 및 PostgreSQL 직접 조회 | 확인 |
| Frontend 수정·새로고침·시크릿 모드 | 진행 완료 보고 기준 (개별 출력 미첨부) |
| Frontend 삭제 및 다른 행 보존 | PostgreSQL 2행 → 1행 확인 |
| TypeScript | 검사 통과 보고 |
| Django 자동화 테스트 | 20/20 통과, 1.740초 |
| 실제 FastAPI/RAG 개인화 응답 | 미검증 (모델 로딩 메모리 오류) |

자동화 테스트 구성: Model 4개, Serializer 4개, API 및 보안 7개, Admin 권한 5개. 테스트 대상에는 잘못된 데이터 거부, PUT/PATCH 차이, UUID 유지, 세션 격리, ID 주입 거부, CSRF 토큰 누락/위조, 빈 프로필 삭제 및 관리자 권한 제한이 포함된다.

## 9. 기존 시스템 영향 및 잔여 위험

- 신규 Migration은 프로필 모델을 추가하며 기존 채팅 테이블을 변경하도록 설계하지 않았다. 실제 FastAPI 전체 회귀 테스트 및 이전 데이터와의 정밀 비교는 미완료이다. 기존 대화 테이블 행 수 비교는 보조 검증 수단이지 완전한 데이터 동일성 증명이 아니다.
- Vite의 `/api/profile/` 규칙을 일반 `/api`보다 앞에 배치한다. 기존 FastAPI의 기타 요청 경로는 유지한다. 운영 reverse proxy에도 동일한 경로 분리가 필요하다.
- LLM의 메모리 할당 오류(Windows OS error 1455)는 별도 이슈로 유지한다. Qdrant 및 Neo4j 재적재가 이번 프로필 기능에 필요한 것은 아니다.
- 세션은 사람의 신원을 인증하지 않는다. 공용 브라우저에서는 정보 공유 위험이 있고 쿠키 삭제·만료 시 프로필 연결을 잃는다. 만료 후 남은 프로필의 보존·파기 정책은 아직 구현하지 않았다.
- 프로필 변경 트랜잭션과 세션 Middleware 저장은 완전히 원자적이지 않다. 동시 최초 생성 시 중복/고립 레코드 가능성이 있으므로 후속 보완이 필요하다.
- 운영 환경에서는 HTTPS, `DEBUG=False`, 안전한 세션/CSRF 쿠키, 호스트 및 Origin 설정, 관리자 최소 권한, 개인정보 조회 감사 및 보존 정책을 검토해야 한다. 기본 Django Admin 기록만으로 단순 조회 감사가 완성되지 않는다.
- 프로필 삭제는 기존 대화 기록에 포함된 정보까지 삭제하지 않는다. 대화 데이터 보존·삭제 정책은 별도 범위이다.
- 정책 데이터 변경 감지/알림, GitHub Actions CI 및 실제 운영 배포는 이번 구현 범위에 포함되지 않는다.

## 10. PR 제출 전 확인

- [ ] `git status --short`, `git diff --stat`, `git diff`로 변경 범위 확인
- [ ] `profiles/migrations/0001_initial.py` 및 `tests.py` 포함
- [ ] `.env`, `.venv`, `node_modules`, `db.sqlite3`, DB 볼륨·백업, 개인정보 테스트 출력 제외
- [ ] 기존 README의 Django 가이드에 본 문서 링크 추가
- [ ] 실제 FastAPI 전체 회귀 테스트 미완료 및 LLM 오류를 PR에 명시
- [ ] dev 대상 PR 생성 및 리뷰 후 Merge
