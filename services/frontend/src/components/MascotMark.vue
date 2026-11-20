<!-- 로고: 말풍선 코치 (정장 입은 말풍선 + 삐침 머리 두 가닥).
     glass: 보라 상단 바 위에서 쓰는 밝은 버전(몸이 배경과 같은 보라라 묻히지 않도록 연보라 몸 + 보라 눈) -->
<template>
  <svg :height="size" :width="size * 128 / 154" viewBox="24 0 128 154" role="img" aria-label="PTSD" class="mascot">
    <path :d="HAIR" :fill="c.body" :stroke="c.body" stroke-width="3" stroke-linejoin="round" />
    <path :d="BODY" :fill="c.body" />
    <path d="M60 129 L88 101 L116 129Z" fill="#fff" stroke="#fff" stroke-width="7" stroke-linejoin="round" />
    <path d="M54 129 L70 104 L85 129Z" :fill="c.collar" :stroke="c.collar" stroke-width="8" stroke-linejoin="round" />
    <path d="M122 129 L106 104 L91 129Z" :fill="c.collar" :stroke="c.collar" stroke-width="8" stroke-linejoin="round" />
    <path d="M88 107 L85 112 L88 126 L91 112Z" fill="#2fc690" stroke="#2fc690" stroke-width="5" stroke-linejoin="round" />
    <rect x="67" y="58" width="9" height="16" rx="4.5" :fill="c.eye" />
    <rect x="100" y="58" width="9" height="16" rx="4.5" :fill="c.eye" />
    <path d="M82 86 H94" :stroke="c.eye" stroke-width="3.5" stroke-linecap="round" :opacity="glass ? .45 : .8" />
  </svg>
</template>

<script setup>
import { computed } from 'vue'
const props = defineProps({ size: { type: Number, default: 36 }, glass: { type: Boolean, default: false } })
const BODY = 'M62 20 H114 A34 34 0 0 1 148 54 V98 A34 34 0 0 1 114 132 H76 Q68 140 61 146 Q56 150 56.5 144 L58 132 A34 34 0 0 1 28 98 V54 A34 34 0 0 1 62 20Z' // 통통하게: 폭 108 → 120
const HAIR = 'M78 26 Q74 10 84 6 Q82 14 86 24 Q90 4 104 6 Q96 12 96 26Z'
const c = computed(() => (props.glass
  ? { body: '#ece6ff', collar: '#1f1a3a', eye: '#3a1fa6' } // 정장은 남색: 보라 배경과 구분
  : { body: '#5b2ee6', collar: '#3a1fa6', eye: '#fff' }))
</script>

<style scoped>
.mascot { display: block; flex: none; overflow: visible }
</style>
