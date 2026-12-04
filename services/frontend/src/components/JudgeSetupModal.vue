<!-- 심사위원 설정: 시작 모달에서 엽니다. 처음엔 기본 구성(직전 회차 구성, 회차가 없으면 자료 분석 때 자동으로 만든 구성)이 나옵니다.
     · 위: RFP 기본 위원(자료 분석 때 RFP 평가 항목으로 만든 분야마다 한 자리). 분야는 고정, 뺄 수 없음. 세부분야 · 직책 · 우호도 · 프로필은 바꿀 수 있음
     · 아래: '심사위원 추가'로 넣은 위원. 모두 자유롭게 바꾸고 뺄 수 있음 (기본 위원과 합쳐 10명까지) 분야 · 세부분야 · 직책 · 우호도 · 성별이 모두 같은 위원은 둘 이상 둘 수 없습니다.
     · 추가한 위원이 지운 기본 위원과 완전히 같으면, 저장할 때 그 기본 위원의 서버 정보(personaId)를 이어 붙여 질문을 다시 쓸 수 있게 함(화면에는 표시 없음).
     분야 · 세부분야 · 직책 · 우호도 중 하나라도 바꾸고 확인하면 질문을 다시 만듭니다(메인에 '질문 생성 중 N%'). 최대 10명.
     연습 · 실전 모두 이 구성을 씁니다(연습은 시작 창에서 1~10명을 고르고, 실전은 전원 참여). -->
