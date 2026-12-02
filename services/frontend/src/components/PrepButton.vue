<!-- 서버 진행률은 받은 값 그대로, 시안에서만 단계 전환을 연출한다. -->
<template>
  <button v-if="view" type="button" class="btn pb3" :class="{ sm }" :style="{ '--pg': view.pct + '%' }" :title="view.n ? `3단계 중 ${view.n}단계` : ''" @click="toast(view.hint)">
    <span v-if="view.n" class="pb3-n">{{ view.n }}/3</span><span>{{ sm ? view.short : view.label }}</span>
  </button>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { prepView, STAGES } from '../lib/prepProgress'
import { toast } from '../lib/store'

const props = defineProps({ p: Object, sm: Boolean })
const v = computed(() => prepView(props.p))
// 앞 단계를 100%로 잠깐 붙잡아 둠
const hold = ref(null)
let holdT = 0
watch(() => v.value?.stage, (now, before) => {
  if (props.p.live || !before || !now || !STAGES[before].n || STAGES[now].n <= STAGES[before].n) return
  hold.value = before
  clearTimeout(holdT)
  holdT = setTimeout(() => (hold.value = null), 900)
})
onBeforeUnmount(() => clearTimeout(holdT))
const view = computed(() => {
  if (!v.value) return props.p.live ? { label: '준비 중', short: '준비 중', hint: '심사를 준비하고 있습니다.', pct: 0 } : null
  if (!props.p.live && hold.value) {
    const s = STAGES[hold.value]
    return { n: s.n, label: `${s.t} 100%`, short: `${s.s} 100%`, hint: s.hint, pct: 100 }
  }
  return { ...v.value, pct: Math.max(0, Math.min(100, v.value.stagePct)) }
})
defineExpose({ v })
</script>

<style scoped>
.pb3 { position: relative; overflow: hidden; min-width: 150px; white-space: nowrap; gap: 6px; background: var(--seg); border-color: var(--line2); color: var(--ink); cursor: pointer }
.pb3:hover { border-color: color-mix(in srgb, var(--pri) 45%, var(--line2)) }
.pb3.sm { padding: 0 8px; font-size: 12px; min-width: 0; gap: 5px }
/* 버튼 안 채움 = 지금 단계 진행률 */
.pb3::before { content: ''; position: absolute; inset: 0; width: var(--pg); background: color-mix(in srgb, var(--pri) 26%, transparent); transition: width .4s linear }
.pb3 > * { position: relative }
.pb3 > span { font-variant-numeric: tabular-nums }
/* 단계 표시: 상자 없이 보라 글자 */
.pb3 .pb3-n { flex: none; color: var(--pri); font-weight: 800 }
</style>
