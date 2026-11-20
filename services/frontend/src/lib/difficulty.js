// 질문 난이도 (절대 기준): 답이 제안서에 얼마나 잘 나와 있나 + 꼬리 질문이 붙나
//   쉬움   = 제안서에 답이 그대로 있음
//   보통   = 제안서 여러 곳을 모아야 답이 됨
//   어려움 = 제안서에 답이 없거나 약점을 찌름
//   꼬리 질문이 붙으면 한 단계 올림 (어려움이 최고)
//
// ※ 지금은 가상 데이터입니다. 실제로는 'RFP 대비 제안서 점검' 결과(충족 · 부분 충족 · 누락/불일치)로 evid 를 채웁니다.

export const LEVELS = [
  { key: 'easy', label: '쉬움' },
  { key: 'mid', label: '보통' },
  { key: 'hard', label: '어려움' },
]
const EVID_LV = { 있음: 0, 조합: 1, 없음: 2 }
export const EVID_TEXT = { 있음: '제안서에 답이 그대로 있음', 조합: '제안서 여러 곳을 모아야 함', 없음: '제안서에 답이 없음 · 약점 지적' }

// 가상: 질문 번호로 근거 위치를 고정 배정 (같은 질문은 항상 같은 결과, 쉬움·보통·어려움이 고루 나오게)
const CYCLE = ['있음', '조합', '있음', '없음', '조합', '있음']
function fakeEvid(q) {
  if (q.no) return CYCLE[(q.no - 1) % CYCLE.length]
  let h = 0
  for (const ch of q.title || q.text || '') h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return CYCLE[h % CYCLE.length]
}

export function difficulty(q) {
  const evid = q.evid || fakeEvid(q)
  const lv = Math.min(2, EVID_LV[evid] + (q.tail ? 1 : 0))
  return { ...LEVELS[lv], lv, evid, why: EVID_TEXT[evid] + (q.tail ? ' + 꼬리 질문' : '') }
}
