<!-- 시작: 모드를 고르고 심사위원을 확인한 뒤 장치 점검 후 시작.
     연습: 내가 꾸린 구성 중 일부 위원만 골라서 / 실전: RFP 기본 위원(분야 고정) + 추가한 위원 전원 (5~10명).
     백엔드 연결 모드의 실전은 아직 저장된 구성 그대로 (기본 구성으로 회차를 만드는 백엔드 규칙이 필요) -->
<template>
  <Modal v-if="!check && !confirm" title="심사 시작" :sub="p.name" icon="play" :width="720" @close="emit('close')">
    <div class="sm-modes">
      <button v-for="m in MODE_CARDS" :key="m.key" class="sm-mode" :class="{ on: mode === m.key }" @click.stop="pickMode(m.key)">
        <span class="sm-mi"><Icon :n="m.icon" :s="18" /></span>
        <div><b>{{ MODES[m.key].long }}<em>{{ nextSeq(p, m.key) }}회차</em></b><p>{{ m.desc }}</p></div>
      </button>
      <!-- 실전은 5명 이상: 모자라면 실전 카드 바로 아래 작은 경고 (일정 화면 항목 지우기 확인과 같은 모양) -->
      <div v-if="realWarn" class="sm-wp" role="alert" @click.stop>
        <p><b>실전 모드는 심사위원 {{ REAL_MIN }}인 이상이 필요합니다.</b></p>
        <div><button type="button" class="sm-wb" @click="realWarn = false">닫기</button><button type="button" class="sm-wb red" @click="realWarn = false; emit('resetup')">심사위원 설정</button></div>
      </div>
    </div>

    <div class="sm-pick">
      <b class="sm-lab">심사위원 정보</b>
      <div class="sm-js" :class="{ ro: mode !== 'practice' }">
        <button v-for="j in panel" :key="j.id" :class="{ on: mode !== 'practice' || picked.includes(j.id) }" :tabindex="mode === 'practice' ? 0 : -1" @click="mode === 'practice' && toggle(j.id)">
          <span class="sm-f" v-html="faceSvg(j)" /><span class="sm-ck"><Icon n="check" :s="8" :w="3.4" /></span>
          <div><b><span class="sm-nm">{{ withRank(seatName(panel, j), j) }}</span><i :class="affinityOf(j).key">{{ affinityOf(j).k }}</i></b><small>{{ j.sub || (j.key ? '분야 전체' : '') }}</small>
            <small v-if="dataName(j)" class="sm-data-indicator" :title="dataName(j)"><Icon n="db" :s="12" />{{ dataName(j) }}</small>
          </div>
        </button>
      </div>
    </div>

    <p v-if="failed" role="status">심사위원 선택지를 불러오지 못했습니다. <button @click="reload">다시 시도</button></p>
      <p v-else-if="loading" role="status">심사위원 선택지를 불러오는 중입니다.</p>
      <p v-else-if="!isPanelValid(panel)" role="status">심사위원 설정에서 현재 사용할 수 있는 선택지를 골라 주세요.</p>
    <dl class="sm-sum">
      <div><dt>질문 분야</dt><dd>{{ useSome ? keys.join(' · ') || '-' : 'RFP 배점 기준' }}</dd></div>
      <div><dt>심사위원</dt><dd>{{ shown.length }}인 · {{ panelText(shown) }}</dd></div>
    </dl>

    <template #foot>
      <button class="btn sm-re" @click="emit('resetup')">심사위원 설정</button>
      <button class="btn pri" :class="{ off: !canStart }" :disabled="!canStart" @click="check = true">장치 점검 후 시작<Icon n="right" :s="15" /></button>
    </template>
  </Modal>
  <MicCheckModal v-if="check" @close="check = false" :keep-input="p.live" @done="checked" />
  <Confirm v-if="confirm" :title="`${MODES[mode].long}로 시작할까요?`" icon="mic" :ok="starting ? undefined : '시작'" :cancel="starting ? undefined : '취소'" :dismissable="!starting" @ok="go" @cancel="cancelConfirmation">
    <p>{{ starting ? '회차를 열고 있습니다.' : '시작하면 녹음이 켜집니다.' }}</p>
  </Confirm>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { usePersonaOptions } from '../lib/personaOptions'
