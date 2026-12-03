<!-- 오각형(방사형) 그래프: 분야 5개(사업 · 기술 · 수행 · 재무 · 운영)의 점수를 꼭짓점에.
     series 여러 개를 겹쳐 그림(예: 처음 회차 = 점선, 최근 회차 = 색 채움). 값이 없으면(그 분야 질문 없음) 가운데로 -->
<template>
  <svg :viewBox="vb" class="rd" role="img" :aria-label="aria">
    <!-- 눈금: 2 · 4 · 6 · 8 · 10점 -->
    <polygon v-for="v in [2, 4, 6, 8, 10]" :key="v" :points="ring(v)" class="rd-grid" :class="{ out: v === 10 }" />
    <!-- 연습량 띠(bands 0~1): 오각형 바깥 테두리를 따라 분야마다 두께가 다른 띠 -->
    <template v-if="bands"><polygon v-for="(b, i) in bands" :key="'bd' + i" :points="band(i, b)" class="rd-band" :class="{ on: selected === i }" /></template>
    <!-- 고른 분야: 그 꼭짓점 쪽 부채꼴을 옅게 칠함 -->
    <polygon v-if="selected != null" :points="wedge(selected)" class="rd-sel" />
    <line v-for="(a, i) in axes" :key="'l' + i" :x1="C" :y1="C" :x2="pt(i, 10)[0]" :y2="pt(i, 10)[1]" class="rd-grid" :class="{ on: selected === i }" />
    <g :key="drawKey">
      <polygon v-for="s in series" :key="s.label" :points="shape(s.values)" :fill="s.fill ? s.color : 'none'" :class="{ fl: s.fill }"
        :stroke="s.color" :stroke-width="s.fill ? 2.2 : 1.6" :stroke-dasharray="s.dashed ? '4 3' : null" stroke-linejoin="round" class="rd-shape" />
      <template v-for="s in series.filter((x) => x.fill)" :key="'p' + s.label">
        <circle v-for="(v, i) in s.values" :key="i" :cx="pt(i, v ?? 0)[0]" :cy="pt(i, v ?? 0)[1]" :r="selected === i ? 5.5 : 3.2" :fill="s.color" class="rd-dot" :class="{ on: selected === i }" />
      </template>
    </g>
    <!-- 분야 이름 + 최근 점수 -->
    <!-- 누르면 그 분야를 고름 (부채꼴 전체가 누르는 자리) -->
    <template v-if="pickable"><polygon v-for="(a, i) in axes" :key="'h' + i" :points="wedge(i, 13)" class="rd-hit" @click="emit('pick', i)" /></template>
    <g v-for="(a, i) in axes" :key="'t' + i" class="rd-lab" :class="{ on: selected === i, pk: pickable }" @click="pickable && emit('pick', i)">
      <text :x="lab(i)[0]" :y="lab(i)[1]" :text-anchor="anchor(i)">{{ a }}</text>
      <text :x="lab(i)[0]" :y="lab(i)[1] + 15" :text-anchor="anchor(i)" class="rd-v" :class="{ lo: low(main?.values[i]) }">{{ f1(main?.values[i]) }}</text>
      <!-- 연습량(질문 수) · 반복해서 낮은 주제 수 -->
      <text v-if="notes" :x="lab(i)[0]" :y="lab(i)[1] + 28" :text-anchor="anchor(i)" class="rd-n">{{ notes[i].q }}문항<tspan v-if="notes[i].weak" class="w"> · 약점 {{ notes[i].weak }}</tspan></text>
    </g>
  </svg>
</template>

<script setup>
import { computed } from 'vue'
import { LOW, f1 } from '../lib/scoring'

