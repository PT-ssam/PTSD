// 서버 회차 보고서(GET /api/sessions/{sessionId}/report) 응답을 SessionReportView 표시 모델로 정규화한다.

const METRIC_KEYS = ['ACCURACY', 'LOGIC', 'PERSUASIVENESS', 'ATTITUDE']
const METRIC_LABELS = ['정확성', '논리성', '설득력', '대응태도']

const FILE_TYPE_LABELS = {
  PROPOSAL: '제안서',
  RFP: 'RFP',
  PRESENTATION: '발표자료',
  SCRIPT: '발표 대본',
  QNA: '예상 Q&A',
  ADDITIONAL: '참고자료',
}

const MODE_META = {
  REAL: { label: '실전', long: '실전 모의심사' },
  PRACTICE: { label: '연습', long: '연습 모의심사' },
  real: { label: '실전', long: '실전 모의심사' },
  practice: { label: '연습', long: '연습 모의심사' },
}

const toNum = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const round1 = (x) => Math.round(x * 10) / 10

export function meanNonNull(values) {
  const valid = (values || []).filter((v) => typeof v === 'number' && Number.isFinite(v))
  if (!valid.length) return null
  return round1(valid.reduce((acc, v) => acc + v, 0) / valid.length)
}

export function minScoreInfo(scores) {
  let minVal = null
  let minIdx = -1
  ;(scores || []).forEach((v, i) => {
    if (typeof v !== 'number' || !Number.isFinite(v)) return
    if (minVal === null || v < minVal) {
      minVal = v
      minIdx = i
    }
  })
  return { value: minVal, index: minIdx, label: minIdx >= 0 ? METRIC_LABELS[minIdx] : null }
}

export function formatEvidenceRef(ref) {
  if (!ref || typeof ref !== 'object') return null
  const file = FILE_TYPE_LABELS[String(ref.fileType || '').toUpperCase()] || ref.fileType || '문서'
  const page = ref.logicalPage ?? ref.page
  const parts = [file]
  if (page != null) parts.push(`${page}쪽`)
  if (ref.section) parts.push(ref.section)
  return {
    file,
    page: page ?? null,
    section: ref.section || '',
    quote: ref.quote || '',
    label: parts.join(' · '),
  }
}

function shortTitle(text, fallback) {
  const clean = String(text || '').replace(/\s+/g, ' ').trim()
  if (!clean) return fallback
  return clean.length > 42 ? `${clean.slice(0, 42)}…` : clean
}

function extractQuestionScores(scoresObj) {
  if (!scoresObj || typeof scoresObj !== 'object') return [null, null, null, null]
  return METRIC_KEYS.map((key) => {
    const cell = scoresObj[key]
    if (cell == null) return null
    if (typeof cell === 'number') return toNum(cell)
    return toNum(cell.value ?? cell.valueRounded ?? cell.avg)
  })
}

