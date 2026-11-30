// 공통 레이아웃: 헤더(홈·대시보드·사용자 메뉴 A03) + 왼쪽 패널(내 제안서 목록·검색·추가).
import { h, dday, ddayHot, fmtMD } from './dom.js';
import { icon } from './components/icons.js';
import { popover, openModal, modalHeader, toast, confirmModal } from './components/modal.js';
import { store, subscribe, displayName, activeRound } from './state.js';
import { post } from './api.js';
import { logoMark } from './components/avatar.js';
import { cached as cachedRecords, counts as modeCounts } from './records.js';

// 디자인 v2: 라이트/다크 테마(헤더 달·해 버튼). 이 브라우저에만 기억한다.
const THEME_KEY = 'ptsd_theme';
export function currentTheme() { return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'; }
export function applyTheme(t) {
  document.documentElement.dataset.theme = t === 'dark' ? 'dark' : 'light';
  try { localStorage.setItem(THEME_KEY, t); } catch { /* 저장소 없음 */ }
}
try { document.documentElement.dataset.theme = localStorage.getItem(THEME_KEY) === 'dark' ? 'dark' : 'light'; } catch { /* 기본 라이트 */ }
// 내 제안 패널 접힘(넓은 화면에서만 의미 있음)
const SIDE_KEY = 'ptsd_side_collapsed';
let sideCollapsed = false;
try { sideCollapsed = localStorage.getItem(SIDE_KEY) === '1'; } catch { /* 무시 */ }

let shell = null; // {root, header, side, list, main, search, nav}
let unsub = null;
const handlers = { onAdd: () => {}, onLogout: () => {} };
export function setLayoutHandlers(h2) { Object.assign(handlers, h2); }

export function navigate(hash) { if (location.hash !== hash) location.hash = hash; else window.dispatchEvent(new HashChangeEvent('hashchange')); }

function proposalSub(p, selected) {
  const rep = store.reporting[p.id];
  if (rep) return [`보고서 생성 중 · ${Math.round(rep.progress || 0)}%`, 'pr'];
  if (p.status === 'ANALYZING') return [`자료 분석 중 · ${Math.round(Number(p.progress) || 0)}%`, 'pr'];
  if (p.status === 'FAILED') return ['분석 실패 · 다시 분석 필요', 'er'];
  // v5 시안: 이어서 할 회차가 있으면 '연습 5회차 진행 중 · 질문 1에서 멈춤'
  const run = p.status === 'READY' ? activeRound(p.id) : null;
  if (run) {
    const rec0 = cachedRecords(p.id);
    const kind = run.kind || 'practice';
    const nth = rec0 ? modeCounts(rec0.rounds)[kind] + (rec0.rounds.some((r) => String(r.round_id) === String(run.round_id)) ? 0 : 1) : null;
    return [`${kind === 'real' ? '실전' : '연습'} ${nth ? `${nth}회차 ` : ''}진행 중${run.question_no ? ` · 질문 ${run.question_no}에서 멈춤` : ''}`, 'pr'];
  }
  if (!p.round_count) return ['기록 없음', ''];
  const last = fmtMD(p.last_practiced_at);
  // 11.16 시안: 연습·실전 횟수를 나눠 보여 준다(기록을 불러온 제안만)
  const rec = cachedRecords(p.id);
  const c = rec ? modeCounts(rec.rounds) : null;
  const parts = c ? [c.practice ? `연습 ${c.practice}회` : null, c.real ? `실전 ${c.real}회` : null].filter(Boolean) : [`${p.round_count}회`];
  return [`${parts.join(' · ')}${last ? ` · 최근 ${last}` : ''}`, ''];
}

export function proposalTarget(p) {
  const rep = store.reporting[p.id];
  if (rep) return `#/p/${encodeURIComponent(p.id)}/report/${encodeURIComponent(rep.round_id)}`;
  return `#/p/${encodeURIComponent(p.id)}`;
}

function renderList() {
  if (!shell) return;
  const term = shell.search.value.trim().toLowerCase();
  const items = store.proposals.filter((p) => !term || String(p.title || '').toLowerCase().includes(term));
  shell.count.textContent = store.proposals.length ? `${store.proposals.length}개` : '';
  const children = [];
  if (!store.loaded) children.push(h('p', { class: 'mut', style: 'font-size:13px;padding:10px 2px' }, '불러오는 중…'));
  else if (store.error && !store.proposals.length) children.push(h('p', { class: 'mut', style: 'font-size:13px;padding:10px 2px' }, '목록을 불러오지 못했습니다.'));
  else if (!store.proposals.length) children.push(h('p', { class: 'mut', style: 'font-size:13px;padding:10px 2px' }, '아직 제안서가 없습니다.'));
  else if (!items.length) children.push(h('p', { class: 'mut', style: 'font-size:13px;padding:10px 2px' }, '검색 결과가 없습니다.'));
  for (const p of items) {
    const selected = String(p.id) === String(store.selectedId);
    const [sub, cls] = proposalSub(p, selected);
    const dd = dday(p.d_day);
    children.push(h('button', {
      type: 'button', class: `pi${selected ? ' on' : ''}`, 'aria-current': selected ? 'page' : null,
      onclick: () => {
        closeSide();
        if (p.status === 'ANALYZING' && !store.reporting[p.id]) { toast('자료 분석이 끝나면 시작할 수 있습니다. 끝나면 카드에 시작 버튼이 생깁니다.'); return; }
        navigate(proposalTarget(p));
      },
    },
    h('div', { class: 'pit' }, h('b', { text: p.title || '(이름 없음)' }), dd ? h('span', { class: `dd${ddayHot(p.d_day) ? ' hot' : ''}`, text: dd }) : null),
    h('small', { class: cls, text: sub })));
  }
  shell.list.replaceChildren(...children);
}

function renderUser() {
  if (!shell) return;
  const name = displayName(store.user);
  shell.uchip.replaceChildren(...[h('span', { class: 'av' }, icon('user', 16, 2)), h('span', { class: 'unm', text: name }),
    store.user?.role === 'ADMIN' ? h('em', { class: 'admb', text: '관리자' }) : null, icon('down', 14)].filter(Boolean));
}

function renderTheme() {
  if (!shell) return;
  const dark = currentTheme() === 'dark';
  shell.thm.replaceChildren(icon(dark ? 'sun' : 'moon', 15));
  shell.thm.title = dark ? '라이트 모드로' : '다크 모드로';
  shell.thm.setAttribute('aria-label', shell.thm.title);
}

function setSideCollapsed(v) {
  sideCollapsed = !!v;
  try { localStorage.setItem(SIDE_KEY, sideCollapsed ? '1' : '0'); } catch { /* 무시 */ }
  shell?.root.classList.toggle('side-collapsed', sideCollapsed);
}

function openUserMenu() {
  const name = displayName(store.user);
  const items = [
    h('div', { class: 'umh' }, h('span', { class: 'av' }, icon('user', 16, 2)), h('div', null, h('b', { text: name }), h('small', { text: store.user?.email || '' }))),
    h('button', { type: 'button', class: 'umi', role: 'menuitem', onclick: () => { pop.close(); navigate('#/account'); } }, icon('user'), '계정 정보'),
  ];
  if (store.user?.role === 'ADMIN') items.push(h('a', { class: 'umi', role: 'menuitem', href: '/admin' }, icon('shield'), '관리자'));
  items.push(
    h('button', { type: 'button', class: 'umi', role: 'menuitem', onclick: () => { pop.close(); handlers.onLogout(); } }, icon('logout'), '로그아웃'),
    h('button', { type: 'button', class: 'umi r', role: 'menuitem', onclick: () => { pop.close(); withdraw(); } }, icon('trash'), '회원 탈퇴'),
  );
  const menu = h('div', { class: 'umenu', role: 'menu', 'aria-label': '사용자 메뉴' }, ...items);
  const pop = popover(shell.uchip, menu, shell.root);
}

async function withdraw() {
  // 탈퇴 API가 아직 없어 관리자 요청으로 안내한다(계정 정보 화면과 같은 안내).
  const { withdrawInfo } = await import('./screens/account.js');
  await withdrawInfo();
}

export function closeSide() { shell?.root.classList.remove('side-open'); }

// side: false 이면 왼쪽 '내 제안' 패널 없이 본문을 넓게 쓴다(디자인 v2 홈).
export function mountShell({ nav = 'home', selectedId = null, side: withSide = true } = {}) {
  const app = document.getElementById('app');
  store.selectedId = selectedId;
  if (!shell || !document.contains(shell.root.querySelector('.hdr'))) {
    const search = h('input', { type: 'search', placeholder: '제안 검색', 'aria-label': '제안 검색' });
    const count = h('span', { class: 'cnt' });
    const list = h('div', { class: 'pl', role: 'list' });
    const uchip = h('button', { type: 'button', class: 'uchip', 'aria-haspopup': 'menu', 'aria-expanded': 'false', 'aria-label': '사용자 메뉴', onclick: () => openUserMenu() });
    const navHome = h('a', { href: '#/', class: '' }, icon('home'), '홈');
    const navDash = h('a', { href: '#/dashboard', class: '' }, icon('chart'), '대시보드');
    const navCal = h('a', { href: '#/calendar', class: '' }, icon('cal'), '일정');
    const thm = h('button', { type: 'button', class: 'thm', onclick: () => { applyTheme(currentTheme() === 'dark' ? 'light' : 'dark'); renderTheme(); } });
    const header = h('header', { class: 'hdr' },
      h('button', { type: 'button', class: 'menu-tg', 'aria-label': '내 제안 목록 열기', onclick: () => app.classList.toggle('side-open') }, icon('menu', 20)),
      h('a', { class: 'brand', href: '#/', 'aria-label': 'PTSD 홈' }, logoMark(32), h('span', { class: 'hbrand', text: 'PTSD' })),
      h('nav', { class: 'hnav', 'aria-label': '주 메뉴' }, navHome, navDash, navCal),
      h('div', { class: 'hr' }, thm, uchip));
    const side = h('aside', { class: 'side', 'aria-label': '내 제안' },
      h('div', { class: 'sh' }, h('b', { text: '내 제안' }), count,
        h('button', { type: 'button', class: 'clp', title: '내 제안 접기', 'aria-label': '내 제안 접기', onclick: () => setSideCollapsed(true) }, icon('pclose', 17))),
      h('div', { class: 'fld ph' }, icon('search'), search),
      list,
      h('button', { type: 'button', class: 'btn pri full lg', onclick: () => { closeSide(); handlers.onAdd(); } }, icon('plus', 16), '제안 추가'));
    // 접힌 상태의 얇은 레일: 펼치기 · 제안 추가
    const rail = h('div', { class: 'rail', 'aria-label': '내 제안(접힘)' },
      h('button', { type: 'button', class: 'clp', title: '내 제안 펼치기', 'aria-label': '내 제안 펼치기', onclick: () => setSideCollapsed(false) }, icon('popen', 18)),
      h('button', { type: 'button', class: 'rpl', title: '제안 추가', 'aria-label': '제안 추가', onclick: () => handlers.onAdd() }, icon('plus', 16)));
    const main = h('main', { class: 'main', id: 'main', tabindex: '-1' });
    const body = h('div', { class: 'body' }, rail, side, main, h('div', { class: 'toasts' }));
    body.addEventListener('click', (e) => { if (e.target === body) closeSide(); });
    search.addEventListener('input', renderList);
    app.classList.add('with-side');
    app.replaceChildren(header, body);
    shell = { root: app, header, side, list, main, search, count, uchip, navHome, navDash, navCal, thm };
    unsub && unsub();
    unsub = subscribe(() => { renderList(); renderUser(); });
    renderUser();
    renderTheme();
  }
  app.classList.toggle('no-side', !withSide);
  app.classList.toggle('side-collapsed', sideCollapsed);
  shell.navHome.className = nav === 'home' ? 'on' : '';
  shell.navDash.className = nav === 'dashboard' ? 'on' : '';
  shell.navHome.setAttribute('aria-current', nav === 'home' ? 'page' : 'false');
  shell.navDash.setAttribute('aria-current', nav === 'dashboard' ? 'page' : 'false');
  shell.navCal.className = nav === 'calendar' ? 'on' : '';
  shell.navCal.setAttribute('aria-current', nav === 'calendar' ? 'page' : 'false');
  closeSide();
  renderList();
  shell.main.replaceChildren();
  shell.main.scrollTop = 0;
  return shell.main;
}

export function unmountShell() {
  unsub && unsub();
  unsub = null;
  shell = null;
  const app = document.getElementById('app');
  app.classList.remove('with-side', 'side-open', 'no-side', 'side-collapsed');
  return app;
}

export async function logout() {
  try { await post('/api/auth/logout', {}); } catch { /* 이미 로그아웃 */ }
}
