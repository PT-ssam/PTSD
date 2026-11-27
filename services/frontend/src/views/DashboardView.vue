<!-- 대시보드: 연습 · 실전을 탭으로 나눠 각자의 추이를 보여 줍니다.
     Astryx dashboard 템플릿 참고: 그려지는 추이 그래프 + 지표 카드(작은 추이선) + 구성 막대 -->
<template>
  <AppShell nav="대시보드" :active="p?.id" @add="openAdd()">
    <div v-if="p" class="db-wrap">
      <div class="mh">
        <div>
          <h1>{{ p.name }}<span v-if="p.date" class="bdg" :class="{ bad: dd.n <= 3 && dd.n >= 0 }">{{ dd.label }}</span></h1>
          <p v-if="p.date">발표 예정일 {{ fmtDate(p.date) }}</p>
        </div>
        <div class="mhr">
          <button class="btn" :class="{ off: !anyDone }" :disabled="!anyDone" @click="print"><Icon n="pdf" :s="15" />누적 보고서</button>
          <button v-if="prepStep(p) === 'gen'" class="btn ldb" :style="{ '--pg': p.prep.progress + '%' }" @click="startNext"><i class="spin" /><span>질문 생성 중 {{ p.prep.progress }}%</span></button>
          <button v-else class="btn pri" :class="{ off: !!p.run || !!gen }" @click="startNext">심사 시작<Icon n="right" :s="15" /></button>
        </div>
      </div>

      <!-- 모드 탭 -->
      <div class="db-tabs" role="tablist">
        <button v-for="m in ['practice', 'real']" :key="m" role="tab" :aria-selected="!sideTab && mode === m" :class="{ on: !sideTab && mode === m }" @click="setMode(m)">
          <Icon :n="m === 'real' ? 'flag' : 'target'" :s="15" />{{ MODES[m].long }}<em>{{ modeDone(m).length }}</em>
        </button>
        <!-- 북마크: 회차 결과에서 북마크한 질문을 이 제안 기준으로 모아 봄 -->
        <button role="tab" :aria-selected="marksTab" :class="{ on: marksTab }" @click="setMode('marks')">
          <Icon n="bookmark" :s="15" />북마크<em>{{ p.marks?.length || 0 }}</em>
        </button>
      </div>

      <BookmarkList v-if="marksTab" :p="p" />

      <div v-else-if="!allRes.length" class="db-empty">
        <span class="hm-ei"><Icon :n="mode === 'real' ? 'flag' : 'target'" :s="24" /></span>
        <b>{{ MODES[mode].long }} 기록이 없습니다.</b>
        <button class="btn pri lg" @click="startNext">{{ prepStep(p) === 'gen' ? `질문 생성 중 ${p.prep.progress}%` : '심사 시작' }}</button>
      </div>

      <template v-else>
        <!-- 추이(왼쪽) + 최근 회차 점수(오른쪽). 회차가 15개를 넘으면 그래프를 한 줄 전체로, 점수 칸은 그 아래 가로로 -->
        <div class="db-top" :class="{ many }">
        <section class="db-card">
          <div class="db-ch">
            <div><b>회차별 지표 추이</b></div>
          </div>
          <TrendChart :series="series" :xs="xs" :draw-key="mode + shownKey" :max-labels="many ? 30 : 15" />
          <div class="db-lg">
            <span v-for="(m, i) in METRICS" :key="m" :class="{ off: !isShown(i) }"><i :style="{ background: COLORS[i] }" />{{ m }}</span>
          </div>
        </section>

        <section class="db-card db-score">
          <div class="db-sh"><b>{{ sessLabel(lastR) }} 점수</b><span>10점 만점</span></div>
          <ul class="db-ms">
            <!-- 평균은 맨 위 한 줄(굵게)만, 따로 색칠하지 않음 -->
            <li class="avg"><span>평균</span><b>{{ lastAvg ?? '–' }}</b><em v-if="results.length > 1 && lastAvg != null && firstAvg != null" :class="cls(lastAvg - firstAvg)">{{ chg(lastAvg - firstAvg) }}</em></li>
            <!-- 지표 이름을 누르면 그래프에 그 지표만(여러 개 누르면 누른 것들만). 모두 풀면 4개 다 -->
            <li v-for="(m, i) in METRICS" :key="m"><button type="button" class="db-mt" :class="{ on: picked.includes(i) }" :aria-pressed="picked.includes(i)" @click="togglePick(i)"><i :style="{ background: COLORS[i] }" />{{ m }}</button><b :class="{ lo: lastR.metrics[i] != null && lastR.metrics[i] < LOW }">{{ lastR.metrics[i] ?? '–' }}</b><em v-if="results.length > 1" :class="cls(delta(i))">{{ chg(delta(i)) }}</em></li>
          </ul>
          <p v-if="results.length > 1" class="db-cap">▲▼ 직전 회차와 비교</p>
        </section>
        </div>

        <!-- 구성 막대 + 반복해서 낮은 주제 -->
        <div class="db-two">
          <section class="db-card">
            <div class="db-ch"><div><b>분야별 심사위원</b></div></div>
            <table class="tbl db-ft db-c">
              <colgroup><col style="width:16%" /><col style="width:12%" /><col style="width:30%" /><col style="width:28%" /><col style="width:14%" /></colgroup>
              <thead><tr><th>분야</th><th>질문</th><th>우호도</th><th>직책</th><th>평균</th></tr></thead>
              <tbody :key="mode"><!-- 모드를 바꾸면 막대가 모두 같이 다시 채워짐 (위 추이 그래프처럼) -->
                <tr v-for="r in fields" :key="r.k">
                  <td><b>{{ r.k }}</b></td>
                  <td class="n">{{ r.q }}</td>
                  <td>
                    <div class="db-stk" :title="r.st.map((s) => `${s.k} ${s.n}`).join(' · ')"><i v-for="s in r.st" :key="s.code" :class="s.key" :style="{ flex: s.n }" /></div>
                    <small class="db-stt">{{ r.st.map((s) => `${s.k} ${s.n}`).join(' · ') }}</small>
                  </td>
                  <td class="db-rk">{{ r.ranks }}</td>
                  <td class="n" :class="{ lo: r.avg < LOW }">{{ r.avg ?? '-' }}</td>
                </tr>
              </tbody>
            </table>
          </section>
          <section class="db-card">
            <div class="db-ch"><div><b>반복해서 낮은 점수를 받은 주제</b></div></div>
            <table v-if="repeat.length" class="tbl db-c db-rep">
              <thead><tr><th>질문 주제</th><th>낮게 나온 횟수</th><th>낮은 지표</th></tr></thead>
              <tbody><tr v-for="r in repeat" :key="r.title"><td><b>{{ r.title }}</b><small>{{ r.who }}</small></td><td><span class="cntb">{{ r.asked }}회 중 {{ r.cnt }}회</span></td><td><span class="db-lows"><span v-for="(x, k) in r.low.split(' · ')" :key="x">{{ x }}<template v-if="k < r.low.split(' · ').length - 1"> ·</template></span></span></td></tr></tbody>
            </table>
            <p v-else class="mut db-none">아직 반복해서 낮은 주제가 없습니다.</p>
          </section>
        </div>

        <!-- 기록 -->
        <section class="db-card">
          <div class="db-ch"><div><b>{{ MODES[mode].label }} 기록</b></div></div>
          <div class="db-tw"><table class="tbl ht db-t db-c">
            <colgroup><col style="width:7%" /><col style="width:12%" /><col style="width:9%" /><col style="width:15%" /><col style="width:14%" /><col v-for="m in METRICS" :key="m" style="width:7%" /><col style="width:10%" /><col style="width:5%" /></colgroup>
            <thead><tr><th>회차</th><th>일시</th><th>진행 시간</th><th>분야</th><th>심사위원</th><th v-for="m in METRICS" :key="m">{{ m }}</th><th /><th /></tr></thead>
            <tbody>
              <tr v-for="r in [...allRes].reverse()" :key="r.no" @click="router.push(`/proposals/${p.id}/sessions/${r.no}`)">
                <td><b>{{ r.seq }}회차</b></td><td>{{ fmtMDHM(r.at) }}</td><td>{{ fmtDur(r.dur) }}</td>
                <td>{{ r.setup.cats.length ? r.setup.cats.join(' · ') : 'RFP 배점 기준' }}</td>
                <td><span class="db-seats" :title="r.setup.panel.map((j) => `${seatName(r.setup.panel, j)} · ${j.rank} · ${affinityOf(j).k}`).join('\n')">
                  <i v-for="j in r.setup.panel" :key="j.id || j.key" :class="affinityOf(j).key" />{{ r.setup.panel.length }}명</span></td>
                <td v-for="(v, i) in r.metrics" :key="i" class="n" :class="{ lo: v != null && v < LOW }">{{ v ?? '–' }}</td>
                <td @click.stop><PlayChip text="녹음" /></td>
                <td class="dl" aria-label="삭제" @click.stop="removing = r"><Icon n="x" :s="16" /></td>
              </tr>
            </tbody>
          </table></div>
        </section>
      </template>
    </div>

    <template #overlay>
      <Confirm v-if="removing" :title="`${sessLabel(removing)} 기록을 삭제할까요?`" icon="x" tone="red" danger ok="삭제" cancel="취소" @ok="doRemove" @cancel="removing = null">
        <p>보고서와 녹음이 함께 삭제됩니다.<br>삭제하면 되돌릴 수 없습니다.</p>
      </Confirm>
    </template>
  </AppShell>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, ui, getProposal, dday, fmtDate, fmtMDHM, fmtDur, nextSeq, openAdd, deleteSession, generating, toast, sessLabel, prepStep, openStart } from '../lib/store'
