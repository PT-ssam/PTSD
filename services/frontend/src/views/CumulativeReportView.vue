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

    <!-- 인쇄(PDF)는 늘 한 장: 내용이 A4 한 쪽보다 길면 인쇄할 때만 그만큼 줄여서 맞춤 (--fit) -->
    <article ref="rpEl" class="rp">
      <header class="rp-hd">
        <div>
          <p class="rp-kind">PTSD 누적 보고서 · 발표 준비 현황</p>
          <h1>{{ p.name }}</h1>
        </div>
        <table class="rp-meta">
          <tr><th>발표 예정일</th><td>{{ p.date ? `${fmtDate(p.date)} (${dd.label})` : '미정' }}</td></tr>
          <tr><th>기간</th><td>{{ mdOr(all[0].at) }} ~ {{ mdOr(all.at(-1).at) }}</td></tr>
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
            <b>{{ f1(last.score) }}<small>/10</small></b>
            <em v-if="base.list.length > 1" :class="cls(last.score - base.list[0].score)">첫 {{ base.label }} 대비 {{ signed(last.score - base.list[0].score) }}</em>
          </div>
          <div class="rp-kpi"><span>실전</span><b>{{ real.length }}<small>회</small></b><em>{{ real.length ? (real.some((r) => r.score != null) ? `최고 ${f1(Math.max(...real.filter((r) => r.score != null).map((r) => r.score)))}점` : '채점 전') : '아직 없음' }}</em></div>
          <div class="rp-kpi"><span>연습</span><b>{{ prac.length }}<small>회</small></b><em>{{ total(prac.reduce((a, r) => a + r.dur, 0)) }}</em></div>
          <div class="rp-kpi" :class="{ lo: weakItems.length }"><span>보완 필요 {{ unit }}</span><template v-if="items.length"><b>{{ weakItems.length }}<small>/{{ items.length }}</small></b><em>{{ weakItems.length ? `${LOW}점 미만 ${unit}` : `모두 ${LOW}점 이상` }}</em></template><template v-else><b>-</b><em>{{ unit }} 집계 전</em></template></div>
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
          <polyline v-for="m in ['practice', 'real']" :key="m" :points="all.map((r, i) => [r, i]).filter(([r]) => r.mode === m && r.score != null).map(([r, i]) => `${cx(i)},${cy(r.score)}`).join(' ')" fill="none" :stroke="MC[m]" stroke-width="2" :stroke-dasharray="m === 'practice' ? '4 3' : ''" />
          <g v-for="(r, i) in all" :key="r.no">
            <circle v-if="r.score != null" :cx="cx(i)" :cy="cy(r.score)" :r="r.mode === 'real' ? 4 : 3" :fill="MC[r.mode]" />
            <!-- 회차가 많으면 글자가 겹치지 않게: 점수는 실전 · 마지막 회차만, 아래 이름은 몇 칸마다 -->
            <text v-if="r.score != null && showVal(r, i)" :x="cx(i)" :y="cy(r.score) - 8" text-anchor="middle" class="v">{{ f1(r.score) }}</text>
            <text v-if="showX(i)" :x="cx(i)" :y="CH - 4" text-anchor="middle">{{ MODES[r.mode].label }} {{ r.seq }}회</text>
          </g>
        </svg>
        <p class="rp-legend"><span><i :style="{ background: MC.real }" />실전</span><span><i class="dash" />연습</span></p>
      </section>

      <!-- 3. RFP 항목별 (실서버는 질문의 평가 항목(itemKey)이 아직 안 와서 항목이 없으면 뺌) -->
      <section v-if="items.length">
        <h2 v-if="LIVE"><i>3</i>분야별 준비도 <small>연습 · 실전 모든 회차 · 점수 낮은 순</small></h2>
        <h2 v-else><i>3</i>RFP 평가 항목별 준비도 <small>{{ base.label }} 최근 회차 · 배점 순</small></h2>
        <!-- 평가 항목은 좌측 정렬, 나머지는 가운데. 판정은 글자색만 (준비됨 초록 · 보완 필요 빨강) -->
        <div class="rp-table-scroll"><table class="rp-t ctr rp-items">
          <colgroup><col /><col style="width:12%" /><col style="width:12%" /><col style="width:18%" /><col style="width:14%" /><col style="width:13%" /></colgroup>
          <thead><tr><th class="l">{{ LIVE ? '분야' : '평가 항목' }}</th><th>{{ LIVE ? '받은 질문' : '배점' }}</th><th>평균</th><th>가장 낮은 지표</th><th>{{ LIVE ? '처음 대비' : base.list.length > 1 ? `첫 ${base.label} 대비` : '' }}</th><th>판정</th></tr></thead>
          <tbody>
            <tr v-for="it in items" :key="it.name">
              <td class="l">{{ it.name }}</td><td class="n">{{ LIVE ? `${it.n}개` : `${it.pts}점` }}</td>
              <template v-if="it.got != null">
                <td class="n b">{{ f1(it.got) }}</td>
                <td :class="{ lo: it.lowV < LOW }">{{ it.lowM }} {{ f1(it.lowV) }}</td>
                <td class="n"><span v-if="it.diff != null" :class="cls(it.diff)">{{ signed(it.diff) }}</span><span v-else-if="LIVE" class="mut">-</span></td>
                <td class="jd" :class="it.ok ? 'ok' : 'bad'">{{ it.ok ? '준비됨' : '보완 필요' }}</td>
              </template>
              <td v-else colspan="4" class="mut">최근 회차에 질문 없음</td>
            </tr>
          </tbody>
        </table></div>
      </section>

      <!-- 4. 여러 번 막힌 질문 (예전 5 '발표 전 할 일'은 3 · 4와 내용이 겹쳐서 뺌) -->
      <!-- 실서버는 회차마다 질문이 새로 만들어져 같은 질문 비교가 안 됨. 평가 항목 · 주제 정보가 오기 전까지 뺌 -->
      <section v-if="!LIVE || items.length">
        <h2 v-if="LIVE"><i>4</i>점수가 낮았던 질문 <small>{{ LOW }}점 미만 · 여러 번 낮은 주제 먼저 · 최대 5개</small></h2>
        <h2 v-else><i>4</i>여러 번 막힌 질문 <small>{{ LOW }}점 미만이 두 번 이상</small></h2>
        <div v-if="repeat.length" class="rp-table-scroll"><table class="rp-t ctr rp-rep">
          <colgroup><col /><col style="width:20%" /><col style="width:16%" /><col style="width:16%" /></colgroup>
          <thead><tr><th class="l">질문 주제</th><th>{{ LIVE ? '가장 낮은 지표' : '가장 자주 낮은 지표' }}</th><th>{{ LIVE ? '낮은 횟수' : '낮았던 회차' }}</th><th>최근 점수</th></tr></thead>
          <tbody><tr v-for="r in repeat" :key="r.title">
            <td class="l"><b>{{ r.title }}</b><br><small class="mut">{{ r.who }}</small></td>
            <td>{{ r.top.name }}</td>
            <td v-if="LIVE"><b>{{ r.cnt }}</b>{{ r.asked > 1 ? ` / ${r.asked}회` : '회' }}</td>
            <td v-else><b>{{ r.cnt }}</b> / {{ all.length }}회</td>
            <td><b :class="{ lo: r.last != null && r.last < LOW }">{{ f1(r.last) }}</b></td>
          </tr></tbody>
        </table></div>
        <p v-else class="mut">{{ LIVE ? `${LOW}점 미만 질문이 없습니다.` : '두 번 이상 낮게 나온 질문이 없습니다.' }}</p>
      </section>

      <!-- 맨 아래 안내: 쪽 아래 끝에 고정(내용이 적어도 같은 자리). 줄마다 하나씩 -->
      <footer class="rp-ft">
        <b>PTSD · 제안 발표 질의응답 모의심사</b>
        <ul>
          <li>점수: 지표 4개(정확성 · 논리성 · 설득력 · 대응태도)의 평균, 10점 만점</li>
          <li>지표 점수: 심사위원 채점의 평균</li>
          <li>판정: 지표 평균 {{ LOW }}점 이상이면 '준비됨', 미만이면 '보완 필요'</li>
        </ul>
      </footer>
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
import { createScoreLoader, getCachedOverview, getCachedScores, setCachedOverview, summarizeScores } from '../lib/dashboardData'
import { fieldReadiness, lowQuestions, overviewSessions } from '../lib/overviewReport'
import { MODES } from '../lib/panel'
import { METRICS, TEMPLATES, judgeOf } from '../lib/templates'
import { LOW, f1, signed1 } from '../lib/scoring'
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

