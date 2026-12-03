<!-- 현장데이터 등록 · 수정 창 (제안 추가 창과 같은 모양: 보라 머리, 칸 아래 빨간 안내, 닫기는 X 하나)
     mode
     · 'new'  : 1 기본 정보(자료 이름 · 출처 프로젝트 · 제안 결과) → 2 질의응답(질문 카드 여러 개) → 등록
     · 'info' : 기본 정보를 고치고, 새 질문을 추가 (상세 제목 옆 연필). 있던 질문은 여기서 고치지 않음
     · 'qa'   : 질문 하나만 고침 (현장 Q&A 줄의 연필)
     · 빠진 칸은 '다음' · '등록' · '저장'을 누른 뒤에만 빨갛게 알림 -->
<template>
  <Modal :title="TITLE[mode]" icon="db" :width="600" body-class="fdm" @close="!busy && emit('close')">
    <template v-if="mode === 'new'" #head>
      <div class="stp">
        <span class="si" :class="step === 1 ? 'on' : 'dn'"><i><Icon v-if="step > 1" n="check" :s="11" :w="3" /><template v-else>1</template></i>기본 정보</span>
        <span class="sl"><Icon n="right" :s="13" /></span>
        <span class="si" :class="{ on: step === 2 }"><i>2</i>질의응답</span>
      </div>
    </template>

    <template v-if="showInfo">
      <div class="row">
        <span class="lab">자료 이름<em>*</em></span>
        <label class="fld" :class="{ err: (tried1 && !d.name.trim()) || dupName }"><input v-model="d.name" maxlength="100" placeholder="예: ○○공사 통합 데이터 허브 구축" @keyup.enter="mode === 'new' ? next() : save()" /></label>
        <p v-if="tried1 && !d.name.trim()" class="ferr">자료 이름을 입력해 주세요.</p>
        <p v-else-if="dupName" class="ferr">같은 이름의 현장데이터가 이미 있습니다.</p>
      </div>
      <div v-if="!LIVE || mode === 'new'" class="row">
        <span class="lab">출처 프로젝트</span>
        <SelectBox v-model="sourceProjectId" :options="sourceProjects" clearable />
      </div>
      <!-- 실서버 수정: 서버가 출처 프로젝트 변경을 아직 받지 않아 보여 주기만 -->
      <div v-else class="row">
        <span class="lab">출처 프로젝트</span>
        <div class="fld fdm-ro">{{ sourceName }}</div>
        <p class="fdm-hint">출처 프로젝트는 등록할 때만 정할 수 있습니다.</p>
      </div>
      <div class="row">
        <span class="lab">제안 결과</span>
        <div class="fdm-res" role="radiogroup" aria-label="제안 결과">
          <button v-for="r in RESULTS" :key="r.v" type="button" role="radio" :aria-checked="d.result === r.v" :class="[r.v, { on: d.result === r.v }]" @click="d.result = r.v"><i><Icon :n="r.i" :s="13" :w="2.6" /></i>{{ r.t }}</button>
        </div>
      </div>
    </template>

    <!-- 질문 카드: 등록 2단계 · 질문 하나 수정 · (기본 정보 수정 창) 새로 추가하는 질문 -->
    <template v-if="!showInfo || (!LIVE && mode === 'info')">
      <p v-if="LIVE && fieldsFailed" class="ferr" role="alert">분야를 불러오지 못했습니다. <button type="button" class="btn sm" @click="reloadFields">다시 시도</button></p>
      <p v-if="mode === 'info' && d.qa.length" class="fdm-sub">새로 추가할 질문</p>
      <div v-for="(x, i) in d.qa" :key="x.k" class="fdm-qa">
        <div v-if="mode !== 'qa'" class="fdm-qt"><b>{{ mode === 'info' ? `새 질문 ${i + 1}` : `질문 ${i + 1}` }}</b><button v-if="mode === 'info' || d.qa.length > 1" type="button" class="fdm-x" aria-label="이 질문 빼기" @click="d.qa.splice(i, 1)"><Icon n="x" :s="15" /></button></div>
        <div class="fdm-g">
          <div><span class="lab">분야<em>*</em></span><SelectBox v-model="x.personaFieldId" :options="fieldOpts" :invalid="tried2 && !okField(x)" /></div>
          <div v-if="!editingQuestion"><span class="lab">출처<em>*</em></span><SelectBox v-model="x.sourceType" :options="SOURCES" :invalid="tried2 && !x.sourceType" /></div>
        </div>
        <div><span class="lab">받은 질문<em>*</em></span><textarea v-model="x.q" :class="{ err: tried2 && !x.q.trim() }" maxlength="1500" :disabled="busy" rows="2" placeholder="예: 병행 운영 기간에 데이터 정합성은 어떻게 보장합니까?" /></div>
        <div><span class="lab">답변</span><textarea v-model="x.a" maxlength="3000" :disabled="busy" rows="3" /></div>
        <p v-if="tried2 && missOf(x)" class="ferr">{{ missOf(x) }}</p>
      </div>
      <button v-if="mode !== 'qa'" type="button" class="fdm-add" :disabled="busy || d.qa.length >= 24" @click="addQa()"><Icon n="plus" :s="14" />질문 추가</button>
    </template>

    <template #foot>
      <span class="h" />
      <template v-if="mode === 'new' && step === 1">
        <button class="btn" :class="d.name.trim() ? 'pri' : 'off'" @click="next">다음</button>
      </template>
      <template v-else>
        <button v-if="mode === 'new'" class="btn" :disabled="busy" @click="step = 1">이전</button>
        <button class="btn" :class="okNow && !busy ? 'pri' : 'off'" :disabled="busy" @click="save">{{ busy ? '저장 중…' : mode === 'new' ? '등록' : '저장' }}</button>
      </template>
    </template>
  </Modal>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { store } from '../lib/store'