<template>
  <Modal :hidden="hist" title="심사위원 설정" :sub="p.name" icon="users" :width="980" body-class="jfix" :inert="saving" @close="!saving && emit('close')">
    <div class="js-bar">
      <b>심사위원 <em>{{ panel.length }}/{{ MAX_JUDGES }}인</em></b>
      <div class="js-tools">
        <button class="btn sm" @click="hist = true"><Icon n="history" :s="14" />구성 불러오기</button>
        <div class="js-savew" @click.stop>
          <button class="btn sm" :class="{ on: saveOpen }" :disabled="!!blocked" @click="openSave"><Icon n="bookmark" :s="14" />구성 저장</button>
          <form v-if="saveOpen" class="js-save" @submit.prevent="saveLib">
            <label class="js-sl">구성 이름<input ref="saveName" v-model="sv.name" maxlength="30" placeholder="예: 공공 SI 기술 중심" /></label>
            <p v-if="savedTwin" class="js-dupl">이미 내 구성에 '{{ savedTwin.name }}'(으)로 저장되어 있습니다.</p>
            <div class="js-sb"><button type="button" class="btn sm" @click="saveOpen = false">취소</button><button class="btn sm pri" :class="{ off: !sv.name.trim() || savedTwin }" :disabled="saving || !sv.name.trim() || !!savedTwin">저장</button></div>
          </form>
        </div>
        <button class="btn sm" @click="reset">기본값</button>
      </div>
    </div>

    <p v-if="failed" role="status">심사위원 선택지를 불러오지 못했습니다. <button type="button" @click="reload">다시 시도</button></p>
    <div v-if="panel.length" class="js-line js-headl"><div class="js-head dat"><span /><span>분야</span><span>세부분야</span><span>직책</span><span>우호도</span><span class="c">현장데이터</span></div><span /></div>
    <div class="js-list">
      <template v-for="(group, gi) in groups" :key="gi">
        <div v-if="gi === 0 && group.length" class="js-div top"><span>{{ LIVE ? '현재 구성' : 'RFP 기본 위원' }} {{ group.length }}인</span></div>
        <div v-if="gi === 1 && group.length" class="js-div"><span>추가한 심사위원 {{ group.length }}인</span></div>
        <div v-for="j in group" :key="j.id" class="js-line" :class="{ pick: facePick === j.id }">
          <div class="js-row dat" :class="{ dup: dupIds.has(j.id) }">
            <div class="js-fw">
              <button class="js-face" :class="{ on: facePick === j.id, empty: !j.avatarId && !j.face, miss: miss(j) && !j.avatarId && !j.face }" aria-label="심사위원 프로필 고르기" @click.stop="togglePick(j, $event)"><span v-if="j.avatarId || j.face" v-html="faceSvg(j)" /><template v-else><svg class="js-ring" viewBox="0 0 44 44" aria-hidden="true"><rect x="1" y="1" width="42" height="42" rx="11" /></svg><Icon n="user" :s="20" /></template></button>
              <i class="js-fe" aria-hidden="true"><Icon n="edit" :s="10" :w="2.4" /></i>
              <AvatarPicker v-if="facePick === j.id" :up="pickUp" :selected="j.avatarId" @select="id => { j.avatarId = id; facePick = null }" />
            </div>
            <!-- RFP 기본 위원: 분야는 바꿀 수 없어 글자로만 -->
            <span v-if="j.fixed" class="js-fix" title="RFP 기본 위원은 분야를 바꿀 수 없습니다.">{{ j.key }}</span>
            <SelectBox v-else v-model="j.key" :options="fieldOpts" :invalid="miss(j) && !j.key" @change="changeField(j)" />
            <!-- 세부분야: 같은 대분야 안에서 1개 이상 다중 선택(전체 선택 지원), 0개면 저장 차단 -->
            <MultiSelectBox :model-value="j.subs" :options="subs(j.key)" :invalid="miss(j) && !hasSubs(j)" placeholder="선택" @update:model-value="(v) => syncSubs(j, v)" />
            <!-- 직책: 비워 두면 확인할 때 분야에 맞는 직책으로 자동으로 채움 (따로 알리지 않음) -->
            <SelectBox v-model="j.rank" :options="ranks" :invalid="miss(j) && j.imported && !j.rank" clearable :placeholder="j.imported ? '선택' : '자동'" />
            <div class="js-st" :class="{ miss: miss(j) && !affinityCodeOf(j) }" role="radiogroup" aria-label="우호도">
              <button v-for="s in stances" :key="s.code" :class="[s.key, { on: affinityCodeOf(j) === s.code }]" @click="selectAffinity(j, s)"><i />{{ s.k }}</button>
            </div>
            <div class="js-data-cell">
              <button type="button" class="js-db" :class="{ on: LIVE ? j.fieldDataId : j.data?.length, open: dataPick === j.id }"
                :disabled="!j.key" :aria-label="`${j.key || '심사위원'} 현장데이터 연결`"
                :aria-expanded="dataPick === j.id" @click.stop="openData(j.id, $event)">
                <Icon n="db" :s="15" />
              </button>
            </div>
            <p v-if="dupIds.has(j.id)" class="js-dupm"><Icon n="alert" :s="13" />같은 심사위원이 이미 있습니다.</p>
          </div>
          <button class="js-x" :disabled="j.fixed" :aria-label="j.fixed ? 'RFP 기본 위원은 뺄 수 없습니다' : '이 위원 빼기'" :title="j.fixed ? 'RFP 기본 위원은 뺄 수 없습니다.' : ''" @click="removeSeat(j)"><Icon n="x" :s="16" /></button>
        </div>
      </template>
      <div v-if="!panel.length" class="js-empty">
        <Icon n="users" :s="28" />
        <b>심사위원이 없습니다.</b>
        <p>아래 '심사위원 추가'로 원하는 위원을 직접 구성해 주세요.<br>'기본값'을 누르면 자동 구성으로 돌아갑니다.</p>
      </div>
    </div>
    <button class="js-add" :disabled="panel.length >= MAX_JUDGES || !fields.length" @click="add"><Icon n="plus" :s="14" />{{ panel.length >= MAX_JUDGES ? `최대 ${MAX_JUDGES}인까지` : '심사위원 추가' }}</button>

    <template #foot>
      <p v-if="warn" class="js-req" role="alert"><Icon n="alert" :s="13" />{{ warn }}</p>
      <button class="btn" style="margin-left:auto" @click="emit('back')">이전</button>
      <button class="btn pri" :class="{ off: blocked }" :disabled="!!blocked" @click="ok">확인</button>
    </template>
  </Modal>
  <!-- 불러오기 창은 설정 창을 숨긴 채 위에 띄움 (설정 창을 지웠다 다시 그리지 않아 버벅임 · 깜빡임이 없음) -->
  <DataPicker v-if="dataPick" :key="dataPick" :anchor="dataAnchor" :model-value="pickerValue"
    :options="fieldOptions" single :loading="fieldLoading" :failed="fieldFailed"
    @update:model-value="setData" @retry="loadFieldData(true)" @close="dataPick = null" @manage="manage" />
  <PanelLibrary v-if="hist" :p="p" @close="hist = false" @close-all="hist = false; emit('close')" @load="load" />
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { prepare, toast, MAX_JUDGES, saveToLibrary, libraryFor } from '../lib/store'
import { LIVE } from '../lib/mode'
import { sameQuestionPanel, savePanelAvatars } from '../lib/panelChanges'
import SelectBox from './SelectBox.vue'
import MultiSelectBox from './MultiSelectBox.vue'
import { TEMPLATES } from '../lib/templates'
import { affinityCodeOf, selectAffinity, defaultPanel, categories, faceSvg, randomFace, newSeatId, subsOf, presetRosterKey, resolvedRank, sameJudge, normalizeSubs } from '../lib/panel'
import { FACE_META } from '../lib/faces'
import { usePersonaOptions, refreshPersonaOptions, personaOptionsData } from '../lib/personaOptions'
import { specialties, loadSpecialties, liveSubs, saveLivePanel, isLegacyNullSpecialtySeat } from '../lib/livePanel'
import { importMember, personaPresets, presetMember } from '../lib/personaPresets'
import AvatarPicker from './AvatarPicker.vue'
import Modal from './Modal.vue'
import PanelLibrary from './PanelLibrary.vue'
import DataPicker from './DataPicker.vue'
import { fieldData } from '../lib/api'
import { fieldDataRow, matchingFieldData } from '../lib/fieldData'
import { useRouter } from 'vue-router'
import { store } from '../lib/store'
import Icon from './Icon.vue'

