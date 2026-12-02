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
    hint: evidenceHint(ref.quote),
    label: parts.join(' · '),
  }
}

// 근거 원문을 그대로 붙이지 않고 '어디를 보면 되는지'만 짧게.
//   표(| 칸 | 칸 |)면 첫 줄 머리글로 '표: 항목 · 배점'처럼, 글이면 첫 문장을 40자 안으로
export function evidenceHint(quote) {
  const text = String(quote || '').trim()
  if (!text) return ''
  const rows = text.split('\n').map((l) => l.trim()).filter(Boolean)
  const tableRows = rows.filter((l) => (l.match(/\|/g) || []).length >= 2)
  if (tableRows.length && tableRows.length >= rows.length / 2) {
    const cells = tableRows[0].split('|').map((c) => c.trim()).filter((c) => c && !/^[-:\s]+$/.test(c))
    return cells.length ? `표: ${cells.slice(0, 4).join(' · ')}${cells.length > 4 ? ' 외' : ''}` : '표'
  }
  const flat = text.replace(/[|#*>]/g, ' ').replace(/\s+/g, ' ').trim()
  const first = (flat.match(/^.*?[.!?다](?=\s|$)/) || [flat])[0]
  return first.length > 40 ? first.slice(0, 40).trim() + '…' : first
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
  const seenRefs = new Set()
  const duplicatedRefs = new Set()
  for (const { questionRef } of rawQuestions) {
    if (typeof questionRef !== 'string' || !questionRef.trim()) continue
    if (seenRefs.has(questionRef)) duplicatedRefs.add(questionRef)
    seenRefs.add(questionRef)
  }
  let tailCount = 0
  let intrCount = 0

  const questions = rawQuestions.map((q, idx) => {
    const turns = Array.isArray(q.turns) ? q.turns : []
    const mainTurn = turns.find((t) => ['MAIN', 'QUESTION'].includes(String(t.kind || '').toUpperCase())) || turns[0] || null
    const questionRef = typeof q.questionRef === 'string' && q.questionRef.trim() ? q.questionRef : null
    const ambiguousRef = duplicatedRefs.has(questionRef)
    const canBookmark = Boolean(questionRef) && !ambiguousRef && turns.some((t) => t.kind === 'MAIN'
      && typeof t.transcript === 'string' && Boolean(t.transcript.trim()))
    const tails = turns
      .filter((t) => String(t.kind || '').toUpperCase() === 'FOLLOWUP')
      .map((t) => ({ turnId: t.turnId || null, text: t.question || '', answer: t.transcript || '답변 없음' }))
    const intrs = turns
      .filter((t) => String(t.kind || '').toUpperCase() === 'INTERRUPT')
      .map((t) => ({ turnId: t.turnId || null, text: t.question || '', answer: t.transcript || '답변 없음', why: t.reason || '' }))

    tailCount += tails.length
    intrCount += intrs.length

    const scores = extractQuestionScores(q.scores)
    const avg = meanNonNull(scores)
    const itemName = (q.itemKey && itemNameByKey.get(q.itemKey)) || q.itemKey || ''
    // 보고서에는 위원 번호만 옴 → 회차 위원 구성(context.personaNames)으로 '재무 위원 (대학교수)'. 못 받으면 번호 그대로
    const who = context.personaNames?.get(String(q.askedByPersonaId)) || q.askedByPersonaName || (q.askedByPersonaId ? `심사위원 ${q.askedByPersonaId}` : '심사위원')
    const refs = (Array.isArray(q.evidence) ? q.evidence : []).map(formatEvidenceRef).filter(Boolean)

    return {
      no: q.no ?? idx + 1,
      rowKey: idx,
      questionRef,
      canBookmark,
      title: shortTitle(mainTurn?.question, `질문 ${q.no ?? idx + 1}`),
      who,
      personaId: q.askedByPersonaId ? String(q.askedByPersonaId) : who,
      item: itemName,
      scores,
      avg,
      turnId: mainTurn?.turnId || null,
      text: mainTurn?.question || '',
      answer: mainTurn?.transcript || '답변 없음',
      turns,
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

  const ordered = [...questions].sort((a, b) => a.no - b.no)

  const scoredQuestions = [...questions]
    .filter((q) => q.avg != null)
    .sort((a, b) => (a.avg !== b.avg ? a.avg - b.avg : a.no - b.no))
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

// 회차 위원 구성(GET /project/{id}/sessions/{sessionId}/personas) → personaId별 표기 '재무 위원 (대학교수)'
//   같은 분야가 여럿이면 '재무 위원 1 (대학교수)'처럼 번호를 붙임
export function personaNameMap(set) {
  const joined = set?.participantPersonaIds?.length ? new Set(set.participantPersonaIds.map(String)) : null // 실제로 참여한 위원만 번호를 셈
  const list = [...(set?.personas || [])].filter((m) => !joined || joined.has(String(m.personaId))).sort((a, b) => (a.displayOrder ?? 0) - (b.displayOrder ?? 0))
  const total = {}
  for (const m of list) { const f = m.field?.name || ''; total[f] = (total[f] || 0) + 1 }
  const seen = {}
  const out = new Map()
  for (const m of list) {
    const f = m.field?.name || ''
    seen[f] = (seen[f] || 0) + 1
    const base = f ? `${f} 위원${total[f] > 1 ? ' ' + seen[f] : ''}` : m.name || '심사위원'
    const rank = m.position?.name
    out.set(String(m.personaId), rank ? `${base} (${rank})` : base)
  }
  return out
}
