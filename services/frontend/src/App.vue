<template>
  <RouterView />
  <AddProposalModal v-if="ui.add && store.user" />
  <StartFlow v-if="ui.start && store.user" />
  <ResumeConfirm v-if="ui.resume && store.user" />
  <Toast />
  <WelcomeOverlay v-if="ui.welcome && store.user" />
</template>

<script setup>
import Toast from './components/Toast.vue'
import ResumeConfirm from './components/ResumeConfirm.vue'
import AddProposalModal from './components/AddProposalModal.vue'
import StartFlow from './components/StartFlow.vue'
import WelcomeOverlay from './components/WelcomeOverlay.vue'
import { store, ui } from './lib/store'
</script>
