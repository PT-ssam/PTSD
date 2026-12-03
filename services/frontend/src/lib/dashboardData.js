// 누적 대시보드 · 누적 보고서용 서버 session-scores 정규화 및 집계 (순수 함수)
export const METRIC_KEYS = ['accuracy', 'logic', 'persuasiveness', 'attitude']
export const METRIC_LABELS = ['정확성', '논리성', '설득력', '대응태도']

const toNum = (v) => (v == null || v === '' || Number.isNaN(Number(v)) ? null : Number(v))
const round1 = (v) => (v == null ? null : Math.round(v * 10) / 10)

export function formatMetric(v) {
  return v == null ? '-' : round1(v).toFixed(1)
}

export function normalizeMode(mode) {
  return String(mode || '').toUpperCase() === 'REAL' ? 'real' : 'practice'
}

export function normalizeSessionScores(rows) {
  if (!Array.isArray(rows)) return []
  return rows
    .filter((r) => r && r.sessionId != null)
    .map((r) => {
      // 이미 정규화된 행(캐시 · 로더 결과)은 그대로 둠. 다시 돌리면 날짜 · 시간 · 지표가 사라짐(누적 보고서 '기간 NaN')
      if (Array.isArray(r.metrics) && 'at' in r) return r
      const m = r.metrics || {}
      const metrics = METRIC_KEYS.map((k) => toNum(m[k]))
      const valid = metrics.filter((v) => v != null)
      const average = toNum(r.average) ?? (valid.length ? round1(valid.reduce((a, b) => a + b, 0) / valid.length) : null)
      const at = r.completedAt || r.endedAt || r.startedAt || ''
      return {
        sessionId: String(r.sessionId),
        mode: normalizeMode(r.mode),
        roundNumber: Number(r.roundNumber) || 1,
        at,
        dur: Math.max(0, Math.round((Number(r.durationMs) || 0) / 1000)),
        metrics,
        average: round1(average),
        questionCount: toNum(r.questionCount),
        followupCount: toNum(r.followupCount),
        rfpScore: toNum(r.rfpScore),
      }
    })
    .sort((a, b) => {
      const ta = a.at ? Date.parse(a.at) : 0
      const tb = b.at ? Date.parse(b.at) : 0
      if (ta !== tb) return ta - tb
      return a.roundNumber - b.roundNumber
    })
}

export function summarizeBucket(list) {
  const latest = list.at(-1) || null
  const previous = list.length >= 2 ? list.at(-2) : null
  const delta = latest && previous && latest.average != null && previous.average != null
    ? round1(latest.average - previous.average)
    : null
  const metricDeltas = METRIC_KEYS.map((_, i) => (
    latest && previous && latest.metrics[i] != null && previous.metrics[i] != null
      ? round1(latest.metrics[i] - previous.metrics[i])
      : null
  ))
  return {
    list,
    count: list.length,
    latest,
    previous,
    delta,
    metricDeltas,
  }
}

export function summarizeScores(rows) {
  const all = normalizeSessionScores(rows)
  const practice = all.filter((r) => r.mode === 'practice')
  const real = all.filter((r) => r.mode === 'real')
  return {
    all: summarizeBucket(all),
    practice: summarizeBucket(practice),
    real: summarizeBucket(real),
  }
}

// 프로젝트별 SWR 인메모리 캐시 (뒤로가기·재진입 시 즉시 표시 후 백그라운드 갱신)
const scoreCache = new Map()
const overviewCache = new Map()
const turnAudioCache = new Map()
const MAX_AUDIO_CACHE = 20

export function getCachedScores(projectId) {
  return scoreCache.get(String(projectId)) ?? null
}
export function setCachedScores(projectId, rows) {
  scoreCache.set(String(projectId), rows)
}
export function getCachedOverview(cacheKey) {
  return overviewCache.get(String(cacheKey)) ?? null
}
export function setCachedOverview(cacheKey, data) {
  overviewCache.set(String(cacheKey), data)
}
export function getCachedTurnAudio(sessionId, turnId) {
  const key = `${sessionId}:${turnId}`
  if (!turnAudioCache.has(key)) return undefined
  const val = turnAudioCache.get(key)
  turnAudioCache.delete(key)
  turnAudioCache.set(key, val)
  return val
}
export function setCachedTurnAudio(sessionId, turnId, blob) {
  const key = `${sessionId}:${turnId}`
  if (turnAudioCache.has(key)) turnAudioCache.delete(key)
  else if (turnAudioCache.size >= MAX_AUDIO_CACHE) turnAudioCache.delete(turnAudioCache.keys().next().value)
  turnAudioCache.set(key, blob)
}
export function clearScoreCache() {
  scoreCache.clear()
  overviewCache.clear()
  turnAudioCache.clear()
}

// 프로젝트 전환 시 늦게 도착한 이전 응답을 무시하는 요청 세대 로더
export function createScoreLoader(fetcher) {
  let seq = 0
  return {
    async load(projectId) {
      const id = ++seq
      const rows = await fetcher(projectId)
      if (id !== seq) return { stale: true, rows: null }
      const normalized = normalizeSessionScores(rows)
      setCachedScores(projectId, normalized)
      return { stale: false, rows: normalized }
    },
    cancel() { seq++ },
  }
}
