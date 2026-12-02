# Django–FastAPI–LLM 사용자 프로필 연동

- 작성일: 2026-12-02
- 대상: 실버talk 노인복지 RAG 챗봇
- 상태: 로컬 구현 및 주요 연동 검증 완료, 배포 검증 별도

## 1. 목적 및 변경 범위

기존에는 React가 Django에서 사용자 프로필을 조회하고 채팅 요청 본문에 함께 전달했다. 변경 후에는 FastAPI가 Django 내부 API에서 현재 브라우저의 프로필을 직접 조회한다. Django/PostgreSQL을 프로필의 원본으로 유지하고 클라이언트가 전달한 프로필을 답변 생성에 사용하지 않는다.

기존 프로필 CRUD, 정책 변경 관리, Qdrant·Neo4j 검색, 대화 기록 및 지역 관리 로직은 유지한다. 이번 변경에 필요한 DB 스키마 변경이나 신규 데이터 적재는 없다.

## 2. 아키텍처

```mermaid
flowchart TD
    UI[React / Vite] -->|프로필 CRUD| DJ[Django :8001]
    UI -->|질문, 지역, 쿠키, 사용 여부| FA[FastAPI :8000]
    FA -->|내부 GET + Bearer + sessionid| DJ
    DJ -->|세션 및 프로필 조회| PG[(PostgreSQL)]
    DJ -->|프로필 4개 필드 또는 null| FA
    FA -->|process_chat / ask_welfare| LG[LangGraph]
    LG --> Q[(Qdrant)]
    LG --> N[(Neo4j)]
    LG -->|기존 대화 기억| PG
    LG -->|근거 및 개인화 지침| LLM[LLM]
    LLM --> LG
    LG --> FA
    FA --> UI
```

### 요청 처리 순서

1. React는 질문, 대화 ID, 지역, 대화별 지역 기록 및 `use_saved_profile`을 FastAPI로 전달한다. 동일 출처의 브라우저 세션 쿠키도 전달된다.
2. FastAPI는 `use_saved_profile`이 참이면 `sessionid` 쿠키를 읽어 Django 내부 조회 API를 호출한다.
3. Django는 서비스 토큰을 검증하고 SessionMiddleware가 해석한 세션의 `profile_id`를 이용하여 PostgreSQL의 `profiles_userprofile`을 조회한다.
4. FastAPI는 반환된 네 필드를 `ChatProfile`로 검증한다. 프로필이 없거나 조회에 실패하면 `None`을 사용한다. 요청 본문의 구형 `profile` 값으로 대체하지 않는다.
5. 기존 `process_chat()` → `ask_welfare()` 경로로 프로필을 전달한다. LangGraph State의 `profile`이 답변 노드까지 전달된다.
6. 답변 노드는 검색된 정책 근거와 개인화 지침을 결합해 LLM 답변을 생성한다. `profile_used`는 개인화 지침 포함 여부를 나타낸다.

## 3. 식별자와 신뢰 경계

| 항목 | 역할 |
|---|---|
| `session_id` | FastAPI 대화 기록 UUID. 프로필 인증 수단이 아님 |
| `sessionid` | Django 브라우저 세션 쿠키. 로그인 없는 브라우저 단위 식별 |
| `profile_id` | Django 서버 세션에 저장된 프로필 UUID. 요청 본문으로 받지 않음 |
| `PROFILE_SERVICE_TOKEN` | FastAPI–Django 내부 서비스 인증. 사용자 식별과 별개 |

내부 API는 읽기 전용이며 UUID와 생성·수정 시각을 반환하지 않는다. 토큰이 없거나 불일치하면 접근을 차단하며, 비교에는 `hmac.compare_digest`를 사용한다. 내부 응답은 캐시하지 않고 HTTP 클라이언트는 요청마다 새로 생성한다. Redirect 및 환경 프록시 사용을 차단하여 쿠키·토큰 전달 범위를 제한한다.

## 4. LLM 개인화 원칙 (기존 유지)

- 프로필은 검색어, 검색 필터, 의도 확인, 근거 판정에 추가하지 않는다.
- `profile_context.py`의 `profile_scope()`로 질문 대상자를 판단한다. 본인 질문에는 활용하고 타인 질문에는 사용하지 않으며, 불명확하면 조건부로 사용한다.
- `welfare_answer.py`에서 `answer_profile_guidance()` 결과를 `user_profile_instructions`에 넣는다.
- 정책 문서에 실제 조건이 있을 때만 프로필과 연결하며, 수급 자격을 확정하거나 가구원 수 기준 및 금액을 임의로 산정하지 않는다. 이번 질문에서 새로 말한 사실이 저장값보다 우선한다.
- `profile_used: true`는 지침이 프롬프트에 포함됐다는 뜻이며, 답변 정확성이나 수급 자격을 보증하지 않는다.

## 5. 장애 및 데이터 관리

Django 조회 실패 시 경고 로그를 남기고 프로필 없이 기존 채팅 흐름을 실행한다. 채팅 요청에서 프로필 사용을 거부하면 조회 자체를 생략한다. 프론트는 저장·삭제 시도 중 또는 실패 후 현재 페이지 실행 동안 오래된 서버 프로필 사용을 억제한다. 성공하면 억제를 해제한다. 이 상태는 메모리에 있으므로 새로고침 후 지속되는 삭제 보장은 아니다.

프로필 삭제는 기존 대화 문장에 포함된 개인화 정보까지 삭제하지 않는다. 프로필 필드 자체의 추가 FastAPI 저장은 하지 않지만, 프로필을 참고한 답변은 기존 대화 기억에 남을 수 있다.

## 6. 변경 파일

| 경로 | 변경 |
|---|---|
| `django_backend/config/settings.py` | 서비스 토큰 환경변수 |
| `django_backend/profiles/permissions.py` | 내부 API 인증 |
| `django_backend/profiles/views.py` | 내부 조회 View |
| `django_backend/profiles/urls.py` | 내부 경로 등록 |
| `django_backend/profiles/test_internal_profile.py` | 내부 API 테스트 |
| `backend/src/services/django_profile_client.py` | Django HTTP 조회 및 검증 |
| `backend/src/api/chat.py` | 쿠키 기반 조회, 장애 대응 및 사용 거부 처리 |
| `backend/src/schemas/chat.py` | 사용 여부 필드, 구형 프로필 필드 deprecated |
| `frontend/src/pages/Chat.tsx` | 채팅 전 프로필 재조회 제거 |
| `frontend/src/api/http.ts` | 프로필 대신 사용 여부 전달 |
| `frontend/src/lib/profileStorage.ts` | 저장·삭제 실패 시 사용 억제 |
| `tests/test_django_profile_client.py` | 클라이언트 단위 테스트 |
| `tests/test_chat_django_integration.py` | 채팅 API 연동 테스트 |

## 7. 검증 및 후속 작업

로컬 자동화 테스트 72개 및 TypeScript 검사 통과. 실제 브라우저 요청에서 `profile` 필드가 없어도 `profile_used: true`가 반환되는 것을 확인했다. 세부 API, 실행 및 테스트 절차는 [API 명세](django-llm-api.md) 참고.

배포 전에는 내부 API의 외부 라우팅 차단, HTTPS와 쿠키 보안 설정, 서비스 토큰 비밀 관리 및 교체, FastAPI 대화 ID의 소유권 검증, 전체 RAG 회귀 테스트를 별도로 수행한다. 브라우저 세션 격리는 대화 기록 접근 제어를 대신하지 않는다. 사용자별 수동 테스트 및 실제 장애 상황 테스트는 개별 결과가 확보된 후 완료로 표시한다.
