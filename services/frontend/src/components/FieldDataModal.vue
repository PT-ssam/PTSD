<!-- 현장데이터 등록 · 수정 창 (기본 정보 → 자료, '다음'으로 넘어감). 현장 Q&A는 자료 단계에서 파일로 올리거나 2-1(Q&A 직접 작성)에서 씀. RFP · 제안서는 필수, 기타 참고자료는 선택.
     질문 · 배경 · 답변은 직접 쓰거나 TXT · DOCX 같은 파일로 등록. 이 단계에서는 심사위원과 연결하지 않음 -->
<template>
  <Modal :title="edit ? '현장데이터 수정' : '현장데이터 등록'" icon="db" :width="780" body-class="fdm" @close="!busy && emit('close')">
    <!-- 단계: 기본 정보 → 자료(파일 + 질의응답) -->
    <ol class="fdm-steps">
      <li v-for="(t, k) in STEPS" :key="t" :class="{ on: step === k + 1 && !sub, done: step > k + 1, go: canGo(k + 1) }" @click="canGo(k + 1) && ((step = k + 1), (sub = false))"><i><Icon v-if="step > k + 1" n="check" :s="12" :w="2.8" /><template v-else>{{ k + 1 }}</template></i>{{ t }}</li>
      <li v-if="sub" class="on sub"><i>2-1</i>Q&amp;A 직접 작성</li>
    </ol>

    <template v-if="step === 1">
      <!-- 입력 방법: 직접 입력 / 내 기록에서 가져오기 -->
      <div v-if="!LIVE && !edit" class="fdm-src" role="radiogroup" aria-label="입력 방법">
        <button type="button" role="radio" :aria-checked="src === 'new'" :class="{ on: src === 'new' }" @click="src = 'new'"><Icon n="edit" :s="16" /><span><b>직접 입력</b><small>자료와 질문을 하나씩 넣습니다.</small></span></button>
        <button type="button" role="radio" :aria-checked="src === 'mine'" :class="{ on: src === 'mine', off: !mine.length }" :disabled="!mine.length" @click="src = 'mine'"><Icon n="history" :s="16" /><span><b>내 기록에서 가져오기</b><small>{{ mine.length ? '연습한 제안의 질문 · 답변을 채웁니다.' : '결과가 나온 기록이 없습니다.' }}</small></span></button>
      </div>
      <div v-if="!LIVE && !edit && src === 'mine'" class="fdm-pick">
        <SelectBox v-model="pickP" :options="mine.map((p) => ({ v: p.id, t: p.name }))" placeholder="제안 고르기" />
        <button type="button" class="btn pri" :class="{ off: !pickP }" :disabled="!pickP" @click="fill">가져오기</button>
      </div>
      <div class="fdm-g">
        <label class="w2"><span class="lab">{{ LIVE ? '자료 이름' : '사업 이름' }}<em>*</em></span><span class="fld"><input v-model="d.name" :maxlength="LIVE ? 100 : 40" placeholder="예: ○○공사 통합 데이터 허브 구축" /></span></label>
        <label v-if="LIVE" class="w2">
          <span class="lab">출처 프로젝트</span>
          <select v-model="sourceProjectId">
            <option value="">선택 안 함</option>
            <option v-for="p in sourceProjects" :key="p.id" :value="String(p.id)">{{ p.name }}</option>
          </select>
        </label>
        <label v-if="!LIVE"><span class="lab">발주기관</span><span class="fld"><input v-model="d.org" maxlength="20" placeholder="예: ○○공사" /></span></label>
        <label v-if="!LIVE"><span class="lab">제안 연도</span><span class="fld"><input v-model.number="d.year" type="number" min="2000" :max="thisYear" /></span></label>
        <div v-if="!LIVE" class="w2"><span class="lab">제안 결과</span>
          <div class="fdm-res" role="radiogroup" aria-label="제안 결과">
            <button v-for="r in RESULTS" :key="r.v" type="button" role="radio" :aria-checked="d.result === r.v" :class="[r.v, { on: d.result === r.v }]" @click="d.result = r.v"><i><Icon :n="RES_ICON[r.v]" :s="13" :w="2.6" /></i>{{ r.t }}</button>
          </div>
        </div>
      </div>
    </template>

    <!-- 2단계: 자료 (파일 2 × 2 + 올릴 수 있는 형식 안내 + Q&A 직접 작성으로 가는 칸) -->
    <template v-else-if="!sub && !LIVE">
      <div class="fdm-files">
        <FileSlot v-for="sl in SLOTS" :key="sl.key" v-model="d.files[sl.key]" :def="sl" />
        <FileSlot v-model="d.qaFiles" :def="QA_SLOT" />
      </div>
      <button type="button" class="fdm-write" @click="openSub"><Icon n="edit" :s="16" /><span><b>Q&amp;A 직접 작성</b><small>{{ d.qa.length ? `직접 쓴 질문 ${d.qa.length}개` : '파일이 없으면 질문을 직접 씁니다.' }}</small></span><Icon n="right" :s="16" /></button>
      <p class="fdm-note"><Icon n="link" :s="14" />심사위원 연결은 등록한 뒤 심사 시작 → 심사위원 설정에서 합니다.</p>
    </template>

    <!-- 2-1: Q&A 직접 작성 (이 화면에서만 질문 카드를 씀) -->
    <template v-else>
      <p v-if="LIVE && fieldsFailed" class="fdm-need" role="alert">분야를 불러오지 못했습니다. <button type="button" class="btn sm" @click="reloadFields">다시 시도</button></p>
      <div v-for="(x, i) in d.qa" :key="i" class="fdm-qa">
        <div class="fdm-qt"><b>질문 {{ i + 1 }}</b><button type="button" class="fdm-x" aria-label="이 질문 빼기" @click="d.qa.splice(i, 1)"><Icon n="x" :s="15" /></button></div>
        <div v-if="LIVE" class="fdm-g">
          <label><span class="lab">분야<em>*</em></span><select v-model="x.personaFieldId" :disabled="busy || fieldsLoading"><option value="">분야 선택</option><option v-for="field in serverFields" :key="field.id" :value="String(field.id)">{{ field.name }}</option></select></label>
          <label><span class="lab">출처</span><select v-model="x.sourceType" :disabled="busy"><option value="REVIEW">실제 심사</option><option value="REHEARSAL">발표 리허설</option></select></label>
        </div>
        <label><span class="lab">받은 질문</span><textarea v-model="x.q" :maxlength="LIVE ? 1500 : undefined" :disabled="busy" rows="2" placeholder="예: 병행 운영 기간에 데이터 정합성은 어떻게 보장합니까?" /></label>
        <div class="fdm-g">
          <label v-if="!LIVE"><span class="lab">배경<i>누가, 왜 물었는지</i></span><input v-model="x.bg" placeholder="예: 기술 위원 · 이관 사고 경험" /></label>
          <label :class="{ w2: LIVE }"><span class="lab">답변</span><input v-model="x.a" :maxlength="LIVE ? 3000 : undefined" :disabled="busy" placeholder="그때 한 답변" /></label>
        </div>
      </div>
      <button type="button" class="fdm-add" :disabled="busy || (LIVE && d.qa.length >= 24)" @click="addQa"><Icon n="plus" :s="14" />질문 추가</button>
    </template>

    <template #foot>
      <!-- 왼쪽 아래: 자료 단계에서는 올릴 수 있는 형식(제안 추가와 같음), 그 밖엔 채울 것 안내 -->
      <div class="fdm-fl"><p v-if="need" class="fdm-need">{{ need }}</p><p v-if="!LIVE && step === 2 && !sub" class="fdm-fmt">{{ FORMAT_TEXT.replaceAll(', ', ' · ') }} · 파일당 {{ MAX_MB }}MB</p></div>
      <template v-if="sub">
        <button class="btn" style="margin-left:auto" @click="sub = false">이전</button>
        <button class="btn pri" @click="closeSub">작성 완료</button>
      </template>
      <template v-else>
        <button v-if="step > 1" class="btn" style="margin-left:auto" :disabled="busy" @click="step--">이전</button>
        <button v-else class="btn" style="margin-left:auto" @click="emit('close')">취소</button>
        <button v-if="step < STEPS.length" class="btn pri" :class="{ off: need }" :disabled="!!need" @click="step++">다음<Icon n="right" :s="15" /></button>
        <button v-else class="btn pri" :class="{ off: need || busy }" :disabled="!!need || busy" @click="save">{{ busy ? '등록 중' : edit ? '저장' : '등록' }}</button>
      </template>
    </template>
  </Modal>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { store, getProposal, toast } from '../lib/store'
