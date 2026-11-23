<template>
  <!-- 제안 수정: 제안 추가 모달과 같은 폭 규칙(파일 이름 길이에 맞춰 820 ~ 1200px) · 같은 자료 칸 비율 -->
  <Modal title="제안 수정" :sub="p.name" icon="edit" big :width="modalW" @close="emit('close')">
    <div v-if="err" class="badbar" style="margin-bottom:14px"><Icon n="alert" :s="16" />{{ err }}</div>
    <div v-if="LIVE" class="infobar" style="margin-bottom:14px"><Icon n="info" :s="16" />{{ p.status === 'nofiles' ? '자료는 홈의 \'자료 올리기\'에서 올립니다.' : '등록한 자료는 바꿀 수 없습니다. 이름과 발표 예정일만 바꿀 수 있습니다.' }}</div>
    <div v-else-if="locked" class="infobar" style="margin-bottom:14px"><Icon n="info" :s="16" />연습 기록이 있어 이름과 발표 예정일만 바꿀 수 있습니다.</div>
    <div class="nrow">
      <div><span class="lab">제안 이름<em>*</em></span>
        <label class="fld" :class="{ err: !name.trim() }"><input v-model="name" maxlength="60" /></label></div>
      <div><span class="lab">발표 예정일</span>
        <DatePicker v-model="date" :min="todayYmd()" :err="dateBad" />
        <p v-if="dateBad" class="ferr">오늘 이후 날짜를 골라 주세요.</p></div>
    </div>
    <div class="slots ep-slots">
      <FileSlot v-for="s in SLOTS" :key="s.key" v-model="files[s.key]" :def="s" :lock="locked" />
    </div>
    <template #foot>
      <span class="h">{{ changedFiles ? '자료를 바꾸면 다시 분석합니다.' : locked ? '' : `${FORMAT_TEXT.replaceAll(', ', ' · ')} · 파일당 ${MAX_MB}MB` }}</span>
      <button class="btn" @click="emit('close')">취소</button>
      <button class="btn" :class="ok && !busy ? 'pri' : 'off'" :disabled="!ok || busy" @click="save">{{ busy ? '저장 중…' : '저장' }}</button>
    </template>
  </Modal>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { updateProposal, registerFiles, toast, todayYmd, isPast, saveProjectInfo, projectFiles } from '../lib/store'
import { LIVE } from '../lib/mode'
import { SLOTS, FORMAT_TEXT, MAX_MB, slotModalWidth } from '../lib/files'
import Modal from './Modal.vue'
import FileSlot from './FileSlot.vue'
import DatePicker from './DatePicker.vue'
import Icon from './Icon.vue'

const props = defineProps({ p: Object })
const emit = defineEmits(['close'])
// 백엔드 연결 모드: 자료는 등록 완료 뒤 고정 (변경 API 없음). 화면에는 서버의 파일 이름만 보여 줌
const locked = LIVE || props.p.sessions.length > 0 || props.p.status === 'analyzing'
const name = ref(props.p.name)
const date = ref(props.p.date)
const orig = JSON.stringify(props.p.files)
const files = reactive(JSON.parse(orig))
const modalW = computed(() => slotModalWidth(files))
const changedFiles = computed(() => !locked && JSON.stringify(files) !== orig)
const bad = computed(() => Object.values(files).flat().some((f) => f.err))
// 이미 지난 날짜를 그대로 두는 것은 허용, 새로 과거 날짜로 바꾸는 것만 막음
const dateBad = computed(() => date.value !== props.p.date && isPast(date.value))
const busy = ref(false)
const err = ref('')
onMounted(async () => {
  if (!LIVE) return
  try { Object.assign(files, await projectFiles(props.p.id)) } catch (e) { err.value = e.message }
})
const ok = computed(() => LIVE ? name.value.trim() && !dateBad.value : name.value.trim() && !dateBad.value && !bad.value && SLOTS.every((s) => !s.req || files[s.key].length || props.p.status === 'nofiles'))

async function save() {
  if (LIVE) {
    busy.value = true
    err.value = (await saveProjectInfo(props.p.id, { name: name.value.trim(), date: date.value })) || ''
    busy.value = false
    if (err.value) return
    toast('저장했습니다.')
    return emit('close')
  }
  updateProposal(props.p.id, { name: name.value.trim(), date: date.value })
  if (changedFiles.value && SLOTS.every((s) => !s.req || files[s.key].length)) {
    registerFiles(props.p.id, JSON.parse(JSON.stringify(files, (k, v) => (k === 'err' || k === 'file' ? undefined : v))))
  }
  toast('저장했습니다.')
  emit('close')
}
</script>

<style scoped>
.nrow { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 12px; padding-bottom: 16px; margin-bottom: 16px; border-bottom: 1px solid var(--line) }
</style>
