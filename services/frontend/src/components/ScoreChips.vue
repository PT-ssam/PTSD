<template>
  <div class="sc4">
    <span v-for="(v, i) in scores" :key="i" :class="{ lo: v === min && v < LOW }">{{ METRICS_SHORT[i] }} {{ v }}</span>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { METRICS_SHORT } from '../lib/templates'
import { LOW } from '../lib/scoring'
const props = defineProps({ scores: Array })
const min = computed(() => Math.min(...props.scores))
</script>
