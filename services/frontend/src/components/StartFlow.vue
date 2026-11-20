<!-- 회차 준비 모달 묶음. 어느 화면에서 시작 버튼을 눌러도 여기서 엽니다. (store.ui.start) -->
<template>
  <template v-if="p">
    <JudgeSetupModal v-if="ui.start.step === 'setup'" :key="'s' + p.id" :p="p" @close="ui.start = null" @back="ui.start.step = 'start'" @done="ui.start = null" />
    <StartModal v-else :key="'r' + p.id" :p="p" :mode="ui.start.mode" :cats="ui.start.cats" @close="ui.start = null" @resetup="ui.start.step = 'setup'" @started="ui.start = null" />
  </template>
</template>

<script setup>
import { computed } from 'vue'
import { ui, getProposal } from '../lib/store'
import JudgeSetupModal from './JudgeSetupModal.vue'
import StartModal from './StartModal.vue'

const p = computed(() => {
  const x = ui.start && getProposal(ui.start.id)
  if (!x?.template) return null
  if (ui.start.step === 'start' && !x.prep) return null
  return x
})
</script>
