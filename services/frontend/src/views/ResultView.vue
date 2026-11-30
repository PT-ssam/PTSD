<template>
  <AppShell nav="대시보드" :active="p?.id" @add="openAdd()">
    <template v-if="p && s && res">
      <div class="mh">
        <div>
          <h1>{{ p.name }}<span v-if="p.date" class="bdg" :class="{ bad: dd.n <= 3 && dd.n >= 0 }">{{ dd.label }}</span></h1>
          <p><span class="mdb" :class="s.mode">{{ MODES[s.mode].label }}</span>{{ s.seq }}회차 결과 · {{ fmtFull(s.at) }} {{ hhmm(s.at) }}</p>
        </div>
        <div class="mhr">
          <button class="btn" @click="print"><Icon n="pdf" :s="15" />{{ s.seq }}회차 보고서</button>
          <button class="btn pri" @click="openStart(p)">{{ prepStep(p) === 'gen' ? genLabel(p) : '심사 시작' }}<Icon n="right" :s="15" /></button>
        </div>
      </div>

      <!-- 카드 세 개: 이번 회차 점수 · RFP 평가 항목 · 심사위원 구성. 위원이 7명 이상이면 심사위원 카드는 아래 줄 전체 폭(여러 칸) -->
      <div class="rs-cards" :class="{ many: judges.length > 6 }">
        <section class="card rs-c">
          <div class="ct"><b>이번 회차 점수</b><span>10점 만점</span></div>
          <ul class="rs-mets">
            <li v-for="(v, i) in res.metrics" :key="i" :class="{ lo: i === lowIdx }">
              <button type="button" :title="`${METRICS[i]} 채점 기준 보기`" @click="rubric = { m: i, v }">{{ METRICS[i] }}</button>
              <b>{{ v ?? '–' }}</b>
              <em v-if="prev && v != null && prev.metrics[i] != null" :class="v > prev.metrics[i] ? 'up' : v < prev.metrics[i] ? 'dn' : ''" :title="`직전 회차 ${prev.metrics[i]}`">{{ v > prev.metrics[i] ? `▲${v - prev.metrics[i]}` : v < prev.metrics[i] ? `▼${prev.metrics[i] - v}` : '-' }}</em>
              <em v-else />
            </li>
          </ul>
        </section>
        <section class="card rs-c">
          <div class="ct"><b>RFP 평가 항목</b><span>배점 · 득점</span></div>
          <table class="rs-it2">
            <colgroup><col /><col style="width:56px" /><col style="width:64px" /></colgroup>
            <tbody>
              <tr v-for="it in itemBars" :key="it.name">
                <td><div class="nm"><b :title="it.name">{{ it.name }}</b><span class="chip-m" :class="{ bad: it.min < LOW }">{{ METRICS[it.minI] }} {{ it.min }}</span></div></td>
                <td>{{ it.pts }}</td>
                <td><b :class="{ bad: it.avg < LOW }">{{ it.got.toFixed(1) }}</b></td>
              </tr>
            </tbody>
          </table>
        </section>
        <section class="card rs-c rs-jd">
          <div class="ct"><b>심사위원 구성</b><span>{{ judges.length }}명</span></div>
          <ul>
            <li v-for="j in judges" :key="j.id" :title="`우호도 ${affinityOf(j).k}`">
              <i class="sdot" :class="affinityOf(j).key" />
              <b>{{ j.key }} 위원</b>
              <small>{{ [j.sub || '분야 전체', j.rank].join(' · ') }}</small>
            </li>
          </ul>
          <p class="rs-lg"><span><i class="sdot friendly" />우호</span><span><i class="sdot neutral" />중립</span><span><i class="sdot hostile" />공격</span></p>
        </section>
      </div>
      <div v-if="weakItem" class="wkb rs-wk"><Icon n="alert" :s="15" /><span>가장 약한 항목</span><b>{{ weakItem.name }}</b><span v-for="w in weakMs" :key="w.i" class="chip-m bad">{{ METRICS[w.i] }} {{ w.v }}</span></div>

      <div class="qsh"><h2>질문 {{ res.counts.q }}개</h2><span>꼬리질문 {{ res.counts.tail }}개 · 끼어들기 {{ res.counts.intr }}회</span><div class="rs-sort"><SelectBox v-model="qSort" :options="qSorts" /></div></div>
      <!-- 낮은 점수 순 · 질문 순 모두 닫힌 목록으로 시작 -->
      <div class="card">
        <template v-for="q in list" :key="q.no">
          <div class="qr" :class="{ open: openNo === q.no }" @click="openNo = openNo === q.no ? null : q.no">
            <span class="qn">Q{{ q.no }}</span><span class="qw">{{ judgeOf(tpl, q.judge).name }}</span><p><span v-if="q.tail" class="qtag">(꼬리질문)</span><span v-if="q.intr" class="qtag">(끼어들기)</span>{{ q.text }}<Icon v-if="qRate(p, q.title)" :n="qRate(p, q.title).v === 'up' ? 'thumbup' : 'thumbdown'" :s="13" class="qrt" :class="qRate(p, q.title).v" /></p>
            <ScoreChips :scores="q.scores" /><button class="bm" :class="{ on: isMarked(p, q.title) }" :aria-label="isMarked(p, q.title) ? '북마크 빼기' : '북마크'" @click.stop="toggleMark(p, q.title, s.no)"><Icon n="bookmark" :s="16" /></button><span class="ex"><Icon n="down" :s="16" /></span>
          </div>
          <div v-if="openNo === q.no" class="qd"><QDetail :q="q" :tpl="tpl" :seats="res.setup.panel" :p="p" :sno="s.no" @source="src = $event; srcQ = q" @rubric="rubric = $event" /></div>
        </template>
      </div>
    </template>

    <template #overlay>
      <RubricModal v-if="rubric" :m="rubric.m" :v="rubric.v" @close="rubric = null" />
      <Modal v-if="src" :title="`${src.file} · ${src.page}쪽`" :sub="`RFP · ${srcQ.item} (${itemPts(srcQ.item)}점)`" :width="660" body-class="src" @close="src = null">
        <div class="pg">
          <h4>{{ src.source.h }}</h4>
          <p>{{ src.source.before }}</p>
          <p><mark>{{ src.quote }}</mark></p>
          <p>{{ src.source.after }}</p>
        </div>
      </Modal>
    </template>
  </AppShell>
