// 모드 · 질문 분야 · 심사위원 구성
//   연습 모드: 질문 분야를 골라 그 분야만 연습할 수 있고(안 고르면 RFP 배점 기준), 심사위원을 바꿀 수 있습니다.
//   실전 모드: 분야는 고를 수 없고 RFP 평가 항목 배점 비율대로 출제, 심사위원만 바꿀 수 있습니다.
//   심사위원 자리(seat): { id, key: 분야, rank: 직책, stance: 우호도, avatarId: 얼굴 }
//   기본 5자리이지만 더하거나 뺄 수 있고, 얼굴은 무작위로 정해지며 바꿀 수 있습니다.
import { FACE_EX, FACE_IDS, neutralFace } from './faces.js'
import { portraitHtml } from './portraits.js'

export { FACE_IDS }
export const MAX_JUDGES = 10

export const MODES = {
  practice: { key: 'practice', label: '연습', long: '연습 모드' },
  real: { key: 'real', label: '실전', long: '실전 모드' },
}

// 심사위원 직책
export const RANKS = ['실무진', '팀장', '임원', '대학교수']
export const RANK_OF = {
  사업: '대학교수', 기술: '실무진', 수행: '팀장', 재무: '임원', 운영: '실무진',
  보안: '팀장', 도메인: '대학교수',
}
export function resolvedRank(seat, ranks = RANKS) {
  return seat.rank || (ranks.includes(RANK_OF[seat.key]) ? RANK_OF[seat.key] : ranks[0] || '')
}

// 예전 직책 이름 → 새 직책 (2026-11-23 확정: 실무진 · 팀장 · 임원 · 대학교수)
export const OLD_RANK = { '대학 교수': '대학교수', '발주기관 담당자': '팀장', '업계 전문가': '실무진', '연구기관 연구원': '대학교수', '팀장급': '팀장', 'C-level': '임원' }

// 신규 5개 대분야(사업·기술·수행·재무·운영) + 구(보안·도메인) 표시 호환
export const SUBS = {
  사업: ['필요성·목적', '대상·요구', '목표·성과', '범위·결과물'],
  기술: ['클라우드 아키텍처', '데이터 연계', 'AI 모델 운영', '보안 설계'], // 목업 예시. 실제는 서버가 RFP에서 3~6개 뽑아 줌(없으면 '기술 요구 검토')
  수행: ['인력·자원', '일정·절차', '책임·변경관리'],
  재무: ['사업비 산정', '비용누락·변동', '경제성·효과'],
  운영: ['인수·전환', '교육·활용', '유지·지원'],
  보안: ['정보보호 관리', '개인정보', '네트워크 보안', '인증 · 접근통제'],
  도메인: ['정책 · 제도', '업무 프로세스', '현장 적용'],
}
export const subsOf = (key) => SUBS[key] || []
export const SUB_ALL = '분야 전체'

export function normalizeSubs(seat) {
  if (Array.isArray(seat?.subs)) {
    return [...new Set(seat.subs.map((x) => String(x || '').trim()).filter(Boolean))]
  }
  if (typeof seat?.sub === 'string' && seat.sub.trim()) {
    return [...new Set(seat.sub.split(',').map((x) => x.trim()).filter(Boolean))]
  }
  return []
}
export const subsKey = (seat) => JSON.stringify(normalizeSubs(seat).sort())

// 우호도: 질문의 세기와 꼬리질문 · 끼어들기 횟수를 바꿉니다. 채점 기준은 바꾸지 않습니다.
export const STANCES = [
  { code: 'FRIENDLY', level: 0, k: '우호', key: 'friendly', d: '확인 위주로 묻고, 꼬리질문이 적음' },
  { code: 'NEUTRAL', level: 1, k: '중립', key: 'neutral', d: '평가 기준대로 묻는 기본값' },
  { code: 'CHALLENGING', level: 2, k: '공격', key: 'hostile', d: '약점을 파고들고, 꼬리질문 · 끼어들기가 많음' },
]
// 개발 시드 DEV_SEED는 중립. 원본 코드는 서버 선택지 대조와 기록 비교를 위해 보존한다.
export function affinityCodeOf(seat) {
  return seat?.affinityCode || STANCES.find(option => option.k === seat?.stance)?.code
}

export function affinityOf(seat) {
  const code = affinityCodeOf(seat)
  const known = STANCES.find(option => option.code === code)
  const style = known ?? (code === 'HOSTILE' ? STANCES[2] : STANCES[1])
  return { code, key: style.key, level: style.level, k: seat?.stance || style.k }
}

export function selectAffinity(seat, option) {
  seat.affinityCode = option.code
  seat.stance = option.k
}

