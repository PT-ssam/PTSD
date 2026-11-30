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
  // 여성
  bob: { back: 'M36 50 C34 22 86 22 84 50 L86 78 C78 82 70 80 68 76 L52 76 C50 80 42 82 34 78 Z', front: 'M40 50 C40 30 52 25 62 25 C75 26 82 35 80 50 C75 41 66 36 57 37 C49 38 43 43 40 50Z' },
  bun: { back: 'M60 15 m-10 0 a10 9 0 1 0 20 0 a10 9 0 1 0 -20 0', front: 'M40 52 C38 30 50 23 61 23 C74 23 83 31 80 52 C78 42 72 34 60 34 C50 34 43 41 40 52Z' },
  long: { back: 'M35 48 C33 21 87 21 85 48 L89 100 C81 104 73 101 71 94 L49 94 C47 101 39 104 31 100 Z', front: 'M40 52 C39 30 50 24 60 24 C72 24 82 31 80 52 C78 41 70 35 58 36 C50 38 44 44 40 52Z' },
  wave: { back: 'M34 50 C30 23 90 23 86 50 C91 62 84 72 89 84 C81 92 72 88 70 82 L50 82 C48 88 39 92 31 84 C36 72 29 62 34 50Z', front: 'M40 50 C40 30 52 25 62 25 C75 26 82 35 80 50 C75 41 66 36 57 37 C49 38 43 43 40 50Z' },
  pony: { back: 'M77 30 C93 33 96 60 87 80 C85 62 83 46 75 38Z', front: 'M40 52 C38 30 50 23 61 23 C74 23 83 31 80 52 C78 42 72 34 60 34 C50 34 43 41 40 52Z' },
  pixie: { front: 'M39 51 C35 28 50 20 62 21 C77 22 85 32 80 49 C76 40 70 35 63 34 C57 40 47 42 39 51Z' },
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
  // 여성: 둥근 목선 블라우스, 남성: V넥 셔츠 + 재킷
  const top = g === '여'
    ? `<path d="M4 124 C8 93 30 81 60 81 C90 81 112 93 116 124Z" fill="${suit}"/><path d="M47 81 C50 92 70 92 73 81Z" fill="${shirt}"/>`
    : `<path d="M4 124 C8 93 30 81 60 81 C90 81 112 93 116 124Z" fill="${suit}"/><path d="M48 81 L60 102 L72 81Z" fill="${shirt}"/>${tt}
<path d="M48 81 L60 102 L51 109 L40 86Z" fill="${suit}"/><path d="M72 81 L60 102 L69 109 L80 86Z" fill="${suit}"/><path d="M48 81 L60 102 L51 109 L40 86Z" fill="#ffffff14"/>`
  return `<svg viewBox="0 0 120 120" width="100%" height="100%"><defs><clipPath id="fc${k}"><circle cx="60" cy="60" r="60"/></clipPath></defs>
<g clip-path="url(#fc${k})"><rect width="120" height="120" fill="${bg}"/>${back}${top}
<rect x="52.5" y="64" width="15" height="19" rx="5" fill="${skin}"/>
<ellipse cx="41" cy="54" rx="4" ry="5.5" fill="${skin}"/><ellipse cx="79" cy="54" rx="4" ry="5.5" fill="${skin}"/>
<path d="M41 50 C41 33 49 27 60 27 C71 27 79 33 79 50 C79 63 71 73 60 73 C49 73 41 63 41 50Z" fill="${skin}"/>${front}${ln}
<g stroke="${browC}" stroke-width="${brow}" stroke-linecap="round" fill="none"><path d="${bl}"/><path d="${br}"/></g>
<g fill="#26222e"><ellipse cx="50.5" cy="52.5" rx="2.1" ry="1.7"/><ellipse cx="69.5" cy="52.5" rx="2.1" ry="1.7"/></g>
<path d="M60 54 L58.5 61 L61.5 61" stroke="#0000002e" stroke-width="1.4" fill="none" stroke-linecap="round"/>
${mouth}${gl}</g></svg>`
}

