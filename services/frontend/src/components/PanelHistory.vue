<!-- 심사위원 구성 기록: 연습 · 실전을 나란히 두 줄(열)로 한눈에. 같은 기준선(맨 위 = 최근)에서 시작하고, 열마다 따로 스크롤됩니다.
     심사위원 설정 모달과 같은 크기(980 · 같은 높이)로 열려서 화면이 튀지 않습니다. -->
<template>
  <Modal title="심사위원 구성 기록" :sub="p.name" icon="history" :width="980" body-class="jfix" @close="emit('close')">
    <div class="ph-cols">
      <section v-for="m in ['practice', 'real']" :key="m" class="ph-col">
        <header class="ph-ch"><span class="mdb" :class="m">{{ MODES[m].label }}</span><em>{{ byMode(m).length }}개</em><small>최근 순</small></header>
        <div class="ph-list">
          <div v-for="k in byMode(m)" :key="k.id" class="ph-row">
            <div class="ph-top">
              <template v-if="renaming === k.id">
                <input ref="nameEl" v-model="draft" class="ph-in" maxlength="20" placeholder="구성 이름" @keyup.enter="saveName(k)" @keyup.esc="renaming = null" />
                <button class="btn sm pri" @click="saveName(k)">저장</button>
              </template>
              <template v-else>
                <b>{{ k.name || k.from }}</b>
                <button class="ph-ib" aria-label="이름 바꾸기" @click="startRename(k)"><Icon n="edit" :s="13" /></button>
                <small>{{ k.name ? k.from + ' · ' : '' }}{{ fmtMD(k.at) }}</small>
              </template>
            </div>
            <ul class="ph-js">
              <li v-for="j in k.panel" :key="j.id || j.key">
                <span class="ph-f" v-html="faceSvg(j)" />
                <b>{{ seatName(k.panel, j) }}</b>
                <span class="ph-d">{{ [j.sub, j.rank].filter(Boolean).join(' · ') }}</span>
                <i :class="stKey(j.stance)">{{ j.stance }}</i>
              </li>
            </ul>
            <button class="btn sm pri ph-load" @click="emit('load', k)">불러오기</button>
          </div>
          <p v-if="!byMode(m).length" class="ph-none">{{ MODES[m].label }} 기록이 없습니다.</p>
        </div>
      </section>
    </div>
    <template #foot>
      <button class="btn" style="margin-left:auto" @click="emit('close')">이전</button>
    </template>
  </Modal>
</template>

<script setup>
import { nextTick, ref } from 'vue'
import { fmtMD, renamePanel } from '../lib/store'
import { MODES, STANCES, seatName, faceSvg } from '../lib/panel'
import Modal from './Modal.vue'
import Icon from './Icon.vue'

const props = defineProps({ p: Object })
const emit = defineEmits(['close', 'load'])
// 모드별 기록 (최근이 위)
const byMode = (m) => props.p.panels.filter((k) => (k.mode || 'practice') === m).sort((a, b) => b.at - a.at)
const renaming = ref(null)
const draft = ref('')
const nameEl = ref(null)
const stKey = (k) => STANCES.find((s) => s.k === k).key
function startRename(k) {
  renaming.value = k.id
  draft.value = k.name || ''
  nextTick(() => nameEl.value?.[0]?.focus())
}
function saveName(k) { renamePanel(props.p, k.id, draft.value); renaming.value = null }
</script>

<style scoped>
.ph-cols { flex: 1; min-height: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 16px }
.ph-col { min-height: 0; display: flex; flex-direction: column; border: 1px solid var(--line); border-radius: 12px; background: var(--soft); overflow: hidden }
.ph-ch { flex: none; display: flex; align-items: center; gap: 8px; padding: 12px 16px; border-bottom: 1px solid var(--line); background: var(--card) }
.ph-ch em { font-style: normal; font-size: 13px; font-weight: 700; color: var(--ink) }
.ph-ch small { margin-left: auto; font-size: 12px; color: var(--ink3) }
.ph-list { flex: 1; min-height: 0; overflow-y: auto; scrollbar-gutter: stable; padding: 12px 8px 12px 12px; display: flex; flex-direction: column; gap: 10px }
.ph-row { flex: none; border: 1px solid var(--line); border-radius: 10px; padding: 12px 14px; background: var(--card); display: flex; flex-direction: column; gap: 8px }
.ph-top { display: flex; align-items: center; gap: 6px }
.ph-top b { font-size: 14px; color: var(--ink) }
.ph-top small { margin-left: auto; font-size: 12px; color: var(--ink3) }
.ph-ib { width: 24px; height: 24px; border: 0; border-radius: 6px; background: none; color: var(--ink3); cursor: pointer; display: inline-flex; align-items: center; justify-content: center }
.ph-ib:hover { background: var(--seg); color: var(--ink) }
.ph-in { flex: 1; height: 32px; padding: 0 10px; border: 1px solid var(--pri); border-radius: 8px; background: var(--field); color: var(--ink); font: inherit; font-size: 13px; outline: 0 }
.ph-js { list-style: none; display: flex; flex-direction: column; gap: 4px; font-size: 13px }
.ph-js li { display: grid; grid-template-columns: 26px auto minmax(0, 1fr) auto; align-items: center; gap: 8px; line-height: 1.4 }
.ph-f { width: 26px; height: 26px; border-radius: 50%; overflow: hidden; background: var(--seg) }
.ph-f :deep(svg) { width: 100%; height: 100%; display: block }
.ph-js b { font-weight: 700; color: var(--ink); white-space: nowrap }
.ph-d { color: var(--ink3); word-break: keep-all }
.ph-js i { font-style: normal; font-weight: 700; white-space: nowrap }
.ph-js i.friendly { color: var(--ok) } .ph-js i.neutral { color: var(--ink3) } .ph-js i.hostile { color: var(--bad) }
.ph-load { align-self: flex-end }
.ph-none { padding: 30px 0; text-align: center; font-size: 13px; color: var(--ink3) }
.btn.sm { height: 32px; padding: 0 12px; font-size: 12px }
</style>