// 실서버: 분야별 준비도 · 점수가 낮았던 질문은 종합 API(대시보드 종합 탭과 같은 응답)로 계산
const liveOv = ref([])
watch(() => (LIVE && p.value?.id && liveScores.value.length ? `report:${p.value.id}:${liveScores.value.map((r) => r.sessionId).join(',')}` : ''), async (key, _, onCleanup) => {
  if (!key) { liveOv.value = []; return }
  const cached = getCachedOverview(key)
  if (cached) { liveOv.value = cached; return }
  let active = true
  onCleanup(() => { active = false })
  try {
    const list = overviewSessions(await projectApi.dashboardOverview(p.value.id))
    if (!active) return
    setCachedOverview(key, list)
    liveOv.value = list
  } catch { /* 못 받으면 3 · 4번 없이 */ }
}, { immediate: true })

// 준비 현황 · 항목별 준비도 · 여러 번 막힌 질문 · 발표 전 할 일은 대시보드와 같은 계산(lib/prep.js)
const plan = computed(() => {
  if (!p.value) return null
  if (!LIVE) return prepPlan(p.value)
  const s = summarizeScores(liveScores.value)
  const mapRow = (r) => ({ ...r, no: r.sessionId, seq: r.roundNumber, score: r.average ?? null }) // 채점이 안 된 회차는 0점이 아니라 빈 값(그래프에서 점을 빼고 이름만)
  const allRows = s.all.list.map(mapRow)
  const realRows = s.real.list.map(mapRow)
  const pracRows = s.practice.list.map(mapRow)
  const scored = (rows) => rows.filter((r) => r.score != null)
  const baseList = scored(realRows).length ? scored(realRows) : scored(pracRows)
  const baseLabel = scored(realRows).length ? '실전' : '연습'
  const fields = fieldReadiness(liveOv.value)
  return {
    all: allRows,
    real: realRows,
    prac: pracRows,
    base: { label: baseLabel, list: baseList },
    last: baseList.at(-1) || scored(allRows).at(-1) || { score: null },
    items: fields,
    weakItems: fields.filter((i) => !i.ok),
    repeat: lowQuestions(liveOv.value),
    todo: [{ h: '상세 약점·반복 질문 집계는 서버 누적 분석 API 연동 후 자동 표시됩니다.', d: '' }],
  }
})
const all = computed(() => plan.value?.all || [])
// 결과가 1회뿐이면 누적이 아니라 그 회차 보고서로 (누적은 2회부터)
watch(() => all.value.length, (n) => {
  if (n !== 1) return
  const r = all.value[0]
  if (LIVE) router.replace({ name: 'server-report', params: { sessionId: r.sessionId } })
  else router.replace(`/proposals/${p.value.id}/sessions/${r.no}/pdf`)
}, { immediate: true })
const real = computed(() => plan.value.real)
const prac = computed(() => plan.value.prac)
const base = computed(() => plan.value.base)
const last = computed(() => plan.value.last)

