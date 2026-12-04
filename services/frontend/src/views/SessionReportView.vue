<!-- 회차 보고서 (회차 결과 화면에서). 이 회차 하나를 혼자 다시 보는 문서:
     평균 점수(지표 4개, 10점 만점) → 항목별 점수 → 위원별 → 답변 습관 → 질문마다 질문 · 내 답변 · 피드백 · 모범 답안 · 근거.
     여러 회차를 묶어 '준비가 어디까지 됐는지' 공유하는 건 대시보드의 누적 보고서. -->
<template>
  <!-- 서버 연결 회차 보고서 (/sessions/:sessionId/report) -->
  <div v-if="isServerRoute" class="rp-wrap">
    <div class="rp-bar no-print">
      <button class="rp-btn" @click="router.back()">이전</button>
      <span class="rp-hint">인쇄 창에서 '대상: PDF로 저장'</span>
      <button class="rp-btn pri" :disabled="!serverVm" @click="print">PDF로 저장</button>
    </div>

    <article v-if="serverError" class="rp rp-state" role="alert">
      <p>{{ serverError }}</p>
      <button class="rp-btn pri" @click="retry++">다시 시도</button>
    </article>
    <article v-else-if="!serverResult" class="rp rp-state" role="status">
      <p>보고서를 불러오는 중입니다.</p>
    </article>
    <article v-else-if="serverResult.status === 'EVALUATING'" class="rp rp-state" role="status">
      <p>회차 보고서를 분석 중입니다. 잠시만 기다려 주세요.</p>
    </article>
    <article v-else-if="serverResult.status === 'EVALUATION_FAILED'" class="rp rp-state" role="alert">
      <p>평가에 실패했습니다.</p>
      <button class="rp-btn pri" @click="retry++">다시 시도</button>
    </article>
    <article v-else-if="serverVm" class="rp">
      <header class="rp-hd">
        <div>
          <p class="rp-kind">PTSD 회차 보고서</p>
          <h1>{{ serverVm.projectName }}</h1>
          <p class="rp-sub">{{ serverVm.modeLong }}<template v-if="serverVm.roundNumber"> {{ serverVm.roundNumber }}회차</template></p>
        </div>
        <table class="rp-meta">
          <tr><th>소요 시간</th><td>{{ fmtDur(serverVm.durSec) }}</td></tr>
          <tr><th>질문</th><td>{{ serverVm.counts.q }}개 · 꼬리 {{ serverVm.counts.tail }} · 끼어들기 {{ serverVm.counts.intr }}</td></tr>
          <tr v-if="store.user?.name"><th>연습자</th><td>{{ store.user.name }}<template v-if="store.user.dept"> ({{ store.user.dept }})</template></td></tr>
        </table>
      </header>

      <!-- 1. 종합 -->
      <section>
        <h2><i>1</i>이번 회차 점수</h2>
        <div class="rp-top">
          <div class="rp-total">
            <span>평균 점수</span>
            <b>{{ serverVm.total ?? '-' }}<small v-if="serverVm.total != null">/10</small></b>
          </div>
          <div class="rp-kpis">
            <div v-for="(m, i) in METRICS" :key="m" class="rp-kpi" :class="{ lo: serverVm.metrics[i] != null && serverVm.metrics[i] < LOW }">
              <span>{{ m }}</span>
              <b v-if="serverVm.metrics[i] != null">{{ f1(serverVm.metrics[i]) }}<small>/10</small></b>
              <b v-else class="t">-</b>
            </div>
          </div>
        </div>
        <div v-if="serverVm.good.length || serverVm.bad.length" class="rp-two gap">
          <div class="rp-box ok">
            <b>잘한 점</b>
            <!-- 한 줄 요약, 명사형으로 끝맺음 ('…제시함', '…빠짐') -->
            <ol><li v-for="q in serverVm.good" :key="q.rowKey"><span>{{ q.praiseShort || nounEnd(firstSentence(q.praise)) || `평균 ${f1(q.avg)}점으로 안정적으로 답함` }}</span></li></ol>
          </div>
          <div class="rp-box bad">
            <b>고칠 점</b>
            <ol><li v-for="q in serverVm.bad" :key="q.rowKey"><span>{{ q.improveShort || nounEnd(firstSentence(q.improve)) || serverLowLabel(q) }}</span></li></ol>
          </div>
        </div>
      </section>

      <!-- 2. RFP 항목별 -->
      <section v-if="serverVm.items.length">
        <h2><i>2</i>RFP 평가 항목별 점수 <small>배점 순 · 10점 만점</small></h2>
        <div class="rp-table-scroll"><table class="rp-t ctr">
          <thead><tr><th>평가 항목</th><th>배점</th><th>질문</th><th v-for="m in METRICS" :key="m">{{ m }}</th><th>평균</th></tr></thead>
          <tbody>
            <tr v-for="it in serverVm.items" :key="it.key">
              <td class="b">{{ it.name }}</td>
              <td class="n">{{ it.pts != null ? `${it.pts}점` : '-' }}</td>
              <td class="n">{{ it.count }}개</td>
              <template v-if="it.scores">
                <td v-for="(v, i) in it.scores" :key="i" class="n" :class="heatCls(v)">{{ f1(v) }}</td>
                <td class="n b" :class="heatCls(it.avg)">{{ f1(it.avg) }}</td>
              </template>
              <td v-else :colspan="METRICS.length + 1" class="mut">이번 회차에 질문 없음</td>
            </tr>
          </tbody>
        </table></div>
        <p v-if="serverVm.items.some((it) => it.name === '항목 외')" class="rp-note">항목 외: RFP 평가 항목과 연결되지 않은 질문입니다. 질문을 만들 때 평가 항목이 정해지지 않으면 여기로 모입니다.</p>
      </section>

      <!-- 3. 위원별 -->
      <section v-if="serverVm.judges.length">
        <h2><i>3</i>심사위원별 결과</h2>
        <div class="rp-table-scroll"><table class="rp-t ctr">
          <thead><tr><th>위원</th><th>질문</th><th>평균</th><th>점수가 가장 낮은 질문</th></tr></thead>
          <tbody>
            <tr v-for="j in serverVm.judges" :key="j.id">
              <td class="b lt nm">{{ j.name }}</td>
              <td class="n">{{ j.qs.length }}개</td>
              <td class="n" :class="j.avg != null && heatCls(j.avg)">{{ f1(j.avg) }}</td>
              <td class="lt"><div v-if="j.hard" class="hqw"><span class="hq">Q{{ j.hard.no }}</span><span>{{ j.hard.title }}</span></div><template v-else>-</template></td>
            </tr>
          </tbody>
        </table></div>
      </section>

      <!-- 4. 답변 습관 -->
      <section>
        <h2><i>4</i>답변 습관</h2>
        <div class="rp-kpis">
          <div class="rp-kpi"><span>전체 시간</span><b class="t">{{ fmtDur(serverVm.durSec) }}</b></div>
          <div class="rp-kpi"><span>질문당 평균</span><b class="t">{{ fmtDur(Math.round(serverVm.durSec / Math.max(1, serverVm.counts.q))) }}</b></div>
          <div class="rp-kpi"><span>꼬리질문</span><b class="t">{{ serverVm.counts.tail }}회</b><em>첫 답이 부족하면 늘어남</em></div>
          <div class="rp-kpi"><span>끼어들기</span><b class="t">{{ serverVm.counts.intr }}회</b><em>답이 길거나 벗어나면 늘어남</em></div>
        </div>
      </section>

      <!-- 5. 질문별 기록 -->
      <section v-if="serverVm.ordered.length" class="rp-qs">
        <h2><i>5</i>질문별 기록 <small>이번 회차 질문 {{ serverVm.counts.q }}개 전부 · 질문 순</small></h2>
        <!-- 큰 질문마다: 질문 → 내 답변 → 꼬리질문 · 끼어들기(실제 순서) → 피드백 · 모범 답안 -->
        <div v-for="q in serverVm.ordered" :key="q.rowKey" class="rp-q">
          <div class="rp-qh">
            <span class="qn">Q{{ q.no }}</span>
            <b>{{ q.title }}</b>
            <span class="who">{{ q.who }}<template v-if="q.item"> · {{ q.item }}</template></span>
            <span class="sc"><i v-for="(v, i) in q.scores" :key="i" :class="{ lo: v != null && v < LOW }">{{ METRICS[i] }} {{ qs(v) }}</i></span>
          </div>
          <!-- 질문(이름표 + 진한 글씨) / 내 답변(왼쪽 회색 줄 · 한 칸 들여) 번갈아 -->
          <div v-for="(t, ti) in q.flow" :key="ti" class="rp-turn">
            <div class="rp-tq"><span class="tk" :class="`k-${t.kind}`">{{ t.kind === 'main' ? '질문' : t.label }}</span><p>{{ t.text }}<span v-if="t.why" class="why"> · 끼어든 사유: {{ t.why }}</span></p></div>
            <div class="rp-ta"><span>내 답변</span><p>{{ t.answer || '-' }}</p></div>
          </div>
          <!-- 가장 중요한 두 가지는 연한 색 상자로 -->
          <div v-if="q.fb" class="rp-fbx fb"><b>피드백</b><p>{{ q.fb }}</p></div>
          <div v-if="q.better" class="rp-fbx hl"><b>모범 답안</b><p>{{ q.better }}</p></div>
          <!-- 근거: AI가 이 질문을 만들고 채점할 때 참고한 제안서 · RFP 위치 -->
          <dl class="rp-evl">
            <dt>근거</dt>
            <dd v-if="q.refs.length">
              {{ q.refs.map((r) => r.label).join(' / ') }}
            </dd>
            <dd v-else class="mut">-</dd>
          </dl>
        </div>
      </section>

      <!-- 6. 다음 연습 -->
      <section v-if="serverVm.todo.length">
        <h2><i>6</i>다음 연습에서 집중할 곳</h2>
        <ol class="rp-todo"><li v-for="t in serverVm.todo" :key="t.h"><b>{{ t.h }}</b><small v-if="t.d"> · {{ t.d }}</small></li></ol>
      </section>

      <!-- 맨 아래 안내: 누적 보고서와 같은 모양 (쪽 아래 끝, 줄마다 하나씩) -->
      <footer class="rp-ft">
        <b>PTSD · 제안 발표 질의응답 모의심사</b>
        <ul>
          <li>점수: 지표 4개(정확성 · 논리성 · 설득력 · 대응태도)의 평균, 10점 만점</li>
          <li>지표 점수: 심사위원 채점의 평균</li>
          <li>빨간 점수: {{ LOW }}점 미만</li>
        </ul>
      </footer>
    </article>
  </div>

  <!-- 목업 회차 보고서 (/proposals/:id/sessions/:no/pdf) -->
  <div v-else-if="p && s && res" class="rp-wrap">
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
              <b>{{ f1(res.metrics[i]) }}<small>/10</small></b>
              <em v-if="prev" :class="cls(res.metrics[i] - prev.metrics[i])">{{ signed(res.metrics[i] - prev.metrics[i]) }}</em>
            </div>
          </div>
        </div>
        <div class="rp-two gap">
          <div class="rp-box ok">
            <b>잘한 점</b>
            <ol><li v-for="q in good" :key="q.no">{{ q.title }} <small>· {{ q.item }} · 평균 {{ f1(avgOf(q.scores)) }}</small></li></ol>
          </div>
          <div class="rp-box bad">
            <b>고칠 점</b>
            <ol><li v-for="q in bad" :key="q.no">{{ q.title }} <small>· {{ lowMetric(q) }} {{ qs(minScore(q.scores)) }}점</small></li></ol>
          </div>
        </div>
      </section>

      <!-- 2. RFP 항목별 -->
      <section>
        <h2><i>2</i>RFP 평가 항목별 점수 <small>배점 순 · 10점 만점</small></h2>
        <div class="rp-table-scroll"><table class="rp-t ctr">
          <thead><tr><th>평가 항목</th><th>배점</th><th>질문</th><th v-for="m in METRICS" :key="m">{{ m }}</th><th>평균</th></tr></thead>
          <tbody>
            <tr v-for="it in items" :key="it.name">
              <td class="b">{{ it.name }}</td><td class="n">{{ it.pts }}점</td><td class="n">{{ it.count }}개</td>
              <template v-if="it.scores">
                <td v-for="(v, i) in it.scores" :key="i" class="n" :class="heatCls(v)">{{ f1(v) }}</td>
                <td class="n b" :class="heatCls(avgOf(it.scores))">{{ f1(avgOf(it.scores)) }}</td>
              </template>
              <td v-else :colspan="METRICS.length + 1" class="mut">이번 회차에 질문 없음</td>
            </tr>
          </tbody>
        </table></div>
      </section>

      <!-- 3. 위원별 -->
      <section>
        <h2><i>3</i>심사위원별 결과</h2>
        <div class="rp-table-scroll"><table class="rp-t ctr">
          <thead><tr><th>위원</th><th>우호도</th><th>세부분야 · 직책</th><th>질문</th><th>평균</th><th>점수가 가장 낮은 질문</th></tr></thead>
          <tbody>
            <tr v-for="j in judges" :key="j.id">
              <td class="b lt nm">{{ j.name }}</td>
              <td><span class="rp-st" :class="j.stKey">{{ affinityOf(j).k }}</span></td>
              <td>{{ [j.sub || (j.key ? '분야 전체' : ''), j.rank].filter(Boolean).join(' · ') }}</td>
              <td class="n">{{ j.qs.length }}개</td>
              <td class="n" :class="j.avg != null && heatCls(j.avg)">{{ f1(j.avg) }}</td>
              <td class="lt">{{ j.hard?.title || '-' }}</td>
            </tr>
          </tbody>
        </table></div>
      </section>

      <!-- 답변 습관 · 질문별 기록 -->
        <section>
          <h2><i>4</i>답변 습관</h2>
          <div class="rp-kpis">
            <div class="rp-kpi"><span>전체 시간</span><b class="t">{{ fmtDur(s.dur) }}</b></div>
            <div class="rp-kpi"><span>질문당 평균</span><b class="t">{{ fmtDur(Math.round(s.dur / Math.max(1, res.counts.q))) }}</b></div>
            <div class="rp-kpi"><span>꼬리질문</span><b class="t">{{ res.counts.tail }}회</b><em>첫 답이 부족하면 늘어남</em></div>
            <div class="rp-kpi"><span>끼어들기</span><b class="t">{{ res.counts.intr }}회</b><em>답이 길거나 벗어나면 늘어남</em></div>
          </div>
        </section>

        <section class="rp-qs">
          <h2><i>5</i>질문별 기록 <small>이번 회차 질문 {{ res.counts.q }}개 전부 · 점수 낮은 순 · 피드백은 질문마다 1개</small></h2>
          <div v-for="q in res.ordered" :key="q.no" class="rp-q">
            <div class="rp-qh">
              <span class="qn">Q{{ q.no }}</span>
              
              <b>{{ q.title }}</b>
              <span class="who">{{ judgeOf(tpl, q.judge).name }} · {{ q.item }}</span>
              <span class="sc"><i v-for="(v, i) in q.scores" :key="i" :class="{ lo: v != null && v < LOW }">{{ METRICS[i] }} {{ qs(v) }}</i></span>
            </div>
            <dl>
              <dt>질문</dt><dd>{{ q.text }}</dd>
              <dt>내 답변</dt><dd>{{ q.answer }}</dd>
              <template v-if="q.tail"><dt class="tl">꼬리질문</dt><dd class="tl"><b>{{ q.tail.text }}</b></dd><dt class="tla">꼬리 답변</dt><dd class="tla">{{ q.tail.answer }}</dd></template>
              <template v-if="q.intr"><dt class="ir">끼어들기</dt><dd class="ir">{{ q.intr.text }} <span class="mut">({{ q.intr.why }})</span><br><span class="mut">답변: </span>{{ q.intr.answer }}</dd></template>
              <dt class="fb">피드백</dt><dd class="fb">{{ q.fb }}</dd>
              <template v-if="q.better"><dt class="hl">모범 답안</dt><dd class="hl">{{ q.better }}</dd></template>
              <template v-if="q.refs?.length"><dt>근거</dt><dd>{{ q.refs.map((r) => `${r.file} ${r.page}쪽`).join(' · ') }}</dd></template>
            </dl>
          </div>
        </section>

      <!-- 6. 다음 연습 -->
      <section>
        <h2><i>6</i>다음 연습에서 집중할 곳</h2>
        <ol class="rp-todo"><li v-for="t in todo" :key="t.h"><b>{{ t.h }}</b><small v-if="t.d"> · {{ t.d }}</small></li></ol>
      </section>

      <!-- 맨 아래 안내: 누적 보고서와 같은 모양 (쪽 아래 끝, 줄마다 하나씩) -->
      <footer class="rp-ft">
        <b>PTSD · 제안 발표 질의응답 모의심사</b>
        <ul>
          <li>점수: 지표 4개(정확성 · 논리성 · 설득력 · 대응태도)의 평균, 10점 만점</li>
          <li>지표 점수: 심사위원 채점의 평균</li>
          <li>빨간 점수: {{ LOW }}점 미만</li>
        </ul>
      </footer>
    </article>
  </div>
