<!-- 빈 화면 그림: 정장 입은 말풍선 로고.
     큰 기록 · 기능 칸에 내역이 없을 때 씀. 라이트는 보라, 다크는 연보라(로고 glass 버전과 같은 약속)
     어디서나 시무룩한 로고 하나만 (옆에 물건 없이) -->
<template>
  <div class="ea" aria-hidden="true">
    <MascotMark :size="size" :glass="dark" mood="sad" />
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { store } from '../lib/store'
import MascotMark from './MascotMark.vue'

defineProps({ size: { type: Number, default: 64 } })
const dark = computed(() => store.theme === 'dark')
</script>

<style scoped>
.ea { display: flex; justify-content: center; margin-bottom: 8px }
</style>
