<!-- 시간 고르기: 누르면 30분 단위 목록이 펼쳐집니다.
     목록은 body 위에 띄워서(Teleport) 상자 크기를 늘리거나 스크롤을 만들지 않습니다. 아래 자리가 모자라면 위로 엽니다. -->
<template>
  <div class="ts" @click.stop>
    <button ref="btn" type="button" class="ts-btn" :class="{ on: open, set: !!modelValue }" @click="toggle"><Icon n="clock" :s="14" />{{ label(modelValue) }}</button>
    <Teleport to="body">
      <ul v-if="open" ref="listEl" class="ts-list" :style="pos" @click.stop>
        <li v-for="t in slots" :key="t" :class="{ on: t === modelValue, off: min && t <= min }" @click="choose(t)">{{ label(t) }}</li>
      </ul>
    </Teleport>
  </div>
</template>

<script setup>
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from './Icon.vue'

const props = defineProps({ modelValue: String, min: String })
const emit = defineEmits(['update:modelValue'])
const open = ref(false)
const btn = ref(null)
const listEl = ref(null)
const pos = ref({})
const slots = Array.from({ length: 48 }, (_, i) => `${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}`)
// 24시간 표기(13:30). 오전 · 오후 글자가 없어 좁은 칸에서도 한 줄로 들어감
const label = (t) => t || '시간'
function toggle() {
  if (open.value) return (open.value = false)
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
function choose(t) { if (props.min && t <= props.min) return; emit('update:modelValue', t); open.value = false }
const close = () => (open.value = false)
const onScroll = (e) => { if (open.value && !listEl.value?.contains(e.target)) close() }
onMounted(() => { document.addEventListener('click', close); window.addEventListener('resize', close); window.addEventListener('scroll', onScroll, true) })
onBeforeUnmount(() => { document.removeEventListener('click', close); window.removeEventListener('resize', close); window.removeEventListener('scroll', onScroll, true) })
</script>

<style scoped>
.ts { position: relative; flex: 1; min-width: 0 }
.ts-btn { width: 100%; height: 36px; padding: 0 10px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field); color: var(--ink3); font: inherit; font-size: 13px; font-weight: 500; display: flex; align-items: center; gap: 6px; cursor: pointer; font-variant-numeric: tabular-nums }
.ts-btn.set { color: var(--ink); font-weight: 700 } /* 고른 시간은 굵게 */
.ts-btn svg { color: var(--ink3) }
.ts-btn:hover, .ts-btn.on { border-color: var(--pri) }
.ts-list { position: fixed; z-index: 1000; overflow: auto; list-style: none; margin: 0; padding: 4px; background: var(--card); border: 1px solid var(--line2); border-radius: 10px; box-shadow: 0 16px 40px -16px rgba(20, 10, 60, .4) }
.ts-list li { white-space: nowrap; text-align: center; padding: 7px 10px; border-radius: 6px; font-size: 13px; color: var(--ink); cursor: pointer; font-variant-numeric: tabular-nums }
.ts-list li:hover { background: var(--seg) }
.ts-list li.on { background: var(--chip); color: var(--chipT); font-weight: 700 }
.ts-list li.off { color: var(--ink4); cursor: default; background: none }
</style>
