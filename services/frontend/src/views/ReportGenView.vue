<!-- 보고서 생성 대기 화면: 로봇 로고(옆에 로고 색 연필이 끄적이듯 움직임)를 둘러싼 원이 진행률만큼 채워지고, 퍼센트를 크게.
     100%가 되면 '분석 완료'를 잠깐 보여 준 뒤 결과 화면으로. 아래로 '보고서 활용 TIP'이 흘러가듯 바뀜.
     남은 시간 · 단계 표시는 두지 않음(실전은 오래 걸릴 수 있음). 왼쪽 목록은 이 화면에서 닫아 둠 -->
<template>
  <AppShell nav="대시보드" :side="false" @add="openAdd()">
    <div v-if="p && s" class="rg" :class="{ done }">
      <div class="rg-mark">
        <svg class="rg-ring" viewBox="0 0 160 160" aria-hidden="true">
          <circle cx="80" cy="80" r="72" class="bg" />
          <circle cx="80" cy="80" r="72" class="fg" pathLength="100" :style="{ strokeDashoffset: 100 - s.report }" />
        </svg>
        <MascotMark :size="70" :glass="store.theme === 'dark'" class="rg-bot" />
        <!-- 쓰는 중: 로고 색(보라 · 민트) 연필이 끄적이듯 흔들림 / 다 되면 민트 체크가 톡 튀어나옴 -->
        <svg v-if="!done" class="rg-emo writing" viewBox="0 0 32 32" aria-hidden="true">
          <g transform="rotate(45 16 16)"><rect x="12" y="2" width="8" height="20" rx="2" :fill="ink" /><rect x="12" y="2" width="8" height="5.5" rx="2" fill="#2fc690" /><rect x="12" y="7" width="8" height="1.6" fill="#ffffff" opacity=".5" />
            <path d="M12 22 L20 22 L16 30 Z" fill="#f3dcb8" /><path d="M14.5 27 L17.5 27 L16 30 Z" :fill="ink" /></g>
        </svg>
        <svg v-else class="rg-emo ok" viewBox="0 0 32 32" aria-hidden="true"><circle cx="16" cy="16" r="14" fill="#2fc690" /><path d="M9.5 16.5 L14 21 L22.5 11.5" stroke="#fff" stroke-width="3.2" fill="none" stroke-linecap="round" stroke-linejoin="round" /></svg>
      </div>
      <p class="rg-pct" aria-live="polite"><template v-if="!done"><b>{{ s.report }}</b><small>%</small></template><b v-else class="rg-ok">분석 완료</b></p>
      <h2>{{ done ? '결과 화면으로 이동합니다.' : '보고서를 만들고 있습니다.' }}</h2>
      <p class="rg-note"><Icon n="info" :s="15" />화면을 나가도 보고서는 계속 만들어집니다. 분석이 완료되면 대시보드에서 확인할 수 있습니다.</p>
      <div class="rg-tip">
        <p class="rg-lab">보고서 활용 TIP</p>
        <Transition name="rgf" mode="out-in">
          <p :key="tip" class="rg-txt"><span v-for="(l, i) in REPORT_TIPS[order[tip]].split('\n')" :key="i">{{ l }}</span></p>
        </Transition>
      </div>
    </div>
  </AppShell>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getProposal, openAdd, store } from '../lib/store'
import { REPORT_TIPS } from '../lib/tips'
import AppShell from '../components/AppShell.vue'
import Icon from '../components/Icon.vue'
import MascotMark from '../components/MascotMark.vue'

const route = useRoute()
const router = useRouter()
const p = computed(() => getProposal(route.params.id))
const s = computed(() => p.value?.sessions.find((x) => x.report < 100) || p.value?.sessions.at(-1))
// 처음 열었을 때 이미 끝났으면 바로 결과로, 이 화면에서 지켜보다 끝나면 '분석 완료'를 1.6초 보여 준 뒤 이동
const done = ref(false)
let first = true, go = 0
watch(s, (v) => {
  if (!v) router.replace('/')
  else if (v.report >= 100 && !done.value) {
    const to = `/proposals/${p.value.id}/sessions/${v.no}`
    if (first) router.replace(to)
    else {
      done.value = true
      // 개발 중 '분석 완료' 화면을 멈춰 보려면 /report?hold=1
      if (!(import.meta.env.DEV && route.query.hold)) go = setTimeout(() => router.replace(to), 1600)
    }
  }
  first = false
}, { immediate: true, deep: true })
onBeforeUnmount(() => clearTimeout(go))
const tip = ref(0)
const ink = computed(() => (store.theme === 'dark' ? '#ece6ff' : '#5b2ee6')) // 연필 몸통: 로고 몸통 색과 같게
// 팁 순서를 섞어서 매번 다른 팁부터
const order = REPORT_TIPS.map((_, i) => i).sort(() => Math.random() - 0.5)
const tt = setInterval(() => (tip.value = (tip.value + 1) % order.length), 6000)
onBeforeUnmount(() => clearInterval(tt))
</script>

