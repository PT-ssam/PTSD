<template>
  <Transition name="fade">
    <div v-if="ui.toast" class="toast"><Icon n="info" :s="16" />{{ ui.toast }}</div>
  </Transition>
</template>

<script setup>
import { ui } from '../lib/store'
import Icon from './Icon.vue'
</script>