const props = defineProps({ p: Object })
const emit = defineEmits(['close', 'back', 'done'])
const tpl = TEMPLATES[props.p.template]
const { isPanelValid, addPanelSeat, fields, ranks, stances, groups: avatarGroups, failed, reload } = usePersonaOptions(() => categories(tpl).map(c => c.key))
const fieldOpts = computed(() => fields.value.map(name => ({ v: name, t: `${name} 위원` })))
const hist = ref(false)
const facePick = ref(null)
const closePick = () => { facePick.value = null; saveOpen.value = false }
// 현장데이터: 위원마다 같은 분야 자료 한 건만 연결 (공통 연결 없음, PR #148). 목업도 같은 방식
const router = useRouter()
const dataPick = ref(null) // 위원 id
const dataAnchor = ref(null)
const fieldRows = ref([])
const fieldLoading = ref(false)
const fieldFailed = ref(false)
const dataJudge = computed(() => panel.find(j => j.id === dataPick.value))
const pickerValue = computed(() => {
  if (!LIVE) return (dataJudge.value?.data || []).slice(0, 1)
  return dataJudge.value?.fieldDataId ? [dataJudge.value.fieldDataId] : []
})
const fieldOptions = computed(() => {
  if (!LIVE) return matchingFieldData(store.fieldData || [], dataJudge.value?.key) // 목업: 분야 id = 분야 이름
  const fieldId = personaOptionsData()?.fields.find(row => row.name === dataJudge.value?.key)?.id
  return fieldFailed.value ? [] : matchingFieldData(fieldRows.value, fieldId)
})

async function loadFieldData(refresh = false) {
  if (fieldLoading.value) return
  fieldLoading.value = true
  fieldFailed.value = false
  try {
    fieldRows.value = (await fieldData.list({ refresh })).map(fieldDataRow)
  } catch {
    fieldFailed.value = true
  } finally {
    fieldLoading.value = false
  }
}
function openData(id, e) {
  const was = dataPick.value === id
  document.dispatchEvent(new Event('click'))
  dataPick.value = was ? null : id
  dataAnchor.value = e.currentTarget
  if (LIVE && dataPick.value) loadFieldData()
}
function setData(v) {
  const j = dataJudge.value
  if (j && LIVE) {
    const selected = fieldOptions.value.find(row => row.id === v[0])
    j.fieldDataId = selected?.id ?? null
    j.fieldDataTitle = selected?.name ?? null
  } else if (j) {
    j.data = v.slice(0, 1)
  }
}
function changeField(j) {
  j.subs = []
  j.sub = ''
  if (!LIVE) j.data = [] // 분야가 바뀌면 다른 분야 자료는 뺌
  if (LIVE) {
    j.fieldDataId = null
    j.fieldDataTitle = null
  }
}
function manage() { dataPick.value = null; emit('close'); router.push('/data') }
// 직책을 비워 두면 분야에 맞는 직책으로 (서버 직책 목록에 없으면 첫 번째)
const rankFor = j => resolvedRank(j, ranks.value)
// 프로필 고르기: 열려 있는 다른 목록(분야 · 세부분야 …)을 먼저 닫고 엶 (한 번에 하나만)
const pickUp = ref(false) // 목록 아래쪽 줄이면 프로필 창을 위로 (목록 상자에 잘리지 않게)
function togglePick(j, e) {
  const opening = facePick.value !== j.id
  document.dispatchEvent(new Event('click'))
  if (opening) {
    const list = e?.currentTarget?.closest('.js-list')?.getBoundingClientRect()
    const row = e?.currentTarget?.getBoundingClientRect()
    pickUp.value = !!(list && row && list.bottom - row.bottom < 240 && row.top - list.top > list.bottom - row.bottom)
  }
  facePick.value = opening ? j.id : null
}
// 구성 저장 창
const saveOpen = ref(false)
const saveName = ref(null)
const sv = reactive({ name: '' })
function openSave() {
  saveOpen.value = !saveOpen.value
  if (saveOpen.value) sv.name = ''
  nextTick(() => saveName.value?.focus())
}
// 내 구성에 똑같은 구성(위원 구성이 순서와 상관없이 모두 같음)이 이미 있으면 저장하지 않음. 남이 저장한 공유 구성과는 겹쳐도 됨
const savedTwin = computed(() => {
  if (LIVE || !saveOpen.value) return null
  const key = presetRosterKey(panel)
  return libraryFor('mine').find(entry => presetRosterKey(entry.panel) === key)
})
async function saveLib() {
  if (saving.value || !sv.name.trim() || blocked.value || savedTwin.value) return
  if (LIVE) {
    if (panel.some(j => !normalizeSubs(j).length)) {
      toast('구성을 저장하려면 모든 심사위원의 세부분야를 선택해 주세요.')
      saveOpen.value = false
      return
    }
    const empty = panel.filter(j => !complete(j))
    if (empty.length) { marked.value = new Set(empty.map(j => j.id)); saveOpen.value = false; return }
    saving.value = true
    try {
      const members = panel.map(j => presetMember(j, personaOptionsData(), rankFor(j), affinityCodeOf(j), normalizeSubs(j)))
      await personaPresets.create(sv.name.trim(), members)
      saveOpen.value = false
      toast('내 구성에 저장했습니다.')
    } catch (error) { toast(error.message) }
    finally { saving.value = false }
    return
  }
  const k = saveToLibrary({ name: sv.name, panel: panel.map(j => ({ ...j, rank: rankFor(j) })), projectName: props.p.name })
  saveOpen.value = false
  toast(`'${k.name}' 구성을 저장했습니다.`)
}
// 열 때마다 서버 선택지를 최신으로. 백엔드 연결 모드는 이 제안의 세부분야 목록도 받음
onMounted(async () => {
  document.addEventListener('click', closePick)
  await refreshPersonaOptions()
  if (LIVE) loadSpecialties(props.p, personaOptionsData()).catch(() => toast('세부분야 목록을 불러오지 못했습니다.'))
})
// 세부분야 선택지: 목업은 고정 목록, 백엔드 연결 모드는 이 제안의 목록
const subs = (key) => (!key ? [] : LIVE ? liveSubs(props.p, key) : subsOf(key))
// 고르는 목록: 맨 위에 '분야 전체'(값은 빈 칸 = 세부분야를 정하지 않음)
onBeforeUnmount(() => document.removeEventListener('click', closePick))

