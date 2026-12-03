// 서버 회차 보고서(GET /api/sessions/{sessionId}/report) 응답을 SessionReportView 표시 모델로 정규화한다.
import { stripCushion, topicOf } from './questionText.js'
import { LOW } from './scoring.js'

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
    live: true,
    file,
    page: page ?? null,
    section: ref.section || '',
    where: ref.section || '',
    quote: ref.quote || '',
    fileId: ref.fileId != null ? String(ref.fileId) : '',
    elementId: ref.elementId != null ? String(ref.elementId) : '',
    hint: evidenceHint(ref.quote, ref.section),
    label: parts.join(' · '),
  }
}

// 근거 원문을 2~3줄 분량으로 풀어 씀 (화면에서 3줄까지 보이고 넘치면 '…', 전체는 '원문 보기').
//   표는 '|' 없이 줄마다 '칸 · 칸', 줄 사이는 ' / '. 제목 · 글은 그대로 이어 붙임
const HINT_MAX = 180
export function evidenceHint(quote, section = '') {
  // 위에 이미 보이는 절 이름('1.4 용어 정의')과 같은 제목 · 바로 앞과 같은 줄은 빼고
  const same = (a, b) => String(a || '').replace(/\s+/g, '') === String(b || '').replace(/\s+/g, '')
  const blocks = quoteBlocks(quote).filter((b, i, all) => !(b.type !== 'table' && (same(b.text, section) || (i > 0 && all[i - 1].type !== 'table' && same(b.text, all[i - 1].text)))))
  const parts = blocks.map((b) => (b.type === 'table'
    ? b.rows.map((r) => r.filter(Boolean).join(' · ')).filter(Boolean).join(' / ')
    : b.text.replace(/[#*>]/g, ' ')))
  const flat = parts.join(' ').replace(/\s+/g, ' ').trim()
  if (flat.length <= HINT_MAX) return flat
  const cut = flat.slice(0, HINT_MAX)
  return cut.slice(0, Math.max(cut.lastIndexOf(' '), HINT_MAX - 20)).trim() + '…'
}

// 원문 보기 창: 근거 원문(마크다운 조각)을 제목 · 글 · 표 덩어리로 나눔. 표는 칸으로 그림('|' 그대로 보이지 않게)
export function quoteBlocks(quote) {
  const out = []
  for (const raw of String(quote || '').split('\n')) {
    const line = raw.trim()
    if (!line || /^[|\s-]+$/.test(line)) continue // 빈 줄 · 잘린 표 끝('|')
    if ((line.match(/\|/g) || []).length >= 2) {
      const cells = line.replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim())
      if (cells.every((c) => /^:?-{2,}:?$/.test(c) || !c)) continue // 머리글 아래 구분선
      const last = out.at(-1)
      if (last?.type === 'table') last.rows.push(cells)
      else out.push({ type: 'table', rows: [cells] })
    } else if (/^#{1,6}\s/.test(line)) out.push({ type: 'h', text: line.replace(/^#+\s*/, '') })
    else out.push({ type: 'p', text: line.replace(/\*\*/g, '') })
  }
  return out
}

// 원문 보기: 근거 조각 안에서 '핵심'만 형광펜.
//   질문 · 피드백 · 모범 답안(context)과 글자 묶음(2글자)이 가장 많이 겹치는 문장 · 표 줄을 고름 (최고 점수의 70% 이상, 최대 2곳).
//   제목은 칠하지 않음. 표 머리글 줄도 칠하지 않음
const bigrams = (t) => {
  const out = new Set()
  for (const w of String(t || '').toLowerCase().split(/[^0-9a-z가-힣]+/)) for (let i = 0; i + 1 < w.length; i++) out.add(w.slice(i, i + 2))
  return out
}
const STOP = new Set(['합니', '니다', '습니', '하는', '있는', '하여', '에서', '으로', '대한', '하고', '해야', '제안', '시오'])
export function keyLines(quote, context) {
  const ctx = new Set([...bigrams(context)].filter((g) => !STOP.has(g)))
  const blocks = quoteBlocks(quote).map((b) => (b.type === 'p'
    ? { ...b, segs: (b.text.match(/[^.!?。]+[.!?。]?\s*/g) || [b.text]).map((text) => ({ text, key: false })) }
    : b.type === 'table' ? { ...b, keyRows: [] } : b))
  const cands = []
  for (const b of blocks) {
    if (b.type === 'p') b.segs.forEach((seg) => cands.push({ seg, text: seg.text }))
    if (b.type === 'table') b.rows.forEach((r, ri) => ri > 0 && cands.push({ b, ri, text: r.join(' ') }))
  }
  const scored = cands.map((c) => {
    const g = [...bigrams(c.text)]
    const hit = g.filter((x) => ctx.has(x)).length
    return { ...c, score: g.length ? hit / Math.sqrt(g.length) : 0 }
  }).filter((c) => c.score > 0).sort((a, b) => b.score - a.score)
  const top = scored[0]?.score || 0
  for (const c of scored.filter((c) => c.score >= top * 0.7).slice(0, 2)) {
    if (c.seg) c.seg.key = true
    else c.b.keyRows.push(c.ri)
  }
  return blocks
}

// 피드백 한 문단을 잘한 점 / 고칠 점으로: '…점은 좋습니다. 다만 …' 처럼 '다만 · 하지만 · 그러나' 앞뒤로 나눔
// 대비 말(다만 · 하지만 …)이 없으면 점수로 나눔: 점수가 괜찮으면 칭찬, 아니면 고칠 점
export function splitFeedback(text, fine = false) {
  const s = String(text || '').trim()
  if (!s) return { praise: '', improve: '' }
  const m = s.match(/(?:^|[.!?。]\s*)(다만|하지만|그러나|반면)[,\s]/)
  if (!m) return fine ? { praise: s, improve: '' } : { praise: '', improve: s }
  const at = m.index + m[0].indexOf(m[1])
  return { praise: s.slice(0, at).trim(), improve: s.slice(at + m[1].length).replace(/^[,\s]+/, '').trim() }
}

// 녹음 길이(ms → 초). 없거나 잘못된 값이면 0 (재생 버튼이 파일을 받아 길이를 알아냄)
const secOf = (ms) => (Number.isFinite(Number(ms)) && Number(ms) > 0 ? Math.round(Number(ms) / 1000) : 0)

// 큰 질문 하나 안의 흐름(실제 순서): 주 질문 → 꼬리질문 · 끼어들기. 줄마다 질문 · 내 답변
export function flowOf(q) {
  const main = { kind: 'main', label: '', turnId: q.turnId || null, sec: q.sec || 0, text: q.text, answer: q.answer, why: '' }
  if (Array.isArray(q.follows)) return [main, ...q.follows]
  // 목업: intr · tail 하나씩 (끼어들기가 먼저)
  const intr = q.intrs || (q.intr ? [q.intr] : [])
  const tail = q.tails || (q.tail ? [q.tail] : [])
  return [main,
    ...intr.map((t) => ({ kind: 'intr', label: '끼어들기', turnId: t.turnId || null, text: t.text, answer: t.answer, why: t.why || '', judge: t.judge })),
    ...tail.map((t) => ({ kind: 'tail', label: '꼬리질문', turnId: t.turnId || null, text: t.text, answer: t.answer, why: '' }))]
}
// 요약 칸에 넣을 첫 문장만 (잘한 점 · 고칠 점은 짧게)
export function firstSentence(text) {
  const s = String(text || '').trim()
  return (s.match(/^[\s\S]*?[.!?。](?=\s|$)/)?.[0] || s).trim()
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
    // 질문 문장은 쿠션어(첫마디)를 빼고 씀. 끼어들기는 서버가 INTERRUPTION으로 줌(예전 INTERRUPT도 받음)
    const kindOf = (t) => String(t.kind || '').toUpperCase()
    const isIntr = (t) => ['INTERRUPTION', 'INTERRUPT'].includes(kindOf(t))
    const tails = turns
      .filter((t) => kindOf(t) === 'FOLLOWUP')
      .map((t) => ({ turnId: t.turnId || null, sec: secOf(t.audioDurationMs), text: stripCushion(t.question), answer: t.transcript || '답변 없음' }))
    const intrs = turns
      .filter(isIntr)
      .map((t) => ({ turnId: t.turnId || null, sec: secOf(t.audioDurationMs), text: stripCushion(t.question), answer: t.transcript || '답변 없음', why: t.reason || '' }))
    // 주 질문 뒤에 이어진 말을 실제 순서대로: 꼬리질문 · 끼어들기 + 그때 내 답변
    const follows = turns
      .filter((t) => t !== mainTurn && (kindOf(t) === 'FOLLOWUP' || isIntr(t)))
      .map((t) => ({ kind: isIntr(t) ? 'intr' : 'tail', label: isIntr(t) ? '끼어들기' : '꼬리질문', turnId: t.turnId || null, sec: secOf(t.audioDurationMs), text: stripCushion(t.question), answer: t.transcript || '답변 없음', why: t.reason || '' }))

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
      canRate: Boolean(questionRef) && !ambiguousRef,
      canBookmark,
      title: (typeof q.topic === 'string' && q.topic.trim()) || topicOf(mainTurn?.question) || shortTitle(mainTurn?.question, `질문 ${q.no ?? idx + 1}`), // 질문 주제(묻는 말 앞부분)
      who,
      personaId: q.askedByPersonaId ? String(q.askedByPersonaId) : who,
      item: itemName,
      scores,
      avg,
      turnId: mainTurn?.turnId || null,
      sec: secOf(mainTurn?.audioDurationMs),
      text: stripCushion(mainTurn?.question),
      answer: mainTurn?.transcript || '답변 없음',
      turns,
      tails,
      intrs,
      follows,
      fb: q.feedback || '',
      ...splitFeedback(q.feedback, avg != null && avg >= LOW),
      // AI가 준 한 줄 요약(잘한 점 · 고칠 점). 없으면 화면이 피드백 문단에서 첫 문장을 뽑아 씀
      praiseShort: String(q.answerFeedback?.praiseShort || '').trim(),
      improveShort: String(q.answerFeedback?.improveShort || '').trim(),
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
  // 화면 번호는 1부터 차례로 (서버 번호는 답하지 않은 질문을 건너뛰어 Q2, Q5 …처럼 비어 보임)
  ordered.forEach((q, i) => {
    if (q.title === `질문 ${q.no}`) q.title = `질문 ${i + 1}` // 질문 글이 없을 때 쓰는 기본 제목도 새 번호로
    q.serverNo = q.no
    q.no = i + 1
  })
  for (const q of ordered) q.flow = flowOf(q)

  const scoredQuestions = [...questions]
    .filter((q) => q.avg != null)
    .sort((a, b) => (a.avg !== b.avg ? a.avg - b.avg : a.no - b.no))
  // 잘한 점: 낮은 점수(LOW 미만) 질문은 넣지 않음 (질문이 적은 회차에서 3점짜리가 '안정적으로 답함'으로 나오지 않게)
  const good = [...scoredQuestions].reverse().filter((q) => q.avg >= LOW).slice(0, 3)
  const bad = scoredQuestions.slice(0, 3).filter((q) => !good.includes(q) || q.avg < LOW)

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
  // 참여한 위원부터 번호를 셈. 참여 명단 밖 위원도 보고서에 나올 수 있어(서버가 고르지 않은 위원으로 묻거나 채점한 경우) 이름은 모두 만들어 둠 — 번호('심사위원 27')로 보이지 않게
  const joined = set?.participantPersonaIds?.length ? new Set(set.participantPersonaIds.map(String)) : null
  const ord = (a, b) => (a.displayOrder ?? 0) - (b.displayOrder ?? 0)
  const all = [...(set?.personas || [])].sort(ord)
  const list = joined ? [...all.filter((m) => joined.has(String(m.personaId))), ...all.filter((m) => !joined.has(String(m.personaId)))] : all
  const isIn = (m) => !joined || joined.has(String(m.personaId))
  const total = {} // 같은 분야가 몇 명인지는 참여한 위원끼리만 셈 (명단 밖 위원은 뒤에 이어서 번호)
  for (const m of list) if (isIn(m)) { const f = m.field?.name || ''; total[f] = (total[f] || 0) + 1 }
  const seen = {}
  const out = new Map()
  for (const m of list) {
    const f = m.field?.name || ''
    seen[f] = (seen[f] || 0) + 1
    const num = isIn(m) ? total[f] > 1 : seen[f] > 1
    const base = f ? `${f} 위원${num ? ' ' + seen[f] : ''}` : m.name || '심사위원'
    const rank = m.position?.name
    out.set(String(m.personaId), rank ? `${base} (${rank})` : base)
  }
  return out
}
