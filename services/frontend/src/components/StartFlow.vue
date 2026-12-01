<!-- 회차 준비 모달 묶음. 어느 화면에서 시작 버튼을 눌러도 여기서 엽니다. (store.ui.start) -->
<template>
  <template v-if="p">
    <JudgeSetupModal v-if="ui.start.step === 'setup'" :key="'s' + p.id" :p="p" @close="ui.start = null" @back="backToStart" @done="ui.start = null" />
    <StartModal v-else :key="'r' + p.id" :p="p" :mode="ui.start.mode" :cats="ui.start.cats" @close="ui.start = null" @resetup="ui.start.step = 'setup'" @started="ui.start = null" />
  </template>
</template>

<script setup>
import { computed } from 'vue'
import { ui, getProposal } from '../lib/store'
import JudgeSetupModal from './JudgeSetupModal.vue'
import StartModal from './StartModal.vue'

function backToStart() {
  if (p.value.prep.failed) ui.start = null
  else ui.start.step = 'start'
}

const p = computed(() => {
  const x = ui.start && getProposal(ui.start.id)
  if (!x?.template && !x?.live) return null // 목업은 질문 틀, 백엔드 연결 모드는 서버 구성이 있어야 열림
  if (ui.start.step === 'start' && !x.prep) return null
  return x
})
</script>