// 얼굴 → 성별 (목업은 얼굴 정보, 백엔드 연결 모드는 서버 아바타 목록)
const genderMap = computed(() => {
  const m = new Map()
  for (const [code, list] of avatarGroups.value) for (const a of list) m.set(a.avatarId, code)
  return m
})
const genderOf = (avatarId) => genderMap.value.get(avatarId) ?? FACE_META[avatarId]?.genderLabel ?? ''

const clone = (x) => JSON.parse(JSON.stringify(x))
const copyPanel = (list) => {
  const used = []
  return list.slice(0, MAX_JUDGES).map((j) => {
    const avatarId = j.avatarId ?? randomFace(used)
    used.push(avatarId)
    const available = subs(j.key)
    const initialSubs = normalizeSubs(j)
    const resolved = LIVE
      ? initialSubs
      : (initialSubs.filter((x) => available.includes(x)).length ? initialSubs.filter((x) => available.includes(x)) : (available[0] ? [available[0]] : []))
    return { ...j, id: newSeatId(), avatarId, added: false, subs: resolved, sub: resolved.join(', ') }
  })
}
const hasSubs = (j) => (Array.isArray(j.subs) && j.subs.length > 0 && (!j.imported || j.subs.every(name => subs(j.key).includes(name)))) || (LIVE && isLegacyNullSpecialtySeat(j))
function syncSubs(j, next) {
  const clean = [...new Set((next || []).filter(Boolean))]
  j.subs = clean
  j.sub = clean.join(', ')
}
// 처음 여는 구성(= 기본 구성): 직전 회차 구성(회차가 없으면 자동 구성, 그 뒤 바꿨으면 바꾼 구성)
const start = props.p.prep?.panel
// RFP 기본 위원: 기본 구성(p.base, 없으면 템플릿)의 분야마다 한 자리. 구성 안에서 그 분야의 첫 위원이 기본 자리(fixed)
//   예전 구성에 빠진 기본 분야가 있으면 기본 구성의 그 위원을 맨 앞에 다시 넣음
const baseList = () => (props.p.base?.length ? props.p.base : tpl ? defaultPanel(tpl) : []) // 실서버는 템플릿이 없어(tpl 없음) 기본 구성이 비면 빈 목록
function markBase(list) {
  const left = baseList().map((b) => b.key)
  for (const j of list) {
    const i = left.indexOf(j.key)
    j.fixed = i >= 0
    j.added = i < 0
    if (i >= 0) left.splice(i, 1)
  }
  // 빠진 기본 분야마다 기본 구성의 다른 자리를 하나씩 (같은 분야가 둘이어도 같은 위원을 두 번 넣지 않음)
  const pool = [...baseList()]
  const missing = left.map((k) => { const i = pool.findIndex((b) => b.key === k); return i < 0 ? null : pool.splice(i, 1)[0] }).filter(Boolean)
  const back = copyPanel(missing).map((j) => ({ ...j, fixed: true, added: false }))
  // 10명이 꽉 찬 예전 구성: 위원을 말없이 자르지 않고, 넘친 추가 위원은 빼고 알림
  const all = [...back, ...list]
  if (all.length > MAX_JUDGES) {
    const over = all.length - MAX_JUDGES
    const cut = all.filter((j) => j.added).slice(-over)
    toast(`기본 위원을 다시 넣느라 추가한 위원 ${cut.length}명을 뺐습니다. (최대 ${MAX_JUDGES}인)`)
    return all.filter((j) => !cut.includes(j))
  }
  return all
}
const panel = reactive(LIVE && start
  ? copyPanel(start).map(j => ({ ...j, fixed: baseList().some(b => b.personaId != null && b.personaId === j.personaId), added: false }))
  : markBase(start ? copyPanel(start) : copyPanel(baseList())))
