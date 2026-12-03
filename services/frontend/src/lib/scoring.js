// 채점 규칙
// - 심사위원 5명이 지표 4개를 각각 1~10점 정수로 채점합니다.
// - 지표마다 최고점과 최저점을 하나씩 빼고 가운데 3명의 평균을 정수로 반올림합니다.
// - 총점, 환산 점수, 수주 예측은 만들지 않습니다.
import { TEMPLATES, METRICS } from './templates.js'
import { defaultPanel, intensity, affinityOf, askerIndex } from './panel.js'

export const MAX = 10
export const LOW = 7 // 이 점수 미만이면 약점으로 표시 (12/2: 6 → 7. 10점 만점에 과반을 조금 넘는 선)

// 위원 점수 단순 평균 (빼는 점수 없음)
export const plainAvg = (scores) => ({ value: Math.round(scores.reduce((a, b) => a + b, 0) / scores.length), hi: -1, lo: -1 })

// 점수가 없는 칸(null) = '해당 없음'(N/A). 평가표: 정확성은 답변에 사실 주장이 전혀 없을 때만 N/A
export const nn = (xs) => xs.filter((v) => v != null)
// 점수 표시: 늘 소수 한 자리 (3 → '3.0'), 없으면 '-'
// 질문 하나의 지표 점수: 서버가 정수로 주므로 '8'처럼 .0 없이 (소수면 한 자리). 평균 · 합계는 f1(.0 붙임)
export const qs = (v) => { if (v == null || v === '' || Number.isNaN(Number(v))) return '-'; const r = Math.round(Number(v) * 10) / 10; return Number.isInteger(r) ? String(r) : r.toFixed(1) }
export const f1 = (v) => (v == null || v === '' || Number.isNaN(Number(v)) ? '-' : (Math.round(Number(v) * 10) / 10).toFixed(1))
// 변화량: +1.0 / -0.5. 변화 없으면 '-' (0.0 오름 · ±0.0 처럼 쓰지 않음)
export const signed1 = (x) => { const v = Math.round(x * 10) / 10; return v === 0 ? '-' : (v > 0 ? '+' : '') + v.toFixed(1) }
export const meanOf = (xs) => { const v = nn(xs); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null }
export const minScore = (xs) => Math.min(...nn(xs))
export const minIdx = (xs) => xs.indexOf(minScore(xs))
const avg = (xs) => { const m = meanOf(xs); return m == null ? null : Math.round(m) }

function rng(seed) {
  let h = 1779033703
  for (const c of seed) h = Math.imul(h ^ c.charCodeAt(0), 3432918353), (h = (h << 13) | (h >>> 19))
  return () => {
    h = Math.imul(h ^ (h >>> 16), 2246822507)
    h = Math.imul(h ^ (h >>> 13), 3266489909)
    return ((h ^= h >>> 16) >>> 0) / 4294967296
  }
}

const cache = new Map()
const SLOPE = [0.34, 0.26, 0.38, 0.2] // 지표별 회차당 오르는 정도(정확성 · 논리성 · 설득력 · 대응태도)

// 회차 결과. 실제 서비스에서는 서버가 내려 주는 값입니다.
// 우호도는 질문의 세기를 바꿉니다. 공격적인 위원의 질문은 답하기 어려워 점수가 조금 낮게, 우호적인 위원의 질문은 조금 높게 나옵니다.
// 채점 기준(4개 지표, 10점) 자체는 그대로라서 회차끼리 비교할 수 있고, 대신 회차마다 '질문 강도'를 함께 보여 줍니다.


