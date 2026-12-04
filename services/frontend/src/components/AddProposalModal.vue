<!-- 제안 추가: 1단계에서 이름과 발표일을 먼저 저장하고, 2단계에서 자료를 올립니다. -->
<template>
  <Modal title="제안 추가" big :width="820" :body-class="step === 1 ? 's1' : ''" @close="close">
    <template #head>
      <div class="stp">
        <span class="si" :class="step === 1 ? 'on' : 'dn'"><i><Icon v-if="step > 1" n="check" :s="11" :w="3" /><template v-else>1</template></i>기본 정보</span>
        <span class="sl"><Icon n="right" :s="13" /></span>
        <span class="si" :class="{ on: step === 2 }"><i>2</i>자료 등록</span>
      </div>
    </template>

    <div v-if="err" class="badbar" style="margin-bottom:14px"><Icon n="alert" :s="16" />{{ err }}</div>
    <div v-if="step === 1" class="s1w">
      <div class="row">
        <span class="lab">제안 이름<em>*</em></span>
        <label class="fld" :class="{ err: (tried && !name.trim()) || dupName }"><input ref="nameEl" v-model="name" placeholder="예: ○○공단 차세대 데이터 플랫폼" maxlength="60" @keyup.enter="next" /></label>
        <p v-if="tried && !name.trim()" class="ferr">제안 이름을 입력해 주세요.</p>
        <p v-else-if="dupName" class="ferr">같은 이름의 제안이 이미 있습니다. 다른 이름을 입력해 주세요.</p>
      </div>
      <div class="row">
        <span class="lab">발표 예정일</span>
        <DatePicker v-model="date" :min="todayYmd()" :err="isPast(date)" />
        <p v-if="isPast(date)" class="ferr">오늘 이후 날짜를 골라 주세요.</p>
      </div>
    </div>

    <template v-else>
      <div v-if="badCount" class="badbar" style="margin-bottom:14px"><Icon n="alert" :s="16" />파일 {{ badCount }}개를 바꿔야 등록할 수 있습니다.</div>
      <div class="sum"><b>{{ prop.name }}</b><span v-if="prop.date">발표 예정일 {{ fmtDate(prop.date) }}</span></div>
      <div class="slots">
        <FileSlot v-for="s in SLOTS" :key="s.key" v-model="files[s.key]" :def="s" @pending="pending[s.key] = $event" :lock="busy || restoring || restoreFailed" :before-remove="LIVE ? beforeRemove : null" />
      </div>
    </template>

    <template #foot>
      <template v-if="step === 1">
        <span class="h" /><button class="btn pri" :disabled="busy" @click="next">{{ busy ? '저장 중…' : '다음' }}</button>
      </template>
      <template v-else>
        <span class="h">{{ FORMAT_TEXT.replaceAll(', ', ' · ') }} · 파일당 {{ MAX_MB }}MB</span>
        <button class="btn" :disabled="busy" @click="step = 1">이전</button>
        <button class="btn" :class="ready && !busy ? 'pri' : 'off'" :disabled="!ready || busy" @click="submit">{{ busy ? '올리는 중…' : failedN ? '다시 시도' : '등록' }}</button>
      </template>
    </template>
  </Modal>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { ui, getProposal, nameTaken, createProposal, updateProposal, registerFiles, fmtDate, toast, todayYmd, isPast, createProject, saveProjectInfo, projectFiles, uploadPending, failText, removeUploaded, completeProject } from '../lib/store'
import { LIVE } from '../lib/mode'
import { canCompleteFiles, SLOTS, FORMAT_TEXT, MAX_MB } from '../lib/files'
import Modal from './Modal.vue'
import FileSlot from './FileSlot.vue'
import DatePicker from './DatePicker.vue'
import Icon from './Icon.vue'