import { METRICS, TEMPLATES, judgeOf } from '../lib/templates'
import { sessionResult, LOW, meanOf, minScore, nn } from '../lib/scoring'
import { MODES, stanceCount, affinityOf, seatName } from '../lib/panel'
import AppShell from '../components/AppShell.vue'
import TrendChart from '../components/TrendChart.vue'
import PlayChip from '../components/PlayChip.vue'
import Confirm from '../components/Confirm.vue'
import BookmarkList from '../components/BookmarkList.vue'
import Icon from '../components/Icon.vue'

const route = useRoute()
const router = useRouter()
const COLORS = ['#7c5cff', '#3a8bf5', '#e0448f', '#22a565']
const p = computed(() => getProposal(route.params.id))
watchEffect(() => { if (!p.value) router.replace('/') })
const dd = computed(() => dday(p.value.date))
const gen = computed(() => generating(p.value))
const tpl = computed(() => TEMPLATES[p.value.template])
const others = computed(() => store.proposals.filter((x) => x.sessions.some((s) => s.report >= 100)))

// 모드: 주소의 ?mode= 를 따르고, 없으면 기록이 있는 쪽(최근 기록 모드)
const modeDone = (m) => p.value.sessions.filter((s) => s.mode === m && s.report >= 100)
const marksTab = computed(() => route.query.mode === 'marks')
const sideTab = computed(() => marksTab.value) // 연습 · 실전이 아닌 탭 (질문 평가 탭은 없앰 2026-11-20)
const mode = computed(() => (['practice', 'real'].includes(route.query.mode) ? route.query.mode : p.value?.sessions.filter((s) => s.report >= 100).at(-1)?.mode || 'practice'))
const setMode = (m) => router.replace({ query: { mode: m } })

