<!-- 다중 선택 상자: 개별 다중 선택 + 전체 선택/해제 지원 (SelectBox와 동일한 시각·Teleport 방식). 선택 표시는 서비스 공통인 동그라미 + 체크 아이콘 -->
<template>
  <button ref="btn" type="button" class="sb-btn" :class="{ on: open, off: !opts.length, miss: invalid }" :disabled="!opts.length" @click.stop="toggle">
    <span :class="{ ph: !selected.length }">{{ summary }}</span>
    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="m6 9 6 6 6-6" /></svg>
  </button>
  <Teleport to="body">
    <ul v-if="open" ref="listEl" class="sb-list" :style="pos" @click.stop>
      <li class="all" :class="{ on: allSelected }" @click="toggleAll">
        <span class="chk"><Icon v-if="allSelected" n="check" :s="11" :w="3" /></span>
        <span>{{ allSelected ? '전체 해제' : '전체 선택' }}</span>
      </li>
      <li v-for="o in opts" :key="o.v" :class="{ on: selected.includes(o.v) }" @click="toggleItem(o.v)">
        <span class="chk"><Icon v-if="selected.includes(o.v)" n="check" :s="11" :w="3" /></span>
        <span>{{ o.t }}</span>
      </li>
    </ul>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from './Icon.vue'
import { listWidth } from '../lib/listWidth'

const props = defineProps({
  modelValue: { type: Array, default: () => [] },
  options: { type: Array, default: () => [] },
  placeholder: { type: String, default: '선택' },
  invalid: Boolean,
})
const emit = defineEmits(['update:modelValue', 'change'])

const open = ref(false)
const btn = ref(null)
const listEl = ref(null)
const pos = ref({})

const opts = computed(() => (props.options || []).map((o) => (typeof o === 'string' ? { v: o, t: o } : o)))
const selected = computed(() => (props.modelValue || []).filter((v) => opts.value.some((o) => o.v === v)))
const allSelected = computed(() => opts.value.length > 0 && selected.value.length === opts.value.length)

const summary = computed(() => {
  if (!selected.value.length) return props.placeholder
  if (allSelected.value && opts.value.length > 1) return `전체 (${selected.value.length})`
  // 대표 이름은 누른 순서가 아니라 목록 순서로 첫 번째 (항상 같은 이름이 보이게)
  const first = opts.value.find((o) => selected.value.includes(o.v))?.t ?? selected.value[0]
  return selected.value.length === 1 ? first : `${first} 외 ${selected.value.length - 1}`
})

function toggle() {
  if (open.value) return (open.value = false)
  document.dispatchEvent(new Event('click'))
  // 폭: 가장 긴 세부분야 이름에 맞춰 넓어짐 (동그라미 · 여백 · 세로 스크롤 막대 몫 66px)
  const { r, w, left } = listWidth(btn.value, opts.value.map((o) => o.t), { min: 170, extra: 66 })
  const h = Math.min(260, (opts.value.length + 1) * 34 + 12)
  const up = r.bottom + 4 + h > window.innerHeight - 8
  pos.value = { left: left + 'px', width: w + 'px', top: (up ? r.top - 4 - h : r.bottom + 4) + 'px', maxHeight: h + 'px' }
  open.value = true
}

function update(next) {
  emit('update:modelValue', next)
  emit('change', next)
}

function toggleAll() {
  update(allSelected.value ? [] : opts.value.map((o) => o.v))
}

function toggleItem(v) {
  const next = selected.value.includes(v)
    ? selected.value.filter((x) => x !== v)
    : [...selected.value, v]
  update(next)
}

const close = () => (open.value = false)
const onScroll = (e) => { if (open.value && !listEl.value?.contains(e.target)) close() }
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
.sb-list li { display: flex; align-items: center; gap: 8px; padding: 5px 10px; border-radius: 6px; font-size: 13px; line-height: 1.45; color: var(--ink); cursor: pointer; word-break: keep-all; overflow-wrap: anywhere } /* 가로 스크롤 없이: 폭은 목록이 넓어지고, 화면보다 길면 줄바꿈 */
.sb-list li.all { border-bottom: 1px solid var(--line); margin-bottom: 3px; padding-bottom: 7px; font-weight: 700 }
.sb-list li:hover { background: var(--seg) }
.sb-list li.on { background: var(--chip); color: var(--chipT); font-weight: 700 }
.chk { width: 16px; height: 16px; border: 1.5px solid var(--line2); border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; font-size: 11px; flex: none }
.sb-list li.on .chk { background: var(--pri); border-color: var(--pri); color: #fff }
</style>
