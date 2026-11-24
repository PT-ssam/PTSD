<template>
  <RouterView />
  <AddProposalModal v-if="ui.add && store.user" />
  <StartFlow v-if="ui.start && store.user" />
  <Toast />
  <WelcomeOverlay v-if="ui.welcome && store.user" />
</template>

<script setup>
import Toast from './components/Toast.vue'
import AddProposalModal from './components/AddProposalModal.vue'
import StartFlow from './components/StartFlow.vue'
import WelcomeOverlay from './components/WelcomeOverlay.vue'
import { store, ui } from './lib/store'
</script>
