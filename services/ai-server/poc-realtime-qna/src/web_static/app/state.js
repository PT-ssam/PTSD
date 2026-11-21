// 전역 상태: 로그인 사용자, 제안서 목록(분석 중이면 폴링), 보고서 생성 진행률.
import { get } from './api.js';

const listeners = new Set();
export const store = {
  user: null,
  proposals: [],
  loaded: false,
  error: null,
  selectedId: null,
  reporting: {}, // proposal_id → {round_id, progress}
};
export function subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); }
export function emit() { for (const fn of [...listeners]) { try { fn(store); } catch (e) { console.error(e); } } }

let pollTimer = 0;
let inflight = null;
export async function loadProposals() {
  if (inflight) return inflight;
  inflight = (async () => {
    try {
      const body = await get('/api/proposals');
      store.proposals = Array.isArray(body.proposals) ? body.proposals : [];
      store.error = null;
    } catch (e) {
      store.error = e;
    } finally {
      store.loaded = true;
      inflight = null;
      schedulePoll();
      emit();
    }
  })();
  return inflight;
}
function schedulePoll() {
  clearTimeout(pollTimer);
  if (!store.user) return;
  if (store.proposals.some((p) => p.status === 'ANALYZING')) pollTimer = setTimeout(loadProposals, 3000);
}
export function stopPolling() { clearTimeout(pollTimer); }
export const findProposal = (id) => store.proposals.find((p) => String(p.id) === String(id));

export function setReporting(pid, info) {
  if (info) store.reporting[pid] = info; else delete store.reporting[pid];
  emit();
}

// 표시 이름: 서버가 이름을 주지 않으므로 가입 때 입력한 이름을 이 브라우저에만 기억한다.
const NAMES_KEY = 'ptssam_names_v1';
export function rememberName(email, name) {
  try {
    const all = JSON.parse(localStorage.getItem(NAMES_KEY) || '{}');
    all[String(email).toLowerCase()] = name;
    localStorage.setItem(NAMES_KEY, JSON.stringify(all));
  } catch { /* 무시 */ }
}
export function displayName(user) {
  if (!user) return '';
  if (user.name) return user.name;
  try {
    const all = JSON.parse(localStorage.getItem(NAMES_KEY) || '{}');
    if (all[String(user.email).toLowerCase()]) return all[String(user.email).toLowerCase()];
  } catch { /* 무시 */ }
  return String(user.email || '').split('@')[0] || '사용자';
}

// 진행 중 회차(일시정지 후 나가기) 기억 — 이 브라우저 전용 편의 기능
const ACTIVE_KEY = 'ptssam_active_rounds_v1';
export function activeRound(pid) {
  try { return JSON.parse(localStorage.getItem(ACTIVE_KEY) || '{}')[pid] || null; } catch { return null; }
}
export function setActiveRound(pid, info) {
  try {
    const all = JSON.parse(localStorage.getItem(ACTIVE_KEY) || '{}');
    if (info) all[pid] = info; else delete all[pid];
    localStorage.setItem(ACTIVE_KEY, JSON.stringify(all));
  } catch { /* 무시 */ }
}
