// 펼침 목록 폭: 가장 긴 항목 글자가 한 줄에 다 들어가게 (가로 스크롤 대신 목록이 넓어짐).
//   최소는 버튼 폭(또는 min), 최대는 화면 폭 - 16px. 화면보다 길면 항목 안에서 줄바꿈
let cv = null
export function listWidth(btn, texts, { min = 140, extra = 30 } = {}) {
  const r = btn.getBoundingClientRect()
  const cs = getComputedStyle(btn)
  cv = cv || document.createElement('canvas')
  const ctx = cv.getContext('2d')
  ctx.font = `700 13px ${cs.fontFamily}` // 고른 항목은 굵게 → 굵은 글자 기준
  const text = Math.max(0, ...texts.map((t) => ctx.measureText(String(t ?? '')).width))
  const w = Math.min(Math.max(r.width, min, Math.ceil(text) + extra), window.innerWidth - 16)
  return { r, w, left: Math.max(8, Math.min(r.left, window.innerWidth - w - 8)) }
}
