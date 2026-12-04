# SKN36-3rd-3Team

## 고령층을 위한 친절한 정책 안내 RAG 챗봇

고령층이 복잡한 정책·복지 정보를 쉬운 말로 이해할 수 있도록 돕는 팀 프로젝트입니다. 공식 정책 문서와 데이터셋·API에서 필요한 근거를 검색한 후 답변하는 RAG(Retrieval-Augmented Generation) 방식을 활용할 예정입니다.

현재 FastAPI·프론트엔드·검색/DB 적재 코드와 기존 실험용 데이터가 있습니다. 새 지역 수집본은 검토 후보이며 서비스 DB와 검색 인덱스에 자동 반영되지 않았습니다.

## 4차 최종 산출물 (AI 활용 애플리케이션 개발)

서비스 이름은 **실버talk**입니다. 어르신과 보호자가 지역과 생활 말로 복지 지원을 묻고, 공식 자료에 근거한 쉬운 답과 신청 방법을 받는 LLM 연동 웹 애플리케이션입니다.

| 필수 산출물 | 위치 |
|---|---|
| 요구사항 정의서 | [docs/산출물/4차_요구사항_정의서.md](docs/산출물/4차_요구사항_정의서.md) |
| 화면설계서 | [docs/산출물/4차_화면설계서.md](docs/산출물/4차_화면설계서.md) (실제 화면 캡처: [images](docs/산출물/images/)) |
| 개발된 LLM 연동 웹 애플리케이션 | 화면 [frontend/](frontend/), 채팅 서버 [backend/](backend/), RAG·LLM 처리 [src/](src/), 사용자 정보·관리자 [django_backend/](django_backend/), 배포 설정 [deploy/](deploy/) |
| 시스템 구성도 | [docs/산출물/4차_시스템_구성도.md](docs/산출물/4차_시스템_구성도.md) |
| 테스트 계획 및 결과 보고서 | [docs/산출물/4차_테스트_계획_및_결과_보고서.md](docs/산출물/4차_테스트_계획_및_결과_보고서.md) (시험 증빙: [data/eval/v4/results/tc_20261203](data/eval/v4/results/tc_20261203/)) |
| 발표 자료 (참고) | [docs/산출물/4차_발표자료.pdf](docs/산출물/4차_발표자료.pdf) — 2026-12-04 발표본. 발표 뒤에 고친 내용(대화 주인 확인, TC17)은 위 문서에 반영 |

프로젝트 기간은 2026-11-02 ~ 2026-12-04입니다(3차 프로젝트에서 이어서 진행). Lightsail 배포본으로 2026-12-04에 시연했고, 시연 뒤 비용 때문에 배포 서버 운영은 중지했습니다.

네 문서는 요구사항 번호(FR) ↔ 화면 번호(SC) ↔ 시험 번호(TC)로 서로 연결됩니다. 구성도와 흐름도는 Mermaid로 작성해 GitHub 화면에서 그림으로 보입니다.

### 실행 방법 (로컬)

1. `.env.example`을 `.env`로 복사하고 OpenAI 키와 DB 접속 값을 채웁니다. `.env`는 커밋하지 않습니다.
2. `docker compose up -d`로 Qdrant·Neo4j·PostgreSQL을 켭니다.
3. 채팅 서버: `pip install -r requirements.txt` 후 `python -m uvicorn backend.src.main:app --port 8000 --env-file .env`
4. 화면: `cd frontend && npm install && npm run dev`

검색 데이터(Qdrant·Neo4j)는 저장소에 들어 있지 않아 별도 적재가 필요합니다. 적재 절차와 배포 구성은 [docs/4차_RAG_전체흐름_및_구축명세.md](docs/4차_RAG_전체흐름_및_구축명세.md)와 [docs/AWS-deploy](docs/AWS-deploy/)를 확인하세요. 단위 시험은 `python -m unittest discover -s tests`로 실행합니다.

## 데이터 갱신 작업

`python -m scripts.build_local_welfare_candidate --output-dir /tmp/welfare-candidates`는 [PR #36의 통합 원본](data/staging/local_welfare/2026-11-25/merged_policies_raw.jsonl)을 확인하고 정규화 → 지역 후보 → 노인 관련성 → 검색 문서 → A/B 청킹 → 적재 전 검증을 **별도 폴더**에 실행합니다. [쉬운 수정 요약](docs/local-welfare-update/데이터_정합성_수정_요약.md)과 [검증 안내](src/welfare_preprocessing/README.md)를 확인하세요. 자동 분류와 `approval_status=pending`은 실제 신청 자격 또는 관리자 승인을 뜻하지 않습니다.

## 목표와 답변 원칙

- 정책의 지원 대상, 지원 내용, 신청 방법과 문의처를 쉽게 설명합니다.
- 지역·연령·신청 기간 등 조건을 확인하고, 모르는 조건은 추가 질문합니다.
- 답변에 공식 출처 링크와 자료 기준일을 표시합니다.
- 검색 근거가 부족하거나 오래된 경우 확인이 필요하다고 안내합니다.
- 수급 자격을 임의로 확정하지 않고 공식 기관의 최종 확인을 안내합니다.
- 큰 글씨, 짧은 문장, 단계별 안내를 고려합니다. 구체적인 화면 구성은 팀 회의에서 결정합니다.

## 처리 흐름

공식 데이터 수집 → 정제 및 출처 기록 → 문서 분할 → 임베딩 및 검색 인덱스 구성 → 질문 관련 근거 검색 → 쉬운 말로 답변 및 출처 표시


## 협업 방법

1. 회의를 하고 나서 회의내용을 확인합니다.
2. 회의내용을 보고 각자 업무에 맞춰서 issue를 생성 및 담당자를 설정합니다.
3. dev에서 feature/이슈번호-작업명 브랜치를 만듭니다.
4. 문서 또는 코드를 작성한 뒤 dev 대상으로 PR을 생성합니다.
5. PR 본문에 관련 이슈를 연결합니다.
6. 리뷰 병합 후 이슈와 보드를 완료 처리합니다.
7. 기본 브랜치가 dev이므로 이슈 자동 종료 여부도 확인합니다.
 
* 주의사항 *
- API 키, 개인정보, 사용 권한을 확인하지 않은 원본 데이터는 커밋하지 않습니다.
- 회의에서 정하지 않은 내용은 '검토 중'으로 구분합니다.
