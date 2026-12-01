// 가상 심사위원 초상 (SVG). 실제 인물이 아닌 그림입니다.
//   얼굴마다 성별 · 나이대가 정해져 있고, 나중에 음성팩과 이어 붙입니다(성별 = 목소리).
//   작게 보여도 구별되도록 얼굴마다 배경색 · 머리 모양 · 머리색이 다릅니다.
//   (예전 얼굴은 턱 그림자가 수염처럼 보여서 뺐습니다.)
let fid = 0
const HAIR = {
  // 남성
  short: { front: 'M40 49 C37 27 51 21 61 21 C74 21 84 29 80 49 C79 40 73 33 60 33 C49 33 42 40 40 49Z' },
  part: { front: 'M40 51 C36 28 48 20 60 20 C75 20 86 29 80 51 C79 42 76 36 71 33 C62 39 49 37 43 39 C41 43 40 47 40 51Z' },
  crop: { front: 'M41 46 C40 30 50 24 60 24 C71 24 80 30 79 46 C76 38 70 34 60 34 C50 34 44 38 41 46Z' },
  swept: { front: 'M40 49 C35 26 52 17 67 20 C81 23 87 34 80 49 C78 39 71 32 57 32 C49 33 43 40 40 49Z' },
  curly: { front: 'M40 48 C37 30 46 22 54 22 C57 18 66 18 69 22 C78 23 84 31 80 48 C78 40 72 34 60 34 C50 34 43 40 40 48Z', dots: [[44, 33, 6], [51, 26, 6], [60, 24, 6.5], [69, 26, 6], [76, 33, 6]] },
  thin: { side: true },
  // 한국식: 이마를 덮는 댄디컷 · 쉼표머리(앞머리 끝이 살짝 말림) · 가르마 펌
  dandy: { front: 'M39 51 C34 26 50 18 62 19 C77 20 87 30 81 51 C80 45 78 41 75 39 C69 44 58 46 50 44 C46 43 42 46 39 51Z' },
  comma: { front: 'M39 51 C34 25 52 17 64 19 C78 21 87 32 81 51 C79 44 76 40 72 38 C70 44 64 47 58 46 C61 43 62 40 61 38 C55 41 47 43 39 51Z' },
  perm: { front: 'M39 52 C33 27 48 17 61 18 C77 19 88 30 81 52 C80 44 77 38 72 35 C67 37 62 37 58 34 C53 39 46 42 39 52Z' },
  // 여성
  bob: { back: 'M36 50 C34 22 86 22 84 50 L86 78 C78 82 70 80 68 76 L52 76 C50 80 42 82 34 78 Z', front: 'M40 50 C40 30 52 25 62 25 C75 26 82 35 80 50 C75 41 66 36 57 37 C49 38 43 43 40 50Z' },
  bun: { back: 'M60 15 m-10 0 a10 9 0 1 0 20 0 a10 9 0 1 0 -20 0', front: 'M40 52 C38 30 50 23 61 23 C74 23 83 31 80 52 C78 42 72 34 60 34 C50 34 43 41 40 52Z' },
  long: { back: 'M35 48 C33 21 87 21 85 48 L89 100 C81 104 73 101 71 94 L49 94 C47 101 39 104 31 100 Z', front: 'M40 52 C39 30 50 24 60 24 C72 24 82 31 80 52 C78 41 70 35 58 36 C50 38 44 44 40 52Z' },
  wave: { back: 'M34 50 C30 23 90 23 86 50 C91 62 84 72 89 84 C81 92 72 88 70 82 L50 82 C48 88 39 92 31 84 C36 72 29 62 34 50Z', front: 'M40 50 C40 30 52 25 62 25 C75 26 82 35 80 50 C75 41 66 36 57 37 C49 38 43 43 40 50Z' },
  pony: { back: 'M77 30 C93 33 96 60 87 80 C85 62 83 46 75 38Z', front: 'M40 52 C38 30 50 23 61 23 C74 23 83 31 80 52 C78 42 72 34 60 34 C50 34 43 41 40 52Z' },
  // 여성 한국식: 시스루뱅 긴머리 · 시스루뱅 단발
  seethru: { back: 'M35 48 C33 21 87 21 85 48 L88 100 C80 104 72 101 70 94 L50 94 C48 101 40 104 32 100 Z', front: 'M40 50 C38 29 50 23 61 23 C74 23 83 31 80 50 C79 44 77 41 75 39 C74 43 72 45 70 46 C70 43 68 41 66 40 C65 43 63 45 60 46 C60 43 58 41 56 40 C55 43 53 45 50 46 C50 43 48 41 46 41 C44 44 42 47 40 50Z' },
  seebob: { back: 'M36 50 C34 22 86 22 84 50 L85 76 C78 80 71 79 69 75 L51 75 C49 79 42 80 35 76 Z', front: 'M40 50 C38 29 50 23 61 23 C74 23 83 31 80 50 C79 44 77 41 75 39 C74 43 72 45 70 46 C70 43 68 41 66 40 C65 43 63 45 60 46 C60 43 58 41 56 40 C55 43 53 45 50 46 C50 43 48 41 46 41 C44 44 42 47 40 50Z' },
  // 중년 여성 짧은 볼륨 파마 · 어깨 길이 레이어드컷(옆머리를 귀 뒤로) · 남성 2:8 가르마(윗머리 볼륨)
  shortperm: { back: 'M33 54 C29 28 46 17 60 17 C76 17 91 28 87 54 C88 62 84 68 80 70 L40 70 C36 68 32 62 33 54Z', front: 'M40 50 C38 32 48 25 60 25 C72 25 82 32 80 50 C77 41 70 36 60 36 C50 36 43 41 40 50Z', dots: [[40, 40, 6], [46, 30, 6.5], [55, 24, 7], [66, 24, 7], [75, 30, 6.5], [80, 40, 6]] },
  layered: { back: 'M35 48 C33 21 87 21 85 48 L86 84 C80 88 73 86 71 82 L49 82 C47 86 40 88 34 84 Z', front: 'M40 52 C38 29 51 22 63 23 C76 24 84 33 80 50 C76 43 70 38 64 37 C58 42 48 45 40 52Z' },
  twoeight: { front: 'M40 50 C36 27 50 18 63 19 C78 20 87 31 81 50 C80 43 78 38 75 35 C68 36 60 35 54 31 C52 36 46 40 42 44 C41 46 40 48 40 50Z' },
  pixie: { front: 'M39 51 C35 28 50 20 62 21 C77 22 85 32 80 49 C76 40 70 35 63 34 C57 40 47 42 39 51Z' },
}

