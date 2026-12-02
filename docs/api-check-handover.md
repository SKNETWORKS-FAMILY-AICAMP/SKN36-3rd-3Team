# 공공데이터 API 정책 변경 감지 인계 (#53)

## 구현 목적
중앙부처 및 지자체 복지정책의 신규·수정·삭제를 감지하고
Django 관리자 알림으로 전달한다.

## 최초 비교 기준
- 중앙부처: 461건 (목록 기반)
- 지자체: 4,833건 (목록 및 상세정보 기반)
- 전체: 5,294건
- 저장 브랜치: api-check-results
- 최초 커밋: 7cef71c

중앙부처 최초 상세정보 수집은 기준 데이터 보완으로 처리하며,
이후 상세정보 변경부터 변경 감지에 반영한다.

## 실행 방식
- 매일 오전 9시 30분(KST) 실행
- 월 단위 전체 수집을 일일 호출 예산에 맞춰 분할 수행
- 중앙부처 일일 예산: 80회
- 지자체 일일 예산: 800회
- 실제 계정의 API 허용량에 따라 조정 필요
- 수집 진행 상태 및 결과는 별도 브랜치에 저장
- 수집 완료 후 목록 재검증
- Django 수신 성공 후 Snapshot 갱신
- 동일 요청 재전송 시 중복 저장 방지

## GitHub Secrets
- DATA_GO_KR_API_KEY
- CENTRAL_WELFARE_API_KEY
- POLICY_UPDATE_API_TOKEN

## GitHub Variables
- POLICY_UPDATE_API_URL
- POLICY_UPDATE_ENABLED

운영 Django HTTPS 주소와 인증 토큰 설정 후
POLICY_UPDATE_ENABLED를 true로 설정한다.
활성화 전에도 Actions 단위 테스트는 실행 가능하다.

## 검증 결과
- 중앙부처 실제 목록 및 상세 API 조회 성공
- 지자체 실제 목록 및 상세 API 조회 성공
- 수집기 단위 테스트: 11/11 통과
- 실제 정책 기반 비교 테스트: 4/4 통과
- 최초 상세정보 오탐 방지 테스트: 3/3 통과
- Django 테스트: 32/32 통과
- 실제 HTTP 전송 성공
- 동일 요청 재전송 및 중복 방지 성공
- PostgreSQL 점검 기록 2건 저장 확인
- 정책 변경 기록 2건 저장 확인
- 관리자 알림 1건 생성 확인
- GitHub 최초 Snapshot 업로드 성공

## 남은 운영 검증
- GitHub Actions 실제 실행 확인
- 운영 Django HTTPS 연결 확인
- 전체 API 분할 재수집 검증
- 기존 데이터와 신규 API 응답의 정규화 차이 검토
- 수집 실패 및 재시도 운영 검증
- 분할 수집 중 상세정보 변경의 시점 차이 검토

위 검증 완료 전에는 운영 자동화를 활성화하지 않는다.

## 작업 범위
기존 RAG 데이터, Qdrant, Neo4j 및 Django 구현은 수정하지 않았다.