const origin = clone(panel) // 처음 기본 구성 (지운 기본 위원과 똑같이 다시 넣으면 그 위원의 서버 정보를 이어 붙일 때 씀)
// 화면: [기본 구성] 구분선 [추가한 위원]
const groups = computed(() => [panel.filter((j) => !j.added), panel.filter((j) => j.added)])

// 완전히 같은 위원이 앞에 이미 있으면 뒤의 것을 표시
// 다 고른 위원끼리만 비교 (아직 비어 있는 새 위원은 겹침으로 보지 않음)
// 꼭 골라야 하는 것: 분야 · 세부분야(1개 이상) · 우호도 · 프로필 (직책은 비우면 확인할 때 자동)
const complete = (j) => !!((!j.imported || j.rank) && j.key && hasSubs(j) && affinityCodeOf(j) && (j.avatarId || j.face))
// '확인'을 눌렀을 때 비어 있던 위원만 표시 (그 뒤에 새로 추가한 위원은 빨갛게 시작하지 않음) + 목록 아래 안내 문구
const marked = ref(new Set())
const miss = (j) => marked.value.has(j.id)
// 안내: 표시된 위원들에게서 아직 빈 항목만, 화면 왼쪽 칸 순서대로 ('프로필 · 세부분야를 선택해야 진행할 수 있습니다.')
const NEED = [['직책', j => !j.imported || j.rank], ['프로필', (j) => j.avatarId || j.face], ['분야', (j) => j.key], ['세부분야', hasSubs], ['우호도', (j) => affinityCodeOf(j)]]
const warn = computed(() => {
  const left = panel.filter((j) => miss(j) && !complete(j))
  const names = NEED.filter(([, ok]) => left.some((j) => !ok(j))).map(([n]) => n)
  if (!names.length) return ''
  const last = names.at(-1)
  const josa = (last.charCodeAt(last.length - 1) - 0xac00) % 28 ? '을' : '를' // 받침 있으면 '을'
  return `${names.join(' · ')}${josa} 선택해야 진행할 수 있습니다.`
})
const dupIds = computed(() => new Set(panel.filter((j, i) => complete(j) && panel.slice(0, i).some((x) => complete(x) && sameJudge(x, j, genderOf, ranks.value))).map((j) => j.id)))
// 백엔드 연결 모드: 서버 구성은 5~10명 (연습에서 일부만 고르는 건 시작 창에서)
const blocked = computed(() => !panel.length ? '심사위원을 1인 이상 넣어 주세요.' : LIVE && panel.length < 5 ? '심사위원은 5인 이상이어야 합니다.' : dupIds.value.size ? '같은 심사위원이 겹쳐 있습니다.' : '')

