// 제안별 회차 기록(GET /api/proposals/:id/dashboard) 캐시.
// 홈 표(연습·실전 횟수, 최근 점수), 최근 기록, 시작 모달의 모드별 회차 번호, 대시보드 탭이 함께 쓴다.
import { get, enc } from './api.js';
import { INDICATORS } from './dom.js';

const cache = new Map(); // pid → { at, data }

// 서버 모드 'custom'(심사위원 설정 + 전체 질문)·'practice'(일부 위원/부문)는 화면에서 모두 '연습'
export const modeOf = (r) => (r && (r.mode === 'custom' || r.mode === 'practice') ? 'practice' : 'real');
export const MODE = {
  practice: { key: 'practice', label: '연습', long: '연습 모드', icon: 'target' },
  real: { key: 'real', label: '실전', long: '실전 모드', icon: 'flag' },
};

// round_no 순서대로 모드별 회차 번호(no)를 붙인다: 연습 1·2·3…, 실전 1·2…
export function withOrdinals(rounds) {
  const n = { practice: 0, real: 0 };
  return [...(rounds || [])].sort((a, b) => (a.round_no || 0) - (b.round_no || 0))
    .map((r) => { const kind = modeOf(r); n[kind] += 1; return { ...r, kind, no: n[kind] }; });
}

export function counts(rounds) {
  const c = { practice: 0, real: 0 };
  for (const r of rounds || []) c[r.kind || modeOf(r)] += 1;
  return c;
}

export function avg4(ind) {
  if (!ind) return null;
  const vals = INDICATORS.map(([k]) => Number(ind[k])).filter(Number.isFinite);
  if (!vals.length) return null;
  return Math.round((vals.reduce((s, v) => s + v, 0) / vals.length) * 10) / 10;
}

export const reportedOf = (rounds) => (rounds || []).filter((r) => r.status === 'REPORTED' && r.indicators);

export function cached(pid) { return cache.get(String(pid))?.data || null; }

export async function loadRecords(pid, { maxAgeMs = 15000 } = {}) {
  const hit = cache.get(String(pid));
  if (hit && Date.now() - hit.at < maxAgeMs) return hit.data;
  const d = await get(`/api/proposals/${enc(pid)}/dashboard`);
  const data = { ...d, rounds: withOrdinals(d.rounds) };
  cache.set(String(pid), { at: Date.now(), data });
  return data;
}

export function invalidateRecords(pid) { if (pid) cache.delete(String(pid)); else cache.clear(); }
