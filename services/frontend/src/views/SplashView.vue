<!-- 첫 화면 (글자 변신 · 원래 버전)
     P T S D 가 차례로 자기 뜻의 선 아이콘(발표 · 연습 · 모의 심사 · 복기)으로 바뀌었다가 다시 글자로 모입니다.
     이전 도장 버전은 views/_보관/SplashView_도장버전.vue 에 있습니다. -->
<template>
<div ref="root" class="splash" :class="{ out }" @click="finish">
  <div class="sp-stage">
    <div class="sp-row">
      <div v-for="(s, i) in SLOTS" :key="s.k" class="sp-slot" :style="{ '--i': i }">
        <div class="sp-glyph">
          <b>{{ s.k }}</b>
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path v-for="d in s.icon" :key="d" :d="d" pathLength="1" />
          </svg>
        </div>
        <div class="sp-lab"><strong>{{ s.ko }}</strong><small>{{ s.en }}</small></div>
      </div>
    </div>
    <div class="sp-line"></div>
    <p class="sp-ko">제안 발표 질의응답 모의심사</p>
    <div class="sp-bar"><i></i></div>
  </div>
</div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store } from '../lib/store'


// 24x24 선 아이콘 (pathLength=1 로 그려지는 효과)
const SLOTS = [
  { k: 'P', ko: '발표', en: 'Presentation', icon: ['M3 4.5h18v11.5H3z', 'M8 20h8', 'M12 16v4', 'M7 12.5l3-3 2.5 2 4.5-4.5'] },
  { k: 'T', ko: '연습', en: 'Training', icon: ['M20 12a8 8 0 1 1-2.3-5.6', 'M20 4.5v3.9h-3.9', 'M10 9.5l4 2.5-4 2.5z'] },
  { k: 'S', ko: '모의 심사', en: 'Simulation', icon: ['M3.5 4.5h11v7.5H8l-3.5 3v-3h-1z', 'M14.5 9h6v7.5h-1v3l-3-3H10v-3'] },
  { k: 'D', ko: '복기', en: 'Debriefing', icon: ['M6 3h9l4 4v14H6z', 'M15 3v4h4', 'M9.5 17v-3', 'M12.5 17v-6', 'M15.5 17v-4'] },
]
const TOTAL = 3800 // 로딩바가 다 차는 시점(ms) - CSS 의 load 애니메이션과 같음

const router = useRouter()
const route = useRoute()
const root = ref(null)
const out = ref(false)
let timer = 0

function finish() {
  if (out.value) return
  out.value = true
  clearTimeout(timer)
  const next = route.query.next && route.query.next !== '/splash' ? route.query.next : '/'
  setTimeout(() => router.replace(store.user ? next : '/login'), 300)
}

onMounted(() => {
  // 개발 중 특정 순간을 멈춰 보려면 /splash?t=1500 처럼 엽니다.
  if (import.meta.env.DEV && route.query.t) {
    requestAnimationFrame(() => root.value.getAnimations({ subtree: true }).forEach((a) => { a.pause(); a.currentTime = +route.query.t }))
    return
  }
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches
  timer = setTimeout(finish, reduce ? 900 : TOTAL + 250)
})
onBeforeUnmount(() => clearTimeout(timer))
</script>

