<!-- 누적 보고서 = 발표 준비 보고서 (대시보드에서). 팀 · 상사에게 "발표 준비가 어디까지 됐는지" 공유하는 문서. 연습 · 실전을 한 문서에.
     · 점수는 지표 4개(정확성 · 논리성 · 설득력 · 대응태도) 평균, 10점 만점
     · 준비 상태는 실전 기준(실전이 없으면 연습), 연습은 '얼마나 해 봤는지'로만
     회차 하나를 자세히 보는 건 회차 결과 화면의 '복기 보고서'. -->
<template>
  <div v-if="LIVE && loading" class="rp-empty">누적 보고서 데이터를 불러오는 중입니다.</div>
  <div v-else-if="LIVE && loadError" class="rp-empty">{{ loadError }} <a @click="reloadScores">다시 시도</a></div>
  <div v-else-if="p && (LIVE || tpl) && all.length" class="rp-wrap">
    <div class="rp-bar no-print">
      <button class="rp-btn" @click="router.back()">이전</button>
      <span class="rp-hint">발표 준비 상태 공유용 - 인쇄 창에서 '대상: PDF로 저장'</span>
      <button class="rp-btn pri" @click="print">PDF로 저장</button>
    </div>

    <article class="rp">
      <header class="rp-hd">
        <div>
          <p class="rp-kind">PTSD 누적 보고서 · 발표 준비 현황</p>
          <h1>{{ p.name }}</h1>
        </div>
        <table class="rp-meta">
          <tr><th>발표 예정일</th><td>{{ p.date ? fmtDate(p.date) : '미정' }} ({{ dd.label }})</td></tr>
          <tr><th>기간</th><td>{{ fmtMD(all[0].at) }} ~ {{ fmtMD(all.at(-1).at) }}</td></tr>
          <tr><th>작성일</th><td>{{ fmtDate(todayYmd()) }}</td></tr>
          <tr><th>연습자</th><td>{{ store.user?.name }}<template v-if="store.user?.dept"> ({{ store.user.dept }})</template></td></tr>
        </table>
      </header>

      <!-- 1. 준비 현황 -->
      <section>
        <h2><i>1</i>준비 현황</h2>
        <div class="rp-kpis">
          <div class="rp-kpi main">
            <span>평균 점수 · {{ base.label }} 최근</span>
            <b>{{ last.score }}<small>/10</small></b>
            <em v-if="base.list.length > 1" :class="cls(last.score - base.list[0].score)">첫 {{ base.label }} 대비 {{ signed(last.score - base.list[0].score) }}</em>
          </div>
          <div class="rp-kpi"><span>실전</span><b>{{ real.length }}<small>회</small></b><em>{{ real.length ? `최고 ${Math.max(...real.map((r) => r.score))}점` : '아직 없음' }}</em></div>
          <div class="rp-kpi"><span>연습</span><b>{{ prac.length }}<small>회</small></b><em>{{ fmtDur(prac.reduce((a, r) => a + r.dur, 0)) }}</em></div>
          <div class="rp-kpi" :class="{ lo: weakItems.length }"><span>보완 필요 항목</span><b>{{ weakItems.length }}<small>/{{ items.length }}</small></b><em>{{ weakItems.length ? `${LOW}점 미만 항목` : `모두 ${LOW}점 이상` }}</em></div>
        </div>
        <p class="rp-sum">{{ verdict }}</p>
      </section>

      <!-- 2. 점수 추이 -->
      <section>
        <h2><i>2</i>평균 점수 추이 <small>연습 · 실전 모든 회차 · 10점 만점</small></h2>
        <svg class="rp-chart" :viewBox="`0 0 ${CW} ${CH}`" role="img" aria-label="회차별 평균 점수 추이">
          <g v-for="v in TICKS" :key="v">
            <line :x1="CL" :x2="CW - 8" :y1="cy(v)" :y2="cy(v)" stroke="#e5e5ea" />
            <text :x="CL - 6" :y="cy(v) + 3" text-anchor="end">{{ v }}</text>
          </g>
          <polyline v-for="m in ['practice', 'real']" :key="m" :points="all.map((r, i) => [r, i]).filter(([r]) => r.mode === m).map(([r, i]) => `${cx(i)},${cy(r.score)}`).join(' ')" fill="none" :stroke="MC[m]" stroke-width="2" :stroke-dasharray="m === 'practice' ? '4 3' : ''" />
          <g v-for="(r, i) in all" :key="r.no">
            <circle :cx="cx(i)" :cy="cy(r.score)" :r="r.mode === 'real' ? 4 : 3" :fill="MC[r.mode]" />
            <text :x="cx(i)" :y="cy(r.score) - 8" text-anchor="middle" class="v">{{ r.score }}</text>
            <text :x="cx(i)" :y="CH - 4" text-anchor="middle">{{ MODES[r.mode].label }} {{ r.seq }}회</text>
          </g>
        </svg>
        <p class="rp-legend"><span><i :style="{ background: MC.real }" />실전</span><span><i class="dash" />연습</span></p>
      </section>

      <!-- 3. RFP 항목별 -->
      <section>
        <h2><i>3</i>RFP 평가 항목별 준비도 <small>{{ base.label }} 최근 회차 · 배점 순</small></h2>
        <table class="rp-t ctr">
          <thead><tr><th>평가 항목</th><th>배점</th><th>평균</th><th>가장 낮은 지표</th><th>{{ base.list.length > 1 ? `첫 ${base.label} 대비` : '' }}</th><th>판정</th></tr></thead>
          <tbody>
            <tr v-for="it in items" :key="it.name">
              <td class="b">{{ it.name }}</td><td class="n">{{ it.pts }}점</td>
              <template v-if="it.got != null">
                <td class="n b">{{ it.got }}</td>
                <td :class="{ lo: it.lowV < LOW }">{{ it.lowM }} {{ it.lowV }}</td>
                <td class="n"><span v-if="it.diff != null" :class="cls(it.diff)">{{ signed(it.diff) }}</span></td>
                <td><span class="rp-jd" :class="it.ok ? 'ok' : 'bad'">{{ it.ok ? '준비됨' : '보완 필요' }}</span></td>
              </template>
              <td v-else colspan="4" class="mut">최근 회차에 질문 없음</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 4. 반복 약점 · 5. 발표 전 할 일 -->
      <section class="rp-two">
        <div>
          <h2><i>4</i>여러 번 막힌 질문</h2>
          <table v-if="repeat.length" class="rp-t rp-rep">
            <thead><tr><th>질문 주제</th><th>낮았던 회차</th></tr></thead>
            <tbody><tr v-for="r in repeat" :key="r.title"><td><b>{{ r.title }}</b><br><small class="mut">{{ r.who }} · {{ r.low }} 낮음</small></td><td>{{ all.length }}회 중 <b>{{ r.cnt }}회</b></td></tr></tbody>
          </table>
          <p v-else class="mut">두 번 이상 낮게 나온 질문이 없습니다.</p>
        </div>
        <div>
          <h2><i>5</i>발표 전 할 일</h2>
          <ol class="rp-todo"><li v-for="t in todo" :key="t.h"><b>{{ t.h }}</b><small v-if="t.d">{{ t.d }}</small></li></ol>
        </div>
      </section>

      <footer class="rp-ft">PTSD · 제안 발표 질의응답 모의심사 - 점수는 지표 4개(정확성 · 논리성 · 설득력 · 대응태도) 평균, 10점 만점. 지표 점수는 심사위원 채점에서 최고 · 최저를 뺀 평균. 항목은 지표 평균 {{ LOW }}점 이상이면 '준비됨'.</footer>
    </article>
  </div>
  <div v-else class="rp-empty">완료된 회차가 없어 누적 보고서를 만들 수 없습니다. <a @click="router.back()">돌아가기</a></div>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, getProposal, dday, fmtDate, fmtMD, fmtDur, todayYmd } from '../lib/store'