let sid = 0
export const newSeatId = () => 's' + Date.now().toString(36) + (sid++)
// 얼굴 무작위: 이미 쓴 얼굴은 되도록 피함
export function randomFace(used = []) {
  const free = FACE_IDS.filter((f) => !used.includes(f))
  const pool = free.length ? free : FACE_IDS
  return pool[Math.floor(Math.random() * pool.length)]
}
export function shuffleFaces(panel) {
  const used = []
  for (const j of panel) { j.avatarId = randomFace(used); used.push(j.avatarId) }
  return panel
}
export const newSeat = (key, used = []) => {
  const first = subsOf(key)[0]
  return { id: newSeatId(), key, sub: first || '', subs: first ? [first] : [], rank: RANK_OF[key] || RANKS[0], stance: '중립', affinityCode: 'NEUTRAL', avatarId: randomFace(used) }
}
export const defaultPanel = (tpl) => shuffleFaces(tpl.judges.map((j) => {
  const first = subsOf(j.key)[0]
  return { id: newSeatId(), key: j.key, sub: first || '', subs: first ? [first] : [], rank: RANK_OF[j.key] || RANKS[0], stance: '중립', affinityCode: 'NEUTRAL' }
}))
// 예전 기록(얼굴 · id 없음)도 그릴 수 있게
//   얼굴은 프론트가 그림: 서버는 아바타 id만 주고, 표정은 우호도에 맞춤(우호 웃음 · 중립 보통 · 공격 정색).
//   우호도가 없는 곳(프로필 고르기)은 보통 표정. 모르는 id 는 회색 기본 얼굴
export const faceSvg = (seat) => {
  const id = seat.avatarId ?? seat.face ?? seat.key
  if (!Object.hasOwn(FACE_EX, id)) return neutralFace
  const key = affinityOf(seat).key
  const ex = key === 'friendly' || key === 'hostile' ? key : 'neutral'
  return portraitHtml(id, ex) || FACE_EX[id][ex] // 사진 초상화가 있으면 사진 (lib/portraits.js)
}
// 같은 분야 위원이 여럿이면 '기술 위원 2'
export function seatName(panel, seat) {
  const same = panel.filter((j) => j.key === seat.key)
  return `${seat.key} 위원${same.length > 1 ? ' ' + (same.indexOf(seat) + 1) : ''}`
}
// 화면 표기: '재무 위원 (대학교수)' (세부분야는 그 아래 줄에 따로)
export const withRank = (name, j) => (j?.rank ? `${name} (${j.rank})` : name)
// 질문하는 자리: 그 분야 위원(여럿이면 첫 번째). 없으면 첫 자리가 대신 묻습니다.
export const askerIndex = (panel, key) => Math.max(0, panel.findIndex((j) => j.key === key))

// 질문 분야 = 심사위원 담당 분야
export const categories = (tpl) => tpl.judges.map((j) => ({ key: j.key, label: j.key, field: j.field }))

// 질문 강도: 심사위원 우호도 평균. 회차끼리 점수를 비교할 때 함께 봅니다.
export function intensity(panel) {
  if (!panel?.length) return { v: 1, label: '보통', key: 'mid' }
  const v = panel.reduce((s, j) => s + affinityOf(j).level, 0) / panel.length
  return v < 0.75 ? { v, label: '낮음', key: 'low' } : v > 1.25 ? { v, label: '높음', key: 'high' } : { v, label: '보통', key: 'mid' }
}

export function stanceCount(panel) {
  const counts = new Map()
  for (const seat of panel) {
    const option = affinityOf(seat)
    if (!counts.has(option.code)) counts.set(option.code, { ...option, n: 0 })
    counts.get(option.code).n++
  }
  return [...counts.values()].sort((a, b) => a.level - b.level)
}
export const panelText = (panel) => stanceCount(panel).map((s) => `${s.k} ${s.n}`).join(' · ')
// 완전히 같은 심사위원: 분야 · 세부분야 · 직책 · 우호도 · 성별이 모두 같음 (얼굴 그림은 달라도 같은 위원으로 봄)
//   genderOf(avatarId): 얼굴의 성별
export const sameJudge = (a, b, genderOf, ranks = RANKS) => a.key === b.key && subsKey(a) === subsKey(b) && resolvedRank(a, ranks) === resolvedRank(b, ranks) &&
  (affinityCodeOf(a) ?? a.stance) === (affinityCodeOf(b) ?? b.stance) && genderOf(a.avatarId) === genderOf(b.avatarId)
export function presetRosterKey(panel) {
  const members = panel.map(seat => JSON.stringify([
    seat.key, normalizeSubs(seat).sort(), resolvedRank(seat), affinityCodeOf(seat) ?? seat.stance, seat.avatarId,
  ]))
  return JSON.stringify(members.sort())
}

export function deduplicatePresetLibrary(library) {
  const seen = new Set()
  return [...library].sort((a, b) => b.at - a.at).filter(entry => {
    if (entry.ownerHidden) return true
    const key = JSON.stringify([entry.ownerEmail, presetRosterKey(entry.panel)])
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

// 기록 비교용: 얼굴 · id는 빼고 분야 · 직책 · 우호도만
const sig = (x) => JSON.stringify([x.cats, x.panel.map((j) => [j.key, subsKey(j), j.rank, affinityCodeOf(j) ?? j.stance])])
export const sameSetup = (a, b) => sig(a) === sig(b)
