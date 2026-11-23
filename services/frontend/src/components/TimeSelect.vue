<!-- 시간 고르기: 1분 단위로 직접 입력(예: 10:07, 1007, 9:5)하거나, 누르면 펼쳐지는 30분 단위 목록에서 고릅니다.
     입력은 칸을 벗어나거나 Enter 를 누르면 반영. 잘못된 시간이나 시작보다 이른 끝 시간은 원래 값으로 되돌림.
     목록은 body 위에 띄워서(Teleport) 상자 크기를 늘리거나 스크롤을 만들지 않습니다. 아래 자리가 모자라면 위로 엽니다. -->
<template>
  <div class="ts" @click.stop>
    <label ref="btn" class="ts-btn" :class="{ on: open, set: !!modelValue, bad }">
      <Icon n="clock" :s="14" />
      <input v-model="draft" class="ts-in" inputmode="numeric" maxlength="5" placeholder="시간" aria-label="시간 (예: 10:07)"
        @focus="openList" @mousedown="markDown" @click="toggle" @keydown.enter.prevent="commit(true)" @keydown.esc="cancel" @blur="commit(false)" />
    </label>
    <Teleport to="body">
      <ul v-if="open" ref="listEl" class="ts-list" :style="pos" @click.stop @mousedown.prevent>
        <li v-for="t in slots" :key="t" :class="{ on: t === modelValue, off: min && t <= min }" @mousedown.prevent="choose(t)">{{ t }}</li>
      </ul>
    </Teleport>
  </div>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import Icon from './Icon.vue'

const props = defineProps({ modelValue: String, min: String })
const emit = defineEmits(['update:modelValue'])
const open = ref(false)
const btn = ref(null)
const listEl = ref(null)
const pos = ref({})
const slots = Array.from({ length: 48 }, (_, i) => `${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}`) // 30분 단위
// 24시간 표기(13:30). 오전 · 오후 글자가 없어 좁은 칸에서도 한 줄로 들어감
const draft = ref(props.modelValue || '')
const bad = ref(false)
watch(() => props.modelValue, (v) => (draft.value = v || ''))
// 입력 → 'HH:MM'. 10:07 · 1007 · 10.07 · 9:5 · 930 을 받음. 틀리면 null
function parse(v) {
  const t = String(v).trim().replace(/[.\s]/g, ':')
  let h, m
  if (/^\d{1,2}:\d{1,2}$/.test(t)) [h, m] = t.split(':').map(Number)
  else if (/^\d{3,4}$/.test(t)) [h, m] = [Number(t.slice(0, -2)), Number(t.slice(-2))]
  else if (/^\d{1,2}$/.test(t)) [h, m] = [Number(t), 0]
  else return null
  if (h > 23 || m > 59) return null
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`
}
function commit(fromEnter) {
  if (chosen) { chosen = false; return } // 목록에서 고른 직후의 blur: 이미 반영함
  const t = parse(draft.value)
  if (!draft.value.trim()) { draft.value = props.modelValue || ''; open.value = false; return }
  if (!t || (props.min && t <= props.min)) {
    bad.value = true
    setTimeout(() => (bad.value = false), 1200)
    draft.value = props.modelValue || ''
  } else {
    draft.value = t
    if (t !== props.modelValue) emit('update:modelValue', t)
  }
  open.value = false
  if (fromEnter) btn.value?.querySelector('input')?.blur()
}
function cancel() { draft.value = props.modelValue || ''; open.value = false }
function openList() {
  if (open.value) return
  chosen = false
  document.dispatchEvent(new Event('click')) // 다른 열린 목록 닫기
  const r = btn.value.getBoundingClientRect()
  const below = window.innerHeight - r.bottom - 12
  const above = r.top - 12
  const h = Math.min(220, Math.max(below, above))
  const up = below < 220 && above > below
  pos.value = { left: r.left + 'px', width: r.width + 'px', top: (up ? r.top - 4 - h : r.bottom + 4) + 'px', maxHeight: h + 'px' }
  open.value = true
  nextTick(() => listEl.value?.querySelector('.on')?.scrollIntoView({ block: 'center' }))
}
// 열린 상태에서 칸을 다시 누르면 닫기 (처음 누를 때는 focus 로 열림)
let wasOpen = false
const markDown = () => { wasOpen = open.value }
function toggle() {
  if (wasOpen) { open.value = false; wasOpen = false } else openList()
}
let chosen = false
function choose(t) {
  if (props.min && t <= props.min) return
  chosen = true
  draft.value = t
  emit('update:modelValue', t)
  open.value = false
  btn.value?.querySelector('input')?.blur()
}
const close = () => (open.value = false)
const onScroll = (e) => { if (open.value && !listEl.value?.contains(e.target)) close() }
onMounted(() => { document.addEventListener('click', close); window.addEventListener('resize', close); window.addEventListener('scroll', onScroll, true) })
onBeforeUnmount(() => { document.removeEventListener('click', close); window.removeEventListener('resize', close); window.removeEventListener('scroll', onScroll, true) })
</script>

<style scoped>
.ts { position: relative; flex: 1; min-width: 0 }
.ts-btn { width: 100%; height: 36px; padding: 0 10px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field); color: var(--ink3); font: inherit; font-size: 13px; font-weight: 500; display: flex; align-items: center; gap: 6px; cursor: pointer; font-variant-numeric: tabular-nums }
.ts-btn.set { color: var(--ink); font-weight: 700 } /* 고른 시간은 굵게 */
.ts-btn { cursor: text }
.ts-in { flex: 1; min-width: 0; height: 100%; border: 0; background: none; outline: none; font: inherit; color: inherit; font-weight: inherit; font-variant-numeric: tabular-nums }
.ts-in::placeholder { color: var(--ink3); font-weight: 500 }
.ts-btn.bad { border-color: var(--bad); animation: tsShake .3s }
@keyframes tsShake { 25% { transform: translateX(-3px) } 75% { transform: translateX(3px) } }
.ts-btn svg { color: var(--ink3) }
.ts-btn:hover, .ts-btn.on { border-color: var(--pri) }
.ts-list { position: fixed; z-index: 1000; overflow: auto; list-style: none; margin: 0; padding: 4px; background: var(--card); border: 1px solid var(--line2); border-radius: 10px; box-shadow: 0 16px 40px -16px rgba(20, 10, 60, .4) }
.ts-list li { white-space: nowrap; text-align: center; padding: 7px 10px; border-radius: 6px; font-size: 13px; color: var(--ink); cursor: pointer; font-variant-numeric: tabular-nums }
.ts-list li:hover { background: var(--seg) }
.ts-list li.on { background: var(--chip); color: var(--chipT); font-weight: 700 }
.ts-list li.off { color: var(--ink4); cursor: default; background: none }
</style>