</template>

<script setup>
import { computed, ref, watch, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, getProposal, dday, fmtDate, fmtMD, fmtMDHM, fmtDur } from '../lib/store'
import { LIVE } from '../lib/mode'
import { MODES, affinityOf, seatName } from '../lib/panel'
import { METRICS, TEMPLATES, judgeOf } from '../lib/templates'
import { sessionResult, weakest, avgScore, LOW, meanOf, minScore, minIdx, nn, f1, qs, signed1 } from '../lib/scoring'
import { difficulty } from '../lib/difficulty'
import { sessions } from '../lib/api'
import { mapServerReport, minScoreInfo, personaNameMap, firstSentence } from '../lib/sessionReportData'
import { nounEnd } from '../lib/questionText'
import { request } from '../lib/api'

const route = useRoute()
const router = useRouter()

const serverSessionId = computed(() => route.params.sessionId || (LIVE && route.name === 'session-pdf' ? route.params.no : null))
const isServerRoute = computed(() => Boolean(serverSessionId.value))
const serverResult = ref(null)
const serverError = ref('')
const retry = ref(0)

watch([serverSessionId, retry], ([sessionId], _, onCleanup) => {
  serverResult.value = null
  serverError.value = ''
  if (!sessionId) return
  let active = true
  let timer
  onCleanup(() => {
    active = false
    clearTimeout(timer)
  })

  async function load() {
    try {
      const report = await sessions.report(sessionId)
      if (!active) return
      serverResult.value = report
      if (report.status === 'EVALUATING') timer = setTimeout(load, 5000)
    } catch (err) {
      if (active) serverError.value = err.message
    }
  }

  load()
}, { immediate: true })