// 빼기: 기본 위원과 완전히 같은 '추가한 위원'이 있으면, 기본 위원 대신 그 추가한 위원을 뺌
//   (기본 자리는 그대로 남고, 겹치던 추가 위원만 정리됨)
function removeSeat(j) {
  if (j.fixed) return
  const twin = !j.added && panel.find((x) => x.added && sameJudge(x, j, genderOf, ranks.value))
  const target = twin || j
  panel.splice(panel.indexOf(target), 1)
}
function add() {
  if (panel.length >= MAX_JUDGES) return
  panel.push({ ...addPanelSeat(), subs: [], sub: '', added: true })
  nextTick(() => document.querySelector('.js-list .js-line:last-child')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })) // 새 줄이 보이게
}
// 기본값 = 자료 분석 때 자동으로 만든 구성
function reset() { panel.splice(0, panel.length, ...markBase(copyPanel(baseList()))) }
function load(k) {
  if (LIVE && k.members) {
    const opts = personaOptionsData()
    if (!opts || !specialties[props.p.id]) { toast('선택지와 세부분야 목록을 확인한 후 다시 시도해 주세요.'); return }
    const seats = k.members.map(member => ({ ...importMember(member, opts, subs), id: newSeatId() }))
    panel.splice(0, panel.length, ...seats)
    marked.value = new Set(seats.map(j => j.id))
  } else panel.splice(0, panel.length, ...markBase(copyPanel(k.panel)))
  hist.value = false
  toast(`'${k.mode ? k.from : k.name}' 구성을 불러왔습니다.`)
}

const saving = ref(false)
async function ok() {
  if (saving.value || blocked.value) return
  const empty = panel.filter((j) => !complete(j))
  if (empty.length) { marked.value = new Set(empty.map((j) => j.id)); return }
  panel.forEach(j => { j.rank = rankFor(j) })
  if (LIVE) {
    if (panel.some(j => j.imported) && !isPanelValid(panel)) {
      toast('현재 프로젝트의 심사위원 선택지를 다시 확인해 주세요.')
      return
    }
    return okLive()
  }
  // 현장데이터 연결이 바뀌면 질문을 다시 만듦
  const sig = (xs) => JSON.stringify([...(xs || [])].sort())
  const dataSame = !start || (start.length === panel.length && panel.every((j, i) => sig(j.data) === sig(start[i].data)))
  // 추가한 위원이 지운 기본 위원과 완전히 같으면 그 위원의 서버 정보를 이어 붙임 (서버가 그 위원 몫 질문을 다시 쓸 수 있게)
  const gone = origin.filter((o) => !panel.some((j) => j.id === o.id))
  const out = panel.map(({ added, fixed, ...j }) => {
    const o = added && j.personaId == null && gone.find((x) => x.personaId != null && sameJudge(x, j, genderOf, ranks.value))
    if (o) gone.splice(gone.indexOf(o), 1)
    return o ? { ...j, personaId: o.personaId } : j
  })
  if (start && dataSame && sameQuestionPanel(start, out)) {
    saving.value = true
    try {
      await savePanelAvatars(props.p, out, LIVE)
      emit('back')
    } catch (error) {
      toast(error.message || '심사위원 프로필을 저장하지 못했습니다.')
    } finally {
      saving.value = false
    }
    return
  }
  prepare(props.p, out)
  emit('done')
  toast('바뀐 심사위원에 맞춰 질문을 다시 만듭니다.')
}
// 백엔드 연결 모드: 전체 명단을 한 번에 저장. 바뀐 위원이 있으면 서버가 질문을 다시 만듦
async function okLive() {
  saving.value = true
  try {
    const out = panel.map(({ added, fixed, ...j }) => j)
    const regen = await saveLivePanel(props.p, out, personaOptionsData())
    if (regen) { emit('done'); toast('바뀐 심사위원에 맞춰 질문을 다시 만듭니다.') } else emit('back')
  } catch (error) {
    toast(error.message || '심사위원 구성을 저장하지 못했습니다.')
  } finally {
    saving.value = false
  }
}
</script>

<style scoped>
.js-bar { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px }
.js-bar > b { font-size: 14px; color: var(--ink); display: flex; align-items: baseline; gap: 4px }
.js-bar em { font-style: normal; font-weight: 600; color: var(--ink3); margin-left: 4px }
.js-tools { display: flex; gap: 6px }
.btn.sm { height: 32px; padding: 0 12px; font-size: 12px }

/* 한 줄: [얼굴 | 분야 | 세부분야 | 직책 | 우호도] 상자 + 상자 밖 빼기 버튼 */
.js-line { display: grid; grid-template-columns: minmax(0, 1fr) 32px; align-items: center; gap: 8px }
.js-head, .js-row { display: grid; grid-template-columns: 44px repeat(3, minmax(0, 1fr)) minmax(0, 1.35fr); align-items: center; gap: 10px }
.js-head.dat, .js-row.dat { grid-template-columns: 44px repeat(3, minmax(0, .96fr)) minmax(0, 1.26fr) 68px } /* 현장데이터 칸은 머리 글자가 들어가는 만큼만 (너무 넓으면 양옆이 빔) */

