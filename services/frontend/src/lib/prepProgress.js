import { reactive, ref } from 'vue'
import { store } from './store.js'
import { livePreparation } from './livePreparation.js'

export const STAGES = {
  doc: { n: 1, t: '자료 분석 중', s: '자료 분석', from: 0, to: 5, hint: '자료를 분석하는 중입니다. (1/3단계) 끝나면 심사위원을 만듭니다.' },
  persona: { n: 2, t: '심사위원 생성 중', s: '위원 생성', from: 5, to: 30, hint: '자료에 맞춰 심사위원을 만드는 중입니다. (2/3단계) 끝나면 질문을 만듭니다.' },
  question: { n: 3, t: '질문 생성 중', s: '질문 생성', from: 30, to: 100, hint: '심사위원별 질문을 만드는 중입니다. (3/3단계) 끝나면 심사를 시작할 수 있습니다.' },
  regen: { n: 0, t: '질문 다시 생성 중', s: '질문 재생성', from: 0, to: 100, hint: '바꾼 심사위원 구성에 맞춰 질문을 다시 만드는 중입니다. 끝나면 알림으로 알려 드립니다.' },
}

function mockPrep(p) {
  if (p.status === 'analyzing') {
    const v = p.progress || 0
    const stage = v < STAGES.doc.to ? 'doc' : v < STAGES.persona.to ? 'persona' : 'question'
    return { stage, overall: v, cap: Math.min(STAGES[stage].to - 1, v + 9) }
  }
  if (p.status === 'ready' && p.prep && p.prep.progress < 100) {
    const v = p.prep.progress
    return { stage: 'regen', overall: v, cap: Math.min(99, v + 9) }
  }
  return null
}

// 회차 결과 분석 진행률: 서버 값이 있으면 그 값, 없으면 처음 본 때부터 천천히 오르는 추정값 (95%에서 멈춤)
const scoreSeen = {}
const scoreClock = ref(Date.now())
let scoreT = 0
export function scoringPct(s) {
  if (!s) return null
  if (s.progress != null) return Math.round(s.progress)
  const k = s.sessionId ?? 'x'
  if (scoreSeen[k] == null) { // 새로고침해도 0%로 돌아가지 않게 처음 본 시각을 저장
    let t = 0
    try { t = Number(sessionStorage.getItem('ptsd-scoring-' + k)) || 0 } catch { /* 저장소 없음 */ }
    if (!t) { t = Date.now(); try { sessionStorage.setItem('ptsd-scoring-' + k, String(t)) } catch { /* 저장 못 해도 됨 */ } }
    scoreSeen[k] = t
  }
  if (!scoreT) scoreT = setInterval(() => { scoreClock.value = Date.now() }, 1000)
  const sec = Math.max(0, (scoreClock.value - scoreSeen[k]) / 1000)
  return Math.min(95, Math.round(95 * (1 - Math.exp(-sec / 50))))
}

// 보여 주는 진행률 (제안 id별). 0.4초마다 실제 값 쪽으로
const shown = reactive({})
let timer = 0
const tracked = new Map() // id → 마지막으로 본 실제 진행
function tick() {
  for (const [id, r] of tracked) {
    if (!store.proposals.some((p) => p.id === id)) { tracked.delete(id); delete shown[id]; continue } // 지워진 제안
    const cur = shown[id] ?? r.overall
    let next
    if (cur < r.overall) next = cur + Math.max(1, (r.overall - cur) * 0.25) // 실제 값이 올라오면 빠르게 따라감
    else next = Math.min(r.cap, cur + (r.stage === 'doc' ? 0.35 : 0.22)) // 기다리는 동안 1씩 천천히 (단계 끝 앞에서 멈춤)
    shown[id] = Math.max(cur, next)
  }
  if (!tracked.size) { clearInterval(timer); timer = 0 }
}

// 화면에 쓰는 값: { stage, label, hint, stagePct, overall }
export function prepView(p) {
  if (p?.live) {
    const progress = livePreparation(p)
    if (!progress) return null
    const s = STAGES[progress.stage]
    const suffix = progress.percent == null ? '' : ` ${progress.percent}%`
    return { stage: progress.stage, n: s.n, label: s.t + suffix, short: s.s + suffix,
      hint: s.hint, stagePct: progress.percent, overall: progress.percent }
  }
  const r = p && mockPrep(p)
  if (!r) { if (p && tracked.has(p.id)) { tracked.delete(p.id); queueMicrotask(() => delete shown[p.id]) } return null }
  const prev = tracked.get(p.id)
  if (prev && (prev.stage === 'regen') !== (r.stage === 'regen')) queueMicrotask(() => delete shown[p.id]) // 다른 흐름으로 바뀌면 처음부터
  tracked.set(p.id, r)
  if (!timer) timer = setInterval(tick, 400)
  const all = Math.floor(Math.max(r.overall, shown[p.id] ?? r.overall))
  const stage = r.stage
  const s = STAGES[stage]
  const stagePct = stage === 'regen' ? all : Math.floor(((all - s.from) / (s.to - s.from)) * 100)
  const pct = Math.max(0, Math.min(99, stagePct))
  return { stage, n: s.n, label: `${s.t} ${pct}%`, short: `${s.s} ${pct}%`, hint: s.hint, stagePct, overall: all } // short: 좁은 버튼(홈 목록)
}