import { sessionResult } from '../lib/scoring'
import { TEMPLATES, judgeOf } from '../lib/templates'
import SelectBox from './SelectBox.vue'
import { RESULTS, newFieldData } from '../lib/fieldData'
import Modal from './Modal.vue'
import FileSlot from './FileSlot.vue'
import Icon from './Icon.vue'
import { FORMAT_TEXT, MAX_MB } from '../lib/files'
import { LIVE } from '../lib/mode'
import { personaOptionsData, usePersonaOptions } from '../lib/personaOptions'

const props = defineProps({ item: Object, busy: Boolean })
const emit = defineEmits(['close', 'save'])
const edit = !!props.item
const thisYear = new Date().getFullYear()
const SLOTS = [
  { key: 'rfp', name: 'RFP', req: true, multi: true, max: 3 },
  { key: 'proposal', name: '제안서', req: true },
  { key: 'ref', name: '참고자료', req: false, multi: true, max: 3 },
]
const QA_SLOT = { key: 'qa', name: '현장 Q&A', req: false, multi: true, max: 5 }
const STEPS = ['기본 정보', LIVE ? '질의응답' : '자료']
const RES_ICON = { win: 'check', lose: 'x', unknown: 'info' }
const step = ref(1)
const sub = ref(false) // 2-1 Q&A 직접 작성 화면
function openSub() { if (!d.qa.length) addQa(); sub.value = true }
function closeSub() { d.qa = d.qa.filter((x) => x.q.trim() || x.bg.trim() || x.a.trim()); sub.value = false } // 빈 질문 카드는 정리
const d = reactive(edit ? JSON.parse(JSON.stringify(props.item)) : { ...newFieldData(), qa: [] }) // 질문은 '질문 추가'로 (빈 칸으로 시작하지 않음)
const addQa = () => d.qa.push({ q: '', bg: '', a: '', personaFieldId: '', sourceType: 'REVIEW' })
const { loading: fieldsLoading, failed: fieldsFailed, reload: reloadFields } = usePersonaOptions()
const serverFields = computed(() => personaOptionsData()?.fields ?? [])
const sourceProjectId = ref('')
const sourceProjects = computed(() => store.proposals.filter(p => p.live))
if (LIVE) addQa()
// ───── 내 기록에서 가져오기: 결과가 나온 회차가 있는 제안만
const src = ref('new')
const mine = computed(() => store.proposals.filter((p) => p.template && p.sessions.some((x) => x.report >= 100)))
const pickP = ref('')
const fileOf = (xs) => (xs || []).filter((f) => f.name).map(({ name, meta }) => ({ name, meta }))
// 가져오기: 고른 회차(안 고르면 모든 회차, 같은 질문은 한 번만 · 최근 답변)의 질문 · 내 답변 + 제안 자료.
//   복사본이라 고쳐도 원래 회차 기록은 그대로. 어디서 가져왔는지는 from 에 남김
function fill() {
  const p = getProposal(pickP.value)
  if (!p) return
  const tpl = TEMPLATES[p.template]
  const done = p.sessions.filter((x) => x.report >= 100)
  const picked = done // 회차는 고르지 않음: 모든 회차의 질문을 겹치지 않게 모음
  if (!picked.length) return
  const seen = new Map()
  for (const sess of [...picked].reverse()) for (const q of sessionResult(p, sess.no).questions) if (!seen.has(q.text)) seen.set(q.text, { q: q.text, bg: `${judgeOf(tpl, q.judge).name} · ${q.item}`, a: q.answer || '' })
  const label = `연습 기록 ${picked.length}회`
  Object.assign(d, {
    name: p.name, from: { pid: p.id, label },
    files: { rfp: fileOf(p.files?.rfp), proposal: fileOf(p.files?.proposal), ref: [...fileOf(p.files?.deck), ...fileOf(p.files?.qa)].slice(0, 3) },
    qaMode: 'write',
    qa: [...seen.values()],
  })
  toast(`질문 ${d.qa.length}개를 가져왔습니다.`)
}
const okFiles = (xs) => (xs || []).length && xs.every((x) => !x.err)
// 단계마다 꼭 채울 것: 1 사업 이름 · 2 RFP · 제안서 (질의응답은 선택)
const missing = (k) => k === 1 ? (d.name.trim() ? [] : ['사업 이름']) : [!okFiles(d.files.rfp) && 'RFP', !okFiles(d.files.proposal) && '제안서'].filter(Boolean)
const josa = (w) => ((w.charCodeAt(w.length - 1) - 0xac00) % 28 ? '을' : '를') // 받침 있으면 '을'
const need = computed(() => {
  if (sub.value) return ''
  if (LIVE && step.value === 2) {
    if (!d.qa.length) return '질문을 한 개 이상 추가해 주세요.'
    if (d.qa.some(x => !x.q.trim() || !serverFields.value.some(f => String(f.id) === x.personaFieldId))) {
      return '각 질문의 분야와 질문을 입력해 주세요.'
    }
    return ''
  }
  const m = missing(step.value)
  return m.length ? `${m.join(' · ')}${josa(m.at(-1))} 넣어 주세요.` : ''
})
// 위 단계 표시를 눌러 이동: 앞 단계가 모두 채워져 있어야 함
const canGo = (k) => !props.busy && (k <= step.value || !missing(1).length)
// 저장: 브라우저 저장소에는 파일 이름 · 크기만 (실제 파일은 백엔드 연결 때 올림)
const strip = (xs) => (xs || []).filter((x) => !x.err).map(({ name, meta }) => ({ name, meta }))
function save() {
  if (LIVE) {
    if (props.busy || missing(1).length || need.value) return
    const body = {
      title: d.name.trim(),
      qaItems: d.qa.map(x => ({
        personaFieldId: x.personaFieldId,
        question: x.q.trim(),
        answer: x.a.trim() || null,
        sourceType: x.sourceType,
      })),
    }
    if (sourceProjectId.value) body.sourceProjectId = sourceProjectId.value
    emit('save', body)
    return
  }
  if (missing(1).length || missing(2).length) return
  const out = {
    ...d,
    name: d.name.trim(), org: d.org.trim(),
    files: { rfp: strip(d.files.rfp), proposal: strip(d.files.proposal), ref: strip(d.files.ref) },
    qa: d.qa.filter((x) => x.q.trim()).map((x) => ({ q: x.q.trim(), bg: x.bg.trim(), a: x.a.trim() })),
    qaFiles: strip(d.qaFiles),
  }
  out.qaMode = out.qa.length ? 'write' : 'file' // 화면 표시용 (둘 다 있을 수 있음)
  if (!out.qa.length) out.qa = []
  // 자료가 바뀌면 다시 정리 (시안: 몇 초)
  if (!edit || JSON.stringify(out.files) !== JSON.stringify(props.item.files) || JSON.stringify(out.qa) !== JSON.stringify(props.item.qa) || JSON.stringify(out.qaFiles) !== JSON.stringify(props.item.qaFiles)) Object.assign(out, { status: 'analyzing', progress: 0 })
  emit('save', out)
}
</script>