</template>

<script setup>
import { difficulty, LEVELS } from '../lib/difficulty'
import { computed, ref, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getProposal, dday, nextSeq, openAdd, prepStep, genLabel, openStart, isMarked, toggleMark, qRate } from '../lib/store'
import { MODES, faceSvg, affinityOf } from '../lib/panel'
import { TEMPLATES, METRICS, judgeOf } from '../lib/templates'
import { sessionResult, heat, LOW, meanOf, minScore, minIdx } from '../lib/scoring'
import { fmtFull, durText } from '../lib/format'
import AppShell from '../components/AppShell.vue'
import SelectBox from '../components/SelectBox.vue'
import QDetail from '../components/QDetail.vue'
import ScoreChips from '../components/ScoreChips.vue'
import Modal from '../components/Modal.vue'
import Icon from '../components/Icon.vue'
import RubricModal from '../components/RubricModal.vue'

const route = useRoute()
const router = useRouter()
const p = computed(() => getProposal(route.params.id))
const s = computed(() => p.value?.sessions.find((x) => x.no === +route.params.no))
watchEffect(() => {
  if (!p.value || !s.value) router.replace('/')
  else if (s.value.report < 100) router.replace(`/proposals/${p.value.id}/report`)
})
const tpl = computed(() => TEMPLATES[p.value.template])
const dd = computed(() => dday(p.value.date))
const res = computed(() => s.value && s.value.report >= 100 && sessionResult(p.value, s.value.no))
// 같은 모드의 바로 전 회차와 비교
const prevS = computed(() => p.value.sessions.filter((x) => x.mode === s.value.mode && x.no < s.value.no && x.report >= 100).at(-1))
const prevNo = computed(() => prevS.value?.seq)
const prev = computed(() => prevS.value && sessionResult(p.value, prevS.value.no))
const lowIdx = computed(() => minIdx(res.value.metrics))
// 질문 정렬 (홈의 정렬 상자와 같은 모양)
const qSorts = [{ v: 'low', t: '낮은 점수 순' }, { v: 'no', t: '질문 순' }]
const qSort = ref('low')
const list = computed(() => (qSort.value === 'low' ? res.value.ordered : [...res.value.questions].sort((a, b) => a.no - b.no)))
// 질문 난이도 개수 (가상 기준: lib/difficulty.js)
const diffCount = computed(() => LEVELS.map((l, i) => `${l.label} ${res.value.ordered.filter((q) => difficulty(q).lv === i).length}`).join(' · '))
const openNo = ref(null)
const src = ref(null)
const srcQ = ref(null) // 근거 원문을 연 질문
const rubric = ref(null) // 채점 기준 보기 { m: 지표, v: 점수 }
const itemPts = (name) => tpl.value.items.find((i) => i.name === name)?.pts