import { useRouter } from 'vue-router'
import { store, nextSeq, setPending, startMode, toast } from '../lib/store'
import { MODES, affinityOf, faceSvg, seatName, withRank, panelText, defaultPanel } from '../lib/panel'
import { TEMPLATES } from '../lib/templates'
import { handOffInput, takeInput } from '../lib/audio'
import { sessions } from '../lib/api'
import { LIVE } from '../lib/mode'
import Modal from './Modal.vue'
import MicCheckModal from './MicCheckModal.vue'
import Confirm from './Confirm.vue'
import Icon from './Icon.vue'

const props = defineProps({ p: Object, mode: String, cats: Array })
const emit = defineEmits(['close', 'resetup', 'started'])
const router = useRouter()
const MODE_CARDS = [
  { key: 'practice', icon: 'target', desc: '원하는 위원만 골라 연습' },
  // 실전: 구성한 위원 전원 (RFP 기본 위원 + 추가한 위원)
  { key: 'real', icon: 'flag', desc: 'RFP 기본 위원 + 추가한 위원 모두 참여' },
]
// 실전은 위원 5명 이상일 때만
const REAL_MIN = 5
const mode = ref(props.mode === 'real' && props.p.prep.panel.length < REAL_MIN ? 'practice' : props.mode || startMode(props.p))
const check = ref(false)
const confirm = ref(false)
// 목업: RFP 기본 구성(p.base)이 없으면 한 번 만들어 둠 (심사위원 설정의 기본 위원 기준)
if (!LIVE && !props.p.base) props.p.base = JSON.parse(JSON.stringify(defaultPanel(TEMPLATES[props.p.template])))
// 실전 · 연습 모두 심사위원 설정의 구성(RFP 기본 위원 + 추가한 위원)을 씀. 실전은 전원, 연습은 고른 위원만
const panel = computed(() => props.p.prep.panel)
const realShort = computed(() => mode.value === 'real' && panel.value.length < REAL_MIN)
const realWarn = ref(false)
function pickMode(m) {
  realWarn.value = m === 'real' && props.p.prep.panel.length < REAL_MIN // 목업 · 실서버 모두: 5명이 안 되면 안내
  if (!realWarn.value) mode.value = m
}
// 경고 밖을 누르면 닫힘
const closeWarn = () => (realWarn.value = false)
onMounted(() => document.addEventListener('click', closeWarn))
onBeforeUnmount(() => document.removeEventListener('click', closeWarn))
// 연습에서 고른 위원. 대시보드에서 분야를 정해 열면 그 분야 위원을, 위원이 한 명뿐이면 그 위원을 미리 골라 둠
const prepPanel = props.p.prep.panel
const picked = ref(props.cats ? prepPanel.filter((j) => props.cats.includes(j.key)).map((j) => j.id) : prepPanel.length === 1 ? [prepPanel[0].id] : [])
const toggle = (id) => (picked.value = picked.value.includes(id) ? picked.value.filter((x) => x !== id) : [...picked.value, id])
// 연습: 고른 위원만 (한 명도 안 고르면 시작할 수 없음) / 실전: 전원
const useSome = computed(() => mode.value === 'practice')
const shown = computed(() => (useSome.value ? panel.value.filter((j) => picked.value.includes(j.id)) : panel.value))
const keys = computed(() => [...new Set(shown.value.map((j) => j.key))])
const { isPanelValid, loading, failed, reload } = usePersonaOptions()
const canStart = computed(() => isPanelValid(panel.value) && shown.value.length > 0 && !realShort.value)

let input = null
function checked(value) {
  input = value
  check.value = false
  confirm.value = true
}
function cancelConfirmation() {
  input?.close()
  input = null
  confirm.value = false
}
onBeforeUnmount(cancelConfirmation)

