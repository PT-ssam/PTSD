<template>
  <!-- 제안 수정: 제안 추가 모달과 같은 폭(820, 긴 파일 이름은 … 으로) · 같은 자료 칸 -->
  <Modal title="제안 수정" :sub="p.name" icon="edit" big :width="820" @close="!busy && !checking && emit('close')">
    <div v-if="err" class="badbar" style="margin-bottom:14px"><Icon n="alert" :s="16" />{{ err }}</div>
    <div v-if="LIVE" class="infobar" style="margin-bottom:14px"><Icon n="info" :s="16" />{{ fileHint }}</div>
    <div v-else-if="locked" class="infobar" style="margin-bottom:14px"><Icon n="info" :s="16" />연습 기록이 있어 이름과 발표 예정일만 바꿀 수 있습니다.</div>
    <div class="nrow">
      <div><span class="lab">제안 이름<em>*</em></span>
        <label class="fld" :class="{ err: !name.trim() || dupName }"><input v-model="name" maxlength="60" /></label>
        <p v-if="dupName" class="ferr">같은 이름의 제안이 이미 있습니다.</p></div>
      <div><span class="lab">발표 예정일</span>
        <DatePicker v-model="date" :min="todayYmd()" :err="dateBad" />
        <p v-if="dateBad" class="ferr">오늘 이후 날짜를 골라 주세요.</p></div>
    </div>
    <div class="slots ep-slots">
      <FileSlot v-for="s in SLOTS" :key="s.key" v-model="files[s.key]" :def="s" @pending="pending[s.key] = $event"
        :lock="busy || locked || restoring || restoreFailed"
        :add-locked="!!repair && (!repair.addableSlots.has(s.key) || files[s.key].some(f => f.analysisFailed))"
        :can-remove="repair ? canRemoveForRepair : null" :before-remove="uploading ? beforeRemove : null" />
    </div>
    <template #foot>
      <span class="h">{{ changedFiles && !LIVE ? '자료를 바꾸면 다시 분석합니다.' : locked ? '' : `${FORMAT_TEXT.replaceAll(', ', ' · ')} · 파일당 ${MAX_MB}MB` }}</span>
      <button class="btn" :class="ok && !busy ? 'pri' : 'off'" :disabled="!ok || busy" @click="save">{{ busy ? '저장 중…' : '저장' }}</button>
    </template>
  </Modal>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { updateProposal, nameTaken, registerFiles, toast, todayYmd, isPast, saveProjectInfo, projectFiles, uploadPending, failText, removeUploaded, completeProject, repairProjectFiles, applyReopenedUpload } from '../lib/store'
import { projects as projectApi } from '../lib/api'
import { LIVE } from '../lib/mode'
import { canCompleteFiles, SLOTS, FORMAT_TEXT, MAX_MB } from '../lib/files'
import Modal from './Modal.vue'
import FileSlot from './FileSlot.vue'
import DatePicker from './DatePicker.vue'
import Icon from './Icon.vue'

const props = defineProps({ p: Object })
const emit = defineEmits(['close'])
const uploading = ref(LIVE && props.p.status === 'nofiles')
let uploadAttempt = props.p.analysisAttempt ?? 1
const repair = ref(null)
const locked = computed(() => LIVE ? !uploading.value && !repair.value : props.p.sessions.length > 0 || props.p.status === 'analyzing')
const name = ref(props.p.name)
const date = ref(props.p.date)
const orig = JSON.stringify(props.p.files)
const files = reactive(JSON.parse(orig))
const changedFiles = computed(() => !locked.value && JSON.stringify(files) !== orig)
const fileRows = computed(() => Object.values(files).flat())
const remainingFailures = computed(() => fileRows.value.filter(f => f.analysisFailed).length)
const hasStagedRepair = computed(() => repair.value &&
  (remainingFailures.value < repair.value.fileIds.length || fileRows.value.some(f => f.file)))
