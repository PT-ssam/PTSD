<!-- 대시보드 '종합' 탭 (시안): 연습 · 실전 모든 회차를 모아 보는 화면.
     모드 탭은 회차별 추이 · 기록만, 쌓인 실력(분야 · 우호도 · 반복해서 낮은 주제)은 여기서.
     칸은 내용만큼만: 좁은 그래프는 고정 폭, 넓게 늘이지 않음 -->
<template>
  <div class="ov-box">
  <!-- 백엔드 연결 모드도 단건 종합 API(/api/project/{id}/dashboard-overview)로 목업과 동일한 풀 UI(오각형 · 막대 · 낮은 점수 주제) 표시 -->
  <div v-if="liveLoading" class="ov"><section class="ov-card ov-empty">회차 기록을 불러오는 중입니다.</section></div>
  <div v-else-if="liveError" class="ov"><section class="ov-card ov-empty">{{ liveError }}</section></div>
  <div v-else class="ov">
    <!-- 종합 = 카드 하나 (다른 화면처럼 아래 여백 32px까지).
         왼쪽: 분야별 점수(오각형 · 꼭짓점을 누르면 그 분야) + 분야별 연습량(세로 막대) / 오른쪽: 고른 분야 정보. 처음엔 가장 약한 분야 -->
    <section class="ov-card ov-hero">
      <div class="hero-l">
        <div class="ov-ch"><b>분야별 점수</b></div>
        <RadarChart :axes="FIELD_KEYS" :series="radar" draw-key="all" :selected="sel" pickable @pick="(i) => (pick = i)" />
        <div class="ov-rl"><span><i class="dash" />처음 회차</span><span><i class="fill" />누적 평균</span></div>
        <div class="ov-ch vol-h"><b>분야별 받은 질문</b><span class="vol-t">총 {{ total }}개</span></div>
        <div class="ov-vol">
          <button v-for="(k, i) in FIELD_KEYS" :key="k" type="button" :class="{ on: sel === i }" @click="pick = i">
            <em>{{ notes[i].q }}<small>개</small></em>
            <div class="bar"><i :style="{ height: bands[i] * 100 + '%' }" /></div>
            <span>{{ k }}</span>
            <small>{{ total ? Math.round((notes[i].q / total) * 100) : 0 }}%</small>
          </button>
        </div>
      </div>
      <Transition name="fd" mode="out-in">
        <div v-if="fd" :key="fd.k" class="hero-r">
          <div class="fd-h">
            <b>{{ fd.k }}</b>
            <span class="fd-avg" :class="{ lo: fd.avg != null && fd.avg < LOW }">{{ f1(fd.avg) }}</span>
            <span v-if="fd.first != null && fd.avg != null" class="fd-from" :class="Math.round(fd.avg * 10) === Math.round(fd.first * 10) ? 'eq' : fd.avg > fd.first ? 'up' : 'dn'">{{ Math.round(fd.avg * 10) === Math.round(fd.first * 10) ? '-' : `${fd.avg > fd.first ? '▲' : '▼'} ${Math.abs(fd.avg - fd.first).toFixed(1)}` }}</span>
            <span class="fd-q">질문 {{ fd.q }}개</span>
          </div>
          <!-- 지표 4개: 숫자 칸 (가장 낮은 지표 빨강) -->
          <!-- 지표(왼쪽) · 위원 구성(오른쪽)을 나란히 → 아래 낮은 점수 주제가 넓게 -->
          <div class="fd-two">
            <div>
          <div class="fd-sec"><b>지표별 점수</b></div>
          <!-- 지표 4줄: 이름 · 점수 · 보완 방법 (가장 낮은 지표 줄은 빨강) -->
          <ul class="fd-m">
            <li v-for="(v, i) in fd.metrics" :key="i" :class="{ lo: i === fd.lowI }"><span>{{ METRICS[i] }}</span><b>{{ f1(v) }}</b><p>{{ TIPS[i] }}</p></li>
          </ul>
            </div>
            <div>
          <!-- 이 분야 위원 구성 -->
          <div class="fd-sec"><b>심사위원 구성</b></div>
          <dl class="fd-pn">
            <dt>우호도</dt><dd><span v-for="s in fd.st" :key="s.code" :class="s.key"><i />{{ s.k }} {{ s.n }}인</span></dd>
            <dt>직책</dt><dd><span v-for="r in fd.rankList" :key="r[0]" class="rk">{{ r[0] }} {{ r[1] }}인</span></dd>
          </dl>
            </div>
          </div>
          <!-- 이 분야에서 반복해서 낮은 점수를 받은 주제 -->
          <!-- 누르면 펼쳐서 실제 질문 · 내가 한 답 · 피드백 -->
          <div class="fd-sec"><b>낮은 점수를 받은 주제</b></div>
          <ul v-if="fd.reps.length" class="fd-w">
            <li v-for="r in fd.reps" :key="r.title" :class="{ open: openRep.has(r.title) }">
              <button type="button" class="rw" @click="toggleRep(r.title)"><span :title="r.title">{{ r.title }}</span><em :class="r.cnt >= 2 ? 'rep' : 'cnt'">{{ r.cnt >= 2 ? `${r.asked}회 중 ${r.cnt}회 낮음` : `${r.asked}회 받음` }}</em><b :class="{ lo: r.avg < LOW }">{{ r.avg.toFixed(1) }}</b><Icon n="down" :s="14" class="dn" /></button>
              <div v-if="openRep.has(r.title) && r.q" class="rd">
                <p><i>질문</i>{{ r.q.text }}</p>
                <p v-if="r.q.answer"><i>내 답변</i>{{ r.q.answer }}</p>
                <p v-if="r.q.fb" class="fb"><i>피드백</i>{{ r.q.fb }}</p>
              </div>
            </li>
          </ul>
          <p v-else class="fd-none">반복해서 낮은 주제가 없습니다.</p>
        </div>
      </Transition>
    </section>

  </div>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { METRICS, TEMPLATES } from '../lib/templates'