<style scoped>
.splash { --ink: #1c1a33; --pri: #5b2ee6; --muted: #7a7894; --sub: #4a4866;
  position: fixed; inset: 0; z-index: 100; display: flex; align-items: center; justify-content: center; overflow: hidden; cursor: pointer;
  font-family: Pretendard, sans-serif; color: var(--ink); transition: opacity .3s;
  background: radial-gradient(900px 620px at 50% 42%, #ffffff 0%, #f5f3fc 60%, #ece9f7 100%) }
:global([data-theme=dark]) .splash { --ink: #eeedf8; --pri: #8b6bff; --muted: #9a98b8; --sub: #c3c1dc;
  background: radial-gradient(900px 620px at 50% 42%, #221c4a 0%, #13112b 60%, #0b0a1c 100%) }
.splash.out { opacity: 0 }
.sp-stage { display: flex; flex-direction: column; align-items: center }
.sp-row { display: flex; gap: 56px; animation: tighten .6s cubic-bezier(.4, 0, .2, 1) 2.55s forwards }
@keyframes tighten { to { gap: 18px } }
.sp-slot { width: 104px; display: flex; flex-direction: column; align-items: center }
.sp-glyph { position: relative; width: 104px; height: 104px; display: flex; align-items: center; justify-content: center; color: var(--pri) }

/* 글자 */
.sp-glyph b { position: absolute; font-size: 96px; font-weight: 800; line-height: 1; color: var(--ink); letter-spacing: -.02em; opacity: 0; transform: translateY(14px);
  animation: in .5s cubic-bezier(.2, .7, .3, 1) calc(.1s + var(--i) * .07s) forwards,
             out .32s ease-in calc(.8s + var(--i) * .28s) forwards,
             back .45s cubic-bezier(.2, .7, .3, 1) 2.55s forwards }
@keyframes in { to { opacity: 1; transform: none } }
@keyframes out { from { opacity: 1; transform: none; filter: blur(0) } to { opacity: 0; transform: scale(.92); filter: blur(6px) } }
@keyframes back { from { opacity: 0; transform: scale(1.04); filter: blur(6px) } to { opacity: 1; transform: none; filter: blur(0) } }

/* 선 아이콘: 글자가 사라진 자리에 그려짐 */
.sp-glyph svg { width: 76px; height: 76px; opacity: 0;
  animation: show .01s linear calc(1.02s + var(--i) * .28s) forwards, hide .3s ease-in 2.45s forwards }
.sp-glyph svg path { stroke-dasharray: 1; stroke-dashoffset: 1; animation: draw .55s cubic-bezier(.4, 0, .2, 1) calc(1.02s + var(--i) * .28s) forwards }
@keyframes show { to { opacity: 1 } }
@keyframes hide { to { opacity: 0; transform: scale(.92) } }
@keyframes draw { to { stroke-dashoffset: 0 } }

/* 뜻 */
.sp-lab { margin-top: 14px; text-align: center; opacity: 0; transform: translateY(6px); animation: in .4s ease-out calc(1.15s + var(--i) * .28s) forwards }
.sp-lab strong { display: block; font-size: 17px; font-weight: 800; color: var(--ink) }
.sp-lab small { display: block; font-size: 11.5px; font-weight: 600; color: var(--muted); letter-spacing: .04em; margin-top: 2px }
.sp-slot:nth-child(4) .sp-lab strong { color: var(--pri) }

/* 마무리 */
.sp-line { width: 0; height: 2px; background: var(--pri); margin-top: 30px; border-radius: 1px; animation: line .6s cubic-bezier(.4, 0, .2, 1) 2.9s forwards }
@keyframes line { to { width: 120px } }
.sp-ko { margin: 18px 0 0; font-size: 16px; font-weight: 600; color: var(--sub); opacity: 0; animation: fade .4s ease-out 3.05s forwards }
@keyframes fade { to { opacity: 1 } }
.sp-bar { margin-top: 44px; width: 180px; height: 3px; border-radius: 2px; background: rgba(91, 46, 230, .1); overflow: hidden }
.sp-bar i { display: block; width: 0; height: 100%; background: var(--pri); animation: load 3.8s cubic-bezier(.3, .3, .3, 1) forwards }
@keyframes load { to { width: 100% } }

/* 좁은 화면: 칸 크기만 줄임 */
@media (max-width: 560px) {
  .sp-row { gap: 22px }
  .sp-slot, .sp-glyph { width: 68px } .sp-glyph { height: 72px } .sp-glyph b { font-size: 64px } .sp-glyph svg { width: 52px; height: 52px }
  .sp-lab strong { font-size: 14px } .sp-lab small { font-size: 10px }
}
@media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation-duration: .01s !important; animation-delay: 0s !important } }
</style>
