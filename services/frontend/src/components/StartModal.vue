<!-- 시작: 자동 구성(또는 바꾼 구성)의 심사위원을 보여 주고, 모드를 고른 뒤 장치 점검 후 시작. 연습은 일부 위원만 고를 수 있음. -->
<template>
  <Modal v-if="!check && !confirm" title="심사 시작" :sub="p.name" icon="play" :width="720" @close="emit('close')">
    <div class="sm-modes">
      <button v-for="m in MODE_CARDS" :key="m.key" class="sm-mode" :class="{ on: mode === m.key }" @click="mode = m.key">
        <span class="sm-mi"><Icon :n="m.icon" :s="18" /></span>
        <div><b>{{ MODES[m.key].long }}<em>{{ nextSeq(p, m.key) }}회차</em></b><p>{{ m.desc }}</p></div>
      </button>
    </div>

    <div class="sm-pick">
      <b class="sm-lab">심사위원 정보<em>{{ mode === 'practice' ? '연습할 위원만 고를 수 있습니다.' : '모든 위원이 참여합니다.' }}</em></b>
      <div class="sm-js" :class="{ ro: mode !== 'practice' }">
        <button v-for="j in panel" :key="j.id" :class="{ on: mode !== 'practice' || picked.includes(j.id) }" :tabindex="mode === 'practice' ? 0 : -1" @click="mode === 'practice' && toggle(j.id)">
          <span class="sm-f" v-html="faceSvg(j)" /><span class="sm-ck"><Icon n="check" :s="8" :w="3.4" /></span>
          <div><b>{{ seatName(panel, j) }}<i :class="affinityOf(j).key">{{ affinityOf(j).k }}</i></b><small>{{ [j.sub, j.rank].filter(Boolean).join(' · ') }}</small></div>
        </button>
      </div>
    </div>

    <p v-if="failed" role="status">심사위원 선택지를 불러오지 못했습니다. <button @click="reload">다시 시도</button></p>
      <p v-else-if="loading" role="status">심사위원 선택지를 불러오는 중입니다.</p>
      <p v-else-if="!isPanelValid(panel)" role="status">심사위원 설정에서 현재 사용할 수 있는 선택지를 골라 주세요.</p>
    <dl class="sm-sum">
      <div><dt>질문 분야</dt><dd>{{ useSome ? keys.join(' · ') : 'RFP 배점 기준' }}</dd></div>
      <div><dt>심사위원</dt><dd>{{ shown.length }}명 · {{ panelText(shown) }}</dd></div>
      <div v-if="rs"><dt>질문 평가 반영</dt><dd>{{ rs }}</dd></div>
    </dl>

    <template #foot>
      <button class="btn sm-re" @click="emit('resetup')">심사위원 설정</button>
      <button class="btn pri" :class="{ off: !canStart }" :disabled="!canStart" @click="check = true">장치 점검 후 시작<Icon n="right" :s="15" /></button>
    </template>
  </Modal>
  <MicCheckModal v-if="check" @close="check = false" @done="check = false; confirm = true" />
  <Confirm v-if="confirm" :title="`${MODES[mode].long}로 시작할까요?`" icon="mic" ok="시작" cancel="취소" @ok="go" @cancel="confirm = false">
    <p>시작하면 녹음이 켜집니다.</p>
  </Confirm>
</template>

<script setup>
import { computed, ref } from 'vue'
import { usePersonaOptions } from '../lib/personaOptions'
import { useRouter } from 'vue-router'
import { nextSeq, setPending, startMode, rateSummary, skipTitles } from '../lib/store'
import { MODES, affinityOf, faceSvg, seatName, panelText } from '../lib/panel'
import Modal from './Modal.vue'
import MicCheckModal from './MicCheckModal.vue'
import Confirm from './Confirm.vue'
import Icon from './Icon.vue'

const props = defineProps({ p: Object, mode: String, cats: Array })
const emit = defineEmits(['close', 'resetup', 'started'])
const router = useRouter()
const MODE_CARDS = [
  { key: 'practice', icon: 'target', desc: '원하는 위원만 골라 연습' },
  { key: 'real', icon: 'flag', desc: 'RFP 평가 항목 배점에 맞춰 출제' },
]
const mode = ref(props.mode || startMode(props.p))
const check = ref(false)
const confirm = ref(false)
const panel = props.p.prep.panel
const picked = ref(props.cats ? panel.filter((j) => props.cats.includes(j.key)).map((j) => j.id) : [])
const toggle = (id) => (picked.value = picked.value.includes(id) ? picked.value.filter((x) => x !== id) : [...picked.value, id])
// 연습: 고른 위원만. 아무도 안 고르면 전체(RFP 배점 기준)
const useSome = computed(() => mode.value === 'practice' && picked.value.length)
const shown = computed(() => (useSome.value ? panel.filter((j) => picked.value.includes(j.id)) : panel))
const keys = computed(() => [...new Set(shown.value.map((j) => j.key))])
const { isPanelValid, loading, failed, reload } = usePersonaOptions()
const canStart = computed(() => isPanelValid(panel) && shown.value.length > 0)
const rs = computed(() => rateSummary(props.p))

