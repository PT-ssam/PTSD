# PTSD 프론트엔드 (Vue 3 + Vite)

제안 발표 질의응답 모의심사 서비스의 화면입니다.
지금은 백엔드 연결 전 시안이라, 데이터는 브라우저(localStorage)에만 저장됩니다. 저장소 코드는 `src/lib/store.js`에 모여 있습니다.

## 실행

```bash
npm install
npm run dev        # http://localhost:5173
npm run build      # dist/ 에 배포용 파일 생성
```

- 데모 계정은 `데모계정.md`를 보세요.
- 데이터를 처음 상태로 되돌리려면 개발자 도구에서 `localStorage.removeItem('ptsd-state-v1')` 후 새로고침합니다.
- `npm run build:single`은 파일 하나로 열어 볼 수 있는 공유용 html을 만듭니다(배포용 아님).

## 화면

| 경로 | 화면 |
| --- | --- |
| `/splash` | 첫 화면 (앱을 열 때 한 번) |
| `/login`, `/signup` | 로그인 · 회원가입 |
| `/` | 홈: 내 제안 목록, 제안 추가 |
| `/calendar` | 일정 |
| `/account` | 계정 정보 · 비밀번호 변경 · 탈퇴 |
| `/admin/users` | 관리자: 계정 관리 |
| `/proposals/:id/sim` | 질의응답 진행 |
| `/proposals/:id/report` | 결과 분석 중 |
| `/proposals/:id/sessions/:no` | 회차 결과 |
| `/proposals/:id/sessions/:no/pdf` | 회차 보고서 |
| `/proposals/:id/dashboard` | 제안 대시보드 |
| `/proposals/:id/summary` | 누적 보고서 |

## 백엔드 연결 계획

develop에 구현된 API부터 순서대로 연결합니다.
1. 인증: 로그인 · 회원가입 · 계정 정보 수정
2. 프로젝트 생성 + 파일 업로드
