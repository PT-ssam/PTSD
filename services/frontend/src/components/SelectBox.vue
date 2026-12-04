<!-- 고르기 상자: 브라우저 기본 select 대신 일정 화면의 시간 고르기와 같은 모양의 목록.
     목록은 body로 옮겨 띄워서(Teleport) 모달 · 스크롤 상자에 잘리지 않습니다. -->
<template>
  <button ref="btn" type="button" class="sb-btn" :class="{ on: open, off: !opts.length, miss: invalid }" :disabled="!opts.length" @click.stop="toggle">
    <span :class="{ ph: !picked }">{{ picked ? label(modelValue || '') : placeholder }}</span>
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="m6 9 6 6 6-6" /></svg>
  </button>
  <Teleport to="body">
    <ul v-if="open" ref="listEl" class="sb-list" :style="pos" @click.stop>
      <li v-for="o in opts" :key="o.v" :class="{ on: o.v === modelValue }" @click="choose(o.v)">{{ o.t }}</li>
    </ul>
  </Teleport>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { listWidth } from '../lib/listWidth'

// options: ['값', ...] 또는 [{ v, t }, ...]
// placeholder: 아직 안 골랐을 때 글자 / clearable: 고른 항목을 다시 누르면 선택 해제('')
const props = defineProps({ modelValue: String, options: Array, placeholder: { type: String, default: '선택' }, clearable: Boolean, invalid: Boolean }) // invalid: 꼭 골라야 하는데 비어 있음(빨간 테두리)
const emit = defineEmits(['update:modelValue', 'change'])
const open = ref(false)
const btn = ref(null)
const listEl = ref(null)
const pos = ref({})
const opts = computed(() => props.options.map((o) => (typeof o === 'string' ? { v: o, t: o } : o)))
const label = (v) => opts.value.find((o) => o.v === v)?.t ?? v
// 고른 값이 있나: 빈 값('')도 목록에 있는 선택지면 고른 것 (예: 세부분야 '분야 전체')
const picked = computed(() => !!props.modelValue || opts.value.some((o) => o.v === ''))

function toggle() {
  if (open.value) return (open.value = false)
  document.dispatchEvent(new Event('click')) // 다른 열린 목록 닫기
  const r = btn.value.getBoundingClientRect()
  const h = Math.min(240, opts.value.length * 34 + 10)
  const up = r.bottom + 4 + h > window.innerHeight - 8
  const { w, left } = listWidth(btn.value, opts.value.map((o) => o.t), { min: 140, extra: 42 }) // 가장 긴 항목에 맞춰 넓어짐
  pos.value = { left: left + 'px', width: w + 'px', top: (up ? r.top - 4 - h : r.bottom + 4) + 'px', maxHeight: h + 'px' }
  open.value = true
  nextTick(() => listEl.value?.querySelector('.on')?.scrollIntoView({ block: 'nearest' }))
}
function choose(v) {
  open.value = false
  if (v === props.modelValue) {
    if (!props.clearable) return
    v = ''
  }
  emit('update:modelValue', v)
  emit('change', v)
}
const close = () => (open.value = false)
const onScroll = (e) => { if (open.value && !listEl.value?.contains(e.target)) close() } // 바깥이 스크롤되면 닫기
onMounted(() => { document.addEventListener('click', close); window.addEventListener('resize', close); window.addEventListener('scroll', onScroll, true) })
onBeforeUnmount(() => { document.removeEventListener('click', close); window.removeEventListener('resize', close); window.removeEventListener('scroll', onScroll, true) })
</script>

<style scoped>
.sb-btn { width: 100%; min-width: 0; height: 32px; padding: 0 9px 0 11px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field); color: var(--ink); font: inherit; font-size: 13px; font-weight: 600; display: flex; align-items: center; justify-content: space-between; gap: 6px; cursor: pointer; text-align: left }
.sb-btn span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
.sb-btn span.ph { color: var(--ink4); font-weight: 500 }
.sb-btn.miss { border-color: color-mix(in srgb, var(--bad) 55%, transparent) }
.sb-btn.off { cursor: default; opacity: .55 } .sb-btn.off:hover { border-color: var(--line2) }
.sb-btn svg { flex: none; color: var(--ink3); transition: transform .15s }
.sb-btn:hover, .sb-btn.on { border-color: var(--pri) }
.sb-btn.on svg { transform: rotate(180deg) }
.sb-list { position: fixed; z-index: 1000; overflow: auto; list-style: none; margin: 0; padding: 4px; background: var(--card); border: 1px solid var(--line2); border-radius: 10px; box-shadow: 0 16px 40px -16px rgba(20, 10, 60, .4) }
.sb-list { overflow-x: hidden }
.sb-list li { padding: 5px 10px; border-radius: 6px; font-size: 13px; line-height: 1.45; color: var(--ink); cursor: pointer; word-break: keep-all; overflow-wrap: anywhere }
.sb-list li:hover { background: var(--seg) }
.sb-list li.on { background: var(--chip); color: var(--chipT); font-weight: 700 }
</style>
