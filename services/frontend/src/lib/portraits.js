// 심사위원 사진 초상화 (사진처럼 실제 같은 얼굴). 입 모양 움직임 없이 표정만 바꿔 보여 줌.
//   파일 자리: public/avatars/{아바타 id}-{표정}.jpg   예) m1-neutral.jpg · m1-friendly.jpg · m1-hostile.jpg
//   아바타 id: m1~m8(남) · f1~f8(여). 표정: friendly(우호) · neutral(중립) · hostile(공격)
//   ※ 반드시 이미지 생성 AI로 만든 '가상 인물'만 (실존 인물 사진 금지). 정사각형 · 어깨 위 정면 · 같은 조명 · 배경 통일 권장
//   사진을 넣으면 아래 AVAIL에 그 id와 있는 표정을 적음 → 그 위원은 그림 대신 사진 (적지 않은 위원은 지금 그림 그대로)
//   어떤 표정 사진이 없으면: 중립 사진 → 그것도 없으면 있는 사진 아무거나
// 11/30: 남 8 · 여 8명 × 표정 3개 = 48장 모두 있음
const ALL = ['friendly', 'neutral', 'hostile']
export const AVAIL = Object.fromEntries(['m', 'f'].flatMap((g) => [1, 2, 3, 4, 5, 6, 7, 8].map((n) => [g + n, ALL])))

export function portraitHtml(id, ex) {
  const has = AVAIL[id]
  if (!has?.length) return null
  const e = has.includes(ex) ? ex : has.includes('neutral') ? 'neutral' : has[0]
  // 한 파일 html(build:single)은 사진을 파일 안에 넣어 둠(window.__PTSD_AVATARS). 그 밖에는 public/avatars
  const src = globalThis.__PTSD_AVATARS?.[`${id}-${e}`] || `${import.meta.env?.BASE_URL ?? '/'}avatars/${id}-${e}.jpg`
  return `<img src="${src}" alt="" style="width:100%;height:100%;object-fit:cover;display:block" draggable="false">`
}
