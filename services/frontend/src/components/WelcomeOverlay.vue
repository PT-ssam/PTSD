<!-- 로그인 직후 잠깐(약 2.6초) 보이는 전환 화면: 로봇 로고(머리 위 느낌표가 '번뜩' 튀어나옴) · 오늘의 TIP.
     로고를 둘러싼 원이 한 바퀴 채워지면 부드럽게 사라집니다. 그동안 뒤에서 홈 화면과 제안 목록을 불러옴. 누르면 바로 넘어감.
     새로고침 · 자동 로그인 복원 때는 보이지 않고, 로그인 버튼으로 들어올 때만 나옵니다. -->
<template>
  <Transition name="wl">
    <div v-if="show" class="wl" @click="done">
      <div class="wl-in">
        <div class="wl-mark">
          <!-- 원형 진행: 회색 원 위에 보라 선이 한 바퀴 채워짐 -->
          <svg class="wl-ring" viewBox="0 0 120 120" aria-hidden="true">
            <circle cx="60" cy="60" r="54" class="bg" />
            <circle cx="60" cy="60" r="54" class="fg" pathLength="1" />
          </svg>
          <MascotMark :size="62" :glass="store.theme === 'dark'" class="wl-bot" />
          <span class="wl-bang" aria-hidden="true">!</span>
        </div>
        <p class="wl-lab">오늘의 TIP</p>
        <p class="wl-tip"><span v-for="(l, i) in lines" :key="i">{{ l }}</span></p>
      </div>
    </div>
  </Transition>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { store, ui } from '../lib/store'
import { TIPS } from '../lib/tips'
import MascotMark from './MascotMark.vue'
import { prefetchPersonaOptions } from '../lib/personaOptions'

const lines = TIPS[Math.floor(Math.random() * TIPS.length)].split('\n')
const show = ref(true)
let timer = 0
function done() {
  clearTimeout(timer)
  show.value = false
  setTimeout(() => (ui.welcome = false), 350) // 사라지는 효과가 끝난 뒤 정리
}
onMounted(() => {
  timer = setTimeout(done, 2600)
  prefetchPersonaOptions() // 백엔드 연결 모드: 심사위원 선택지(분야 · 직책 · 성별 · 우호도 · 아바타)를 이 화면이 떠 있는 동안 미리 받음
})
onBeforeUnmount(() => clearTimeout(timer))
</script>

<style scoped>
.wl { position: fixed; inset: 0; z-index: 90; display: flex; align-items: center; justify-content: center; cursor: pointer;
  background: radial-gradient(900px 620px at 50% 42%, #ffffff 0%, #f5f3fc 60%, #ece9f7 100%) }
:global([data-theme=dark] .wl) { background: radial-gradient(900px 620px at 50% 42%, #221c4a 0%, #13112b 60%, #0b0a1c 100%) }
.wl-in { width: min(520px, calc(100vw - 48px)); display: flex; flex-direction: column; align-items: center; text-align: center;
  animation: wlUp .45s cubic-bezier(.2, .7, .3, 1) both }
@keyframes wlUp { from { opacity: 0; transform: translateY(10px) } }

/* 로고 + 원형 진행 */
.wl-mark { position: relative; width: 112px; height: 112px; display: flex; align-items: center; justify-content: center }
.wl-ring { position: absolute; inset: 0; width: 100%; height: 100%; transform: rotate(-90deg) }
.wl-ring circle { fill: none; stroke-width: 4 }
.wl-ring .bg { stroke: rgba(91, 46, 230, .12) }
.wl-ring .fg { stroke: var(--pri); stroke-linecap: round; stroke-dasharray: 1; stroke-dashoffset: 1; animation: wlRing 2.4s cubic-bezier(.45, .1, .3, 1) .15s forwards }
@keyframes wlRing { to { stroke-dashoffset: 0 } }
/* 로봇: 깨닫는 순간 살짝 위로 튀었다 내려옴 */
.wl-bot { animation: wlHop .5s cubic-bezier(.3, 1.6, .5, 1) .35s both }
@keyframes wlHop { 0% { transform: none } 40% { transform: translateY(-6px) } 100% { transform: none } }
/* 느낌표: 머리 오른쪽 위에서 '번뜩' 튀어나와 살짝 흔들림 */
.wl-bang { position: absolute; top: 20px; right: 30px; font-size: 22px; font-weight: 900; line-height: 1; color: #2fc690; transform-origin: 50% 100%;
  opacity: 0; animation: wlBang .45s cubic-bezier(.3, 1.8, .5, 1) .45s forwards, wlWag 1.6s ease-in-out 1s infinite }
@keyframes wlBang { from { opacity: 0; transform: translateY(8px) scale(.3) } to { opacity: 1; transform: none } }
@keyframes wlWag { 0%, 100% { transform: rotate(0) } 25% { transform: rotate(12deg) } 75% { transform: rotate(-8deg) } }

.wl-lab { margin: 22px 0 0; font-size: 13px; font-weight: 800; letter-spacing: .06em; color: var(--pri) }
/* 팁은 미리 나눈 두 줄로 (문장 중간에서 끊기지 않게) */
.wl-tip { margin: 10px 0 0; font-size: 17px; font-weight: 600; line-height: 1.65; color: var(--ink); word-break: keep-all; animation: wlUp .45s ease-out .25s both }
.wl-tip span { display: block }
.wl-leave-active { transition: opacity .35s ease }
.wl-leave-to { opacity: 0 }
@media (max-width: 480px) { .wl-tip { font-size: 15px } .wl-tip span { display: inline } .wl-tip span + span::before { content: ' ' } }
@media (prefers-reduced-motion: reduce) { .wl-in, .wl-tip, .wl-ring .fg, .wl-bot, .wl-bang { animation-duration: .01s; animation-iteration-count: 1 } }
</style>
