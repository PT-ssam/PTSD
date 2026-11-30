<!-- 임시 로고: 질문(흰 말풍선)과 답(민트 말풍선)을 주고받는 모양. 탭 아이콘(public/favicon.svg)과 같은 그림 -->
<template>
  <svg :width="size" :height="size" viewBox="0 0 64 64" role="img" aria-label="PTSD" class="logomark">
    <!-- 상단 바(glass)에서는 네모 칸 없이 말풍선만: 질문은 연보라, 답은 민트 -->
    <rect v-if="!glass" width="64" height="64" rx="15" fill="#5b2ee6" />
    <path d="M10 14h26a4 4 0 0 1 4 4v14a4 4 0 0 1-4 4H22l-8 6v-6h-4a4 4 0 0 1-4-4V18a4 4 0 0 1 4-4z" :fill="glass ? '#e2d9ff' : '#fff'" />
    <path d="M54 26H40v10a4 4 0 0 1-4 4h-6v4a4 4 0 0 0 4 4h12l8 6v-6a4 4 0 0 0 4-4V30a4 4 0 0 0-4-4z" fill="#5ee6b0" />
  </svg>
</template>

<script setup>
defineProps({ size: { type: Number, default: 36 }, glass: { type: Boolean, default: false } })
</script>

<style scoped>
.logomark { display: block; flex: none }
</style>