import Modal from './Modal.vue'
import SelectBox from './SelectBox.vue'
import Icon from './Icon.vue'
import { LIVE } from '../lib/mode'
import { personaOptionsData, usePersonaOptions } from '../lib/personaOptions'

// item: 고칠 자료 (목업) · mode: 'new' | 'info' | 'qa' · qaIndex: 고칠 질문 번호(0부터, 없으면 새 질문)
const props = defineProps({ busy: Boolean, item: Object, mode: { type: String, default: 'new' }, qaIndex: Number, names: { type: Array, default: () => [] } }) // names: 다른 현장데이터 이름(중복 막기)
const editingQuestion = LIVE && props.mode === 'qa' && props.qaIndex != null
const emit = defineEmits(['close', 'save'])
const TITLE = { new: '현장데이터 등록', info: '현장데이터 수정', qa: '질문 수정' }
if (props.mode === 'qa' && props.qaIndex == null) TITLE.qa = '질문 추가'
const SOURCES = [{ v: 'REVIEW', t: '실제 심사' }, { v: 'REHEARSAL', t: '발표 리허설' }]
const RESULTS = [{ v: 'win', t: '수주', i: 'check' }, { v: 'lose', t: '탈락', i: 'x' }, { v: 'unknown', t: '모름', i: 'info' }]
const step = ref(1)
const showInfo = computed(() => props.mode === 'info' || (props.mode === 'new' && step.value === 1))
const tried1 = ref(false) // '다음' · '저장'을 누른 뒤에만 빠진 칸 알림
const tried2 = ref(false)
let qk = 0
const d = reactive({ name: props.item?.name || '', result: props.item?.result || 'unknown', qa: [] })
const addQa = (x = {}) => d.qa.push({ k: ++qk, q: x.q || '', a: x.a || '', personaFieldId: String(x.personaFieldId ?? x.field ?? ''), sourceType: x.sourceType || '' })
if (props.mode === 'qa') addQa(props.qaIndex != null ? props.item?.qa?.[props.qaIndex] : {})
else if (props.mode === 'new') addQa()
const { failed: fieldsFailed, reload: reloadFields } = usePersonaOptions()
// 분야 목록: 백엔드는 서버 분야(id · 이름), 목업은 5개 고정 분야(id = 이름)
const MOCK_FIELDS = ['사업', '기술', '수행', '재무', '운영'].map((name) => ({ id: name, name }))
const fields = computed(() => (LIVE ? personaOptionsData()?.fields ?? [] : MOCK_FIELDS))
const originalField = editingQuestion ? props.item?.qa?.[props.qaIndex] : null
const fieldOpts = computed(() => {
  const options = fields.value.map(f => ({ v: String(f.id), t: `${f.name} 위원` }))
  if (originalField && !options.some(option => option.v === originalField.personaFieldId)) {
    options.push({ v: originalField.personaFieldId, t: originalField.field })
  }
  return options
})
const okField = (x) => fieldOpts.value.some(option => option.v === x.personaFieldId)
// 빠진 칸 안내 (분야 · 출처 · 받은 질문)
function missOf(x) {
  const m = [!okField(x) && '분야', !editingQuestion && !x.sourceType && '출처', !x.q.trim() && '받은 질문'].filter(Boolean)
  if (!m.length) return ''
  const w = m.at(-1), jong = (w.charCodeAt(w.length - 1) - 0xac00) % 28 // 받침 있으면 '을'
  return `${m.join(' · ')}${jong ? '을' : '를'} 입력해 주세요.`
}
const sourceProjectId = ref(props.item?.sourceProjectId ? String(props.item.sourceProjectId) : '')
const sourceProjects = computed(() => store.proposals.filter((p) => (LIVE ? p.live : true)).map((p) => ({ v: String(p.id), t: p.name })))
const sourceName = computed(() => {
  const id = props.item?.sourceProjectId
  if (!id) return '없음'
  return store.proposals.find((p) => String(p.id) === String(id))?.name || '삭제된 제안'
})
// 이름 중복: 공백 · 대소문자 무시, 지금 고치는 자료 자신은 빼고
// 제안 이름(#177)과 같은 규칙: 앞뒤 공백만 빼고 글자가 똑같으면 중복
const norm = (x) => String(x || '').trim()
// 수정은 이름을 바꿨을 때만 검사 (이미 겹쳐 있던 예전 자료도 결과 · 다른 칸은 저장할 수 있게)
const dupName = computed(() => props.mode !== 'qa' && !!d.name.trim() && !(props.mode === 'info' && norm(d.name) === norm(props.item?.name)) && props.names.some((n) => norm(n) === norm(d.name)))
const ok2 = computed(() => d.qa.every((x) => !missOf(x)))
const okNow = computed(() => (props.mode === 'info' ? !!d.name.trim() && !dupName.value && ok2.value : ok2.value))
function next() {
  tried1.value = true
  if (d.name.trim() && !dupName.value) step.value = 2
}
const qaOut = (x) => ({ personaFieldId: x.personaFieldId, question: x.q.trim(), answer: x.a.trim() || null, sourceType: x.sourceType })
// 저장: 등록은 요청 본문 그대로, 수정은 { info } 또는 { qa, qaIndex }
function save() {
  if (props.mode === 'info') {
    tried1.value = true
    tried2.value = true
    if (!d.name.trim() || dupName.value || !ok2.value) return
    return emit('save', { info: { title: d.name.trim(), sourceProjectId: sourceProjectId.value || null, result: d.result }, added: d.qa.map(qaOut) })
  }
  tried2.value = true
  if (!ok2.value) return
  if (props.mode === 'qa') return emit('save', { qa: qaOut(d.qa[0]), qaIndex: props.qaIndex })
  if (!d.name.trim() || dupName.value) return
  const body = { title: d.name.trim(), qaItems: d.qa.map(qaOut) }
  if (sourceProjectId.value) body.sourceProjectId = sourceProjectId.value
  body.result = LIVE ? d.result.toUpperCase() : d.result
  emit('save', body)
}
</script>

