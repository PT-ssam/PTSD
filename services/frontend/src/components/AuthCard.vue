<!-- 로그인 · 회원가입 공통 틀: 배경 + 반으로 나눈 큰 카드(왼쪽 = 3D 로고 · 서비스 이름, 오른쪽 = 입력).
     배경으로 모드를 구분: 라이트 = 밝은 연보라, 다크 = 짙은 남보라. 카드는 두 모드 모두 흰색(밝은 색 그대로)
     배경 무늬: 로고(말풍선) 윤곽을 크고 옅게, 천천히 떠다님
     첫 등장(앱을 로그인 전 상태로 열 때): AuthIntro(발표 → 질의응답 → 피드백 → 수주)가 끝나면 배경 말풍선 · 카드가 나타남. 누르면 건너뜀 -->
<template>
  <div class="au" :class="{ intro }" @click="intro && endIntro()">
    <Transition name="ai-out"><AuthIntro v-if="intro" @done="endIntro" /></Transition>
    <div class="au-bg" aria-hidden="true">
      <svg v-for="(b, i) in shown" :key="i" class="bub" :class="b.k" viewBox="0 0 120 110" :style="{ ...place(b, i), animationDelay: delay(i) + 's', animationDuration: dur(i) + 's' }">
        <path :d="b.r ? BUB_R : BUB" />
      </svg>
    </div>
    <button type="button" class="au-thm" :aria-label="store.theme === 'dark' ? '라이트 모드로' : '다크 모드로'" @click="toggleTheme()"><Icon :n="store.theme === 'dark' ? 'sun' : 'moon'" :s="16" /></button>

    <div class="au-card">
      <div class="au-l">
        <!-- 로고: 천천히 떠 있고, 머리 위로 물음표가 차례로 톡톡 올라옴 -->
        <div class="au-lg">
          <div class="au-bot">
            <i v-for="k in 3" :key="k" class="q" :style="{ animationDelay: (k - 1) * 1.1 + 's' }">?</i>
            <MascotMark :size="104" :glass="store.theme === 'dark'" />
          </div>
          <div class="au-word"><b>PTSD</b><small class="en"><em>P</em>resentation <em>T</em>raining <em>S</em>imulation &amp; <em>D</em>ebriefing</small><small>제안 발표 질의응답 모의심사</small></div>
        </div>
      </div>
      <i class="au-div" aria-hidden="true" />
      <form class="au-r lgb" novalidate @submit.prevent="emit('submit')">
        <!-- 브라우저 안내: 맨 위 한 줄 (마이크 · 음성이 Chrome에서 가장 잘 동작). 어느 브라우저든 같은 문구 -->
        <p class="au-br"><Icon n="info" :s="12" :w="2.2" /><span>Chrome 사용을 권장합니다.</span></p>
        <slot />
      </form>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import AuthIntro from './AuthIntro.vue'
import MascotMark from './MascotMark.vue'
import Icon from './Icon.vue'
import { store, toggleTheme, ui } from '../lib/store'
const emit = defineEmits(['submit'])
// 첫 등장: 넓은 화면에서만. 움직임 줄이기 설정이면 생략
const canIntro = () => { try { return matchMedia('(min-width: 861px)').matches && !matchMedia('(prefers-reduced-motion: reduce)').matches } catch { return false } }
const intro = ref(ui.intro && canIntro())
ui.intro = false
const endIntro = () => { intro.value = false }
const BUB = 'M24 8 H96 A18 18 0 0 1 114 26 V66 A18 18 0 0 1 96 84 H40 Q32 92 25 98 Q20 102 20.5 96 L22 84 A18 18 0 0 1 6 66 V26 A18 18 0 0 1 24 8Z'
const BUB_R = 'M24 8 H96 A18 18 0 0 1 114 26 V66 A18 18 0 0 1 98 84 L99.5 96 Q100 102 95 98 Q88 92 80 84 H24 A18 18 0 0 1 6 66 V26 A18 18 0 0 1 24 8Z'
// 말풍선 배치: 화면을 칸으로 나눠 칸마다 하나씩 (칸 안에서만 흔들려서 어떤 화면 비율에서도 서로 겹치지 않음)
//   넓은 화면 가로 4 × 세로 3(12개), 태블릿 3 × 3(9개), 폰 2 × 3(6개: 작은 화면에 너무 많지 않게)
//   크기는 넓은 화면에서 s × 2.6px, 좁으면 칸 크기에 맞춰 줄어듦. jx · jy: 칸 안 위치(0~1)
const vw = ref(window.innerWidth)
const onResize = () => { vw.value = window.innerWidth }
onMounted(() => window.addEventListener('resize', onResize))
onBeforeUnmount(() => window.removeEventListener('resize', onResize))
const grid = computed(() => (vw.value < 720 ? [2, 3] : vw.value < 1024 ? [3, 3] : [4, 3]))
const shown = computed(() => BUBBLES.slice(0, grid.value[0] * grid.value[1]))
const place = (b, i) => {
  const [COLS, ROWS] = grid.value
  const w = `min(${b.s * 2.6}px, ${COLS === 2 ? 28 : 100 / COLS - 6}vw, ${100 / ROWS - 9}vh)` // 폰은 칸보다 작게(28vw)
  const c = i % COLS, r = Math.floor(i / COLS)
  if (COLS === 2 && i === 1) b = { ...b, jx: 0.15, jy: 0.75 } // 폰: 오른쪽 위 테마 버튼과 겹치지 않게
  return {
    '--w': w, width: 'var(--w)',
    left: `calc(${(c * 100) / COLS}vw + 6px + ${b.jx} * (${100 / COLS}vw - var(--w) - 12px))`,
    top: `calc(${(r * 100) / ROWS}vh + 14px + ${b.jy} * (${100 / ROWS}vh - var(--w) * .92 - 28px))`,
  }
}
// 말풍선이 떠다니는 위치를 시계 기준으로 이어 감: 로그인 ↔ 회원가입으로 화면이 바뀌어도 처음 자리로 튀지 않음
const dur = (i) => 9 + (i % 5) * 2
const NOW = performance.now() / 1000
const delay = (i) => -((NOW + i * 1.7) % (dur(i) * 2))
const BUBBLES = [
  { s: 96, k: 'line', jx: .1, jy: .2 }, { s: 60, k: 'fill', r: 1, jx: .7, jy: 0 }, { s: 74, k: 'line', r: 1, jx: .3, jy: .5 }, { s: 100, k: 'fill', r: 1, jx: .1, jy: .8 },
  { s: 54, k: 'fill', jx: 0, jy: .6 }, { s: 70, k: 'fill', r: 1, jx: .6, jy: .9 }, { s: 58, k: 'line', jx: .2, jy: .1 }, { s: 64, k: 'line', jx: 1, jy: .5 },
  { s: 88, k: 'line', jx: .2, jy: .9 }, { s: 52, k: 'fill', jx: .9, jy: .4 }, { s: 92, k: 'fill', r: 1, jx: .4, jy: 1 }, { s: 48, k: 'fill', jx: .7, jy: .7 },
]
</script>