const round1 = (x) => Math.round(x * 10) / 10
const avgOf = (xs) => round1(xs.reduce((a, b) => a + b, 0) / xs.length)
const signed = signed1
const cls = (d) => (d > 0 ? 'up' : d < 0 ? 'dn' : '')

const items = computed(() => plan.value.items)
const weakItems = computed(() => plan.value.weakItems)

const verdict = computed(() => {
  const s = last.value.score
  const f = base.value.list[0]?.score
  if (s == null) return '아직 채점된 회차가 없습니다. 채점이 끝나면 평균과 보완할 분야를 보여 드립니다.' // 회차는 있지만 모두 채점 전
  const head = `최근 ${base.value.label} 평균 ${f1(s)}점(10점 만점)입니다.` + (base.value.list.length > 1 && f != null ? (signed(s - f) === '-' ? ` 첫 ${base.value.label}과 같습니다.` : ` 첫 ${base.value.label}보다 ${signed(s - f)}점.`) : '')
  if (LIVE) {
    const w = weakItems.value[0] // 점수 낮은 순
    return head + (w ? ` 가장 낮은 분야는 '${w.name}'(평균 ${f1(w.got)}점)이고, 가장 낮은 지표는 ${w.lowM} ${f1(w.lowV)}점입니다.` : items.value.length ? ' 모든 분야가 기준 이상입니다.' : '') + (!real.value.length ? ' 아직 실전 모드 기록이 없습니다.' : '')
  }
  const w = [...weakItems.value].sort((a, b) => b.pts - a.pts)[0]
  return head + (w ? ` 배점이 가장 큰 보완 항목은 '${w.name}'(배점 ${w.pts}점)이고, 가장 낮은 지표는 ${w.lowM} ${f1(w.lowV)}점(10점 만점)입니다.` : items.value.length ? ' 모든 항목이 기준 이상입니다.' : '') + (!real.value.length ? ' 아직 실전 모드 기록이 없습니다.' : '')
})