import { sessionResult, LOW, meanOf, minScore, nn } from '../lib/scoring'
import { affinityOf, stanceCount } from '../lib/panel'
import { mapServerReport } from '../lib/sessionReportData'
import { seatFromServer } from '../lib/livePanel'
import { getCachedOverview, setCachedOverview } from '../lib/dashboardData'
import { projects as projectApi } from '../lib/api'
import RadarChart from './RadarChart.vue'
import Icon from './Icon.vue'

const props = defineProps({ p: Object, serverScores: { type: Array, default: null } })
const isLive = computed(() => Array.isArray(props.serverScores))
const liveRes = ref([])
const liveLoading = ref(false)
const liveError = ref('')

function toOverviewResult(s, personaFields = {}, questionTopics = {}) {
  if (!s?.report) return null
  const rep = mapServerReport({ status: 'EVALUATED', report: s.report, bookmarkedQuestionRefs: [] })
  const joined = new Set((s.participantPersonaIds || []).map(String))
  const seats = (s.personas || []).map(seatFromServer)
  const panel = joined.size ? seats.filter((x) => joined.has(String(x.personaId))) : seats
  const byId = new Map(seats.map((x) => [String(x.personaId), x]))
  return {
    questions: rep.ordered.map((q) => ({
      judge: byId.get(String(q.personaId))?.key || personaFields[String(q.personaId)] || '',
      title: (q.questionRef && questionTopics[q.questionRef]) || q.title,
      scores: q.scores,
      text: q.text,
      answer: q.answer === '답변 없음' ? '' : q.answer,
      fb: q.fb,
    })),
    setup: { panel },
  }
}

watch(() => (isLive.value && props.p?.id ? `${props.p.id}:${props.serverScores.map((r) => r.sessionId).join(',')}` : ''), async (cacheKey, _, onCleanup) => {
  if (!isLive.value || !props.p?.id) return
  let active = true
  onCleanup(() => { active = false })
  liveError.value = ''
  if (!props.serverScores.length) {
    liveRes.value = []
    return
  }
  const cached = getCachedOverview(cacheKey)
  if (cached) {
    liveRes.value = cached
    return
  }
  liveLoading.value = true
  try {
    const data = await projectApi.dashboardOverview(props.p.id)
    if (!active) return
    const pFields = data?.personaFields || {}
    const qTopics = data?.questionTopics || {}
    const mapped = (data?.sessions || []).map((s) => toOverviewResult(s, pFields, qTopics)).filter(Boolean)
    setCachedOverview(cacheKey, mapped)
    liveRes.value = mapped
  } catch (e) {
    if (!active) return
    liveError.value = e?.message || '회차 기록을 불러오지 못했습니다.'
  } finally {
    if (active) liveLoading.value = false
  }
}, { immediate: true })

