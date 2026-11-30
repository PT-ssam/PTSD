<!-- 가이드 챗봇 (시안): 오른쪽 아래 입체 마스코트를 (왼쪽 아래는 '제안 추가' 자리) 누르면 대화 창. 처음 쓰는 사람을 위한 사용 안내 역할.
     아직 AI와 연결되지 않아 미리 정한 답(자주 묻는 질문)만 보여 줌. 서비스 소개 화면(/intro)으로도 연결 -->
<template>
  <!-- 마스코트 버튼 · 대화 창 머리를 끌면 옮겨짐 (살짝 누르면 열고 닫기) -->
  <button type="button" class="gb-fab" :class="{ on: open }" :style="posStyle" aria-label="가이드 챗봇 열기 (끌어서 옮기기)" @pointerdown="startDrag" @click="clickFab">
    <MascotMark :size="62" d3 />
  </button>
  <Transition name="gb">
    <section v-if="open" class="gb" :class="[{ wide }, 'to-' + side]" :style="panelStyle" role="dialog" aria-label="가이드 챗봇">
      <header @pointerdown="startDrag">
        <MascotMark :size="24" :glass="store.theme === 'dark'" /><b>PTSD 가이드</b>
        <button type="button" :aria-label="wide ? '작게 보기' : '크게 보기'" @click="wide = !wide"><Icon :n="wide ? 'pclose' : 'popen'" :s="16" /></button>
        <button type="button" aria-label="닫기" @click="open = false"><Icon n="x" :s="16" /></button>
      </header>
      <div ref="logEl" class="gb-log">
        <div class="hello"><MascotMark :size="54" d3 /><p>궁금한 사용 방법을 골라 주세요.</p></div>
        <template v-for="(m, i) in log" :key="i">
          <div v-if="m.me" class="me"><p>{{ m.t }}</p></div>
          <div v-else class="bot"><MascotMark :size="26" d3 /><p>{{ m.t }}<button v-if="m.link" type="button" class="lnk" @click="go(m.link)">{{ m.linkText }}</button></p></div>
        </template>
        <div class="chips"><button v-for="q in FAQ" :key="q.q" type="button" @click="ask(q.q)">{{ q.q }}</button></div>
      </div>
      <p class="gb-note">위 질문을 골라 주세요. 사용 방법만 간단히 안내합니다.</p>
    </section>
  </Transition>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { store } from '../lib/store'
import MascotMark from './MascotMark.vue'
import Icon from './Icon.vue'