const repeat = computed(() => plan.value.repeat)
const unit = LIVE ? '분야' : '항목'
const mdOr = (ts) => (ts && !Number.isNaN(Date.parse(ts)) ? fmtMD(ts) : '-')

// 추이 그래프
const CW = 640, CH = 200, CL = 30, CT = 16, CB = 20
const lo = computed(() => Math.max(0, Math.floor(Math.min(10, ...all.value.filter((r) => r.score != null).map((r) => r.score)) - 1)))
const TICKS = computed(() => Array.from({ length: 10 - lo.value + 1 }, (_, i) => lo.value + i))
const cx = (i) => (all.value.length === 1 ? (CL + CW) / 2 : CL + 16 + (i * (CW - CL - 40)) / (all.value.length - 1))
const cy = (v) => CT + ((10 - v) / (10 - lo.value)) * (CH - CT - CB)

// 회차가 많을 때 그래프 글자 줄이기: 아래 이름은 최대 10개 정도만, 점수는 12회 이하일 때 전부 · 넘으면 실전과 마지막만
const xStep = computed(() => Math.max(1, Math.ceil(all.value.length / 10)))
const showX = (i) => { const last = all.value.length - 1; return i === last || (i % xStep.value === 0 && last - i >= xStep.value * 0.6) } // 마지막 회차 바로 앞 이름은 겹치면 뺌
const showVal = (r, i) => all.value.length <= 12 || i === all.value.length - 1 || (r.mode === 'real' && real.value.length <= 12)
// 누적 연습 시간: 1시간이 넘으면 'n시간 m분'
const total = (sec) => (sec >= 3600 ? `${Math.floor(sec / 3600)}시간 ${Math.round((sec % 3600) / 60)}분` : fmtDur(sec))
// 한 장에 맞추기: A4 한 쪽 높이 ÷ 보고서 높이 (1보다 크면 그대로)
const rpEl = ref(null)
function fitOnePage() {
  const el = rpEl.value
  if (!el) return
  const probe = document.createElement('div')
  probe.style.cssText = 'position:absolute;visibility:hidden;height:297mm'
  document.body.appendChild(probe)
  const pageH = probe.getBoundingClientRect().height
  probe.remove()
  el.style.setProperty('--fit', String(Math.min(1, (pageH / el.scrollHeight) * 0.98)))
}
const print = () => { fitOnePage(); window.print() }
window.addEventListener('beforeprint', fitOnePage) // Ctrl+P 로 인쇄할 때도
onBeforeUnmount(() => window.removeEventListener('beforeprint', fitOnePage))
</script>

