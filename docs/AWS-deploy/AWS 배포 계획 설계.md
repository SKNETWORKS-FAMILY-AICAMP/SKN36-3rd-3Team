# 실버톡 AWS 배포 계획 설계 — Amazon Lightsail

설계는 **2026년 12월 2일**, 배포와 시험 기록은 **12월 3일** 기준이다. 문서의 시각은 모두 한국시간(KST)이다. 초기에는 팀 IP로 접속을 제한해 검증했고, 이후 다른 팀도 링크로 실버톡을 이용하고 우리 팀만 Django 관리자 기능을 사용하는 단기 시연 구성을 정했다. 정리 일정은 11절에 있다.

## 0. 12월 3일 실행 인수인계

**상태는 배포 완료 · 실서비스 시험 완료 · 삭제 예정**이다. Lightsail에서 앱과 DB를 기동하고 브라우저의 HTTPS 채팅과 Django 관리자 화면을 확인했다. GitHub Actions 수동 실행으로 가상 정책을 제출해 관리자 알림을 만들고 SES 메일까지 실제 수신했다. 삭제는 별도 일정으로 남겨 두었다.

### 0.1 배포 대상과 릴리스

| 항목 | 사용한 값 |
|---|---|
| AWS | 서울 `ap-northeast-2`의 Lightsail `silvertalk-demo` 1대. Ubuntu 24.04 LTS `linux/amd64`의 범용 8GB 구성을 사용했다. |
| 접속 | Lightsail 고정 IPv4 `43.203.56.114`. 실버톡 `https://43.203.56.114/`, Django 관리자 `https://43.203.56.114/admin/`. |
| 배포 커밋 | GitHub 기본 브랜치 `dev`의 `a9340b8b34387ad05f7538bda61d8d98c618756f`. PR #60의 배포 구성과 이후 채팅 수정이 포함됐다. |
| 작업 경로 | Windows의 별도 작업 트리 `SKN36-3rd-3Team-lightsail`에서 커밋을 고정했다. Ubuntu 앱 경로는 `/srv/silvertalk`다. |
| 서버 도구 | Docker Engine `29.10.1`, Docker Compose `v5.8.1`, Nginx `1.24.0 (Ubuntu)`, Certbot `5.10.0`. |
| 데이터 | `nationwide_2026_11_26_6efc3b7671b3`, Qdrant 컬렉션 `welfare_chunks_v3_6efc3b7671b3`, 승인 청크 5,289개. |
| 인증서 | Let’s Encrypt의 6일짜리 고정 IPv4 인증서를 `/etc/letsencrypt/live/43.203.56.114/`에 발급했다. 출력에 기록된 만료일은 `2026-12-09`다. |