const router = useRouter()
// 위치: 화면 오른쪽 · 아래에서 떨어진 거리(px). 끌어서 바꾸고, 화면 밖으로는 못 나가게
const pos = ref({ r: 22, b: 18 })
const posStyle = computed(() => ({ right: pos.value.r + 'px', bottom: pos.value.b + 'px' }))
// 대화 창: 버튼 자리에서 열되, 창 전체가 화면 안에 들어오게 오른쪽 · 아래 거리를 줄임
const vw = ref(window.innerWidth), vh = ref(window.innerHeight)
// 대화 창: 마스코트 옆에 (마스코트가 화면 오른쪽 절반이면 왼쪽에, 왼쪽 절반이면 오른쪽에). 위 끝을 마스코트 머리카락 끝과 맞추고 화면 안으로
const FAB = 74, GAP = 14
const side = ref('r') // 마스코트가 창의 어느 쪽에 있나 (창 모서리의 작은 꼬리 방향)
const panelStyle = computed(() => {
  const w = wide.value ? 520 : 340, h = wide.value ? Math.min(680, vh.value - 100) : 500
  const fabLeft = vw.value - pos.value.r - FAB
  const onRight = fabLeft + FAB / 2 > vw.value / 2
  let left = onRight ? fabLeft - GAP - w : fabLeft + FAB + GAP
  left = Math.max(8, Math.min(left, vw.value - w - 8))
  // 창 아래 끝 = 말풍선 꼬리 끝 (마스코트가 말하는 쪽). 꼬리 끝 = 버튼 위 + 안쪽 여백 6 + 그림 높이 62 × 146/154
  const tail = vh.value - pos.value.b - FAB + 6 + Math.round(62 * 146 / 154)
  const top = Math.max(8, Math.min(tail - h, vh.value - h - 8))
  side.value = onRight ? 'r' : 'l'
  return { left: left + 'px', top: top + 'px' }
})
const onResize = () => { vw.value = window.innerWidth; vh.value = window.innerHeight }
onMounted(() => window.addEventListener('resize', onResize))
onBeforeUnmount(() => window.removeEventListener('resize', onResize))
let drag = null, moved = false
function startDrag(e) {
  if (e.target.closest('header button')) return
  drag = { x: e.clientX, y: e.clientY, r: pos.value.r, b: pos.value.b }
  moved = false
  window.addEventListener('pointermove', onDrag)
  window.addEventListener('pointerup', endDrag, { once: true })
}
function onDrag(e) {
  const dx = e.clientX - drag.x, dy = e.clientY - drag.y
  if (Math.abs(dx) + Math.abs(dy) > 4) moved = true
  pos.value = { r: Math.min(window.innerWidth - 80, Math.max(8, drag.r - dx)), b: Math.min(window.innerHeight - 80, Math.max(8, drag.b - dy)) }
}
function endDrag() { window.removeEventListener('pointermove', onDrag) }
const clickFab = (e) => { if (!moved || e.detail === 0) open.value = !open.value; moved = false } // e.detail 0 = 키보드(Enter · Space)로 누름
const open = ref(false)
const wide = ref(false)
const log = ref([])
const logEl = ref(null)
// 자주 묻는 질문: 질문 · 찾을 낱말 · 답 · (있으면) 이동 링크
const FAQ = [
  { q: '심사는 어떻게 시작하나요?', k: ['시작', '처음', '심사'], a: '홈에서 제안을 추가하고 RFP와 제안서를 올리면 분석이 끝난 뒤 \'심사 시작\' 버튼이 생깁니다. 모드를 고르고 장치를 점검하면 바로 질의응답이 시작됩니다.' },
  { q: '연습 모드와 실전 모드는 뭐가 달라요?', k: ['연습', '실전', '모드'], a: '연습 모드는 원하는 위원만 골라 부담 없이 연습합니다. 실전 모드는 RFP 기본 구성 위원이 모두 참여해서, 회차끼리 공정하게 비교할 수 있습니다.' },
  { q: '심사위원을 바꾸고 싶어요', k: ['위원', '구성', '우호'], a: '심사 시작 창의 \'심사위원 설정\'에서 분야 · 세부 분야 · 직책 · 우호도 · 프로필을 바꾸거나 위원을 추가할 수 있습니다. \'기본값\'을 누르면 자동 구성으로 돌아갑니다.' },
  { q: '점수는 어떻게 매겨지나요?', k: ['점수', '채점', '지표', '평가'], a: '정확성 · 논리성 · 설득력 · 대응태도 4개 지표를 1~10점 기준표에 맞춰 매기고, RFP 평가 항목 배점으로 환산합니다. 회차 결과에서 지표 이름을 누르면 기준표가 보입니다.' },
  { q: '대시보드는 어떻게 보나요?', k: ['대시보드', '추이', '분야'], a: '종합 탭에서 분야별 점수 오각형의 꼭짓점을 누르면 그 분야의 지표 · 위원 · 반복해서 낮은 주제가 나옵니다. 연습 · 실전 탭에서는 회차별 추이를 봅니다.' },
  { q: '서비스 소개를 보고 싶어요', k: ['소개', '서비스', '무엇'], a: '서비스 전체 흐름을 5단계 화면으로 정리해 두었습니다.', link: '/intro', linkText: ' 서비스 소개 보기 →' },
]
async function ask(q) {
  q = (q || '').trim()
  if (!q) return
  log.value.push({ me: true, t: q })
  const hit = FAQ.find((f) => f.q === q) || FAQ.find((f) => f.k.some((w) => q.includes(w)))
  log.value.push(hit ? { t: hit.a, link: hit.link, linkText: hit.linkText } : { t: '아직 그 질문에는 답을 준비하지 못했습니다. 아래 자주 묻는 질문을 골라 보세요.' })
  await nextTick()
  logEl.value?.scrollTo({ top: logEl.value.scrollHeight, behavior: 'smooth' })
}
const go = (to) => { open.value = false; router.push(to) }
</script>

