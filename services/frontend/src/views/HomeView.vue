<template>
  <!-- 메인: Astryx editor 템플릿의 'Recent Transactions'처럼 상자 하나 안에 표 한 개.
       (예전 줄 카드 화면은 _보관/2026-11-16_모드추가전 에 있음) -->
  <AppShell :side="false" @add="openAdd()">
    <div class="hm-wrap">
    <!-- 좌측: 내 제안(제안이 많아지면 이 상자 안만 스크롤) + 그 아래 '자주 하는 실수' -->
    <div class="hm-left" :class="{ habit: habitCount }">
    <section class="hm-box">
      <header class="hm-hd">
        <div>
          <h1>내 제안</h1>
          <p>{{ q.trim() ? `${rows.length} / ${store.proposals.length}개` : `${store.proposals.length}개` }}</p>
        </div>
        <div class="hm-tools">
          <label v-if="store.proposals.length" class="hm-q"><Icon n="search" :s="15" /><input v-model="q" placeholder="제안 검색" /><button v-if="q" aria-label="지우기" @click="q = ''"><Icon n="x" :s="13" /></button></label>
          <div v-if="store.proposals.length" class="hm-sort"><SelectBox v-model="store.sort" :options="sortOpts" /></div>
          <button class="btn pri" @click="openAdd()"><Icon n="plus" :s="14" />제안 추가</button>
        </div>
      </header>

      <div v-if="!store.proposals.length" class="hm-empty">
        <EmptyArt />
        <b>제안을 추가해 주세요.</b>
        <p>RFP와 제안서를 올리면 AI 심사위원이 질문을 준비합니다.</p>
      </div>

      <template v-else>
      <!-- 머리줄은 따로 두고 스크롤 자리만큼 비워서, 아래 표와 칸이 딱 맞음 -->
      <div class="hm-head"><table class="hm-t"><colgroup><col /><col class="c-d" /><col class="c-r" /><col class="c-s" /><col class="c-a" /><col class="c-o" /></colgroup><thead><tr><th>제안</th><th>발표일</th><th>기록</th><th>최근 점수</th><th /><th /></tr></thead></table></div>
      <div class="hm-scroll">
      <table class="hm-t">
        <colgroup><col /><col class="c-d" /><col class="c-r" /><col class="c-s" /><col class="c-a" /><col class="c-o" /></colgroup>
        <tbody>
          <tr v-for="r in rows" :key="r.p.id" :class="{ highlighted: String($route.query.project) === String(r.p.id) }" @click="openProposal(router, r.p)">
            <td>
              <div class="hm-name">
                <span class="hm-ic" :class="r.kind"><Icon :n="r.icon" :s="16" /></span>
                <div><b :title="r.p.name">{{ r.p.name }}</b><small v-if="r.files">{{ r.files }}</small></div>
              </div>
            </td>
            <td data-mobile-label="발표일">
              <span v-if="r.p.date" class="hm-dw"><span class="hm-d">{{ fmtDate(r.p.date) }}</span><span class="bdg" :class="{ bad: r.dd.n <= 3 && r.dd.n >= 0 }">{{ r.dd.label }}</span></span>
              <span v-else class="mut">미정</span>
            </td>
            <td data-mobile-label="기록">
              <template v-if="r.counts.length">
                <div class="hm-cnt"><span v-for="c in r.counts" :key="c.k" :class="c.k">{{ c.l }} <b>{{ c.n }}</b></span></div>
              </template>
              <span v-else class="mut">-</span>
            </td>
            <td data-mobile-label="최근 점수">
              <div v-if="r.latest" class="hm-sc">
                <RouterLink class="hm-score-link" :to="r.latest.to" aria-label="최근 평가 보고서 보기" @click.stop>
                  <span class="mdb" :class="r.latest.mode">{{ MODES[r.latest.mode].label }}</span>
                  <b>{{ r.latest.average.toFixed(1) }}</b>
                </RouterLink>
              </div>
              <span v-else class="mut">-</span>
            </td>
            <td class="hm-act" @click.stop>
              <button v-if="r.p.run" class="btn sm hm-wide hm-resume" @click="ui.resume = r.p.id">이어서 시작</button>
              <button v-else-if="r.p.status === 'nofiles'" class="btn pri sm hm-wide" @click="openAdd(r.p.id)">자료 등록</button>
              <!-- 분석 실패: 붉은 버튼. 누르면 실패 이유를 보여 주고 거기서 다시 시도 -->
              <button v-else-if="r.p.status === 'failed'" class="btn sm hm-wide hm-fail" @click="failingId = r.p.id"><Icon n="alert" :s="13" />실패 상세</button>
              <PrepButton v-else-if="r.p.status === 'analyzing' && (!r.p.live || !r.scoringTo)" :p="r.p" sm class="hm-wide" />
              <template v-else-if="r.scoringTo">
                <RouterLink class="btn sm hm-gen hm-wide" :to="r.scoringTo" aria-label="진행 중인 회차 평가 보기">
                  결과 분석 중 <template v-if="r.p.scoringSession.progress != null">{{ r.p.scoringSession.progress }}%</template>
                </RouterLink>
                <small v-if="r.step === 'gen'" class="hm-question-status">{{ genLabel(r.p) }}</small>
              </template>
              <PrepButton v-else-if="r.step === 'gen'" :p="r.p" sm class="hm-wide" />
              <button v-else-if="r.p.live ? r.p.server === 'READY' : r.p.status === 'ready'" class="btn pri sm hm-wide" @click="openStart(r.p)">심사 시작</button>
            </td>
            <td class="hm-ops" @click.stop>
              <button class="hm-ib" aria-label="수정" @click="editing = r.p"><Icon n="edit" :s="15" /></button>
              <button class="hm-ib r" aria-label="삭제" @click="removing = r.p"><Icon n="x" :s="16" /></button>
            </td>
          </tr>
        </tbody>
      </table>
      <p v-if="!rows.length" class="hm-nores">'{{ q.trim() }}'에 맞는 제안이 없습니다.</p>
      </div>
      </template>
    </section>

    <!-- 자주 하는 실수: 최근 10회차(제안 상관없이)에서 되풀이되는 약점. 많이 나온 순서로 최대 3개 -->
    <!-- 자주 하는 실수: 결과가 나온 기록이 있을 때만 (없으면 상자 자체가 없음). 많이 나온 순으로 3개. 높이는 최근 기록 상자와 같게 고정 -->
    <!-- 결과가 나온 회차가 있으면 상자는 보이고, 비율은 회차가 HABIT_MIN개 이상 쌓였을 때부터 (1회차 100% 같은 숫자는 의미가 없어서).
         기준 표기는 '회차 N개'로 ('최근 10회차'는 10번째 회차로 읽힐 수 있음) -->
    <section v-if="habitCount" class="hm-habit">
      <div class="hm-ch"><b>자주 하는 실수</b><small>{{ habitCount >= HABIT_N ? `최근 회차 ${HABIT_N}개 기준` : `지금까지 회차 ${habitCount}개 기준` }}</small></div>
      <p v-if="habitCount < HABIT_MIN" class="hb-none">회차가 {{ HABIT_MIN }}개 이상 쌓이면 되풀이되는 실수를 보여 드립니다. (지금 {{ habitCount }}개)</p>
      <p v-else-if="!habitList.length" class="hb-none">아직 되풀이되는 실수가 없습니다.</p>
      <ul v-else>
        <li v-for="h in habitList" :key="h.k">
          <!-- 비율(%) 대신 실제 개수 '질문 17/17': 회차가 적을 때 '100%'보다 가늠하기 쉬움 -->
          <div class="hb-top"><small class="of">질문</small><em>{{ h.n }}<small>/{{ h.of }}</small></em></div>
          <b>{{ h.t }}</b><span>{{ h.tip }}</span>
        </li>
      </ul>
    </section>
    </div>

    <!-- 오른쪽: 다가오는 일정 · 최근 기록. 각 최대 5줄, 두 상자는 늘 같은 크기(일정 화면 달력 높이와 맞춤) -->
    <aside class="hm-side">
      <div class="hm-card">
        <div class="hm-ch"><b>다가오는 일정</b><button v-if="soon.length" class="hm-more" @click="router.push('/calendar')">일정 보기<Icon n="right" :s="13" /></button></div>
        <ul v-if="soon.length" class="hm-soon">
          <li v-for="e in soon" :key="e.id" :class="[e.kind, { done: e.done }]" :style="{ '--k': e.color }" @click="router.push('/calendar')">
            <span class="hm-day"><b :class="{ lg: e.d.length > 6 }">{{ e.d }}</b><small>{{ e.w }}</small></span>
            <div><b>{{ e.title }}</b><small>{{ e.sub }}</small></div>
          </li>
        </ul>
        <div v-else class="hm-empty2"><Icon n="cal" :s="22" /><b>2주 안에 일정이 없습니다.</b><button class="hm-more" @click="router.push('/calendar')">일정 추가하기<Icon n="right" :s="13" /></button></div>
      </div>
      <div class="hm-card">
        <div class="hm-ch"><b>최근 기록</b></div>
        <ul v-if="recent.length" class="hm-rec">
          <li v-for="x in recent" :key="x.key" @click="router.push(x.to)">
            <span class="mdb" :class="x.mode">{{ x.ml }}</span>
            <div><b>{{ x.name }}</b><small>{{ x.seq }}회차 · {{ x.when }}</small></div>
            <em>{{ x.score }}</em>
          </li>
        </ul>
        <div v-else class="hm-empty2"><Icon n="chart" :s="22" /><b>아직 기록이 없습니다.</b><span>심사를 시작하면 이곳에 점수가 쌓입니다.</span></div>
      </div>
    </aside>
    </div>

    <template #overlay>
      <EditProposalModal v-if="editing" :p="editing" @close="editing = null" />
      <FailureDetailModal v-if="failing" :key="failing.id" :p="failing" @close="failingId = null" />
      <Confirm v-if="removing" title="제안을 삭제할까요?" icon="x" tone="red" danger ok="삭제" cancel="취소" @ok="doRemove" @cancel="removing = null">
        <p><b>{{ removing.name }}</b><br>{{ lossText(removing) }}<br>내 정보 &gt; 삭제 내역에서 되돌릴 수 있습니다.</p>
      </Confirm>
    </template>
  </AppShell>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, ui, sorted, SORTS, openAdd, openProposal, deleteProject, getProposal, fmtDate, fmtMD, dday, toast, generating, sessLabel, modeSessions, catOf, lossText, genLabel, prepStep, openStart, ymd, todayYmd } from '../lib/store'
