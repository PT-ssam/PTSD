<!-- 제안 추가: 1단계에서 이름과 발표일을 먼저 저장하고, 2단계에서 자료를 올립니다. -->
<template>
  <Modal title="제안 추가" big :width="modalW" :body-class="step === 1 ? 's1' : ''" @close="close">
    <template #head>
      <div class="stp">
        <span class="si" :class="step === 1 ? 'on' : 'dn'"><i><Icon v-if="step > 1" n="check" :s="11" :w="3" /><template v-else>1</template></i>기본 정보</span>
        <span class="sl"><Icon n="right" :s="13" /></span>
        <span class="si" :class="{ on: step === 2 }"><i>2</i>자료 올리기</span>
      </div>
    </template>

    <div v-if="step === 1" class="s1w">
      <div class="row">
        <span class="lab">제안 이름<em>*</em></span>
        <label class="fld" :class="{ err: tried && !name.trim() }"><input ref="nameEl" v-model="name" placeholder="예: ○○공단 차세대 데이터 플랫폼" maxlength="60" @keyup.enter="next" /></label>
        <p v-if="tried && !name.trim()" class="ferr">제안 이름을 입력해 주세요.</p>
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
        <FileSlot v-for="s in SLOTS" :key="s.key" v-model="files[s.key]" :def="s" />
      </div>
    </template>

    <template #foot>
      <template v-if="step === 1">
        <span class="h" /><button class="btn pri" @click="next">다음</button>
      </template>
      <template v-else>
        <span class="h">{{ FORMAT_TEXT.replaceAll(', ', ' · ') }} · 파일당 {{ MAX_MB }}MB</span>
        <button class="btn" @click="step = 1">이전</button>
        <button class="btn" :class="ready ? 'pri' : 'off'" :disabled="!ready" @click="submit">등록</button>
      </template>
    </template>
  </Modal>
</template>

<script setup>
import { computed, nextTick, onMounted, reactive, ref, watch } from 'vue'
import { ui, getProposal, createProposal, updateProposal, registerFiles, fmtDate, toast, todayYmd, isPast } from '../lib/store'
import { SLOTS, FORMAT_TEXT, MAX_MB, slotModalWidth } from '../lib/files'
import Modal from './Modal.vue'
import FileSlot from './FileSlot.vue'
import DatePicker from './DatePicker.vue'
import Icon from './Icon.vue'

const existing = ui.add?.id ? getProposal(ui.add.id) : null
const step = ref(existing ? 2 : 1)
const pid = ref(existing?.id || null)
const prop = computed(() => getProposal(pid.value))
const name = ref(existing?.name || '')
const date = ref(existing?.date || '')
const tried = ref(false)
const nameEl = ref(null)
const focus = () => nextTick(() => nameEl.value?.focus())
onMounted(focus)
watch(step, (v) => v === 1 && focus())
const files = reactive({ rfp: [], proposal: [], qa: [], deck: [] })

// 파일 이름 길이에 맞춰 창 폭을 늘립니다 (820 ~ 1200px). 제안 수정 모달도 같은 규칙
const modalW = computed(() => slotModalWidth(files))
const badCount = computed(() => Object.values(files).flat().filter((f) => f.err).length)
const ready = computed(() => !badCount.value && SLOTS.every((s) => !s.req || files[s.key].length))

function next() {
  tried.value = true
  if (!name.value.trim() || isPast(date.value)) return
  // 이름과 발표일은 이 단계에서 바로 저장합니다.
  if (pid.value) updateProposal(pid.value, { name: name.value.trim(), date: date.value })
  else pid.value = createProposal(name.value.trim(), date.value).id
  step.value = 2
}
function submit() {
  const clean = Object.fromEntries(Object.entries(files).map(([k, v]) => [k, v.map(({ name, meta }) => ({ name, meta }))]))
  registerFiles(pid.value, clean)
  ui.add = null
  toast('자료를 분석하고 있습니다. 끝나면 알려 드립니다.')
}
function close() { ui.add = null }
</script>
