<!-- 심사위원 설정: 시작 모달에서 엽니다. 처음엔 지금 구성(자료 분석 때 자동으로 만든 구성 또는 바꾼 구성)이 나옵니다.
     얼굴(= 음성팩) · 분야 · 세부 분야 · 직책 · 우호도 중 하나라도 바꾸고 확인하면 질문을 다시 만듭니다(메인에 '질문 생성 중 N%'). 최대 10명.
     위원이 많아져도 모달 크기는 그대로, 목록만 스크롤됩니다. -->
<template>
  <Modal v-if="!hist" title="심사위원 설정" :sub="p.name" icon="users" :width="980" body-class="jfix" @close="emit('close')">
    <div class="js-bar">
      <b>심사위원 <em>{{ panel.length }}/{{ MAX_JUDGES }}명</em></b>
      <div class="js-tools">
        <button class="btn sm" :class="{ off: !p.panels.length }" :disabled="!p.panels.length" @click="hist = true"><Icon n="history" :s="14" />구성 기록<em v-if="p.panels.length" class="cntp">{{ p.panels.length }}</em></button>
        <button class="btn sm" @click="reset">기본값</button>
      </div>
    </div>

    <div class="js-line js-headl"><div class="js-head"><span /><span>분야</span><span>세부 분야</span><span>직책</span><span>우호도</span></div><span /></div>
    <div class="js-list">
      <div v-for="j in panel" :key="j.id" class="js-line">
        <div class="js-row">
          <div class="js-fw">
            <button class="js-face" :class="{ on: facePick === j.id }" aria-label="얼굴 바꾸기" @click.stop="facePick = facePick === j.id ? null : j.id"><span v-html="faceSvg(j)" /></button>
            <i class="js-fe" aria-hidden="true"><Icon n="edit" :s="10" :w="2.4" /></i>
            <div v-if="facePick === j.id" class="js-fp" @click.stop>
              <template v-for="g in ['남', '여']" :key="g">
                <div class="js-fpr">
                  <button v-for="f in FACE_IDS.filter((x) => FACE_META[x].g === g)" :key="f" :class="{ on: j.face === f }" @click="j.face = f; facePick = null"><span v-html="FACE[f]" /></button>
                </div>
              </template>
            </div>
          </div>
          <SelectBox v-model="j.key" :options="fieldOpts" @change="j.sub = subsOf(j.key)[0]" />
          <SelectBox v-model="j.sub" :options="subsOf(j.key)" />
          <SelectBox v-model="j.rank" :options="RANKS" />
          <div class="js-st" role="radiogroup" aria-label="우호도">
            <button v-for="s in STANCES" :key="s.k" :class="[s.key, { on: j.stance === s.k }]" @click="j.stance = s.k"><i />{{ s.k }}</button>
          </div>
        </div>
        <button class="js-x" aria-label="이 위원 빼기" :disabled="panel.length <= 1" @click="panel.splice(panel.indexOf(j), 1)"><Icon n="x" :s="16" /></button>
      </div>
    </div>
    <button class="js-add" :disabled="panel.length >= MAX_JUDGES" @click="add"><Icon n="plus" :s="14" />{{ panel.length >= MAX_JUDGES ? `최대 ${MAX_JUDGES}명까지` : '심사위원 추가' }}</button>

    <template #foot>
      <button class="btn" style="margin-left:auto" @click="emit('back')">이전</button>
      <button class="btn pri" @click="ok">확인</button>
    </template>
  </Modal>
  <PanelHistory v-else :p="p" @close="hist = false" @load="load" />
</template>

<script setup>
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { prepare, toast, MAX_JUDGES } from '../lib/store'
import SelectBox from './SelectBox.vue'
import { TEMPLATES } from '../lib/templates'
import { RANKS, STANCES, FACE_IDS, defaultPanel, categories, faceSvg, randomFace, newSeat, newSeatId, subsOf } from '../lib/panel'
import { FACE, FACE_META } from '../lib/faces'
import Modal from './Modal.vue'
import PanelHistory from './PanelHistory.vue'
import Icon from './Icon.vue'

const props = defineProps({ p: Object })
const emit = defineEmits(['close', 'back', 'done'])
const tpl = TEMPLATES[props.p.template]
const fields = categories(tpl)
const fieldOpts = fields.map((c) => ({ v: c.key, t: `${c.key} 위원` }))
const hist = ref(false)
const facePick = ref(null)
const closePick = () => (facePick.value = null)
onMounted(() => document.addEventListener('click', closePick))
onBeforeUnmount(() => document.removeEventListener('click', closePick))

const copyPanel = (list) => {
  const used = []
  return list.slice(0, MAX_JUDGES).map((j) => {
    const face = FACE_META[j.face] ? j.face : randomFace(used)
    used.push(face)
    return { ...j, id: newSeatId(), face, sub: subsOf(j.key).includes(j.sub) ? j.sub : subsOf(j.key)[0] }
  })
}
// 처음 여는 구성: 직전 회차 구성(회차가 없으면 자동 구성, 그 뒤 바꿨으면 바꾼 구성)
const start = props.p.prep?.panel
const panel = reactive(start ? copyPanel(start) : defaultPanel(tpl))

