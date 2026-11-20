<!-- PTSD 작은 로고: 첫 화면(글자 변신)의 네 글자를 2x2로 모은 타일.
     마우스를 올리면 첫 화면처럼 글자가 뜻 아이콘(발표 · 연습 · 모의 심사 · 복기)으로 바뀝니다.
     이전 눈 로고는 EyeLogo.vue 에 그대로 있습니다. -->
<template>
  <span class="bmark" :class="[variant, { hover }]" :style="{ width: size + 'px', height: size + 'px', borderRadius: size * .26 + 'px', padding: size * .13 + 'px', gap: size * .02 + 'px' }"
    role="img" aria-label="PTSD">
    <span v-for="c in CELLS" :key="c.k" class="bm-cell">
      <b :style="{ fontSize: size * .3 + 'px' }">{{ c.k }}</b>
      <svg viewBox="0 0 24 24" :width="size * .3" :height="size * .3" fill="none" stroke="currentColor" stroke-width="2.2"
        stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path v-for="d in c.icon" :key="d" :d="d" /></svg>
    </span>
  </span>
</template>

<script setup>
defineProps({
  size: { type: Number, default: 36 },
  variant: { type: String, default: 'solid' }, // solid: 보라 타일 | glass: 보라 배경 위 반투명 타일
  hover: { type: Boolean, default: true }, // 마우스를 올리면 아이콘으로 바뀜
})
const CELLS = [
  { k: 'P', icon: ['M3 4.5h18v11.5H3z', 'M8 20h8', 'M12 16v4', 'M7 12.5l3-3 2.5 2 4.5-4.5'] },
  { k: 'T', icon: ['M20 12a8 8 0 1 1-2.3-5.6', 'M20 4.5v3.9h-3.9', 'M10 9.5l4 2.5-4 2.5z'] },
  { k: 'S', icon: ['M3.5 4.5h11v7.5H8l-3.5 3v-3h-1z', 'M14.5 9h6v7.5h-1v3l-3-3H10v-3'] },
  { k: 'D', icon: ['M6 3h9l4 4v14H6z', 'M15 3v4h4', 'M9.5 17v-3', 'M12.5 17v-6', 'M15.5 17v-4'] },
]
</script>

<style scoped>
.bmark { position: relative; flex: none; display: grid; grid-template-columns: 1fr 1fr; grid-template-rows: 1fr 1fr; color: #fff; overflow: hidden }
.bmark.solid { background: linear-gradient(135deg, #6a3cf0, #4a22cf); box-shadow: 0 6px 14px -6px rgba(74, 34, 207, .55) }
.bmark.glass { background: rgba(255, 255, 255, .18); box-shadow: inset 0 0 0 1px rgba(255, 255, 255, .22) }
.bm-cell { position: relative; min-width: 0; min-height: 0; display: flex; align-items: center; justify-content: center }
.bm-cell b { font-family: Pretendard, sans-serif; font-weight: 800; line-height: 1; letter-spacing: -.02em; transition: opacity .2s, transform .2s, filter .2s }
.bm-cell svg { position: absolute; opacity: 0; transform: scale(.85); transition: opacity .2s, transform .2s }
.bm-cell:nth-child(4) b { color: #c9f7e4 }
.bmark.hover:hover .bm-cell b { opacity: 0; transform: scale(.9); filter: blur(2px) }
.bmark.hover:hover .bm-cell svg { opacity: 1; transform: none }
.bmark.hover:hover .bm-cell:nth-child(2) * { transition-delay: .05s }
.bmark.hover:hover .bm-cell:nth-child(3) * { transition-delay: .1s }
.bmark.hover:hover .bm-cell:nth-child(4) * { transition-delay: .15s }
</style>
