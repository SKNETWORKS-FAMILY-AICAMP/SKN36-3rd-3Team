# AWS 배포 담당자 인수인계 — SES SMTP 이메일 알림

작성일: 2026-12-02 | 상태: Django Console 및 자동화 이메일 테스트 통과(개발자 보고), SES 실제 수신 미검증

## 1. 현재 구현

`policy_updates/services/notifications.py`는 정책 변경을 검토할 수 있는 활성 Staff에게 DB 알림을 생성한다. 새 알림만 `transaction.on_commit()`으로 이메일 발송을 예약하며, 실제 호출은 commit 이후 동기 실행된다. 이메일 주소가 없거나 권한이 사라진 관리자는 발송 대상에서 제외된다. 사용자 프로필 정보는 이메일에 포함하지 않는다. 같은 변경의 재요청은 새 알림 및 이메일을 생성하지 않는다.

Django 기본 SMTP Email Backend를 사용하면 코드 변경이나 추가 AWS SDK 설치가 필요하지 않다. 개발 환경은 Console Backend를 유지하고 운영 환경에만 SMTP 값을 주입한다.

## 2. SES 준비 순서

1. 배포 리전 확정 및 해당 리전 SES Console 접근. 아래는 서울(ap-northeast-2) 예시다.
2. 발신 이메일 주소 또는 도메인을 SES Verified Identity로 등록하고 검증한다. 도메인 사용 시 DNS/DKIM 설정을 확인한다.
3. Sandbox 상태와 발송 한도를 확인한다. Sandbox에서는 일반 수신자도 검증된 주소/도메인이어야 한다. 소수 관리자 MVP는 수신 주소 인증으로 테스트 가능하며 필요시 production access를 신청한다.
4. 해당 리전 SMTP 인증정보를 생성한다. 일반 AWS Access Key와 다르다. 발송 권한만 부여하고 실제 값은 안전한 Secret 저장소에서 관리한다.
5. Django 컨테이너의 SMTP endpoint로 아웃바운드 TCP 587 및 DNS/TLS 연결을 허용한다. 포트 587 STARTTLS 사용을 기준으로 한다.
6. 운영 환경변수 주입 및 서비스 재시작. 기존 Django 설정 및 DB는 유지한다.

## 3. 환경변수

```dotenv
POLICY_UPDATE_EMAIL_ENABLED=True
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
DEFAULT_FROM_EMAIL=verified-sender@example.com
EMAIL_HOST=email-smtp.ap-northeast-2.amazonaws.com
EMAIL_PORT=587
EMAIL_HOST_USER=YOUR_SES_SMTP_USERNAME
EMAIL_HOST_PASSWORD=YOUR_SES_SMTP_PASSWORD
EMAIL_USE_TLS=True
EMAIL_TIMEOUT=10
```

모든 값은 예시이며 발신 주소는 실제 검증 주소로 교체한다. 서울 외 리전이면 호스트 및 인증정보를 변경한다. 실제 인증정보를 `.env.example`, Git, PR, 터미널 캡처에 넣지 않는다. AWS Secrets Manager 등 배포 방식에 맞는 안전한 주입 방식을 사용한다. TLS/SSL을 동시에 활성화하지 않는다. 현재 Django 설정은 STARTTLS 기준이다.

로컬 `.env.example`은 다음 기본값을 유지한다.

```dotenv
POLICY_UPDATE_EMAIL_ENABLED=False
EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
DEFAULT_FROM_EMAIL=welfare@example.com
EMAIL_HOST=
EMAIL_PORT=587
EMAIL_HOST_USER=
EMAIL_HOST_PASSWORD=
EMAIL_USE_TLS=True
EMAIL_TIMEOUT=10
```

## 4. 배포 관리자 계정 및 검증

[시스템 운영 문서](policy-updates.md)의 Policy Managers 그룹 및 다섯 권한을 운영 DB에 생성한다. 관리자 계정에 실제 수신 가능한 이메일을 등록한다. 테스트는 승인된 팀 주소만 대상으로 한다.

