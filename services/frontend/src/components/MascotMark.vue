<!-- 로고: 말풍선 코치 (정장 입은 말풍선 + 삐침 머리 두 가닥).
     glass: 보라 상단 바 위에서 쓰는 밝은 버전(몸이 배경과 같은 보라라 묻히지 않도록 연보라 몸 + 보라 눈) -->
<template>
  <svg :height="size" :width="size * 128 / 154" viewBox="24 0 128 154" role="img" aria-label="PTSD" class="mascot">
    <!-- d3: 입체 버전 (위 왼쪽에서 빛을 받는 그러데이션 + 반짝임 + 바닥 그림자) -->
    <defs v-if="d3">
      <!-- glass(밝은 몸): 흰 → 연보라 / 기본: 밝은 보라 → 진한 보라 -->
      <radialGradient :id="gid" cx="35%" cy="25%" r="85%"><stop offset="0" :stop-color="glass ? '#ffffff' : '#8f6dff'" /><stop offset=".55" :stop-color="glass ? '#ece6ff' : '#5b2ee6'" /><stop offset="1" :stop-color="glass ? '#c3b2ff' : '#2e1494'" /></radialGradient>
    </defs>
    <ellipse v-if="d3" cx="88" cy="151" rx="38" ry="4" fill="#1d0f5e" opacity=".22" />
    <path :d="HAIR" :fill="bodyFill" :stroke="bodyFill" stroke-width="3" stroke-linejoin="round" />
    <path :d="BODY" :fill="bodyFill" />
    <path v-if="d3" d="M50 40 Q66 26 92 26" fill="none" stroke="#fff" stroke-width="5" stroke-linecap="round" :opacity="glass ? .9 : .45" />
    <path d="M60 129 L88 101 L116 129Z" fill="#fff" stroke="#fff" stroke-width="7" stroke-linejoin="round" />
    <path d="M54 129 L70 104 L85 129Z" :fill="c.collar" :stroke="c.collar" stroke-width="8" stroke-linejoin="round" />
    <path d="M122 129 L106 104 L91 129Z" :fill="c.collar" :stroke="c.collar" stroke-width="8" stroke-linejoin="round" />
    <path d="M88 107 L85 112 L88 126 L91 112Z" fill="#2fc690" stroke="#2fc690" stroke-width="5" stroke-linejoin="round" />
    <template v-if="mood === 'sad'">
      <!-- 시무룩: 작은 눈 · 내려간 입 · 옆에 땀방울 -->
      <rect x="67" y="60" width="9" height="12" rx="4.5" :fill="c.eye" />
      <rect x="100" y="60" width="9" height="12" rx="4.5" :fill="c.eye" />
      <path d="M80 91 Q88 84 96 91" fill="none" :stroke="c.eye" stroke-width="3.5" stroke-linecap="round" />
      <path d="M158 24 Q171 44 158 52 Q145 44 158 24Z" :fill="c.drop" />
    </template>
    <template v-else-if="mood === 'peek'">
      <!-- 들여다봄: 눈을 오른쪽으로 · 놀란 입 -->
      <rect x="76" y="58" width="9" height="16" rx="4.5" :fill="c.eye" />
      <rect x="109" y="58" width="9" height="16" rx="4.5" :fill="c.eye" />
      <ellipse cx="98" cy="89" rx="5" ry="4.5" :fill="c.eye" />
    </template>
    <template v-else>
      <rect x="67" y="58" width="9" height="16" rx="4.5" :fill="c.eye" />
      <rect x="100" y="58" width="9" height="16" rx="4.5" :fill="c.eye" />
      <path d="M82 86 H94" :stroke="c.eye" stroke-width="3.5" stroke-linecap="round" :opacity="glass ? .45 : .8" />
    </template>
  </svg>
</template>

<script setup>
import { computed, useId } from 'vue'
const props = defineProps({ size: { type: Number, default: 36 }, glass: { type: Boolean, default: false }, mood: { type: String, default: '' }, d3: { type: Boolean, default: true } }) // d3: 입체(기본). 평면이 필요하면 :d3="false"
const gid = 'mm' + useId()
const bodyFill = computed(() => (props.d3 ? `url(#${gid})` : c.value.body)) // mood: '' · sad(빈 화면) · peek(빈 휴지통 들여다봄)
const BODY = 'M62 20 H114 A34 34 0 0 1 148 54 V98 A34 34 0 0 1 114 132 H76 Q68 140 61 146 Q56 150 56.5 144 L58 132 A34 34 0 0 1 28 98 V54 A34 34 0 0 1 62 20Z' // 통통하게: 폭 108 → 120
const HAIR = 'M78 26 Q74 10 84 6 Q82 14 86 24 Q90 4 104 6 Q96 12 96 26Z'
const c = computed(() => (props.glass
  ? { body: '#ece6ff', collar: '#1f1a3a', eye: '#3a1fa6', drop: '#9fc2ff' } // 정장은 남색: 보라 배경과 구분
  : { body: '#5b2ee6', collar: '#3a1fa6', eye: '#fff', drop: '#8fb6ff' }))
</script>

<style scoped>
.mascot { display: block; flex: none; overflow: visible }
</style>