export function sessionResult(p, no) {
  const sess = p.sessions.find((x) => x.no === no)
  const tpl = TEMPLATES[p.template]
  const setup = sess?.setup || { cats: [], panel: defaultPanel(tpl) }
  const key = `${p.id}:${no}:${p.template}:${JSON.stringify(setup)}`
  if (cache.has(key)) return cache.get(key)
  // 같은 구성의 표시명만 바뀌어도 모의 점수 난수가 달라지지 않게 한다.
  const seedPanel = setup.panel.map(({ affinityCode, stance, ...seat }) => ({
    ...seat, affinityLevel: affinityOf({ affinityCode, stance }).level,
  }))
  const r = rng(`${p.id}:${no}:${p.template}:${JSON.stringify({ cats: setup.cats, panel: seedPanel, skip: setup.skip })}`)
  // 연습할수록 오름: 첫 회차는 기본보다 2점 낮게 시작해 회차마다 지표별로 조금씩 오름(최대 +2).
  //   지표마다 오르는 빠르기가 달라 선이 서로 겹치지 않게
  const trend = METRICS.map((_, m) => Math.min(2, Math.floor(-2 + (no - 1) * SLOPE[m])))
  // 대부분은 ±1 안에서 비슷하게 주고, 가끔 한 명이 크게 벗어납니다.
  const noise = () => (r() < 0.15 ? (r() < 0.5 ? -1 : 1) * (2 + Math.floor(r() * 2)) : Math.floor(r() * 3) - 1)
  const judgeKeys = setup.panel.map((j) => j.key)
  // 질문을 한 자리의 우호도 (그 분야 위원이 없으면 중립)
  const scoreShift = (key) => 1 - affinityOf(setup.panel.find(seat => seat.key === key)).level
  const inCats = tpl.questions.map((q, qi) => ({ q, qi })).filter(({ q }) => !setup.cats.length || setup.cats.includes(q.judge))
  // 사용자가 '별로예요'로 평가해 뺀 질문 (회차 시작 때 기록). 다 빠지면 빼지 않음
  const kept = inCats.filter(({ q }) => !(setup.skip || []).includes(q.title))
  const asked = kept.length ? kept : inCats
  const questions = asked.map(({ q, qi }) => {
    const base = tpl.items.find((i) => i.name === q.item).base
    // judges[j][m]: 심사위원 j가 지표 m에 준 점수
    const judges = judgeKeys.map(() =>
      base.map((b, m) => Math.max(1, Math.min(MAX, b + trend[m] + noise() - (q.focus ? 1 : 0) + scoreShift(q.judge)))),
    )
    // 점수 집계: 연습 · 실전 모두 위원 점수의 단순 평균 (최고 · 최저를 빼지 않음, 2026-12-03 확정)
    const per = METRICS.map((_, m) => plainAvg(judges.map((js) => js[m])))
    if (q.noFact) per[0] = { value: null, hi: -1, lo: -1 } // 사실 주장이 없는 답변: 정확성 N/A
    // 끼어들기는 이번 회차에 앉은 위원만 할 수 있음 (연습에서 고른 분야 밖 위원은 끼어들지 않음)
    const intr = q.intr && (!setup.cats.length || setup.cats.includes(q.intr.judge)) ? q.intr : undefined
    return { ...q, intr, no: qi + 1, asker: askerIndex(setup.panel, q.judge), judges, scores: per.map((x) => x.value), drop: per.map((x) => [x.hi, x.lo]) }
  })
  const metrics = METRICS.map((_, m) => avg(questions.map((q) => q.scores[m])))
  const items = tpl.items.map((it) => {
    const qs = questions.filter((q) => q.item === it.name)
    return { ...it, count: qs.length, scores: qs.length ? METRICS.map((_, m) => avg(qs.map((q) => q.scores[m]))) : null }
  })
  const ordered = [...questions].sort((a, b) => sum(a.scores) - sum(b.scores) || a.no - b.no)
  const res = {
    metrics, items, questions, ordered, setup, intensity: intensity(setup.panel),
    counts: { q: questions.length, tail: questions.filter((q) => q.tail).length, intr: questions.filter((q) => q.intr).length },
    judgeKeys,
  }
  cache.set(key, res)
  return res
}

const sum = (xs) => nn(xs).reduce((a, b) => a + b, 0) / Math.max(1, nn(xs).length) // 질문끼리 비교용(빈 칸 빼고 평균)

export function weakest(res) {
  let best = null
  for (const it of res.items) {
    if (!it.scores) continue
    it.scores.forEach((v, m) => {
      if (v != null && (!best || v < best.v)) best = { item: it.name, m, v }
    })
  }
  return best
}

// 받침에 따라 이/가
export function iga(word) {
  const c = word.charCodeAt(word.length - 1)
  if (c < 0xac00 || c > 0xd7a3) return word + '이'
  return word + ((c - 0xac00) % 28 ? '이' : '가')
}

export function heat(v) {
  if (v == null) return 'na'
  return v < 5 ? 'h1' : v < 6 ? 'h2' : v < 7 ? 'h3' : 'h4'
}

// RFP 환산 점수(100점): 평가 항목마다 (지표 4개 평균 / 10) × 배점을 더한 값.
// 실제 심사처럼 배점이 큰 항목이 점수에 더 크게 반영됩니다. 이번 회차에 질문이 없던 항목은 빼고 100점으로 다시 맞춥니다.
export function rfpScore(res) {
  const xs = res.items.filter((i) => i.scores)
  const total = xs.reduce((a, i) => a + i.pts, 0)
  if (!total) return null
  const got = xs.reduce((a, i) => a + (i.pts * meanOf(i.scores)) / 10, 0)
  return Math.round((got / total) * 1000) / 10
}

// 점수 = 지표 4개(정확성 · 논리성 · 설득력 · 대응태도) 평균, 10점 만점 (2026-11-19: 100점 환산 · 85점 기준은 쓰지 않기로)
export function avgScore(res) {
  return Math.round(meanOf(res.metrics) * 10) / 10
}