const FIELD_KEYS = ['사업', '기술', '수행', '재무', '운영'] // 5개 분야만 (SUBS 에는 예전 분야 보안 · 도메인이 호환용으로 남아 있음)
const tpl = computed(() => TEMPLATES[props.p.template])
const res = computed(() => (isLive.value ? liveRes.value : props.p.sessions.filter((s) => s.report >= 100).map((s) => ({ ...s, ...sessionResult(props.p, s.no) }))))
const r1 = (x) => (x == null ? null : Math.round(x * 10) / 10)
const avg = (xs) => { xs = nn(xs); return xs.length ? r1(xs.reduce((a, b) => a + b, 0) / xs.length) : null }
const f1 = (v) => (v == null ? '-' : v.toFixed(1)) // 점수는 늘 소수 한 자리

// 질문 하나 = 점수 평균 + 그 분야 자리의 우호도
const qs = computed(() => res.value.flatMap((r) => r.questions.map((q) => ({ ...q, avg: meanOf(q.scores), stance: affinityOf(r.setup.panel.find((j) => j.key === q.judge)).key }))))
const total = computed(() => qs.value.length)


// 오각형에서 고른 분야(꼭짓점 번호). 처음엔 가장 약한 분야
const pick = ref(null)
const openRep = ref(new Set()) // 펼친 주제들
const toggleRep = (t) => { const n = new Set(openRep.value); n.has(t) ? n.delete(t) : n.add(t); openRep.value = n }
// 지표별 보완 방법 (한 줄)
const TIPS = ['제안서의 수치를 근거로 짚어 답하세요.', '결론 → 근거 → 예시 순서로 말하세요.', '발주기관이 얻는 효과를 먼저 말하세요.', '반박이 와도 차분히 요점을 다시 정리하세요.']
const sel = computed(() => {
  if (pick.value != null) return pick.value
  const vs = radar.value[1].values
  let best = null
  vs.forEach((v, i) => { if (v != null && (best == null || v < vs[best])) best = i })
  return best ?? 0
})
// 고른 분야 상세: 누적 평균 · 처음 회차 평균 · 지표 4개 · 위원 구성 · 가장 낮은 질문 3개
const fd = computed(() => {
  if (sel.value == null) return null
  const k = FIELD_KEYS[sel.value]
  const list = qs.value.filter((q) => q.judge === k)
  const seats = res.value.flatMap((r) => r.setup.panel.filter((j) => j.key === k))
  const rc = {}
  for (const j of seats) rc[j.rank] = (rc[j.rank] || 0) + 1
  const metrics = METRICS.map((_, m) => avg(list.map((q) => q.scores[m])))
  const by = new Map()
  for (const q of list) { if (q.avg == null) continue; if (!by.has(q.title)) by.set(q.title, []); by.get(q.title).push(q.avg) }
  // 이 분야에서 받은 질문 전부: 반복해서 낮았던 질문이 먼저, 그다음 점수 낮은 순
  const reps = [...by.entries()].map(([title, v]) => {
    const r = repeatAll.value.find((x) => x.title === title)
    return { title, asked: v.length, cnt: r ? r.cnt : v.filter((x) => x < LOW).length, avg: avg(v) ?? 0, q: questionOf(title) }
  }).sort((a, b) => (b.cnt >= 2) - (a.cnt >= 2) || a.avg - b.avg)
  return {
    k, q: list.length, avg: radar.value[1].values[sel.value], first: radar.value[0].values[sel.value], metrics,
    lowI: [0, 1, 2, 3].filter((i) => metrics[i] != null).sort((a, b) => metrics[a] - metrics[b])[0],
    st: stanceCount(seats), rankList: Object.entries(rc).sort((a, b) => b[1] - a[1]), reps,
  }
})
// 오각형: 점선 = 그 분야 질문이 처음 나온 회차의 평균, 채움 = 모든 회차 누적 평균
const fieldQs = (r, k) => nn(r.questions.filter((q) => q.judge === k).map((q) => meanOf(q.scores)))
const radar = computed(() => [
  { label: '처음 회차', color: '#9b94b8', dashed: true, values: FIELD_KEYS.map((k) => { const r = res.value.find((x) => fieldQs(x, k).length); return r ? avg(fieldQs(r, k)) : null }) },
  { label: '누적 평균', color: '#5b2ee6', fill: true, values: FIELD_KEYS.map((k) => avg(res.value.flatMap((r) => fieldQs(r, k)))) },
])


