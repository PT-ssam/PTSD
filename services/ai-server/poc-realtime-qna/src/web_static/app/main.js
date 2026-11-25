// 진입점: 로그인 확인 → 해시 라우터.
//   #/                       B01·B02 메인
//   #/p/:id                  C01 시작 대기
//   #/p/:id/round/:rid       D01~D08 질의응답
//   #/p/:id/report/:rid      E01 보고서 생성 중 / F01 회차 결과
//   #/p/:id/report/:rid/pdf  회차 보고서(A4 · 인쇄 = PDF 저장, 11.18 시안)
//   #/p/:id/dashboard        G01 대시보드 (#/dashboard 는 최근 제안서로 이동)
//   #/calendar               일정(발표 예정일 + 개인 일정)
//   #/account                계정 정보
//   #/p/:id/summary          누적 보고서 · 발표 준비 현황(A4, 연습 · 실전 모든 회차)
//   #/p/:id/modes            모드 선택(실전·커스텀·연습)
//   #/p/:id/custom           커스텀 모드: 심사위원 페르소나 설정
//   #/p/:id/practice         연습 모드: 부문 선택(음성 연습·개념 퀴즈)
//   #/p/:id/quiz/:section    연습 모드: 개념 타이핑 퀴즈
import { h } from './dom.js';
import { get, IS_MOCK } from './api.js';
import { store, emit, loadProposals, stopPolling } from './state.js';
import { mountShell, unmountShell, setLayoutHandlers, logout, navigate } from './layout.js';
import { closeAllModals, closePopover } from './components/modal.js';
import { renderLogin, renderRegister } from './screens/auth.js';
import { loadPanels, resetPanels } from './screens/judges.js';
import { loadAccount } from './screens/account.js';

let cleanup = null;
const app = document.getElementById('app');

function runCleanup() {
  closePopover();
  closeAllModals();
  if (cleanup) { try { cleanup(); } catch (e) { console.error(e); } }
  cleanup = null;
}

async function openAdd() {
  const { openProposalForm } = await import('./screens/proposal-form.js');
  openProposalForm({});
}

setLayoutHandlers({
  onAdd: openAdd,
  onLogout: async () => {
    await logout();
    store.user = null; store.proposals = []; store.loaded = false;
    resetPanels();
    stopPolling();
    showAuth('login');
  },
});

function showAuth(mode, email) {
  runCleanup();
  unmountShell();
  document.title = mode === 'login' ? '로그인 · PTSD' : '회원가입 · PTSD';
  const done = (user) => {
    store.user = user; store.loaded = false; resetPanels(); loadProposals(); loadPanels(); loadAccount(); route();
    if (mode === 'login') import('./components/welcome.js').then((m) => m.showWelcome()).catch(() => {}); // v5 시안: 오늘의 TIP
  };
  if (mode === 'login') renderLogin(app, { onDone: done, onSwitch: () => showAuth('register'), initialEmail: email });
  else renderRegister(app, { onDone: done, onSwitch: () => showAuth('login') });
}

window.addEventListener('pt:unauthorized', () => {
  if (!store.user) return;
  store.user = null;
  stopPolling();
  showAuth('login');
});

