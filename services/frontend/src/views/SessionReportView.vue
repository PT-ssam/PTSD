<!-- 회차 보고서 (회차 결과 화면에서). 이 회차 하나를 혼자 다시 보는 문서:
     평균 점수(지표 4개, 10점 만점) → 항목별 점수 → 위원별 → 답변 습관 → 질문마다 질문 · 내 답변 · 피드백 · 모범 답안 · 근거.
     여러 회차를 묶어 '준비가 어디까지 됐는지' 공유하는 건 대시보드의 누적 보고서. -->
<template>
  <div v-if="p && s && res" class="rp-wrap">
    <div class="rp-bar no-print">
      <button class="rp-btn" @click="router.back()">이전</button>
      <span class="rp-hint">인쇄 창에서 '대상: PDF로 저장'</span>
      <button class="rp-btn pri" @click="print">PDF로 저장</button>
    </div>

    <article class="rp">
      <header class="rp-hd">
        <div>
          <p class="rp-kind">PTSD 회차 보고서</p>
          <h1>{{ p.name }}</h1>
          <p class="rp-sub">{{ MODES[s.mode].long }} {{ s.seq }}회차</p>
        </div>
        <table class="rp-meta">
          <tr><th>발표 예정일</th><td>{{ p.date ? fmtDate(p.date) : '미정' }} ({{ dd.label }})</td></tr>
          <tr><th>진행 일시</th><td>{{ fmtMDHM(s.at) }} · {{ fmtDur(s.dur) }}</td></tr>
          <tr><th>질문</th><td>{{ res.counts.q }}개 · 꼬리 {{ res.counts.tail }} · 끼어들기 {{ res.counts.intr }}</td></tr>
          <tr><th>연습자</th><td>{{ store.user?.name }}<template v-if="store.user?.dept"> ({{ store.user.dept }})</template></td></tr>
        </table>
      </header>

      <!-- 1. 종합 -->
      <section>
        <h2><i>1</i>이번 회차 점수</h2>
        <div class="rp-top">
          <div class="rp-total">
            <span>평균 점수</span>
            <b>{{ total }}<small>/10</small></b>
            <em v-if="prev" :class="cls(total - prevTotal)">{{ MODES[s.mode].label }} {{ prevS.seq }}회차 대비 {{ signed(total - prevTotal) }}</em>
          </div>
          <div class="rp-kpis">
            <div v-for="(m, i) in METRICS" :key="m" class="rp-kpi" :class="{ lo: res.metrics[i] < LOW }">
              <span>{{ m }}</span>
              <b>{{ res.metrics[i] }}<small>/10</small></b>
              <em v-if="prev" :class="cls(res.metrics[i] - prev.metrics[i])">{{ signed(res.metrics[i] - prev.metrics[i]) }}</em>
            </div>
          </div>
        </div>
        <div class="rp-two gap">
          <div class="rp-box ok">
            <b>잘한 점</b>
            <ol><li v-for="q in good" :key="q.no">{{ q.title }} <small>· {{ q.item }} · 평균 {{ avgOf(q.scores) }}</small></li></ol>
          </div>
          <div class="rp-box bad">
            <b>고칠 점</b>
            <ol><li v-for="q in bad" :key="q.no">{{ q.title }} <small>· {{ lowMetric(q) }} {{ Math.min(...q.scores) }}점</small></li></ol>
          </div>
        </div>
      </section>

      <!-- 2. RFP 항목별 -->
      <section>
        <h2><i>2</i>RFP 평가 항목별 점수 <small>배점 순 · 10점 만점</small></h2>
        <table class="rp-t ctr">
          <thead><tr><th>평가 항목</th><th>배점</th><th>질문</th><th v-for="m in METRICS" :key="m">{{ m }}</th><th>평균</th></tr></thead>
          <tbody>
            <tr v-for="it in items" :key="it.name">
              <td class="b">{{ it.name }}</td><td class="n">{{ it.pts }}점</td><td class="n">{{ it.count }}개</td>
              <template v-if="it.scores">
                <td v-for="(v, i) in it.scores" :key="i" class="n" :class="heatCls(v)">{{ v }}</td>
                <td class="n b" :class="heatCls(avgOf(it.scores))">{{ avgOf(it.scores) }}</td>
              </template>
              <td v-else :colspan="METRICS.length + 1" class="mut">이번 회차에 질문 없음</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 3. 위원별 -->
      <section>
        <h2><i>3</i>심사위원별 결과</h2>
        <table class="rp-t ctr">
          <thead><tr><th>위원</th><th>우호도</th><th>세부 분야 · 직책</th><th>질문</th><th>받은 평균</th><th>가장 어려웠던 질문</th></tr></thead>
          <tbody>
            <tr v-for="j in judges" :key="j.id">
              <td class="b">{{ j.name }}</td>
              <td><span class="rp-st" :class="j.stKey">{{ j.stance }}</span></td>
              <td>{{ [j.sub, j.rank].filter(Boolean).join(' · ') }}</td>
              <td class="n">{{ j.qs.length }}개</td>
              <td class="n" :class="j.avg != null && heatCls(j.avg)">{{ j.avg ?? '-' }}</td>
              <td>{{ j.hard?.title || '-' }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 답변 습관 · 질문별 기록 -->
        <section>
          <h2><i>4</i>답변 습관</h2>
          <div class="rp-kpis">
            <div class="rp-kpi"><span>전체 시간</span><b class="t">{{ fmtDur(s.dur) }}</b></div>
            <div class="rp-kpi"><span>질문당 평균</span><b class="t">{{ fmtDur(Math.round(s.dur / Math.max(1, res.counts.q))) }}</b></div>
            <div class="rp-kpi"><span>꼬리 질문 받음</span><b class="t">{{ res.counts.tail }}회</b><em>첫 답이 부족하면 늘어남</em></div>
            <div class="rp-kpi"><span>끼어들기 받음</span><b class="t">{{ res.counts.intr }}회</b><em>답이 길거나 벗어나면 늘어남</em></div>
          </div>
        </section>

        <section class="rp-qs">
          <h2><i>5</i>질문별 기록 <small>이번 회차 질문 {{ res.counts.q }}개 전부 · 점수 낮은 순 · 피드백은 질문마다 1개</small></h2>
          <div v-for="q in res.ordered" :key="q.no" class="rp-q">
            <div class="rp-qh">
              <span class="qn">Q{{ q.no }}</span>
              
              <b>{{ q.title }}</b>
              <span class="who">{{ judgeOf(tpl, q.judge).name }} · {{ q.item }}</span>
              <span class="sc"><i v-for="(v, i) in q.scores" :key="i" :class="{ lo: v < LOW }">{{ METRICS[i] }} {{ v }}</i></span>
            </div>
            <dl>
              <dt>질문</dt><dd>{{ q.text }}</dd>
              <dt>내 답변</dt><dd>{{ q.answer }}</dd>
              <template v-if="q.tail"><dt>꼬리 질문</dt><dd>{{ q.tail.text }}<br><span class="mut">답변: </span>{{ q.tail.answer }}</dd></template>
              <template v-if="q.intr"><dt>끼어들기</dt><dd>{{ q.intr.text }} <span class="mut">({{ q.intr.why }})</span><br><span class="mut">답변: </span>{{ q.intr.answer }}</dd></template>
              <dt>피드백</dt><dd>{{ q.fb }}</dd>
              <template v-if="q.better"><dt class="hl">모범 답안</dt><dd class="hl">{{ q.better }}</dd></template>
              <template v-if="q.refs?.length"><dt>근거</dt><dd>{{ q.refs.map((r) => `${r.file} ${r.page}쪽`).join(' · ') }}</dd></template>
            </dl>
          </div>
        </section>

      <!-- 6. 다음 연습 -->
      <section>
        <h2><i>6</i>다음 연습에서 집중할 곳</h2>
        <ol class="rp-todo"><li v-for="t in todo" :key="t.h"><b>{{ t.h }}</b><small v-if="t.d">{{ t.d }}</small></li></ol>
      </section>

      <footer class="rp-ft">PTSD · 제안 발표 질의응답 모의심사 - 점수는 지표 4개(정확성 · 논리성 · 설득력 · 대응태도) 평균, 10점 만점. 지표 점수는 심사위원 채점에서 최고 · 최저를 뺀 평균, {{ LOW }}점 미만은 붉은색.</footer>
    </article>
  </div>
</template>

<script setup>
import { computed, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, getProposal, dday, fmtDate, fmtMD, fmtMDHM, fmtDur } from '../lib/store'
import { MODES, STANCES, seatName } from '../lib/panel'
import { METRICS, TEMPLATES, judgeOf } from '../lib/templates'
import { sessionResult, weakest, avgScore, LOW } from '../lib/scoring'
import { difficulty } from '../lib/difficulty'

const route = useRoute()
const router = useRouter()
const p = computed(() => getProposal(route.params.id))
const s = computed(() => p.value?.sessions.find((x) => x.no === +route.params.no))
watchEffect(() => { if (!p.value || !s.value || s.value.report < 100) router.replace('/') })
const tpl = computed(() => TEMPLATES[p.value.template])
const dd = computed(() => dday(p.value.date))
const res = computed(() => s.value && s.value.report >= 100 && sessionResult(p.value, s.value.no))

const round1 = (x) => Math.round(x * 10) / 10
const avgOf = (xs) => round1(xs.reduce((a, b) => a + b, 0) / xs.length)
const signed = (x) => (round1(x) === 0 ? '±0' : (x > 0 ? '+' : '') + round1(x))
const cls = (d) => (d > 0 ? 'up' : d < 0 ? 'dn' : '')
const heatCls = (v) => (v < LOW ? 'lo' : v >= 8 ? 'hi' : '')
const lowMetric = (q) => METRICS[q.scores.indexOf(Math.min(...q.scores))]

const total = computed(() => avgScore(res.value))
const prevS = computed(() => p.value.sessions.filter((x) => x.mode === s.value.mode && x.no < s.value.no && x.report >= 100).at(-1))
const prev = computed(() => prevS.value && sessionResult(p.value, prevS.value.no))
const prevTotal = computed(() => prev.value && avgScore(prev.value))

const good = computed(() => [...res.value.ordered].reverse().slice(0, 3))
const bad = computed(() => res.value.ordered.slice(0, 3))
const items = computed(() => [...res.value.items].sort((a, b) => b.pts - a.pts))

const judges = computed(() => {
  const panel = res.value.setup.panel
  return panel.map((j) => {
    const qs = res.value.questions.filter((q) => q.judge === j.key)
    const all = qs.flatMap((q) => q.scores)
    return {
      ...j, name: seatName(panel, j), stKey: STANCES.find((x) => x.k === j.stance)?.key, qs,
      avg: all.length ? avgOf(all) : null,
      hard: [...qs].sort((a, b) => a.scores.reduce((x, y) => x + y) - b.scores.reduce((x, y) => x + y))[0],
    }
  })
})

const todo = computed(() => {
  const w = weakest(res.value)
  const out = []
  if (w) out.push({ h: `${w.item} ${METRICS[w.m]} 보완`, d: `가장 낮음(${w.v}점) · 근거 자료와 숫자 미리 준비` })
  for (const q of bad.value.slice(0, 2)) out.push({ h: `'${q.title}' 답변 다시 정리`, d: `${lowMetric(q)} ${Math.min(...q.scores)}점` })
  const weakJ = [...judges.value].filter((j) => j.avg != null).sort((a, b) => a.avg - b.avg)[0]
  if (weakJ) out.push({ h: `${weakJ.name}을 '공격'으로 두고 다시 연습`, d: `받은 평균 ${weakJ.avg}점으로 가장 낮음` })
  return out
})

const print = () => window.print()
</script>

<style scoped>
.rp-wrap { min-height: 100vh; background: #e9e8ef; padding: 0 0 40px }
.rp-bar { position: sticky; top: 0; z-index: 2; display: flex; align-items: center; gap: 12px; padding: 10px 20px; background: #1c1a33; color: #fff }
.rp-hint { margin-left: auto; font-size: 12px; color: #c3c1dc }
.rp-btn { height: 34px; padding: 0 14px; border-radius: 8px; border: 1px solid rgba(255, 255, 255, .3); background: transparent; color: #fff; font: 600 13px Pretendard, sans-serif; cursor: pointer }
.rp-btn.pri { background: #5b2ee6; border-color: #5b2ee6 }
.rp-seg { display: flex; padding: 3px; gap: 2px; border-radius: 9px; background: rgba(255, 255, 255, .1) }
.rp-seg button { height: 28px; padding: 0 14px; border: 0; border-radius: 7px; background: transparent; color: #c3c1dc; font: 600 13px Pretendard, sans-serif; cursor: pointer }
.rp-seg button.on { background: #fff; color: #1c1a33 }
/* A4 종이 */
.rp { width: 210mm; min-height: 297mm; margin: 24px auto 0; background: #fff; color: #1c1a33; padding: 16mm 15mm; font-family: Pretendard, sans-serif; font-size: 11.5px; line-height: 1.55; word-break: keep-all; text-wrap: pretty; box-shadow: 0 10px 30px -12px rgba(20, 10, 60, .35) }
.rp-hd { display: flex; justify-content: space-between; align-items: flex-end; gap: 16px; padding-bottom: 10px; border-bottom: 2px solid #1c1a33; margin-bottom: 14px }
.rp-kind { font-size: 11px; font-weight: 700; color: #5b2ee6; letter-spacing: .04em; margin: 0 0 4px }
.rp-hd h1 { font-size: 22px; font-weight: 800; margin: 0; letter-spacing: -.01em }
.rp-sub { margin: 2px 0 0; font-size: 12px; font-weight: 600; color: #4a4866 }
.rp-meta { border-collapse: collapse; font-size: 10.5px }
.rp-meta th { text-align: left; color: #7a7894; font-weight: 600; padding: 1px 10px 1px 0; white-space: nowrap }
.rp-meta td { padding: 1px 0; white-space: nowrap }
section { margin-top: 16px; break-inside: avoid }
h2 { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 800; margin: 0 0 8px }
h2 i { font-style: normal; width: 20px; height: 20px; border-radius: 50%; background: #5b2ee6; color: #fff; font-size: 11px; display: inline-flex; align-items: center; justify-content: center }
h2 small { font-size: 11px; font-weight: 500; color: #7a7894 }
.rp-top { display: grid; grid-template-columns: 150px 1fr; gap: 8px }
.rp-total { border-radius: 8px; padding: 8px 12px; background: #1c1a33; color: #fff }
.rp-total span { display: block; font-size: 11px; color: #c3c1dc; font-weight: 600 }
.rp-total b { font-size: 30px; font-weight: 800 }
.rp-total b small { font-size: 12px; color: #a9a7bf; margin-left: 2px }
.rp-total em { display: block; font-style: normal; font-size: 10.5px }
.rp-total .up { color: #6fe0a1 !important } .rp-total .dn { color: #ff8da1 !important }
.rp-kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px }
.rp-kpi { border: 1px solid #e6e4ef; border-radius: 8px; padding: 8px 12px }
.rp-kpi span { display: block; font-size: 11px; color: #7a7894; font-weight: 600 }
.rp-kpi b { font-size: 24px; font-weight: 800 }
.rp-kpi b small { font-size: 12px; color: #a9a7bf; margin-left: 2px }
.rp-kpi em { display: block; font-style: normal; font-size: 10.5px; color: #7a7894 }
.rp-kpi b.t { font-size: 18px; display: block; margin: 2px 0 }
.rp-kpi.lo { border-color: #f5c2cc; background: #fdecef } .rp-kpi.lo b { color: #d92d4b }
.up { color: #16924f !important } .dn { color: #d92d4b !important }
.rp-two { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; align-items: start }
.rp-two.gap { margin-top: 10px }
.rp-box { border-radius: 8px; padding: 8px 12px }
.rp-box.ok { background: #eaf7ef } .rp-box.ok > b { color: #16924f }
.rp-box.bad { background: #fdecef } .rp-box.bad > b { color: #d92d4b }
.rp-box ol { margin: 4px 0 0; padding-left: 18px }
.rp-box small { color: #7a7894 }
.rp-t { width: 100%; border-collapse: collapse; font-size: 10.5px }
.rp-t th { background: #f4f3f9; color: #4a4866; font-weight: 700; padding: 5px 6px; border-top: 1px solid #d6d3e4; border-bottom: 1px solid #d6d3e4; text-align: left; white-space: nowrap }
.rp-t td { padding: 5px 6px; border-bottom: 1px solid #ecebf3; vertical-align: top }
.rp-t tr.cur td { background: #f4f0ff; font-weight: 700 }
.rp-t.ctr th, .rp-t.ctr td, .rp-t.ctr .n { text-align: center }
.rp-t .n { text-align: right; font-variant-numeric: tabular-nums }
.rp-t .b { font-weight: 700 }
.rp-t .lo { color: #d92d4b; font-weight: 700; background: #fdecef }
.rp-t .hi { color: #16924f }
.rp-st { font-size: 10px; font-weight: 700; padding: 1px 7px; border-radius: 10px; background: #f0eff5; color: #4a4866 }
.rp-st.friendly { background: #eaf7ef; color: #16924f }
.rp-st.hostile { background: #fdecef; color: #d92d4b }
.mut { color: #a9a7bf }
.rp-todo { margin: 0; padding-left: 18px }
.rp-todo li { margin-bottom: 7px }
.rp-todo li b { display: block; font-weight: 700 }
.rp-todo li small { display: block; color: #7a7894; font-size: 10.5px }
.rp-qs { break-inside: auto }
.rp-q { border: 1px solid #e6e4ef; border-radius: 8px; padding: 8px 12px; margin-bottom: 8px; break-inside: avoid }
.rp-qh { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding-bottom: 6px; border-bottom: 1px solid #ecebf3; margin-bottom: 6px }
.rp-qh .qn { font-weight: 800; color: #5b2ee6 }
.rp-qh .who { color: #7a7894; font-size: 10.5px }
.rp-qh .sc { margin-left: auto; display: flex; gap: 4px }
.rp-qh .sc i { font-style: normal; font-size: 10px; padding: 1px 6px; border-radius: 5px; background: #f4f3f9; color: #4a4866 }
.rp-qh .sc i.lo { background: #fdecef; color: #d92d4b; font-weight: 700 }
.dfc { font-size: 10px; font-weight: 700; padding: 1px 7px; border-radius: 10px }
.dfc.easy { background: #e6f4ea; color: #137333 }
.dfc.mid { background: #fef7e0; color: #b06000 }
.dfc.hard { background: #fce8e6; color: #c5221f }
.rp-q dl { display: grid; grid-template-columns: 72px 1fr; gap: 3px 10px; margin: 0 }
.rp-q dt { color: #7a7894; font-weight: 700; font-size: 10.5px }
.rp-q dd { margin: 0 }
.rp-q .hl { color: #5b2ee6 }
.rp-q dd.hl { background: #f4f0ff; border-radius: 4px; padding: 2px 6px; color: #1c1a33 }
.rp-ft { margin-top: 18px; padding-top: 8px; border-top: 1px solid #e6e4ef; font-size: 9.5px; color: #a9a7bf }
@media print {
  @page { size: A4; margin: 0 }
  .no-print { display: none !important }
  .rp-wrap { background: #fff; padding: 0 }
  .rp { margin: 0; box-shadow: none }
}
</style>