// 색 밝기 조절 (#rrggbb, amt: -1 어둡게 ~ 1 밝게) — 음영용
function shade(hex, amt) {
  const n = parseInt(hex.slice(1), 16)
  const ch = (v) => Math.round(amt < 0 ? v * (1 + amt) : v + (255 - v) * amt)
  return '#' + [n >> 16, (n >> 8) & 255, n & 255].map((v) => ch(v).toString(16).padStart(2, '0')).join('')
}
// ex: 표정 = 우호도. friendly 웃음 · neutral 보통 · hostile 정색(눈썹 안쪽이 내려가고 입꼬리가 처짐)
function face({ g, skin, hair, style, suit, bg, glasses, tie, shirt = '#eef0f4', lines = false, lips }, ex = 'neutral') {
  const k = ++fid
  const h = HAIR[style]
  const back = h.back ? `<path d="${h.back}" fill="${hair}"/>` : ''
  let front = h.front ? `<path d="${h.front}" fill="${hair}"/>` : ''
  if (h.dots) front += h.dots.map(([x, y, r]) => `<circle cx="${x}" cy="${y}" r="${r}" fill="${hair}"/>`).join('')
  if (h.side) front = `<path d="M39 56 C38 44 40 37 44 34 L45 50 Z" fill="${hair}"/><path d="M81 56 C82 44 80 37 76 34 L75 50 Z" fill="${hair}"/>` +
    `<path d="M46 30 C54 26 66 26 74 30" stroke="${hair}" stroke-width="3" fill="none" opacity=".55"/>`
  const gl = glasses
    ? `<g fill="none" stroke="${glasses}" stroke-width="1.8"><rect x="44.5" y="48.5" width="12.5" height="9" rx="2.5"/><rect x="63" y="48.5" width="12.5" height="9" rx="2.5"/><path d="M57 52 L63 52"/></g>`
    : ''
  const tt = tie ? `<path d="M58 85 L62 85 L63.5 104 L60 109 L56.5 104Z" fill="${tie}"/>` : ''
  const ln = lines ? '<g stroke="#00000022" stroke-width="1.2" fill="none"><path d="M51 38 L69 38"/><path d="M53 41.5 L67 41.5"/></g>' : ''
  const brow = g === '여' ? 1.6 : 2.4
  const browC = lines ? '#6b6670' : '#2b2733'
  const mc = g === '여' ? lips || '#b4545e' : '#5a3f3a'
  const MOUTH = {
    friendly: 'M54.5 64.2 C57.5 68.6 62.5 68.6 65.5 64.2',
    neutral: 'M55.5 65.6 C58.5 66.2 61.5 66.2 64.5 65.6',
    hostile: 'M55.5 67 C58 64.9 62 64.9 64.5 67',
  }
  const BROW = {
    friendly: ['M46 45.4 Q50.5 43.4 55 44.8', 'M65 44.8 Q69.5 43.4 74 45.4'],
    neutral: ['M46 46 L55 45.5', 'M65 45.5 L74 46'],
    hostile: ['M46 44.3 L55 47.2', 'M65 47.2 L74 44.3'],
  }
  const mouth = `<path d="${MOUTH[ex] || MOUTH.neutral}" stroke="${mc}" stroke-width="${g === '여' ? 2 : 1.9}" fill="none" stroke-linecap="round" opacity="${g === '여' ? 1 : .8}"/>`
  const [bl, br] = BROW[ex] || BROW.neutral
  // 눈: 또렷하게 뜬 눈(동그란 눈동자 + 반짝임). 표정은 눈썹 · 입으로만 (눈을 가늘게 그리지 않음)
  const eyes = '<g fill="#26222e"><ellipse cx="50.5" cy="52.6" rx="2.5" ry="2.9"/><ellipse cx="69.5" cy="52.6" rx="2.5" ry="2.9"/></g><g fill="#fff"><circle cx="51.4" cy="51.5" r=".9"/><circle cx="70.4" cy="51.5" r=".9"/></g>'
  // 여성: 둥근 목선 블라우스, 남성: V넥 셔츠 + 재킷
  const top = g === '여'
    ? `<path d="M4 124 C8 93 30 81 60 81 C90 81 112 93 116 124Z" fill="${suit}"/><path d="M49 81 L60 99 L71 81Z" fill="${shirt}"/>
<path d="M49 81 L60 99 L53 106 L42 86Z" fill="${suit}"/><path d="M71 81 L60 99 L67 106 L78 86Z" fill="${suit}"/><path d="M49 81 L60 99 L53 106 L42 86Z" fill="#ffffff14"/>`
    : `<path d="M4 124 C8 93 30 81 60 81 C90 81 112 93 116 124Z" fill="${suit}"/><path d="M48 81 L60 102 L72 81Z" fill="${shirt}"/>${tt}
<path d="M48 81 L60 102 L51 109 L40 86Z" fill="${suit}"/><path d="M72 81 L60 102 L69 109 L80 86Z" fill="${suit}"/><path d="M48 81 L60 102 L51 109 L40 86Z" fill="#ffffff14"/>`
  // 사실감: 빛이 위 왼쪽에서 오는 음영 (피부 · 머리 · 옷), 턱 아래 그림자
  const defs = `<clipPath id="fc${k}"><circle cx="60" cy="60" r="60"/></clipPath>`
    + `<radialGradient id="sk${k}" cx="42%" cy="38%" r="70%"><stop offset="0" stop-color="${shade(skin, .18)}"/><stop offset=".65" stop-color="${skin}"/><stop offset="1" stop-color="${shade(skin, -.16)}"/></radialGradient>`
    + `<linearGradient id="hr${k}" x1="0" y1="0" x2=".6" y2="1"><stop offset="0" stop-color="${shade(hair, .22)}"/><stop offset=".45" stop-color="${hair}"/><stop offset="1" stop-color="${shade(hair, -.25)}"/></linearGradient>`
    + `<linearGradient id="st${k}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="${shade(suit, .12)}"/><stop offset="1" stop-color="${shade(suit, -.2)}"/></linearGradient>`
    + `<radialGradient id="bg${k}" cx="50%" cy="35%" r="75%"><stop offset="0" stop-color="${shade(bg, .35)}"/><stop offset="1" stop-color="${shade(bg, -.06)}"/></radialGradient>`
  const S = `url(#sk${k})`, H = `url(#hr${k})`
  return `<svg viewBox="0 0 120 120" width="100%" height="100%"><defs>${defs}</defs>
<g clip-path="url(#fc${k})"><rect width="120" height="120" fill="url(#bg${k})"/>${back.replaceAll(`fill="${hair}"`, `fill="${H}"`)}${top.replace(`fill="${suit}"`, `fill="url(#st${k})"`)}
<rect x="52.5" y="64" width="15" height="19" rx="5" fill="${shade(skin, -.12)}"/>
<path d="M52.5 70 Q60 76 67.5 70 V74 Q60 80 52.5 74Z" fill="#00000018"/>
<ellipse cx="41.5" cy="54" rx="3.4" ry="4.8" fill="${shade(skin, -.06)}"/><ellipse cx="78.5" cy="54" rx="3.4" ry="4.8" fill="${shade(skin, -.06)}"/>
<path d="M41 50 C41 33 49 27 60 27 C71 27 79 33 79 50 C79 60 70 72 60 74 C50 72 41 60 41 50Z" fill="${S}"/>${front.replaceAll(`fill="${hair}"`, `fill="${H}"`)}${ln}
<g stroke="${browC}" stroke-width="${brow}" stroke-linecap="round" fill="none"><path d="${bl}"/><path d="${br}"/></g>
<ellipse cx="48" cy="60" rx="3.6" ry="2" fill="#f08a8a" opacity=".28"/><ellipse cx="72" cy="60" rx="3.6" ry="2" fill="#f08a8a" opacity=".28"/>
${eyes}
<path d="M60 55 L59 60.5 L61 60.5" stroke="#0000002a" stroke-width="1.3" fill="none" stroke-linecap="round"/>
${mouth}${gl}</g></svg>`
}