import { LIVE } from '../lib/mode'
import { projects as projectApi } from '../lib/api'
import { createScoreLoader, getCachedScores, summarizeScores } from '../lib/dashboardData'
import { MODES } from '../lib/panel'
import { METRICS, TEMPLATES, judgeOf } from '../lib/templates'
import { LOW } from '../lib/scoring'
import { prepPlan } from '../lib/prep'

const route = useRoute()
const router = useRouter()
const MC = { real: '#5b2ee6', practice: '#9a98b3' }
const p = computed(() => getProposal(route.params.id))
watchEffect(() => { if (!p.value) router.replace('/') })
const tpl = computed(() => p.value?.template && TEMPLATES[p.value.template])
const dd = computed(() => dday(p.value.date))

const liveScores = ref([])
const loading = ref(false)
const loadError = ref('')
const scoreLoader = createScoreLoader((id) => projectApi.sessionScores(id))
async function reloadScores() {
  if (!LIVE || !p.value?.id) return
  const cached = getCachedScores(p.value.id)
  if (cached) {
    liveScores.value = cached
    loading.value = false
  } else {
    loading.value = true
  }
  loadError.value = ''
  try {
    const res = await scoreLoader.load(p.value.id)
    if (res.stale) return
    liveScores.value = res.rows || []
  } catch (e) {
    if (!cached) {
      loadError.value = e?.message || '누적 보고서 점수를 불러오지 못했습니다.'
      liveScores.value = []
    }
  } finally {
    loading.value = false
  }
}
watch(() => p.value?.id, (id) => {
  if (!LIVE) return
  liveScores.value = id ? (getCachedScores(id) || []) : []
  if (id) reloadScores()
}, { immediate: true })
onBeforeUnmount(() => scoreLoader.cancel())

