# PTSD 프론트엔드 (Vue 3 + Vite)

제안 발표 질의응답 모의심사 서비스의 화면입니다.

## 실행

```bash
npm ci
npm run dev        # 백엔드 연결 모드 · http://localhost:5173 (/api → 백엔드)
npm run dev:mock   # 목업 모드 · 백엔드 없이 브라우저 저장소(localStorage)로 화면만 확인
npm run build      # dist/ 에 배포용 파일 생성 (백엔드 연결 모드)
```

- 백엔드 연결 모드는 `/api`를 백엔드로 넘깁니다. 기본은 로컬 백엔드 `http://localhost:8080`이고, 다른 서버를 쓰려면 `.env.example`을 `.env.local`로 복사해 `API_PROXY_TARGET`을 바꿉니다.
- 로컬 백엔드 실행은 `services/backend-api/readme.md`, DB · Redis는 `tools/mock-server`를 봅니다. 로컬 시드 계정으로 로그인할 수 있습니다.
- 목업 모드의 데모 계정은 `데모계정.md`를 보세요. 데이터를 처음 상태로 되돌리려면 개발자 도구에서 `localStorage.removeItem('ptsd-state-v1')` 후 새로고침합니다.
- `npm run build:single`은 파일 하나로 열어 보는 공유용 html을 만듭니다. 항상 목업 모드입니다(배포용 아님).

## 백엔드 연결 상태

| 영역 | 상태 |
| --- | --- |
| 로그인 · 가입 · 로그인 복원 · 로그아웃 · 이름 · 비밀번호 변경 · 탈퇴 | 연결 (`src/lib/api.js`) |
| 프로젝트 · 파일, 연습 세션, 결과 · 대시보드 | 아직 목업 데이터 |
| 관리자 계정 관리, 소속(부서 · 직책) 수정 | API 없음: 백엔드 연결 모드에서 숨김 · 읽기 전용 |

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