function add() { if (panel.length < MAX_JUDGES) panel.push(newSeat(fields[0].key, panel.map((j) => j.face))) }
// 기본값 = 자료 분석 때 자동으로 만든 구성
function reset() { panel.splice(0, panel.length, ...(props.p.base ? copyPanel(props.p.base) : defaultPanel(tpl))) }
function load(k) {
  panel.splice(0, panel.length, ...copyPanel(k.panel))
  hist.value = false
  toast(`${k.name ? `'${k.name}'(${k.from})` : k.from} 구성을 적용했습니다.`)
}
function ok() {
  // 얼굴도 음성팩이 바뀌므로 바뀐 것으로 봅니다. 하나도 안 바꿨으면 시작 모달로 돌아감
  const sig = (xs) => JSON.stringify(xs.map((j) => [j.face, j.key, j.sub, j.rank, j.stance]))
  if (sig(props.p.prep?.panel || []) === sig(panel)) return emit('back')
  prepare(props.p, panel)
  emit('done')
  toast('바뀐 심사위원에 맞춰 질문을 다시 만듭니다. 다 되면 시작할 수 있습니다.')
}
</script>

<style scoped>
.js-bar { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px }
.js-bar > b { font-size: 14px; color: var(--ink) }
.js-bar em { font-style: normal; font-weight: 600; color: var(--ink3); margin-left: 4px }
.js-tools { display: flex; gap: 6px }
.btn.sm { height: 32px; padding: 0 12px; font-size: 12px }
.cntp { font-style: normal; font-size: 11px; font-weight: 700; background: var(--chip); color: var(--chipT); border-radius: 10px; padding: 1px 7px }

/* 한 줄: [얼굴 | 분야 | 세부 분야 | 직책 | 우호도] 상자 + 상자 밖 빼기 버튼 */
.js-line { display: grid; grid-template-columns: minmax(0, 1fr) 32px; align-items: center; gap: 8px }
.js-head, .js-row { display: grid; grid-template-columns: 44px repeat(4, minmax(0, 1fr)); align-items: center; gap: 10px }
.js-head { padding: 0 13px 6px; font-size: 12px; font-weight: 700; color: var(--ink3) }
/* 머리글 글자를 아래 고르기 칸 안 글자와 같은 위치에 (칸 테두리 1 + 안쪽 여백 11) */
.js-head > span:not(:first-child) { padding-left: 12px }
.js-list { flex: 1; min-height: 0; display: flex; flex-direction: column; gap: 6px; overflow-y: auto; scrollbar-gutter: stable; padding: 2px }
.js-headl { scrollbar-gutter: stable; overflow-y: hidden; padding: 0 2px } /* 아래 목록(안쪽 여백 2 + 줄 테두리 1)과 칸 위치를 똑같이 */
.js-line { flex: none }
.js-row { padding: 8px 12px; border: 1px solid var(--line); border-radius: 12px; background: var(--card) }
.js-row:hover { border-color: var(--line2) }
.js-fw { position: relative }
.js-face { width: 44px; height: 44px; padding: 0; border: 2px solid transparent; border-radius: 50%; overflow: hidden; background: var(--seg); cursor: pointer; display: block }
.js-face:hover, .js-face.on { border-color: var(--pri) }
/* 얼굴을 바꿀 수 있다는 표시: 오른쪽 아래 연필 */
.js-fe { position: absolute; right: -3px; bottom: -3px; width: 18px; height: 18px; border-radius: 50%; background: var(--pri); color: #fff; border: 2px solid var(--card); display: flex; align-items: center; justify-content: center; pointer-events: none }
.js-face span, .js-fp span { display: block; width: 100%; height: 100% }
.js-face :deep(svg), .js-fp :deep(svg) { width: 100%; height: 100% }
.js-fp { position: absolute; z-index: 10; top: 50px; left: 0; display: flex; flex-direction: column; gap: 6px; padding: 12px; background: var(--card); border: 1px solid var(--line2); border-radius: 12px; box-shadow: 0 16px 40px -16px rgba(20, 10, 60, .4) }
.js-fpr + .js-fpr { padding-top: 8px; border-top: 1px solid var(--line) }
.js-fpr { display: grid; grid-template-columns: repeat(8, 44px); gap: 6px }
.js-fp button { width: 44px; height: 44px; padding: 0; border: 2px solid transparent; border-radius: 50%; overflow: hidden; background: var(--seg); cursor: pointer }
.js-fp button.on, .js-fp button:hover { border-color: var(--pri) }
/* 우호도: 회색 트랙 + 고른 칸만 흰 바탕. 색은 작은 점으로만 */
.js-st { display: grid; grid-template-columns: repeat(3, 1fr); padding: 3px; gap: 2px; border-radius: 9px; background: var(--seg) }
.js-st button { height: 28px; border: 0; border-radius: 7px; background: transparent; font: inherit; font-size: 12px; font-weight: 600; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 5px }
.js-st button:hover { color: var(--ink) }
.js-st button i { width: 6px; height: 6px; border-radius: 50%; background: currentColor; opacity: .5 }
.js-st button.on { background: var(--card); color: var(--ink); box-shadow: 0 1px 2px rgba(20, 10, 60, .12) }
.js-st button.on i { opacity: 1 }
.js-st button.friendly.on i { background: var(--ok) }
.js-st button.neutral.on i { background: var(--ink3) }
.js-st button.hostile.on i { background: var(--bad) }
.js-x { width: 32px; height: 32px; border: 0; border-radius: 8px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.js-x:hover:not(:disabled) { background: var(--badBg); color: var(--bad) }
.js-x:disabled { opacity: .3; cursor: default }
.js-add { flex: none; margin-top: 10px; width: 100%; height: 40px; border: 1.5px dashed var(--line2); border-radius: 10px; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink2); cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 6px }
.js-add:hover:not(:disabled) { border-color: var(--pri); color: var(--pri) }
.js-add:disabled { opacity: .5; cursor: default }
</style>
