# Django–FastAPI 연동 API 및 운영 가이드

작성일: 2026-12-02 | 로컬 개발 기준

## 1. 환경변수

프로젝트 루트 `.env`에 설정하고, 실제 토큰은 Git에 올리지 않는다. `.env.example`에는 빈 토큰 및 기본값만 기록한다.

```dotenv
PROFILE_SERVICE_TOKEN=
DJANGO_PROFILE_BASE_URL=http://127.0.0.1:8001
DJANGO_PROFILE_TIMEOUT=3
```

| 변수 | 의미 |
|---|---|
| `PROFILE_SERVICE_TOKEN` | Django와 FastAPI가 공유하는 별도 서비스 인증 토큰. 미설정 시 인증 실패 |
| `DJANGO_PROFILE_BASE_URL` | Django 서버 origin. 기본 `http://127.0.0.1:8001`; 경로·쿼리·인증정보는 넣지 않음 |
| `DJANGO_PROFILE_TIMEOUT` | httpx 연결/읽기 등 단계별 timeout(초). 기본 3, 0 초과 30 이하 |

토큰 신규 생성이 필요할 때만 다음 명령을 실행한다. 이미 양쪽이 동일한 토큰을 사용 중이면 유지한다.

```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
```

현재 Compose는 Django에 `.env`를 전달하며 포트 `127.0.0.1:8001`을 노출한다. FastAPI는 호스트에서 실행하므로 위 주소를 사용한다. 추후 FastAPI도 같은 Compose 네트워크에서 실행한다면 Django 서비스명과 내부 포트로 변경하고 Django `ALLOWED_HOSTS` 및 네트워크 정책을 맞춘다. `POLICY_UPDATE_API_TOKEN`과는 별개다.

## 2. Django 내부 프로필 API

`GET /api/internal/profile/`

요청 헤더:

```http
Authorization: Bearer <PROFILE_SERVICE_TOKEN>
Accept: application/json
Cookie: sessionid=<현재 브라우저 Django 세션 키>
```

성공 응답 (200, 예시):

```json
{
  "profile": {
    "household": "alone",
    "household_size": 1,
    "birth_year": 1950,
    "income_statuses": ["basic_pension"]
  }
}
```

세션 또는 프로필이 없으면 `200 {"profile": null}`. 토큰 누락·불일치·서버 토큰 미설정은 403. 인증된 POST 등 쓰기 요청은 405. GET/HEAD/OPTIONS만 허용하며 응답 캐시를 금지한다. 프로필 UUID를 요청으로 받지 않는다.

| 필드 | 허용 값 |
|---|---|
| `household` | `alone`, `elderly_couple`, `with_family`, `with_grandchild`, null |
| `household_size` | 1–10 정수 또는 null. 가구 유형과 일치해야 함 |
| `birth_year` | 1900년부터 현재 연도까지 또는 null |
| `income_statuses` | `basic_livelihood`, `near_poverty`, `basic_pension`, `none`, `unknown` 중 중복 없는 배열. `none`과 `unknown`은 단독 선택. 빈 배열 가능 |

기존 브라우저 CRUD `GET/PUT/PATCH/DELETE /api/profile/`는 유지한다. 기존 CSRF 검증 및 서버 세션 기반 권한 규칙도 유지한다.

## 3. FastAPI 채팅 API 변경

`POST /api/chat`

```json
{
  "question": "저는 기초연금을 받을 수 있나요?",
  "session_id": null,
  "region": {"kind": "region", "sido_name": "경기도", "sigungu_name": "안양시"},
  "conversation_region": null,
  "use_saved_profile": true
}
```

- `question`: 1~2000자, 기존 검증 유지.
- `session_id`: 이전 대화 UUID 또는 null.
- `region`, `conversation_region`: 기존 지역 계약 유지.
- `use_saved_profile`: 기본 true. false이면 Django 조회 생략.
- `profile`: 하위 호환용 deprecated 필드. 유효한 값이 들어와도 답변 생성에는 사용하지 않는다. 잘못된 형식은 기존 Pydantic 검증으로 422가 발생할 수 있다. 신규 프론트는 필드를 보내지 않는다.
- 브라우저 세션은 본문이 아닌 쿠키로 전달한다.