// 위원 이름: 보고서엔 번호만 있어서 회차 위원 구성을 따로 받음. projectId가 없으면(알림 등) 내 제안 중 회차가 있는 곳에서 찾음
const personaNames = ref(null)
// 새로고침 직후엔 제안 목록이 아직 없을 수 있어 목록 개수도 함께 봄
watch([serverSessionId, () => store.proposals.length], async ([sessionId], _, onCleanup) => {
  if (!sessionId || personaNames.value?.sid === sessionId) return
  personaNames.value = null
  let active = true
  onCleanup(() => { active = false })
  const given = route.query.projectId || (route.name === 'session-pdf' ? route.params.id : null)
  const ids = given ? [given] : store.proposals.filter((x) => x.live && x.sessionCount).map((x) => x.id)
  for (const pid of ids) {
    try {
      const set = await request('GET', `/project/${pid}/sessions/${sessionId}/personas`)
      if (active) personaNames.value = Object.assign(personaNameMap(set), { sid: sessionId })
      return
    } catch { /* 이 제안의 회차가 아님 · 못 받으면 번호로 표시 */ }
    if (!active) return
  }
}, { immediate: true })

const serverVm = computed(() => {
  if (!isServerRoute.value || !serverResult.value?.report) return null
  return mapServerReport(serverResult.value, {
    projectName: route.query.projectName || '',
    roundNumber: route.query.round ? Number(route.query.round) : null,
    personaNames: personaNames.value,
  })
})