const allRes = computed(() => modeDone(mode.value).map((s) => ({ ...s, ...sessionResult(p.value, s.no) })))
const results = allRes
const lastR = computed(() => allRes.value.at(-1))
const many = computed(() => results.value.length > 15) // 회차가 많으면 추이 그래프를 넓게
// 평균 점수(지표 4개, 10점 만점). 정확성 '해당 없음'(null)은 빼고 평균
const avg4 = (r) => { const m = meanOf(r.metrics); return m == null ? null : Math.round(m * 10) / 10 }
const lastAvg = computed(() => avg4(lastR.value))
// 비교 기준 = 직전 회차 (같은 모드)
const prevR = computed(() => results.value.at(-2))
const firstAvg = computed(() => avg4(prevR.value))
// 변화: ▲ 1 / ▼ 0.5 / 같음 (빼기 기호만 쓰면 '-1회차'처럼 읽혀서 화살표로)
const chg = (x) => { const v = Math.round(x * 10) / 10; return v === 0 ? '-' : `${v > 0 ? '▲' : '▼'} ${Math.abs(v)}` }
const signedN = (x) => { const v = Math.round(x * 10) / 10; return v === 0 ? '±0' : (v > 0 ? '+' : '') + v }
const cls = (d) => (d > 0 ? 'up' : d < 0 ? 'dn' : '')
// 둘 중 하나라도 '해당 없음'이면 비교하지 않음(0으로 표시)
const delta = (i) => { const a = lastR.value.metrics[i], b = prevR.value.metrics[i]; return a == null || b == null ? 0 : a - b }

