<template>
  <div class="sc4">
    <span v-for="(v, i) in scores" :key="i" :class="{ lo: v != null && v === min && v < LOW, na: v == null }" :title="v == null ? '사실 주장이 없어 채점하지 않음' : null">{{ METRICS_SHORT[i] }} {{ qs(v) }}</span>
  </div>
</template>
<script setup>
import { computed } from 'vue'
import { METRICS_SHORT } from '../lib/templates'
import { LOW, minScore, qs } from '../lib/scoring'
const props = defineProps({ scores: Array })
const min = computed(() => minScore(props.scores))
</script>

<style scoped>
.sc4 .na { color: var(--ink4); background: none; border-style: dashed } /* 해당 없음(N/A) */
</style>