// 질문 내용(펼쳤을 때): 목업은 문제 은행, 백엔드 연결 모드는 그 제목을 가장 최근에 받은 회차의 질문 · 내 답 · 피드백
const questionOf = (title) => (isLive.value
  ? [...res.value].reverse().flatMap((r) => r.questions).find((x) => x.title === title)
  : tpl.value.questions.find((x) => x.title === title))
// 반복해서 낮은 주제: 같은 질문이 나온 회차들 중 낮은 점수가 2번 이상 (연습 · 실전 모두)
const titlesAsked = computed(() => (isLive.value
  ? [...new Map(res.value.flatMap((r) => r.questions).map((q) => [q.title, q])).values()]
  : tpl.value.questions))
const repeatAll = computed(() => {
  if (res.value.length < 2) return []
  return titlesAsked.value.map((q) => {
    const asked = res.value.map((r) => r.questions.find((x) => x.title === q.title)).filter(Boolean)
    const lows = asked.map((x) => x.scores).filter((sc) => minScore(sc) < LOW)
    return { title: q.title, judge: q.judge, asked: asked.length, cnt: lows.length }
  }).filter((r) => r.cnt >= 2)
})
// 오각형에 넣을 것: 연습량 띠 두께(가장 많이 받은 분야 = 1) · 이름 아래 문항 수 · 반복 약점 수
const bands = computed(() => { const qn = FIELD_KEYS.map((k) => qs.value.filter((q) => q.judge === k).length); const mx = Math.max(1, ...qn); return qn.map((n) => n / mx) })
const notes = computed(() => FIELD_KEYS.map((k) => ({ q: qs.value.filter((q) => q.judge === k).length, weak: repeatAll.value.filter((r) => r.judge === k).length })))
// 처음 열 때와 분야를 바꿀 때는 모두 접힌 상태로 시작 (누르면 펼침)
// 분야를 바꾸면(또는 처음 열 때) 가장 위 주제 하나만 펼친 채로 시작
watch(() => `${fd.value?.k}|${fd.value?.reps?.[0]?.title || ''}`, () => { const top = fd.value?.reps?.[0]; openRep.value = new Set(top?.q ? [top.title] : []) }, { immediate: true })
</script>

