// 누적 보고서(실서버): 종합 API(dashboard-overview)의 회차별 보고서로
//   · 분야별 준비도 (모든 회차의 질문을 묻은 위원 분야별로)
//   · 점수가 낮았던 질문 (같은 주제가 여러 번 낮았으면 먼저, 그다음 점수 낮은 순)
// 실서버는 질문에 RFP 평가 항목(itemKey)이 아직 없고, 회차마다 질문이 새로 만들어져서 목업과 다르게 계산함
import { METRICS } from './templates.js'
import { LOW, meanOf } from './scoring.js'
import { mapServerReport } from './sessionReportData.js'

const r1 = (x) => (x == null ? null : Math.round(x * 10) / 10)

// 종합 API 응답 → 회차별 질문 목록 (회차 순)
export function overviewSessions(data) {
  const pFields = data?.personaFields || {}
  const topics = data?.questionTopics || {}
  return (data?.sessions || [])
    .filter((s) => s?.report)
    .map((s) => {
      const rep = mapServerReport({ status: 'EVALUATED', report: s.report, bookmarkedQuestionRefs: [] })
      if (!rep) return null
      const fieldOf = new Map((s.personas || []).map((x) => [String(x.personaId), x.field?.name || '']))
      return {
        sessionId: String(s.sessionId),
        mode: String(s.mode || '').toUpperCase() === 'REAL' ? 'real' : 'practice',
        seq: Number(s.roundNumber) || 1,
        at: s.completedAt || s.endedAt || s.startedAt || '',
        questions: rep.ordered.map((q) => ({
          field: fieldOf.get(String(q.personaId)) || pFields[String(q.personaId)] || '',
          title: (q.questionRef && topics[q.questionRef]) || q.title,
          item: q.item || '', // RFP 평가 항목 (없으면 화면에서 분야로 대신)
          scores: q.scores,
          avg: meanOf(q.scores),
        })),
      }
    })
    .filter(Boolean)
    .sort((a, b) => (Date.parse(a.at) || 0) - (Date.parse(b.at) || 0))
}

// 분야별 준비도: 받은 질문 수 · 평균 · 가장 낮은 지표 · 처음 받은 회차 대비 · 판정. 점수 낮은 순
export function fieldReadiness(sessions) {
  const fields = [...new Set(sessions.flatMap((s) => s.questions.map((q) => q.field)).filter(Boolean))]
  return fields.map((name) => {
    const qs = sessions.flatMap((s) => s.questions.filter((q) => q.field === name))
    const got = r1(meanOf(qs.map((q) => q.avg)))
    if (got == null) return null
    const metrics = METRICS.map((_, m) => meanOf(qs.map((q) => q.scores[m])))
    const lowI = metrics.map((v, i) => [v, i]).filter(([v]) => v != null).sort((a, b) => a[0] - b[0])[0]?.[1]
    const firstS = sessions.find((s) => s.questions.some((q) => q.field === name && q.avg != null))
    const first = firstS ? meanOf(firstS.questions.filter((q) => q.field === name).map((q) => q.avg)) : null
    const lastS = [...sessions].reverse().find((s) => s.questions.some((q) => q.field === name && q.avg != null))
    return {
      name, n: qs.length, got,
      lowM: lowI == null ? '-' : METRICS[lowI], lowV: lowI == null ? null : r1(metrics[lowI]),
      diff: firstS && lastS && firstS !== lastS ? r1(got - first) : null,
      ok: got >= LOW,
    }
  }).filter(Boolean).sort((a, b) => a.got - b.got)
}

// 점수가 낮았던 질문: 7점 미만. 같은 주제가 여러 번 낮았으면 먼저, 그다음 점수 낮은 순 (max개)
export function lowQuestions(sessions, max = 5) {
  const by = new Map()
  sessions.forEach((s) => s.questions.forEach((q) => {
    if (q.avg == null) return
    if (!by.has(q.title)) by.set(q.title, [])
    by.get(q.title).push({ ...q, s })
  }))
  return [...by.entries()].map(([title, list]) => {
    const lows = list.filter((x) => x.avg < LOW)
    if (!lows.length) return null
    const last = list.at(-1)
    const metrics = METRICS.map((_, m) => meanOf(lows.map((x) => x.scores[m])))
    const lowI = metrics.map((v, i) => [v, i]).filter(([v]) => v != null).sort((a, b) => a[0] - b[0])[0]?.[1]
    return {
      title, cnt: lows.length, asked: list.length,
      who: `${last.field ? `${last.field} 위원 · ` : ''}${last.s.mode === 'real' ? '실전' : '연습'} ${last.s.seq}회`,
      top: { name: lowI == null ? '-' : METRICS[lowI] },
      last: r1(last.avg),
    }
  }).filter(Boolean).sort((a, b) => b.cnt - a.cnt || a.last - b.last).slice(0, max)
}