import { MODES } from '../lib/panel'
import { inbox } from '../lib/notifications'
import { LIVE } from '../lib/mode'
import { loadProjects, pollHomeProjects } from '../lib/store'
import { sessionResult, avgScore, f1 } from '../lib/scoring'
import { normalizeSessionScores } from '../lib/dashboardData'
import { habits } from '../lib/habits'
import { mapServerReport } from '../lib/sessionReportData'
import { projects as projectApi } from '../lib/api'
import { METRICS } from '../lib/templates'
import { reportLocation } from '../lib/homeReports'
import AppShell from '../components/AppShell.vue'
import SelectBox from '../components/SelectBox.vue'
import EditProposalModal from '../components/EditProposalModal.vue'
import Confirm from '../components/Confirm.vue'
import Icon from '../components/Icon.vue'
import PrepButton from '../components/PrepButton.vue'
import FailureDetailModal from '../components/FailureDetailModal.vue'
import EmptyArt from '../components/EmptyArt.vue'

const sortOpts = SORTS.map(([v, t]) => ({ v, t }))
const router = useRouter()
const editing = ref(null)
// 이전 목록 응답이 끝나면 다음 폴링을 예약한다.
let poll = 0
let mounted = false
const controller = new AbortController()
function pollDelay() {
  const processing = store.proposals.some(p => p.scoringSession || prepStep(p) === 'gen')
  return inbox.connected && !processing ? 30000 : 5000
}
async function pollProjects() {
  await pollHomeProjects(controller.signal)
  if (mounted) poll = setTimeout(pollProjects, pollDelay())
}
onMounted(async () => {
  if (!LIVE) return
  mounted = true
  const err = await loadProjects()
  if (!mounted) return
  if (err) toast(err)
  poll = setTimeout(pollProjects, pollDelay())
})
onBeforeUnmount(() => {
  mounted = false
  controller.abort()
  clearTimeout(poll)
})
const removing = ref(null)
const failingId = ref(null)
const failing = computed(() => getProposal(failingId.value))
watch(() => failing.value?.status, status => {
  if (status !== 'failed') failingId.value = null
})
// 분석 실패 알림을 눌러 들어오면(?project=…&fail=1) 그 제안의 실패 이유 창을 바로 엶
const route = useRoute()
watch(() => [route.query.fail, route.query.project, getProposal(route.query.project)?.status], () => {
  if (route.query.fail !== '1') return
  const p = getProposal(route.query.project)
  if (!p) return
  if (p.status === 'failed') failingId.value = p.id
  router.replace({ query: { project: route.query.project } })
}, { immediate: true })
// 제안 검색: 이름 · 올린 파일 이름으로 찾기
const q = ref('')
const hit = (p) => {
  const k = q.value.trim().toLowerCase()
  if (!k) return true
  return p.name.toLowerCase().includes(k) || Object.values(p.files || {}).flat().some((f) => (f.name || '').toLowerCase().includes(k))
}
const rows = computed(() => sorted().filter(hit).map((p) => {
  const counts = ['practice', 'real'].map((mode) => ({
    k: mode, l: MODES[mode].label, n: p.live ? p.sessionCounts[mode.toUpperCase()] : modeSessions(p, mode).length,
  })).filter((c) => c.n)
  const mockScores = p.live ? [] : p.sessions.filter((s) => s.report >= 100).slice(-2).map((s) => ({
    mode: s.mode, average: avgScore(sessionResult(p, s.no)), to: `/proposals/${p.id}/sessions/${s.no}`,
  }))
  const latest = p.live ? p.latestScore && {
    ...p.latestScore, mode: p.latestScore.mode.toLowerCase(), to: reportLocation(p.latestScore.sessionId, p.id),
  } : mockScores.at(-1)
  const scoringTo = p.live
    ? p.scoringSession && reportLocation(p.scoringSession.sessionId, p.id)
    : generating(p) && `/proposals/${p.id}/report`
  const icon = p.run ? 'pause' : p.status === 'nofiles' ? 'upload' : p.status === 'analyzing' ? 'clock' : counts.length ? 'chart' : 'file'
  return {
    p, icon, kind: p.status === 'ready' ? (counts.length ? 'has' : 'new') : 'wait',
    dd: dday(p.date), counts, latest, scoringTo, // 이전 회차와의 점수 차는 홈에 표시하지 않음
    files: p.status === 'nofiles' ? '자료 등록 후 시작할 수 있습니다.' : '', // 업로드 · 파싱 · 임베딩 개수는 화면에 보이지 않음(진행률은 버튼에)
    // 시작 버튼: (심사위원을 바꿨으면) 질문 생성 중 → 시작
    step: prepStep(p),
  }
}))
// 다가오는 일정: 오늘부터 2주 안의 발표일과 직접 넣은 일정
const WEEK = ['일', '월', '화', '수', '목', '금', '토']
const soon = computed(() => {
  const from = todayYmd()
  const to = ymd(new Date(Date.now() + 14 * 86400000))
  const out = []
  for (const p of store.proposals) if (p.date && p.date >= from && p.date <= to) out.push({ id: 'p' + p.id, kind: 'pres', color: store.presCat.color, date: p.date, title: `${p.name} 발표`, sub: dday(p.date).label })
  for (const e of store.events) if (e.end >= from && e.start <= to) {
    const date = e.start < from ? from : e.start
    const name = getProposal(e.pid)?.name
    // 기간 일정은 날짜 상자에 '11.23~25'처럼 시작~끝을 함께 (아래 줄에는 넣지 않음)
    out.push({ id: e.id, kind: 'ev', done: e.done, color: catOf(e.cat).color, date, end: e.start !== e.end ? e.end : null, title: e.title, sub: [e.allDay ? '하루 종일' : [e.t1, e.t2].filter(Boolean).join('~'), name].filter(Boolean).join(' · ') })
  }
  return out.sort((a, b) => a.date.localeCompare(b.date)).slice(0, 5).map((e) => {
    const d = new Date(e.date + 'T00:00:00')
    let label = `${d.getMonth() + 1}.${d.getDate()}`
    if (e.end) { const x = new Date(e.end + 'T00:00:00'); label += x.getMonth() === d.getMonth() ? `~${x.getDate()}` : `~${x.getMonth() + 1}.${x.getDate()}` }
    let w = WEEK[d.getDay()]
    if (e.end) w += `~${WEEK[new Date(e.end + 'T00:00:00').getDay()]}` // 기간이면 요일도 '월~수'
    return { ...e, d: label, w }
  })
})
// 최근 기록: 모든 제안의 회차 중 최근 5개
// 실서버: 제안 목록에는 회차가 안 옴(sessions 가 늘 빈 배열) → 회차가 있는 제안마다 회차 점수 목록을 받아서 모음
//         (회차 수 · 마지막 회차 시각이 바뀐 제안만 다시 받음)
const liveRecentRows = ref([])
const liveRecentCache = new Map()
watch(() => (LIVE ? store.proposals.filter((p) => p.live && p.sessionCount > 0).map((p) => `${p.id}:${p.sessionCount}:${p.lastSessionAt}`).join(',') : ''), async (key, _, onCleanup) => {
  if (!key) { liveRecentRows.value = []; return }
  let active = true
  onCleanup(() => { active = false })
  const lists = await Promise.all(key.split(',').map(async (k) => {
    if (liveRecentCache.has(k)) return liveRecentCache.get(k)
    const pid = k.split(':')[0]
    try {
      const rows = normalizeSessionScores(await projectApi.sessionScores(pid)).map((r) => ({ ...r, pid }))
      liveRecentCache.set(k, rows)
      return rows
    } catch { return [] } // 못 받은 제안은 빼고 (다음 변경 때 다시 시도)
  }))
  if (active) liveRecentRows.value = lists.flat()
}, { immediate: true })
const liveRecent = computed(() => liveRecentRows.value
  .filter((r) => r.average != null) // 채점이 끝난 회차만 (목업 report >= 100 과 같게)
  .map((r) => ({ r, p: getProposal(r.pid) })).filter((x) => x.p)
  .sort((a, b) => (Date.parse(b.r.at) || 0) - (Date.parse(a.r.at) || 0)).slice(0, 5)
  .map(({ p, r }) => ({ key: `${p.id}:${r.sessionId}`, name: p.name, mode: r.mode, ml: MODES[r.mode].label, seq: r.roundNumber, when: r.at ? fmtMD(r.at) : '-', score: f1(r.average), to: `/proposals/${p.id}/sessions/${r.sessionId}` })))
