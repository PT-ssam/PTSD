<template>
  <!-- 제안 수정: 제안 추가 모달과 같은 폭(820, 긴 파일 이름은 … 으로) · 같은 자료 칸 -->
  <Modal title="제안 수정" :sub="p.name" icon="edit" big :width="820" @close="!busy && !checking && emit('close')">
    <div v-if="err" class="badbar" style="margin-bottom:14px"><Icon n="alert" :s="16" />{{ err }}</div>
    <div v-if="LIVE" class="infobar" style="margin-bottom:14px"><Icon n="info" :s="16" />{{ uploading ? 'RFP와 제안서를 올리고 저장하면 자료 등록이 끝나고 분석을 시작합니다.' : '등록한 자료는 바꿀 수 없습니다. 이름과 발표 예정일만 바꿀 수 있습니다.' }}</div>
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
      <FileSlot v-for="s in SLOTS" :key="s.key" v-model="files[s.key]" :def="s" @pending="pending[s.key] = $event" :lock="busy || locked || restoring || restoreFailed" :before-remove="uploading ? beforeRemove : null" />
    </div>
    <template #foot>
      <span class="h">{{ changedFiles && !LIVE ? '자료를 바꾸면 다시 분석합니다.' : locked ? '' : `${FORMAT_TEXT.replaceAll(', ', ' · ')} · 파일당 ${MAX_MB}MB` }}</span>
      <button class="btn" :class="ok && !busy ? 'pri' : 'off'" :disabled="!ok || busy" @click="save">{{ busy ? '저장 중…' : '저장' }}</button>
    </template>
  </Modal>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { updateProposal, nameTaken, registerFiles, toast, todayYmd, isPast, saveProjectInfo, projectFiles, uploadPending, failText, removeUploaded, completeProject } from '../lib/store'
import { LIVE } from '../lib/mode'
import { canCompleteFiles, SLOTS, FORMAT_TEXT, MAX_MB } from '../lib/files'
import Modal from './Modal.vue'
import FileSlot from './FileSlot.vue'
import DatePicker from './DatePicker.vue'
import Icon from './Icon.vue'

const props = defineProps({ p: Object })
const emit = defineEmits(['close'])
// 백엔드 연결 모드: 자료 등록을 끝내지 않은 제안(UPLOADING)은 여기서도 자료를 올리고 뺄 수 있음.
// 등록을 끝낸 제안은 자료가 고정 (변경 API 없음) → 서버의 파일 이름만 보여 줌
const uploading = LIVE && props.p.status === 'nofiles'
const locked = LIVE ? !uploading : props.p.sessions.length > 0 || props.p.status === 'analyzing'
const name = ref(props.p.name)
const date = ref(props.p.date)
const orig = JSON.stringify(props.p.files)
const files = reactive(JSON.parse(orig))
const changedFiles = computed(() => !locked && JSON.stringify(files) !== orig)
const bad = computed(() => Object.values(files).flat().some((f) => f.err || (uploading && f.state === 'reselect')))
// 이미 지난 날짜를 그대로 두는 것은 허용, 새로 과거 날짜로 바꾸는 것만 막음
const dateBad = computed(() => date.value !== props.p.date && isPast(date.value))
const pending = reactive({})
const checking = computed(() => Object.values(pending).some(Boolean))
const busy = ref(false)
const err = ref('')
const restoring = ref(false)
// 이미 올린 파일을 불러오지 못하면: 자리만 있는 빈 줄을 지우고 자료 칸을 잠금 (이름 · 발표일만 저장)
const restoreFailed = ref(false)
onMounted(async () => {
  if (!LIVE) return
  restoring.value = true
  try { Object.assign(files, await projectFiles(props.p.id)) } catch (e) {
    err.value = `${e.message} 이름과 발표 예정일만 저장할 수 있습니다.`
    restoreFailed.value = true
    for (const k of Object.keys(files)) files[k] = []
  }
  restoring.value = false
})
// 이미 올라간 파일을 빼면 서버에서도 취소
async function beforeRemove(f) {
  const msg = await removeUploaded(props.p.id, f.fileId)
  if (msg) { err.value = msg; return false }
  return true
}
const dupName = computed(() => nameTaken(name.value.trim(), props.p.id))
const ok = computed(() => !checking.value && !dupName.value && (LIVE ? name.value.trim() && !dateBad.value && !bad.value && !restoring.value : name.value.trim() && !dateBad.value && !bad.value && SLOTS.every((s) => !s.req || files[s.key].length || props.p.status === 'nofiles')))

async function save() {
  if (!ok.value || busy.value) return
  const info = { name: name.value.trim(), date: date.value }
  if (LIVE) {
    busy.value = true
    err.value = (await saveProjectInfo(props.p.id, info)) || ''
    if (!err.value && uploading && !restoreFailed.value) {
      // 고른 파일을 올리고, 필수 자료(RFP · 제안서)가 모두 있으면 등록 완료 → 분석 시작
      const failed = await uploadPending(props.p.id, files)
      if (failed.length) err.value = failText(failed)
      else if (canCompleteFiles(files)) {
        err.value = (await completeProject(props.p.id)) || ''
        if (!err.value) { busy.value = false; toast('자료 분석을 시작했습니다.'); return emit('close') }
      }
    }
    busy.value = false
    if (err.value) return
    toast('저장했습니다.')
    return emit('close')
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
