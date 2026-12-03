# Lightsail에서 실버톡 실행하기

서울 Lightsail 8GB, 고정 IPv4, Docker Compose v2.30 이상을 기준으로 한다. 호스트의 Nginx가 React와 HTTPS를 제공하며 Django, FastAPI, PostgreSQL, Qdrant, Neo4j는 Docker에서 실행한다.

## 환경 파일 준비

프로젝트 루트에서 처음 설정할 때 예제 세 개를 복사한다.

~~~powershell
Copy-Item deploy/env/compose.env.example .env.deploy
Copy-Item deploy/env/fastapi.env.example .env.fastapi
Copy-Item deploy/env/django.env.example .env.django
~~~

| 파일 | 입력할 값 |
|---|---|
| `.env.deploy` | PostgreSQL 암호, Neo4j 암호, 프로필 서비스 토큰을 각각 발급한다. PostgreSQL 암호는 연결 URI에도 쓰므로 `openssl rand -hex 32`로 생성한 16진수 값을 사용한다. Compose가 Django와 FastAPI의 공통 값을 전달한다. |
| `.env.fastapi` | 실제 채팅에는 `OPENAI_API_KEY`를 입력한다. 위치 기능을 시연할 때는 `KAKAO_REST_API_KEY`도 넣는다. 로컬에서 모델 다운로드 없이 점검할 때는 `WARMUP_ON_START=false`를 사용한다. |
| `.env.django` | `PUBLIC_ORIGIN`에 실제 `https://고정IPv4`를, `DJANGO_SECRET_KEY`와 `POLICY_UPDATE_API_TOKEN`에는 각각 다른 난수를 넣는다. 메일 설정은 아래 SES 단계에서 입력한다. |

`.env.fastapi`와 `.env.django`의 값은 Compose가 원문으로 읽는다. `KEY=값` 형식으로 작성하고 값 바깥에 따옴표를 붙이지 않는다. 환경 파일은 Git과 배포 아카이브에서 제외하고, SMTP CSV는 작업 폴더 밖에 보관한다. 서버의 환경 파일 권한은 `0600`으로 설정한다.

로컬 검증에 별도 프로젝트 이름을 쓰고, 기존 컨테이너와 포트가 겹치면 환경 파일에서 `FASTAPI_LOOPBACK_PORT=18000`, `DJANGO_LOOPBACK_PORT=18001`로 설정한다. Lightsail의 Nginx 예제는 기본 호스트 포트 `8000/8001`을 사용한다.

~~~powershell
docker compose -p silvertalk-local --env-file .env.deploy -f docker-compose.deploy.yml config --quiet
~~~

## 서버로 가져갈 파일

팀이 검토한 배포 커밋에서 앱과 승인된 데이터만 아카이브한다. React도 같은 커밋에서 빌드한다.

~~~powershell
Push-Location frontend
npm.cmd ci
npm.cmd run build
Pop-Location

git archive --format=tar --output=silvertalk-source.tar HEAD `
  Dockerfile.deploy .dockerignore docker-compose.deploy.yml requirements.txt deploy `
  backend src scripts django_backend data/rag/nationwide_v3 `
  data/embeddings/nationwide_2026_11_26_6efc3b7671b3 data/derived/benefit_restrictions
tar -czf silvertalk-frontend.tar.gz frontend/dist
Get-FileHash silvertalk-source.tar,silvertalk-frontend.tar.gz -Algorithm SHA256
~~~

두 파일을 Lightsail로 전송하고 `sha256sum`을 대조한 뒤 `/srv/silvertalk`에 푼다. `deploy/env`의 예제로 서버 환경 파일을 만든다.

## DB 초기화와 앱 기동

아래는 새 Lightsail 인스턴스에서 실행할 Bash 명령이다.

~~~bash
cd /srv/silvertalk
dc() { docker compose -p silvertalk --env-file .env.deploy -f docker-compose.deploy.yml "$@"; }

chmod 600 .env.deploy .env.fastapi .env.django
mkdir -p reports django-static
dc config --quiet
dc pull postgres qdrant neo4j-v3
dc build fastapi django
dc up -d --wait --wait-timeout 120 postgres qdrant neo4j-v3

dc exec -T postgres sh -c 'psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < src/memory/schema.sql
dc run --rm -T --no-deps django python manage.py migrate --noinput
dc run --rm -T --no-deps django python manage.py collectstatic --noinput
dc run --rm -T --no-deps django python manage.py check --deploy

rag=data/rag/nationwide_v3
vectors=data/embeddings/nationwide_2026_11_26_6efc3b7671b3
collection=welfare_chunks_v3_6efc3b7671b3

dc run --rm -T --no-deps fastapi python scripts/verify_v3_vectors.py \
  --data-dir "$rag" --vectors-dir "$vectors"
dc run --rm -T --no-deps fastapi python scripts/load_v3_qdrant.py \
  --data-dir "$rag" --vectors-dir "$vectors" --qdrant-url http://qdrant:6333 \
  --allow-remote --execute --report reports/qdrant-deploy.json
dc run --rm -T --no-deps -e NEO4J_URI= fastapi python scripts/load_v3_neo4j.py \
  --data-dir "$rag" --qdrant-url http://qdrant:6333 --qdrant-collection "$collection" \
  --report reports/neo4j-deploy.json

dc up -d django fastapi
dc ps
~~~

적재 합격 기준은 Qdrant `green`·5,289개, Neo4j `ready`·청크 ID 차이 0이다. `-e NEO4J_URI=`는 Neo4j 적재 명령에만 적용한다. 적재를 다시 확인할 때는 보고서 경로를 바꾸고 Qdrant `--verify-only`를 사용한다. 중단된 적재를 이어갈 때는 `--resume` 조건을 확인한다.

와밍업이 끝나면 `curl --fail http://127.0.0.1:8000/health`, `curl --fail http://127.0.0.1:8000/health/db`, 대표 질문 순으로 확인한다. Django의 외부 HTTP→HTTPS 전환은 Nginx에서 처리한다. 전역 `SECURE_SSL_REDIRECT`를 켜면 FastAPI의 내부 프로필 HTTP 조회에 영향을 준다. `check --deploy`의 프록시·HSTS 관련 경고는 이 서버 구성과 대조한다.

