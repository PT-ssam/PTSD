<!-- 심사위원 구성 기록: 연습 · 실전을 한 목록으로 (맨 위 = 최근). 회차 · 날짜 · 위원(얼굴 · 분야 · 우호도)만 짧게 보여 줍니다.
     심사위원 설정 모달과 같은 크기(980 · 같은 높이)로 열려서 화면이 튀지 않습니다. -->
<template>
  <Modal title="심사위원 구성 기록" :sub="p.name" icon="history" :width="980" body-class="jfix" @close="emit('close')">
    <div class="ph-list">
      <div v-for="k in list" :key="k.id" class="ph-row">
        <div class="ph-top">
          <span class="mdb" :class="k.mode">{{ MODES[k.mode].label }}</span>
          <b>{{ k.from.replace(/^(연습|실전) /, '') }}</b>
          <small>{{ fmtMD(k.at) }} · {{ k.panel.length }}명</small>
          <button class="btn sm pri ph-load" @click="emit('load', k)">불러오기</button>
        </div>
        <ul class="ph-js">
          <li v-for="j in k.panel" :key="j.id || j.key" :title="[j.sub, j.rank].filter(Boolean).join(' · ')">
            <span class="ph-f" v-html="faceSvg(j)" />
            <span class="ph-t"><b>{{ j.key }}</b><small>{{ j.rank }}</small></span>
            <i :class="affinityOf(j).key" />
          </li>
        </ul>
      </div>
      <p v-if="!list.length" class="ph-none">구성 기록이 없습니다.</p>
    </div>
    <template #foot>
      <button class="btn" style="margin-left:auto" @click="emit('close')">이전</button>
    </template>
  </Modal>
</template>

<script setup>
import { computed } from 'vue'
import { fmtMD } from '../lib/store'
import { MODES, affinityOf, faceSvg } from '../lib/panel'
import Modal from './Modal.vue'

const props = defineProps({ p: Object })
const emit = defineEmits(['close', 'load'])
const list = computed(() => [...props.p.panels].sort((a, b) => b.at - a.at))
</script>

<style scoped>
.ph-list { flex: 1; min-height: 0; overflow-y: auto; scrollbar-gutter: stable; display: flex; flex-direction: column; gap: 8px; padding: 2px }
.ph-row { flex: none; border: 1px solid var(--line); border-radius: 12px; padding: 12px 14px; background: var(--card); display: flex; flex-direction: column; gap: 10px }
.ph-top { display: flex; align-items: center; gap: 8px }
.ph-top b { font-size: 14px; color: var(--ink) }
.ph-top small { font-size: 12px; color: var(--ink3) }
.ph-load { margin-left: auto }
.ph-js { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px }
.ph-js li { display: flex; align-items: center; gap: 7px; padding: 4px 10px 4px 4px; border-radius: 20px; background: var(--soft); border: 1px solid var(--line) }
.ph-f { width: 26px; height: 26px; border-radius: 50%; overflow: hidden; background: var(--seg); flex: none }
.ph-f :deep(svg) { width: 100%; height: 100%; display: block }
.ph-t { display: flex; align-items: baseline; gap: 5px; white-space: nowrap }
.ph-t b { font-size: 12.5px; font-weight: 700; color: var(--ink) }
.ph-t small { font-size: 11.5px; color: var(--ink3) }
/* 우호도는 색 점으로만 (우호 초록 · 중립 회색 · 공격 빨강) */
.ph-js i { width: 7px; height: 7px; border-radius: 50%; background: var(--ink4) }
.ph-js i.friendly { background: var(--ok) } .ph-js i.hostile { background: var(--bad) }
.ph-none { padding: 30px 0; text-align: center; font-size: 13px; color: var(--ink3) }
.btn.sm { height: 30px; padding: 0 12px; font-size: 12px }
</style>
