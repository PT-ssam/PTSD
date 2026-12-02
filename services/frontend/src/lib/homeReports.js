// projectId: 보고서에서 위원 번호를 '재무 위원 (대학교수)'로 바꿀 때 씀 (회차 위원 구성 API가 프로젝트 주소 아래에 있음)
export function reportLocation(sessionId, projectId) {
  return { name: 'server-report', params: { sessionId }, ...(projectId ? { query: { projectId } } : {}) }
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