// 그래프에 보일 지표: 오른쪽 점수 칸의 지표 이름을 눌러 고름(아무것도 안 고르면 4개 모두)
const picked = ref([])
const togglePick = (i) => (picked.value = picked.value.includes(i) ? picked.value.filter((x) => x !== i) : [...picked.value, i].sort())
const isShown = (i) => !picked.value.length || picked.value.includes(i)
const shownKey = computed(() => picked.value.join(''))
const series = computed(() => METRICS.map((m, i) => ({ label: m, color: COLORS[i], values: results.value.map((r) => r.metrics[i]) })).filter((_, i) => isShown(i)))
const xs = computed(() => results.value.map((r) => ({
  label: `${r.seq}회`, full: `${sessLabel(r)} · ${fmtMDHM(r.at)}`,
  sub: r.setup.cats.length ? `분야 ${r.setup.cats.join('·')}` : '',
})))
function spark(vs) {
  vs = nn(vs); if (!vs.length) return ''
  if (vs.length === 1) vs = [vs[0], vs[0]]
  const lo = Math.min(...vs) - 0.5, hi = Math.max(...vs) + 0.5
  return vs.map((v, i) => `${(i * 120) / (vs.length - 1)},${28 - ((v - lo) / (hi - lo)) * 26}`).join(' ')
}

// 분야별 심사위원: 그 분야 자리의 우호도 · 직책과 그 분야 질문의 평균 점수를 한 줄에
const avg1 = (xs) => (xs.length ? Math.round((xs.reduce((a, b) => a + b, 0) / xs.length) * 10) / 10 : null)
const fields = computed(() => {
  const keys = [...new Set([...tpl.value.judges.map((j) => j.key), ...allRes.value.flatMap((r) => r.setup.panel.map((j) => j.key))])]
  return keys.map((k) => {
    const seats = allRes.value.flatMap((r) => r.setup.panel.filter((j) => j.key === k))
    const qs = allRes.value.flatMap((r) => r.questions.filter((q) => q.judge === k))
    const rc = {}
    for (const j of seats) rc[j.rank] = (rc[j.rank] || 0) + 1
    return {
      k, q: qs.length,
      st: stanceCount(seats),
      ranks: Object.entries(rc).sort((a, b) => b[1] - a[1]).map(([r, n]) => (Object.keys(rc).length > 1 ? `${r} ${n}` : r)).join(' · ') || '-',
      avg: avg1(qs.map((q) => meanOf(q.scores))),
    }
  }).filter((r) => r.q || r.st.length)
})

// 반복해서 낮은 주제: 같은 질문이 나온 회차들 중 6점 미만이 2번 이상
const repeat = computed(() => {
  if (allRes.value.length < 2) return []
  return tpl.value.questions.map((q) => {
    const asked = allRes.value.map((r) => r.questions.find((x) => x.title === q.title)).filter(Boolean)
    const lows = asked.map((x) => x.scores).filter((sc) => minScore(sc) < LOW)
    const low = METRICS.filter((_, m) => lows.filter((sc) => sc[m] != null && sc[m] < LOW).length * 2 >= lows.length)
    return { title: q.title, who: `${judgeOf(tpl.value, q.judge).name} · ${q.item}`, asked: asked.length, cnt: lows.length, low: low.join(' · ') }
  }).filter((r) => r.cnt >= 2).sort((a, b) => b.cnt - a.cnt).slice(0, 4)
})

