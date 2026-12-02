## Django–FastAPI–LLM 개인화 연동

사용자가 입력한 '우리 집 정보'는 Django와 PostgreSQL에서 관리한다. 채팅 요청 시 FastAPI가 브라우저의 Django 세션 쿠키 및 내부 서비스 토큰으로 Django의 읽기 전용 API를 호출해 프로필을 가져오며, 기존 LangGraph의 답변 생성 단계에 전달한다. Frontend는 프로필 원문을 채팅 요청에 포함하지 않는다. 기존 RAG 검색 및 DB 구조는 유지한다.

### 설정

루트 `.env`에 다음 변수를 추가한다. 실제 서비스 토큰은 안전하게 생성하여 Django와 FastAPI에 동일하게 설정한다.

```dotenv
PROFILE_SERVICE_TOKEN=
DJANGO_PROFILE_BASE_URL=http://127.0.0.1:8001
DJANGO_PROFILE_TIMEOUT=3
```

프로필 저장·삭제 및 일반 복지 채팅을 기존 화면에서 이용할 수 있다. Django 내부 조회 실패 시 저장 프로필 없이 일반 답변을 생성한다. 배포 시 내부 API는 외부에 노출하지 않는다.

### 상세 문서

- [연동 아키텍처 및 데이터 흐름](docs/django-llm-integration.md)
- [API 명세, 환경변수 및 테스트](docs/django-llm-api.md)

로컬 검증(2026-12-02): Django 59개, FastAPI Client 7개, 채팅 API 6개 테스트 통과(총 72개), TypeScript 검사 통과. 실제 브라우저에서 프로필 본문 미전송 및 개인화 지침 사용을 확인했다. 운영 환경 보안 및 전체 RAG 회귀 검증은 후속 작업이다.
