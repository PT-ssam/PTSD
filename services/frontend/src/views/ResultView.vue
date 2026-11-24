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
          <button class="btn pri" @click="openStart(p)">{{ prepStep(p) === 'gen' ? `질문 생성 중 ${p.prep.progress}%` : '심사 시작' }}<Icon n="right" :s="15" /></button>
        </div>
      </div>

      <!-- 이번 회차 점수: 한 상자 안에 지표 4개(한 줄 띠) → RFP 평가 항목 표 -->
      <div class="card rs-sum">
        <div class="ct"><b>이번 회차 점수</b><span>10점 만점<template v-if="prev"> · ▲▼ 직전 회차와 비교</template></span></div>
        <div class="rs-mets">
          <!-- 누르면 그 지표의 1~10점 채점 기준 -->
          <button v-for="(v, i) in res.metrics" :key="i" type="button" class="rs-m" :class="{ lo: i === lowIdx }" :title="`${METRICS[i]} 채점 기준 보기`" @click="rubric = { m: i, v }">
            <span>{{ METRICS[i] }}</span>
            <b>{{ v ?? '–' }}</b>
            <em v-if="prev && v != null && prev.metrics[i] != null">{{ v > prev.metrics[i] ? `▲ ${v - prev.metrics[i]}` : v < prev.metrics[i] ? `▼ ${prev.metrics[i] - v}` : '-' }}</em>
          </button>
        </div>
        <table class="rs-it">
            <thead><tr><th>RFP 평가 항목</th><th>배점</th><th>질문</th><th>점수</th><th>가장 낮은 지표</th></tr></thead>
            <tbody>
              <tr v-for="it in res.items.filter((x) => x.count)" :key="it.name"><!-- 이번 회차에 질문이 나온 항목만 -->
                <td class="nm">{{ it.name }}</td>
                <td>{{ it.pts }}점</td>
                <td>{{ it.count }}개</td>
                <template v-if="it.scores">
                  <td><b class="sc" :class="heat(itemAvg(it))">{{ itemAvg(it) }}</b></td>
                  <td :class="{ bad: minScore(it.scores) < LOW }">{{ minScore(it.scores) }} ({{ METRICS[minIdx(it.scores)] }})</td>
                </template>
                <td v-else colspan="2" class="mut">질문 없음</td>
              </tr>
            </tbody>
          </table>
        <div v-if="weakItem" class="wkb"><Icon n="alert" :s="15" /><span><b>{{ weakItem.name }}</b> 항목의 {{ weakText }}{{ ro(weakText) }} 이번 회차에서 가장 약합니다.</span></div>
      </div>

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
        <div style="display:flex;gap:6px;margin-top:12px"><span class="chip">RFP · {{ srcQ.item }} ({{ itemPts(srcQ.item) }}점)</span><span class="bdg">Q{{ srcQ.no }} 근거</span></div>
      </Modal>
    </template>
  </AppShell>
</template>

<script setup>
import { difficulty, LEVELS } from '../lib/difficulty'
import { computed, ref, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getProposal, dday, nextSeq, openAdd, prepStep, openStart, isMarked, toggleMark, qRate } from '../lib/store'
import { MODES } from '../lib/panel'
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
const weakText = computed(() => {
  const sc = weakItem.value.scores
  const idx = [0, 1, 2, 3].filter((i) => sc[i] != null).sort((a, b) => sc[a] - sc[b]).slice(0, 2).sort((a, b) => a - b)
  return idx.map((i) => `${METRICS[i]} ${sc[i]}`).join(', ')
})
const itemAvg = (it) => Math.round(meanOf(it.scores) * 10) / 10
const hhmm = (ts) => { const d = new Date(ts); return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` }
const print = () => router.push(`/proposals/${p.value.id}/sessions/${s.value.no}/pdf`)
// 숫자 뒤 조사: 3·6·10은 '으로', 나머지는 '로'
const ro = (t) => ('036'.includes(t.at(-1)) ? '으로' : '로')
</script>

<style scoped>
.rs-sum { margin-bottom: 0 }
/* 지표 4개: 같은 폭 네 칸, 칸 사이 세로선. 이름 · 점수 · 변화가 한 줄 */
.rs-mets { display: grid; grid-template-columns: repeat(4, 1fr); border: 1px solid var(--line); border-radius: 12px; overflow: hidden }
.rs-m { display: flex; align-items: baseline; justify-content: center; gap: 10px; padding: 8px 10px; border: 0; border-left: 1px solid var(--line); background: none; font: inherit; color: inherit; cursor: pointer }
.rs-m:hover span { color: var(--pri); text-decoration: underline } /* 눌러서 채점 기준 보기 */
.rs-m:first-child { border-left: 0 }
.rs-m span { font-size: 13px; font-weight: 600; color: var(--ink2) }
.rs-m b { font-size: 20px; font-weight: 800; color: var(--ink); font-variant-numeric: tabular-nums }
.rs-m em { font-style: normal; font-size: 12px; font-weight: 700; color: var(--ink3); min-width: 26px }
.rs-m.lo { background: var(--badBg) } .rs-m.lo span, .rs-m.lo b { color: var(--bad) }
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
.rs-cap { margin-top: 6px; font-size: 11.5px; color: var(--ink4) }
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
