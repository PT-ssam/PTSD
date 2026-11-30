<!-- PTSD 로고: 심사위원 다섯 명의 눈이 가운데 선 발표자를 내려다봅니다. -->
<template>
  <svg class="eyelogo" :class="variant" :width="size" :height="size" viewBox="0 0 120 120" aria-label="PTSD" role="img">
    <defs>
      <linearGradient :id="`lg${uid}`" x1="0" y1="0" x2="1" y2="1">
        <stop offset="0" stop-color="#6a3cf0" /><stop offset="1" stop-color="#4a22cf" />
      </linearGradient>
      <clipPath :id="`ec${uid}`"><path :d="ALMOND" /></clipPath>
    </defs>
    <rect v-if="variant !== 'bare'" width="120" height="120" :rx="variant === 'glass' ? 26 : 30"
      :fill="variant === 'glass' ? 'rgba(255,255,255,.18)' : `url(#lg${uid})`" />
    <g v-for="(e, i) in EYES" :key="i" :transform="`translate(${e.x} ${e.y})`">
      <g class="ball" :class="{ shut: !isOpen(i) }">
        <path :d="ALMOND" fill="#fff" />
        <g :clip-path="`url(#ec${uid})`">
          <g class="iris" :style="{ transform: look ? `translate(${e.dx}px, ${e.dy}px)` : 'translate(0px, 0px)' }">
            <circle r="4.4" :fill="variant === 'glass' ? '#4a22cf' : '#5b2ee6'" />
            <circle r="2" fill="#0d0b22" />
            <circle cx="1.3" cy="-1.3" r=".9" fill="#fff" opacity=".9" />
          </g>
        </g>
      </g>
      <path class="lid" :class="{ on: !isOpen(i) }" d="M-10 .5 Q0 6.5 10 .5" stroke="#fff" stroke-width="2.6"
        fill="none" stroke-linecap="round" />
    </g>
    <ellipse cx="60" cy="106" rx="16" ry="3" fill="#5ee6b0" opacity=".35" />
    <circle cx="60" cy="86" r="7" fill="#5ee6b0" />
    <path d="M48 106 C49 97 54 94 60 94 C66 94 71 97 72 106Z" fill="#5ee6b0" />
  </svg>
</template>

<script setup>
const props = defineProps({
  size: { type: Number, default: 36 },
  variant: { type: String, default: 'solid' }, // solid | glass | bare
  open: { type: Array, default: null }, // 눈 다섯 개를 하나씩 뜰 때 사용
  look: { type: Boolean, default: true }, // true면 발표자를 내려다봄
})
const uid = Math.random().toString(36).slice(2, 8)
const ALMOND = 'M-11 0 Q0 -9.5 11 0 Q0 9.5 -11 0Z'
const TARGET = { x: 60, y: 90 }
const EYES = [200, 235, 270, 305, 340].map((a) => {
  const r = (a * Math.PI) / 180
  const x = 60 + 40 * Math.cos(r)
  const y = 70 + 40 * Math.sin(r)
  const ang = Math.atan2(TARGET.y - y, TARGET.x - x)
  return { x: +x.toFixed(1), y: +y.toFixed(1), dx: +(3 * Math.cos(ang)).toFixed(2), dy: +(3 * Math.sin(ang)).toFixed(2) }
})
const isOpen = (i) => (props.open ? props.open[i] : true)
</script>

<style scoped>
.eyelogo { display: block; flex: none; overflow: visible }
.ball { transform-box: fill-box; transform-origin: center; transition: transform .2s cubic-bezier(.3, 1.4, .5, 1) }
.ball.shut { transform: scaleY(.04); transition-duration: .12s }
.iris { transition: transform .38s cubic-bezier(.5, 0, .2, 1) }
.lid { opacity: 0; transition: opacity .1s }
.lid.on { opacity: 1 }
</style>