const bad = computed(() => fileRows.value.some(f => f.err || (uploading.value && f.state === 'reselect')))
const fileHint = computed(() => {
  if (restoring.value) return '등록한 자료를 불러오는 중입니다.'
  if (uploading.value) return 'RFP와 제안서를 올리고 저장하면 분석을 시작합니다.'
  if (repair.value) {
    if (remainingFailures.value) return `파일을 수정하려면 실패한 파일 ${remainingFailures.value}개를 빼 주세요. 정상 파일은 유지됩니다.`
    return 'RFP와 제안서가 모두 있는지 확인하고 저장해 주세요. 선택 자료는 비워 둘 수 있습니다.'
  }
  return '등록한 자료는 바꿀 수 없습니다. 이름과 발표 예정일만 바꿀 수 있습니다.'
})
// 이미 지난 날짜를 그대로 두는 것은 허용, 새로 과거 날짜로 바꾸는 것만 막음
const dateBad = computed(() => date.value !== props.p.date && isPast(date.value))
const pending = reactive({})
const checking = computed(() => Object.values(pending).some(Boolean))
const busy = ref(false)
const err = ref('')
const restoring = ref(LIVE)
// 이미 올린 파일을 불러오지 못하면: 자리만 있는 빈 줄을 지우고 자료 칸을 잠금 (이름 · 발표일만 저장)
const restoreFailed = ref(false)
onMounted(async () => {
  if (!LIVE) return
  const id = props.p.id
  let detail
  if (props.p.status === 'failed') {
    try { detail = await projectApi.detail(id) } catch (e) {
      err.value = `${e.message} 이름과 발표 예정일만 저장할 수 있습니다.`
    }
  }
  if (detail?.projectId === id && detail.status === 'UPLOADING' && Number.isSafeInteger(detail.analysisAttempt)) {
    uploading.value = true
    uploadAttempt = detail.analysisAttempt
    applyReopenedUpload(detail)
  }
  try {
    Object.assign(files, await projectFiles(id))
    if (detail?.projectId === id && detail.status === 'FAILED' && detail.canRepairFiles === true &&
        Number.isSafeInteger(detail.analysisAttempt) && detail.analysisAttempt > 0) {
      stageRepair(detail)
    }
  } catch (e) {
    err.value = `${e.message} 이름과 발표 예정일만 저장할 수 있습니다.`
    restoreFailed.value = true
    for (const k of Object.keys(files)) files[k] = []
  }
  restoring.value = false
})
function stageRepair(detail) {
  const failedIds = new Set(detail.failureDetail?.failedFiles?.map(f => f?.fileId))
  if (!failedIds.size || [...failedIds].some(id => typeof id !== 'string' || !id.trim())) return
  if ([...failedIds].some(id => !fileRows.value.some(f => f.fileId === id))) {
    err.value = '실패한 파일 목록이 변경되었습니다. 파일을 수정하려면 창을 다시 열어 주세요.'
    return
  }
  const addableSlots = new Set()
  for (const { key, req } of SLOTS) {
    if (req && !files[key].length) addableSlots.add(key)
    for (const f of files[key]) {
      if (!failedIds.has(f.fileId)) continue
      f.analysisFailed = true
      addableSlots.add(key)
    }
  }
  repair.value = { analysisAttempt: detail.analysisAttempt, fileIds: [...failedIds], addableSlots }
}
const canRemoveForRepair = f => !f.fileId || f.analysisFailed === true
// 이미 올라간 파일을 빼면 서버에서도 취소
async function beforeRemove(f) {
  const msg = await removeUploaded(props.p.id, f.fileId)
  if (msg) { err.value = msg; return false }
  return true
}
const dupName = computed(() => nameTaken(name.value.trim(), props.p.id))
const ok = computed(() => {
  if (checking.value || dupName.value || !name.value.trim() || dateBad.value || bad.value || restoring.value) return false
  if (LIVE) return !hasStagedRepair.value || (remainingFailures.value === 0 && canCompleteFiles(files))
  return SLOTS.every(s => !s.req || files[s.key].length || props.p.status === 'nofiles')
})

async function save() {
  if (!ok.value || busy.value) return
  const info = { name: name.value.trim(), date: date.value }
  if (LIVE) {
    busy.value = true
    try {
      const id = props.p.id
      err.value = (await saveProjectInfo(id, info)) || ''
      if (err.value) return
      if (hasStagedRepair.value) {
        const { analysisAttempt, fileIds } = repair.value
        err.value = (await repairProjectFiles(id, analysisAttempt, fileIds)) || ''
        if (err.value) return
        for (const f of fileRows.value) {
          if (f.fileId) f.lockedDuringRepair = true
        }
        uploading.value = true
        uploadAttempt = analysisAttempt + 1
        repair.value = null
      }
      if (uploading.value && !restoreFailed.value) {
        const failed = await uploadPending(id, files, uploadAttempt)
        if (failed.length) { err.value = failText(failed); return }
        if (canCompleteFiles(files)) {
          err.value = (await completeProject(id, uploadAttempt)) || ''
          if (err.value) return
          toast('자료 분석을 시작했습니다.')
          return emit('close')
        }
      }
      toast('저장했습니다.')
      return emit('close')
    } finally {
      busy.value = false
    }
  }
  updateProposal(props.p.id, info)
  if (changedFiles.value && canCompleteFiles(files)) {
    registerFiles(props.p.id, JSON.parse(JSON.stringify(files, (k, v) => (k === 'err' || k === 'file' ? undefined : v))))
  }
  toast('저장했습니다.')
  emit('close')
}
</script>

<style scoped>
.nrow { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; padding-bottom: 16px; margin-bottom: 16px; border-bottom: 1px solid var(--line) }
</style>