const recent = computed(() => (LIVE ? liveRecent.value : mockRecent.value))
const mockRecent = computed(() => store.proposals.flatMap((p) => p.sessions.filter((s) => s.report >= 100).map((s) => ({ p, s })))
  .sort((a, b) => b.s.at - a.s.at).slice(0, 5)
  .map(({ p, s }) => ({ key: p.id + s.no, name: p.name, mode: s.mode, ml: MODES[s.mode].label, label: sessLabel(s), seq: s.seq || s.no, when: fmtMD(s.at), score: avgScore(sessionResult(p, s.no)).toFixed(1), to: `/proposals/${p.id}/sessions/${s.no}` })))

// 자주 하는 실수: 최근 10회차
const HABIT_N = 10
const HABIT_MIN = 3 // 이보다 적으면 비율을 보여 주지 않음
const habitSessions = computed(() => store.proposals.flatMap((p) => (p.live ? [] : p.sessions.filter((s) => s.report >= 100).map((s) => ({ p, s }))))
  .sort((a, b) => b.s.at - a.s.at).slice(0, HABIT_N))
// 실서버: 회차가 있는 제안마다 회차 보고서를 받아(제안별 최근 회차가 바뀔 때만 다시 받음) 완료 시각 순 최근 10회차
const liveHabit = ref([])
const liveHabitCache = new Map()
watch(() => (LIVE ? store.proposals.filter((p) => p.live && p.latestScore).map((p) => `${p.id}:${p.latestScore.sessionId}`).join(',') : ''), async (key, _, onCleanup) => {
  if (!key) { liveHabit.value = []; return }
  let active = true
  onCleanup(() => { active = false })
  const lists = await Promise.all(key.split(',').map(async (k) => {
    if (liveHabitCache.has(k)) return liveHabitCache.get(k)
    try {
      const data = await projectApi.dashboardOverview(k.split(':')[0])
      const list = (data?.sessions || []).filter((x) => x.report).map((x) => {
        const rep = mapServerReport({ status: 'EVALUATED', report: x.report, bookmarkedQuestionRefs: [] })
        return { at: Date.parse(x.completedAt || x.endedAt || x.startedAt) || 0, questions: rep.ordered.map((q) => ({ scores: q.scores, tail: q.tails.length > 0 })) }
      })
      liveHabitCache.set(k, list)
      return list
    } catch { return [] } // 못 받은 제안은 빼고 계산 (다음 변경 때 다시 시도)
  }))
  if (active) liveHabit.value = lists.flat().sort((a, b) => b.at - a.at).slice(0, HABIT_N)
}, { immediate: true })
const habitResults = computed(() => (LIVE ? liveHabit.value : habitSessions.value.map(({ p, s }) => sessionResult(p, s.no))))
const habitCount = computed(() => habitResults.value.length)
const habitList = computed(() => habits(habitResults.value, METRICS).slice(0, 3))

