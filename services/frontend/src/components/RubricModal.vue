<!-- 채점 기준 보기: 지표 하나의 1~10점 기준(평가표). 지금 받은 점수 줄을 강조하고 그 줄로 스크롤.
     점수가 없으면(정확성 해당 없음) 맨 위에 안내 -->
<template>
  <Modal :title="`${METRICS[m]} 채점 기준`" icon="info" :width="640" body-class="rb" @close="emit('close')">
    <p v-if="v == null && m === 0" class="rb-na"><b>해당 없음</b> 이 답변에는 사실 주장이 없어 정확성을 채점하지 않았습니다. 평균에서도 빠집니다.</p>
    <ol ref="listEl" class="rb-list">
      <li v-for="(t, i) in RUBRIC[m]" :key="i" :class="{ on: v === i + 1 }">
        <span class="rb-n">{{ i + 1 }}</span><p>{{ t }}</p>
      </li>
    </ol>
    <ul class="rb-rules"><li v-for="r in RUBRIC_RULES" :key="r">{{ r }}</li></ul>
  </Modal>
</template>

<script setup>
import { nextTick, onMounted, ref } from 'vue'
import { METRICS } from '../lib/templates'
import { RUBRIC, RUBRIC_RULES } from '../lib/rubric'
import Modal from './Modal.vue'

// m: 지표 번호(0 정확성 · 1 논리성 · 2 설득력 · 3 대응태도), v: 받은 점수(없으면 null)
const props = defineProps({ m: Number, v: Number })
const emit = defineEmits(['close'])
const listEl = ref(null)
onMounted(() => nextTick(() => listEl.value?.querySelector('.on')?.scrollIntoView({ block: 'center' })))
</script>

<style scoped>
:global(.mbd.rb) { overflow-x: hidden }
.rb-na { margin: 0 0 12px; padding: 10px 12px; border-radius: 8px; background: var(--soft); font-size: 13px; color: var(--ink2) }
.rb-na b { margin-right: 6px; color: var(--ink) }
.rb-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px }
.rb-list li { display: grid; grid-template-columns: 28px minmax(0, 1fr); align-items: start; gap: 10px; padding: 9px 10px; border-radius: 8px }
.rb-list li.on { background: var(--chip); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--pri) 40%, transparent) }
.rb-n { width: 26px; height: 26px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; padding-top: 1px; background: var(--seg); font-size: 12.5px; font-weight: 800; color: var(--ink2); font-variant-numeric: tabular-nums }
.rb-list li.on .rb-n { background: var(--pri); color: #fff }
.rb-list p { min-width: 0; margin: 3px 0 0; font-size: 13px; line-height: 1.6; color: var(--ink2); word-break: keep-all; overflow-wrap: anywhere }
.rb-list li.on p { color: var(--ink); font-weight: 600 }
.rb-rules { margin: 14px 0 0; padding: 12px 14px 12px 28px; border-radius: 8px; background: var(--soft); font-size: 12px; line-height: 1.6; color: var(--ink3) }
</style>