// 준비 현황 · 항목별 준비도 · 여러 번 막힌 질문 · 발표 전 할 일은 대시보드와 같은 계산(lib/prep.js)
const plan = computed(() => {
  if (!p.value) return null
  if (!LIVE) return prepPlan(p.value)
  const s = summarizeScores(liveScores.value)
  const mapRow = (r) => ({ ...r, no: r.sessionId, seq: r.roundNumber, score: r.average ?? 0 })
  const allRows = s.all.list.map(mapRow)
  const realRows = s.real.list.map(mapRow)
  const pracRows = s.practice.list.map(mapRow)
  const baseList = realRows.length ? realRows : pracRows
  const baseLabel = realRows.length ? '실전' : '연습'
  return {
    all: allRows,
    real: realRows,
    prac: pracRows,
    base: { label: baseLabel, list: baseList },
    last: baseList.at(-1) || allRows.at(-1) || { score: 0 },
    items: [],
    weakItems: [],
    repeat: [],
    todo: [{ h: '상세 약점·반복 질문 집계는 서버 누적 분석 API 연동 후 자동 표시됩니다.', d: '' }],
  }
})
const all = computed(() => plan.value?.all || [])
const real = computed(() => plan.value.real)
const prac = computed(() => plan.value.prac)
const base = computed(() => plan.value.base)
const last = computed(() => plan.value.last)

const round1 = (x) => Math.round(x * 10) / 10
const avgOf = (xs) => round1(xs.reduce((a, b) => a + b, 0) / xs.length)
const signed = (x) => (round1(x) === 0 ? '±0' : (x > 0 ? '+' : '') + round1(x))
const cls = (d) => (d > 0 ? 'up' : d < 0 ? 'dn' : '')

const items = computed(() => plan.value.items)
const weakItems = computed(() => plan.value.weakItems)