const serverLowLabel = (q) => {
  const low = minScoreInfo(q.scores)
  return low.label ? `${low.label} ${qs(low.value)}점으로 낮음` : `평균 ${f1(q.avg)}점으로 낮음`
}

const p = computed(() => (!isServerRoute.value ? getProposal(route.params.id) : null))
const s = computed(() => p.value?.sessions.find((x) => x.no === +route.params.no))
watchEffect(() => {
  if (isServerRoute.value) return
  if (!p.value || !s.value || s.value.report < 100) router.replace('/')
})
const tpl = computed(() => p.value && TEMPLATES[p.value.template])
const dd = computed(() => p.value && dday(p.value.date))
const res = computed(() => s.value && s.value.report >= 100 && sessionResult(p.value, s.value.no))

const round1 = (x) => Math.round(x * 10) / 10
const avgOf = (xs) => round1(meanOf(xs))
const signed = signed1
const cls = (d) => (d > 0 ? 'up' : d < 0 ? 'dn' : '')
const heatCls = (v) => (v == null ? 'na' : v < LOW ? 'lo' : v >= 8 ? 'hi' : '')
const lowMetric = (q) => METRICS[minIdx(q.scores)]

const total = computed(() => avgScore(res.value))
const prevS = computed(() => p.value.sessions.filter((x) => x.mode === s.value.mode && x.no < s.value.no && x.report >= 100).at(-1))
const prev = computed(() => prevS.value && sessionResult(p.value, prevS.value.no))
const prevTotal = computed(() => prev.value && avgScore(prev.value))