// id: { 성별, 나이대, 그림 }
const LIST = [
  ['m1', '남', '중년', { skin: '#e3b892', hair: '#1b1920', style: 'short', suit: '#3c414d', bg: '#dbe4f3', glasses: '#2b2733', shirt: '#dfe3ea' }],
  ['m2', '남', '장년', { skin: '#e9c3a0', hair: '#9a97a3', style: 'thin', suit: '#232b45', bg: '#efe2d3', glasses: '#2b2733', tie: '#5c2333', lines: true }],
  ['m3', '남', '청년', { skin: '#f0cfae', hair: '#2a1f1a', style: 'swept', suit: '#1f2f50', bg: '#d6eee2', tie: '#2c3f72' }],
  ['m4', '남', '중년', { skin: '#ddb08a', hair: '#24202a', style: 'part', suit: '#30283f', bg: '#e6ddf5', tie: '#3e2f58' }],
  ['m5', '남', '청년', { skin: '#e6bc95', hair: '#3b2a22', style: 'curly', suit: '#4a4f3c', bg: '#f3ebcd' }],
  ['m6', '남', '장년', { skin: '#d9a882', hair: '#d4d1d9', style: 'crop', suit: '#2f3a40', bg: '#d4e8ef', glasses: '#4a4550', lines: true, tie: '#3a4a52' }],
  ['m7', '남', '중년', { skin: '#c99a74', hair: '#141217', style: 'crop', suit: '#5a2f2f', bg: '#f2d9d9', tie: '#2a1a1a' }],
  ['m8', '남', '청년', { skin: '#efcaa8', hair: '#6b4a2e', style: 'part', suit: '#2d4a3e', bg: '#e5e5e8', glasses: '#2b2733' }],
  ['f1', '여', '중년', { skin: '#efcaa8', hair: '#16141b', style: 'bob', suit: '#26242f', bg: '#f4dbe5' }],
  ['f2', '여', '장년', { skin: '#e6bc95', hair: '#aba7b1', style: 'bun', suit: '#5e5446', bg: '#e2eedb', glasses: '#4a4550', lines: true, shirt: '#f1ede6' }],
  ['f3', '여', '청년', { skin: '#f2d2b4', hair: '#2b1d16', style: 'long', suit: '#3a3f58', bg: '#dce6f7' }],
  ['f4', '여', '중년', { skin: '#e3b892', hair: '#5a3a26', style: 'wave', suit: '#6a2e45', bg: '#f6e4d2', lips: '#a8404e' }],
  ['f5', '여', '청년', { skin: '#f0cfae', hair: '#1a1719', style: 'pony', suit: '#1f3b4d', bg: '#d8efeb' }],
  ['f6', '여', '장년', { skin: '#e9c3a0', hair: '#d6d2da', style: 'pixie', suit: '#3b2f4f', bg: '#e9e2f6', glasses: '#4a4550', lines: true }],
  ['f7', '여', '중년', { skin: '#c99a74', hair: '#1b1716', style: 'bun', suit: '#2f4a3a', bg: '#f1ead3' }],
  ['f8', '여', '청년', { skin: '#efcaa8', hair: '#8a5a36', style: 'bob', suit: '#4b3b6b', bg: '#f6dcdc', glasses: '#2b2733' }],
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
const OLD = { 재무: 'm2', 기술: 'm1', 보안: 'f1', 도메인: 'f2', 운영: 'm4', 인프라: 'm6', 사업관리: 'm8' }
for (const [o, n] of Object.entries(OLD)) { FACE[o] = FACE[n]; FACE_EX[o] = FACE_EX[n] }

export const neutralFace = '<svg viewBox="0 0 48 48" aria-hidden="true"><rect width="48" height="48" fill="#e5e7eb"/><circle cx="24" cy="18" r="8" fill="#8792a2"/><ellipse cx="24" cy="45" rx="17" ry="15" fill="#8792a2"/></svg>'
export const legacyAvatarId = id => Object.hasOwn(OLD, id) ? OLD[id] : id