응답 확인 항목: `answer`, `answer_status`, `session_id`, `sources`, `profile_used`, 기존 지역 및 안전 관련 필드. `profile_used`는 개인화 지침 사용 여부이며 프로필 조회 성공 여부와 동일하지 않다.

## 4. 예외 처리

| 상황 | 동작 |
|---|---|
| 쿠키 없음 또는 32자리 소문자 영숫자 형식 불일치 | 조회 없이 일반 답변 |
| 프로필 미존재 | 일반 답변 |
| 사용 거부 | 조회 없이 일반 답변 |
| 인증 실패, 설정 오류, 비정상 HTTP 응답, timeout, 잘못된 JSON/schema | `ProfileLookupError` 처리 후 일반 답변 |
| 구형 요청 본문 프로필 존재 | 본문 값으로 대체하지 않음 |
| 실제 채팅 처리 ValueError | 기존 HTTP 400 |
| 실제 채팅 처리 기타 예외 | 기존 HTTP 503 |

조회 오류는 `Django profile lookup failed; continuing without profile` 경고를 남긴다. 별도 장애 표시 필드는 이번에 추가하지 않았다. 로그에 인증 토큰·세션 쿠키·프로필 원문을 남기지 않도록 운영 설정도 확인한다.

## 5. 로컬 실행

프로젝트 루트 PowerShell 기준. 기존 RAG 설정 및 DB 볼륨은 유지한다.

```powershell
# Django 코드 또는 환경변수가 바뀐 경우
docker compose up -d --build django
docker compose exec django python manage.py check
# FastAPI (별도 터미널)
.\.venv\Scripts\python.exe -m uvicorn backend.src.main:app --port 8000
# React (별도 터미널)
cd frontend
npm run dev
```

PostgreSQL, Qdrant, Neo4j-v3는 기존 정상 실행 상태를 유지한다. 신규 마이그레이션 및 RAG 재적재는 불필요하다. httpx 설치 여부는 `python -c "import httpx; print(httpx.__version__)"`로 확인할 수 있다. 의존성 누락 시 프로젝트의 기존 패키지 관리 방식을 이용한다.

## 6. 테스트 결과 (2026-12-02 로컬)

| 검사 | 결과 | 실행 시간 |
|---|---|---|
| Django profiles + policy_updates | 59/59 PASS | 3.112s |
| FastAPI Django Client | 7/7 PASS | 0.028s |
| FastAPI 채팅 연동 | 6/6 PASS | 0.104s |
| 합계 | 72/72 PASS | — |
| Frontend TypeScript | 오류 출력 없음 | — |

사용자가 제공한 실행 결과 기준이며, 별도의 전체 RAG 테스트 결과는 포함하지 않는다.

```powershell
docker compose exec django python manage.py test profiles policy_updates --verbosity 2
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_django_profile_client.py -v
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_chat_django_integration.py -v
cd frontend
npx tsc --noEmit
cd ..
```

Django 테스트는 임시 테스트 DB를 사용하며 종료 시 이를 삭제한다. Client 및 채팅 API 테스트는 HTTP/서비스 호출을 Mock 처리하여 인증정보 전달, 미존재, 장애, 본문 위조 무시, 사용 거부 및 지역 전달을 검증한다.

### 브라우저 검증

확인 완료: 프로필 저장 후 질문, Network → chat → Payload에서 `profile` 미전송 및 Response의 `profile_used: true` 확인.

추가 수동 검증 항목 (개별 완료 기록 미확보): 새 대화에서 타인 질문, 프로필 수정·삭제 후 재질문, 시크릿 창 세션 격리, 실제 Django 장애 시 응답 유지, 저장·삭제 실패 시 사용 거부. `profile_used`만으로 자연어 답변의 정확성을 판단하지 않는다.

## 7. 배포 및 PR 체크

- 실제 `.env`/토큰/쿠키/개인정보를 커밋하지 않는다.
- `.env.example`에 신규 변수 세 개를 반영한다. httpx가 프로젝트 의존성 선언에 포함되어 있는지 확인한다.
- 외부에서 내부 API로 접근할 수 없도록 운영 reverse proxy와 네트워크를 설정한다.
- 대화 ID 소유권 검증, HTTPS·쿠키 설정, 전체 RAG 회귀 검증은 별도 수행한다.