.js-data-cell { display: grid; justify-items: center; gap: 3px }
.js-db:disabled { opacity: .5; cursor: default }
.js-head > span.c:not(:first-child) { padding-left: 0; justify-self: center; white-space: nowrap } /* 칸(40px)보다 글자가 길어 가운데 기준으로 양옆에 걸침 */
/* 현장데이터: 위원별 버튼 */
.js-db { justify-self: center; position: relative; width: 34px; height: 34px; border: 1px dashed var(--line2); border-radius: 50%; background: none; color: var(--ink4); cursor: pointer; display: flex; align-items: center; justify-content: center }
.js-db:hover, .js-db.open { border-color: var(--pri); color: var(--pri) }
.js-db.on { border-style: solid; border-color: color-mix(in srgb, var(--pri) 50%, var(--line)); background: var(--chip); color: var(--chipT) }
.js-db em { position: absolute; top: -6px; right: -6px; min-width: 17px; height: 17px; padding: 0 4px; border-radius: 9px; background: var(--pri); color: #fff; font: 800 10.5px/17px Pretendard, sans-serif; font-style: normal; text-align: center }
.js-head { padding: 0 13px 6px; font-size: 12px; font-weight: 700; color: var(--ink3) }
/* 머리글 글자를 아래 고르기 칸 안 글자와 같은 위치에 (칸 테두리 1 + 안쪽 여백 11) */
.js-head > span:not(:first-child) { padding-left: 12px }
.js-list { flex: 1; min-height: 0; display: flex; flex-direction: column; gap: 6px; overflow-y: auto; scrollbar-gutter: stable; padding: 2px }
.js-headl { scrollbar-gutter: stable; overflow-y: hidden; padding: 0 2px } /* 아래 목록(안쪽 여백 2 + 줄 테두리 1)과 칸 위치를 똑같이 */
.js-line { flex: none }
.js-row { padding: 8px 12px; border: 1px solid var(--line); border-radius: 12px; background: var(--card) }
.js-row:hover { border-color: var(--line2) }
.js-fw { position: relative }
.js-face { width: 44px; height: 44px; padding: 0; border: 2px solid transparent; border-radius: 12px; overflow: hidden; background: var(--seg); cursor: pointer; display: block }
.js-face:hover, .js-face.on { border-color: var(--pri) }
.js-face.empty { position: relative; display: flex; align-items: center; justify-content: center; border: 0; background: var(--soft); color: var(--ink4); --ring: var(--line2) } /* 아직 프로필을 안 고른 빈 얼굴: 촘촘한 점선 원 */
.js-face.empty:hover, .js-face.empty.on { --ring: var(--pri); color: var(--pri) }
.js-face.empty.miss { --ring: color-mix(in srgb, var(--bad) 55%, transparent) }
.js-ring { position: absolute; inset: 0; width: 100%; height: 100% }
.js-ring rect { fill: none; stroke: var(--ring); stroke-width: 1.8; stroke-dasharray: 2 2 }
.js-st.miss, .js-face.miss { border-color: color-mix(in srgb, var(--bad) 55%, transparent) } .js-st.miss { box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--bad) 45%, transparent) } /* 확인을 눌렀는데 비어 있는 칸 */
.js-line.pick { position: relative; z-index: 20 } /* 프로필 고르기 창이 아래 줄에 가리지 않게 */
/* 얼굴을 바꿀 수 있다는 표시: 오른쪽 아래 연필 */
.js-fe { position: absolute; right: -3px; bottom: -3px; width: 18px; height: 18px; border-radius: 50%; background: var(--pri); color: #fff; border: 2px solid var(--card); display: flex; align-items: center; justify-content: center; pointer-events: none }
.js-face span { display: block; width: 100%; height: 100% }
.js-face span :deep(svg) { width: 100%; height: 100% } /* 고른 얼굴만 원을 꽉 채움 (빈 얼굴 아이콘은 작게) */
/* 우호도: 회색 트랙 + 고른 칸만 흰 바탕. 색은 작은 점으로만 */
.js-st { display: grid; grid-template-columns: repeat(3, 1fr); padding: 3px; gap: 2px; border-radius: 9px; background: var(--seg) }
.js-st button { height: 28px; border: 0; border-radius: 7px; background: transparent; font: inherit; font-size: 12px; font-weight: 600; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 5px }
.js-st button:hover { color: var(--ink) }
.js-st button i { width: 6px; height: 6px; border-radius: 50%; background: currentColor; opacity: .5 }
.js-st button.on { background: var(--card); color: var(--ink); box-shadow: 0 1px 2px rgba(20, 10, 60, .12) }
:global([data-theme=dark] .js-st button.on) { background: transparent; color: var(--ink); box-shadow: inset 0 0 0 1px rgba(255, 255, 255, .38) } /* 다크: 고른 우호도는 테두리만 */
.js-st button.on i { opacity: 1 }
.js-st button.friendly.on i { background: var(--ok) }
.js-st button.neutral.on i { background: var(--ink3) }
.js-st button.hostile.on i { background: var(--bad) }
.js-x { width: 32px; height: 32px; border: 0; border-radius: 8px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.js-x:hover:not(:disabled) { background: var(--badBg); color: var(--bad) }
.js-x:disabled { opacity: .3; cursor: default }
.js-note { margin: 0; display: flex; align-items: center; gap: 5px; font-size: 12px; font-weight: 600; color: var(--chipT) }
.js-nt-enter-active, .js-nt-leave-active { transition: opacity .3s } .js-nt-enter-from, .js-nt-leave-to { opacity: 0 }
.js-req { margin: 0; display: flex; align-items: center; gap: 5px; font-size: 12px; font-weight: 600; color: color-mix(in srgb, var(--bad) 80%, var(--ink)) }
.js-add { flex: none; margin-top: 10px; width: 100%; height: 40px; border: 1.5px dashed var(--line2); border-radius: 10px; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink2); cursor: pointer; display: flex; align-items: center; justify-content: center; gap: 6px }
.js-add:hover:not(:disabled) { border-color: var(--pri); color: var(--pri) }
.js-add:disabled { opacity: .5; cursor: default }
.js-row { position: relative }
.js-row.dup { border-color: var(--bad); background: var(--badBg) }
.js-dupm { grid-column: 2 / -1; margin: 0; display: flex; align-items: center; gap: 5px; font-size: 12px; font-weight: 600; color: var(--bad) }
/* 기본 구성과 추가한 위원 사이 구분선 */
.js-div { flex: none; display: flex; align-items: center; gap: 10px; margin: 8px 40px 2px 0; font-size: 12px; font-weight: 700; color: var(--ink3) }
.js-div::before, .js-div::after { content: ''; flex: 1; height: 1px; background: var(--line2) }
.js-div::before { flex: 0 0 12px }
.js-div.top { margin-top: 0 }
.js-fix { display: flex; align-items: center; height: 32px; padding: 0 11px; border: 1px dashed var(--line2); border-radius: 8px; font-size: 13px; font-weight: 700; color: var(--ink2); background: var(--soft) } /* 고정된 분야: 고르기 상자 대신 글자 */
/* 모두 지웠을 때 가운데 안내 */
.js-empty { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; text-align: center; color: var(--ink3); padding: 30px 0 }
.js-empty b { font-size: 15px; color: var(--ink) }
.js-empty p { margin: 0; font-size: 13px; line-height: 1.6 }
.js-savew { position: relative }
.js-tools .btn.on { border-color: var(--pri); color: var(--pri) }
.js-save { position: absolute; z-index: 5; top: calc(100% + 8px); right: 0; width: 320px; padding: 16px; border: 1px solid var(--line2); border-radius: 12px; background: var(--card); box-shadow: 0 16px 40px -16px rgba(20, 10, 60, .4); display: flex; flex-direction: column; gap: 14px; animation: dropIn .2s cubic-bezier(.2, .7, .2, 1) both }
.js-sl { display: flex; flex-direction: column; gap: 6px; font-size: 12px; font-weight: 700; color: var(--ink2) }
.js-sl small { font-weight: 500; color: var(--ink3) }
.js-sl input { height: 36px; padding: 0 10px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field); color: var(--ink); font: inherit; font-size: 13px; font-weight: 500; outline: 0 }
.js-sl input:focus { border-color: var(--pri) }
.js-dupl { margin: -6px 0 0; font-size: 12px; font-weight: 600; color: var(--bad) }
.js-sb { display: flex; justify-content: flex-end; gap: 6px }