export function mapServerReport(payload, context = {}) {
  const report = payload?.report
  if (!report || typeof report !== 'object') return null

  const modeKey = report.mode || context.mode || 'PRACTICE'
  const modeMeta = MODE_META[modeKey] || MODE_META.PRACTICE
  const durSec = Math.max(0, Math.round((Number(report.durationMs) || 0) / 1000))

  const summaryObj = report.summary || report.summaryRounded || {}
  const metrics = METRIC_KEYS.map((key) => toNum(summaryObj[key]))
  const total = meanNonNull(metrics)

  const itemNameByKey = new Map()
  const rawItems = Array.isArray(report.weaknessesByRfpItem) ? report.weaknessesByRfpItem : []
  const items = rawItems.map((it) => {
    const name = it.itemName || it.itemKey || '평가 항목'
    if (it.itemKey) itemNameByKey.set(it.itemKey, name)
    const scores = METRIC_KEYS.map((k) => toNum(it.avg?.[k]))
    return {
      key: it.itemKey || name,
      name,
      pts: toNum(it.points),
      count: Array.isArray(it.questionRefs) ? it.questionRefs.length : 0,
      scores: scores.some((v) => v != null) ? scores : null,
      avg: meanNonNull(scores),
    }
  }).sort((a, b) => (b.pts ?? -1) - (a.pts ?? -1))

  const rawQuestions = Array.isArray(report.questions) ? report.questions : []
  let tailCount = 0
  let intrCount = 0

  const questions = rawQuestions.map((q, idx) => {
    const turns = Array.isArray(q.turns) ? q.turns : []
    const mainTurn = turns.find((t) => ['MAIN', 'QUESTION'].includes(String(t.kind || '').toUpperCase())) || turns[0] || null
    const tails = turns
      .filter((t) => String(t.kind || '').toUpperCase() === 'FOLLOWUP')
      .map((t) => ({ text: t.question || '', answer: t.transcript || '답변 없음' }))
    const intrs = turns
      .filter((t) => String(t.kind || '').toUpperCase() === 'INTERRUPT')
      .map((t) => ({ text: t.question || '', answer: t.transcript || '답변 없음', why: t.reason || '' }))

    tailCount += tails.length
    intrCount += intrs.length

    const scores = extractQuestionScores(q.scores)
    const avg = meanNonNull(scores)
    const itemName = (q.itemKey && itemNameByKey.get(q.itemKey)) || q.itemKey || ''
    const who = q.askedByPersonaName || (q.askedByPersonaId ? `심사위원 ${q.askedByPersonaId}` : '심사위원')
    const refs = (Array.isArray(q.evidence) ? q.evidence : []).map(formatEvidenceRef).filter(Boolean)

    return {
      no: q.no ?? idx + 1,
      ref: q.questionRef || String(q.no ?? idx + 1),
      title: shortTitle(mainTurn?.question, `질문 ${q.no ?? idx + 1}`),
      who,
      personaId: q.askedByPersonaId ? String(q.askedByPersonaId) : who,
      item: itemName,
      scores,
      avg,
      text: mainTurn?.question || '',
      answer: mainTurn?.transcript || '답변 없음',
      tails,
      intrs,
      fb: q.feedback || '',
      better: q.improvedAnswer || '',
      refs,
    }
  })

  const counts = {
    q: report.counts?.questions ?? questions.length,
    tail: report.counts?.followups ?? tailCount,
    intr: report.counts?.interrupts ?? intrCount,
  }

  const ordered = [...questions].sort((a, b) => {
    const av = a.avg ?? Infinity
    const bv = b.avg ?? Infinity
    return av !== bv ? av - bv : a.no - b.no
  })

  const scoredQuestions = ordered.filter((q) => q.avg != null)
  const good = [...scoredQuestions].reverse().slice(0, 3)
  const bad = scoredQuestions.slice(0, 3)

  const judgeMap = new Map()
  for (const q of questions) {
    const entry = judgeMap.get(q.personaId) || { id: q.personaId, name: q.who, qs: [], allScores: [] }
    entry.qs.push(q)
    for (const s of q.scores) {
      if (s != null) entry.allScores.push(s)
    }
    judgeMap.set(q.personaId, entry)
  }
  const judges = [...judgeMap.values()].map((j) => ({
    id: j.id,
    name: j.name,
    qs: j.qs,
    avg: meanNonNull(j.allScores),
    hard: [...j.qs].filter((q) => q.avg != null).sort((a, b) => a.avg - b.avg)[0] || j.qs[0] || null,
  }))

  const todo = []
  const weakIdx = METRIC_KEYS.indexOf(report.weakestCriterion)
  if (weakIdx >= 0 && metrics[weakIdx] != null) {
    todo.push({
      h: `${METRIC_LABELS[weakIdx]} 보완`,
      d: `이번 회차 최저 지표(${metrics[weakIdx]}점) · 근거 자료와 핵심 수치 정리`,
    })
  }
  for (const q of bad.slice(0, 2)) {
    const low = minScoreInfo(q.scores)
    todo.push({
      h: `'${q.title}' 답변 다시 정리`,
      d: low.label ? `${low.label} ${low.value}점` : `평균 ${q.avg}점`,
    })
  }

  return {
    sessionId: String(payload.sessionId ?? report.sessionId ?? ''),
    projectName: context.projectName || `세션 #${payload.sessionId ?? report.sessionId ?? ''}`,
    modeLabel: modeMeta.label,
    modeLong: modeMeta.long,
    roundNumber: context.roundNumber ?? null,
    durSec,
    counts,
    metrics,
    total,
    items,
    judges,
    ordered,
    good,
    bad,
    todo,
  }
}
