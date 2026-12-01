<!-- 살아 있는 마스코트: 눈이 커서를 따라보고, 가끔 깜빡이고, 누르면 살짝 뛰며 표정이 바뀜(웃음 · 윙크 · 놀람).
     show(mood): 잠깐 다른 표정 (가이드 챗봇 이스터에그). 상단 바 로고 · 가이드 챗봇 버튼에서 씀 -->
<template>
  <span ref="el" class="ml" :class="{ hop, wig: wiggle }" @click="react" @mouseenter="onEnter">
    <MascotMark :size="size" :glass="glass" :d3="d3" :mood="face" :look="look" :blink="blink && face !== 'sleep'" />
  </span>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import MascotMark from './MascotMark.vue'

const props = defineProps({ size: { type: Number, default: 36 }, glass: Boolean, d3: { type: Boolean, default: true }, mood: { type: String, default: '' }, follow: { type: Boolean, default: true } })
const emit = defineEmits(['react'])
const el = ref(null)
const look = ref({ x: 0, y: 0 })
const blink = ref(false)
const hop = ref(false)
const wiggle = ref(false)
const temp = ref('') // 누른 뒤 잠깐 바뀌는 표정
const face = computed(() => temp.value || props.mood)
const still = () => { try { return matchMedia('(prefers-reduced-motion: reduce)').matches } catch { return false } }

// 눈 따라보기: 마스코트 중심에서 커서까지 방향 (가까울수록 덜 움직임)
let raf = 0, last = null
function onMove(e) {
  last = e
  if (raf) return
  raf = requestAnimationFrame(() => {
    raf = 0
    const r = el.value?.getBoundingClientRect()
    if (!r || !last) return
    const dx = last.clientX - (r.left + r.width / 2), dy = last.clientY - (r.top + r.height * 0.42)
    const d = Math.hypot(dx, dy) || 1
    const k = Math.min(1, d / 160)
    look.value = { x: (dx / d) * k, y: (dy / d) * k }
  })
}
// 깜빡임: 3~6초마다
let bt = 0, alive = true
function blinkLoop() {
  bt = setTimeout(() => { blink.value = true; bt = setTimeout(() => { blink.value = false; if (alive) blinkLoop() }, 130) }, 3000 + Math.random() * 3000)
}
onMounted(() => {
  if (props.follow && !still()) window.addEventListener('pointermove', onMove, { passive: true })
  blinkLoop()
})
onBeforeUnmount(() => { alive = false; window.removeEventListener('pointermove', onMove); cancelAnimationFrame(raf); clearTimeout(bt); clearTimeout(tt) })

function onEnter() {
  if (still()) return
  wiggle.value = false
  requestAnimationFrame(() => { wiggle.value = true; setTimeout(() => (wiggle.value = false), 600) })
}
// 누르면: 표정 하나 (웃음 → 윙크 → 놀람 차례로)
const MOODS = ['happy', 'wink', 'wow']
let n = 0, tt = 0
function hopOnce() { if (!still()) { hop.value = false; requestAnimationFrame(() => (hop.value = true)) } }
function react() {
  temp.value = MOODS[n++ % MOODS.length]
  hopOnce()
  clearTimeout(tt)
  tt = setTimeout(() => { temp.value = ''; hop.value = false }, 1300)
  emit('react', temp.value)
}
// 잠깐 다른 표정 (이스터에그 등)
function show(m, ms = 2000, withHop = true) { // withHop: 살짝 뛰기 (이름을 hop 으로 하면 위의 hop 상태를 가림)
  temp.value = m
  if (withHop) hopOnce()
  clearTimeout(tt)
  tt = setTimeout(() => { temp.value = ''; hop.value = false }, ms)
}
defineExpose({ react, show })
</script>

<style scoped>
.ml { position: relative; display: inline-flex; flex: none; transform-origin: 50% 100% }
.ml.wig { animation: ml-wig .6s ease-in-out }
.ml.hop { animation: ml-hop .5s ease-out }
@keyframes ml-wig { 0%, 100% { rotate: 0deg } 25% { rotate: -7deg } 50% { rotate: 6deg } 75% { rotate: -3deg } }
@keyframes ml-hop { 0% { transform: none } 25% { transform: scale(1.05, .93) } 55% { transform: translateY(-9%) } 100% { transform: none } }
/* 작은 말풍선: 로고 모양처럼 둥근 네모 + 왼쪽 아래 꼬리 */
@media (prefers-reduced-motion: reduce) { .ml.wig, .ml.hop { animation: none } }
</style>
