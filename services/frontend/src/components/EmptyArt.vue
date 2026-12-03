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
/* 두리번: 몸은 그대로, 눈만 왼쪽 → 오른쪽으로 "뭐 없나" 찾고, 땀방울이 흘러내렸다 사라짐 (3.2초마다). 움직임 줄이기 설정이면 멈춤 */
.ea :deep(.mascot) { overflow: visible }
.ea :deep(.mm-eyes) { animation: ea-look 3.2s ease-in-out infinite }
.ea :deep(.mm-drop) { transform-box: fill-box; transform-origin: center; animation: ea-drop 3.2s ease-in 1.2s infinite both }
@keyframes ea-look { 0%, 20% { transform: translateX(0) } 30%, 45% { transform: translateX(-7px) } 55%, 70% { transform: translateX(7px) } 80%, 100% { transform: translateX(0) } }
@keyframes ea-drop { 0% { transform: translateY(-6px) scale(.7); opacity: 0 } 15% { transform: translateY(0) scale(1); opacity: 1 } 60% { transform: translateY(12px); opacity: 1 } 85%, 100% { transform: translateY(20px) scale(.8); opacity: 0 } }
@media (prefers-reduced-motion: reduce) { .ea :deep(.mm-eyes), .ea :deep(.mm-drop) { animation: none } }
</style>
