<template>
  <svg :width="s" :height="s" viewBox="0 0 24 24" fill="none" stroke="currentColor" :stroke-width="w"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" v-html="P[n]" />
</template>

<script setup>
import P from '../lib/icons'
defineProps({ n: { type: String, required: true }, s: { type: Number, default: 16 }, w: { type: Number, default: 1.8 } })
</script>