function parse() {
  const raw = location.hash.replace(/^#/, '') || '/';
  const parts = raw.split('?')[0].split('/').filter(Boolean).map(decodeURIComponent);
  if (!parts.length) return { name: 'home' };
  if (parts[0] === 'dashboard') return { name: 'dashboard-pick' };
  if (parts[0] === 'calendar') return { name: 'calendar' };
  if (parts[0] === 'account') return { name: 'account' };
  if (parts[0] === 'p' && parts[1]) {
    if (!parts[2]) return { name: 'start', id: parts[1] };
    if (parts[2] === 'round' && parts[3]) return { name: 'round', id: parts[1], rid: parts[3] };
    if (parts[2] === 'report' && parts[3] && parts[4] === 'pdf') return { name: 'round-pdf', id: parts[1], rid: parts[3] };
    if (parts[2] === 'report' && parts[3]) return { name: 'report', id: parts[1], rid: parts[3] };
    if (parts[2] === 'dashboard') return { name: 'dashboard', id: parts[1] };
    if (parts[2] === 'summary') return { name: 'summary', id: parts[1] };
    if (parts[2] === 'modes') return { name: 'modes', id: parts[1] };
    if (parts[2] === 'custom') return { name: 'custom', id: parts[1] };
    if (parts[2] === 'practice') return { name: 'practice', id: parts[1] };
    if (parts[2] === 'quiz' && parts[3]) return { name: 'quiz', id: parts[1], section: parts[3] };
  }
  return { name: 'home' };
}

let lastDashboard = null;
async function route() {
  if (!store.user) return;
  runCleanup();
  const r = parse();
  try {
    if (r.name === 'home') {
      const main = mountShell({ nav: 'home', side: false }); // 디자인 v2: 홈은 왼쪽 패널 없이
      document.title = 'PTSD · 제안 발표 질의응답 모의심사';
      const { renderHome } = await import('./screens/home.js');
      cleanup = renderHome(main);
    } else if (r.name === 'calendar') {
      const main = mountShell({ nav: 'calendar', side: false }); // 11.16 시안: 일정
      document.title = '일정 · PTSD';
      const { renderCalendar } = await import('./screens/calendar.js');
      cleanup = renderCalendar(main);
    } else if (r.name === 'account') {
      const main = mountShell({ nav: 'account', side: false }); // 11.16 시안: 계정 정보
      document.title = '계정 정보 · PTSD';
      const { renderAccount } = await import('./screens/account.js');
      cleanup = renderAccount(main);
    } else if (r.name === 'summary') {
      store.selectedId = r.id;
      const root = unmountShell(); // A4 누적 보고서: 헤더 없이 종이 한 장(인쇄 = PDF 저장)
      const { renderSummary } = await import('./screens/summary.js');
      cleanup = renderSummary(root, r.id);
    } else if (r.name === 'round-pdf') {
      store.selectedId = r.id;
      const root = unmountShell(); // A4 회차 보고서: 헤더 없이 종이 한 장(인쇄 = PDF 저장)
      const { renderRoundPdf } = await import('./screens/round-pdf.js');
      cleanup = renderRoundPdf(root, r.id, r.rid);
    } else if (r.name === 'start') {
      const main = mountShell({ nav: 'home', selectedId: r.id });
      const { renderStart } = await import('./screens/start.js');
      cleanup = renderStart(main, r.id);
    } else if (r.name === 'round') {
      store.selectedId = r.id;
      const root = unmountShell();
      const { renderRound } = await import('./screens/round.js');
      cleanup = renderRound(root, r.id, r.rid);
    } else if (r.name === 'report') {
      const main = mountShell({ nav: 'home', selectedId: r.id });
      const { renderReport } = await import('./screens/report.js');
      cleanup = renderReport(main, r.id, r.rid);
    } else if (r.name === 'modes' || r.name === 'custom' || r.name === 'practice' || r.name === 'quiz') {
      const main = mountShell({ nav: 'home', selectedId: r.id });
      if (r.name === 'modes') { const { renderModeSelect } = await import('./screens/mode-select.js'); cleanup = renderModeSelect(main, r.id); }
      if (r.name === 'custom') { const { renderCustomPersonas } = await import('./screens/custom-personas.js'); cleanup = renderCustomPersonas(main, r.id); }
      if (r.name === 'practice') { const { renderPractice } = await import('./screens/practice.js'); cleanup = renderPractice(main, r.id); }
      if (r.name === 'quiz') { const { renderQuiz } = await import('./screens/quiz.js'); cleanup = renderQuiz(main, r.id, r.section); }
    } else if (r.name === 'dashboard' || r.name === 'dashboard-pick') {
      let id = r.id;
      if (!id) {
        if (!store.loaded) await loadProposals();
        const withRounds = store.proposals.filter((p) => p.round_count > 0)
          .sort((a, b) => String(b.last_practiced_at || '').localeCompare(String(a.last_practiced_at || '')));
        const pick = store.proposals.find((p) => String(p.id) === String(lastDashboard)) || withRounds[0] || store.proposals[0];
        if (pick) { navigate(`#/p/${encodeURIComponent(pick.id)}/dashboard`); return; }
      }
      lastDashboard = id || null;
      const main = mountShell({ nav: 'dashboard', selectedId: id || null });
      const { renderDashboard } = await import('./screens/dashboard.js');
      cleanup = renderDashboard(main, id || null);
    }
  } catch (e) {
    console.error(e);
    const main = mountShell({ nav: 'home' });
    main.append(h('div', { class: 'errbox' }, h('h2', { text: '화면을 열지 못했습니다' }), h('p', { text: e.message || String(e) }), h('a', { class: 'btn', href: '#/' }, '메인으로')));
  }
}
window.addEventListener('hashchange', route);

async function boot() {
  app.replaceChildren(h('div', { class: 'boot' }, h('i', { class: 'spin' }), '불러오는 중…'));
  try {
    const me = await get('/api/auth/me');
    store.user = me.user || null;
  } catch (e) {
    app.replaceChildren(h('div', { class: 'errbox' }, h('h2', { text: '서버에 연결할 수 없습니다' }), h('p', { text: e.message }), h('button', { class: 'btn pri', type: 'button', onclick: boot }, '다시 시도')));
    return;
  }
  if (!store.user) { showAuth(location.hash.includes('register') ? 'register' : 'login'); return; }
  loadProposals();
  loadPanels();
  loadAccount();
  emit();
  route();
}

if (IS_MOCK) {
  document.documentElement.dataset.mock = '1';
  window.__pt = { store, navigate, route };
}
boot();
