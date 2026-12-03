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
    <!-- 눈: look(-1~1)만큼 커서 쪽으로 · blink 면 깜빡 -->
    <g :transform="`translate(${(look?.x || 0) * 4} ${(look?.y || 0) * 3})`">
      <g class="mm-eyes" :class="{ blink }">
        <template v-if="eyes === 'arc' || eyes === 'wink'">
          <rect v-if="eyes === 'wink'" x="67" y="58" width="9" height="16" rx="4.5" :fill="c.eye" />
          <path v-else d="M66 67 Q71.5 58 77 67" fill="none" :stroke="c.eye" stroke-width="4" stroke-linecap="round" />
          <path d="M99 67 Q104.5 58 110 67" fill="none" :stroke="c.eye" stroke-width="4" stroke-linecap="round" />
        </template>
        <template v-else-if="eyes === 'sleep'">
          <path d="M66 64 Q71.5 70 77 64" fill="none" :stroke="c.eye" stroke-width="3.5" stroke-linecap="round" />
          <path d="M99 64 Q104.5 70 110 64" fill="none" :stroke="c.eye" stroke-width="3.5" stroke-linecap="round" />
        </template>
        <template v-else-if="eyes === 'dizzy'">
          <path d="M66.5 66 a5 5 0 1 1 10 0 a3.6 3.6 0 1 1 -7.2 0 a2 2 0 1 1 4 0" fill="none" :stroke="c.eye" stroke-width="2.6" stroke-linecap="round" />
          <path d="M99.5 66 a5 5 0 1 1 10 0 a3.6 3.6 0 1 1 -7.2 0 a2 2 0 1 1 4 0" fill="none" :stroke="c.eye" stroke-width="2.6" stroke-linecap="round" />
        </template>
        <template v-else-if="eyes === 'wow'">
          <ellipse cx="71.5" cy="65" rx="6" ry="9" :fill="c.eye" /><ellipse cx="104.5" cy="65" rx="6" ry="9" :fill="c.eye" />
          <circle cx="73.5" cy="61.5" r="2" fill="#fff" /><circle cx="106.5" cy="61.5" r="2" fill="#fff" />
        </template>
        <template v-else-if="eyes === 'love'">
          <path :d="heart(71.5, 66)" fill="#ff5c8a" /><path :d="heart(104.5, 66)" fill="#ff5c8a" />
        </template>
        <template v-else>
          <rect :x="eyes === 'peek' ? 76 : 67" :y="eyes === 'sad' ? 60 : 58" width="9" :height="eyes === 'sad' ? 12 : 16" rx="4.5" :fill="c.eye" />
          <rect :x="eyes === 'peek' ? 109 : 100" :y="eyes === 'sad' ? 60 : 58" width="9" :height="eyes === 'sad' ? 12 : 16" rx="4.5" :fill="c.eye" />
        </template>
      </g>
    </g>
    <g :transform="`translate(${(look?.x || 0) * 2} ${(look?.y || 0) * 1.5})`">
      <path v-if="mouth === 'sad'" d="M80 91 Q88 84 96 91" fill="none" :stroke="c.eye" stroke-width="3.5" stroke-linecap="round" />
      <ellipse v-else-if="mouth === 'talk'" cx="88" cy="87" rx="6" ry="2" :fill="c.eye"><animate attributeName="ry" values="1.5;4.5;2;5;1.5" dur=".7s" repeatCount="indefinite" /></ellipse>
      <ellipse v-else-if="mouth === 'o'" :cx="mood === 'peek' ? 98 : 88" cy="89" rx="5" ry="4.5" :fill="c.eye" />
      <ellipse v-else-if="mouth === 'zz'" cx="88" cy="88" rx="3" ry="2.4" :fill="c.eye" />
      <path v-else-if="mouth === 'wave'" d="M80 88 q4 -4 8 0 t8 0" fill="none" :stroke="c.eye" stroke-width="3" stroke-linecap="round" />
      <path v-else-if="mouth === 'smile'" d="M80 84 Q88 94 96 84" fill="none" :stroke="c.eye" stroke-width="3.5" stroke-linecap="round" />
      <path v-else d="M82 86 H94" :stroke="c.eye" stroke-width="3.5" stroke-linecap="round" :opacity="glass ? .45 : .8" />
    </g>
    <!-- 심사위원 모드: 안경 + 곧은 눈썹 (마스코트를 빠르게 여러 번 누르면) -->
    <g v-if="mood === 'judge'" :transform="`translate(${(look?.x || 0) * 4} ${(look?.y || 0) * 3})`">
      <path d="M63 49 L80 52 M96 52 L113 49" :stroke="c.eye" stroke-width="3.5" stroke-linecap="round" />
      <rect x="61" y="55" width="21" height="22" rx="7" fill="#fff" fill-opacity=".22" :stroke="c.eye" stroke-width="3" />
      <rect x="94" y="55" width="21" height="22" rx="7" fill="#fff" fill-opacity=".22" :stroke="c.eye" stroke-width="3" />
      <path d="M82 63 Q88 59 94 63" fill="none" :stroke="c.eye" stroke-width="3" stroke-linecap="round" />
    </g>
    <path v-if="mood === 'sad'" class="mm-drop" d="M158 24 Q171 44 158 52 Q145 44 158 24Z" :fill="c.drop" />
    <!-- 볼터치: 기분 좋은 표정 -->
    <template v-if="['happy', 'wink', 'love'].includes(mood)"><ellipse cx="58" cy="82" rx="6" ry="3.5" fill="#ff8fb0" opacity=".55" /><ellipse cx="118" cy="82" rx="6" ry="3.5" fill="#ff8fb0" opacity=".55" /></template>
  </svg>
