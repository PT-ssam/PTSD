<!-- 회차별 지표 추이 (Astryx dashboard 템플릿의 'Active users' 그래프 참고)
     - 처음 그릴 때와 데이터가 바뀔 때 선이 왼쪽에서 오른쪽으로 그려짐
     - 마우스를 올리면 세로선 + 그 회차의 지표 · 분야 · 질문 강도
     - 선이 겹쳐도 보이게: 같은 회차에서 점수가 같은 선은 위아래로 조금씩 비켜 그림(값은 그대로) -->
<template>
  <div class="tc">
    <div class="tc-y"><span v-for="v in TICKS" :key="v" :style="{ top: (Y(v) / H) * 100 + '%' }">{{ v }}</span></div>
    <div ref="wrap" class="tc-area" @mousemove="move" @mouseleave="hover = -1">
      <svg :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="none" class="tc-svg">
        <line v-for="v in TICKS" :key="v" :x1="L" :x2="W - R" :y1="Y(v)" :y2="Y(v)" class="tc-grid" />
        <line v-if="hover >= 0" :x1="X(hover)" :x2="X(hover)" :y1="T" :y2="H - B" class="tc-cross" />
        <line v-if="fitLine" :x1="fitLine[0]" :y1="fitLine[1]" :x2="fitLine[2]" :y2="fitLine[3]" :stroke="series[0].color" class="tc-fit" />
        <g :key="drawKey">
          <!-- 빈 값(예: 정확성 해당 없음) 회차를 건너뛰어 앞뒤 점을 점선으로 이음 -->
          <path v-for="(s, si) in series" :key="'gap' + s.label" :d="gapPath(si)" fill="none" :stroke="s.color" stroke-width="1.6" stroke-dasharray="5 5" opacity=".55" class="tc-gap" />
          <path v-for="(s, si) in series" :key="s.label" :d="path(si)" fill="none" :stroke="s.color" stroke-width="2.2"
            stroke-linejoin="round" stroke-linecap="round" pathLength="1" class="tc-line" :style="{ animationDelay: si * 90 + 'ms' }" />
        </g>
      </svg>
      <!-- 점과 글자는 늘어나지 않게 HTML로 얹음 -->
      <div :key="'dots' + drawKey">
        <template v-for="(s, si) in series" :key="'d' + s.label">
          <template v-for="(v, i) in s.values" :key="i">
            <i v-if="v != null" class="tc-dot" :class="{ on: hover === i, last: i === n - 1 }"
              :style="{ left: (X(i) / W) * 100 + '%', top: (py(si, i) / H) * 100 + '%', background: s.color, animationDelay: 600 + si * 90 + 'ms' }" />
          </template>
        </template>
      </div>
      <div class="tc-x" :style="{ top: ((H - B + 8) / H) * 100 + '%' }">
        <span v-for="(x, i) in xs" :key="i" :class="{ on: hover === i, skip: !showX(i) }" :style="{ left: (X(i) / W) * 100 + '%' }">{{ x.label }}<em v-if="x.tag" :class="x.tagKey">{{ x.tag }}</em></span>
      </div>
      <div v-if="hover >= 0" class="tc-tip" :style="tipStyle">
        <b>{{ xs[hover].full }}</b>
        <small v-if="xs[hover].sub">{{ xs[hover].sub }}</small>
        <div v-for="s in series" :key="s.label" class="tc-row"><i :style="{ background: s.color }" />{{ s.label }}<b :class="{ na: s.values[hover] == null }">{{ f1(s.values[hover]) }}</b></div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { f1 } from '../lib/scoring'

