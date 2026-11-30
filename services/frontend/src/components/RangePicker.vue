<!-- 기간 고르기: Astryx Calendar 모양의 작은 달력. 한 번 누르면 시작, 한 번 더 누르면 끝. 같은 날을 두 번 누르면 하루. -->
<template>
  <div class="rp">
    <div class="rp-hd">
      <button type="button" class="rp-nav" aria-label="이전 달" @click="shift(-1)"><Icon n="right" :s="14" style="transform:rotate(180deg)" /></button>
      <b>{{ v.y }}년 {{ v.m + 1 }}월</b>
      <button type="button" class="rp-nav" aria-label="다음 달" @click="shift(1)"><Icon n="right" :s="14" /></button>
    </div>
    <div class="rp-wd"><span v-for="d in WEEK" :key="d">{{ d }}</span></div>
    <div class="rp-grid">
      <button v-for="c in cells" :key="c.key" type="button" class="rp-c"
        :class="{ out: !c.in, today: c.key === today, s: c.key === start, e: c.key === end, mid: c.key > start && c.key < end, one: start === end && c.key === start }"
        @click="pick(c.key)"><span>{{ c.d }}</span></button>
    </div>
  </div>
</template>

<script setup>
import { computed, reactive, watch } from 'vue'
import { ymd, todayYmd } from '../lib/store'
import Icon from './Icon.vue'

const props = defineProps({ start: String, end: String })
const emit = defineEmits(['update:start', 'update:end'])
const WEEK = ['일', '월', '화', '수', '목', '금', '토']
const today = todayYmd()
const base = () => new Date((props.start || today) + 'T00:00:00')
let waiting = false
const v = reactive({ y: base().getFullYear(), m: base().getMonth() })
// 바깥에서 날짜를 바꾸면(달력에서 다른 날 선택) 그 달로
watch(() => props.start, () => { if (!waiting) { const d = base(); v.y = d.getFullYear(); v.m = d.getMonth() } })
function shift(n) { const d = new Date(v.y, v.m + n, 1); v.y = d.getFullYear(); v.m = d.getMonth() }

const cells = computed(() => {
  const first = new Date(v.y, v.m, 1)
  const rows = Math.ceil((first.getDay() + new Date(v.y, v.m + 1, 0).getDate()) / 7)
  return Array.from({ length: rows * 7 }, (_, i) => {
    const d = new Date(v.y, v.m, 1 - first.getDay() + i)
    return { key: ymd(d), d: d.getDate(), in: d.getMonth() === v.m }
  })
})

// 시작만 정해진 상태(start === end)에서 다음 날짜를 누르면 끝, 그 밖에는 새로 시작
function pick(k) {
  if (waiting && k >= props.start) { emit('update:end', k); waiting = false; return }
  emit('update:start', k); emit('update:end', k); waiting = true
}
</script>

<style scoped>
.rp { user-select: none }
.rp-hd { display: flex; align-items: center; justify-content: space-between; margin-bottom: 6px }
.rp-hd b { font-size: 13px; font-weight: 700; color: var(--ink) }
.rp-nav { width: 26px; height: 26px; border: 0; border-radius: 6px; background: none; color: var(--ink); cursor: pointer; display: flex; align-items: center; justify-content: center }
.rp-nav:hover { background: var(--seg) }
.rp-wd, .rp-grid { display: grid; grid-template-columns: repeat(7, 1fr) }
.rp-wd span { text-align: center; font-size: 11px; font-weight: 600; color: var(--ink3); padding: 4px 0 }
.rp-c { position: relative; height: 32px; border: 0; padding: 0; background: none; font: inherit; cursor: pointer; display: flex; align-items: center; justify-content: center }
.rp-c span { position: relative; z-index: 1; width: 28px; height: 28px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 12px; font-weight: 600; color: var(--ink); font-variant-numeric: tabular-nums; border: 1px solid transparent }
.rp-c:hover span { background: var(--seg) }
.rp-c.out span { color: var(--ink4) }
.rp-c.today span { border-color: var(--ink2) }
/* 기간: 가운데는 옅은 띠, 양 끝은 채운 동그라미 */
.rp-c.mid::before, .rp-c.s:not(.one)::before, .rp-c.e:not(.one)::before { content: ''; position: absolute; top: 2px; bottom: 2px; left: 0; right: 0; background: var(--chip) }
.rp-c.s:not(.one)::before { left: 50% }
.rp-c.e:not(.one)::before { right: 50% }
.rp-c.s span, .rp-c.e span { background: var(--pri); color: #fff; border-color: var(--pri) }
</style>