// axes: 꼭짓점 이름 / series: [{ label, color, values(축 순서), dashed, fill }] / 점수는 0~10
// selected: 고른 꼭짓점(강조) / pickable: 누르면 pick 이벤트
// bands: 축마다 0~1 (연습량 띠 두께) / notes: 축마다 { q: 질문 수, weak: 반복해서 낮은 주제 수 }
const props = defineProps({ axes: Array, series: Array, drawKey: { type: String, default: '' }, selected: { type: Number, default: null }, pickable: Boolean, bands: Array, notes: Array })
const emit = defineEmits(['pick'])
const S = 280, C = S / 2, Rr = 82
const ang = (i) => -Math.PI / 2 + (i * 2 * Math.PI) / props.axes.length
const pt = (i, v) => [C + Math.cos(ang(i)) * Rr * (v / 10), C + Math.sin(ang(i)) * Rr * (v / 10)]
const ring = (v) => props.axes.map((_, i) => pt(i, v).join(',')).join(' ')
const shape = (vs) => vs.map((v, i) => pt(i, v ?? 0).join(',')).join(' ')
// 이름 자리: 띠가 있으면 띠 바깥으로. 위쪽 꼭짓점은 글 줄 수만큼 더 위로
const lab = (i) => {
  const d = props.bands ? 38 : 22, lines = props.notes ? 3 : 2
  const [x, y] = [C + Math.cos(ang(i)) * (Rr + d), C + Math.sin(ang(i)) * (Rr + d)]
  return [x, y < C - 10 ? y - 8 - (lines - 2) * 13 : y > C + 10 ? y + 4 : y - 4 - (lines - 2) * 6]
}
const anchor = (i) => { const x = Math.cos(ang(i)); return x > 0.3 ? 'start' : x < -0.3 ? 'end' : 'middle' }
// 꼭짓점 i를 가운데로 하는 부채꼴(양옆 이웃까지의 절반 각도). r: 바깥 반지름(10점 기준 배율)
const wedge = (i, r = 10) => { const n = props.axes.length, h = Math.PI / n, a = ang(i); const p = (t) => [C + Math.cos(t) * Rr * (r / 10), C + Math.sin(t) * Rr * (r / 10)].join(','); return [`${C},${C}`, p(a - h), p(a), p(a + h)].join(' ') }
// 띠: 꼭짓점 i 양옆 변의 절반씩(이웃 꼭짓점과의 가운데까지)을 바깥으로 두께 t만큼
const band = (i, b) => {
  const n = props.axes.length, at = (k, r) => pt(((k % n) + n) % n, r)
  const mid = (a, c) => [(a[0] + c[0]) / 2, (a[1] + c[1]) / 2]
  const r0 = 10.5, r1 = 10.5 + 0.4 + b * 2.4
  const pts = [mid(at(i - 1, r0), at(i, r0)), at(i, r0), mid(at(i, r0), at(i + 1, r0)), mid(at(i, r1), at(i + 1, r1)), at(i, r1), mid(at(i - 1, r1), at(i, r1))]
  return pts.map((p) => p.join(',')).join(' ')
}
// 띠 · 글 줄이 있으면 바깥 글씨가 잘리지 않게 둘레에 여백
const vb = computed(() => { const m = props.bands ? 56 : 0; return `${-m} ${-m * 0.6} ${S + m * 2} ${S + m * 1.2}` })
const main = computed(() => props.series.find((s) => s.fill) || props.series.at(-1))
const low = (v) => v != null && v < LOW
const aria = computed(() => props.axes.map((a, i) => `${a} ${main.value?.values[i] == null ? '없음' : f1(main.value.values[i])}`).join(', '))
</script>

<style scoped>
.rd { width: 100%; max-width: var(--rd-max, 300px); height: auto; display: block; margin: 0 auto; overflow: visible }
.rd-grid { fill: none; stroke: color-mix(in srgb, var(--ink) 16%, transparent); stroke-width: 1 } /* 눈금선은 회색이되 또렷하게 */
.rd-grid.out { stroke: color-mix(in srgb, var(--ink) 30%, transparent); stroke-width: 1.4 } /* 바깥 테두리만 조금 더 진하게 (색 · 채움 없이) */
.rd-shape { transform-origin: 140px 140px; animation: grow .7s cubic-bezier(.2, .7, .2, 1) both }
.rd-dot { animation: fade .3s ease-out .5s both }
@keyframes grow { from { transform: scale(.2); opacity: 0 } }
@keyframes fade { from { opacity: 0 } }
.rd-lab text { font-size: 12.5px; font-weight: 700; fill: var(--ink2) }
.rd-lab .rd-v { font-size: 13px; font-weight: 800; fill: var(--ink); font-variant-numeric: tabular-nums }
.rd-lab .rd-v.lo { fill: var(--bad) }
/* 고른 분야 부채꼴 · 누적 평균 채움: 너무 옅어서 잘 안 보였음 → 진하게 (다크는 배경이 어두워 조금 더) */
.rd-sel { fill: var(--pri); opacity: .16 }
.rd-shape.fl { fill-opacity: .26 }
:global([data-theme=dark] .rd-sel) { opacity: .3 }
:global([data-theme=dark] .rd-shape.fl) { fill-opacity: .38 }
.rd-band { fill: var(--pri); opacity: .22; transition: opacity .2s } .rd-band.on { opacity: .55 }
.rd-lab .rd-n { font-size: 9.5px; font-weight: 600; fill: var(--ink3) } .rd-lab .rd-n .w { fill: var(--bad) }
.rd-grid.on { stroke: var(--pri); stroke-width: 1.5 }
.rd-dot.on { stroke: var(--card); stroke-width: 2.5 }
.rd-hit { fill: transparent; cursor: pointer }
.rd-lab.pk { cursor: pointer }
.rd-lab.on text { fill: var(--pri) } .rd-lab.on .rd-v.lo { fill: var(--bad) }
</style>