<style scoped>
.fdm-steps { list-style: none; margin: 0 0 4px; padding: 0 0 16px; display: flex; gap: 8px; align-items: center; border-bottom: 1px solid var(--line) }
.fdm-steps li { display: flex; align-items: center; gap: 7px; font-size: 13px; font-weight: 700; color: var(--ink4) }
.fdm-steps li + li::before { content: ''; width: 28px; height: 1px; background: var(--line2); margin-right: 1px }
.fdm-steps li.go { cursor: pointer }
.fdm-steps i { width: 22px; height: 22px; border-radius: 50%; border: 1.5px solid var(--line2); font-style: normal; font-size: 12px; display: flex; align-items: center; justify-content: center }
.fdm-steps li.on { color: var(--ink) } .fdm-steps li.on i { border-color: var(--pri); background: var(--pri); color: #fff }
.fdm-steps li.done { color: var(--ink2) } .fdm-steps li.done i { border-color: var(--pri); color: var(--pri) }
.fdm-hint { margin: -6px 0 0; font-size: 12.5px; line-height: 1.55; color: var(--ink3) }
.fdm-cnt { display: flex; align-items: baseline; gap: 8px; font-size: 14px; font-weight: 800; color: var(--ink) } .fdm-cnt small { font-size: 12px; font-weight: 500; color: var(--ink3) }
.fdm-qt { display: flex; align-items: center; justify-content: space-between } .fdm-qt b { font-size: 13px; color: var(--chipT) }
section { padding: 20px 0; border-top: 1px solid var(--line) }
section:first-of-type { border-top: 0; padding-top: 4px }
.fdm-pick + section { border-top: 0 }
h3 { margin: 0 0 14px; display: flex; align-items: center; gap: 8px; font-size: 14.5px; font-weight: 800; color: var(--ink) }
h3 i { width: 22px; height: 22px; border-radius: 50%; background: var(--chip); color: var(--chipT); font-style: normal; font-size: 12px; display: flex; align-items: center; justify-content: center }
h3 small { font-size: 12px; font-weight: 500; color: var(--ink3) }
h3 .seg { margin-left: auto }
/* 입력 방법: 큰 두 칸 */
.fdm-src { display: grid; grid-template-columns: 1fr 1fr; gap: 10px }
.fdm-src button { display: flex; align-items: center; gap: 12px; padding: 12px 14px; border: 1.5px solid var(--line2); border-radius: 12px; background: var(--card); font: inherit; color: var(--ink2); text-align: left; cursor: pointer }
.fdm-src button span { display: flex; flex-direction: column; gap: 2px; min-width: 0 }
.fdm-src b { font-size: 13.5px; color: var(--ink) } .fdm-src small { font-size: 12px; color: var(--ink3) }
.fdm-src button.on { border-color: var(--pri); background: color-mix(in srgb, var(--chip) 60%, var(--card)); color: var(--pri) }
.fdm-src button.off { opacity: .5; cursor: default }
.fdm-pick { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 8px; align-items: center }
/* 기본 정보: 2칸 */
.fdm-g { display: grid; grid-template-columns: 1fr 1fr; gap: 14px 12px }
.fdm-g .w2 { grid-column: 1 / -1 }
.fld input { flex: 1; min-width: 0; border: 0; outline: 0; background: none; font: inherit; color: var(--ink) }
.fld:focus-within { border-color: var(--pri) }
/* 자료: 한 줄에 하나 */
.fdm-files { display: grid; grid-template-columns: 1fr 1fr; gap: 10px } /* 2 × 2: RFP · 제안서 / 참고자료 · 질의응답 자료 */
.fdm-files :deep(.se) { height: 64px }
/* 제안 결과: 아이콘이 있는 세 칸 */
.fdm-res { display: grid; grid-template-columns: repeat(3, minmax(0, 120px)); gap: 8px }
.fdm-res button { display: flex; align-items: center; justify-content: center; gap: 7px; height: 40px; border: 1.5px solid var(--line2); border-radius: 10px; background: var(--card); font: inherit; font-size: 13px; font-weight: 700; color: var(--ink2); cursor: pointer; transition: border-color .15s, background .15s, color .15s }
.fdm-res button i { width: 20px; height: 20px; border-radius: 50%; display: flex; align-items: center; justify-content: center; background: var(--seg); color: var(--ink4) }
.fdm-res button:hover { border-color: var(--ink4) }
.fdm-res .win.on { border-color: var(--ok); background: var(--okBg); color: var(--ok) } .fdm-res .win.on i { background: var(--ok); color: #fff }
.fdm-res .lose.on { border-color: var(--bad); background: var(--badBg); color: var(--bad) } .fdm-res .lose.on i { background: var(--bad); color: #fff }
.fdm-res .unknown.on { border-color: var(--ink3); background: var(--seg); color: var(--ink) } .fdm-res .unknown.on i { background: var(--ink3); color: #fff }
.fdm-fl { min-width: 0; display: flex; flex-direction: column; gap: 2px }
.fdm-fmt { margin: 0; font-size: 12px; color: var(--ink3) } /* 제안 추가 아래 바 형식 안내(.mft .h)와 같은 12px */
.fdm-write { display: flex; align-items: center; gap: 12px; padding: 14px 16px; border: 1.5px solid var(--line2); border-radius: 12px; background: var(--card); font: inherit; color: var(--chipT); text-align: left; cursor: pointer }
.fdm-write span { flex: 1; display: flex; flex-direction: column; gap: 2px } .fdm-write b { font-size: 13.5px; color: var(--ink) } .fdm-write small { font-size: 12px; color: var(--ink3) }
.fdm-write:hover { border-color: var(--pri) }
.fdm-steps li.sub i { width: auto; padding: 0 6px; border-radius: 11px }
.fdm-qh { display: flex; align-items: baseline; gap: 8px; margin-top: 4px } .fdm-qh b { font-size: 14px; font-weight: 800; color: var(--ink) } .fdm-qh small { font-size: 12px; color: var(--ink3) }
/* 질문 카드 */
.fdm-qa { flex: none; display: flex; flex-direction: column; gap: 10px; padding: 14px; border: 1px solid var(--line); border-radius: 12px; background: color-mix(in srgb, var(--soft) 50%, var(--card)) }
.fdm-qh { display: flex; align-items: center; justify-content: space-between }
.fdm-qa label { display: flex; flex-direction: column }
.fdm-qa .lab { margin-bottom: 5px }
.fdm-qa textarea, .fdm-qa input, .fdm-g select { width: 100%; padding: 9px 11px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field); font: inherit; font-size: 13px; line-height: 1.5; color: var(--ink); resize: vertical; outline: 0 }
.fdm-qa input, .fdm-g select { height: 38px }
.fdm-qa textarea:focus, .fdm-qa input:focus, .fdm-g select:focus { border-color: var(--pri) }
.fdm-x { width: 28px; height: 28px; border: 0; border-radius: 8px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.fdm-x:hover:not(:disabled) { background: var(--badBg); color: var(--bad) }
.fdm-x:disabled { opacity: .3; cursor: default }
.fdm-add { flex: none; width: 100%; height: 40px; border: 1.5px dashed var(--line2); border-radius: 10px; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink2); cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 6px }
.fdm-add:hover { border-color: var(--pri); color: var(--pri) }
.fdm-note { margin: 0; display: flex; align-items: center; gap: 6px; font-size: 12.5px; color: var(--ink3) }
.fdm-need { margin: 0; font-size: 12px; font-weight: 600; color: var(--ink2) } /* 형식 안내와 같은 12px */
@media (max-width: 760px) { .fdm-g, .fdm-src, .fdm-files { grid-template-columns: 1fr } }
</style>

<style>
/* 창 몸통(모달 안으로 옮겨져 scoped가 닿지 않음): 단계가 바뀌어도 높이 그대로 */
.modal .mbd.fdm { display: flex; flex-direction: column; gap: 16px; height: min(62vh, 560px); overflow-y: auto; padding-top: 18px }
</style>
