<template>
  <RouterView :key="['sim', 'live-sim'].includes($route.name) ? $route.path : undefined" />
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
import { watch } from 'vue'
import { LIVE } from './lib/mode'
import { startInbox } from './lib/notifications'
import { store, ui, toast, loadProjects } from './lib/store'
watch(() => store.user?.id, (id, _, cleanup) => {
  if (LIVE && id != null) cleanup(startInbox(id, toast, loadProjects))
}, { immediate: true, flush: 'sync' })
</script>