<style>
/* 배경: 라이트 = 밝은 연보라 그러데이션, 다크 = 짙은 남보라 */
.au { position: relative; height: 100vh; overflow: hidden; display: flex; align-items: center; justify-content: center;
  background: radial-gradient(900px 600px at 15% 10%, rgba(124, 92, 255, .35), transparent 70%), radial-gradient(800px 600px at 90% 95%, rgba(91, 46, 230, .4), transparent 70%), linear-gradient(160deg, #120c30, #1e1452 55%, #2a1670) } /* 배경은 두 모드 모두 짙은 남보라. 모드는 카드 색으로 구분 */
.au-bg { position: absolute; inset: 0; overflow: hidden }
.au .bub { position: absolute; height: auto; animation: auBob 11s ease-in-out infinite alternate }
@keyframes auBob { from { transform: translateY(-10px) rotate(-3deg) } to { transform: translateY(12px) rotate(3deg) } }
.au .bub path { stroke-width: 1.6; stroke-linejoin: round; vector-effect: non-scaling-stroke }
.au .bub.line path { fill: none; stroke: rgba(255, 255, 255, .13) } .au .bub.fill path { fill: rgba(255, 255, 255, .04); stroke: rgba(255, 255, 255, .07) }
.au-thm { position: absolute; top: 20px; right: 24px; z-index: 3; width: 38px; height: 38px; border-radius: 50%; border: 1px solid rgba(255, 255, 255, .2); background: rgba(255, 255, 255, .08); color: #fff; display: inline-flex; align-items: center; justify-content: center; cursor: pointer }

/* 카드: 라이트 = 흰색, 다크 = 남보라 기운이 도는 어두운 카드 (배경 · 카드가 함께 바뀌어 밤에도 눈부시지 않게) */
.au-card { position: relative; z-index: 2; width: min(1060px, calc(100vw - clamp(48px, 12vw, 160px))); min-height: min(600px, calc(100vh - 200px)); display: grid; grid-template-columns: minmax(0, 1fr) 1px minmax(0, 1.05fr); border-radius: 28px; background: var(--card); color: var(--ink); box-shadow: 0 40px 100px -30px rgba(40, 20, 120, .35) }
[data-theme=dark] .au-card { background: #1a1533; border: 1px solid rgba(255, 255, 255, .08); box-shadow: 0 40px 100px -30px rgba(0, 0, 0, .6) }
[data-theme=dark] .au-card .fld { background: rgba(255, 255, 255, .05) }
.au-div { align-self: center; height: 64%; background: linear-gradient(transparent, var(--line2) 20%, var(--line2) 80%, transparent) } /* 두 칸 사이 구분선 */
.au-bot { position: relative; animation: auFloat 4s ease-in-out infinite alternate }
@keyframes auFloat { from { transform: translateY(-4px) } to { transform: translateY(4px) } }
.au-bot .q { position: absolute; top: -6px; left: 50%; font-style: normal; font-size: 22px; font-weight: 900; color: var(--pri); opacity: 0; animation: auQ 3.3s ease-out infinite }
.au-bot .q:nth-child(2) { margin-left: 22px; font-size: 18px } .au-bot .q:nth-child(3) { margin-left: -30px; font-size: 16px }
@keyframes auQ { 0% { opacity: 0; transform: translate(0, 10px) scale(.6) } 15% { opacity: 1; transform: translate(0, 0) scale(1) } 60% { opacity: 1; transform: translate(4px, -18px) } 100% { opacity: 0; transform: translate(8px, -34px) } }
.au-l { position: relative; min-width: 0; display: flex; align-items: center; justify-content: center; padding: 32px clamp(16px, 3vw, 40px) }
.au-word b { display: block; font-size: clamp(38px, 4.6vw, 54px); font-weight: 900; letter-spacing: .08em; color: var(--pri); line-height: 1 }
[data-theme=dark] .au-word b, [data-theme=dark] .au-word small.en em { color: #c9b8ff } /* 다크 카드: 글자도 로고처럼 연보라 */
.au-word small { display: block; margin-top: 6px; font-size: clamp(12px, 1.2vw, 13.5px); font-weight: 600; color: var(--ink3) }
.au-word small.en { margin-top: 12px; font-size: clamp(11px, 1.15vw, 13px); color: var(--ink2) } .au-word small.en em { font-style: normal; font-weight: 900; color: var(--pri) }

/* 오른쪽 입력: 로그인 · 회원가입 같은 모양 */
.au-r { align-self: center; justify-self: start; width: calc(100% - clamp(28px, 5vw, 64px) - clamp(24px, 4vw, 48px)); max-width: 380px; margin-left: clamp(28px, 5vw, 64px); padding: 36px 0 } /* 화면 폭에 따라 여백 · 폭이 같이 줄어듦 (카드 밖으로 안 삐져나가게) */ /* 구분선 쪽으로 붙여 왼쪽 로고와 너무 벌어지지 않게 */
.au-r h1 { font-size: clamp(24px, 2.6vw, 30px); font-weight: 900; letter-spacing: -.02em; margin-bottom: 24px; color: var(--ink) }
.au-r .row { margin-bottom: 16px }
.au-r .lab { font-size: 14px; font-weight: 700; color: var(--ink) }
.au-r .fld { height: 46px; font-size: 14px; background: var(--field); border-color: var(--line2) }
.au-r .fld input { color: var(--ink) }
.au-r .btn.lg { height: 48px; margin-top: 6px; border-radius: 24px; font-size: 15px; font-weight: 800 }
.au-r .lgft { padding: 16px 0 0; display: flex; flex-direction: column; align-items: center; gap: 6px; text-align: center }
.au-r .lgft p { margin: 0; font-size: 12.5px; color: var(--ink2) } .au-r .lgft b { color: var(--pri); cursor: pointer }
/* 브라우저 안내: 폼 맨 위 한 줄. 바탕 없이 보라 아이콘 + 옅은 글자 (Chrome이 아니면 주황 글자) */
.au-r .au-br { margin: 0 0 12px; display: flex; align-items: center; gap: 5px; font-size: 11.5px; font-weight: 600; line-height: 1.4; color: var(--ink3); word-break: keep-all }
.au-r .au-br svg { flex: none; color: var(--pri) }
.au-lg { display: flex; align-items: center; gap: clamp(14px, 2vw, 22px); min-width: 0 }
.au-bot .mascot { width: clamp(76px, 8.4vw, 86px); height: auto } /* 로고도 화면 폭에 맞춰 */
/* 중간 폭(861~1100px): 로고와 글자를 위아래로 쌓아 왼쪽 칸 안에 들어오게 */
@media (max-width: 1100px) { .au-lg { flex-direction: column; text-align: center } .au-word small.en { white-space: normal } }
/* 첫 등장: 이야기가 끝날 때까지 카드 · 배경 말풍선 · 테마 버튼을 숨겼다가, 끝나면 떠오르듯 나타남 */
.au-card, .au-bg, .au-thm { transition: opacity .8s ease-out .3s, transform .9s cubic-bezier(.2, .7, .2, 1) .3s } /* 이야기가 사라진 뒤 한 박자 쉬고 카드가 떠오름 */
.au.intro .au-card { opacity: 0; transform: translateY(22px) scale(.97) }
.au.intro .au-bg, .au.intro .au-thm { opacity: 0 }
.au.intro { cursor: pointer }
.ai-out-leave-active { transition: opacity .55s ease-in, transform .55s ease-in }
.ai-out-leave-to { opacity: 0; transform: scale(.96) }
@media (max-width: 860px) { .au-card { width: min(460px, calc(100vw - 32px)); min-height: 0; grid-template-columns: 1fr; padding: 24px } .au-l, .au-div { display: none } .au-r { max-width: none; margin-left: 0; width: 100%; padding: 8px 0 } }
@media (max-width: 719px) { .au-card { border-radius: 22px } } /* 좁은 화면(860px 이하): 카드 폭은 460px까지 · 높이는 내용만큼 (위쪽 빈칸 없이) */
@media (prefers-reduced-motion: reduce) { .au .bub, .au-bot, .au-bot .q { animation: none } }
</style>