const verdict = computed(() => {
  const s = last.value.score
  const f = base.value.list[0].score
  const head = `최근 ${base.value.label} 평균 ${s}점(10점 만점)입니다.` + (base.value.list.length > 1 ? ` 첫 ${base.value.label}보다 ${signed(s - f)}점.` : '')
  const w = [...weakItems.value].sort((a, b) => b.pts - a.pts)[0]
  return head + (w ? ` 배점이 가장 큰 보완 항목은 '${w.name}'(${w.pts}점, ${w.lowM} ${w.lowV})입니다.` : ' 모든 항목이 기준 이상입니다.') + (!real.value.length ? ' 아직 실전 모드 기록이 없습니다.' : '')
})

const repeat = computed(() => plan.value.repeat)
const todo = computed(() => plan.value.todo)

// 추이 그래프
const CW = 640, CH = 200, CL = 30, CT = 16, CB = 20
const lo = computed(() => Math.max(0, Math.floor(Math.min(...all.value.map((r) => r.score)) - 1)))
const TICKS = computed(() => Array.from({ length: 10 - lo.value + 1 }, (_, i) => lo.value + i))
const cx = (i) => (all.value.length === 1 ? (CL + CW) / 2 : CL + 16 + (i * (CW - CL - 40)) / (all.value.length - 1))
const cy = (v) => CT + ((10 - v) / (10 - lo.value)) * (CH - CT - CB)

const print = () => window.print()
</script>

