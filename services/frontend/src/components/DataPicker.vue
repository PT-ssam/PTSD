<!-- 현장데이터 고르기 (심사위원 설정). 누른 버튼 아래에 뜨는 작은 목록. body로 옮겨 띄워 모달 · 스크롤 상자에 잘리지 않음 -->
<template>
  <Teleport to="body">
    <div class="dp" :style="pos" @click.stop>
      <!-- 고를 자료가 없으면 '연결 안 함'도 숨김 (안내 글과 현장데이터 관리만) -->
      <ul v-if="items.length" :role="single ? 'radiogroup' : undefined" :aria-label="single ? '현장데이터 연결' : undefined">
        <li v-if="single">
          <label><input type="radio" name="session-field-data" :checked="!modelValue.length" @change="toggle(null)" /><span><b>연결 안 함</b></span></label>
        </li>
        <li v-for="d in items" :key="d.id">
          <label :class="{ off: d.status !== 'ready' }">
            <input :type="single ? 'radio' : 'checkbox'" :name="single ? 'session-field-data' : undefined" :checked="modelValue.includes(d.id)" :disabled="d.status !== 'ready'" @change="toggle(d.id)" />
            <span><b>{{ d.name }}</b><small>{{ d.status === 'ready' ? `${fmtMD(d.at)} · 질문 ${d.extracted}개` : `정리 중 ${d.progress}%` }}</small></span>
          </label>
        </li>
      </ul>
      <p v-if="loading" class="dp-none" role="status">현장데이터를 불러오는 중입니다.</p>
      <p v-else-if="failed" class="dp-none" role="status">현장데이터를 불러오지 못했습니다. <button type="button" @click="emit('retry')">다시 시도</button></p>
      <p v-else-if="!items.length" class="dp-none">{{ single ? '같은 분야에 등록한 현장데이터가 없습니다.' : '등록한 현장데이터가 없습니다.' }}</p>
      <button type="button" class="dp-go" @click="emit('manage')">현장데이터 관리<Icon n="right" :s="13" /></button>
    </div>
  </Teleport>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { store, fmtMD } from '../lib/store'
import Icon from './Icon.vue'


const props = defineProps({ modelValue: Array, anchor: Object, options: Array, single: Boolean, loading: Boolean, failed: Boolean })
const emit = defineEmits(['update:modelValue', 'close', 'manage', 'retry'])
const items = computed(() => props.options ?? [...(store.fieldData || [])].sort((a, b) => b.at - a.at))
const pos = ref({})
function place() {
  const r = props.anchor?.getBoundingClientRect()
  if (!r) return
  const W = Math.min(300, window.innerWidth - 16), H = 320
  const left = Math.max(8, Math.min(r.right - W, window.innerWidth - W - 8))
  const below = window.innerHeight - r.bottom > H
  pos.value = below ? { left: left + 'px', top: r.bottom + 6 + 'px' } : { left: left + 'px', bottom: window.innerHeight - r.top + 6 + 'px' }
}
function toggle(id) {
  if (props.single) {
    emit('update:modelValue', id == null ? [] : [id])
    emit('close')
    return
  }
  const has = props.modelValue.includes(id)
  emit('update:modelValue', has ? props.modelValue.filter((x) => x !== id) : [...props.modelValue, id])
}
const close = () => emit('close')
let armT = 0 // 여는 클릭이 바로 닫지 않게 한 박자 뒤에 바깥 클릭을 들음
onMounted(() => { place(); armT = setTimeout(() => document.addEventListener('click', close)); window.addEventListener('resize', close) })
onBeforeUnmount(() => { clearTimeout(armT); document.removeEventListener('click', close); window.removeEventListener('resize', close) })
</script>

<style scoped>
.dp { position: fixed; z-index: 1200; width: 280px; max-width: calc(100vw - 16px); padding: 6px; border: 1px solid var(--line2); border-radius: 12px; background: var(--card); box-shadow: 0 16px 40px -16px rgba(20, 10, 60, .45); animation: dropIn .18s cubic-bezier(.2, .7, .2, 1) both }
ul { list-style: none; margin: 0; padding: 0; max-height: 220px; overflow-y: auto }
label { display: flex; align-items: flex-start; gap: 10px; padding: 8px; border-radius: 8px; cursor: pointer }
label:hover { background: var(--soft) }
label.off { opacity: .55; cursor: default }
input { margin-top: 3px; accent-color: var(--pri); width: 15px; height: 15px; flex: none }
label span { display: flex; flex-direction: column; min-width: 0 }
label b { font-size: 13px; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
label small { font-size: 12px; color: var(--ink3) }
.dp-none { margin: 0; padding: 12px 8px; font-size: 13px; line-height: 1.5; color: var(--ink3); text-align: center }
.dp-go { margin-top: 4px; width: 100%; height: 36px; border: 0; border-top: 1px solid var(--line); border-radius: 0 0 8px 8px; padding: 0; background: none; font: inherit; font-size: 12.5px; font-weight: 700; color: var(--chipT); cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 4px }
.dp-go:hover { background: var(--soft) }
</style>
