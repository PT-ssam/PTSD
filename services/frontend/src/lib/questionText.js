// 질문 문장 다듬기 (보고서 · 회차 결과 · 대시보드 공통)
//   · 쿠션어: 질문을 만드는 동안 말이 비지 않게 위원이 앞에 붙이는 첫마디("좋은 설명 감사합니다.", "잠깐만요," …).
//     실제로 묻는 내용이 아니라서 화면 · 보고서에서는 뺀다. 목록은 AI 서버와 같게 둔다
//     (ai_eval/modes.py LEAD_INS · ai_eval/master_director.py _LEAD_INS). 여러 개가 이어 붙어도 모두 뺀다.
//   · 질문 주제: 긴 질문을 목록 · 표에 넣을 때 '무엇에 대한 질문인지'만 짧게 (묻는 말 앞부분)

const CUSHIONS = [
  '좋은 설명 감사합니다.', '발표 잘 들었습니다.', '흥미롭게 들었습니다.', '하나만 더 여쭤볼게요.',
  '솔직히 잘 납득이 되지 않는데요,', '그 부분은 짚고 넘어가야겠습니다.', '근거가 충분해 보이지 않는데요,',
  '말씀 중에 죄송합니다만,', '아니, 잠깐만요!', '잠깐만요,', '잠시만요,',
]

export function stripCushion(text) {
  let s = String(text || '').trim()
  for (let changed = true; changed;) {
    changed = false
    for (const c of CUSHIONS) {
      if (s.startsWith(c)) { s = s.slice(c.length).trim(); changed = true }
    }
  }
  return s
}

// 묻는 말(어떤 · 어떻게 · 무엇 …)이 시작되기 전까지를 주제로 → 끝의 조사를 떼어 명사로 끝나게('…투입을' → '…투입').
// 조사를 뗀 뒤 마지막 낱말이 한 글자가 되면(단가 → 단, 결과 → 결) 명사 끝으로 보고 떼지 않음
const ASK = /\s(어떤|어떻게|어떠한|무엇|무슨|어디|어느|언제|왜|몇|얼마나|누가|누구|구체적으로)/
const PARTICLES = ['이라는 점은', '라는 점은', '에 대해서는', '에 대해', '에 대한', '에서는', '에서', '으로는', '으로', '로는', '에는', '까지', '부터', '보다', '처럼', '이란', '란', '은', '는', '이', '가', '을', '를', '의', '에', '로', '과', '와', '도']

function dropTail(t) {
  t = t.replace(/[\s,，.?？]+$/, '').replace(/\s*각각$/, '')
  // 동사로 끝나면 명사로: '비교할 때' → '비교', '중복 계산하지 않도록' → '중복 계산', '…으로 이어지도록' → '…으로 연계'
  t = t.replace(/(?:으로|로) 이어지도록$/, ' 연계')
    .replace(/\s?(?:하지 않도록|하도록|되도록|할 때|될 때|하는 경우|할 경우)$/, '')
  for (let i = 0; i < 2; i++) {
    const p = PARTICLES.find((x) => t.endsWith(x))
    if (!p) break
    const cut = t.slice(0, -p.length).trimEnd()
    const last = cut.split(/\s+/).pop() || ''
    if (last.length < 2) break
    t = cut.replace(/[\s,，]+$/, '')
  }
  return t
}

export function topicOf(text, max = 60) {
  const s = stripCushion(text).replace(/\s+/g, ' ')
  if (!s) return ''
  const m = s.match(ASK)
  let head = m ? s.slice(0, m.index) : s.replace(/[?？.]+$/, '')
  // '…첫 마일스톤을 12개월 일정의 어느 시점에' 처럼 묻는 말 바로 앞이 '…의'면 그 앞 낱말은 꾸밈말 → 목적어('…첫 마일스톤')까지만
  if (m && /의$/.test(head)) {
    const obj = head.search(/[을를]\s(?!.*[을를]\s)/)
    head = obj > 0 ? head.slice(0, obj + 1) : head
  }
  // '…별도 도메인이라는 점은 무엇을' → '…별도 도메인이라는 점'
  head = head.replace(/(이?라는|다는) 점[은이]$/, '$1 점')
  let t = dropTail(head)
  if (t.length < 6) t = s.replace(/[?？.]+$/, '')
  // 너무 길면 쉼표 · '~하고/~하며' 같은 이음 앞까지만 (낱말 중간에서 자르지 않음)
  if (t.length > max) {
    const parts = t.split(/,\s*|\s(?=그리고\s)/)
    let out = ''
    for (const part of parts) { if ((out ? out + ', ' : '').length + part.length > max) break; out = out ? `${out}, ${part}` : part }
    t = dropTail(out || t.slice(0, t.lastIndexOf(' ', max)))
  }
  return t
}

