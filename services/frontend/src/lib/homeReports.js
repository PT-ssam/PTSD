export function reportLocation(sessionId) {
  return { name: 'server-report', params: { sessionId } }
}

export function scoreDelta(latest, previous) {
  if (!Number.isFinite(latest?.average) || !Number.isFinite(previous?.average)) return null
  const tenths = Math.round(latest.average * 10) - Math.round(previous.average * 10)
  if (!tenths) return { direction: 'same', text: '0.0', label: '직전 평가와 동일' }
  const points = (Math.abs(tenths) / 10).toFixed(1)
  const increased = tenths > 0
  return {
    direction: increased ? 'up' : 'down',
    text: `${increased ? '▲' : '▼'} ${points}`,
    label: `직전 평가 대비 ${points}점 ${increased ? '상승' : '하락'}`,
  }
}