const good = computed(() => [...res.value.ordered].reverse().slice(0, 3))
const bad = computed(() => res.value.ordered.slice(0, 3))
const items = computed(() => [...res.value.items].sort((a, b) => b.pts - a.pts))

const judges = computed(() => {
  const panel = res.value.setup.panel
  const order = (k) => panel.findIndex((x) => x.key === k) // 분야가 처음 나온 순서
  return panel.map((j) => {
    const qs = res.value.questions.filter((q) => q.judge === j.key)
    const all = nn(qs.flatMap((q) => q.scores))
    return {
      ...j, name: seatName(panel, j), stKey: affinityOf(j).key, qs,
      avg: all.length ? avgOf(all) : null,
      hard: [...qs].sort((a, b) => meanOf(a.scores) - meanOf(b.scores))[0],
    }
  }).sort((a, b) => order(a.key) - order(b.key)) // 같은 분야 위원끼리 붙여서 (위원이 많을 때 보기 쉽게)
})

const todo = computed(() => {
  const w = weakest(res.value)
  const out = []
  if (w) out.push({ h: `${w.item} ${METRICS[w.m]} 보완`, d: `가장 낮음(${w.v}점) · 근거 자료와 숫자 미리 준비` })
  for (const q of bad.value.slice(0, 2)) out.push({ h: `'${q.title}' 답변 다시 정리`, d: `${lowMetric(q)} ${qs(minScore(q.scores))}점` })
  const weakJ = [...judges.value].filter((j) => j.avg != null).sort((a, b) => a.avg - b.avg)[0]
  if (weakJ) out.push({ h: `${weakJ.name}을 '공격'으로 두고 다시 연습`, d: `평균 ${f1(weakJ.avg)}점으로 가장 낮음` })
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
.rp { display: flex; flex-direction: column; width: 210mm; min-height: 297mm; margin: 24px auto 0; background: #fff; color: #1c1a33; padding: 16mm 15mm; font-family: Pretendard, sans-serif; font-size: 12.5px; line-height: 1.55; word-break: keep-all; text-wrap: pretty; box-shadow: 0 10px 30px -12px rgba(20, 10, 60, .35) }
.rp-hd { display: flex; justify-content: space-between; align-items: flex-end; gap: 16px; padding-bottom: 10px; border-bottom: 2px solid #1c1a33; margin-bottom: 14px }
.rp-kind { font-size: 11px; font-weight: 700; color: #5b2ee6; letter-spacing: .04em; margin: 0 0 4px }
.rp-hd h1 { font-size: 22px; font-weight: 800; margin: 0; letter-spacing: -.01em }
.rp-sub { margin: 2px 0 0; font-size: 12px; font-weight: 600; color: #4a4866 }
.rp-meta { border-collapse: collapse; font-size: 11.5px }
.rp-meta th { text-align: left; color: #55536e; font-weight: 600; padding: 1px 10px 1px 0; white-space: nowrap }
.rp-meta td { padding: 1px 0; white-space: nowrap }
section { margin-top: 16px; break-inside: avoid }
h2 { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 800; margin: 0 0 8px }
h2 i { font-style: normal; width: 20px; height: 20px; border-radius: 50%; background: #5b2ee6; color: #fff; font-size: 11px; display: inline-flex; align-items: center; justify-content: center }
h2 small { font-size: 12px; font-weight: 500; color: #55536e }
.rp-top { display: grid; grid-template-columns: 150px 1fr; gap: 8px }
.rp-total { border-radius: 8px; padding: 8px 12px; background: #1c1a33; color: #fff }
.rp-total span { display: block; font-size: 11px; color: #c3c1dc; font-weight: 600 }
.rp-total b { font-size: 30px; font-weight: 800 }
.rp-total b small { font-size: 12px; color: #77758f; margin-left: 2px }
.rp-total em { display: block; font-style: normal; font-size: 11.5px }
.rp-total .up { color: #6fe0a1 !important } .rp-total .dn { color: #ff8da1 !important }
.rp-kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px }
.rp-kpi { border: 1px solid #e6e4ef; border-radius: 8px; padding: 8px 12px }
.rp-kpi span { display: block; font-size: 12px; color: #55536e; font-weight: 600 }
.rp-kpi b { font-size: 24px; font-weight: 800 }
.rp-kpi b small { font-size: 12px; color: #77758f; margin-left: 2px }
.rp-kpi em { display: block; font-style: normal; font-size: 11.5px; color: #55536e }
.rp-kpi b.t { font-size: 18px; display: block; margin: 2px 0 }
.rp-kpi.lo { border-color: #f5c2cc; background: #fdecef } .rp-kpi.lo b { color: #d92d4b }
.up { color: #16924f !important } .dn { color: #d92d4b !important }
.rp-two { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; align-items: start }
.rp-two.gap { margin-top: 10px }
.rp-box { border-radius: 8px; padding: 8px 12px }
.rp-box.ok { background: #eaf7ef } .rp-box.ok > b { color: #16924f }
.rp-box.bad { background: #fdecef } .rp-box.bad > b { color: #d92d4b }
.rp-box ol { margin: 4px 0 0; padding-left: 18px; font-size: 12.5px }
.rp-box small { color: #55536e }
.rp-box li { margin-top: 4px; line-height: 1.5 }
.rp-box li > span { display: block; font-size: 11.5px; line-height: 1.5 }
.rp-box li > span { color: #55536e } /* 잘한 점 · 고칠 점은 회색 글씨 한 문장 */
.rp-note { margin: 6px 0 0; font-size: 11px; color: #6c6a85 }

.rp-t { width: 100%; border-collapse: collapse; font-size: 12px }
.rp-t th { background: #f4f3f9; color: #4a4866; font-weight: 700; padding: 5px 6px; border-top: 1px solid #d6d3e4; border-bottom: 1px solid #d6d3e4; text-align: left; white-space: nowrap }
.rp-t td { padding: 5px 6px; border-bottom: 1px solid #ecebf3; vertical-align: top }
.rp-t tr.cur td { background: #f4f0ff; font-weight: 700 }
.rp-t.ctr th, .rp-t.ctr td, .rp-t.ctr .n, .rp-t.ctr td.n { text-align: center }
.rp-t .n { text-align: right; font-variant-numeric: tabular-nums }
.rp-t .b { font-weight: 700 }
.rp-t .lo { color: #d92d4b; font-weight: 700; background: #fdecef }
.rp-t .hi { color: #16924f }
.rp-st { font-size: 11px; font-weight: 700; padding: 1px 7px; border-radius: 10px; background: #f0eff5; color: #4a4866 }
.rp-state { min-height: 220px; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 12px; text-align: center; font-size: 14px; color: #4a4866 }
.rp-ref + .rp-ref { margin-top: 4px }
.rp-st.friendly { background: #eaf7ef; color: #16924f }
.rp-st.hostile { background: #fdecef; color: #d92d4b }
.mut { color: #6c6a85 }
.rp-todo { margin: 0; padding-left: 18px }
.rp-todo li { margin-bottom: 7px }
.rp-todo li b { font-weight: 700 }
.rp-todo li small { color: #55536e; font-size: 12px } /* 제목 옆 한 줄로 */
.rp-qs { break-inside: auto }
.rp-q { border: 1px solid #e6e4ef; border-radius: 8px; padding: 12px 16px 14px; margin-bottom: 12px; break-inside: avoid }
.rp-qh { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; padding-bottom: 8px; border-bottom: 1px solid #ecebf3; margin-bottom: 12px }
.rp-qh .qn { font-weight: 800; color: #5b2ee6 }
.rp-qh .who { color: #55536e; font-size: 11.5px }
.rp-qh .sc { margin-left: auto; display: flex; gap: 4px }
.rp-qh .sc i { font-style: normal; font-size: 11px; padding: 1px 6px; border-radius: 5px; background: #f4f3f9; color: #4a4866 }
.rp-qh .sc i.lo { background: #fdecef; color: #d92d4b; font-weight: 700 }
.dfc { font-size: 11px; font-weight: 700; padding: 1px 7px; border-radius: 10px }
.dfc.easy { background: #e6f4ea; color: #137333 }
.dfc.mid { background: #fef7e0; color: #b06000 }
.dfc.hard { background: #fce8e6; color: #c5221f }
.rp-q dl { display: grid; grid-template-columns: 72px 1fr; gap: 3px 10px; margin: 0 }
.rp-q dt { color: #55536e; font-weight: 700; font-size: 11.5px }
.rp-q dd { margin: 0 }
.rp-q .hl { color: #5b2ee6 }
.rp-q dd.hl { background: #f4f0ff; border-radius: 4px; padding: 2px 6px; color: #1c1a33 }
/* 피드백 = 초록, 꼬리질문 = 남색 (한눈에 구분) */
.rp-q dt.fb { color: #16924f }
.rp-q dd.fb { color: #11703c }
/* 꼬리질문은 색 없이 다른 줄과 같게 */
.rp-q dt.key, .rp-q dd.key { padding-top: 6px; padding-bottom: 6px; margin-top: 4px }
.rp-q dt.key { font-size: 12.5px; font-weight: 800; border-left: 3px solid; padding-left: 7px }
.rp-q dd.key { color: #1c1a33; font-weight: 500; line-height: 1.6; background: none; border-radius: 0 }
.rp-q dt.key.fb { color: #11703c; border-color: #16924f }
.rp-q dt.key.hl { color: #4a22c9; border-color: #5b2ee6 }
.rp-q dd.mut { color: #8a87a3 }
/* 질문별 기록: 질문(진한 글씨 · Q 번호) / 내 답변(들여 쓰고 왼쪽 회색 줄) 번갈아, 피드백 · 모범 답안은 연한 색 상자 */
.rp-turn + .rp-turn { margin-top: 12px }
.rp-tq { display: flex; align-items: baseline; gap: 6px }
.rp-tq .tk { flex: none; width: 50px; font-size: 11.5px; font-weight: 800 } /* 이름표는 상자 없이 색 글자 */
.rp-tq .tk.k-main { color: #4a22c9 } .rp-tq .tk.k-tail { color: #2741a8 } .rp-tq .tk.k-intr { color: #b8652f } /* 전역 .main(본문 영역)과 겹치지 않게 k- 이름 */
.rp-tq p { margin: 0; color: #1c1a33; font-weight: 600; line-height: 1.55 }
.rp-tq .why { font-weight: 400; color: #6c6a85 }
.rp-ta { display: flex; align-items: baseline; gap: 6px; margin-top: 6px } /* 이름표 칸(50px)은 질문과 같은 자리, 회색 줄은 답변 글에만 */
.rp-ta span { flex: none; width: 50px; font-size: 11.5px; font-weight: 700; color: #8a87a3 }
.rp-ta p { flex: 1; min-width: 0; margin: 0; padding: 1px 0 1px 10px; border-left: 2px solid #dedbe9; color: #4a4866; line-height: 1.6 }
.rp-fbx { margin-top: 10px; padding: 10px 14px; border-radius: 8px; border: 1px solid }
.rp-turn + .rp-fbx { margin-top: 16px } /* 대화 흐름과 피드백 사이는 한 칸 더 */
.rp-fbx b { display: block; font-size: 11.5px; font-weight: 800; margin-bottom: 4px }
.rp-fbx p { margin: 0; color: #1c1a33; line-height: 1.65 }
.rp-fbx.fb { background: #eef8f1; border-color: #cfe9d8 } .rp-fbx.fb b { color: #11703c }
.rp-fbx.hl { background: #f4f0ff; border-color: #e2d9ff } .rp-fbx.hl b { color: #4a22c9 }
.rp-evl { display: grid; grid-template-columns: 50px 1fr; align-items: baseline; gap: 3px 6px; margin: 18px 0 0; padding-top: 12px; border-top: 1px dashed #e6e4ef } /* 근거도 질문 · 내 답변과 같은 이름표 칸, 모범 답안과 간격 */
.rp-evl dt { color: #55536e; font-weight: 700; font-size: 11.5px } .rp-evl dd { margin: 0; color: #4a4866; line-height: 1.6 } .rp-evl dd.mut { color: #8a87a3 }
.rp-t td .hq { margin-right: 6px; font-size: 11px; font-weight: 800; color: #5b2ee6 }
.rp-t td.lt { text-align: left !important }
.rp-t td.nm { white-space: nowrap; width: 1% } /* 위원 이름 · (직책) 한 줄: 가장 긴 이름에 맞춰 칸 폭 */
.rp-t td .hqw { display: flex; gap: 6px } .rp-t td .hqw .hq { flex: none; min-width: 24px; margin-right: 0 } /* 줄이 넘어가면 Q 번호 아래가 아니라 글 시작에 맞춤 */
/* 꼬리 답변: 피드백처럼 굵지 않은 파란 글자만 */
.rp-q dt.tla { color: #2741a8 }
.rp-q dt.ir, .rp-q dd.ir { color: #b8652f } .rp-q dd.ir .mut { color: #6c6a85 } /* 끼어들기 = 차분한 주황, 사유는 회색 (회차 결과 화면과 같게) */
.rp-q dd.tla { color: #2741a8 }
.rp-ft { margin-top: auto; padding-top: 10px; border-top: 1px solid #e6e4ef; font-size: 11px; line-height: 1.7; color: #55536e } /* 쪽 아래 끝 */
.rp > section:last-of-type { margin-bottom: 24px }
.rp-ft b { display: block; margin-bottom: 2px; font-size: 11.5px; color: #3e3c58 }
.rp-ft ul { margin: 0; padding-left: 14px }
@media print {
  /* 종이 여백 0: 브라우저가 위아래에 찍는 주소 · 날짜 · 제목 줄이 생기지 않게.
     대신 보고서 상자 안 여백을 쪽마다 다시 넣음(clone) → 둘째 쪽부터도 위아래 여백이 있어 글이 잘려 보이지 않음 */
  @page { size: A4; margin: 0 }
  .no-print { display: none !important }
  .rp-wrap { background: #fff; padding: 0; min-height: 0 }
  .rp { width: auto; min-height: 0; margin: 0; padding: 14mm 15mm; box-shadow: none; box-decoration-break: clone; -webkit-box-decoration-break: clone }
  .rp, .rp * { -webkit-print-color-adjust: exact; print-color-adjust: exact }
  /* 긴 구역은 쪽을 넘어가도 되고, 표 줄 · 질문 카드 · 상자 · 제목은 중간에서 끊기지 않게 */
  section { break-inside: auto }
  h2 { break-after: avoid }
  tr, .rp-q, .rp-kpi, .rp-box, .rp-top, .rp-todo li { break-inside: avoid }
  thead { display: table-header-group }
  .rp-q dl > * { break-inside: avoid }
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
  .rp-top, .rp-two { grid-template-columns: minmax(0, 1fr) }
}
</style>