function go() {
  if (!canStart.value) {
    confirm.value = false
    return
  }
  setPending(props.p.id, { mode: mode.value, cats: useSome.value ? keys.value : [], panel: shown.value, full: panel, skip: skipTitles(props.p) })
  emit('started')
  router.push(`/proposals/${props.p.id}/sim`)
}
</script>

<style scoped>
.sm-modes { display: grid; grid-template-columns: 1fr 1fr; gap: 10px }
.sm-mode { display: flex; align-items: center; gap: 12px; text-align: left; padding: 14px 16px; border: 1.5px solid var(--line2); border-radius: 12px; background: var(--card); color: var(--ink); font: inherit; cursor: pointer }
.sm-mode:hover { border-color: var(--pri) }
.sm-mode.on { border-color: var(--pri); background: var(--chip) }
.sm-mi { width: 36px; height: 36px; border-radius: 10px; flex: none; display: flex; align-items: center; justify-content: center; background: var(--seg); color: var(--ink2) }
.sm-mode.on .sm-mi { background: var(--pri); color: #fff }
.sm-mode b { display: flex; align-items: center; gap: 8px; font-size: 14px }
.sm-mode b em { font-style: normal; font-size: 11px; font-weight: 700; color: var(--ink3); background: var(--seg); border-radius: 6px; padding: 2px 7px }
.sm-mode.on b em { background: var(--card); color: var(--chipT) }
.sm-mode p { margin-top: 2px; font-size: 12px; color: var(--ink2) }
.sm-pick { margin-top: 18px }
.sm-lab { display: flex; align-items: baseline; gap: 8px; font-size: 13px; color: var(--ink) }
.sm-lab em { font-style: normal; font-size: 12px; font-weight: 500; color: var(--ink3) }
.sm-js.ro button { cursor: default }
/* 실전: 모든 위원이 나오므로 전부 고른 모양으로 */
.sm-js button { position: relative; padding-right: 28px !important }
.sm-ck { position: absolute; top: 8px; right: 8px; width: 14px; height: 14px; border-radius: 50%; border: 1.5px solid var(--line2); background: var(--card); color: transparent; display: flex; align-items: center; justify-content: center }
.sm-js button.on .sm-ck { background: var(--pri); border-color: var(--pri); color: #fff }
/* 실전: 연습에서 고른 것과 같은 모양(연보라 + 보라 선)으로 전부 선택. 체크는 작게 */
.sm-chk { display: inline-flex; align-items: center; gap: 10px; font-size: 13px; font-weight: 700; color: var(--ink); cursor: pointer }
.sm-chk input { position: absolute; opacity: 0; pointer-events: none }
.sm-chk .box { width: 20px; height: 20px; border-radius: 6px; border: 2px solid var(--line2); display: flex; align-items: center; justify-content: center; color: transparent }
.sm-chk input:checked + .box { background: var(--pri); border-color: var(--pri); color: #fff }
.sm-js { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; margin-top: 10px }
.sm-js button { display: flex; align-items: center; gap: 12px; padding: 10px 12px; border: 1px solid var(--line2); border-radius: 10px; background: var(--card); color: var(--ink); font: inherit; text-align: left; cursor: pointer; min-width: 0 }
.sm-js button:hover { border-color: var(--pri) }
.sm-js button.on { border-color: color-mix(in srgb, var(--pri) 30%, var(--line2)); background: var(--chip) } /* 선은 연하게, 바탕 연보라로 고른 것 표시 */
.sm-js div { min-width: 0 }
.sm-js div { flex: 1 }
.sm-js b { display: flex; align-items: center; gap: 6px; font-size: 14px }
.sm-js b i { font-style: normal; font-size: 11px; font-weight: 700; padding: 1px 7px; border-radius: 10px; background: var(--seg); color: var(--ink3) }
.sm-js b i.friendly { background: var(--okBg); color: var(--ok) }
.sm-js b i.hostile { background: var(--badBg); color: var(--bad) }
.sm-js small { display: block; margin-top: 3px; font-size: 12px; line-height: 1.4; color: var(--ink2); word-break: keep-all }
.sm-f { width: 36px; height: 36px; border-radius: 50%; overflow: hidden; flex: none; background: var(--seg) }
.sm-f :deep(svg) { width: 100%; height: 100% }
.sm-sum { margin-top: 18px; border-top: 1px solid var(--line) }
.sm-sum > div { display: flex; justify-content: space-between; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--line); font-size: 13px }
.sm-sum dt { color: var(--ink3) }
.sm-sum dd { color: var(--ink); font-weight: 600; text-align: right }
.sm-re { margin-right: auto }
</style>
