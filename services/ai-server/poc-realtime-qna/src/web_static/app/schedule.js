// 일정(개인 일정 + 발표 예정일) 클라이언트: /api/schedules. 홈 '다가오는 일정'과 #/calendar가 함께 쓴다.
import { get, post, patch, del, enc } from './api.js';
import { emit } from './state.js';

export const ymd = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
export const WEEK = ['일', '월', '화', '수', '목', '금', '토'];

// '14:30' → '오후 2:30' (시안 표기)
export function ampm(t) {
  if (!t) return '';
  const [hh, mm] = String(t).split(':').map(Number);
  return `${hh < 12 ? '오전' : '오후'} ${hh % 12 || 12}:${String(mm).padStart(2, '0')}`;
}
const md = (s) => { const d = new Date(`${s}T00:00:00`); return `${d.getMonth() + 1}.${d.getDate()}`; };

// 일정 한 줄 설명: 여러 날이면 기간, 종일이면 '하루 종일', 아니면 시간
export function eventWhen(ev) {
  const range = ev.start_date !== ev.end_date ? `${md(ev.start_date)} ~ ${md(ev.end_date)}` : '';
  const time = ev.all_day ? (range ? '' : '하루 종일') : [ampm(ev.start_time), ampm(ev.end_time)].filter(Boolean).join(' ~ ');
  return [range, time].filter(Boolean).join(' · ');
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