async function doRemove() {
  const { id, name: n } = removing.value
  removing.value = null
  const err = await deleteProject(id)
  toast(err || `${n} 제안을 삭제했습니다.`)
}
</script>

<style scoped>
.hm-t tr.highlighted { outline: 2px solid var(--pri, #6264cf); outline-offset: -2px }
/* 왼쪽 표 + 오른쪽 두 칸. 제안이 많아지면 페이지가 아래로 길어집니다. */
/* 화면 높이(헤더 64 + 위아래 여백 48 제외)를 꽉 채움. 오른쪽 두 칸은 같은 크기, 칸 안 5줄도 같은 높이 */
.hm-wrap { display: grid; grid-template-columns: minmax(0, 1fr) 360px; gap: 20px; align-items: start; }
/* 내 제안 상자: 제안 수만큼 늘어나다가 화면 높이(--fullH)에 닿으면 상자 안의 표만 스크롤 (머리줄은 고정) */
.hm-wrap { --cardH: calc((var(--fullH) - 20px) / 2) } /* 좌우 상자 높이를 같은 값으로 */
/* 자주 하는 실수(기록이 있을 때): 3칸이 들어가는 원래 크기 그대로, 바닥을 최근 기록 끝선에 고정.
   내 제안: 기본 높이 = 다가오는 일정 끝선(제안 3개까지). 4개부터는 제안 수에 맞춰 늘어나고,
   자주 하는 실수 바로 위까지 닿으면 그 안에서 스크롤. 둘 사이는 비어 있어도 됨 */
.hm-left { max-height: var(--fullH); display: flex; flex-direction: column; gap: 20px; min-width: 0 }
.hm-left.habit { height: var(--fullH) }
.hm-left.habit .hm-habit { margin-top: auto }
.hm-box { flex: 0 1 auto; min-height: var(--cardH); display: flex; flex-direction: column; background: var(--card); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--sh); overflow: hidden }
.hm-hd { flex: none }
.hm-scroll { flex: 1; min-height: 0; overflow-y: auto; scrollbar-gutter: stable } /* 스크롤 자리를 처음부터 비워 둬서, 스크롤이 생겨도 표가 옆으로 밀리지 않음 */
.hm-head { flex: none; overflow-y: hidden; scrollbar-gutter: stable; background: var(--soft); border-top: 1px solid var(--line); border-bottom: 1px solid var(--line) }
.hm-head .hm-t th { border: 0 }
.hm-scroll .hm-nores { border-top: 0 }
.hm-side { --rowH: calc((var(--cardH) - 64px) / 5); display: flex; flex-direction: column; gap: 20px; position: sticky; top: 0 }
.hm-card { height: var(--cardH); display: flex; flex-direction: column; min-height: 0; background: var(--card); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--sh); padding: 20px 22px 10px }
.hm-card > ul { display: flex; flex-direction: column }
.hm-card > ul > li { height: var(--rowH); flex: none }
.hm-card > .hm-none { padding: 4px 0 12px }
/* 두 상자는 늘 같은 크기(일정 화면 달력과 같은 높이). 비어 있으면 가운데에 안내 */
.hm-empty2 { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; padding-bottom: 12px; color: var(--ink4); text-align: center }
.hm-empty2 b { font-size: 14px; color: var(--ink2) }
.hm-empty2 span { font-size: 12px; color: var(--ink3) }
.hm-ch { display: flex; align-items: center; justify-content: space-between; margin-bottom: 12px }
.hm-ch b { font-size: 16px; color: var(--ink) }
.hm-more { border: 0; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink3); cursor: pointer; display: flex; align-items: center; gap: 2px }
.hm-more:hover { color: var(--pri) }
.hm-none { font-size: 13px; padding: 6px 0 4px }
.hm-soon, .hm-rec { list-style: none; display: flex; flex-direction: column }
.hm-soon li, .hm-rec li { display: flex; align-items: center; gap: 14px; padding: 0; border-top: 1px solid var(--line); cursor: pointer; min-width: 0 }
.hm-soon li:first-child, .hm-rec li:first-child { border-top: 0 }
.hm-soon li > div, .hm-rec li > div { flex: 1; min-width: 0 }
.hm-soon li > div b, .hm-rec li > div b { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; font-size: 14px; line-height: 1.35; color: var(--ink); overflow: hidden; word-break: keep-all; overflow-wrap: anywhere }
.hm-soon li > div small, .hm-rec li > div small { display: block; margin-top: 2px; font-size: 12px; line-height: 1.4; color: var(--ink3); word-break: keep-all; overflow-wrap: anywhere } /* 시간 · 제안 이름이 길면 줄바꿈 (잘리지 않게) */
.hm-soon li:hover b, .hm-rec li:hover b { color: var(--pri) }
.hm-soon li.done > div b { text-decoration: line-through; color: var(--ink3) } /* 완료한 일정 */
.hm-day { width: 86px; flex: none; text-align: center; border-radius: 8px; padding: 5px 0; background: var(--chip); border-left: 3px solid var(--k, #3b82f6) } /* 분류 색 */
.hm-day b { display: block; font-size: 14px; color: var(--ink); font-variant-numeric: tabular-nums; white-space: nowrap }
.hm-day b.lg { font-size: 12.5px; letter-spacing: -.02em } /* 달을 넘기는 기간(11.29~12.1)도 한 줄 안에 */
.hm-day small { display: block; font-size: 11px; color: var(--ink3) }
.hm-rec em { font-style: normal; font-size: 16px; font-weight: 800; color: var(--ink); font-variant-numeric: tabular-nums }
.hm-hd { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 20px 24px 16px }
.hm-hd h1 { font-size: 20px; font-weight: 800; letter-spacing: -.01em; color: var(--ink) }
.hm-hd p { margin-top: 3px; font-size: 13px; color: var(--ink3) }
.hm-tools { display: flex; align-items: center; gap: 8px }
.hm-q { display: flex; align-items: center; gap: 8px; width: 260px; height: 36px; padding: 0 10px 0 12px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field); color: var(--ink3) }
.hm-q:focus-within { border-color: var(--pri) }
.hm-q input { flex: 1; min-width: 0; border: 0; outline: 0; background: transparent; font: inherit; font-size: 14px; color: var(--ink) }
.hm-q button { width: 22px; height: 22px; border: 0; border-radius: 6px; background: var(--seg); color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.hm-nores { padding: 40px 20px; text-align: center; font-size: 14px; color: var(--ink3); border-top: 1px solid var(--line) }
.hm-sort { width: 140px; flex: none }
/* 정렬 고르기: 다른 화면의 고르기 상자와 같은 모양, 높이만 옆 검색칸 · 버튼(36)에 맞춤 */
.hm-tools :deep(.sb-btn) { height: 36px; font-size: 13px; padding: 0 10px 0 12px }

/* 칸 너비: 화면 폭에 따라 줄여서 제안 이름 칸이 항상 넉넉하게 */
.hm-t .c-d { width: 134px } .hm-t .c-r { width: 132px } .hm-t .c-s { width: 120px } .hm-t .c-a { width: 168px } .hm-t .c-o { width: 76px } /* 발표일 · 기록 · 최근 점수에 여유 (제안 칸을 조금 줄임) */
@media (max-width: 1439px) {
  .hm-t .c-d { width: 140px } .hm-t .c-r { width: 140px } .hm-t .c-s { width: 118px } .hm-t .c-a { width: 168px } .hm-t .c-o { width: 70px }
  .hm-t th, .hm-t td { padding-left: 10px; padding-right: 10px }
}
@media (max-width: 1360px) {
  .hm-wrap { grid-template-columns: minmax(0, 1fr) 300px }
  .hm-t .c-r { width: 76px }
  .hm-cnt { flex-direction: column }
}
@media (max-width: 1180px) {
  .hm-wrap { grid-template-columns: minmax(0, 1fr) 270px }
  .hm-t .c-d { width: 116px } .hm-t .c-s { width: 96px } .hm-t .c-a { width: 160px } .hm-t .c-o { width: 66px }

  .hm-hd { flex-wrap: wrap } .hm-q { width: 200px }
}
/* 좁은 창에서는 오른쪽 두 상자를 표 아래로 옮긴다. */
@media (max-width: 1100px) {
  .hm-wrap { grid-template-columns: 1fr }
  .hm-side { position: static; display: grid; grid-template-columns: 1fr 1fr }
  .hm-left, .hm-left.habit { max-height: none; height: auto } .hm-box { min-height: 0; max-height: 70vh }
}
/* 자주 하는 실수 */
.hm-habit { flex: none; display: flex; flex-direction: column; background: var(--card); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--sh); padding: 18px 22px 10px; min-height: 0 }
.hm-habit .hm-ch { justify-content: flex-start; gap: 10px; margin-bottom: 6px }
.hm-habit .hm-ch small { font-size: 12px; color: var(--ink3) }
/* 세 칸을 나란히 (가로로 길게 늘어지지 않게) */
.hm-habit ul { list-style: none; margin: 4px 0 10px; padding: 0; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); grid-template-rows: auto auto auto; column-gap: 12px }
.hm-habit .hb-none { margin: 6px 0 14px; font-size: 13px; color: var(--ink3) }
.hm-habit li { grid-row: span 3; display: grid; grid-template-rows: subgrid; row-gap: 6px; align-content: start; padding: 12px 14px; border-radius: 10px; background: var(--soft); border: 1px solid var(--line) }
.hm-habit .hb-top { display: flex; align-items: baseline; gap: 6px }
.hm-habit li em { font-style: normal; font-size: 22px; font-weight: 800; color: var(--bad); font-variant-numeric: tabular-nums; line-height: 1 }
.hm-habit li em small { font-size: 13px; font-weight: 700; margin-left: 1px; color: var(--ink3) } /* '/전체'는 회색, 받은 개수만 빨강 */
.hm-habit li b { font-size: 13.5px; font-weight: 700; color: var(--ink); line-height: 1.45; word-break: keep-all }
.hm-habit li span { font-size: 12px; line-height: 1.45; color: var(--ink3); word-break: keep-all }
:global([data-theme=dark] .hm-habit li span) { color: var(--ink2) } /* 다크: 도움말이 너무 흐려 한 단계 밝게 */
.hm-habit li .of { font-size: 12px; font-weight: 600; color: var(--ink2); white-space: nowrap }
/* 세 칸의 숫자 · 제목 · 도움말이 같은 줄에 오도록 줄을 함께 씀(subgrid) */
@media (max-width: 900px) { .hm-habit ul { grid-template-columns: 1fr; grid-template-rows: none; row-gap: 12px } .hm-habit li { grid-row: auto; display: flex; flex-direction: column } }
.hm-habit .hm-empty2 { padding: 18px 0 14px }
@media (max-width: 900px) {
  .hm-q { width: 150px }
  .hm-t .c-d { width: 0 }
  .hm-t th:nth-child(2), .hm-t td:nth-child(2) { padding: 0; overflow: hidden; visibility: hidden }
}
@media (max-height: 700px) {
  .hm-day small { display: none } /* 낮은 화면: 날짜 상자는 한 줄(요일 숨김) */
  .hm-soon li > div small, .hm-rec li > div small { display: none }
}
/* 화면 높이가 낮으면 오른쪽 줄 글자 · 여백을 줄여서 상자 안에 들어가게 */
@media (max-height: 820px) {
  .hm-card { padding: 14px 18px 6px }
  .hm-ch { margin-bottom: 6px }
  .hm-soon li > div b, .hm-rec li > div b { font-size: 13px }
  .hm-soon li > div small, .hm-rec li > div small { font-size: 11px; margin-top: 1px }
  .hm-day { width: 80px; padding: 2px 0 }
  .hm-day b { font-size: 13px }
  .hm-rec em { font-size: 15px }
  .hm-t td { padding-top: 14px; padding-bottom: 14px }
}
.hm-t { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: 14px }
.hm-t th { text-align: left; font-size: 13px; font-weight: 600; color: var(--ink3); padding: 10px 16px; border-top: 1px solid var(--line); border-bottom: 1px solid var(--line); background: var(--soft) }
.hm-t th:first-child, .hm-t td:first-child { padding-left: 24px; padding-right: 8px }
.hm-t th:last-child, .hm-t td:last-child { padding-right: 16px }
.hm-t td { padding: 22px 16px; border-bottom: 1px solid var(--line); vertical-align: middle; color: var(--ink) }
.hm-t tbody tr { cursor: pointer; transition: background .12s }
.hm-t tbody tr:hover { background: var(--soft) }
.hm-t tbody tr:last-child td { border-bottom: 0 }
.hm-name { display: flex; align-items: center; gap: 14px; min-width: 0 }
.hm-name > div { min-width: 0 }
.hm-name b { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; font-size: 15px; font-weight: 700; line-height: 1.35; overflow: hidden; word-break: keep-all; overflow-wrap: anywhere } /* 이름이 길면 두 줄까지 (한 줄에서 잘리지 않게) */
.hm-name small { display: block; margin-top: 3px; font-size: 13px; color: var(--ink3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.hm-ic { width: 34px; height: 34px; border-radius: 50%; flex: none; display: flex; align-items: center; justify-content: center; background: var(--seg); color: var(--ink3) }
.hm-ic.has { background: var(--chip); color: var(--chipT) }
.hm-dw { display: inline-flex; align-items: center; justify-content: center } /* 날짜와 D-day를 같은 높이에 */
.hm-dw .bdg { line-height: 1 }
.hm-d { font-variant-numeric: tabular-nums; color: var(--ink2); margin-right: 10px; white-space: nowrap }
.hm-t td:nth-child(2) { white-space: nowrap }
/* 발표일 · 기록 · 최근 점수는 가운데 정렬 */
.hm-t th:nth-child(2), .hm-t th:nth-child(3), .hm-t th:nth-child(4), .hm-t td:nth-child(2), .hm-t td:nth-child(3), .hm-t td:nth-child(4) { text-align: center }
.hm-cnt { display: flex; justify-content: center; gap: 14px; white-space: nowrap; color: var(--ink3); font-size: 13px }
.hm-cnt span { display: inline-flex; align-items: center; gap: 4px }
.hm-cnt b { color: var(--ink); font-size: 14px; line-height: 1; position: relative; top: -.5px } /* 숫자는 한글보다 낮아 보여서 0.5px 올림 */
.hm-cnt .real b { color: var(--pri) }
.hm-sc { display: flex; align-items: center; justify-content: center; gap: 10px }
.hm-sc .mdb { margin-right: 0 }
.hm-sc b { font-size: 16px; font-weight: 800; font-variant-numeric: tabular-nums; min-width: 34px; line-height: 1; position: relative; top: 1px }
.hm-score-link { display: inline-flex; align-items: center; gap: 4px; color: inherit; text-decoration: none }
.hm-score-link:hover b { text-decoration: underline }
.hm-sc small { font-variant-numeric: tabular-nums; white-space: nowrap; color: var(--ink3) }
.hm-sc .up { color: var(--pri) }
.hm-sc .down { color: var(--bad, #b42318) }
.hm-act { text-align: right }
.hm-act .btn { min-width: 0 }
.btn.sm { height: 32px; padding: 0 12px; font-size: 12px }
.hm-act .btn.sm { gap: 6px }
.hm-act .btn.hm-fail { color: var(--bad); border-color: var(--badLn); background: var(--badBg); gap: 4px } .hm-act .btn.hm-fail:hover { background: var(--bad); border-color: var(--bad); color: #fff }
.hm-act .btn.hm-wide { width: 100%; max-width: 160px; min-width: 0; padding: 0 8px; justify-content: center; font-size: 13px; font-variant-numeric: tabular-nums }
.hm-progress-label { white-space: normal; line-height: 1.15; text-align: center }
.hm-question-status { display: block; margin-top: 4px; color: var(--ink3); font-size: 12px }
.hm-gen { color: var(--chipT); background: var(--chip); border-color: transparent; gap: 7px }
.hm-gen .spin { width: 12px; height: 12px; border-width: 2px }
.hm-ops { text-align: right; white-space: nowrap }
.hm-ib { width: 30px; height: 30px; border: 0; border-radius: 8px; background: transparent; color: var(--ink3); cursor: pointer; display: inline-flex; align-items: center; justify-content: center }
.hm-ib:hover { background: var(--seg); color: var(--ink) }
.hm-ib.r:hover { color: var(--bad); background: var(--badBg) }
.hm-empty { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 70px 20px 80px; border-top: 1px solid var(--line); text-align: center }
.hm-empty b { font-size: 16px; color: var(--ink) }
.hm-empty p { font-size: 13px; color: var(--ink3) }
.hm-ei { width: 56px; height: 56px; border-radius: 50%; background: var(--chip); color: var(--chipT); display: flex; align-items: center; justify-content: center; margin-bottom: 6px }
/* 이어서 하기: 연보라로 채워 '심사 시작'(진한 보라)과 구별 */
.hm-resume { background: var(--chip); border-color: color-mix(in srgb, var(--pri) 35%, transparent); color: var(--chipT); font-weight: 700 }
.hm-resume:hover { border-color: var(--pri) }

@media screen and (max-width: 719px) {
  .hm-wrap, .hm-side { grid-template-columns: minmax(0, 1fr); gap: 12px }
  .hm-left, .hm-box { height: auto; max-height: none; min-width: 0 }
  .hm-hd { padding: 14px; gap: 10px }
  .hm-tools { width: 100%; flex-wrap: wrap }
  .hm-tools .hm-q { width: auto; flex: 1 0 100% }
  .hm-sort { width: auto; flex: 1 }
  .hm-scroll { overflow: visible; scrollbar-gutter: auto; padding: 0 12px 12px }
  .hm-head, .hm-t colgroup { display: none }
  .hm-t, .hm-t tbody { display: block }
  .hm-t tbody { display: grid; gap: 8px }
  .hm-t tr { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr) auto; gap: 8px; padding: 10px; border: 1px solid var(--line); border-radius: 10px }
  .hm-t td, .hm-t td:first-child, .hm-t td:last-child, .hm-t td:nth-child(2) { padding: 0; border: 0; min-width: 0; text-align: left; visibility: visible; overflow: visible }
  .hm-t td:first-child { grid-column: 1 / 3; grid-row: 1 }
  .hm-t td:last-child { grid-column: 3; grid-row: 1; justify-self: end }
  .hm-t td:nth-child(2) { white-space: normal }
  .hm-t td[data-mobile-label]::before { content: attr(data-mobile-label); display: block; font-size: 11px; color: var(--ink3) }
  .hm-t td.hm-act { grid-column: 1 / -1 }
  .hm-act .btn.hm-wide { max-width: none; min-height: 40px }
  .hm-t td[colspan] { grid-column: 1 / -1 }
  .hm-name { gap: 8px }
  /* 카드 아래 세 칸: 발표일은 왼쪽, 기록은 가운데, 최근 점수는 오른쪽 (이름과 값을 같은 쪽에 맞춤) */
  .hm-dw { flex-wrap: wrap; justify-content: flex-start; row-gap: 2px }
  .hm-d { margin-right: 6px }
  .hm-t td[data-mobile-label="기록"] { text-align: center }
  .hm-cnt { flex-direction: column; align-items: center; gap: 2px }
  .hm-t td[data-mobile-label="최근 점수"] { text-align: right }
  .hm-sc { justify-content: flex-end; gap: 6px }
}
</style>