Compose 배포 시 다음 명령으로 비밀값을 출력하지 않고 설정 여부를 확인한다(다른 배포 방식은 해당 컨테이너 실행 명령으로 대체).

```bash
docker compose exec django python manage.py check
docker compose exec django python manage.py shell -c "from django.conf import settings as s; print(s.POLICY_UPDATE_EMAIL_ENABLED, s.EMAIL_BACKEND, s.EMAIL_PORT, s.EMAIL_USE_TLS, bool(s.EMAIL_HOST_USER), bool(s.EMAIL_HOST_PASSWORD))"
```

예상: True, SMTP backend, 587, True, True, True. 이후 테스트 환경에서 직접 SMTP 발송을 확인할 수 있다.

```python
# manage.py shell에서 실행. 실제 수신을 승인한 검증된 관리자 주소 사용.
from django.conf import settings
from django.core.mail import send_mail
send_mail('[TEST] SES connectivity', 'SMTP 연결 확인',
          settings.DEFAULT_FROM_EMAIL, ['verified-recipient@example.com'],
          fail_silently=False)
```

반환 1은 SMTP backend가 발송을 처리했다는 의미이며 받은편지함 도착을 보장하지 않는다. 실제 수신 및 스팸함을 확인한다. 이어 [API 연동 문서](policy-update-ci.md)의 가상 데이터를 테스트 환경에서 고유 실행 ID와 정책 ID로 제출하여 DB 알림과 실제 이메일을 확인한다. 같은 요청 재전송 시 이메일이 추가 발송되지 않아야 한다.

## 5. 오류 대응 및 제한

| 증상 | 확인 |
|---|---|
| 이메일 없음 | 활성화 값, 수신자 이메일 및 권한, 신규 변경 여부 확인 |
| 인증 실패 | SMTP 인증정보 및 리전 일치 확인 |
| 발신/수신 거부 | Verified Identity, Sandbox, 발송 한도 확인 |
| 연결 timeout | DNS, 네트워크 아웃바운드 587, TLS 확인 |
| API 성공인데 메일 없음 | Django 로그의 notification ID 및 SES 상태 확인 |

메일 실패가 발생해도 DB 저장과 Admin 알림은 유지된다. 현 구현은 자동 재시도, 발송 상태 기록, 반송/불만 처리, 비동기 큐가 없다. 동일 API 재전송은 실패한 메일의 재발송 수단이 아니다. 필요하면 별도 운영 기능으로 구현한다. 관리자 수와 변경량이 늘면 동기 SMTP 호출로 API 응답이 지연될 수 있으므로 발송량 제한/요약 알림/큐 도입을 검토한다.

## 6. 완료 체크리스트

- [ ] SES 리전, Verified Identity, Sandbox/production 상태 확인
- [ ] SMTP 인증정보 안전하게 발급 및 주입
- [ ] 아웃바운드 587 및 TLS 연결 확인
- [ ] 운영 관리자 그룹·권한 및 이메일 설정
- [ ] SMTP 직접 테스트 및 실제 수신 확인
- [ ] 정책 변경 API → DB 알림 → 실제 이메일 통합 테스트
- [ ] 재전송 중복 이메일 방지 확인
- [ ] 이메일 실패 로그 및 DB 유지 확인
- [ ] 운영 HTTPS/토큰 보호 및 GitHub Actions 담당자와 접근 경로 합의

## 공식 참고 자료 (2026-12-02 확인)

- [SES SMTP 자격 증명 및 TLS](https://docs.aws.amazon.com/ses/latest/dg/smtp-credentials.html)
- [SES 리전별 endpoint](https://docs.aws.amazon.com/general/latest/gr/ses.html)
- [SES Sandbox 수신 제한](https://docs.aws.amazon.com/ses/latest/APIReference/API_SendEmail.html)
- [SES SMTP 문제 해결](https://docs.aws.amazon.com/ses/latest/dg/troubleshoot-smtp.html)

실제 AWS 계정 설정, 배포 리전 및 수신 성공 여부는 담당자가 확정한다.