<style scoped>
.rp-wrap { min-height: 100vh; background: #e9e8ef; padding: 0 0 40px }
.rp-bar { position: sticky; top: 0; z-index: 2; display: flex; align-items: center; gap: 12px; padding: 10px 20px; background: #1c1a33; color: #fff }
.rp-hint { margin-left: auto; font-size: 12px; color: #c3c1dc }
.rp-btn { height: 34px; padding: 0 14px; border-radius: 8px; border: 1px solid rgba(255, 255, 255, .3); background: transparent; color: #fff; font: 600 13px Pretendard, sans-serif; cursor: pointer }
.rp-btn.pri { background: #5b2ee6; border-color: #5b2ee6 }
.rp { width: 210mm; min-height: 297mm; margin: 24px auto 0; background: #fff; color: #1c1a33; padding: 16mm 15mm; font-family: Pretendard, sans-serif; font-size: 11.5px; line-height: 1.55; word-break: keep-all; text-wrap: pretty; box-shadow: 0 10px 30px -12px rgba(20, 10, 60, .35) }
.rp-hd { display: flex; justify-content: space-between; align-items: flex-end; gap: 16px; padding-bottom: 10px; border-bottom: 2px solid #1c1a33; margin-bottom: 14px }
.rp-kind { font-size: 11px; font-weight: 700; color: #5b2ee6; letter-spacing: .04em; margin: 0 0 4px }
.rp-hd h1 { font-size: 22px; font-weight: 800; margin: 0; letter-spacing: -.01em }
.rp-meta { border-collapse: collapse; font-size: 10.5px }
.rp-meta th { text-align: left; color: #7a7894; font-weight: 600; padding: 1px 10px 1px 0; white-space: nowrap }
.rp-meta td { padding: 1px 0; white-space: nowrap }
section { margin-top: 16px; break-inside: avoid }
h2 { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 800; margin: 0 0 8px }
h2 i { font-style: normal; width: 20px; height: 20px; border-radius: 50%; background: #5b2ee6; color: #fff; font-size: 11px; display: inline-flex; align-items: center; justify-content: center }
h2 small { font-size: 11px; font-weight: 500; color: #7a7894 }
.rp-kpis { display: grid; grid-template-columns: 1.4fr 1fr 1fr 1fr; gap: 8px }
.rp-kpi { border: 1px solid #e6e4ef; border-radius: 8px; padding: 8px 12px }
.rp-kpi span { display: block; font-size: 11px; color: #7a7894; font-weight: 600 }
.rp-kpi b { font-size: 24px; font-weight: 800 }
.rp-kpi b small { font-size: 12px; color: #a9a7bf; margin-left: 2px }
.rp-kpi em { display: block; font-style: normal; font-size: 10.5px; color: #7a7894 }
.rp-kpi.main { background: #1c1a33; border-color: #1c1a33; color: #fff }
.rp-kpi.main span { color: #c3c1dc }
.rp-kpi.main b { font-size: 30px }
.rp-kpi.main em { color: #c3c1dc }
.rp-kpi.main .up { color: #6fe0a1 !important } .rp-kpi.main .dn { color: #ff8da1 !important }
.rp-kpi.lo { border-color: #f5c2cc; background: #fdecef } .rp-kpi.lo b { color: #d92d4b }
.up { color: #16924f !important } .dn { color: #d92d4b !important }
.rp-sum { margin: 8px 0 0; padding: 8px 12px; background: #f7f6fb; border-radius: 6px }
.rp-two { display: grid; grid-template-columns: 1.15fr 1fr; gap: 14px; align-items: start }
.rp-t { width: 100%; border-collapse: collapse; font-size: 10.5px }
.rp-t th { background: #f4f3f9; color: #4a4866; font-weight: 700; padding: 5px 6px; border-top: 1px solid #d6d3e4; border-bottom: 1px solid #d6d3e4; text-align: left; white-space: nowrap }
.rp-t td { padding: 5px 6px; border-bottom: 1px solid #ecebf3; vertical-align: top }
.rp-t.ctr th, .rp-t.ctr td, .rp-t.ctr .n { text-align: center }
.rp-t .n { text-align: right; font-variant-numeric: tabular-nums }
.rp-t .b { font-weight: 700 }
.rp-rep th:last-child, .rp-rep td:last-child { width: 90px; text-align: center; white-space: nowrap }
.rp-rep td { vertical-align: middle }
.rp-t .lo { color: #d92d4b; font-weight: 700 }
.rp-jd { font-size: 10px; font-weight: 700; padding: 1px 8px; border-radius: 10px }
.rp-jd.ok { background: #eaf7ef; color: #16924f }
.rp-jd.bad { background: #fdecef; color: #d92d4b }
.mut { color: #a9a7bf }
.rp-chart { width: 100%; height: auto; font-size: 9px; fill: #7a7894 }
.rp-chart .v { font-size: 9px; font-weight: 700; fill: #1c1a33 }
.rp-legend { display: flex; flex-wrap: wrap; gap: 14px; margin: 4px 0 0; font-size: 10.5px; color: #4a4866 }
.rp-legend i { display: inline-block; width: 14px; height: 3px; border-radius: 2px; margin-right: 4px; vertical-align: middle }
.rp-legend i.dash { background: repeating-linear-gradient(90deg, #9a98b3 0 4px, transparent 4px 7px) }
.rp-legend i.goal { background: repeating-linear-gradient(90deg, #16924f 0 3px, transparent 3px 5px) }
.rp-todo { margin: 0; padding-left: 18px }
.rp-todo li { margin-bottom: 7px }
.rp-todo li b { display: block; font-weight: 700 }
.rp-todo li small { display: block; color: #7a7894; font-size: 10.5px }
.rp-ft { margin-top: 18px; padding-top: 8px; border-top: 1px solid #e6e4ef; font-size: 9.5px; color: #a9a7bf }
.rp-empty { padding: 60px; text-align: center; color: var(--ink3) }
.rp-empty a { color: var(--pri); cursor: pointer }
@media print {
  /* 종이 여백 0(주소 · 날짜 줄이 안 찍히게) + 보고서 안 여백을 쪽마다 다시 넣음 */
  @page { size: A4; margin: 0 }
  .no-print { display: none !important }
  .rp-wrap { background: #fff; padding: 0; min-height: 0 }
  .rp { width: auto; min-height: 0; margin: 0; padding: 14mm 15mm; box-shadow: none; box-decoration-break: clone; -webkit-box-decoration-break: clone }
  .rp, .rp * { -webkit-print-color-adjust: exact; print-color-adjust: exact }
  section { break-inside: auto }
  h2 { break-after: avoid }
  tr, li { break-inside: avoid }
  thead { display: table-header-group }
}
</style>