</template>

<script setup>
import { computed, useId } from 'vue'
// mood: '' · sad(빈 화면) · peek(들여다봄) · talk(말하는 중) · happy(웃음) · wink(윙크) · wow(놀람) · love(하트 눈)
// look: 눈이 볼 방향 { x, y } (-1~1, 커서 따라보기) · blink: 눈 깜빡임
const props = defineProps({ size: { type: Number, default: 36 }, glass: { type: Boolean, default: false }, mood: { type: String, default: '' }, d3: { type: Boolean, default: true }, look: Object, blink: Boolean }) // d3: 입체(기본). 평면이 필요하면 :d3="false"
const gid = 'mm' + useId()
const FACE = { sleep: ['sleep', 'zz'], dizzy: ['dizzy', 'wave'], judge: ['n', 'line'], sad: ['sad', 'sad'], talk: ['n', 'talk'], peek: ['peek', 'o'], happy: ['arc', 'smile'], wink: ['wink', 'smile'], wow: ['wow', 'o'], love: ['love', 'smile'] }
const eyes = computed(() => (FACE[props.mood] || ['n'])[0])
const mouth = computed(() => (FACE[props.mood] || ['n', 'line'])[1])
const heart = (x, y) => `M${x} ${y + 6} C${x - 10} ${y - 1} ${x - 6} ${y - 10} ${x} ${y - 4} C${x + 6} ${y - 10} ${x + 10} ${y - 1} ${x} ${y + 6}Z`
const bodyFill = computed(() => (props.d3 ? `url(#${gid})` : c.value.body)) // mood: '' · sad(빈 화면) · peek(빈 휴지통 들여다봄)
const BODY = 'M62 20 H114 A34 34 0 0 1 148 54 V98 A34 34 0 0 1 114 132 H76 Q68 140 61 146 Q56 150 56.5 144 L58 132 A34 34 0 0 1 28 98 V54 A34 34 0 0 1 62 20Z' // 통통하게: 폭 108 → 120
const HAIR = 'M78 26 Q74 10 84 6 Q82 14 86 24 Q90 4 104 6 Q96 12 96 26Z'
const c = computed(() => (props.glass
  ? { body: '#ece6ff', collar: '#1f1a3a', eye: '#3a1fa6', drop: '#9fc2ff' } // 정장은 남색: 보라 배경과 구분
  : { body: '#5b2ee6', collar: '#3a1fa6', eye: '#fff', drop: '#8fb6ff' }))
</script>

<style scoped>
.mascot { display: block; flex: none; overflow: visible }
.mm-eyes { transform-box: fill-box; transform-origin: center; transition: transform .08s }
.mm-eyes.blink { transform: scaleY(.12) }
</style>
