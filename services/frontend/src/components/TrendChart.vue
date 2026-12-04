<!-- 회차별 지표 추이 (Astryx dashboard 템플릿의 'Active users' 그래프 참고)
     - 처음 그릴 때와 데이터가 바뀔 때 선이 왼쪽에서 오른쪽으로 그려짐
     - 마우스를 올리면 세로선 + 그 회차의 지표 · 분야 · 질문 강도
     - 선이 겹쳐도 보이게: 같은 회차에서 점수가 같은 선은 위아래로 조금씩 비켜 그림(값은 그대로) -->
<template>
  <div class="tc">
    <div class="tc-y"><span v-for="v in TICKS" :key="v" :style="{ top: (Y(v) / H) * 100 + '%' }">{{ v }}</span></div>
    <div ref="wrap" class="tc-area" @mousemove="move" @mouseleave="hover = -1">
      <svg :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="none" class="tc-svg">
        <defs>
          <linearGradient v-for="(s, si) in series" :id="gid + si" :key="'g' + s.label" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0" :stop-color="s.fill || s.color" :stop-opacity="series.length > 1 ? .16 : .26" />
            <stop offset="1" :stop-color="s.fill || s.color" stop-opacity="0" />
          </linearGradient>
          <linearGradient :id="gid + 'x'" gradientUnits="userSpaceOnUse" x1="0" x2="0" :y1="T" :y2="H - B"><!-- 폭 0인 세로선은 기본(objectBoundingBox) 그라데이션이 칠해지지 않음 -->
            <stop offset="0" stop-color="var(--pri)" stop-opacity=".05" />
            <stop offset=".5" stop-color="var(--pri)" stop-opacity=".55" />
            <stop offset="1" stop-color="var(--pri)" stop-opacity=".05" />
          </linearGradient>
        </defs>
        <line v-for="v in TICKS" :key="v" :x1="L" :x2="W - R" :y1="Y(v)" :y2="Y(v)" class="tc-grid" />
        <rect v-if="hover >= 0" :x="X(hover) - band / 2" :width="band" :y="T" :height="H - B - T" class="tc-band" />
        <line v-if="hover >= 0" :x1="X(hover)" :x2="X(hover)" :y1="T" :y2="H - B" :stroke="`url(#${gid}x)`" class="tc-cross" />
        <line v-if="fitLine" :x1="fitLine[0]" :y1="fitLine[1]" :x2="fitLine[2]" :y2="fitLine[3]" :stroke="series[0].color" class="tc-fit" />
        <g :key="drawKey">
          <!-- 선 아래를 위에서 아래로 옅어지는 색으로 채움 -->
          <path v-for="(s, si) in series" :key="'a' + s.label" :d="area(si)" :fill="`url(#${gid}${si})`" class="tc-fill" :style="{ animationDelay: 500 + si * 90 + 'ms' }" />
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
              :style="{ left: (X(i) / W) * 100 + '%', top: (py(si, i) / H) * 100 + '%', '--c': s.color, animationDelay: 600 + si * 90 + 'ms' }" />
          </template>
        </template>
      </div>
      <!-- 마지막 회차 점수: 마우스를 올리지 않아도 지금 점수가 보이게 (선이 하나일 때만, 그 회차에 마우스를 올리면 말풍선이 대신 보여 줌) -->
      <div v-if="lastPt" :key="'lv' + drawKey" class="tc-lv" :class="{ down: lastPt.v > 9, hide: hover === lastPt.i }"
        :style="{ left: (X(lastPt.i) / W) * 100 + '%', top: (py(0, lastPt.i) / H) * 100 + '%', '--c': series[0].fill || series[0].color }">{{ f1(lastPt.v) }}</div>
      <div class="tc-x" :style="{ top: ((H - B + 8) / H) * 100 + '%' }">
        <span v-for="(x, i) in xs" :key="i" :class="{ on: hover === i, skip: !showX(i) }" :style="{ left: (X(i) / W) * 100 + '%' }">{{ x.label }}<em v-if="x.tag" :class="x.tagKey">{{ x.tag }}</em></span>
      </div>
      <div v-if="hover >= 0" class="tc-tip" :style="tipStyle">
        <b>{{ xs[hover].full }}</b>
        <small v-if="xs[hover].sub">{{ xs[hover].sub }}</small>
        <div v-for="s in series" :key="s.label" class="tc-row"><i :style="{ background: s.color }" />{{ s.label }}<em v-if="delta(s.values, hover)" class="tc-d" :class="delta(s.values, hover).k">{{ delta(s.values, hover).t }}</em><b :class="{ na: s.values[hover] == null }">{{ f1(s.values[hover]) }}</b></div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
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
const gid = `tcg${Math.random().toString(36).slice(2, 8)}-` // 그래프마다 다른 그라데이션 id
// 마우스를 올린 회차에 까는 옅은 띠 폭 (회차 간격의 절반, 최대 60)
const band = computed(() => (n.value > 1 ? Math.min(60, (W - L - R - 28) / (n.value - 1) / 2) : 60))
// 선 아래 채우기: 값이 있는 점을 모두 이어(빈 값은 건너뜀) 바닥까지 닫은 모양
function area(si) {
  const pts = props.series[si].values.map((v, i) => (v == null ? null : [X(i), py(si, i)])).filter(Boolean)
  if (!pts.length) return ''
  const base = H - B
  if (pts.length === 1 && n.value > 1) return '' // 여러 회차 중 점이 하나뿐이면 선이 없으니 채우기도 없음
  if (pts.length === 1) { const [x, y] = pts[0]; return `M${x - 20},${base} L${x - 20},${y} L${x + 20},${y} L${x + 20},${base} Z` }
  // 끊긴 구간 사이는 직선(점선 구간과 같은 자리), 구간 안은 선과 같은 곡선
  let d = ''
  segs(si).forEach((g, k) => { const c = curve(g); d += k ? ' L' + c.slice(1) : c })
  return `M${pts[0][0]},${base} L` + d.slice(1) + ` L${pts.at(-1)[0]},${base} Z`
}
// 마지막 회차(값이 있는 마지막 점)
const lastPt = computed(() => {
  if (props.series.length !== 1) return null
  const vs = props.series[0].values
  for (let i = vs.length - 1; i >= 0; i--) if (vs[i] != null) return { i, v: vs[i] }
  return null
})
// 바로 앞(값이 있는) 회차와의 차이: ▲ 오름 · ▼ 내림 · 0.0 그대로. 앞 회차가 없으면 표시 안 함
function delta(vs, i) {
  if (vs[i] == null) return null
  let j = i - 1
  while (j >= 0 && vs[j] == null) j--
  if (j < 0) return null
  const d = (Math.round(vs[i] * 10) - Math.round(vs[j] * 10)) / 10 // 화면에 보이는 값(소수 첫째 자리)끼리 비교
  return d > 0 ? { k: 'up', t: `▲${d.toFixed(1)}` } : d < 0 ? { k: 'dn', t: `▼${(-d).toFixed(1)}` } : { k: 'eq', t: '0.0' }
}
const py = (si, i) => Y(props.series[si].values[i]) + offs.value[si][i]
// 점들을 부드러운 곡선으로 이음 (monotone 곡선: 점과 점 사이에서 점수보다 위아래로 튀지 않음)
function curve(pts) {
  const m = pts.length
  if (m < 3) return pts.map(([x, y], k) => `${k ? 'L' : 'M'}${x},${y}`).join(' ')
  const dx = [], sl = []
  for (let k = 0; k < m - 1; k++) { dx.push(pts[k + 1][0] - pts[k][0]); sl.push((pts[k + 1][1] - pts[k][1]) / dx[k]) }
  const t = pts.map((_, k) => {
    if (k === 0) return sl[0]
    if (k === m - 1) return sl[m - 2]
    return sl[k - 1] * sl[k] <= 0 ? 0 : (3 * (dx[k - 1] + dx[k])) / ((2 * dx[k] + dx[k - 1]) / sl[k - 1] + (dx[k] + 2 * dx[k - 1]) / sl[k])
  })
  let d = `M${pts[0][0]},${pts[0][1]}`
  for (let k = 0; k < m - 1; k++) {
    const h = dx[k] / 3
    d += ` C${pts[k][0] + h},${pts[k][1] + t[k] * h} ${pts[k + 1][0] - h},${pts[k + 1][1] - t[k + 1] * h} ${pts[k + 1][0]},${pts[k + 1][1]}`
  }
  return d
}
// 빈 값(정확성 해당 없음)은 선을 끊음 (끊긴 구간마다 따로 곡선)
function segs(si) {
  const out = [[]]
  props.series[si].values.forEach((v, i) => { if (v == null) { if (out.at(-1).length) out.push([]) } else out.at(-1).push([X(i), py(si, i)]) })
  return out.filter((g) => g.length)
}
function path(si) {
  const vs = props.series[si].values
  if (vs.length === 1) return vs[0] == null ? '' : `M${X(0) - 20},${py(si, 0)} L${X(0) + 20},${py(si, 0)}`
  return segs(si).map((g) => (g.length === 1 ? `M${g[0][0]},${g[0][1]}` : curve(g))).join(' ')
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
// 데이터가 바뀌면 마우스 위치 초기화 (회차 수가 줄면 없는 회차를 읽지 않게)
watch(() => [props.drawKey, n.value], () => (hover.value = -1))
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
.tc-grid { stroke: var(--line2); stroke-width: 1; vector-effect: non-scaling-stroke }
.tc-fill { opacity: 0; animation: fillIn .6s ease forwards } @keyframes fillIn { to { opacity: 1 } }
.tc-band { fill: var(--pri); opacity: .06 }
.tc-fit { stroke-width: 1.6; stroke-dasharray: 6 5; opacity: .45; vector-effect: non-scaling-stroke }
.tc-cross { stroke-width: 1.5; stroke-dasharray: 4 4; vector-effect: non-scaling-stroke }
.tc-line { stroke-dasharray: 1; stroke-dashoffset: 1; animation: draw 1.1s cubic-bezier(.5, 0, .2, 1) forwards }
@keyframes draw { to { stroke-dashoffset: 0 } }
.tc-y { position: absolute; left: 0; top: 0; width: 20px; height: var(--tc-h, 310px) }
.tc-y span { position: absolute; right: 0; transform: translateY(-50%); font-size: 11.5px; font-weight: 700; color: var(--ink3); font-variant-numeric: tabular-nums }
.tc-dot { position: absolute; width: 10px; height: 10px; box-sizing: border-box; border-radius: 50%; translate: -50% -50%; background: var(--card); border: 2.5px solid var(--c); box-shadow: 0 1px 4px -1px color-mix(in srgb, var(--c) 60%, transparent); opacity: 0; animation: pop .3s ease-out forwards; pointer-events: none; transition: width .15s, height .15s, box-shadow .15s, background .15s }
.tc-dot.last { width: 12px; height: 12px; background: var(--c); box-shadow: 0 0 0 3px var(--card), 0 0 0 5px color-mix(in srgb, var(--c) 28%, transparent) }
.tc-dot.on { width: 14px; height: 14px; background: var(--c); box-shadow: 0 0 0 3px var(--card), 0 0 0 7px color-mix(in srgb, var(--c) 22%, transparent) }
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
.tc-lv { position: absolute; translate: -50% calc(-100% - 12px); padding: 3px 8px; border-radius: 7px; background: var(--c); color: var(--card); font-size: 12px; font-weight: 800; font-variant-numeric: tabular-nums; line-height: 1.3; pointer-events: none; box-shadow: 0 4px 12px -4px color-mix(in srgb, var(--c) 70%, transparent); opacity: 0; animation: fillIn .3s ease 1s forwards }
.tc-lv::after { content: ''; position: absolute; left: 50%; bottom: -4px; translate: -50% 0; border: 4px solid transparent; border-bottom: 0; border-top-color: var(--c) }
.tc-lv.hide { visibility: hidden }
.tc-lv.down { translate: -50% 12px } .tc-lv.down::after { bottom: auto; top: -4px; border: 4px solid transparent; border-top: 0; border-bottom-color: var(--c) }
.tc-d { margin-left: auto; font-style: normal; font-size: 11px; font-weight: 700; font-variant-numeric: tabular-nums }
.tc-d.up { color: var(--ok) } .tc-d.dn { color: var(--bad) } .tc-d.eq { color: var(--ink4) }
.tc-d + b { margin-left: 8px }
.tc-gap { animation: fadeGap .4s ease 1s backwards } @keyframes fadeGap { from { opacity: 0 } }
</style>