const existing = ui.add?.id ? getProposal(ui.add.id) : null
const uploadAttempt = existing?.analysisAttempt ?? 1
const step = ref(existing ? 2 : 1)
const pid = ref(existing?.id || null)
const prop = computed(() => getProposal(pid.value))
const name = ref(existing?.name || '')
const date = ref(existing?.date || '')
const tried = ref(false)
const nameEl = ref(null)
const dupName = computed(() => nameTaken(name.value.trim(), pid.value))
const focus = () => nextTick(() => nameEl.value?.focus())
const pending = reactive({})
const checking = computed(() => Object.values(pending).some(Boolean))
const busy = ref(false)
const err = ref('')
// 다시 열었을 때 이미 올라간 파일을 불러오는 동안은 칸을 잠가, 그사이 고른 파일이 덮어써지지 않게
const restoreFailed = ref(false)
const restoring = ref(false)
onMounted(async () => {
  focus()
  // 백엔드 연결 모드에서 '자료 올리기'로 다시 열면: 이미 올라간 파일을 복원하고 빠진 파일만 고르게
  if (LIVE && pid.value) {
    restoring.value = true
    try { Object.assign(files, await projectFiles(pid.value)) } catch (e) { restoreFailed.value = true; err.value = e.message + " 창을 다시 열어 주세요." }
    restoring.value = false
  }
})
watch(step, (v) => v === 1 && focus())
const files = reactive({ rfp: [], proposal: [], qa: [], deck: [] })

// 파일 이름 길이에 맞춰 창 폭을 늘립니다 (820 ~ 1200px). 제안 수정 모달도 같은 규칙
const badCount = computed(() => Object.values(files).flat().filter((f) => f.err).length)
const ready = computed(() => !checking.value && !restoring.value && !restoreFailed.value && canCompleteFiles(files))

async function next() {
  tried.value = true
  const trimmedName = name.value.trim()
  if (!trimmedName || dupName.value || isPast(date.value) || busy.value) return
  // 백엔드 연결 모드: 이 단계에서 프로젝트를 만들거나(처음) 이름 · 발표일을 저장
  if (LIVE) {
    busy.value = true
    let msg = null
    if (pid.value) msg = await saveProjectInfo(pid.value, { name: trimmedName, date: date.value })
    else {
      const r = await createProject(trimmedName, date.value)
      if (r.error) msg = r.error
      else pid.value = r.id
    }
    busy.value = false
    err.value = msg || ''
    if (!msg) step.value = 2
    return
  }
  // 이름과 발표일은 이 단계에서 바로 저장합니다.
  if (pid.value) updateProposal(pid.value, { name: trimmedName, date: date.value })
  else pid.value = createProposal(trimmedName, date.value).id
  step.value = 2
}
// 올리기에 실패한 파일 수 (다시 시도 버튼)
const failedN = computed(() => Object.values(files).flat().filter((f) => f.state === 'fail').length)
// 이미 올라간 파일을 빼면 서버에서도 취소
async function beforeRemove(f) {
  const msg = await removeUploaded(pid.value, f.fileId)
  if (msg) { err.value = msg; return false }
  return true
}
async function submit() {
  if (!ready.value || busy.value) return
  if (LIVE) return submitLive()
  const clean = Object.fromEntries(Object.entries(files).map(([k, v]) => [k, v.map(({ name, meta }) => ({ name, meta }))]))
  registerFiles(pid.value, clean)
  ui.add = null
  toast('자료 분석을 시작했습니다.')
}
// 백엔드 연결 모드: 아직 안 올린 파일만 각각 올리고(실패한 것만 다시), 모두 올라가면 등록 완료
async function submitLive() {
  if (busy.value || restoring.value) return
  busy.value = true
  err.value = ''
  const failed = await uploadPending(pid.value, files, uploadAttempt)
  if (failed.length) {
    busy.value = false
    err.value = failText(failed)
    return
  }
  const msg = await completeProject(pid.value, uploadAttempt)
  busy.value = false
  if (msg) return (err.value = msg)
  ui.add = null
  toast('자료 분석을 시작했습니다.')
}
function close() { if (!busy.value && !checking.value) ui.add = null }
</script>