const pick = ref(false)
const close = () => (pick.value = false)
onMounted(() => document.addEventListener('click', close))
onBeforeUnmount(() => document.removeEventListener('click', close))
const removing = ref(null)
function doRemove() { deleteSession(p.value.id, removing.value.no); removing.value = null; toast('기록을 삭제했습니다.') }
function startNext() {
  if (p.value.run) return (ui.resume = p.value.id) // 이어서 하기 확인 창을 이 화면 위에
  if (gen.value) return toast('결과를 분석하는 중입니다. 잠시만 기다려 주세요.')
  openStart(p.value)
}
// 누적 보고서: 지금 보고 있는 모드만 정리
// 누적 보고서는 연습 · 실전을 한 문서에 함께 담습니다
const anyDone = computed(() => p.value.sessions.some((s) => s.report >= 100))
const print = () => router.push(`/proposals/${p.value.id}/summary`)
</script>

<style scoped>
/* 화면이 좁으면(창 반 나누기 + 왼쪽 목록 열림) 칸을 위아래로 - 본문 폭 기준(container query) */
.db-wrap { container-type: inline-size }
@container (max-width: 900px) {
  .db-top, .db-two { grid-template-columns: 1fr !important }
  .db-tw { overflow-x: auto }
  .db-tw > table { min-width: 940px }
}
/* 추이 그래프 옆에 최근 회차 점수 */
.db-top { display: grid; grid-template-columns: minmax(0, 1fr) 280px; gap: 16px; align-items: stretch; margin-bottom: 16px }
.db-top > .db-card { margin-bottom: 0 }
.db-score { display: flex; flex-direction: column }
.db-avg { margin: 4px 0 12px; padding: 14px 16px; border-radius: 12px; background: var(--pri); color: #fff; display: flex; flex-direction: column; gap: 2px }
.db-avg small { font-size: 12px; font-weight: 700; opacity: .85 }
.db-avg b { font-size: 34px; font-weight: 800; line-height: 1.1; font-variant-numeric: tabular-nums }
.db-avg em { font-style: normal; font-size: 12px; font-weight: 600; opacity: .9 }
.db-ms { list-style: none; display: flex; flex-direction: column; flex: 1 }
.db-ms li { flex: 1; display: grid; grid-template-columns: 1fr auto 52px; align-items: center; gap: 8px; padding: 8px 2px; border-top: 1px solid var(--line) } /* 지표 4칸은 같은 높이 */
.db-ms li:first-child { border-top: 0 }
.db-ms span { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 600; color: var(--ink2) }
.db-ms span i { width: 8px; height: 8px; border-radius: 50% }
.db-ms b { font-size: 18px; font-weight: 800; color: var(--ink); font-variant-numeric: tabular-nums }
.db-ms li.avg { flex: none; border-bottom: 1px solid var(--line2); padding-bottom: 10px }
.db-ms li.avg span { color: var(--ink); font-weight: 800 }
.db-ms li.avg b { font-size: 22px }
.db-cap { margin-top: 6px; font-size: 11.5px; color: var(--ink4) }
.db-ms li.avg + li { border-top: 0 }
.db-ms b.lo { color: var(--bad) }
.db-ms em { font-style: normal; font-size: 12px; font-weight: 700; color: var(--ink3) !important; text-align: right }
/* 변화 표시(▲▼ -)는 색 없이 같은 회색 */
.db-avg em.up { color: #c8ffe6 } .db-avg em.dn { color: #ffd0d8 }
/* 낮은 지표: 지표 이름은 줄 중간에서 끊지 않음(대응태도 한 덩어리) */
.db-lows { display: inline-flex; flex-wrap: wrap; justify-content: center; gap: 2px 5px }
.db-lows span { white-space: nowrap }
/* 기록 표: 칸 글자가 옆 칸으로 넘치지 않게 한 줄 + 말줄임 */
.db-t th, .db-t td { white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.db-tw { overflow-x: auto }
/* 표는 모두 가운데 정렬 (질문 주제처럼 긴 글만 왼쪽) */
.db-c { table-layout: fixed; width: 100% }
.db-c th, .db-c td, .db-c td.n { text-align: center !important }
.db-rep th:first-child, .db-rep td:first-child { text-align: left !important }
.db-c .db-stk { margin: 0 auto }
.db-tabs { display: flex; align-items: flex-end; gap: 4px; border-bottom: 1px solid var(--line); margin-bottom: 18px }
.db-tabs button { display: flex; align-items: center; gap: 7px; height: 40px; padding: 0 14px; border: 0; border-bottom: 2px solid transparent; margin-bottom: -1px; background: none; font: inherit; font-size: 14px; font-weight: 600; color: var(--ink3); cursor: pointer }
.db-tabs button:hover { color: var(--ink) }
.db-tabs button.on { color: var(--ink); border-bottom-color: var(--pri) }
.db-tabs em { font-style: normal; font-size: 11px; font-weight: 700; min-width: 20px; padding: 1px 6px; border-radius: 10px; background: var(--seg); color: var(--ink3) }
.db-tabs button.on em { background: var(--chip); color: var(--chipT) }
.db-tabn { margin-left: auto; padding-bottom: 10px; font-size: 12px; color: var(--ink4) }

.db-card { background: var(--card); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--sh); padding: 18px 20px; margin-bottom: 16px }
.db-ch { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 14px }
.db-ch b { display: block; font-size: 15px; font-weight: 700; color: var(--ink) }
.db-ch small { display: block; margin-top: 2px; font-size: 12px; color: var(--ink3) }
.db-tools { display: flex; align-items: center; gap: 8px }
.seg span { cursor: pointer }
.btn.sm { height: 30px; padding: 0 10px; font-size: 12px }
.db-lg { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 16px; margin-top: 6px; font-size: 12px; color: var(--ink2) }
.db-lg i { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 5px; vertical-align: -1px }
.db-lg span { transition: opacity .15s }
.db-lg span.off { opacity: .35 }
.db-mt { justify-self: start; display: inline-flex; align-items: center; gap: 6px; margin: -4px -8px; padding: 4px 8px; border: 0; border-radius: 7px; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink2); cursor: pointer }
.db-mt:hover { background: var(--soft) }
.db-mt.on { background: var(--chip); color: var(--chipT) }
.db-mt i { width: 8px; height: 8px; border-radius: 50% }
.db-lgn { margin-left: auto; color: var(--ink3) }
.db-lgn em { font-style: normal; font-size: 10px; font-weight: 700; padding: 0 5px; border-radius: 4px; background: var(--seg); color: var(--ink3); margin-right: 3px }
.db-lgn em.low { background: var(--okBg); color: var(--ok) } .db-lgn em.high { background: var(--badBg); color: var(--bad) }
.db-warn { display: flex; align-items: center; gap: 6px; margin-top: 12px; padding: 9px 12px; border-radius: 8px; background: var(--soft); font-size: 12px; color: var(--ink2) }
.db-warn b { color: var(--pri); cursor: pointer; text-decoration: underline; text-underline-offset: 2px }
.db-none { padding: 20px 0 }

.db-strip { padding: 14px 20px }
.db-sh { display: flex; align-items: baseline; gap: 10px; margin-bottom: 10px }
.db-sh b { font-size: 14px; color: var(--ink) }
.db-sh span { font-size: 12px; color: var(--ink3) }
.db-cells { display: grid; grid-template-columns: repeat(5, 1fr) }
.db-cell { display: flex; align-items: baseline; gap: 8px; padding: 2px 16px; border-left: 1px solid var(--line) }
.db-cell:first-child { border-left: 0; padding-left: 0 }
.db-cell small { font-size: 12px; font-weight: 600; color: var(--ink2); display: inline-flex; align-items: center; gap: 5px; white-space: nowrap }
.db-cell small i { width: 8px; height: 8px; border-radius: 50% }
.db-cell b { font-size: 20px; font-weight: 800; color: var(--ink); font-variant-numeric: tabular-nums }
.db-cell b.lo { color: var(--bad) }
.db-cell.main b { color: var(--pri) }
.db-cell em { font-style: normal; font-size: 12px; font-weight: 700; color: var(--ink3) }
.db-cell em.up { color: var(--ok) } .db-cell em.dn { color: var(--bad) }
.db-kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 16px }
.db-kpi { background: var(--card); border: 1px solid var(--line); border-radius: 12px; box-shadow: var(--sh); padding: 14px 16px 10px; display: flex; flex-direction: column }
.db-kpi > small { font-size: 12px; font-weight: 700; color: var(--ink2) }
.db-kv { display: flex; align-items: baseline; gap: 8px; margin-top: 4px }
.db-kv b { font-size: 26px; font-weight: 800; color: var(--ink); font-variant-numeric: tabular-nums; letter-spacing: -.02em }
.db-kv b.lo { color: var(--bad) }
.db-kv em { font-style: normal; font-size: 12px; font-weight: 700; color: var(--ink3) }
.db-kv em.up { color: var(--ok) } .db-kv em.dn { color: var(--bad) }
.db-kc { font-size: 11px; color: var(--ink4) }
.db-sp { width: 100%; height: 30px; margin-top: 8px; overflow: visible }
.db-spl { stroke-dasharray: 1; stroke-dashoffset: 1; animation: sp 1s .2s cubic-bezier(.5, 0, .2, 1) forwards }
@keyframes sp { to { stroke-dashoffset: 0 } }