// maxLabels: 아래 회차 글자를 모두 보여 줄 최대 회차 수(넘으면 건너뛰며)
// fit: 첫 선의 추세선(선형 회귀, 점선)을 함께 그림
const props = defineProps({ series: Array, xs: Array, drawKey: { type: [String, Number], default: '' }, maxLabels: { type: Number, default: 15 }, fit: Boolean })
const W = 1000, H = 310, L = 34, R = 18, T = 10, B = 40
const TICKS = [10, 9, 8, 7, 6, 5, 4, 3, 2, 1] // 세로축: 1~10 한 칸씩 (세로 공간을 촘촘히 씀)
const GAP = 0 // 겹친 선끼리 벌리는 간격(px). 0 = 벌리지 않음(같은 점수가 다른 점수처럼 보이지 않게)
const n = computed(() => props.xs.length)
const X = (i) => (n.value === 1 ? (L + W - R) / 2 : L + 14 + (i * (W - L - R - 28)) / (n.value - 1))
const Y = (v) => T + ((10 - v) / 9) * (H - T - B)

// 같은 회차에서 같은 점수인 선들: 위아래로 GAP씩 벌린 위치
const offs = computed(() => {
  const o = props.series.map(() => Array(n.value).fill(0))
  for (let i = 0; i < n.value; i++) {
    const groups = new Map()
    props.series.forEach((s, si) => {
      const v = s.values[i]
      if (v == null) return
      const k = Math.round(v * 10)
      if (!groups.has(k)) groups.set(k, [])
      groups.get(k).push(si)
    })
    for (const g of groups.values()) if (g.length > 1) g.forEach((si, k) => (o[si][i] = (k - (g.length - 1) / 2) * GAP))
  }
  return o
})
// 추세선: 빈 값을 뺀 (회차 순서, 점수)로 최소제곱 직선. 점이 2개 미만이면 없음
const fitLine = computed(() => {
  if (!props.fit || !props.series[0]) return null
  const pts = props.series[0].values.map((v, i) => [i, v]).filter(([, v]) => v != null)
  if (pts.length < 2) return null
  const m = pts.length, sx = pts.reduce((a, [x]) => a + x, 0), sy = pts.reduce((a, [, y]) => a + y, 0)
  const sxx = pts.reduce((a, [x]) => a + x * x, 0), sxy = pts.reduce((a, [x, y]) => a + x * y, 0)
  const k = (m * sxy - sx * sy) / (m * sxx - sx * sx || 1), c = (sy - k * sx) / m
  const clamp = (v) => Math.max(1, Math.min(10, v))
  const a = pts[0][0], b = pts.at(-1)[0]
  return [X(a), Y(clamp(k * a + c)), X(b), Y(clamp(k * b + c))]
})
const py = (si, i) => Y(props.series[si].values[i]) + offs.value[si][i]
// 빈 값(정확성 해당 없음)은 선을 끊음
function path(si) {
  const vs = props.series[si].values
  if (vs.length === 1) return vs[0] == null ? '' : `M${X(0) - 20},${py(si, 0)} L${X(0) + 20},${py(si, 0)}`
  let d = '', pen = false
  vs.forEach((v, i) => {
    if (v == null) { pen = false; return }
    d += `${pen ? 'L' : 'M'}${X(i)},${py(si, i)} `
    pen = true
  })
  return d
}
// 빈 값 구간: 바로 앞 점 → 다음 점을 잇는 점선 (빈 값이 처음 · 끝이면 잇지 않음)
function gapPath(si) {
  const vs = props.series[si].values
  let d = '', last = -1
  vs.forEach((v, i) => {
    if (v == null) return
    if (last >= 0 && i - last > 1) d += `M${X(last)},${py(si, last)} L${X(i)},${py(si, i)} `
    last = i
  })
  return d
}
// 회차가 maxLabels보다 많으면 아래 글자는 건너뛰며(처음 · 끝 · 마우스 올린 회차는 항상)
const showX = (i) => { if (n.value <= props.maxLabels) return true; const step = Math.ceil(n.value / props.maxLabels); return i === 0 || i === n.value - 1 || hover.value === i || (i % step === 0 && n.value - 1 - i >= step / 2) }

