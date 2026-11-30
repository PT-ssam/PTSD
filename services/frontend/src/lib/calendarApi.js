// 일정 데이터: 연 · 월 단위로 받아 옵니다.
//   서버가 생기면 GET /api/calendar?from=2026-09&to=2027-01 하나로 바꾸면 됩니다.
//   지금 보는 달 앞뒤 2달(예: 2026년 11월 → 2026년 9월 ~ 2027년 1월)을 미리 받아 두어서
//   달을 넘길 때 기다리지 않습니다. 이미 받은 달은 다시 요청하지 않습니다.
import { reactive } from 'vue'
import { store, ymd, catOf } from './store'

const AHEAD = 2
const cache = reactive({}) // 'YYYY-MM' → 일정 목록
const loading = new Set()

export const ymKey = (y, m) => `${y}-${String(m + 1).padStart(2, '0')}`
const addMonth = (y, m, n) => { const d = new Date(y, m + n, 1); return [d.getFullYear(), d.getMonth()] }

// 서버 대신: 그 달에 걸친 발표일 · 일정을 돌려줍니다.
async function request(months) {
  const out = Object.fromEntries(months.map((k) => [k, []]))
  const touch = (start, end, item) => {
    for (const k of months) {
      const [y, m] = k.split('-').map(Number)
      const first = ymd(new Date(y, m - 1, 1))
      const last = ymd(new Date(y, m, 0))
      if (start <= last && end >= first) out[k].push(item)
    }
  }
  for (const p of store.proposals) {
    if (p.date) touch(p.date, p.date, { id: 'pres-' + p.id, kind: 'pres', color: store.presCat.color, pid: p.id, title: `${p.name} 발표`, start: p.date, end: p.date, allDay: true })
  }
  for (const e of store.events) touch(e.start, e.end, { ...e, kind: 'ev', color: catOf(e.cat).color, catName: catOf(e.cat).name })
  return out
}

// 보는 달 기준 앞뒤 AHEAD달 중 아직 없는 달만 한 번에 요청
export async function loadAround(y, m) {
  const want = []
  for (let i = -AHEAD; i <= AHEAD; i++) {
    const k = ymKey(...addMonth(y, m, i))
    if (!(k in cache) && !loading.has(k)) want.push(k)
  }
  if (!want.length) return
  want.forEach((k) => loading.add(k))
  try {
    Object.assign(cache, await request(want))
  } finally {
    want.forEach((k) => loading.delete(k))
  }
}

// 일정을 넣거나 지우면 받아 둔 달을 다시 받습니다.
export async function refresh() {
  const keys = Object.keys(cache)
  if (keys.length) Object.assign(cache, await request(keys))
}

export const monthItems = (k) => cache[k]
export { cache as calendarCache }