<style scoped>
.rp-wrap { min-height: 100vh; background: #e9e8ef; padding: 0 0 40px }
.rp-bar { position: sticky; top: 0; z-index: 2; display: flex; align-items: center; gap: 12px; padding: 10px 20px; background: #1c1a33; color: #fff }
.rp-hint { margin-left: auto; font-size: 12px; color: #c3c1dc }
.rp-btn { height: 34px; padding: 0 14px; border-radius: 8px; border: 1px solid rgba(255, 255, 255, .3); background: transparent; color: #fff; font: 600 13px Pretendard, sans-serif; cursor: pointer }
.rp-btn.pri { background: #5b2ee6; border-color: #5b2ee6 }
.rp { display: flex; flex-direction: column; width: 210mm; min-height: 297mm; margin: 24px auto 0; background: #fff; color: #1c1a33; padding: 16mm 15mm; font-family: Pretendard, sans-serif; font-size: 12.5px; line-height: 1.55; word-break: keep-all; text-wrap: pretty; box-shadow: 0 10px 30px -12px rgba(20, 10, 60, .35) }
.rp-hd { display: flex; justify-content: space-between; align-items: flex-end; gap: 16px; padding-bottom: 10px; border-bottom: 2px solid #1c1a33; margin-bottom: 14px }
.rp-kind { font-size: 11px; font-weight: 700; color: #5b2ee6; letter-spacing: .04em; margin: 0 0 4px }
.rp-hd h1 { font-size: 22px; font-weight: 800; margin: 0; letter-spacing: -.01em }
.rp-meta { border-collapse: collapse; font-size: 11.5px }
.rp-meta th { text-align: left; color: #55536e; font-weight: 600; padding: 1px 10px 1px 0; white-space: nowrap }
.rp-meta td { padding: 1px 0; white-space: nowrap }
section { margin-top: 16px; break-inside: avoid }
h2 { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 800; margin: 0 0 8px }
h2 i { font-style: normal; width: 20px; height: 20px; border-radius: 50%; background: #5b2ee6; color: #fff; font-size: 11px; display: inline-flex; align-items: center; justify-content: center }
h2 small { font-size: 12px; font-weight: 500; color: #55536e }
.rp-kpis { display: grid; grid-template-columns: 1.4fr 1fr 1fr 1fr; gap: 8px }
.rp-kpi { border: 1px solid #e6e4ef; border-radius: 8px; padding: 8px 12px }
.rp-kpi span { display: block; font-size: 12px; color: #55536e; font-weight: 600 }
.rp-kpi b { font-size: 24px; font-weight: 800 }
.rp-kpi b small { font-size: 12px; color: #77758f; margin-left: 2px }
.rp-kpi em { display: block; font-style: normal; font-size: 11.5px; color: #55536e }
.rp-kpi.main { background: #1c1a33; border-color: #1c1a33; color: #fff }
.rp-kpi.main span { color: #c3c1dc }
.rp-kpi.main b { font-size: 30px }
.rp-kpi.main em { color: #c3c1dc }
.rp-kpi.main .up { color: #6fe0a1 !important } .rp-kpi.main .dn { color: #ff8da1 !important }
.rp-kpi.lo { border-color: #f5c2cc; background: #fdecef } .rp-kpi.lo b { color: #d92d4b }
.up { color: #16924f !important } .dn { color: #d92d4b !important }
.rp-sum { margin: 8px 0 0; padding: 8px 12px; background: #f7f6fb; border-radius: 6px }
.rp-t { width: 100%; border-collapse: collapse; font-size: 12px }
.rp-t th { background: #f4f3f9; color: #3e3c58; font-weight: 700; padding: 6px 8px; border-top: 1px solid #d6d3e4; border-bottom: 1px solid #d6d3e4; text-align: left; white-space: nowrap }
.rp-t td { padding: 6px 8px; border-bottom: 1px solid #ecebf3; vertical-align: top }
.rp-t.ctr th, .rp-t.ctr td, .rp-t.ctr .n { text-align: center }
.rp-t .n { text-align: right; font-variant-numeric: tabular-nums }
.rp-t .b { font-weight: 700 }
.rp-rep td { white-space: nowrap } .rp-rep td.l { white-space: normal }
.rp-rep td { vertical-align: middle }
.rp-t .lo { color: #d92d4b; font-weight: 700 }
.mut { color: #6c6a85 } /* 회색 글씨: 인쇄에서도 잘 보이게 진하게 */
.rp-chart { width: 100%; height: auto; font-size: 10px; fill: #55536e }
.rp-chart .v { font-size: 10px; font-weight: 700; fill: #1c1a33 }
.rp-legend { display: flex; flex-wrap: wrap; gap: 14px; margin: 4px 0 0; font-size: 11.5px; color: #3e3c58 }
.rp-legend i { display: inline-block; width: 14px; height: 3px; border-radius: 2px; margin-right: 4px; vertical-align: middle }
.rp-legend i.dash { background: repeating-linear-gradient(90deg, #9a98b3 0 4px, transparent 4px 7px) }
.rp-legend i.goal { background: repeating-linear-gradient(90deg, #16924f 0 3px, transparent 3px 5px) }
.rp-ft { margin-top: auto; padding-top: 10px; border-top: 1px solid #e6e4ef; font-size: 11px; line-height: 1.7; color: #55536e } /* 쪽 아래 끝에 (위 내용과는 최소 24px 띄움) */
.rp > section:last-of-type { margin-bottom: 24px } /* 마지막 내용과 아래 안내 사이 최소 여백 */
.rp-ft b { display: block; margin-bottom: 2px; font-size: 11.5px; color: #3e3c58 }
.rp-ft ul { margin: 0; padding-left: 14px }
.rp-items td.l, .rp-items th.l, .rp-rep td.l, .rp-rep th.l { text-align: left !important }
.rp-items td.jd { font-weight: 600 } .rp-items td.jd.ok { color: #16924f } .rp-items td.jd.bad { color: #d92d4b }
.rp-empty { padding: 60px; text-align: center; color: var(--ink3) }
.rp-empty a { color: var(--pri); cursor: pointer }
@media print {
  /* 종이 여백 0(주소 · 날짜 줄이 안 찍히게) + 보고서 안 여백을 쪽마다 다시 넣음 */
  @page { size: A4; margin: 0 }
  .no-print { display: none !important }
  .rp-wrap { background: #fff; padding: 0; min-height: 0 }
  /* 한 장: 길면 --fit 만큼 줄임. 줄인 만큼 폭 · 높이를 늘려 종이 한 장을 꽉 채우고 아래 안내는 쪽 끝에 */
  .rp { zoom: var(--fit, 1); width: calc(210mm / var(--fit, 1)); height: calc(297mm / var(--fit, 1)); min-height: 0; margin: 0; padding: 14mm 15mm; box-shadow: none; overflow: hidden }
  .rp, .rp * { -webkit-print-color-adjust: exact; print-color-adjust: exact }
  section { break-inside: avoid }
  h2 { break-after: avoid }
  tr, li { break-inside: avoid }
  thead { display: table-header-group }
}

/* 태블릿: A4 폭(210mm ≈ 794px)이 화면보다 넓으면 화면 폭에 맞춤 (인쇄는 그대로 A4) */
@media screen and (min-width: 720px) and (max-width: 860px) {
  .rp { width: auto; margin: 16px 12px 0; padding: 12mm 10mm }
}
@media screen and (max-width: 719px) {
  .rp { width: auto; min-height: 0; margin: 10px 8px 0; padding: 14px; overflow-wrap: anywhere }
  .rp-bar { justify-content: space-between; padding: 8px; gap: 6px }
  .rp-hint { display: none } /* 휴대폰은 인쇄 안내를 빼고 버튼만 */
  h2 { flex-wrap: wrap; row-gap: 2px }
  h2 small { flex-basis: 100%; padding-left: 28px } /* 설명은 제목 아래 줄로 */
  .rp-hd { align-items: stretch; flex-direction: column; gap: 8px }
  .rp-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .rp-table-scroll { overflow-x: auto }
  .rp-table-scroll > table { min-width: 480px }
}
</style>