<style scoped>
.row { display: flex; flex-direction: column }
.fdm-ro { display: flex; align-items: center; color: var(--ink2); background: var(--soft); cursor: default }
.fdm-hint { margin: 6px 0 0; font-size: 12px; color: var(--ink3) }
.fld input { flex: 1; min-width: 0; border: 0; outline: 0; background: none; font: inherit; color: var(--ink) }
.fld:focus-within { border-color: var(--pri) }
/* 고르기 상자: 입력 칸(.fld)과 같은 높이 · 굵기 */
.fdm-qa :deep(.sb-btn), .row :deep(.sb-btn) { height: 38px; padding: 0 10px 0 12px; font-weight: 500 }
/* 질문 카드 */
.fdm-qa { flex: none; display: flex; flex-direction: column; gap: 12px; padding: 14px; border: 1px solid var(--line); border-radius: 12px; background: color-mix(in srgb, var(--soft) 50%, var(--card)) }
.fdm-sub { margin: 4px 0 -4px; font-size: 13px; font-weight: 700; color: var(--ink2) }
.fdm-qt { display: flex; align-items: center; justify-content: space-between; min-height: 28px } .fdm-qt b { font-size: 13px; color: var(--chipT) }
.fdm-g { display: grid; grid-template-columns: 1fr 1fr; gap: 12px }
.fdm-qa .lab { margin-bottom: 5px }
.fdm-qa textarea { display: block; width: 100%; padding: 9px 11px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field); font: inherit; font-size: 13px; line-height: 1.5; color: var(--ink); resize: vertical; outline: 0 }
.fdm-qa textarea:focus { border-color: var(--pri) }
.fdm-qa textarea.err { border-color: var(--bad) }
.fdm-qa .ferr { margin-top: -4px }
.fdm-x { width: 28px; height: 28px; border: 0; border-radius: 8px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.fdm-x:hover { background: var(--badBg); color: var(--bad) }
.fdm-add { flex: none; width: 100%; height: 40px; border: 1.5px dashed var(--line2); border-radius: 10px; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink2); cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 6px }
.fdm-add:hover:not(:disabled) { border-color: var(--pri); color: var(--pri) }
/* 제안 결과: 아이콘이 있는 세 칸 */
.fdm-res { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 8px }
.fdm-res button { display: flex; align-items: center; justify-content: center; gap: 7px; height: 38px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field); font: inherit; font-size: 13px; font-weight: 600; color: var(--ink2); cursor: pointer; transition: border-color .15s, background .15s, color .15s }
.fdm-res button i { width: 20px; height: 20px; border-radius: 50%; display: flex; align-items: center; justify-content: center; background: var(--seg); color: var(--ink4) }
.fdm-res button:hover { border-color: var(--ink4) }
.fdm-res .win.on { border-color: var(--ok); background: var(--okBg); color: var(--ok) } .fdm-res .win.on i { background: var(--ok); color: #fff }
.fdm-res .lose.on { border-color: var(--bad); background: var(--badBg); color: var(--bad) } .fdm-res .lose.on i { background: var(--bad); color: #fff }
.fdm-res .unknown.on { border-color: var(--ink3); background: var(--seg); color: var(--ink) } .fdm-res .unknown.on i { background: var(--ink3); color: #fff }
@media (max-width: 760px) { .fdm-g { grid-template-columns: 1fr } }
</style>

<style>
/* 창 몸통(모달 안으로 옮겨져 scoped가 닿지 않음): 단계가 바뀌어도 높이 그대로 */
.modal .mbd.fdm { display: flex; flex-direction: column; gap: 14px; max-height: min(62vh, 560px); overflow-y: auto; padding-top: 20px } /* 내용만큼만 (길어지면 안에서 스크롤) */
</style>