const weakItem = computed(() => {
  const xs = res.value.items.filter((i) => i.scores)
  return xs.sort((a, b) => meanOf(a.scores) - meanOf(b.scores))[0]
})
const weakMs = computed(() => { const sc = weakItem.value.scores; return [0, 1, 2, 3].filter((i) => sc[i] != null).sort((a, b) => sc[a] - sc[b]).slice(0, 2).sort((a, b) => a - b).map((i) => ({ i, v: sc[i] })) })
const itemAvg = (it) => Math.round(meanOf(it.scores) * 10) / 10
// 배점 대비 득점: 항목 평균(10점 만점)을 배점으로 환산. 많이 잃은 항목부터
const itemBars = computed(() => res.value.items.filter((x) => x.count && x.scores).map((it) => {
  const avg = itemAvg(it)
  return { name: it.name, pts: it.pts, count: it.count, avg, got: (it.pts * avg) / 10, min: minScore(it.scores), minI: minIdx(it.scores) }
}).sort((a, b) => (b.pts - b.got) - (a.pts - a.got)))
// 이 회차에 참여한 심사위원 (연습에서 일부만 골랐으면 고른 위원만)
const judges = computed(() => res.value.setup.panel)
const hhmm = (ts) => { const d = new Date(ts); return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` }
const print = () => router.push(`/proposals/${p.value.id}/sessions/${s.value.no}/pdf`)
// 숫자 뒤 조사: 3·6·10은 '으로', 나머지는 '로'
const ro = (t) => ('036'.includes(t.at(-1)) ? '으로' : '로')
</script>

<style scoped>
.rs-sum { margin-bottom: 0 }
.rs-cards { display: grid; grid-template-columns: 210px minmax(0, 1fr) 300px; gap: 16px; align-items: stretch }
.rs-cards.many { grid-template-columns: 210px minmax(0, 1fr) }
.rs-cards.many .rs-jd { grid-column: 1 / -1 }
.rs-c { min-width: 0; margin: 0; display: flex; flex-direction: column }
.rs-c .ct { margin-bottom: 8px }
/* 지표 4개 */
.rs-mets { flex: 1; list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column } /* 카드 높이에 맞춰 네 줄이 고르게 나눠 가짐 */
.rs-mets li { flex: 1; min-height: 40px; display: grid; grid-template-columns: minmax(0, 1fr) 26px 32px; align-items: center; gap: 4px; border-top: 1px solid var(--line) }
.rs-mets button { padding: 0; border: 0; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink2); text-align: left; cursor: pointer }
.rs-mets button:hover { color: var(--pri); text-decoration: underline }
.rs-mets b { font-size: 16px; font-weight: 800; color: var(--ink); text-align: right; font-variant-numeric: tabular-nums }
.rs-mets em { font-style: normal; font-size: 11.5px; font-weight: 700; color: var(--ink3); text-align: right } .rs-mets em.up { color: var(--ok) } .rs-mets em.dn { color: var(--bad) }
.rs-mets li.lo button, .rs-mets li.lo b { color: var(--bad) }
/* 심사위원: 글자만 + 우호도는 색 점 (아래 범례) */
.rs-jd ul { flex: 1; list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column } /* 카드 높이에 맞춰 줄이 고르게 늘어남 */
.rs-cards.many .rs-jd ul { flex: none; display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); column-gap: 24px }
.rs-jd li { flex: 1; min-height: 40px; display: grid; grid-template-columns: 9px auto minmax(0, 1fr); align-items: center; gap: 8px; border-top: 1px solid var(--line) }
.rs-jd li b { font-size: 13px; color: var(--ink); white-space: nowrap }
.rs-jd li small { min-width: 0; font-size: 12px; color: var(--ink3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.sdot { display: block; flex: none; width: 9px; height: 9px; padding: 0; border-radius: 50%; background: var(--ink4) } /* 우호도 점: 늘 동그라미 (다른 .st 규칙과 겹치지 않게 이름 따로) */
.sdot.friendly { background: var(--ok) } .sdot.hostile { background: var(--bad) }
.rs-lg { margin: 10px 0 0; display: flex; gap: 12px; font-size: 11.5px; color: var(--ink3) }
.rs-lg span { display: inline-flex; align-items: center; gap: 5px }
.rs-wk { margin-top: 12px }
/* RFP 표도 카드 높이를 채움: 남는 높이를 줄마다 고르게 */
.rs-c .rs-it2 { flex: 1; height: 100% }
/* 지표 4개: 숫자 카드 2×2 */
.rs-mc { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px }
.rs-mc button { display: flex; flex-direction: column; align-items: flex-start; gap: 2px; padding: 12px 14px; border: 1px solid var(--line); border-radius: 12px; background: var(--soft); font: inherit; color: inherit; text-align: left; cursor: pointer }
.rs-mc button:hover { border-color: var(--line2) } .rs-mc button:hover span { color: var(--pri); text-decoration: underline }
.rs-mc span { font-size: 12.5px; font-weight: 700; color: var(--ink2) }
.rs-mc b { font-size: 26px; font-weight: 800; color: var(--ink); font-variant-numeric: tabular-nums; line-height: 1.2 }
.rs-mc em { font-style: normal; font-size: 12px; font-weight: 700; color: var(--ink3) } .rs-mc em.up { color: var(--ok) } .rs-mc em.dn { color: var(--bad) }
.rs-mc button.lo { border-color: var(--badLn); background: var(--badBg) } .rs-mc button.lo span, .rs-mc button.lo b { color: var(--bad) }
/* RFP 항목: 배점 · 득점 · 감점 표 (감점이 큰 항목부터) */
.rs-it2 { width: 100%; border-collapse: collapse; table-layout: fixed }
.rs-it2 th { height: 26px; padding: 0 8px 6px; font-size: 12px; font-weight: 600; color: var(--ink3); text-align: right; border-bottom: 1px solid var(--line) }
.rs-it2 th:first-child { text-align: left; width: 64% }
.rs-it2 td { height: 40px; padding: 0 8px; border-top: 1px solid var(--line); text-align: right; font-size: 13.5px; color: var(--ink2); font-variant-numeric: tabular-nums }
.rs-it2 td:first-child { text-align: left }
.rs-it2 td .nm { display: flex; align-items: center; gap: 8px; min-width: 0 } /* 칸 자체는 표 칸으로 두고 안쪽만 가로 배치 (그래야 줄 높이가 늘어남) */
.rs-it2 td .nm b { font-size: 13.5px; color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.rs-it2 td b { font-weight: 800; color: var(--ink) } .rs-it2 td b.bad, .rs-it2 td.loss.bad { color: var(--bad) }
.rs-it2 td.loss { font-weight: 800; color: var(--ink2) }
.rs-it2 tbody tr:last-child td { border-bottom: 0 }
.chip-m { display: inline-flex; align-items: center; height: 20px; padding: 0 7px; border-radius: 6px; background: var(--seg); color: var(--ink2); font-size: 11.5px; font-weight: 700; white-space: nowrap }
.chip-m.bad { background: var(--badBg); color: var(--bad) }
.wkb .chip-m { background: var(--card) } /* 빨간 띠 안에서는 흰 칩 */
/* RFP 항목: 배점 대비 득점 막대 */
@media (max-width: 1200px) { .rs-cards { grid-template-columns: 210px minmax(0, 1fr) } .rs-jd { grid-column: 1 / -1 } .rs-jd ul { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); column-gap: 24px } }
@media (max-width: 760px) { .rs-cards { grid-template-columns: 1fr } }
/* 나머지 질문 줄: 칸 위치를 모든 줄에서 같게 */
.qr { display: grid !important; grid-template-columns: 34px 84px minmax(0, 1fr) auto 30px 18px; /* 평가 항목 칩 · 재생 버튼은 빼고(재생은 펼치면 있음) 남는 폭은 질문 글에 */ align-items: center; column-gap: 10px }
.qr .qi { justify-self: start; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
.qtag { font-size: 12px; font-weight: 700; color: var(--pri); margin-right: 6px; white-space: nowrap }
/* 지표 칩은 점수가 한 자리든 두 자리든 같은 폭 */
.qr :deep(.sc4 span), .qh :deep(.sc4 span) { display: inline-block; width: 82px; text-align: center; font-variant-numeric: tabular-nums }
.qr :deep(.sc4) { justify-self: start }
/* 지표 점수 상자: 아래 빈칸 없이 줄 간격을 늘려 채움 */
.rs-ms { display: flex; flex-direction: column }
.rs-ms ul { flex: 1; display: flex; flex-direction: column; justify-content: space-around }
.rs-top { display: grid; grid-template-columns: minmax(300px, 2fr) minmax(0, 3fr); gap: 16px; align-items: stretch }
.rs-top > .card { margin: 0 }
.rs-ms ul { list-style: none }
.rs-ms li { display: grid; grid-template-columns: 1fr auto 52px; align-items: baseline; gap: 8px; padding: 10px 2px; border-top: 1px solid var(--line) }
.rs-ms li:first-child { border-top: 0 }
.rs-ms li span { font-size: 13px; font-weight: 600; color: var(--ink2) }
.rs-ms li b { font-size: 18px; font-weight: 800; color: var(--ink); font-variant-numeric: tabular-nums }
.rs-ms li.lo b, .rs-ms li.lo span { color: var(--bad) }
.rs-ms li em { font-style: normal; font-size: 12px; font-weight: 700; color: var(--ink3); text-align: right }
/* 변화 표시는 색 없이 같은 회색 */
.rs-hm { table-layout: fixed; width: 100% }
.qr :deep(.play) { justify-self: center; padding: 0; width: 28px; height: 28px; justify-content: center; font-size: 0; gap: 0 } /* 재생은 아이콘만 가운데 */
.rs-it { margin-top: 18px; width: 100%; border-collapse: collapse; table-layout: fixed }
.rs-it th { font-size: 12px; font-weight: 600; color: var(--ink3); padding: 0 6px 8px; text-align: center }
.rs-it td { padding: 10px 6px; border-top: 1px solid var(--line); text-align: center; font-size: 13.5px; color: var(--ink2) }
.rs-it th:first-child, .rs-it td.nm { text-align: left; width: 32% }
.rs-it td.nm { font-weight: 700; color: var(--ink) }
.rs-it td.bad { color: var(--bad); font-weight: 700 }
.rs-it .sc { display: inline-block; min-width: 44px; padding: 3px 8px; border-radius: 6px; font-size: 14px; font-variant-numeric: tabular-nums }
@media (max-width: 1180px) { .rs-top { grid-template-columns: 1fr } }
/* 질문 북마크: 누르면 보라색으로 채워짐 */
.bm { flex: none; width: 30px; height: 30px; margin-left: 6px; border: 0; border-radius: 8px; background: none; color: var(--ink4); cursor: pointer; display: inline-flex; align-items: center; justify-content: center }
.bm:hover { background: var(--seg); color: var(--ink2) }
.bm.on { color: var(--pri) }
.bm.on :deep(svg) { fill: currentColor }
.dfc { flex: none; display: inline-flex; align-items: center; height: 20px; padding: 0 8px; border-radius: 10px; font-size: 11.5px; font-weight: 700; margin-right: 6px; cursor: help }
.dfc.easy { background: #e6f4ea; color: #137333 }
.dfc.mid { background: #fef7e0; color: #b06000 }
.dfc.hard { background: #fce8e6; color: #c5221f }
.qsh { align-items: center !important }
.rs-sort { margin-left: auto; width: 140px; flex: none }
.qrt { margin-left: 6px; vertical-align: -2px }
.qrt.up { color: var(--ok) } .qrt.down { color: var(--bad) }
</style>
