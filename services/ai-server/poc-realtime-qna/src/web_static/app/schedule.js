// 일정(개인 일정 + 발표 예정일) 클라이언트: /api/schedules. 홈 '다가오는 일정'과 #/calendar가 함께 쓴다.
import { get, post, patch, del, enc } from './api.js';
import { emit } from './state.js';

export const ymd = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
export const WEEK = ['일', '월', '화', '수', '목', '금', '토'];

// v5 시안: 시간은 24시간제 '16:00' (옛 '오후 4:00' 표기는 쓰지 않음)
export function hhmm(t) {
  if (!t) return '';
  const [hh, mm] = String(t).split(':').map(Number);
  return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`;
}
export const ampm = hhmm; // 옛 이름(호환)
const md = (s) => { const d = new Date(`${s}T00:00:00`); return `${d.getMonth() + 1}.${d.getDate()}`; };

// 일정 한 줄 설명: 여러 날이면 기간, 종일이면 '하루 종일', 아니면 '16:00 ~ 17:30'.
// opts.range=false: 기간은 날짜 칸에 따로 쓰고(홈) 시간 · 하루 종일만, opts.sep: 시간 사이 구분('~' 또는 ' ~ ')
export function eventWhen(ev, { range = true, sep = ' ~ ' } = {}) {
  const multi = ev.start_date !== ev.end_date;
  const span = range && multi ? `${md(ev.start_date)} ~ ${md(ev.end_date)}` : '';
  const time = ev.all_day ? (span ? '' : '하루 종일') : [hhmm(ev.start_time), hhmm(ev.end_time)].filter(Boolean).join(sep);
  return [span, time].filter(Boolean).join(' · ');
}
// 홈 날짜 칸: 하루면 '11.24' / '화', 여러 날이면 '11.29~12.1' / '일~화'
export function dayCell(ev) {
  const s = new Date(`${ev.start_date || ev.date}T00:00:00`);
  if (!ev.end_date || ev.end_date === ev.start_date) { const d = new Date(`${ev.date}T00:00:00`); return [md(ev.date), WEEK[d.getDay()]]; }
  const e = new Date(`${ev.end_date}T00:00:00`);
  return [`${md(ev.start_date)}~${md(ev.end_date)}`, `${WEEK[s.getDay()]}~${WEEK[e.getDay()]}`];
}

let upcomingCache = null; // { at, items }
let upcomingInflight = null;
export function cachedUpcoming() { return upcomingCache?.items || null; }
export function invalidateSchedules() { upcomingCache = null; }

export async function loadUpcoming({ maxAgeMs = 30000 } = {}) {
  if (upcomingCache && Date.now() - upcomingCache.at < maxAgeMs) return upcomingCache.items;
  if (upcomingInflight) return upcomingInflight;
  upcomingInflight = (async () => {
    try {
      const body = await get(`/api/schedules/upcoming?today=${ymd(new Date())}&limit=5`);
      upcomingCache = { at: Date.now(), items: Array.isArray(body.items) ? body.items : [] };
      emit();
    } catch { upcomingCache = { at: Date.now(), items: null }; }
    finally { upcomingInflight = null; }
    return upcomingCache?.items || null;
  })();
  return upcomingInflight;
}

export async function listSchedules(start, end) {
  return get(`/api/schedules?start=${enc(start)}&end=${enc(end)}`);
}
export async function createSchedule(body) { const r = await post('/api/schedules', body); invalidateSchedules(); return r; }
export async function updateSchedule(id, body) { const r = await patch(`/api/schedules/${enc(id)}`, body); invalidateSchedules(); return r; }
export async function deleteSchedule(id) { const r = await del(`/api/schedules/${enc(id)}`); invalidateSchedules(); return r; }

// v5 시안: 일정 항목(이름 · 색) 관리
export async function listCategories() { return (await get('/api/schedules/categories')).categories || []; }
export async function createCategory(body) { return post('/api/schedules/categories', body); }
export async function updateCategory(id, body) { return patch(`/api/schedules/categories/${enc(id)}`, body); }
export async function deleteCategory(id) { const r = await del(`/api/schedules/categories/${enc(id)}`); invalidateSchedules(); return r; }