## 고정 IPv4와 Nginx

`deploy/nginx`의 `silvertalk-http.conf`와 `silvertalk-https.conf`를 Ubuntu의 `sites-available`에 설치한다. `STATIC_IPV4`를 실제 고정 IPv4로, `192.0.2.10`과 `198.51.100.20`은 실제 관리자·시연 참가자 공인 IP로 바꾼다.

1. `/var/www/acme`를 만들고 HTTP 파일을 먼저 `sites-enabled`에서 활성화한다. Nginx 기본 사이트를 비활성화한 뒤 `sudo nginx -t`와 reload를 확인한다. Lightsail IPv4 방화벽에서 80번을 인증서 발급 중에 허용한다.
2. Certbot 5.4 이상으로 실제 고정 IPv4의 인증서를 발급한다. staging과 실제 인증서 이름을 분리한다.

   ~~~bash
   static_ipv4=203.0.113.10 # 실제 Lightsail 고정 IPv4로 바꾼다.
   sudo /snap/bin/certbot certonly --staging --preferred-profile shortlived \
     --webroot --webroot-path /var/www/acme --ip-address "$static_ipv4" \
     --cert-name silvertalk-ip-staging
   sudo /snap/bin/certbot certonly --preferred-profile shortlived \
     --webroot --webroot-path /var/www/acme --ip-address "$static_ipv4" \
     --cert-name "$static_ipv4"
   ~~~

3. `silvertalk-browser-proxy.conf`를 `/etc/nginx/snippets/`에 원래 이름으로 설치한다. `silvertalk-ingest-closed.conf`는 `/etc/nginx/snippets/silvertalk-ingest.conf`로 설치한다. `htpasswd`로 `/etc/nginx/silvertalk.htpasswd`를 만들고 Ubuntu 기본 설정 기준 `root:www-data` 소유와 `0640` 권한을 적용한다.
4. HTTPS 파일을 활성화한다. `sudo nginx -t` 성공 후 reload하고, 팀 IP에서 실제 인증서를 확인한 뒤 80번 규칙을 제거한다.

Django 관리자와 챗봇은 허용된 팀에서 사용한다. 현재 채팅 세션 ID의 소유권 검증이 없으므로 가상 프로필과 가상 질문으로 시연한다.

## Mail Manager SMTP와 수동 GitHub Actions

1. 검증한 발신 주소를 `DEFAULT_FROM_EMAIL`에 넣는다. Mail Manager CSV의 호스트, 원문 사용자 이름, 원문 암호를 `EMAIL_HOST`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`에 넣는다. 포트는 `587`, `EMAIL_USE_TLS=True`를 사용한다. `EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend`, `POLICY_UPDATE_EMAIL_ENABLED=True`로 바꾸고 `dc up -d --force-recreate django`를 실행한다.
2. [관리자 권한](../docs/policy-updates.md)에 따라 검증된 수신 주소를 Staff 계정에 등록한다. Django 셸에서 `send_mail()`로 테스트 메일 한 건을 보내 받은편지함을 확인한다.
3. 수동 워크플로를 `dev`에 반영한 뒤 GitHub Environment `silvertalk-demo`를 준비한다. `SILVERTALK_INGEST_URL` Variable은 `https://<고정-IPv4>/api/policy-updates/ingest/`, `SILVERTALK_POLICY_TOKEN` Secret은 `.env.django`의 `POLICY_UPDATE_API_TOKEN`과 같은 값이다.
4. 시험 창에서만 `silvertalk-ingest-open.conf`를 `/etc/nginx/snippets/silvertalk-ingest.conf`로 적용한다. `nginx -t`와 reload를 거친 뒤 Lightsail IPv4의 443번 범위를 잠깐 넓힌다. 팀 외부에서 메인 화면과 Admin 접근이 차단되는지 확인한다.
5. **Run workflow**를 실행해 첫 요청 `201`·신규 알림, 동일 요청 `200`·추가 알림 0건을 확인한다. 같은 실행 ID의 관리자 알림과 수신 이메일을 확인한 후 443번 허용 범위를 되돌리고 닫힌 ingress 설정을 복구한다.

12월 4일 16:00에 외부 접근을 닫고 Lightsail 인스턴스를 삭제한다. 고정 IPv4와 시연용 Mail Manager·GitHub 리소스를 정리하고 16:45까지 잔여 리소스를 확인한다.