const wrap = ref(null)
const hover = ref(-1)
function move(e) {
  const r = wrap.value.getBoundingClientRect()
  const x = ((e.clientX - r.left) / r.width) * W
  let best = 0
  for (let i = 1; i < n.value; i++) if (Math.abs(X(i) - x) < Math.abs(X(best) - x)) best = i
  hover.value = best
}
const tipStyle = computed(() => {
  const pct = (X(hover.value) / W) * 100
  return pct > 70 ? { right: `calc(${100 - pct}% + 14px)` } : { left: `calc(${pct}% + 14px)` }
})
</script>

<style scoped>
.tc { position: relative; height: calc(var(--tc-h, 310px) + 10px); user-select: none } /* 높이는 부모가 --tc-h 로 정함 (그래프 · 점 · 글자는 비율로 따라감) */
.tc-area { position: absolute; left: 26px; right: 0; top: 0; height: var(--tc-h, 310px); cursor: crosshair }
.tc-svg { position: absolute; inset: 0; width: 100%; height: 100%; overflow: visible }
.tc-grid { stroke: var(--line); stroke-width: 1; vector-effect: non-scaling-stroke }
.tc-fit { stroke-width: 1.6; stroke-dasharray: 6 5; opacity: .45; vector-effect: non-scaling-stroke }
.tc-cross { stroke: var(--line2); stroke-width: 1; vector-effect: non-scaling-stroke }
.tc-line { stroke-dasharray: 1; stroke-dashoffset: 1; animation: draw 1.1s cubic-bezier(.5, 0, .2, 1) forwards }
@keyframes draw { to { stroke-dashoffset: 0 } }
.tc-y { position: absolute; left: 0; top: 0; width: 20px; height: var(--tc-h, 310px) }
.tc-y span { position: absolute; right: 0; transform: translateY(-50%); font-size: 11px; color: var(--ink4); font-variant-numeric: tabular-nums }
.tc-dot { position: absolute; width: 7px; height: 7px; border-radius: 50%; translate: -50% -50%; box-shadow: 0 0 0 2px var(--card); opacity: 0; animation: pop .3s ease-out forwards; pointer-events: none; transition: width .12s, height .12s }
.tc-dot.last { width: 9px; height: 9px }
.tc-dot.on { width: 11px; height: 11px }
@keyframes pop { from { opacity: 0; scale: .4 } to { opacity: 1; scale: 1 } }
.tc-x { position: absolute; left: 0; right: 0; height: 36px }
.tc-x span { position: absolute; transform: translateX(-50%); display: flex; flex-direction: column; align-items: center; gap: 3px; font-size: 12px; color: var(--ink3); white-space: nowrap }
.tc-x span.skip { visibility: hidden }
.tc-x span.on { color: var(--ink); font-weight: 700 }
.tc-x em { font-style: normal; font-size: 10px; font-weight: 700; padding: 0 5px; border-radius: 4px; background: var(--seg); color: var(--ink3) }
.tc-x em.low { background: var(--okBg); color: var(--ok) } .tc-x em.high { background: var(--badBg); color: var(--bad) }
.tc-tip { position: absolute; top: 4px; min-width: 200px; background: var(--card); border: 1px solid var(--line2); border-radius: 10px; padding: 10px 12px; box-shadow: 0 12px 30px -12px rgba(20, 10, 60, .35); font-size: 12px; z-index: 3; pointer-events: none }
.tc-tip > b { display: block; font-size: 13px; color: var(--ink) }
.tc-tip > small { display: block; color: var(--ink3); margin: 1px 0 6px }
.tc-row { display: flex; align-items: center; gap: 6px; color: var(--ink2); padding: 2px 0 }
.tc-row i { width: 8px; height: 8px; border-radius: 2px }
.tc-row b { margin-left: auto; color: var(--ink); font-variant-numeric: tabular-nums }
.tc-row b.na { color: var(--ink4); font-weight: 600; font-size: 11.5px }
.tc-gap { animation: fadeGap .4s ease 1s backwards } @keyframes fadeGap { from { opacity: 0 } }
</style>