배포 작업 트리를 `origin/dev`로 옮긴 뒤 FastAPI와 React 양쪽 변경을 반영해 두 파일을 다시 만들었다. 소스 아카이브 내 커밋과 React 프로덕션 결과물을 확인했고, 채팅·Django 프로필 연동 테스트 17개가 통과했다. Windows에서 계산한 SHA-256 두 개는 Ubuntu에서 `sha256sum`으로 확인한 값과 모두 일치했다. [배포 커밋](https://github.com/SKNETWORKS-FAMILY-AICAMP/SKN36-3rd-3Team/commit/a9340b8b34387ad05f7538bda61d8d98c618756f) · [배포 실행 가이드](https://github.com/SKNETWORKS-FAMILY-AICAMP/SKN36-3rd-3Team/blob/a9340b8b34387ad05f7538bda61d8d98c618756f/deploy/README.md)

~~~text
8fa5879cc2af469c87b9d117823e6200635c38c795bf119355311b274ea5b5a0  silvertalk-source.tar
92dbb3bd39dddc031b4c5cbea2c0bc536ee4170303944651c2fe59c020c6eb2e  silvertalk-frontend.tar.gz
~~~

### 0.2 실제 실행 순서

1. **Lightsail과 SSH 준비.** 서울에 인스턴스를 생성하고 고정 IPv4를 연결했다. 초기에는 배포자 공인 IPv4에만 `22/TCP`를 허용하고 PowerShell의 OpenSSH로 `ubuntu`에 접속했다. Windows가 다른 사용자 그룹의 읽기 권한 때문에 `.pem`을 거부했을 때는 `icacls`로 해당 파일의 상속 권한과 `Authenticated Users` 권한을 제거했다.
2. **릴리스 전송과 압축 해제.** `scp`로 두 아카이브를 `/home/ubuntu/`에 전송하고 해시를 대조했다. `/srv/silvertalk`에 풀어 `docker-compose.deploy.yml`과 `frontend/dist/index.html`이 있는지 확인했다.
3. **도구와 환경 파일 준비.** 서버에 Docker Engine·Compose·Nginx·Certbot을 설치했다. `deploy/env/`의 예제로 `.env.deploy`, `.env.fastapi`, `.env.django`를 만들고 권한을 `0600`으로 설정했다. `PUBLIC_ORIGIN`에는 고정 IPv4의 HTTPS 주소를 넣었다. `sudo docker compose -p silvertalk --env-file .env.deploy -f docker-compose.deploy.yml config --quiet`가 통과했다.
4. **이미지와 DB 준비.** PostgreSQL·Qdrant·Neo4j 이미지를 지정 digest로 받고 FastAPI·Django를 빌드했다. 세 DB가 `Healthy`가 된 뒤 PostgreSQL의 채팅 스키마, Django 마이그레이션과 정적 파일 준비를 진행했다. 승인 벡터 검증 후 Qdrant와 Neo4j 순서로 같은 릴리스를 적재했다. 적재 명령에서 지정한 보고서 경로는 `/srv/silvertalk/reports/qdrant-deploy.json`과 `/srv/silvertalk/reports/neo4j-deploy.json`이다.
5. **앱 기동과 HTTPS 연결.** Django와 FastAPI를 Compose의 백그라운드 모드로 실행했다. Nginx HTTP 설정에서 `308` 응답을 확인하고 `80/TCP`를 인증서 발급용으로 임시 허용했다. Certbot `webroot`로 시험용과 실제 인증서를 분리 발급했다. 실제 인증서를 연결한 뒤 최초 브라우저 검증에는 공인 IP 허용 목록과 Nginx `demo` 인증을 사용했다. HTTPS 실버톡 화면, 채팅, Django 관리자 화면을 확인했다. Nginx와 컨테이너는 SSH 연결을 닫아도 인스턴스에서 실행된다.
6. **SES Mail Manager 연결.** 서울 SES의 SMTP 자격 증명 CSV에서 엔드포인트와 원문 사용자 이름·비밀번호를 `.env.django`에 옮겼다. 포트 `587`과 STARTTLS를 사용하고 검증한 발신 이메일을 지정했다. Django 컨테이너를 다시 만든 뒤 `send_mail()`로 시험 메일 한 건을 전송해 Gmail 받은편지함에서 확인했다.
7. **수동 정책 알림 시험.** GitHub Environment `silvertalk-demo`에 수신 URL `SILVERTALK_INGEST_URL`과 Secret `SILVERTALK_POLICY_TOKEN`을 등록하고 `dev`만 허용했다. Secret 값은 서버 `.env.django`의 `POLICY_UPDATE_API_TOKEN`과 맞췄다. Nginx에서 해당 수신 경로를 시험 시간 동안 열고 GitHub 호스팅 러너를 위해 `443/TCP`를 임시 전체 허용했다. `dev`에서 전용 워크플로를 수동 실행해 최초 요청과 동일 요청 재전송, Django 알림, SES 정책 알림 메일을 확인했다. [수동 워크플로](https://github.com/SKNETWORKS-FAMILY-AICAMP/SKN36-3rd-3Team/blob/a9340b8b34387ad05f7538bda61d8d98c618756f/.github/workflows/silvertalk-aws-notification-demo.yml)

### 0.3 확인된 서버 시험 결과

| 시험 | 실행 결과 |
|---|---|
| Compose·DB | 설정 파싱 통과. DB 이미지 3개 다운로드와 앱 이미지 2개 빌드 성공. PostgreSQL·Qdrant·Neo4j가 모두 `Healthy`. |
| 승인 데이터 적재 | Neo4j `load_status=ready`, 정책 2,243개. Qdrant·원본 파일·Neo4j 청크가 각각 5,289개, ID 차이 각각 0개. 건수·무결성·값·Qdrant 대조가 모두 `true`이며 정책·절 값 불일치는 0개였다. |
| 내부 응답 | FastAPI `/health`는 `{"status":"ok"}`, `/health/db`는 `{"status":"ok","database":"postgresql"}`. Django `/admin/`은 로그인 화면으로 이동하는 `302`를 반환했다. |
| 브라우저 | 실제 고정 IPv4에 HTTPS로 접속해 실버톡 화면, 채팅 응답, Django 관리자 화면을 확인했다. |
| SES 직접 발송 | `[Silvertalk TEST] SES connectivity` 메일이 Gmail **받은편지함**에 도착했다. |
| GitHub Actions | 가상 정책 최초 요청 `HTTP 201` 및 신규 알림 생성, 동일 요청 재전송 `HTTP 200` 및 추가 알림 0개를 확인했다. |
| 관리자 알림·정책 메일 | Django 관리자 화면에 가상 정책 알림이 생성됐고, 해당 SES 메일은 Gmail **스팸함**에 도착했다. 도착 위치를 포함해 정책 알림의 실제 수신으로 기록한다. |

위 표는 작업자가 공유한 서버 출력과 브라우저·메일 확인 결과다. 워크플로의 정확한 `run_id`와 메모리·부하 측정값은 이 문서에 확보된 기록이 없다. 재현 기준과 추가 인수 시험 항목은 10절에 있다.

### 0.4 최종 시연 접근 정책

초기 제한 구성은 HTTPS와 관리자·메일 연동을 확인하는 데 사용했다. 이후 **실버톡 화면과 채팅은 링크를 받은 사람이 별도 계정 없이 이용하고, `/admin/`은 우리 팀에 발급한 Django 계정으로 로그인**하는 구성을 확정했다. 공개 전환 절차는 7.4절에 있다.

| 경로·포트 | 최종 시연 설정 |
|---|---|
| `443/TCP`와 실버톡 | Lightsail의 소스는 모든 IPv4. Nginx HTTPS `server` 범위의 참가자 IP 목록과 `demo` Basic Auth를 제거한다. |
| `/admin/` | 로그인 화면은 링크에서 보인다. 관리자 기능은 우리 팀의 활성 `Staff` 계정에 부여한 권한으로 제어한다. 정책 담당자는 `Policy Managers` 그룹을 사용한다. |
| `22/TCP`, `80/TCP`, DB·앱 포트 | SSH는 배포자 공인 IPv4로 제한한다. 인증서 발급이 끝난 `80`과 DB·앱 포트의 외부 접근은 닫아 둔다. |
| `/api/policy-updates/ingest/` | 443 공개와 별개로 Nginx에서 기본 `404`. 새 수동 시험이 필요할 때만 전용 POST 경로를 잠깐 활성화한다. 이미 생성된 알림은 새 계정에 소급 생성되지 않는다. |
| 시연 입력 | 가상 질문과 가상 프로필을 사용한다. `/api/sessions/`는 Nginx에서 차단돼 있고, 채팅의 이전 대화는 아직 세션 ID를 브라우저 소유자와 대조하지 않는다. |

초기 제한 모드에서의 실제 브라우저 검증은 0.3절에 기록했다. 공개 전환 후 다른 네트워크에서의 접속 결과와 `seona`의 최종 그룹·권한 저장 결과는 실행 기록에서 확인되지 않았다. `seona`에게 안내한 역할은 **활성 Staff + `Policy Managers`**, `Superuser` 해제다. [정책 담당자 권한 명세](../policy-updates.md#5-관리자-운영)

## 1. 확정안

- **서울 `ap-northeast-2`의 Amazon Lightsail 인스턴스 한 대**를 사용한다. `Linux/Unix → OS Only → Ubuntu 24.04 LTS x86_64 → General Purpose → 공인 IPv4 포함 Large 8GB`로 선택한다. 플랜에 **2 vCPU·8 GiB RAM·160 GB SSD**가 포함된다. Lightsail 고정 IPv4 한 개를 연결한다.
- Lightsail의 Nginx에서 React와 API를 한 HTTPS 주소로 제공한다. Docker Compose에서 PostgreSQL, Qdrant, v3 전용 Neo4j, Django, FastAPI를 실행한다. Docker Hub의 검증한 DB 이미지 digest를 사용한다. 인스턴스 번들의 디스크에 Docker 볼륨과 모델 캐시를 저장한다.
- 런타임 데이터 버전은 `nationwide_2026_11_26_6efc3b7671b3`이다. Qdrant와 Neo4j에 승인 청크 **5,289개**를 같은 ID로 적재한다. 문서 임베딩을 재생성하지 않고, 질문 임베딩에 필요한 KURE-v1만 CPU에서 로딩한다.
- **GitHub Actions에서 수동으로 가상 정책 변경을 Lightsail의 HTTPS 수신 경로로 제출하고 Django 관리자 알림까지 확인한다. 같은 변경으로 서울 SES 이메일도 실제 발송을 시도한다.** 공공데이터 정기 수집은 비활성 상태를 유지한다.
- 초기 검증은 팀 IP와 참가자 인증으로 접속을 제한한다. 최종 단기 시연에서는 화면과 채팅을 링크로 제공하고, 우리 팀의 Django 계정으로 관리자 기능을 제한한다. 전체 시연에서 가상 입력을 사용한다. 장기 공개 운영은 대화 세션 소유권과 데이터 보존 정책을 별도로 설계해야 한다.
- 기본 브랜치는 GitHub에서 확인한 `dev`다. 앱은 팀이 승인한 `dev` SHA에서 배포하고, 테스트 환경의 `test_django_work` 및 미커밋 변경은 별도로 관리한다. 실제 커밋 SHA와 배포 대상 리소스 ID는 작업 기록에 남긴다.

~~~text
시연 브라우저 ───────── HTTPS ──┐
GitHub Actions ── 수동 POST ──┴─ Lightsail 고정 IPv4 → Lightsail 방화벽 → Nginx
                                                                        ├─ React 정적 파일
                                                                        ├─ FastAPI → PostgreSQL · Qdrant · Neo4j · OpenAI
                                                                        └─ Django → PostgreSQL · 서울 SES SMTP 587
~~~

[Lightsail 서울 리전](https://docs.aws.amazon.com/lightsail/latest/userguide/understanding-regions-and-availability-zones-in-amazon-lightsail.html) · [Lightsail 인스턴스 플랜](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-bundles.html)

## 2. 배포 전 확인 자료와 로컬 검증

| 자료 | 배포 결정에 사용한 내용 |
|---|---|
| [4차 RAG 구축 명세](../4차_RAG_전체흐름_및_구축명세.md), [시스템 아키텍처](../산출물/시스템_아키텍처.md), [승인 매니페스트](../../data/rag/nationwide_v3/release_manifest.json), [벡터 적재 기록](../../data/embeddings/nationwide_2026_11_26_6efc3b7671b3/load_report.json) | 검색 릴리스·모델 리비전·적재 순서·정합성 기준 |
| [대화 상태 인수인계](../장고_대화상태_연결_인수인계.md), [Django–LLM 연동](../django-llm-integration.md), [프로필 API 계약](../django-llm-api.md), [테스트 계획](../산출물/테스트_계획_보고서.md), [테스트 결과](../산출물/테스트_결과_보고서.md), [LLM 인수인계](../LLM_담당자_인수인계.md) | 같은 origin, 쿠키·CSRF, 세션 소유권, RAG·프로필·장애 시연 기준 |
| [SES SMTP 인수인계](../policy-update-email.md), [정책 변경 운영](../policy-updates.md), [CI 인수인계](../policy-update-ci.md), [공공데이터 수집 인수인계](../api-check-handover.md), [기존 정책 점검 워크플로](../../.github/workflows/policy_update.yml) | 관리자 권한, Sandbox 발송, 수동 워크플로 분리, 기존 기준 스냅샷 유지 |

| 직접 검증 | 결과 |
|---|---|
| 프론트엔드와 파일 | 프로덕션 빌드 성공. 승인 청크와 벡터 `5,289 × 1,024 float32`의 해시·ID·본문 대응 통과. |
| Linux FastAPI | 문서의 배포 Dockerfile을 Linux/amd64에서 실행했다. `pip check` 통과, `torch 2.15.0+cpu` 및 CUDA 미사용 확인, FastAPI 앱 import 성공. Windows에서 멈췄던 채팅 라우트 테스트를 포함해 프로필 클라이언트·채팅 연동 테스트 **13개 통과**. |
| PostgreSQL 16 및 Django | 기존 볼륨을 사용하지 않는 격리 Docker에서 대화 테이블 `chat_sessions`·`chat_messages` 생성, Django 전체 마이그레이션 적용, `profiles policy_updates` **59개 통과**. 테스트 로그의 이메일 실패 메시지는 실패 처리 시험에서 발생했다. |
| Qdrant **1.20.1** | 신규 임시 인스턴스에 5,289개 실제 적재. 1,024차원 Cosine, 인덱스 9개, 전수 ID·본문·벡터·지역 집계와 표본 검증 **11개, FAIL 0, WARN 0**. |
| Neo4j **2026.10.2** | 신규 임시 인스턴스에 실제 적재 후 `load_status=ready`. 정책 2,243개, 청크·`CHUNK_OF` 5,289개. Qdrant·파일·Neo4j의 청크 ID 차이 **0**. 적재 초기의 레거시 라벨 부재 메시지는 새 DB에서의 방어 확인이며 최종 검사 전부 통과. |
| 앱 규모 | 적재 후 임시 DB 사용량은 PostgreSQL 약 53 MiB, Qdrant 약 168 MiB, Neo4j 약 785 MiB였다. Neo4j heap 256–512 MiB, page cache 256 MiB로 설정했다. Windows 호스트에서 고정 리비전 KURE-v1을 오프라인 CPU로 로드했고 25.46초, 가상 질문 3건의 임베딩은 0.20–0.55초였다. 프로세스 최대 working set 약 2.31 GiB와 세 DB의 사용량을 합치면 약 3.3 GiB다. 이 수치를 근거로 Lightsail 8 GiB를 선택했다. Docker Desktop VM 상한은 3.68 GiB여서 모델과 DB를 한 VM에서 함께 측정하지 않았다. Lightsail에서 전체 스택의 메모리와 응답 시간을 다시 잰다. |
| 배포 설정 | 문서의 Compose 예시가 `docker compose config --quiet`를 통과했다. Nginx의 ingest 닫힘·열림 두 모드 모두 `nginx -t`와 로컬 HTTPS 요청 시험을 통과했다. 팀 외 출발지의 UI·관리자 접속을 차단했고, 내부·세션 경로는 404, 열린 ingest에서 GET은 405였다. 열린 exact POST의 Bearer 전달은 로컬 테스트 업스트림으로 확인했다. |
| 수동 알림 경로 | 문서의 Actions 코드 본문을 그대로 로컬 HTTPS Gunicorn·Django·신규 PostgreSQL 대상으로 실행했다. 최초 `201`·알림 1건, 동일 요청 `200`·추가 알림 0건, 잘못된 토큰 `403`을 확인했다. Secure CSRF·세션 쿠키, 권한을 부여한 Staff의 Admin 알림, Console 메일 1건도 확인했다. |
| Lightsail 전환 문서 | 새 Lightsail 조회 명령 5종의 AWS CLI 스켈레톤, Compose 구성, 고정 IPv4를 적용한 Nginx의 ingest 열림·닫힘 설정, 수동 Actions YAML·Python 문법을 로컬에서 검사했다. |
| 이전 선별 테스트 | 정책 관련 39개 통과. 별도 선별 167개 통과, 1개 실패. 과거 PR #36 원본 줄바꿈 판정의 예상값과 현 파일의 `as_reported`가 달랐으며, 이번 승인 데이터 검증은 별도로 통과했다. |
| 검증 범위 | 위 결과는 배포 전 격리된 로컬 검증 기록이다. 12월 3일 Lightsail·HTTPS·GitHub Actions·SES의 실제 실행 결과는 0.3절에 기록했다. |

## 3. 예산과 작업 시간

학교 계정의 실습 사용액과 잔액은 현재 권한으로 조회할 수 없다. 계산은 남은 크레딧을 가정하지 않고 한다. 강사가 확인할 수 있다면 Lightsail 이용 가능 여부와 잔액, 삭제 권한을 생성 전에 확인한다. OpenAI 잔액 **$18.50**은 별도 집행이다.

공인 IPv4 포함 8GB Linux 범용은 공식 표 기준 **월 $44**, 12월 744시간으로 나눈 계획 단가는 약 **$0.059/시간**이다. 환전·세금 여유를 포함해 문서의 **$1 = 1,760원**을 적용했다. 번들 디스크와 인스턴스에 붙인 고정 IPv4는 표에 포함한다. 추가 스냅샷, 요금제 초과 전송과 소량의 SES 사용료는 별도이며, 생성 직전에 콘솔의 플랜 금액을 대조한다.

| 생성부터 삭제까지 | 8GB 인스턴스 추정액 | 운영 기준 |
|---|---:|---|
| 24시간 | 약 2,500원 | 늦게 생성해서 하루만 사용할 때 |
| 30시간 | 약 3,100원 | 12월 3일 10:00 생성, 12월 4일 16:00 삭제 |
| 31시간 | 약 3,230원 | 삭제 완료 확인 시간까지 넉넉하게 잡은 값 |
| 36시간 | 약 3,750원 | 팀 보유 시간 상한. 12월 4일 16:00 삭제 시한이 우선 |

**Lightsail은 정지 상태에도 인스턴스가 삭제될 때까지 과금된다.** 앱과 모델 캐시를 유지하기 위해 시연 전날 정상 기동 상태에 둘 수 있으며, 밤에는 외부 `80/443`을 닫는 것을 기본으로 한다. 일찍 끝나면 인스턴스를 삭제하고 고정 IPv4를 해제한다. 연결을 해제한 고정 IPv4는 1시간을 초과해 남겨 두면 비용이 발생한다. 자동 스냅샷과 추가 디스크는 기본 구성에서 만들지 않는다.

CPU는 Lightsail의 **CPU utilization**과 **CPU burst capacity**를 본다. 8 GiB에서 반복 OOM이 발생하면 FastAPI 워커 한 개, CPU 전용 PyTorch, Neo4j 메모리 상한, 함께 실행 중인 빌드를 먼저 점검한다. **16GB는 재시도 후에도 메모리 부족이 확인되고 강사가 잔액을 확인한 경우에만** 검토한다. 같은 30시간 보유 기준 16GB는 약 6,000원이다. 두 인스턴스의 과금 시간이 겹치지 않도록 전환 시 기존 인스턴스의 삭제 시각을 기록한다.

[Lightsail 요금](https://aws.amazon.com/lightsail/pricing/) · [정지와 고정 IPv4 과금](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-frequently-asked-questions-faq-billing-and-account-management.html) · [CPU와 버스트 지표](https://docs.aws.amazon.com/lightsail/latest/userguide/viewing-instance-burst-capacity.html)

초기 작업 일정은 다음과 같다. 12월 3일의 실제 수행 결과와 이후에 정한 단기 공개 범위는 0절을 기준으로 확인한다.

| 시각 | 실행 |
|---|---|
| **12/2** | 계정·권한, 배포 SHA, 로컬에서 파일·데이터·이미지와 구성 준비. SES 발신·수신 검증 요청. 워크플로 PR 준비와 `dev` 반영 담당 확인. |
| **12/3 10:00–16:00** | Lightsail 생성과 고정 IPv4 연결. HTTPS·DB 초기화·KURE 모델 준비·브라우저 검증. Actions 수동 전송과 SES 발송 시도까지 수행한다. ingest와 외부 `80/443`을 닫고 시연에 필요한 앱과 데이터를 보존한다. |
| **12/4 시연 약 1시간 전** | 팀·강사 IP에 `443`을 다시 허용한다. Docker·와밍업·인증서·대표 질문·관리자 화면을 재확인한다. 재시연이 필요할 때만 수동 ingest 창을 연다. |
| **12/4 15:30** | 신규 시험 종료. 증빙 다운로드 및 리소스 목록 대조. |
| **12/4 16:00–16:45** | 경로 차단, 종료·삭제, 잔여 리소스 검증, 증빙 정리. **17:00 시험** 전 완료. |

## 4. 보안 재검토와 배포 조건

| 항목 | 확인한 상태 | 이번 배포 조치와 확인법 |
|---|---|---|
| DB 포트 | 실행 중이던 로컬 Qdrant `6333/6334`가 전체 호스트 인터페이스에 바인딩돼 있다. 루트 개발 Compose에는 예전 Neo4j 포트도 전체 인터페이스 바인딩이 있다. | 배포 Compose에서 DB `ports`를 모두 생략한다. Lightsail 공개 방화벽에는 DB·앱 포트 규칙을 두지 않는다. `docker compose ps`와 `ss -lnt`에서 DB가 호스트에 게시되지 않고 `8000/8001`은 IPv4 루프백에만 있는지 확인한다. |
| 세션 ID | `/api/sessions/…`의 읽기·삭제와 `POST /api/chat`의 이전 대화 로딩이 요청자의 소유권을 서버에서 확인하지 않는다. Django 프로필이 브라우저 세션으로 격리되는 것과 별개의 문제다. | 기록 API는 Nginx에서 차단한다. 초기 검증과 단기 공개 시연 모두 가상 입력만 사용한다. UUID·쿠키를 스크린샷·URL·공개 로그에 남기지 않는다. 장기 공개 운영에는 서버가 발급·검증하는 세션 소유권과 저장·삭제 정책이 필요하다. |
| Django·프록시 | 로컬 Dockerfile의 기본 명령은 `runserver`다. 현재 설정에 배포용 Secure 쿠키·신뢰 프록시·`STATIC_ROOT` 설정이 없다. | Gunicorn, `DEBUG=False`, 정확한 host/origin, Secure 세션·CSRF 쿠키, Nginx가 덮어쓰는 forwarded 헤더를 사용한다. 내부 `/api/internal/` 경로를 외부에서 404 처리하고 내부 서비스 토큰은 FastAPI·Django에만 주입한다. 관리자 정적 파일은 별도 디렉터리로 제공한다. |
| 공개 방화벽 | Lightsail은 IPv4와 IPv6 공개 방화벽을 따로 적용한다. 같은 포트에 여러 규칙이 있으면 가장 넓은 허용 범위가 적용된다. | 고정 IPv4로 운영하고 IPv6는 끈다. `22`는 배포자 IP로 제한하고 `80`은 ACME 시험 중에만 연다. `443`은 초기 검증에서는 지정 IP에 제한하고, 링크로 접속하는 단기 공개 시연에는 전체 IPv4를 허용한다. |
| Actions 수신 | Django는 전용 Bearer 토큰을 비교한다. 이 토큰은 소지자가 쓰기 시도를 할 수 있으므로 짧은 공개 창과 경로·메서드·요청 제한이 필요하다. | 정확한 `POST /api/policy-updates/ingest/`만 수동 시험 중에 예외로 허용한다. 요청 크기·빈도를 제한한다. 종료 후 해당 경로를 다시 `404`로 닫는다. 0.4절의 공개 시연에서도 이 경로의 기본 상태는 `404`다. |
| 비밀값 범위 | 로컬 Compose의 Django `env_file: .env`는 다른 서비스용 키를 함께 주입할 수 있다. 현재 Git 인덱스에서는 실제 `.env`가 제외되는 것을 확인했다. | `.env.deploy`, `.env.fastapi`, `.env.django`를 서버에서 분리하고 각각 `0600`. 키·프로필·DB 백업은 아카이브·이미지·정적 디렉터리·Actions 로그와 분리한다. SSO 또는 학교가 지급한 임시 권한은 배포자 PC에서 사용한다. |
| 관리자·SMTP | 알림 대상은 정책 변경 조회·검토 및 알림 조회 권한이 있는 활성 Staff다. 활성 Superuser도 대상에 포함된다. 메일 전송은 커밋 이후 시도되며 실패해도 DB 알림은 유지된다. | 발신과 한 명의 승인된 Staff 수신자로 검증한다. 설정용 Superuser는 권한 부여 뒤 비활성화하거나 대상 수에 포함해 관리한다. SMTP 자격 증명은 서울 리전 전용으로 만들고 시연 직후 회수한다. |
| 외부 호출과 로그 | OpenAI 쿼터를 소진하거나 브라우저에 민감한 값을 노출할 수 있다. 위치 버튼은 좌표를 Kakao로 전달한다. | Nginx 채팅 동시 요청과 빈도를 제한한다. 가상 프로필·테스트 문장만 쓰고 실제 좌표는 승인된 시연에서만 사용한다. 예외 로그 원문·HTTP 요청 본문·Authorization을 외부에 공유하지 않는다. |

[Docker 포트 바인딩](https://docs.docker.com/engine/network/port-publishing/) · [Django 배포 체크리스트](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/) · [Lightsail 방화벽](https://docs.aws.amazon.com/lightsail/latest/userguide/understanding-firewall-and-port-mappings-in-amazon-lightsail.html) · [GitHub 호스팅 러너 IP 참고](https://docs.github.com/en/actions/reference/runners/github-hosted-runners#ip-addresses)

## 5. 서울 Lightsail 인스턴스 준비

### 5.1 생성 전 확인

1. 강의 계정으로 Amazon Lightsail 콘솔에 들어가 **Asia Pacific (Seoul)**을 선택한다. AWS CLI를 쓸 경우 `sts get-caller-identity` 결과를 콘솔의 강의 계정 ID·역할과 대조한다.
2. 인스턴스 생성·삭제, 팀 전용 SSH 키, 고정 IPv4 할당·연결·해제, 공개 방화벽 변경 권한을 확인한다. 서울 SES의 Identity와 SMTP 자격 증명은 별도 권한이다. 조회가 성공해도 생성·삭제 권한이 보장되지는 않으므로 강의 계정 역할의 허용 범위를 확인한다. 권한이 없거나 콘솔에 대상 플랜이 없으면 과금 리소스를 만들기 전에 강사에게 확인한다.
3. 팀·강사·관리자 공인 IPv4를 받아 허용 목록을 준비한다. 운영자는 다가오는 16시 삭제를 수행할 권한으로 로그인할 수 있는지 확인한다. SMTP 발신·수신 주소 검증과 수동 Actions 워크플로 반영은 인스턴스 생성 전에 시작할 수 있다.

~~~powershell
# 학교가 IAM Identity Center를 제공하는 경우
aws configure sso --profile silvertalk
aws sso login --profile silvertalk
aws sts get-caller-identity --profile silvertalk --region ap-northeast-2

# 생성 전 읽기 전용 확인. IPv4가 있는 Linux 범용 8GB와 가격을 콘솔과 대조한다.
aws lightsail get-bundles --profile silvertalk --region ap-northeast-2 --query 'bundles[?isActive && ramSizeInGb==`8`].{Plan:name,ID:bundleId,CPU:cpuCount,Disk:diskSizeInGb,IPv4:publicIpv4AddressCount,USD:price,OS:supportedPlatforms}' --output table
~~~

### 5.2 생성, 고정 IPv4, 초기 공개 방화벽

1. **Lightsail → Instances → Create instance**에서 서울 가용 영역 하나를 고른다. `Linux/Unix → OS Only → Ubuntu 24.04 LTS`, `General Purpose → Large 8GB`에서 **공인 IPv4 포함, 월 $44, 2 vCPU, 160 GB SSD**를 대조한다. 화면에서 IPv4를 쓰려면 Dual-stack을 선택하고 생성 직후 아래 단계에서 IPv6를 끈다. 인스턴스 이름은 `silvertalk-demo`로 한다.
2. 팀 전용 SSH 키 페어를 선택하거나 새로 만들고 개인 키를 로컬에 안전하게 저장한다. 자동 스냅샷은 끈다. `Project=Silvertalk`, `Purpose=Demo`, `ExpiresAt=2026-12-04T16:00:00+09:00`로 태그하고 생성 시각과 인스턴스 이름, 리전, 키 이름을 기록한다. 태그는 자동 삭제를 예약하지 않는다.
3. 인스턴스가 기동하면 **Networking → Create static IP**에서 `silvertalk-demo-ip`를 만들어 연결한다. 연결 대상 이름과 실제 공인 IPv4를 확인한다. 같은 Networking 화면의 **IPv6 networking**을 끈다. IP 인증서의 대상과 Django의 `PUBLIC_ORIGIN`에 이 고정 IPv4를 쓴다.
4. **Networking → IPv4 firewall**에서 최초 규칙을 점검한다. 전체 허용 SSH/HTTP가 있으면 좁은 규칙과 함께 남겨 두지 않는다. `22/tcp`는 배포 담당자 공인 IPv4 `/32`만, `443/tcp`는 승인된 팀·강사 IPv4만 허용한다. `80/tcp` 전체 허용은 7절의 인증서 발급 창에만 쓰고 바로 제거한다. `5432, 6333, 6334, 7474, 7687, 8000, 8001`은 외부에서 열지 않는다.
5. SSH 사용자명은 `ubuntu`다. 최초 접속의 호스트 키는 콘솔의 신뢰할 수 있는 SSH 세션에서 지문을 대조할 수 있다. 브라우저 SSH가 필요할 때만 해당 허용 옵션을 쓰고 대조가 끝나면 끈다. 로컬 OpenSSH로 접속해 배포 아카이브만 복사하고, AWS CLI 자격 증명과 기존 개발 `.env`는 배포 파일에 포함하지 않는다.

~~~powershell
$demoIpv4 = '203.0.113.10' # 실제 Lightsail 고정 IPv4로 교체
$demoKey = 'C:\path\silvertalk-lightsail.pem'
$sourceArchive = 'C:\path\silvertalk-source.tar'
$frontendArchive = 'C:\path\silvertalk-frontend.tar.gz'
ssh -o IdentitiesOnly=yes -i $demoKey "ubuntu@$demoIpv4"
scp -o IdentitiesOnly=yes -i $demoKey $sourceArchive $frontendArchive "ubuntu@${demoIpv4}:/home/ubuntu/"
aws lightsail get-instance-port-states --instance-name silvertalk-demo --profile silvertalk --region ap-northeast-2
~~~

### 5.3 Ubuntu와 앱 디렉터리 준비

- 공식 Ubuntu 절차로 Docker Engine과 Compose 플러그인을 설치한다. `docker version`, `docker compose version`, `uname -m`을 확인한다. 검증한 DB 이미지는 Linux/amd64다. Docker 접근 권한은 배포 담당자에게만 부여한다.
- Nginx, `apache2-utils`와 Certbot을 설치한다. 기존 롤백용 파일이나 개인 데이터를 인스턴스에 복사하기 전에 **IPv6 꺼짐, SSH 제한, 고정 IPv4 연결**을 다시 확인한다.

~~~bash
sudo apt-get update
sudo apt-get install -y nginx apache2-utils
# snap 명령이 없으면 sudo apt-get install -y snapd 후 진행
sudo snap install --classic certbot
sudo /snap/bin/certbot --version
sudo install -d -m 0755 -o "$(id -un)" -g "$(id -gn)" /srv/silvertalk
~~~

앱 파일은 `/srv/silvertalk`, React 정적 파일은 `frontend/dist`, Django 정적 파일은 `django-static`, 적재 보고서는 `reports`에 둔다. 아카이브 예행 검증에 쓴 SHA-256을 업로드 파일과 대조한 뒤 압축을 푼다.

[AWS CLI SSO](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html) · [Lightsail IAM 권한](https://docs.aws.amazon.com/service-authorization/latest/reference/list_lightsail.html) · [플랜 조회 CLI](https://docs.aws.amazon.com/cli/latest/reference/lightsail/get-bundles.html) · [인스턴스 생성](https://docs.aws.amazon.com/lightsail/latest/userguide/how-to-create-amazon-lightsail-instance-virtual-private-server-vps.html) · [고정 IPv4 연결](https://docs.aws.amazon.com/lightsail/latest/userguide/lightsail-create-static-ip.html) · [IPv6 설정](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-enable-disable-ipv6.html) · [SSH 접속](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-ssh-using-terminal.html) · [Ubuntu Docker 설치](https://docs.docker.com/engine/install/ubuntu/)
## 6. 배포용 아카이브와 Compose

실제 Lightsail 배포에는 0.1절의 커밋에 포함된 `docker-compose.deploy.yml`, `Dockerfile.deploy`, `deploy/env/`의 예제 파일을 사용했다. 아래에는 설계 근거와 구성 예시를 남긴다.

### 6.1 파일 준비

- 최신 원격 `dev`를 확인해 승인한 SHA를 고정한 뒤 `git archive` 등으로 필요한 경로를 선별한다. 앱은 `backend/`, `src/`, `scripts/`, `django_backend/`를 포함한다. React는 승인 SHA에서 `npm ci`, `npm run build`를 실행한 `frontend/dist/`를 올린다.
- `data/rag/nationwide_v3/`와 `data/embeddings/nationwide_2026_11_26_6efc3b7671b3/`를 같은 아카이브에 포함한다. `data/derived/benefit_restrictions/`는 해당 기능을 쓰는 빌드의 런타임 파일이다. Windows의 줄바꿈 재저장을 피하고 업로드 파일 SHA-256과 승인 데이터 파일 검증을 각각 실행한다.
- 기존 DB 디렉터리·덤프, `.env`·`.venv`, `node_modules`, 미추적 실험 폴더와 Git 자격 증명은 제외한다. FastAPI 빌드 컨텍스트에는 앱 소스만 복사하고, 별도 `.dockerignore`에 `.env*`, `.git`, `.venv`, `database`, `node_modules`를 제외한다. Debian 기반 Python 3.12 이미지를 사용하고 CPU Torch를 공식 CPU 인덱스에서 설치한 다음 고정한 앱 의존성을 설치한다. Linux 예행연습에서 `pip check`와 `torch.version.cuda is None`을 확인하고 해석된 패키지 버전을 기록한다.
- FastAPI `Dockerfile.deploy`의 작업 디렉터리는 `/app`, 명령은 Compose에서 지정한다. 승인 데이터는 실행 시 읽기 전용 마운트한다. 기존 Django Dockerfile에는 Gunicorn이 포함돼 있고 Compose에서 실행 명령을 덮어쓴다.
- 서비스별 설정 파일을 만든다. 실제 난수는 `openssl rand -hex 32` 등으로 만들고 폴더 접근을 제한한다. 다음 세 파일은 빌드 컨텍스트에 복사되지 않게 한다.

FastAPI 빌드 파일은 아래 형식이다. `requirements.txt`는 승인한 SHA의 파일을 포함한다. Linux 예행연습에서 CPU 가용성과 앱 import를 확인했다. 최초 빌드는 패키지 설치와 이미지 저장에 몇 분이 걸릴 수 있다. 배포 때는 `pip freeze`로 재현용 버전을 남기고 배포 SHA와 함께 관리한다.

~~~dockerfile
FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch \
    && python -m pip install --no-cache-dir -r requirements.txt \
    && python -m pip check \
    && python -c "import torch; assert torch.version.cuda is None"
COPY backend ./backend
COPY src ./src
COPY scripts ./scripts
~~~

[PyTorch CPU 패키지](https://pytorch.org/get-started/locally/)

| 파일 | 값과 범위 |
|---|---|
| `.env.deploy` | Compose 보간과 DB 컨테이너 초기화. `POSTGRES_USER`, `POSTGRES_DB`, `POSTGRES_PASSWORD`, `NEO4J_V3_PASSWORD`. 데모 PostgreSQL은 앱들이 같은 DB를 쓴다. 장기 운영으로 전환할 경우 마이그레이션과 런타임 DB 역할을 분리한다. |
| `.env.fastapi` | `DATABASE_URL=postgresql://…@postgres:5432/…`, `OPENAI_API_KEY`, 선택 시 `KAKAO_REST_API_KEY`, `PROFILE_SERVICE_TOKEN`, `NEO4J_USER=neo4j`, `NEO4J_PASSWORD`, `NEO4J_DATABASE=neo4j`. 적재 실행에도 쓰므로 `NEO4J_V3_URI=bolt://neo4j-v3:7687`, `NEO4J_V3_USER=neo4j`, `NEO4J_V3_PASSWORD`, `NEO4J_V3_DATABASE=neo4j`를 넣는다. |
| `.env.django` | 동일 PostgreSQL 정보와 `DJANGO_DB_HOST=postgres`, `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=False`, `DJANGO_ALLOWED_HOSTS=<고정-IPv4>,django,localhost,127.0.0.1`, `PUBLIC_ORIGIN=https://<고정-IPv4>`, 공통 `PROFILE_SERVICE_TOKEN`, 별도의 `POLICY_UPDATE_API_TOKEN`, 8절의 SES 변수. |

Django에 배포용 `django_backend/config/settings_deploy.py`를 만든다. 파일의 내용은 다음과 같다. 외부 SSL 전환은 Nginx에서 강제하므로 Docker 내부 프로필 호출은 HTTP로 유지한다. `check --deploy`에서 내부 HTTP 구조나 단기 IP 인증서에 관한 경고가 나오면 운영 기록에 이유를 남기고, `DEBUG`·Secure 쿠키·호스트·키 관련 경고는 수정한다.

~~~python
import os

from .settings import *

SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
CSRF_TRUSTED_ORIGINS = [os.environ["PUBLIC_ORIGIN"]]
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
STATIC_URL = "/static/"
STATIC_ROOT = "/var/www/django-static"
~~~

### 6.2 배포 Compose 예시

다음 내용을 `docker-compose.deploy.yml`로 준비한다. DB 이미지는 실제 로컬 초기화 검증에 쓴 Linux/amd64 digest다. DB 세 서비스에는 `ports`를 두지 않는다. Nginx가 사용할 두 서버 포트는 루프백에서만 접속 가능하다.

~~~yaml
services:
  postgres:
    image: postgres@sha256:dd2bf3ce2dc83a81674cf7f217fcfd8a5009a4b325dda5b843bfee82a06cff6f
    restart: unless-stopped
    environment:
      POSTGRES_USER: ${POSTGRES_USER:?set POSTGRES_USER}
      POSTGRES_DB: ${POSTGRES_DB:?set POSTGRES_DB}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?set POSTGRES_PASSWORD}
    mem_limit: 512m
    volumes: [pg_data:/var/lib/postgresql/data]
    healthcheck:
      test: [CMD-SHELL, 'pg_isready -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"']
      interval: 5s
      timeout: 3s
      retries: 15

  qdrant:
    image: qdrant/qdrant@sha256:d18c8e5061be3eaea2f53fbee1f0bf0382dc59cbb9b7112e41ffcc937ec14220
    restart: unless-stopped
    mem_limit: 768m
    volumes: [qdrant_data:/qdrant/storage]

  neo4j-v3:
    image: neo4j@sha256:4a2fd4f41ce384aa7d6a74b399f22c202e154f3966119c28a18ed9a500904f5e
    restart: unless-stopped
    mem_limit: 1400m
    environment:
      NEO4J_AUTH: "neo4j/${NEO4J_V3_PASSWORD:?set NEO4J_V3_PASSWORD}"
      NEO4J_server_memory_heap_initial__size: 256m
      NEO4J_server_memory_heap_max__size: 512m
      NEO4J_server_memory_pagecache_size: 256m
    volumes: [neo4j_data:/data]

  django:
    build: ./django_backend
    restart: unless-stopped
    env_file: [.env.django]
    environment:
      DJANGO_SETTINGS_MODULE: config.settings_deploy
    command: [gunicorn, "config.wsgi:application", --bind, "0.0.0.0:8001", --workers, "1", --threads, "2", --timeout, "60"]
    ports: ["127.0.0.1:8001:8001"]
    mem_limit: 512m
    volumes: ["./django-static:/var/www/django-static"]
    depends_on:
      postgres:
        condition: service_healthy

  fastapi:
    build:
      context: .
      dockerfile: Dockerfile.deploy
    restart: unless-stopped
    env_file: [.env.fastapi]
    environment:
      RAG_RETRIEVAL_MODE: v3
      RAG_DATA_VERSION: nationwide_2026_11_26_6efc3b7671b3
      QDRANT_URL: http://qdrant:6333
      QDRANT_COLLECTION: welfare_chunks_v3_6efc3b7671b3
      QDRANT_COLLECTION_NAME: welfare_chunks_v3_6efc3b7671b3
      NEO4J_URI: bolt://neo4j-v3:7687
      ENABLE_REVIEWED_GRAPH_EXPANSION: "false"
      DJANGO_PROFILE_BASE_URL: http://django:8001
      WARMUP_ON_START: "true"
      HF_HOME: /var/cache/huggingface
      OMP_NUM_THREADS: "2"
      MKL_NUM_THREADS: "2"
      CHAT_MODEL: gpt-4.1-mini
    command: [uvicorn, "backend.src.main:app", --host, "0.0.0.0", --port, "8000", --workers, "1"]
    ports: ["127.0.0.1:8000:8000"]
    volumes:
      - ./data:/app/data:ro
      - ./reports:/app/reports
      - model_cache:/var/cache/huggingface
    depends_on:
      postgres:
        condition: service_healthy

volumes:
  pg_data:
  qdrant_data:
  neo4j_data:
  model_cache:
~~~

로그 로테이션은 Docker daemon의 `local` 로깅 드라이버나 Compose의 크기·개수 옵션으로 설정한다. 출력 내용을 외부에 공유할 때 비밀값·UUID·질문이 없는지 확인한다. `config --quiet`로 설정을 검사하면 전체 보간 내용을 출력하지 않는다.

## 7. Lightsail에서 초기화, 데이터 적재, HTTPS 공개

### 7.1 실행 순서

~~~bash
cd /srv/silvertalk
dc() { sudo docker compose -p silvertalk --env-file .env.deploy -f docker-compose.deploy.yml "$@"; }
mkdir -p reports django-static
chmod 600 .env.deploy .env.fastapi .env.django
dc config --quiet
dc pull postgres qdrant neo4j-v3
dc build fastapi django
dc up -d --wait --wait-timeout 90 postgres qdrant neo4j-v3
dc ps
dc exec -T postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
dc exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < src/memory/schema.sql
dc run --rm -T --no-deps django python manage.py migrate --plan
dc run --rm -T --no-deps django python manage.py migrate --noinput
dc run --rm -T --no-deps django python manage.py collectstatic --noinput
dc run --rm -T --no-deps django python manage.py check --deploy
~~~

`pg_isready`가 성공한 뒤 다음 명령을 실행한다. Qdrant와 Neo4j의 로그가 기동 완료를 보여 주는 상태에서 적재한다. 로컬 데이터의 이전 적재 볼륨이나 자동 import는 사용하지 않는다.

~~~bash
RAG=data/rag/nationwide_v3
VEC=data/embeddings/nationwide_2026_11_26_6efc3b7671b3
COL=welfare_chunks_v3_6efc3b7671b3

dc run --rm -T --no-deps fastapi python scripts/verify_v3_vectors.py \
  --data-dir "$RAG" --vectors-dir "$VEC"

dc run --rm -T --no-deps fastapi python scripts/load_v3_qdrant.py \
  --data-dir "$RAG" --vectors-dir "$VEC" --qdrant-url http://qdrant:6333 \
  --allow-remote --execute --report reports/qdrant-deploy.json

dc run --rm -T --no-deps -e NEO4J_URI= fastapi python scripts/load_v3_neo4j.py \
  --data-dir "$RAG" --qdrant-url http://qdrant:6333 --qdrant-collection "$COL" \
  --report reports/neo4j-deploy.json

dc up -d django fastapi
dc ps
dc logs --tail 100 fastapi django
curl --fail http://127.0.0.1:8000/health
curl --fail http://127.0.0.1:8000/health/db
~~~

Neo4j 적재기는 `NEO4J_V3_*`를 읽으며 런타임 `NEO4J_URI`와 같은 주소면 쓰기 안전장치로 중단한다. 따라서 일회성 적재 명령에서만 `-e NEO4J_URI=`를 사용한다. 적재에 성공한 후 API 컨테이너는 정상 런타임 주소 `bolt://neo4j-v3:7687`를 쓴다. 기존 Qdrant 적재를 잇는 경우 `--execute --resume`, 완료 후 재검사에는 `--verify-only`를 사용한다. Neo4j `--replace`는 실행 전에 **이번 배포 전용 DB와 동일 버전**임을 확인한다. 이전 보고서는 덮어쓰지 않고 새 파일명으로 남긴다.

`/health/db`는 PostgreSQL 연결만 검사한다. 모델 캐시를 준비하고 FastAPI에서 `search`, `neo4j`, `llm_client` 와밍업 결과를 확인한다. 적재 완료 기준은 Qdrant `green`, `FAIL 0`, 5,289개 및 Neo4j `load_status=ready`, ID 차이 0이다. 실제 질문으로 최종 연결을 시험한다.

[대화 스키마](../../src/memory/schema.sql) · [Qdrant 적재기](../../scripts/load_v3_qdrant.py) · [Neo4j 적재기](../../scripts/load_v3_neo4j.py) · [모델 준비 코드](../../src/agents/warmup.py)

### 7.2 IP 인증서와 외부 경로

Lightsail 고정 IPv4에 Let’s Encrypt의 6일 IP 인증서를 발급한다. Certbot **5.4 이상**을 사용한다. 먼저 7.3절의 HTTP 블록만 활성화해 `/.well-known/acme-challenge/` 파일을 제공한다. `sudo nginx -t`가 성공하면 reload하고 Lightsail IPv4 방화벽에서 `80/tcp`를 임시 전체 허용한다. 아래처럼 staging과 실제 인증서 이름을 분리한다. 실제 발급이 끝난 뒤 HTTPS 블록과 `/etc/letsencrypt/live/<고정-IPv4>/`의 인증서·개인 키를 적용한다. 고정 IPv4는 인증서 발급부터 최종 삭제까지 유지한다.

~~~bash
static_ipv4='203.0.113.10' # 실제 Lightsail 고정 IPv4로 교체
sudo /snap/bin/certbot certonly --staging --preferred-profile shortlived \
  --webroot --webroot-path /var/www/acme --ip-address "$static_ipv4" \
  --cert-name silvertalk-ip-staging
sudo /snap/bin/certbot certonly --preferred-profile shortlived \
  --webroot --webroot-path /var/www/acme --ip-address "$static_ipv4" \
  --cert-name "$static_ipv4"
# 7.3절 HTTPS server와 기본 ingest 404 snippet 적용 뒤
sudo nginx -t
sudo systemctl reload nginx
~~~

팀 허용 IP에서 `curl`과 브라우저의 기본 신뢰 저장소로 실제 인증서가 유효한지 확인한다. 확인이 끝나면 Lightsail 공개 방화벽에서 `80/tcp` 규칙을 제거한다. 업무가 끝난 뒤 `443`을 밤 동안 닫았다면 이 인증서는 다음 날에도 그대로 유효하다.

[IP 인증서 발급 공식 안내](https://letsencrypt.org/2026/03/11/shorter-certs-certbot) · [Certbot 설치 안내](https://certbot.eff.org/instructions?os=snap&tab=standard&ws=nginx)

| Nginx 경로 | 배치 |
|---|---|
| `/` 및 React 직접 링크 | `frontend/dist`. `try_files $uri $uri/ /index.html`을 사용한다. 루트 URL과 `/chat` 새로고침을 검증한다. |
| `/api/profile/` | 정확한 경로만 Django `127.0.0.1:8001`로 전달한다. 브라우저 쿠키·CSRF 헤더·응답 `Set-Cookie`를 유지하고 Basic Auth의 Authorization은 업스트림에 보내지 않는다. |
| `/api/chat`, `/api/regions`, `/api/location/region`, `/api/ask`, `/api/policies/…` | 승인한 경로만 FastAPI `127.0.0.1:8000`로 전달한다. 채팅은 요청 본문과 호출 빈도·동시성을 제한하고 `proxy_read_timeout 130s` 기준으로, 브라우저 120초 내 성공 여부를 시험한다. |
| `/admin/`, `/static/` | 처음에는 담당자 IP·Nginx 참가자 인증·Django Staff 로그인을 적용했다. 단기 공개 시연에서는 Django Staff 로그인으로 관리자 기능을 제한한다. Django 정적 파일만 `/static/`에 연결한다. |
| `/api/internal/…`, `/api/sessions/…`, `/docs`, `/redoc`, `/openapi.json`, `/health/db`, 기타 API 경로 | 외부 404. 미등록 API 요청이 SPA로 떨어지지 않게 별도 API catch-all을 둔다. |
| `/api/policy-updates/ingest/` | 기본 404. 9절의 Actions 시험을 할 동안만 해당 exact location을 연다. |

초기 제한 검증에서는 HTTPS `server`에 IP 허용 목록과 `auth_basic`을 적용하고, 관리자 경로의 허용 목록은 담당자 IP로 좁혔다. Nginx에서 `proxy_set_header Host $host`, `proxy_set_header X-Forwarded-Proto https`, `proxy_set_header X-Forwarded-For $remote_addr`를 직접 지정한다. 브라우저용 프록시 location에는 `proxy_set_header Authorization ""`를 적용한다. 초기 참가자 비밀번호는 `htpasswd`로 생성했다. GitHub Actions 연결을 위한 임시 개방 중에는 화면과 관리자에 초기 제한을 유지했다. 단기 공개 시연 전환은 7.4절을 따른다.

### 7.3 초기 제한 검증용 Nginx 사이트 구성

실제 서버에서는 Nginx 예제를 `/etc/nginx/sites-available/silvertalk-http`와 `/etc/nginx/sites-available/silvertalk-https`로 나누고 `sites-enabled`에서 활성화했다. `STATIC_IPV4`에는 고정 IPv4를 넣었다. 아래 제한 검증 예시의 `192.0.2.10`은 배포 담당자, `198.51.100.20`은 강사·참가자의 IP 자리다. 기본 사이트는 비활성화했다.

처음에는 HTTP server 블록만 적용해 ACME 검증을 마친다. `/var/www/acme`를 만들고 인증서 발급 뒤 HTTPS server를 적용한다. 참가자 인증 파일은 `sudo htpasswd -cB /etc/nginx/silvertalk.htpasswd <참가자이름>`으로 만들고, Ubuntu 기본 워커 기준 `root:www-data` 소유와 `0640`으로 설정한다. 사용자를 추가할 때는 `-c`를 빼 기존 파일을 유지한다. `sudo -u www-data test -r /srv/silvertalk/frontend/dist/index.html`로 정적 파일 읽기 권한을 확인한다.

~~~nginx
limit_req_zone $binary_remote_addr zone=silvertalk_chat:1m rate=12r/m;
limit_req_zone $binary_remote_addr zone=silvertalk_ingest:1m rate=10r/m;
limit_conn_zone $server_name zone=silvertalk_chat_concurrency:1m;
limit_conn_zone $server_name zone=silvertalk_ingest_concurrency:1m;

server {
    listen 80;
    server_name STATIC_IPV4;
    location ^~ /.well-known/acme-challenge/ {
        root /var/www/acme;
        try_files $uri =404;
    }
    location / { return 308 https://STATIC_IPV4$request_uri; }
}

server {
    listen 443 ssl;
    server_name STATIC_IPV4;
    ssl_certificate /etc/letsencrypt/live/STATIC_IPV4/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/STATIC_IPV4/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    if ($host != STATIC_IPV4) { return 421; }

    satisfy all;
    allow 192.0.2.10;
    allow 198.51.100.20;
    deny all;
    auth_basic "Silvertalk demo";
    auth_basic_user_file /etc/nginx/silvertalk.htpasswd;
    access_log off;

    root /srv/silvertalk/frontend/dist;
    index index.html;
    include /etc/nginx/snippets/silvertalk-ingest.conf;

    location = /api/profile/ {
        include /etc/nginx/snippets/silvertalk-browser-proxy.conf;
        proxy_pass http://127.0.0.1:8001;
    }
    location = /api/chat {
        limit_req zone=silvertalk_chat burst=5 nodelay;
        limit_req_status 429;
        limit_conn silvertalk_chat_concurrency 2;
        limit_conn_status 429;
        proxy_read_timeout 130s;
        include /etc/nginx/snippets/silvertalk-browser-proxy.conf;
        proxy_pass http://127.0.0.1:8000;
    }
    location ~ ^/api/(regions|location/region|ask)$ {
        include /etc/nginx/snippets/silvertalk-browser-proxy.conf;
        proxy_pass http://127.0.0.1:8000;
    }
    location ^~ /api/policies/ {
        include /etc/nginx/snippets/silvertalk-browser-proxy.conf;
        proxy_pass http://127.0.0.1:8000;
    }
    location = /api { return 404; }
    location /api/ { return 404; }
    location ~ ^/(docs|redoc|openapi\.json|health)(/|$) { return 404; }

    location ^~ /admin/ {
        allow 192.0.2.10;
        deny all;
        include /etc/nginx/snippets/silvertalk-browser-proxy.conf;
        proxy_pass http://127.0.0.1:8001;
    }
    location ^~ /static/ {
        alias /srv/silvertalk/django-static/;
    }
    location / { try_files $uri $uri/ /index.html; }
}
~~~

`/etc/nginx/snippets/silvertalk-browser-proxy.conf`에는 아래를 쓴다. 참가자의 Basic 인증값은 Nginx에서만 처리한다.

~~~nginx
client_max_body_size 16k;
proxy_set_header Host $host;
proxy_set_header X-Forwarded-Proto https;
proxy_set_header X-Forwarded-For $remote_addr;
proxy_set_header Authorization "";
~~~

`/etc/nginx/snippets/silvertalk-ingest.conf`의 기본 내용은 아래 한 줄이다. 시험 시간에만 9절 설정으로 바꾼 뒤 다시 복구한다.

~~~nginx
location = /api/policy-updates/ingest/ { return 404; }
~~~

### 7.4 단기 공개 시연 구성

1. Django `/admin/`에서 우리 팀에 관리자 계정을 발급한다. 정책 검토·알림을 담당하는 계정은 `Active`와 `Staff`를 켜고 `Policy Managers` 그룹에 추가한다. 최고 관리자 권한은 계정과 권한을 설정할 담당자에게 둔다. [정책 담당자 권한 명세](../policy-updates.md#5-관리자-운영)
2. `/etc/nginx/sites-available/silvertalk-https`를 백업하고, HTTPS `server` 범위의 참가자 `allow`·`deny` 및 Nginx Basic Auth 두 줄을 제거한다. `/admin/`의 IP 제한과 Nginx Basic Auth도 제거하고 아래처럼 Django 프록시를 유지한다. `/admin/` 로그인 폼은 열리며 실제 관리 기능은 Django의 활성 Staff 계정과 메뉴별 권한으로 제어한다.
3. `silvertalk-ingest-closed.conf`를 `/etc/nginx/snippets/silvertalk-ingest.conf`에 적용한다. `sudo nginx -t`가 성공한 뒤 Nginx를 reload한다. 기존 `/api/internal/…` 및 `/api/sessions/…` 차단과 채팅 빈도·동시성 제한은 유지한다.
4. Lightsail의 HTTPS `443/TCP`를 전체 IPv4에 허용한다. SSH는 배포자 IP로 제한하고 `80`과 DB·앱 포트는 닫아 둔다. 다른 네트워크의 새 브라우저 세션에서 화면·채팅이 참가자 암호 없이 열리는지, `/admin/`이 Django 로그인을 요구하는지, 알림 수신 경로가 `404`인지 확인하는 구성이다.

~~~nginx
location ^~ /admin/ {
    include /etc/nginx/snippets/silvertalk-browser-proxy.conf;
    proxy_pass http://127.0.0.1:8001;
}
~~~

## 8. SES SMTP 준비와 실제 발송

이번 배포에는 **서울 SES Mail Manager SMTP**를 사용했다. 직접 시험 메일과 정책 알림 메일 모두 실제 수신했으며, 결과는 0.3절에 기록했다.

1. 서울 리전 SES에서 발신 이메일과 승인된 팀 수신 이메일을 각각 **Verified Identity**로 등록한다. Sandbox에서는 검증된 수신자에게 발송할 수 있다. 이번 시험은 검증한 수신 주소를 사용했다.
2. 서울 SES의 **SMTP settings → Create SMTP credentials**에서 **Mail Manager SMTP**로 발급한다. 엔드포인트가 `Active`가 되면 CSV의 SMTP 호스트와 **원문(Raw)** 사용자 이름·비밀번호로 Django를 설정한다. 호스트에는 프로토콜이나 포트 표기를 붙이지 않는다. 포트 **587**과 **STARTTLS**를 사용한다. 발급 시 생성된 인증 ingress endpoint·정책·규칙·역할을 식별할 수 있게 기록한다. [Mail Manager 발급과 연결](https://docs.aws.amazon.com/ses/latest/dg/smtp-credentials-mail-manager.html) · [SES의 두 SMTP 방식](https://docs.aws.amazon.com/ses/latest/dg/send-email-smtp.html)
3. SMTP 연결을 진단할 때 Lightsail에서 실제 CSV의 SMTP 호스트로 DNS·TCP 587·STARTTLS를 확인한다. SMTP는 서버에서 나가는 연결이다.

~~~bash
smtp_host='YOUR_MAIL_MANAGER_SMTP_ENDPOINT'
openssl s_client -starttls smtp -connect "$smtp_host:587" -servername "$smtp_host"
~~~

4. `/srv/silvertalk/.env.django`에 아래 값을 적용한다. CSV의 구분용 따옴표는 제외하고 실제 값에 포함된 문자는 보존한다. `dc up -d --no-deps --force-recreate django`로 환경값을 적용한다.

~~~dotenv
POLICY_UPDATE_EMAIL_ENABLED=True
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
DEFAULT_FROM_EMAIL=YOUR_VERIFIED_SENDER
EMAIL_HOST=YOUR_MAIL_MANAGER_SMTP_ENDPOINT
EMAIL_PORT=587
EMAIL_HOST_USER=YOUR_RAW_SMTP_USERNAME
EMAIL_HOST_PASSWORD=YOUR_RAW_SMTP_PASSWORD
EMAIL_USE_TLS=True
EMAIL_TIMEOUT=10
~~~

5. `dc exec django python manage.py createsuperuser`를 대화형으로 실행한다. Django 관리자에서 `Policy Managers` 그룹을 만들고 아래 권한을 붙인다. 활성 Staff 계정 한 명에 그룹을 부여하고 승인된 검증 이메일을 넣은 후 이 계정으로 로그인된다면 구성 확인이 끝난다.

   - `policy_updates.view_policycheckrun`
   - `policy_updates.view_policychange`
   - `policy_updates.change_policychange`
   - `policy_updates.view_notification`
   - `policy_updates.change_notification`

6. `dc exec django python manage.py shell`에서 실제 발송을 한 건 시도한다. 수신 허용된 주소를 입력하고, 자격 증명이나 상세 오류 화면은 외부에 공유하지 않는다.

~~~python
from django.conf import settings
from django.core.mail import send_mail

send_mail(
    "[Silvertalk TEST] SES connectivity",
    "Silvertalk SMTP test.",
    settings.DEFAULT_FROM_EMAIL,
    ["YOUR_VERIFIED_RECIPIENT"],
    fail_silently=False,
)
~~~

이후 9절의 Actions를 통해 **정책 알림에서 발생한 메일**도 별도로 확인한다. `send_mail`의 반환값 1은 SMTP 수락을 의미하므로 받은편지함과 스팸함의 실제 도착을 확인한다. 연결 실패는 587/TLS, 인증 실패는 SMTP 리전과 자격 증명, 발신·수신 거부는 Verified Identity를 우선 확인한다. 실패 시에는 **시도 시각, Sandbox 및 Identity 상태, 오류 분류, 요청당 DB 알림 수**를 기록한다. 기존 앱은 DB 알림을 유지하며 실패한 메일을 자동 재시도하지 않는다. 동일 payload를 재전송해도 이메일이 다시 발송되지 않는다. SMTP 설정을 고친 뒤 새 시험 이벤트를 제출할 때는 알림을 받는 사람이 새 메일을 예상하는지 확인한다.

[SES 인수인계](../policy-update-email.md) · [Sandbox 제한](https://docs.aws.amazon.com/ses/latest/dg/request-production-access.html) · [SMTP 자격 증명](https://docs.aws.amazon.com/ses/latest/dg/smtp-credentials.html) · [SES 리전별 엔드포인트](https://docs.aws.amazon.com/general/latest/gr/ses.html)

## 9. 필수 수동 GitHub Actions → AWS 관리자 알림·SES

### 9.1 선택한 흐름

현재 `policy_update.yml`은 `workflow_dispatch`와 예약 이벤트가 공존하며 `POLICY_UPDATE_ENABLED=true`이면 실제 공공데이터 분할 수집·저장을 수행한다. 현재 `test_django_work`의 알림 테스트는 GitHub 러너 내부의 Django를 시험한다. **이번 필수 시험은 별도 `workflow_dispatch` 전용 YAML에서 GitHub-hosted runner가 Lightsail의 Django HTTPS 엔드포인트로 가상 변경 하나를 보내는 구성**으로 한다. 기존 워크플로의 `POLICY_UPDATE_ENABLED`를 `false` 또는 미설정으로 유지하고, 기존 스냅샷과 `api-check-results` 브랜치는 사용하지 않는다. 공공데이터 API 키나 GitHub 브랜치 쓰기 권한도 이 새 흐름에는 필요하지 않다.

GitHub 기본 브랜치는 `dev`다. 수동 버튼을 쓰려면 승인된 변경으로 아래 워크플로를 기본 브랜치에 먼저 반영한다. Settings → Environments에서 `silvertalk-demo`를 생성하고 배포 브랜치를 `dev`로 제한한다. URL은 `SILVERTALK_INGEST_URL` Variable, 토큰은 `SILVERTALK_POLICY_TOKEN` Secret으로 등록한다. 환경 Variable/Secret을 관리할 권한이 없다면 저장소 관리자가 추가해야 한다. 토큰 값은 Django의 `POLICY_UPDATE_API_TOKEN`과 동일한 별도의 임시 난수다. 값이 비어 있거나 승인 브랜치에서 실행할 수 없으면 게시·실행 또는 권한 조정을 담당자에게 넘긴다.

[수동 워크플로 이벤트](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#workflow_dispatch) · [GitHub 환경과 브랜치 제한](https://docs.github.com/en/actions/how-tos/deploy/configure-and-manage-deployments/manage-environments)

### 9.2 실행할 워크플로

아래 내용을 `.github/workflows/silvertalk-aws-notification-demo.yml`로 저장한다. `SILVERTALK_INGEST_URL`은 끝 슬래시를 포함한 `https://<고정-IPv4>/api/policy-updates/ingest/`다. 신뢰 검증을 끄지 않고, 리다이렉트는 따라가지 않으며, 성공 상태와 알림 수만 로그에 남긴다. 한 실행에서 같은 요청을 두 번 제출해 중복 방지를 함께 확인한다.

~~~yaml
name: 실버톡 AWS 관리자 알림 수동 검증

on:
  workflow_dispatch:

permissions: {}

concurrency:
  group: silvertalk-aws-notification-demo
  cancel-in-progress: false

jobs:
  send-demo-policy:
    if: github.ref == 'refs/heads/dev'
    runs-on: ubuntu-latest
    timeout-minutes: 5
    environment: silvertalk-demo
    steps:
      - name: 가상 정책 1건 전송 및 동일 요청 재검증
        env:
          INGEST_URL: ${{ vars.SILVERTALK_INGEST_URL }}
          INGEST_TOKEN: ${{ secrets.SILVERTALK_POLICY_TOKEN }}
        run: |
          python3 - <<'PY'
          import json
          import os
          from datetime import datetime, timezone
          from urllib.error import HTTPError, URLError
          from urllib.parse import urlsplit
          from urllib.request import HTTPRedirectHandler, Request, build_opener

          class NoRedirect(HTTPRedirectHandler):
              def redirect_request(self, req, fp, code, msg, headers, newurl):
                  return None

          url = os.environ.get("INGEST_URL", "")
          token = os.environ.get("INGEST_TOKEN", "")
          target = urlsplit(url)
          if (
              target.scheme != "https" or not target.hostname
              or target.username is not None or target.password is not None
              or target.query or target.fragment
              or target.path != "/api/policy-updates/ingest/"
              or not token
          ):
              raise SystemExit("HTTPS ingest URL 또는 Secret 설정을 확인하세요.")

          run_id = f"aws-demo-{os.environ['GITHUB_RUN_ID']}-{os.environ['GITHUB_RUN_ATTEMPT']}"
          now = datetime.now(timezone.utc).isoformat()
          payload = {
              "source": "github_actions_test",
              "external_run_id": run_id,
              "started_at": now,
              "completed_at": now,
              "status": "success",
              "collection_complete": True,
              "total_count": 1,
              "added_count": 1,
              "modified_count": 0,
              "deleted_count": 0,
              "changes": [{
                  "policy_id": run_id,
                  "policy_name": f"[시연] 가상 복지 정책 {run_id}",
                  "change_type": "added",
                  "before_data": None,
                  "after_data": {"demo_only": True},
                  "changed_fields": [],
              }],
          }
          body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
          opener = build_opener(NoRedirect())
          for replay, expected_status in enumerate((201, 200)):
              request = Request(url, data=body, method="POST", headers={
                  "Authorization": f"Bearer {token}",
                  "Content-Type": "application/json",
                  "Accept": "application/json",
              })
              try:
                  with opener.open(request, timeout=30) as response:
                      status = response.status
                      result = json.load(response)
              except HTTPError as exc:
                  raise SystemExit(f"ingest HTTP {exc.code}, run_id={run_id}") from None
              except (OSError, URLError, ValueError):
                  raise SystemExit(f"ingest 연결 또는 응답 실패, run_id={run_id}") from None

              count = result.get("notifications_created")
              if (status != expected_status or result.get("replayed") is not bool(replay)
                      or not isinstance(count, int) or (count != 0 if replay else count < 1)):
                  raise SystemExit(f"응답 또는 알림 수 불일치, HTTP {status}, run_id={run_id}")
              print(f"HTTP {status}, notifications_created={count}, run_id={run_id}")
          PY
~~~

### 9.3 접속 창 설정과 검증

아래 절차는 12월 3일 초기 제한 모드에서 사용한 수동 시험 순서다. 단기 공개 시연 중에는 0.4절의 `443` 설정을 기준으로 운영하고, 수신 경로를 새로 시험할 때만 잠깐 활성화한다.

표준 GitHub-hosted runner는 주소 범위가 넓고 변동하므로 고정된 GitHub IP를 가정하지 않는다. Lightsail 방화벽은 포트 단위로 제어한다. 따라서 일시적으로 IPv4 `443` 범위를 넓히기 전 Nginx의 **정확한 POST 경로 한 개**만 예외로 둔다. SSH와 일반 UI의 접근 제한은 계속 적용한다. [GitHub-hosted runner IP 안내](https://docs.github.com/en/actions/reference/runners/github-hosted-runners#ip-addresses)

1. 7절의 인입 제한 영역이 Nginx `http` 컨텍스트에 정의되어 있는지 확인한다. 수동 시험 직전에 `silvertalk-ingest.conf`의 기본 404를 아래 location으로 **교체**한다. 나머지 경로는 팀 IP와 인증을 유지한다.

~~~nginx
location = /api/policy-updates/ingest/ {
    allow all;
    auth_basic off;
    if ($request_method != POST) { return 405; }
    if ($args != "") { return 400; }
    limit_req zone=silvertalk_ingest burst=4 nodelay;
    limit_req_status 429;
    limit_conn silvertalk_ingest_concurrency 3;
    limit_conn_status 429;
    client_max_body_size 64k;
    client_body_timeout 10s;
    proxy_connect_timeout 3s;
    proxy_read_timeout 45s;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header Authorization $http_authorization;
    proxy_pass http://127.0.0.1:8001;
}
~~~

2. `sudo nginx -t` 후 reload한다. **시험 창 동안만** Lightsail의 Networking → IPv4 firewall에서 `443/tcp`를 전체 IPv4에 허용한다. `22`와 DB 포트는 늘리지 않는다. `443`을 연 직후 팀 외 네트워크에서 `/`과 `/admin/`이 차단되는지 확인한다. 차단에 실패하면 전체 IPv4 규칙을 바로 지우고 수정한다. 전용 경로의 잘못된 토큰 POST는 `403`, 일반 GET은 `405`가 기대값이다.
3. Actions → **실버톡 AWS 관리자 알림 수동 검증** → **Run workflow** → `dev`를 선택한다. Environment에 승인자가 지정돼 있다면 시험 창 안에서 승인한다. 로그에서 최초 **201 + 신규 알림 1개 이상**, 재전송 **200 + 신규 알림 0개**를 확인한다.
4. 팀 IP에서 Django **Admin → Policy check runs / Policy changes / Notifications**로 들어가 같은 `run_id`에 대응하는 가상 정책과 수신자별 알림을 확인한다. 승인된 수신자가 받은편지함·스팸함에서 해당 제목의 새 메일을 확인한다. **DB 알림과 받은편지함은 별도 증빙**이다.
5. 워크플로에서 타임아웃이 발생하면 서버가 이미 저장했을 수 있으므로 로그의 `run_id`로 Admin을 먼저 확인한다. 재시도 동작을 보여 줄 때 첫 실행의 동일 payload를 사용하고, Actions의 새 실행 시도 번호는 새 가상 이벤트가 될 수 있음을 고려한다.
6. 시험이 끝나면 Lightsail 방화벽에서 전체 IPv4 `443` 규칙을 먼저 제거한다. 기존 팀·강사 제한 규칙이 남았는지 확인하고 exact ingest location을 다시 `404`로 변경한다. `nginx -t`와 reload 후 팀 외에서 시험 접근이 닫혔는지 확인한다. 재시연 예정이 없으면 Secrets와 Django 토큰을 폐기한다.

## 10. Lightsail 인수 시험과 문제 대응

아래 표에는 설계 당시의 인수 시험 기준을 남긴다. 12월 3일에 공유된 실행 결과는 0.3절에서 확인한다. 시험 입력은 가상 프로필·좌표·대화를 사용한다.

| 시험 | 합격 조건과 실패 시 점검 |
|---|---|
| 용량과 모델 | `dc ps`에 반복 재시작이 없고 `free -h`의 `available`이 모델 준비 및 대표 질문 실행 뒤 1 GiB 이상을 유지한다. 첫 질문과 연속 3건을 보내 브라우저의 120초 제한 안에서 응답하는지 확인한다. Lightsail **Metrics**의 CPU 사용률·버스트 용량, `docker stats --no-stream`, 메모리·OOM·디스크 로그를 각 단계에서 기록한다. |
| DB와 검색 | PostgreSQL 대화 테이블 및 Django 마이그레이션, Qdrant 5,289개·`green`, Neo4j `ready`·ID 차이 0. `/health`와 `/health/db`가 성공하고 실제 채팅과 검색이 성공한다. |
| 브라우저와 HTTPS | 팀·강사 네트워크에서 루트와 `/chat` 직접 진입·새로고침, 정책 상세, 관리자 CSS가 정상이다. 쿠키에 Secure가 있고 HTTPS가 신뢰된다. 미지원 API는 404다. |
| 지역과 출처 | 전국 제도 / 특정 지역 정책 / 근거 없는 가상 질문을 각각 확인한다. 횡성군 식사 지원 같은 검증 문항에서 후속 “어떻게 신청해요?”가 이전 제도와 지역을 유지하고 답변과 출처가 맞는다. HTTP 상태 외에 `answer_status`와 `graph_status`도 확인한다. |
| 프로필 격리 | 별도 창에서 가상 프로필의 저장·조회·수정·삭제 및 개인화 변경을 검증한다. 채팅 payload에 프로필 원문이 없어야 한다. CSRF 검증, 다른 브라우저 격리, 내부 API 차단을 확인한다. |
| 접근 권한 | IPv6 꺼짐, 배포자 IPv4만 SSH 허용, `80` 닫힘을 확인한다. 초기 제한 검증에서는 팀 외 주소의 화면·Admin 접근을 차단한다. 공개 시연에서는 일반 화면과 채팅을 허용하고 관리자 기능에는 우리 팀 Django 계정이 필요하다. 두 경우 모두 `/api/internal/…`, `/api/sessions/…`, DB·앱 포트를 외부에서 차단한다. 수동 시험을 닫으면 ingest가 `404`를 반환해야 한다. |
| 장애 | 승인된 가상 질문에서 Neo4j 연결 오류 후 부분 안내, Django 내부 조회 오류 후 일반 답변, OpenAI 실패 시 오류 처리, 긴급/일상 회귀 문항을 점검한다. 시험 후 정상 설정을 복구하고 대표 질문을 다시 실행한다. |
| **Actions / SES** | 실제 GitHub Actions 201→200과 Admin 알림을 확인한다. 직접 SMTP 시도 및 실제 정책 알림 발송 시도 결과를 저장한다. SES가 실패하면 받은편지함 화면을 성공 증빙으로 쓰지 않고 실패 분류와 시도 기록을 남긴다. |

문제 해결 우선순위는 **메모리·디스크 → DB 상태와 동일 데이터 버전 → 고정 IPv4·Lightsail 방화벽·Nginx 인증서 → 키·토큰**이다. 포트 장애는 `ss -lnt`, `nginx -t`, Lightsail의 Networking 순으로 확인한다. 비용 정리는 Stop이 아닌 Delete를 사용한다. 인스턴스 재부팅이 필요한 경우 동일한 고정 IPv4에서 Docker 컨테이너, 모델 와밍업, HTTPS를 다시 확인한다. 모델 로드가 8 GiB에서 실패하면 단일 워커와 CPU 전용 패키지를 확인하고 Neo4j 메모리 상한을 적용해 다시 시험한다. 새 플랜 구매는 3절 기준을 따른다.

## 11. 12월 4일 16:00 삭제

1. **15:30부터 증빙을 모은다.** 배포 SHA, 데이터 버전, 적재 검사 두 건, 안전한 화면 캡처, GitHub run ID·결과, SES 발송 시도와 수신 여부, Lightsail 인스턴스 이름·생성 시각·고정 IPv4 이름을 남긴다. 토큰·SMTP 비밀번호·대화와 프로필은 증빙에 포함하지 않는다.
2. **16:00에 외부 진입을 닫는다.** Nginx ingest를 `404`로 돌리고 Lightsail 공개 `80/443` 규칙을 닫는다. 진행 중인 시연용 GitHub 실행을 확인하고, `silvertalk-demo` 환경의 시연용 URL Variable과 토큰 Secret을 제거한다.
3. **Lightsail → Instances → `silvertalk-demo` → Delete**로 삭제한다. 인스턴스 번들 디스크의 Docker 볼륨도 함께 폐기되므로 삭제 전에 증빙을 가져와야 한다. **Stop을 선택하면 과금이 계속된다.** 다른 용도로 만든 별도 디스크와 수동 스냅샷은 인스턴스 삭제에 따라 자동으로 사라지지 않으므로 팀이 추가한 항목을 이름으로 확인해 삭제한다.
4. **Lightsail → Networking**에서 `silvertalk-demo-ip`의 할당을 해제한다. 아직 연결된 것으로 표시되면 팀 인스턴스 이름을 대조하고 연결 해제 후 삭제한다. 이번 시연을 위해 만든 Lightsail SSH 키 페어도 이름을 확인해 정리한다. 공용 기본 키에는 손대지 않는다.
5. **서울 SES·IAM**에서 시연용 SES Identity와 SMTP 자격 증명을 정리한다. IAM 기반 방식은 시연 전용 액세스 키·사용자를 정리하고, Mail Manager 방식은 시연용 ingress endpoint를 삭제한 뒤 생성 시 기록한 전용 규칙 집합·트래픽 정책·역할을 정리한다. 관리자가 발급했다면 회수와 삭제 결과를 확인한다. 이번에 별도 발급한 OpenAI 키도 회수한다.
6. **16:45까지** 서울 Lightsail 콘솔에서 인스턴스 이름과 고정 IP 이름이 목록에서 사라졌고 팀의 추가 디스크·스냅샷이 남지 않았음을 확인한다. 기존 HTTPS 주소가 더 이상 시연 앱에 연결되지 않는지 확인하고 삭제 시각을 남긴다. Billing은 권한이 있는 사람이 표시 갱신 후 대조한다.

~~~powershell
# 삭제 후 읽기 전용 교차검증. 해당 이름의 결과가 각각 []여야 한다.
aws lightsail get-instances --profile silvertalk --region ap-northeast-2 --query "instances[?name=='silvertalk-demo'].name" --output json
aws lightsail get-static-ips --profile silvertalk --region ap-northeast-2 --query "staticIps[?name=='silvertalk-demo-ip'].name" --output json
aws lightsail get-instance-snapshots --profile silvertalk --region ap-northeast-2 --query "instanceSnapshots[?fromInstanceName=='silvertalk-demo'].name" --output json
~~~

[Lightsail 인스턴스 삭제](https://docs.aws.amazon.com/lightsail/latest/userguide/delete-an-amazon-lightsail-instance.html) · [고정 IPv4 삭제](https://docs.aws.amazon.com/lightsail/latest/userguide/how-to-delete-static-ip.html) · [Lightsail 스냅샷](https://docs.aws.amazon.com/lightsail/latest/userguide/understanding-snapshots-in-amazon-lightsail.html)