.db-two { display: grid; grid-template-columns: 1fr 1fr; gap: 16px }
/* 회차가 많을 때: 추이 그래프 한 줄 전체, 최근 점수는 아래에 가로로 5칸 */
.db-top.many { grid-template-columns: minmax(0, 1fr) }
.db-top.many .db-ms { flex-direction: row }
.db-top.many .db-ms li, .db-top.many .db-ms li.avg { flex: 1; grid-template-columns: 1fr; justify-items: center; gap: 4px; padding: 6px 8px; border: 0; border-left: 1px solid var(--line) }
.db-top.many .db-ms li:first-child { border-left: 0 }
.db-top.many .db-mt { justify-self: center }
.db-bar + .db-bar { margin-top: 18px }
.db-bh { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 8px }
.db-bh b { font-size: 13px; color: var(--ink) } .db-bh small { font-size: 12px; color: var(--ink3) }
.db-stack { display: flex; height: 12px; border-radius: 6px; overflow: hidden; gap: 2px; background: var(--seg) }
.db-stack i { display: block; height: 100%; transform-origin: left; animation: grow .8s cubic-bezier(.5, 0, .2, 1) both }
@keyframes grow { from { transform: scaleX(0) } }
.db-stack i.friendly, .db-bl i.friendly { background: #16924f } .db-stack i.neutral, .db-bl i.neutral { background: #8a8aa3 } .db-stack i.hostile, .db-bl i.hostile { background: #d92d4b }
.db-bl { display: flex; flex-wrap: wrap; gap: 4px 14px; margin-top: 8px; font-size: 12px; color: var(--ink2) }
.db-bl i { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 5px }
.db-bl b { margin-left: 2px } .db-bl small { color: var(--ink4); margin-left: 4px }

.db-ft td { vertical-align: middle }
.db-stk { display: flex; gap: 2px; height: 8px; width: 120px; border-radius: 4px; overflow: hidden; background: var(--seg) }
.db-stk i { display: block; transform-origin: left; animation: grow .8s cubic-bezier(.5, 0, .2, 1) both }
.db-stk i.friendly { background: #16924f } .db-stk i.neutral { background: #8a8aa3 } .db-stk i.hostile { background: #d92d4b }
.db-stt { display: block; margin-top: 3px; font-size: 11px; color: var(--ink3) }
.db-rk { font-size: 12px; color: var(--ink2) }
.db-seats { display: inline-flex; align-items: center; gap: 3px; font-size: 12px; color: var(--ink2); cursor: help }
.db-seats i { width: 8px; height: 8px; border-radius: 50% }
.db-seats i.friendly { background: #16924f } .db-seats i.neutral { background: #8a8aa3 } .db-seats i.hostile { background: #d92d4b }
.db-seats i:last-of-type { margin-right: 4px }
.db-t tbody tr { cursor: pointer }
.db-t tbody tr:hover { background: var(--soft) }
.db-int { font-size: 11px; font-weight: 700; padding: 1px 7px; border-radius: 5px; background: var(--seg); color: var(--ink2) }
.db-int.low { background: var(--okBg); color: var(--ok) } .db-int.high { background: var(--badBg); color: var(--bad) }
.db-empty { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 70px 20px; background: var(--card); border: 1px solid var(--line); border-radius: 14px; text-align: center }
.db-empty b { font-size: 16px; color: var(--ink) }
.db-empty p { font-size: 13px; color: var(--ink3); margin-bottom: 8px }
.hm-ei { width: 52px; height: 52px; border-radius: 50%; background: var(--chip); color: var(--chipT); display: flex; align-items: center; justify-content: center; margin-bottom: 4px }
</style>