<style scoped>
.gb-fab { position: fixed; z-index: 42; padding: 6px; border: 0; border-radius: 22px; background: none; cursor: grab; touch-action: none; transition: transform .2s }
.gb-fab:active { cursor: grabbing }
.gb-fab:hover { transform: translateY(-3px) }
.gb { position: fixed; z-index: 41; width: 340px; height: 500px; display: flex; flex-direction: column; border-radius: 18px; background: var(--card); border: 1px solid color-mix(in srgb, var(--pri) 35%, var(--line)); box-shadow: 0 24px 60px -24px rgba(40, 20, 120, .45); overflow: hidden }
.gb.wide { width: 520px; height: min(680px, calc(100vh - 100px)) }
.gb-enter-active, .gb-leave-active { transition: opacity .2s, transform .25s cubic-bezier(.2, .7, .2, 1) }
.gb-enter-from, .gb-leave-to { opacity: 0; transform: translateY(12px) }
.gb { overflow: visible }
/* 창 아래쪽 모서리에서 마스코트 쪽으로 향하는 작은 말풍선 꼬리 */
.gb::after { content: ''; position: absolute; bottom: 18px; width: 14px; height: 14px; background: var(--card); border: 1px solid color-mix(in srgb, var(--pri) 35%, var(--line)); transform: rotate(45deg) }
.gb.to-r::after { right: -8px; border-left: 0; border-bottom: 0 } .gb.to-l::after { left: -8px; border-right: 0; border-top: 0 }
header { border-radius: 18px 18px 0 0; display: flex; align-items: center; gap: 8px; padding: 12px 12px 12px 16px; border-bottom: 1px solid var(--line); cursor: grab; touch-action: none; user-select: none }
header b { flex: 1; font-size: 15px; font-weight: 800; color: var(--pri) }
header button { width: 30px; height: 30px; border: 0; border-radius: 8px; background: none; color: var(--ink2); display: flex; align-items: center; justify-content: center; cursor: pointer }
header button:hover { background: var(--seg); color: var(--ink) }
.gb-log { flex: 1; min-height: 0; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 12px }
.hello { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 12px 0 6px; text-align: center }
.hello p { margin: 0; font-size: 13.5px; font-weight: 600; color: var(--ink2) }
.bot { display: flex; gap: 8px; align-items: flex-start } .bot p, .me p { margin: 0; padding: 9px 12px; border-radius: 14px; font-size: 13px; line-height: 1.6 }
.bot p { background: var(--soft); border-top-left-radius: 4px; color: var(--ink) } .bot .lnk { padding: 0; border: 0; background: none; font: inherit; color: var(--pri); font-weight: 700; cursor: pointer }
.me { display: flex; justify-content: flex-end } .me p { max-width: 80%; background: var(--pri); color: #fff; border-top-right-radius: 4px }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px }
.chips button { padding: 6px 10px; border: 1px solid var(--line2); border-radius: 14px; background: var(--card); font: inherit; font-size: 12px; font-weight: 600; color: var(--ink2); cursor: pointer }
.chips button:hover { border-color: var(--pri); color: var(--pri) }
.gb-note { margin: 0; padding: 10px 16px 12px; border-top: 1px solid var(--line); font-size: 11.5px; color: var(--ink3) }
@media (prefers-reduced-motion: reduce) { .gb-fab:hover { transform: none } }
</style>

<style>
/* 모달(심사 시작 · 심사위원 설정 등)이 열려 있으면 챗봇을 숨김: 확인 버튼을 가리지 않게 */
body:has(.modal) .gb-fab, body:has(.modal) .gb { display: none }
</style>