<style scoped>
/* 화면(상단 바 아래) 전체를 기준으로 가운데: 본문 여백 · 스크롤 막대 때문에 한쪽으로 치우치지 않게 */
.rg { position: fixed; inset: 64px 0 0 0; display: flex; flex-direction: column; align-items: center; justify-content: center; text-align: center; padding: 24px max(16px, env(safe-area-inset-right, 0px)) 40px max(16px, env(safe-area-inset-left, 0px)); overflow-y: auto }
/* 로고 + 진행 원 (로그인 직후 전환 화면과 같은 모양) */
.rg-mark { position: relative; width: 160px; height: 160px; display: flex; align-items: center; justify-content: center }
.rg-ring { position: absolute; inset: 0; width: 100%; height: 100%; transform: rotate(-90deg) }
.rg-ring circle { fill: none; stroke-width: 5 }
.rg-ring .bg { stroke: var(--seg) }
.rg-ring .fg { stroke: var(--pri); stroke-linecap: round; stroke-dasharray: 100; transition: stroke-dashoffset .8s ease }
.rg-bot { animation: rgHop 2.4s ease-in-out infinite }
@keyframes rgHop { 0%, 70%, 100% { transform: none } 80% { transform: translateY(-5px) } }
.rg-emo { position: absolute; top: 30px; right: 30px; width: 26px; height: 26px } /* 원 안쪽, 로봇 오른쪽 위 */
.rg-emo.writing { transform-origin: 30% 90%; animation: rgWrite 1.4s ease-in-out infinite } /* 끄적이듯 */
@keyframes rgWrite { 0%, 100% { transform: rotate(0) translate(0, 0) } 25% { transform: rotate(-10deg) translate(-2px, 1px) } 50% { transform: rotate(4deg) translate(2px, -1px) } 75% { transform: rotate(-6deg) translate(-1px, 1px) } }
.rg-emo.ok { animation: rgPop .45s cubic-bezier(.3, 1.8, .5, 1) both }
@keyframes rgPop { from { opacity: 0; transform: scale(.3) translateY(8px) } }
.rg-pct .rg-ok { font-size: 34px; letter-spacing: -.01em; color: var(--pri) }
.rg-pct { margin: 18px 0 0; height: 60px; display: flex; align-items: center; justify-content: center; line-height: 1; color: var(--ink); font-variant-numeric: tabular-nums } /* 높이 고정: '분석 완료'로 바뀌어도 아래가 들썩이지 않게 */
.rg-pct small { align-self: flex-end; margin-bottom: 8px }
.rg-pct b { font-size: 56px; font-weight: 800; letter-spacing: -.02em }
.rg-pct small { margin-left: 2px; font-size: 22px; font-weight: 700; color: var(--ink3) }
.rg h2 { margin: 12px 0 0; font-size: 20px; font-weight: 800; color: var(--ink) }
.rg-note { margin: 10px 0 0; display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: var(--ink3) }
/* 보고서 활용 TIP: 상자 없이, 문장이 흐르듯 바뀜 */
.rg-tip { margin-top: 44px; width: min(560px, 100%); min-height: 92px }
.rg-lab { margin: 0; font-size: 12.5px; font-weight: 800; letter-spacing: .06em; color: var(--pri) }
.rg-txt { margin: 8px 0 0; font-size: 16px; font-weight: 600; line-height: 1.65; color: var(--ink); word-break: keep-all }
.rg-txt span { display: block }
.rgf-enter-active { transition: opacity .45s ease, transform .45s ease }
.rgf-leave-active { transition: opacity .3s ease, transform .3s ease }
.rgf-enter-from { opacity: 0; transform: translateY(8px) }
.rgf-leave-to { opacity: 0; transform: translateY(-8px) }
@media (prefers-reduced-motion: reduce) { .rg-bot, .rg-emo { animation: none } .rgf-enter-active, .rgf-leave-active { transition: none } }
</style>