<style scoped>
.ov-empty { padding: 48px 24px; text-align: center; font-size: 14px; color: var(--ink3) }
.ov-card.ov-hero { min-height: max(560px, calc(100vh - 260px)); /* 화면에 맞추되 왼쪽 내용(오각형 + 막대)이 더 길면 카드가 늘어남 → 아래로 눌리지 않음 */ display: grid; grid-template-columns: minmax(370px, 1fr) minmax(0, 1.45fr); gap: 36px; align-items: stretch; overflow: hidden } /* 왼쪽(오각형 · 막대)이 답답하지 않게 약 45 : 55 */ /* 다른 화면처럼 아래 여백 32px까지 */
.ov-vol { flex: 1; min-height: 150px; display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px }
.ov-vol button { display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 8px 0; border: 0; border-radius: 10px; background: none; font: inherit; cursor: pointer }
.ov-vol button:hover, .ov-vol button.on { background: var(--soft) }
.ov-vol em { font-style: normal; font-size: 13px; font-weight: 800; color: var(--ink); font-variant-numeric: tabular-nums } .ov-vol em small { font-size: 11px; font-weight: 600; color: var(--ink3); margin-left: 1px }
.ov-vol > button > small { font-size: 11px; color: var(--ink3); font-variant-numeric: tabular-nums }
.vol-t { font-size: 12px; font-weight: 600; color: var(--ink3) }
.ov-vol .bar { flex: 1; min-height: 50px; width: 28px; border-radius: 7px; background: var(--seg); display: flex; align-items: flex-end; overflow: hidden }
.ov-vol .bar i { width: 100%; border-radius: 7px; background: color-mix(in srgb, var(--pri) 45%, var(--card)); transition: height .5s }
.ov-vol button.on .bar i { background: var(--pri) }
.ov-vol span { font-size: 12.5px; font-weight: 600; color: var(--ink2) } .ov-vol button.on span { color: var(--pri) }
.vol-h { justify-content: space-between; margin-top: 22px; padding-top: 16px; border-top: 1px solid var(--line) }
.fd-sec { display: flex; align-items: center; gap: 6px; margin-bottom: -8px }
.fd-sec b { font-size: 15px; font-weight: 700; color: var(--ink) } /* 구역 제목은 왼쪽(분야별 점수 · 분야별 받은 질문)과 같은 크기 */
.fd-sec em { font-style: normal; min-width: 18px; height: 18px; padding: 0 5px; border-radius: 9px; background: var(--bad); color: #fff; font-size: 11px; font-weight: 700; display: inline-flex; align-items: center; justify-content: center }
.fd-m { list-style: none; margin: 0; padding: 4px 14px; border-radius: 12px; background: var(--soft) }
.fd-m li { display: grid; grid-template-columns: 58px 34px minmax(0, 1fr); align-items: center; gap: 10px; padding: 9px 0; border-top: 1px solid var(--line) }
.fd-m li:first-child { border-top: 0 }
.fd-m span { font-size: 13px; font-weight: 700; color: var(--ink2) }
.fd-m b { font-size: 18px; font-weight: 800; color: var(--ink); font-variant-numeric: tabular-nums }
.fd-m p { margin: 0; font-size: 12.5px; line-height: 1.5; color: var(--ink3) }
.fd-m li.lo span, .fd-m li.lo b { color: var(--bad) } .fd-m li.lo p { color: color-mix(in srgb, var(--bad) 75%, var(--ink)) }
.fd-w { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column }
.fd-w li { border-top: 1px solid var(--line) }
.fd-w .rw { width: 100%; min-height: 44px; display: grid; grid-template-columns: minmax(0, 1fr) auto 36px 14px; align-items: center; gap: 12px; padding: 8px 6px; border: 0; border-radius: 8px; background: none; font: inherit; text-align: left; cursor: pointer }
.fd-w .rw:hover { background: var(--soft) }
.fd-w .dn { color: var(--ink4); transition: transform .2s } .fd-w li.open .dn { transform: rotate(180deg) }
.fd-w .rd { margin: 0 6px 10px; padding: 12px 14px; border-radius: 10px; background: var(--soft); display: flex; flex-direction: column; gap: 6px }
.fd-w .rd p { margin: 0; display: grid; grid-template-columns: 52px minmax(0, 1fr); column-gap: 8px; font-size: 12.5px; line-height: 1.6; color: var(--ink2) } /* 이름표(질문 · 내 답 · 피드백) 칸을 고정 → 두 번째 줄도 글 시작에 맞춤 */
.fd-w .rd i { font-style: normal; font-weight: 700; color: var(--ink) }
.fd-w .rd p.fb, .fd-w .rd p.fb i { color: var(--ok) } /* 피드백은 어디서나 초록 글자 (상자 없음) */
.fd-w li:first-child { border-top: 0 }
.fd-w .rw span { font-size: 13px; font-weight: 600; line-height: 1.3; color: var(--ink2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.fd-w em { font-style: normal; display: inline-flex; align-items: center; height: 22px; padding: 0 8px; border-radius: 6px; font-size: 11.5px; font-weight: 700; line-height: 1; color: var(--bad); background: var(--badBg); white-space: nowrap }
.fd-w em.cnt { color: var(--ink3); background: var(--seg) }
.fd-w b { font-size: 14px; font-weight: 800; line-height: 1; color: var(--ink); text-align: right; font-variant-numeric: tabular-nums } .fd-w b.lo { color: var(--bad) }
.fd-none { margin: 0; font-size: 13px; color: var(--ink3) }
.hero-l { --rd-max: clamp(240px, calc(100vh - 580px), 320px); min-width: 0; display: flex; flex-direction: column } /* 오각형 크기는 화면 높이에 비례: 낮은 화면에서는 작아져서 아래 막대 그래프가 잘리지 않음 */
.hero-r { contain: size; /* 오른쪽은 카드 높이를 늘리지 않고 그 안에서 스크롤 (높이는 왼쪽이 정함) */ min-width: 0; min-height: 0; overflow-y: auto; scrollbar-gutter: stable; display: flex; flex-direction: column; gap: 18px; padding-left: 28px; padding-bottom: 16px; border-left: 1px solid var(--line) }
.fd-enter-active, .fd-leave-active { transition: transform .28s cubic-bezier(.2, .7, .2, 1), opacity .2s }
.fd-enter-from { transform: translateX(28px); opacity: 0 } .fd-leave-to { transform: translateX(-12px); opacity: 0 }
.fd-h { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap }
.fd-h b { font-size: 20px; font-weight: 800; color: var(--ink) }
.fd-avg { font-size: 30px; font-weight: 800; color: var(--pri); font-variant-numeric: tabular-nums } .fd-avg.lo { color: var(--bad) }
.fd-from { font-size: 13px; font-weight: 700 } .fd-from.up { color: var(--ok) } .fd-from.dn { color: var(--bad) } .fd-from.eq { color: var(--ink3) }
.fd-q { margin-left: auto; font-size: 12.5px; color: var(--ink3) }
.fd-two { display: grid; grid-template-columns: minmax(0, 2.2fr) minmax(190px, 1fr); gap: 22px; align-items: start }
.fd-two > div { display: flex; flex-direction: column; gap: 18px; min-width: 0 }
.fd-pn { margin: 0; padding: 12px 14px; border-radius: 12px; background: var(--soft); display: grid; grid-template-columns: 1fr; gap: 8px }
.fd-pn dt:not(:first-child) { margin-top: 6px; padding-top: 12px; border-top: 1px solid var(--line) }
.fd-pn dt { font-size: 12.5px; font-weight: 800; color: var(--ink) } .fd-pn dd { margin: 0; display: flex; flex-wrap: wrap; gap: 6px }
.fd-tags { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px }
.fd-pn span, .fd-tags span { display: inline-flex; align-items: center; gap: 6px; height: 26px; padding: 1px 10px 0; line-height: 1; border-radius: 13px; background: var(--card); border: 1px solid var(--line2); font-size: 12.5px; font-weight: 700; color: var(--ink) }
.fd-pn span i, .fd-tags span i { width: 8px; height: 8px; border-radius: 50% }
.fd-pn .friendly i, .fd-tags .friendly i { background: #16924f } .fd-pn .neutral i { background: #8a8aa3 } .fd-pn .hostile i { background: #d92d4b }
.ov-box { container-type: inline-size } /* 칸 나누기는 화면이 아니라 이 영역 폭 기준 */
.ov { display: flex; flex-direction: column; gap: 16px }
.ov-card { min-width: 0; background: var(--card); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--sh); padding: 18px 20px; display: flex; flex-direction: column }
.ov-ch { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 14px }
.ov-ch b { font-size: 15px; font-weight: 700; color: var(--ink); white-space: nowrap }
.lo { color: var(--bad) !important }

/* 도넛 + 범례 */

/* 오각형 */
.ov-rl { display: flex; justify-content: center; gap: 14px; margin-top: 6px; font-size: 12px; color: var(--ink2) }
.ov-rl span { display: inline-flex; align-items: center; gap: 6px }
.ov-rl i { width: 18px; height: 0; border-top: 2px dashed #9b94b8 }
.ov-rl i.fill { height: 10px; border: 2px solid #5b2ee6; border-radius: 2px; background: rgba(91, 46, 230, .18) }

/* 표 */
@container (max-width: 820px) { .ov-hero, .ov-row2 { grid-template-columns: 1fr } .hero-r { padding-left: 0; border-left: 0; contain: none; overflow: visible } }
/* 반응형: 화면이 좁거나 낮으면 높이를 고정하지 않고 내용만큼 (오각형 · 막대 그래프가 잘리지 않게) */
@media (max-width: 1100px), (max-height: 640px) {
  .ov-card.ov-hero { height: auto; overflow: visible }
  .hero-r { overflow: visible; contain: none }
  .ov-vol { flex: none; height: 170px }
}
@media (max-width: 1100px) {
  .hero-l { --rd-max: clamp(220px, 46vw, 330px) } /* 위아래로 쌓이면 폭에 비례 */
  .ov-card.ov-hero { grid-template-columns: 1fr; gap: 24px }
  .hero-r { padding-left: 0; border-left: 0; border-top: 1px solid var(--line); padding-top: 20px }
}
@media (max-width: 700px) {
  .ov-card { padding: 16px 14px }
  .fd-two { grid-template-columns: 1fr }
  .ov-vol { gap: 4px }
  .ov-vol .bar { width: 20px }
  .fd-w .rw { grid-template-columns: minmax(0, 1fr) auto 32px 14px; gap: 8px }
  .fd-w .rd p { grid-template-columns: 1fr }
  .fd-m li { grid-template-columns: 58px 34px minmax(0, 1fr); row-gap: 2px } .fd-m p { grid-column: 1 / -1 } /* 설명은 아래 줄 전체 폭 */
}
</style>
