<template>
  <RouterView />
  <AddProposalModal v-if="ui.add && store.user" />
  <StartFlow v-if="ui.start && store.user" />
  <Toast />
</template>

<script setup>
import Toast from './components/Toast.vue'
import AddProposalModal from './components/AddProposalModal.vue'
import StartFlow from './components/StartFlow.vue'
import { store, ui } from './lib/store'
</script>