const starting = ref(false)
async function go() {
  if (starting.value) return
  if (!canStart.value) {
    cancelConfirmation()
    return
  }
  if (props.p.live) {
    if (!input) {
      confirm.value = false
      check.value = true
      return
    }
    starting.value = true
    try {
      const prep = props.p.prep
      const body = { projectId: String(props.p.id), personaSetId: prep.personaSetId, mode: mode.value.toUpperCase() }
      if (shown.value.length < panel.value.length) {
        if (shown.value.some(seat => !seat.personaId)) throw new Error('심사위원 구성을 다시 불러와 주세요.')
        body.participantPersonaIds = shown.value.map(seat => String(seat.personaId))
      }
      const { sessionId } = await sessions.create(body)
      if (!input) return // 요청 도중 시작 화면 자체를 벗어난 경우
      handOffInput(sessionId, input)
      input = null
      props.p.pending = { sessionId: String(sessionId), mode: mode.value, seq: nextSeq(props.p, mode.value), panel: [...shown.value] } // seq: 상단 바 '실전 N회차'
      emit('started')
      try {
        await router.push({ name: 'live-sim', params: { id: props.p.id, sessionId } })
      } finally {
        takeInput(sessionId)?.close()
      }
    } catch (error) {
      toast(error.message || '회차를 시작하지 못했습니다.')
    } finally {
      starting.value = false
      cancelConfirmation()
    }
    return
  }
  setPending(props.p.id, { mode: mode.value, cats: useSome.value ? keys.value : [], panel: shown.value, full: panel.value })
  emit('started')
  router.push(`/proposals/${props.p.id}/sim`)
}
// 위원에게 연결한 현장데이터 이름 (백엔드: fieldDataTitle, 목업: 브라우저에 저장한 자료)
const dataName = (j) => j.fieldDataTitle || (store.fieldData || []).find((d) => j.data?.includes(d.id))?.name || ''
</script>

<style scoped>
.sm-modes { position: relative; display: grid; grid-template-columns: 1fr 1fr; gap: 10px }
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
.sm-js b { display: flex; align-items: center; gap: 6px; font-size: 14px; min-width: 0 }
.sm-nm { white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.sm-js b i { flex: none; white-space: nowrap; font-style: normal; font-size: 11px; font-weight: 700; padding: 1px 7px; border-radius: 10px; background: var(--seg); color: var(--ink3) }
.sm-js b i.friendly { background: var(--okBg); color: var(--ok) }
.sm-js b i.hostile { background: var(--badBg); color: var(--bad) }
.sm-js .sm-data-indicator { display: flex; align-items: center; gap: 4px; color: var(--chipT) }
.sm-js small { display: block; margin-top: 3px; font-size: 12px; line-height: 1.4; color: var(--ink2); word-break: keep-all }
.sm-f { width: 36px; height: 36px; border-radius: 9px; overflow: hidden; flex: none; background: var(--seg) }
.sm-f :deep(svg) { width: 100%; height: 100% }
.sm-sum { margin-top: 18px; border-top: 1px solid var(--line) }
.sm-sum > div { display: flex; justify-content: space-between; gap: 12px; padding: 10px 0; border-bottom: 1px solid var(--line); font-size: 13px }
.sm-sum dt { color: var(--ink3) }
.sm-sum dd { color: var(--ink); font-weight: 600; text-align: right }
.sm-re { margin-right: auto }
/* 실전 5명 미만 경고: 실전 카드 아래 작은 창 (일정 화면 항목 지우기 확인과 같은 모양 · 색) */
.sm-wp { position: absolute; z-index: 3; top: calc(100% + 8px); right: 0; padding: 14px; border: 1px solid var(--line2); border-radius: 12px; background: var(--card); box-shadow: 0 16px 40px -16px rgba(20, 10, 60, .4); display: flex; flex-direction: column; gap: 12px; white-space: nowrap }
.sm-wp p { display: flex; flex-direction: column; gap: 3px }
.sm-wp p b { font-size: 13px; color: var(--ink) }
.sm-wp > div { display: flex; justify-content: flex-end; gap: 6px }
.sm-wb { height: 28px; padding: 0 12px; border: 0; border-radius: 8px; background: var(--seg); font: inherit; font-size: 12.5px; font-weight: 600; color: var(--ink2); cursor: pointer }
.sm-wb:hover { background: var(--line2) }
.sm-wb.red { background: var(--bad); color: #fff }

@media screen and (max-width: 719px) {
  .sm-js { grid-template-columns: minmax(0, 1fr) }
  /* 모드 카드: 아이콘을 빼고 제목 · 회차를 한 줄로 */
  .sm-modes { gap: 8px }
  .sm-mode { padding: 12px; gap: 0 }
  .sm-mi { display: none }
  .sm-mode b { white-space: nowrap; gap: 6px }
}
</style>