@media screen and (max-width: 719px) {
  .js-save { width: min(320px, calc(100vw - 40px)) }
  .js-bar, .js-tools { flex-wrap: wrap; gap: 6px }
  .js-savew { position: static }
  .js-bar { position: relative }
  .js-save { width: min(320px, 100%); right: 0 }
  .js-headl { display: none }
  .js-line { align-items: start; grid-template-columns: minmax(0, 1fr) 32px; gap: 4px }
  /* 위원 한 칸: 1줄 얼굴 · 분야 / 2 · 3줄 세부분야 · 직책 / 4줄 우호도(좁게) + 현장데이터 버튼 */
  .js-row.dat { grid-template-columns: 44px minmax(0, 1fr) 36px; gap: 8px; padding: 8px }
  .js-row > :nth-child(2) { grid-column: 2 / -1; min-width: 0 }
  .js-row > :nth-child(n+3) { grid-column: 1 / -1; min-width: 0 }
  .js-row > .js-st { grid-column: 1 / 3; padding: 2px }
  .js-st button { height: 28px }
  .js-row > .js-data-cell { grid-column: 3; align-self: center }
  .js-db { width: 34px; height: 34px }
  .js-list { scrollbar-gutter: auto }
  .js-req { flex-basis: 100% }
}
</style>

