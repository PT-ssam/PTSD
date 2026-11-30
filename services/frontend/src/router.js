import { createRouter, createWebHistory, createWebHashHistory } from 'vue-router'
import { store, ui, getProposal, sessLabel, restoreSession } from './lib/store'
import { LIVE } from './lib/mode'
import { onExpire } from './lib/api'

const routes = [
  { path: '/splash', name: 'splash', component: () => import('./views/SplashView.vue'), meta: { public: true } },
  // 서비스 소개 (시안): 로그인 전 한 장짜리 소개
  { path: '/intro', name: 'intro', meta: { t: '서비스 소개', public: true }, component: () => import('./views/IntroView.vue') },
  { path: '/login', name: 'login', meta: { t: '로그인', public: true }, component: () => import('./views/LoginView.vue') }, // 로그인 · 회원가입 모두 AuthCard(반으로 나눈 카드)
  // 계정 발급은 회원가입부터 (가입하면 일반 사용자, 권한 변경 · 비밀번호 초기화는 관리자)
  { path: '/signup', name: 'signup', meta: { t: '회원가입', public: true }, component: () => import('./views/SignupView.vue') },
  { path: '/admin/users', name: 'admin-users', meta: { t: '계정 관리', admin: true }, component: () => import('./views/AdminUsersView.vue') },
  { path: '/', name: 'home', meta: { t: '내 제안' }, component: () => import('./views/HomeView.vue') },
  { path: '/calendar', name: 'calendar', meta: { t: '일정' }, component: () => import('./views/CalendarView.vue') },
  { path: '/account', name: 'account', meta: { t: '내 정보' }, component: () => import('./views/AccountView.vue') },
  // 시작 준비는 메인 화면의 모달(심사위원 설정 → 질문 생성 → 시작)로 옮겼습니다. (ReadyView.vue 는 남겨 둠)
  { path: '/proposals/:id/ready', redirect: '/' },
  { path: '/proposals/:id/live/:sessionId', name: 'live-sim', meta: { t: '질의응답' }, component: () => import('./views/SimView.vue') },
  { path: '/proposals/:id/sim', name: 'sim', meta: { t: '질의응답' }, component: () => import('./views/SimView.vue') },
  { path: '/proposals/:id/report', name: 'report', meta: { t: '결과 분석 중' }, component: () => import('./views/ReportGenView.vue') },
  { path: '/sessions/:sessionId/report', name: 'server-report', meta: { t: '회차 보고서' }, component: () => import('./views/ServerReportView.vue') },
  { path: '/proposals/:id/sessions/:no', name: 'result', meta: { t: '결과' }, component: () => import('./views/ResultView.vue') },
  { path: '/proposals/:id/sessions/:no/pdf', name: 'session-pdf', meta: { t: '회차 보고서' }, component: () => import('./views/SessionReportView.vue') },
  { path: '/proposals/:id/summary', name: 'summary', meta: { t: '누적 보고서' }, component: () => import('./views/CumulativeReportView.vue') },
  { path: '/proposals/:id/dashboard', name: 'dashboard', meta: { t: '대시보드' }, component: () => import('./views/DashboardView.vue') },
  { path: '/:pathMatch(.*)*', redirect: '/' },
]

// 한 파일짜리 html(파일로 바로 열기)로 만들 때는 주소에 # 를 쓰는 방식으로 이동합니다.
const router = createRouter({ history: import.meta.env.VITE_SINGLE ? createWebHashHistory() : createWebHistory(), routes })

// 시작(로고) 화면은 이 브라우저에서 서비스를 처음 열 때 딱 한 번만. 새로고침 · 다시 방문 때는 보이지 않음
const SPLASH_KEY = 'ptsd-splash-seen'
const splashSeen = () => { try { return localStorage.getItem(SPLASH_KEY) === '1' } catch { return true } }
const markSplash = () => { try { localStorage.setItem(SPLASH_KEY, '1') } catch { /* 저장 못 하면 다음에도 안 보여 줌 */ } }
let booted = false
router.beforeEach(async (to) => {
  // 앱을 열 때 한 번: 백엔드 연결 모드에서는 로그인 상태를 복원합니다.
  if (!booted) {
    booted = true
    await restoreSession()
    // 처음 방문이고 로그인 전이면 시작 화면부터
    if (to.name !== 'splash' && !store.user && !splashSeen()) {
      markSplash()
      return { name: 'splash', query: { next: to.fullPath } }
    }
  }
  if (!to.meta.public && !store.user) return { name: 'login' }
  // 관리자 계정 관리는 아직 API가 없어 백엔드 연결 모드에서는 막음 (목업 모드에서만 보임)
  if (to.meta.admin && (LIVE || store.user?.role !== 'admin')) return { name: 'home' }
})
// 로그인이 풀리면(리프레시 실패) 로그인 화면으로
onExpire(() => {
  if (!store.user) return
  store.user = null
  ui.notice = '로그인이 만료됐습니다. 다시 로그인해 주세요.'
  router.push({ name: 'login' })
})
// 탭 제목: 화면마다 다르게. 제안 화면은 제안 이름을 앞에 (예: ○○공단 차세대 데이터 플랫폼 · 대시보드 - PTSD)
export function pageTitle(to) {
  let t = to.meta.t
  if (!t) return 'PTSD'
  const p = to.params.id && getProposal(to.params.id)
  if (p) {
    if (to.name === 'result') {
      const s = p.sessions.find((x) => String(x.no) === String(to.params.no))
      if (s) t = `${sessLabel(s)} 결과`
    }
    if (to.name === 'session-pdf') {
      const s = p.sessions.find((x) => String(x.no) === String(to.params.no))
      if (s) t = `${sessLabel(s)} 보고서`
    }
    t = `${p.name} · ${t}`
  }
  return `${t} - PTSD`
}
router.afterEach((to) => { document.title = pageTitle(to) })

export default router