// 문장을 명사형으로 끝맺음 (요약 줄: '…제시함', '…알기 어려움', '…설명해야 함')
//   잘한 점 '…하신 점은 좋습니다.' → '…함' / 고칠 점 '…빠졌습니다.' → '…빠짐' / '…설명해 주세요.' → '…설명해야 함'
const IRREG_B = ['어렵', '쉽', '가볍', '무겁', '아쉽', '까다롭', '새롭', '날카롭', '가깝', '부드럽']
const code = (ch) => ch.charCodeAt(0) - 0xac00
const isHangul = (ch) => ch && code(ch) >= 0 && code(ch) < 11172
const jong = (ch) => code(ch) % 28
const withJong = (ch, j) => String.fromCharCode(0xac00 + code(ch) - jong(ch) + j)
const J_N = 4, J_M = 16, J_B = 17
// 받침 없는 끝 글자에 ㅁ: 하 → 함, 되 → 됨, 어려우 → 어려움 / 받침 있으면 '음': 없 → 없음
function nominal(stem) {
  if (!stem) return stem
  const last = stem.at(-1)
  if (!isHangul(last)) return stem
  if (jong(last) === 0) return stem.slice(0, -1) + withJong(last, J_M)
  if (jong(last) === J_B && IRREG_B.some((w) => stem.endsWith(w))) return stem.slice(0, -1) + withJong(last, 0) + '움' // 어렵 → 어려움
  return stem + '음'
}
// 과거 · 높임 표지 걷어 내기: 않았 → 않, 빠졌 → 빠지, 했 → 하, 됐 → 되, 하셨 → 하, 좋겠 → 좋
function plainStem(stem) {
  let s = stem
  for (let i = 0; i < 3; i++) {
    const last = s.at(-1)
    if (last === '겠') { s = s.slice(0, -1); continue }
    if (last === '셨') { s = s.slice(0, -1); continue }
    if (last === '했') { s = s.slice(0, -1) + '하'; continue }
    if (last === '됐') { s = s.slice(0, -1) + '되'; continue }
    if (last === '졌') { s = s.slice(0, -1) + '지'; continue }
    if (last === '웠') { s = s.slice(0, -1) + '우'; continue }
    if (last === '였') { s = s.slice(0, -1) + '이'; continue }
    if (last === '았' || last === '었') { s = s.slice(0, -1); continue }
    if (last === '시' && s.length > 1) { s = s.slice(0, -1); continue }
    break
  }
  return s
}
export function nounEnd(sentence) {
  let s = String(sentence || '').trim().replace(/[.!。]+$/, '')
  if (!s) return ''
  // 잘한 점: '…하신 점은 좋습니다' → '…하신' → '…함'
  const praise = s.match(/^(.*\S)\s+점(?:은|이|도|에서)\s.*$/)
  if (praise && /(?:좋|적절|돋보|인상적|타당|의미|관련|긍정|바람직|훌륭|분명|명확)/.test(s.slice(praise[1].length))) {
    let m = praise[1]
    const last = m.at(-1)
    if (last === '는') return nominal(plainStem(m.slice(0, -1)))
    if (last === '신') return nominal(plainStem(m.slice(0, -1)))
    if (isHangul(last) && jong(last) === J_N) return nominal(plainStem(m.slice(0, -1) + withJong(last, 0)))
    return m
  }
  // 권하는 말: '…설명해 주세요 / 보세요' → '…설명해야 함', '…명시하세요' → '…명시해야 함'
  let r = s.match(/^(.*?)(?:\s?(?:주|보)세요)$/)
  if (r && /[아어여해]$/.test(r[1])) return `${r[1]}야 함`
  r = s.match(/^(.*)하세요$/)
  if (r) return `${r[1]}해야 함`
  // 맺음: '…습니다 / …ㅂ니다'
  r = s.match(/^(.*)습니다$/)
  if (r) return nominal(plainStem(r[1]))
  r = s.match(/^(.*)니다$/)
  if (r && isHangul(r[1].at(-1)) && jong(r[1].at(-1)) === J_B) return nominal(plainStem(r[1].slice(0, -1) + withJong(r[1].at(-1), 0)))
  return s
}
