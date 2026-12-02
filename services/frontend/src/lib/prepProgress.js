// 심사 준비 진행: 자료 분석 → 심사위원 생성 → 질문 생성 (3단계)
//   · 전체 진행률은 단계마다 구간을 나눠 씀: 자료 분석 0~60 · 심사위원 60~80 · 질문 80~100
//   · 서버 진행률은 띄엄띄엄 오거나(파일 단위) 아예 없어서, 화면에는 1씩 천천히 오르는 '보여 주는 진행률'을 씀.
//     실제 값보다 앞서 나가지 않도록 단계 끝(구간 끝 - 1)에서 멈추고, 실제 값이 올라오면 빠르게 따라감
//   · 심사위원 구성을 바꿔 질문을 다시 만드는 것은 '질문 다시 생성 중' (처음 준비와 구분)
import { reactive, ref } from 'vue'
import { store } from './store.js'
import { documentProgress } from './projectProgress.js'

export const STAGES = {
  doc: { n: 1, t: '자료 분석 중', s: '자료 분석', from: 0, to: 60, hint: '자료를 분석하는 중입니다. (1/3단계) 끝나면 심사위원을 만듭니다.' },
  persona: { n: 2, t: '심사위원 생성 중', s: '위원 생성', from: 60, to: 80, hint: '자료에 맞춰 심사위원을 만드는 중입니다. (2/3단계) 끝나면 질문을 만듭니다.' },
  question: { n: 3, t: '질문 생성 중', s: '질문 생성', from: 80, to: 100, hint: '심사위원별 질문을 만드는 중입니다. (3/3단계) 끝나면 심사를 시작할 수 있습니다.' },
  regen: { n: 0, t: '질문 다시 생성 중', s: '질문 재생성', from: 0, to: 100, hint: '바꾼 심사위원 구성에 맞춰 질문을 다시 만드는 중입니다. 끝나면 알림으로 알려 드립니다.' },
}

// 이 브라우저에서 심사위원 구성을 바꿔 저장한 제안 (백엔드 연결 모드: 서버가 '다시 생성'인지 알려 주지 않아서)
const REGEN_KEY = 'ptsd-regen'
const readRegen = () => { try { return JSON.parse(localStorage.getItem(REGEN_KEY) || '{}') } catch { return {} } }
export function markRegen(id) {
  const m = readRegen(); m[id] = Date.now()
  try { localStorage.setItem(REGEN_KEY, JSON.stringify(m)) } catch { /* 저장 못 해도 됨 */ }
}
const isRegen = (id) => Date.now() - (readRegen()[id] || 0) < 6 * 3600 * 1000

// 실제 진행: { stage, overall(0~100 실제 값), cap(보여 주는 값이 올라갈 수 있는 끝) } · 준비 중이 아니면 null
export function realPrep(p) {
  if (!p) return null
  if (!p.live) {
    if (p.status === 'analyzing') {
      const v = p.progress || 0
      const stage = v < 60 ? 'doc' : v < 80 ? 'persona' : 'question'
      return { stage, overall: v, cap: Math.min(STAGES[stage].to - 1, v + 9) }
    }
    if (p.status === 'ready' && p.prep && p.prep.progress < 100) {
      const v = p.prep.progress
      return { stage: 'regen', overall: v, cap: Math.min(99, v + 9) }
    }
    return null
  }
  if (p.server === 'PROCESSING' || p.status === 'analyzing') {
    const { percent, complete } = documentProgress(p)
    if (!complete) {
      const v = Math.round((percent ?? 0) * 0.6)
      return { stage: 'doc', overall: v, cap: Math.min(59, v + 25) }
    }
    // 자료 분석은 끝났고 심사위원 · 질문을 만드는 중 (서버가 단계 진행률을 주지 않음: 보여 주는 값만 오름)
    return { stage: 'persona', overall: 60, cap: 98, after: true }
  }
  // 이 화면에서 심사위원을 바꿔 저장함 → 상태 확인이 끝날 때까지 '질문 다시 생성 중' (서버 진행률 없음)
  if (p.prep && p.prep.progress < 100) return { stage: 'regen', overall: 0, cap: 95 }
  if (p.server === 'READY' && p.personaQuestionsGenerating) {
    if (isRegen(p.id)) return { stage: 'regen', overall: 0, cap: 95 }
    return { stage: 'question', overall: 80, cap: 98 }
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
  const r = realPrep(p)
  if (!r) { if (p && tracked.has(p.id)) { tracked.delete(p.id); queueMicrotask(() => delete shown[p.id]) } return null }
  const prev = tracked.get(p.id)
  if (prev && (prev.stage === 'regen') !== (r.stage === 'regen')) queueMicrotask(() => delete shown[p.id]) // 다른 흐름으로 바뀌면 처음부터
  tracked.set(p.id, r)
  if (!timer) timer = setInterval(tick, 400)
  const all = Math.floor(Math.max(r.overall, shown[p.id] ?? r.overall))
  // 백엔드: 자료 분석 뒤에는 보여 주는 값이 80을 넘으면 '질문 생성 중'으로
  const stage = r.after ? (all < 80 ? 'persona' : 'question') : r.stage
  const s = STAGES[stage]
  const stagePct = stage === 'regen' ? all : Math.floor(((all - s.from) / (s.to - s.from)) * 100)
  const pct = Math.max(0, Math.min(99, stagePct))
  return { stage, n: s.n, label: `${s.t} ${pct}%`, short: `${s.s} ${pct}%`, hint: s.hint, stagePct, overall: all } // short: 좁은 버튼(홈 목록)
}