// id: { 성별, 나이대, 그림 }
const LIST = [
  ['m1', '남', '중년', { skin: '#f1d0b2', hair: '#1c1a20', style: 'twoeight', suit: '#2f3542', bg: '#dbe4f3', glasses: '#2b2733', shirt: '#f4f5f8', tie: '#2c3f72' }],
  ['m2', '남', '장년', { skin: '#efcaa8', hair: '#8e8b96', style: 'part', suit: '#232b45', bg: '#efe2d3', glasses: '#2b2733', tie: '#5c2333', lines: true, shirt: '#f4f5f8' }],
  ['m3', '남', '청년', { skin: '#f6dcc4', hair: '#1f1b1d', style: 'dandy', suit: '#1f2f50', bg: '#d6eee2', shirt: '#f4f5f8', tie: '#2c3f72' }],
  ['m4', '남', '중년', { skin: '#efcaa8', hair: '#24202a', style: 'perm', suit: '#30283f', bg: '#e6ddf5', shirt: '#f4f5f8', tie: '#3e2f58' }],
  ['m5', '남', '청년', { skin: '#f4d6bc', hair: '#2a2220', style: 'comma', suit: '#3a3f4a', bg: '#f3ebcd', shirt: '#f4f5f8' }],
  ['m6', '남', '장년', { skin: '#ecc5a2', hair: '#c9c6cf', style: 'crop', suit: '#2f3a40', bg: '#d4e8ef', glasses: '#4a4550', lines: true, tie: '#3a4a52', shirt: '#f4f5f8' }],
  ['m7', '남', '중년', { skin: '#eac19d', hair: '#141217', style: 'short', suit: '#26303f', bg: '#f2d9d9', shirt: '#f4f5f8', tie: '#5c2333' }],
  ['m8', '남', '청년', { skin: '#f6dcc4', hair: '#2e2420', style: 'dandy', suit: '#2d4a3e', bg: '#e5e5e8', glasses: '#2b2733', shirt: '#f4f5f8' }],
  ['f1', '여', '중년', { skin: '#f4d6bc', hair: '#16141b', style: 'bob', suit: '#26242f', bg: '#f4dbe5', shirt: '#f6f4f2' }],
  ['f2', '여', '장년', { skin: '#efcaa8', hair: '#3a3438', style: 'shortperm', suit: '#5e5446', bg: '#e2eedb', glasses: '#4a4550', lines: true, shirt: '#f6f4f2' }],
  ['f3', '여', '청년', { skin: '#f8e0ca', hair: '#1e1715', style: 'seethru', suit: '#3a3f58', bg: '#dce6f7', shirt: '#f6f4f2' }],
  ['f4', '여', '중년', { skin: '#f1d0b2', hair: '#3e2a20', style: 'wave', suit: '#6a2e45', bg: '#f6e4d2', lips: '#c25a66', shirt: '#f6f4f2' }],
  ['f5', '여', '청년', { skin: '#f6dcc4', hair: '#1a1719', style: 'layered', suit: '#1f3b4d', bg: '#d8efeb', lips: '#d06a72', shirt: '#f6f4f2' }],
  ['f6', '여', '장년', { skin: '#efcaa8', hair: '#6b6670', style: 'pixie', suit: '#3b2f4f', bg: '#e9e2f6', glasses: '#4a4550', lines: true, shirt: '#f6f4f2' }],
  ['f7', '여', '중년', { skin: '#eec7a6', hair: '#1b1716', style: 'layered', suit: '#2f4a3a', bg: '#f1ead3', shirt: '#f6f4f2' }],
  ['f8', '여', '청년', { skin: '#f8e0ca', hair: '#33241c', style: 'seebob', suit: '#4b3b6b', bg: '#f6dcdc', glasses: '#2b2733', lips: '#d06a72', shirt: '#f6f4f2' }],
]

