const stages = new Map([
  ['FILE_ANALYSIS', 'doc'],
  ['PERSONA_GENERATION', 'persona'],
  ['QUESTION_GENERATION', 'question'],
  ['QUESTION_REGENERATION', 'regen'],
])

export function pendingPercent(value) {
  return Number.isInteger(value) ? Math.max(0, Math.min(99, value)) : null
}

// A Redis miss can return an earlier phase or an unknown percent for the same job.
export function confirmedProgress(previous, next) {
  if (!next?.trackingKey || next.trackingKey !== previous?.trackingKey || next.stage === 'READY') return next ?? null
  if (previous.percent != null && (next.percent == null || next.percent < previous.percent)) return previous
  if (next.percent == null && previous.stage !== next.stage) return previous
  return next
}

const storageKey = 'ptsd:preparation-high-water:v1'
const ttl = 24 * 60 * 60 * 1000
const limit = 128

export function clearPreparationHistory() {
  try { globalThis.sessionStorage?.removeItem(storageKey) } catch { /* storage may be disabled */ }
}

export function rememberProgress(userId, projectId, previous, next) {
  const live = confirmedProgress(previous, next)
  if (userId == null || projectId == null || !next?.trackingKey || !stages.has(next.stage)) return live
  const identity = [String(userId), String(projectId), next.trackingKey]
  // Initial attempts use recalibrated percentages. Custom attempts keep their original scale.
  if (next.stage !== 'QUESTION_REGENERATION') identity.push('weights-v2')
  const key = JSON.stringify(identity)
  if (key.length > 512) return live
  let result = live
  try {
    const storage = globalThis.sessionStorage
    if (!storage) return live
    const now = Date.now()
    const stored = JSON.parse(storage.getItem(storageKey) || '[]')
    const entries = Array.isArray(stored) ? stored.filter(e => e?.expires > now && e.expires <= now + ttl &&
      stages.has(e.stage) && Number.isInteger(e.percent) && e.percent >= 0 && e.percent < 100).slice(-limit) : []
    const entry = entries.find(e => e.key === key)
    if (entry) {
      const cached = { stage: entry.stage, percent: entry.percent, trackingKey: next.trackingKey }
      result = confirmedProgress(cached, live)
    }
    // Only a numeric server observation can set a watermark. A cache miss cannot renew its TTL.
    if (Number.isInteger(next.percent) && next.percent >= 0 && next.percent < 100 &&
        result.percent === next.percent && result.stage === next.stage &&
        (entry?.percent !== next.percent || entry.stage !== next.stage)) {
      const others = entries.filter(e => e !== entry).slice(1 - limit)
      others.push({ key, stage: next.stage, percent: next.percent, expires: now + ttl })
      storage.setItem(storageKey, JSON.stringify(others))
    }
  } catch { /* unavailable storage leaves the live observation usable */ }
  return result
}

export function livePreparation(p) {
  if (p.status === 'failed' || p.status === 'nofiles') return null
  if (p.prep?.pending) {
    const selected = { stage: 'QUESTION_REGENERATION', trackingKey: p.prep.trackingKey, percent: p.prep.progress }
    const progress = confirmedProgress(p.preparationProgress, selected)
    return { stage: 'regen', percent: pendingPercent(progress.percent) }
  }
  const progress = p.preparationProgress
  const stage = stages.get(progress?.stage)
  return stage ? { stage, percent: pendingPercent(progress.percent) } : null
}
