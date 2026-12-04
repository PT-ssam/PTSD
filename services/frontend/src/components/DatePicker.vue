<!-- 날짜 하나 고르기: 누르면 Astryx Calendar 모양의 작은 달력이 펼쳐집니다. 오늘은 동그라미, 고른 날은 채운 동그라미. -->
<template>
  <div class="dp" @click.stop>
    <button ref="btn" type="button" class="fld dp-btn" :class="{ err, on: open }" @click="toggle">
      <span :class="{ ph: !modelValue }">{{ modelValue ? label(modelValue) : '날짜 선택' }}</span>
      <span class="r"><Icon n="cal" :s="15" /></span>
    </button>
    <Teleport to="body"><div v-if="open" class="dp-pop" :style="pos" @click.stop>
      <div class="dp-hd">
        <button type="button" class="dp-nav" aria-label="이전 달" @click="shift(-1)"><Icon n="right" :s="14" style="transform:rotate(180deg)" /></button>
        <b>{{ v.y }}년 {{ v.m + 1 }}월</b>
        <button type="button" class="dp-nav" aria-label="다음 달" @click="shift(1)"><Icon n="right" :s="14" /></button>
      </div>
      <div class="dp-wd"><span v-for="(d, i) in WEEK" :key="d" :class="{ sun: i === 0 }">{{ d }}</span></div>
      <div class="dp-grid">
        <button v-for="c in cells" :key="c.key" type="button" class="dp-c"
          :class="{ out: !c.in, today: c.key === today, sel: c.key === modelValue, past: min && c.key < min }"
          :disabled="!!min && c.key < min" @click="choose(c.key)"><span>{{ c.d }}</span></button>
      </div>
      <div class="dp-ft">
        <button type="button" @click="emit('update:modelValue', ''); open = false">지우기</button>
        <button type="button" class="pri" @click="choose(today)">오늘</button>
      </div>
    </div></Teleport>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ymd, todayYmd } from '../lib/store'
import Icon from './Icon.vue'

const props = defineProps({ modelValue: String, min: String, err: Boolean })
const emit = defineEmits(['update:modelValue'])
const WEEK = ['일', '월', '화', '수', '목', '금', '토']
const today = todayYmd()
const open = ref(false)
const btn = ref(null)
const pos = ref({})
const v = reactive({ y: 0, m: 0 })
// 창(모달) 안에서 잘리지 않게 화면 기준으로 띄움. 아래 자리가 모자라면 위로.
function place() {
  const r = btn.value.getBoundingClientRect()
  const h = (cells.value.length / 7) * 36 + 124 // 달력 높이(주 수에 따라)
  const top = r.bottom + 6 + h > innerHeight ? Math.max(8, r.top - 6 - h) : r.bottom + 6
  const W = Math.min(300, innerWidth - 16) // 좁은 폰: 화면 폭에 맞춤
  const left = Math.max(8, Math.min(r.left, innerWidth - W - 8)) // 오른쪽 끝 칸에서 열어도 화면 밖으로 안 잘리게
  pos.value = { top: top + 'px', left: left + 'px', width: W + 'px' }
}
function toggle() {
  open.value = !open.value
  const d = new Date((props.modelValue || today) + 'T00:00:00')
  v.y = d.getFullYear(); v.m = d.getMonth()
  if (open.value) place()
}
function shift(n) { const d = new Date(v.y, v.m + n, 1); v.y = d.getFullYear(); v.m = d.getMonth() }
const label = (k) => { const d = new Date(k + 'T00:00:00'); return `${k.slice(2).replaceAll('-', '.')} (${WEEK[d.getDay()]})` }
const cells = computed(() => {
  const first = new Date(v.y, v.m, 1)
  const rows = Math.ceil((first.getDay() + new Date(v.y, v.m + 1, 0).getDate()) / 7)
  return Array.from({ length: rows * 7 }, (_, i) => {
    const d = new Date(v.y, v.m, 1 - first.getDay() + i)
    return { key: ymd(d), d: d.getDate(), in: d.getMonth() === v.m }
  })
})
function choose(k) { if (props.min && k < props.min) return; emit('update:modelValue', k); open.value = false }
const close = () => (open.value = false)
onMounted(() => document.addEventListener('click', close))
onBeforeUnmount(() => document.removeEventListener('click', close))
</script>

<style scoped>
.dp { position: relative }
.dp-btn { width: 100%; cursor: pointer; font: inherit; text-align: left; justify-content: space-between }
.dp-btn.on { border-color: var(--pri) }
.dp-btn > span:first-child { flex: 1; font-size: 14px; color: var(--ink); font-variant-numeric: tabular-nums }
.dp-btn > span.ph { font-size: 13px; color: var(--ink4) }
.dp-pop { position: fixed; z-index: 3000; width: 300px; max-width: calc(100vw - 16px); box-sizing: border-box; padding: 14px; background: var(--card); border: 1px solid var(--line2); border-radius: 14px; box-shadow: 0 20px 50px -20px rgba(20, 10, 60, .45) }
.dp-hd { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px }
.dp-hd b { font-size: 14px; font-weight: 700; color: var(--ink) }
.dp-nav { width: 28px; height: 28px; border: 0; border-radius: 7px; background: none; color: var(--ink); cursor: pointer; display: flex; align-items: center; justify-content: center }
.dp-nav:hover { background: var(--seg) }
.dp-wd, .dp-grid { display: grid; grid-template-columns: repeat(7, 1fr) }
.dp-wd span { text-align: center; font-size: 11px; font-weight: 600; color: var(--ink3); padding: 4px 0 }
.dp-wd .sun { color: var(--bad) }
.dp-c { height: 36px; border: 0; padding: 0; background: none; font: inherit; cursor: pointer; display: flex; align-items: center; justify-content: center }
.dp-c span { width: 32px; height: 32px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 13px; font-weight: 600; color: var(--ink); font-variant-numeric: tabular-nums; border: 1px solid transparent }
.dp-c:hover:not(:disabled) span { background: var(--seg) }
.dp-c.out span { color: var(--ink4) }
.dp-c.today span { border-color: var(--ink2) }
.dp-c.sel span { background: var(--pri); color: #fff; border-color: var(--pri) }
.dp-c:disabled { cursor: default }
.dp-c.past span { color: var(--ink4); opacity: .45 }
.dp-ft { display: flex; justify-content: space-between; margin-top: 8px; padding-top: 10px; border-top: 1px solid var(--line) }
.dp-ft button { border: 0; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink3); cursor: pointer; padding: 4px 8px; border-radius: 6px }
.dp-ft button:hover { background: var(--seg) }
.dp-ft button.pri { color: var(--pri) }
</style>