export const FACE = {} // 보통 표정 (프로필 고르기 · 파일로 꺼낼 때)
export const FACE_EX = {} // 표정별: FACE_EX[id].friendly · neutral · hostile
export const FACE_META = {}
for (const [id, genderLabel, age, options] of LIST) {
  FACE_EX[id] = Object.fromEntries(['friendly', 'neutral', 'hostile'].map((ex) => [ex, face({ g: genderLabel, ...options }, ex)]))
  FACE[id] = FACE_EX[id].neutral
  FACE_META[id] = { genderLabel, age }
}
export const FACE_IDS = LIST.map((x) => x[0])
// 예전 기록에 남은 얼굴 이름(분야 이름)도 그릴 수 있게
const OLD = { 재무: 'm2', 기술: 'm1', 수행: 'f1', 사업: 'f2', 보안: 'f1', 도메인: 'f2', 운영: 'm4', 인프라: 'm6', 사업관리: 'm8' }
for (const [o, n] of Object.entries(OLD)) { FACE[o] = FACE[n]; FACE_EX[o] = FACE_EX[n] }

export const neutralFace = '<svg viewBox="0 0 48 48" aria-hidden="true"><rect width="48" height="48" fill="#e5e7eb"/><circle cx="24" cy="18" r="8" fill="#8792a2"/><ellipse cx="24" cy="45" rx="17" ry="15" fill="#8792a2"/></svg>'
export const legacyAvatarId = id => Object.hasOwn(OLD, id) ? OLD[id] : id
