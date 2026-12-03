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

// 낱말 하나씩 보고 조사 · 꾸밈말을 가림. '평가 · 성과 · 권한 · 역할 · 확인'처럼 명사 끝 글자가 조사 · 어미와 같은 말은 건드리지 않음
const NOUN_GA = /^(평가|참가|부가|대가|단가|원가|증가|추가|물가|정가|고가|저가|시가|국가|휴가|전문가|작가)$/
const NOUN_I = /^(차이|높이|길이|나이|사이|넓이|깊이|아이|놀이)$/
const NOUN_GWA = /^(결과|성과|효과|교과|학과|통과|경과|초과|부과|사과|전과)$/
const NOUN_UI = /^(회의|논의|합의|동의|강의|정의|주의|협의|건의|문의|의의)$/
// 주어 '…이/…가' (사용자가 · 기준이)
const isSubj = (w) => w.length >= 2 && ((w.endsWith('가') && !NOUN_GA.test(w)) || (w.endsWith('이') && !NOUN_I.test(w)))
// 이음 '…과/…와' (보고와 · 가능성과)
const isAnd = (w) => w.length >= 2 && ((w.endsWith('과') && !NOUN_GWA.test(w)) || w.endsWith('와'))
// 꾸밈말 '…의 · …는 · …던 · …된 · …될', 3글자 이상 '…한 · …할'(필요한 · 판단할). 2글자 '권한 · 기한 · 역할'은 명사
const isMod = (w) => (w.endsWith('의') && w.length >= 2 && !NOUN_UI.test(w)) || (/[는던된될]$/.test(w) && w.length >= 2) || (/[한할]$/.test(w) && w.length >= 3)
const dropLast = (w) => w.slice(0, -1)

// 꾸밈말을 걷어 낸 끝 명사구: '기존 시뮬레이터 경험의 활용 가능성' → '활용 가능성', '…데 필요한 학습·구현 시간' → '학습·구현 시간'
function coreNoun(t) {
  const ws = t.trim().split(/\s+/)
  for (let i = ws.length - 2; i >= 0; i--) if (isMod(ws[i])) return ws.slice(i + 1).join(' ')
  return ws.join(' ')
}
// '…기준이 명확' → '기준 명확 여부' (주어가 있으면 주어의 끝 명사구 + 나머지)
function ynTopic(body) {
  const ws = body.trim().split(' ')
  const i = ws.findIndex((w, k) => k < ws.length - 1 && isSubj(w))
  return i >= 0 ? `${coreNoun([...ws.slice(0, i), dropLast(ws[i])].join(' '))} ${ws.slice(i + 1).join(' ')} 여부` : `${ws.join(' ')} 여부`
}
const YN_END = '(?:했는지|하였는지|됐는지|되었는지|하는지|되는지|한지|인지|는지)'
// 묻는 말 앞부분을 주제 모양으로 다듬기
function shapeHead(h) {
  // '…고를 때 / …반영할 때, ' 처럼 조건이 앞에 오고 뒤에 본론이 있으면 본론만
  const w = h.match(/^.*\s때,?\s(.+)$/)
  if (w && w[1].length >= 6) h = w[1]
  // '2027년 1월 교육 시작을 기준으로, 학습에서 …' 처럼 쉼표 앞이 조건이면 뒤 본론만
  const c = h.match(/^.*,\s(.+)$/)
  if (c && c[1].length >= 8) h = c[1]
  h = h.replace(/^그\s/, '') // '그 영향을 받는 …' → '영향을 받는 …'
  // 길면 앞의 장소 · 범위 말('12개월 계획에서 ', '시뮬레이터에서 ')과 '각 '은 뺌
  if (h.length > 30) h = h.replace(/^\S{1,10}(?:\s\S{1,6})?에서\s(?=\S)/, '')
  h = h.replace(/^각\s/, '')
  // 'A와 B 중 (어느 쪽)' → 'A vs B'
  if (/\s중$/.test(h)) {
    const ws = h.replace(/\s중$/, '').split(' ')
    for (let i = ws.length - 2; i >= 0; i--) {
      if (isAnd(ws[i])) return `${coreNoun([...ws.slice(0, i), dropLast(ws[i])].join(' '))} vs ${coreNoun(ws.slice(i + 1).join(' '))}`
    }
    return ws.join(' ')
  }
  // '…사용자가 결과물을 사용했는지' → '…사용자의 결과물 사용 여부'
  const did = h.match(/^(.*?)(\S+)[을를]\s(\S+?)(?:했는|하였는|됐는|되었는|하는|되는|한|된)지(?:는|를|가)?$/)
  if (did) {
    const ws = did[1].trim() ? did[1].trim().split(' ') : []
    for (let i = ws.length - 1; i >= 0; i--) if (isSubj(ws[i])) { ws[i] = `${dropLast(ws[i])}의`; break } // 사용자가 → 사용자의
    return `${ws.length ? ws.join(' ') + ' ' : ''}${did[2]} ${did[3]} 여부`
  }
  // '평가 기준이 명확한지 (어떻게)' → '평가 기준 명확 여부'
  const ynEnd = h.match(new RegExp(`^(.+?)${YN_END}(?:는|를|가)?$`))
  if (ynEnd) return ynTopic(ynEnd[1])
  // 'X를 혼동하지 않도록' → 'X 구분'
  const mix = h.match(/^(.+?)[을를] 혼동하지 않도록(?:\s각각)?$/)
  if (mix) return `${mix[1]} 구분`
  // '…시간을 프로젝트별로' → '프로젝트별 시간'
  const per = h.match(/^(.+?)[을를]\s(\S+별)(?:로)?$/)
  if (per) return `${per[2]} ${coreNoun(per[1])}`
  return h
}

export function topicOf(text, max = 60) {
  const s = stripCushion(text).replace(/\s+/g, ' ')
  if (!s) return ''
  const m = s.match(ASK)
  let head = m ? s.slice(0, m.index) : s.replace(/[?？.]+$/, '')
  // 묻는 말 없이 '…10만원 이내인지 산출표로 확인해 주시겠습니까' → '장비비 … 10만원 이내 여부'
  const yn = !m && head.match(new RegExp(`^(.+?)${YN_END}\\s`))
  if (yn) head = ynTopic(yn[1])
  // '…첫 마일스톤을 12개월 일정의 어느 시점에' 처럼 묻는 말 바로 앞이 '…의'면 그 앞 낱말은 꾸밈말 → 목적어('…첫 마일스톤')까지만
  if (m && /의$/.test(head)) {
    const obj = head.search(/[을를]\s(?!.*[을를]\s)/)
    head = obj > 0 ? head.slice(0, obj + 1) : head
  }
  // '…별도 도메인이라는 점은 무엇을' → '…별도 도메인이라는 점'
  head = head.replace(/(이?라는|다는) 점[은이]$/, '$1 점')
  head = shapeHead(head.replace(/[\s,，]+$/, ''))
  let t = dropTail(head)
  if (t.length < 6) t = s.replace(/[?？.]+$/, '')
  // 그래도 길면 끝 명사구만 ('…별도로 판단할 기능적 완료 기준' → '기능적 완료 기준'). 너무 짧아지면 그대로
  if (t.length > 32) { const core = coreNoun(t); if (core.length >= 9 && core !== t) t = core }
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
