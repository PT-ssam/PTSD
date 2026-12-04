<!-- 대시보드: 종합 · 연습 · 실전 · 북마크 탭. 연습 = 주제별 점수 변화(목업), 실전 = 회차 추이.
     Astryx dashboard 템플릿 참고: 그려지는 추이 그래프 + 지표 카드(작은 추이선) + 구성 막대 -->
<template>
  <AppShell nav="대시보드" :active="p?.id" @add="openAdd()">
    <div v-if="p" class="db-wrap">
      <div class="mh">
        <div>
          <h1>{{ p.name }}<span v-if="p.date" class="bdg" :class="{ bad: dd.n <= 3 && dd.n >= 0 }">{{ dd.label }}</span></h1>
          <p><b class="db-dl">발표 예정일</b> {{ p.date ? fmtDate(p.date) : '미정' }}</p><!-- 날짜가 없어도 줄을 남겨 제안을 바꿔 볼 때 화면 높이가 흔들리지 않게 -->
        </div>
        <div class="mhr">
          <!-- 종합 탭에서만. 결과가 나온 회차가 2개 이상이면 누적 보고서, 1개면 그 회차의 보고서 -->
          <button v-if="allTab || none" class="btn" :class="{ off: !doneN }" :disabled="!doneN" @click="print"><Icon n="pdf" :s="15" />{{ doneN === 1 ? '회차 보고서' : '누적 보고서' }}</button>
          <PrepButton v-if="prepStep(p) === 'gen'" :p="p" />
          <!-- 멈춘 회차가 있으면 '이어서 시작'(누르면 이어서 하기 확인 창). 비활성처럼 흐리게 두지 않음: 누르면 동작하므로 -->
          <button v-else class="btn pri" :disabled="p.live && p.server !== 'READY'" :class="{ off: !p.run && !!gen }" @click="startNext">{{ p.run ? '이어서 시작' : '심사 시작' }}<Icon n="right" :s="15" /></button>
        </div>
      </div>

      <!-- 모드 탭 -->
      <div class="db-tabs" role="tablist">
        <!-- 종합(시안): 연습 · 실전을 모아 분야별 연습량 · 연습과 실전 점수 비교 -->
        <button role="tab" :aria-selected="allTab" :class="{ on: !none && allTab }" :disabled="none" @click="setMode('all')">
          <Icon n="layers" :s="15" />종합<em>{{ modeDone('practice').length + modeDone('real').length }}</em>
        </button>
        <button v-for="m in ['practice', 'real']" :key="m" role="tab" :aria-selected="!sideTab && mode === m" :class="{ on: !none && !sideTab && mode === m }" :disabled="none || (!modeDone(m).length && !(!sideTab && mode === m))" @click="setMode(m)">
          <Icon :n="m === 'real' ? 'flag' : 'target'" :s="15" />{{ MODES[m].long }}<em>{{ modeDone(m).length }}</em>
        </button>
        <!-- 북마크: 회차 결과에서 북마크한 질문을 이 제안 기준으로 모아 봄 -->
        <button role="tab" :aria-selected="marksTab" :class="{ on: marksTab }" :disabled="!LIVE && (none || (!bookmarkCount && !marksTab))" @click="setMode('marks')">
          <Icon n="bookmark" :s="15" />북마크<em>{{ bookmarkCount }}</em>
        </button>
      </div>

      <BookmarkList v-if="marksTab && (LIVE || !none)" :key="p.id" :p="p"
        :server-items="liveBookmarks" :session-scores="liveScores" :loading="bookmarksLoading" :error="bookmarksError"
        @retry="bookmarkRetry++" @removed="removeBookmarkFromList" />
      <!-- 서버 조회 중 / 실패 상태 -->
      <div v-else-if="LIVE && scoresLoading" class="db-empty">
        <i class="spin" />
        <b>회차 점수를 불러오는 중입니다.</b>
      </div>
      <div v-else-if="LIVE && scoresError" class="db-empty">
        <b>{{ scoresError }}</b>
        <button class="btn pri lg" @click="reloadScores">다시 시도</button>
      </div>

      <!-- 연습 · 실전 · 북마크 모두 비어 있으면 탭은 전부 비활성, 아래에 안내만 (심사 시작은 오른쪽 위 버튼 하나) -->
      <!-- 기록이 하나도 없으면 상자 없이 배경 위 가운데 (현장데이터 빈 화면과 같게) -->
      <div v-else-if="none" class="db-empty bare">
        <EmptyArt />
        <b>아직 심사 기록이 없습니다.</b>
        <p>심사를 시작하면 회차별 점수와 추이가 이곳에 쌓입니다.</p>
      </div>

      <DashboardOverview v-else-if="allTab" :p="p" :server-scores="LIVE ? liveScores : null" />

      <div v-else-if="!allRes.length" class="db-empty">
        <EmptyArt />
        <b>{{ MODES[mode].long }} 기록이 없습니다.</b>
        <button class="btn pri lg" @click="startNext">{{ startLabel(p) }}</button>
      </div>

      <template v-else>
        <!-- 추이(왼쪽, 범례를 누르면 그 지표만) + 회차 기록 목록(오른쪽, 고정 폭 · 추이 높이에 맞춰 스크롤).
             분야 · 우호도 · 반복해서 낮은 주제처럼 쌓인 실력은 '종합' 탭에서 -->
        <div class="db-row">
        <!-- 연습: 위원 · 분야가 매번 달라 회차 추이 대신 '주제별 점수 변화' (같은 주제끼리 비교) · 실전: 늘 같은 기본 위원이라 회차 추이 -->
        <PracticeTopics v-if="mode === 'practice' && (!LIVE || liveQs.size)" class="db-trend" :rs="allRes" @open="openSessionReport" />
        <section v-else class="db-card db-trend">
          <!-- 지표는 한 번에 하나만 (기본: 평균). 고르는 칩은 제목 줄 오른쪽 -->
          <div class="db-ch">
            <div><b>회차별 지표 추이</b></div>
            <div class="db-lg" role="radiogroup" aria-label="지표">
              <button v-for="(m, i) in TREND_KEYS" :key="m" type="button" role="radio" :class="{ on: tPick === i }" :aria-checked="tPick === i" @click="tPick = i"><i :style="{ background: TREND_C[i] }" />{{ m }}</button>
            </div>
          </div>
          <TrendChart :series="series" :xs="xs" :draw-key="mode + tPick" :max-labels="30" />
        </section>
          <div class="db-side">
          <section class="db-card db-recs">
            <div class="db-ch"><div><b>{{ MODES[mode].label }} 기록</b></div></div>
            <ul>
              <li v-for="r in [...allRes].reverse()" :key="r.sessionId || r.no" tabindex="0" role="link" :aria-label="`${r.seq}회차 결과 보기`" @click="openSessionReport(r)" @keydown.enter.self="openSessionReport(r)">
                <div><b>{{ r.seq }}회차</b><small>{{ fmtMDHM(r.at) }}<template v-if="r.setup?.cats"> · {{ r.setup.cats.length ? r.setup.cats.join(' · ') : '전체 분야' }}</template><template v-else-if="r.questionCount != null"> · 질문 {{ r.questionCount }}개</template></small>
                  <!-- 그 회차의 구성: 위원 우호도 점 + 고른 분야 (연습은 회차마다 달라서 점수와 같이 봐야 함) -->
                  <span v-if="r.setup?.panel?.length" class="cond" :title="r.setup.panel.map((j) => `${j.key} · ${affinityOf(j).k}`).join('\n')"><i v-for="j in r.setup.panel" :key="j.id || j.key" :class="affinityOf(j).key" /></span>
                </div>
                <em :class="{ lo: avg4(r) != null && avg4(r) < LOW }">{{ avg4(r)?.toFixed(1) ?? '-' }}</em>
              </li>
            </ul>
          </section>
          </div>
        </div>
      </template>
    </div>

  </AppShell>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, ui, getProposal, dday, fmtDate, fmtMDHM, fmtDur, nextSeq, openAdd, generating, toast, sessLabel, prepStep, genLabel, openStart, startLabel, loadPreparationDetail } from '../lib/store'
import { LIVE } from '../lib/mode'
import { bookmarks, projects as projectApi } from '../lib/api'
import { createScoreLoader, getCachedScores } from '../lib/dashboardData'
import { METRICS, TEMPLATES } from '../lib/templates'
import { sessionResult, LOW, meanOf, nn, signed1 } from '../lib/scoring'
import { MODES, affinityOf } from '../lib/panel'
import { seatFromServer } from '../lib/livePanel'
import AppShell from '../components/AppShell.vue'
import TrendChart from '../components/TrendChart.vue'
import BookmarkList from '../components/BookmarkList.vue'
import Icon from '../components/Icon.vue'
import PrepButton from '../components/PrepButton.vue'
import EmptyArt from '../components/EmptyArt.vue'
import DashboardOverview from '../components/DashboardOverview.vue'
import PracticeTopics from '../components/PracticeTopics.vue'
import { overviewSessions } from '../lib/overviewReport'

const route = useRoute()
const router = useRouter()
const COLORS = ['#7c5cff', '#3a8bf5', '#e0448f', '#22a565']
const p = computed(() => getProposal(route.params.id))
watchEffect(() => { if (!p.value) router.replace('/') })
watch([() => p.value?.id, () => p.value?.live && prepStep(p.value) === 'gen'], ([id], _, onCleanup) => {
  if (!LIVE || !id) return
  let active = true
  let timer
  const controller = new AbortController()
  onCleanup(() => { active = false; controller.abort(); clearTimeout(timer) })
  async function refresh() {
    const project = p.value
    try {
      await loadPreparationDetail(project, controller.signal)
    } catch { /* 다음 조회에서 다시 확인한다. */ }
    if (active && (prepStep(p.value) === 'gen' || p.value.status === 'analyzing')) {
      timer = setTimeout(refresh, 5000)
    }
  }
  refresh()
}, { immediate: true })
const dd = computed(() => dday(p.value.date))
const gen = computed(() => generating(p.value))
const tpl = computed(() => TEMPLATES[p.value.template])
const others = computed(() => store.proposals.filter((x) => x.sessions.some((s) => s.report >= 100)))

// LIVE 모드: 서버 session-scores 조회 (프로젝트 전환 시 늦은 응답 무시)
const liveScores = ref([])
const scoresLoading = ref(false)
const scoresError = ref('')
const scoreLoader = createScoreLoader((id) => projectApi.sessionScores(id))
async function reloadScores() {
  if (!LIVE || !p.value?.id) return
  const cached = getCachedScores(p.value.id)
  if (cached) {
    liveScores.value = cached
    scoresLoading.value = false
  } else {
    scoresLoading.value = true
  }
  scoresError.value = ''
  try {
    const res = await scoreLoader.load(p.value.id)
    if (res.stale) return
    liveScores.value = res.rows || []
  } catch (e) {
    if (!cached) {
      scoresError.value = e?.message || '회차 점수를 불러오지 못했습니다.'
      liveScores.value = []
    }
  } finally {
    scoresLoading.value = false
  }
}
watch(() => p.value?.id, (id) => {
  if (!LIVE) return
  liveScores.value = id ? (getCachedScores(id) || []) : []
  if (id) reloadScores()
}, { immediate: true })
onBeforeUnmount(() => scoreLoader.cancel())

const liveBookmarks = ref([])
const bookmarksLoading = ref(false)
const bookmarksError = ref('')
const bookmarkRetry = ref(0)
const bookmarkCount = computed(() => LIVE ? liveBookmarks.value.length : p.value?.marks?.length || 0)
// 보고서 화면을 떠난 뒤 성공한 저장도 현재 대시보드의 목록에 반영한다.
if (LIVE) onBeforeUnmount(bookmarks.onChange(() => { bookmarkRetry.value++ }))
watch([() => p.value?.id, bookmarkRetry], async ([id], [previousId], onCleanup) => {
  if (!LIVE || !id) return
  let active = true
  onCleanup(() => { active = false })
  if (id !== previousId) liveBookmarks.value = []
  bookmarksLoading.value = liveBookmarks.value.length === 0
  bookmarksError.value = ''
  try {
    const items = await bookmarks.list(id)
    if (active) liveBookmarks.value = items
  } catch (error) {
    if (active) bookmarksError.value = error.message || '북마크를 불러오지 못했습니다.'
  } finally {
    if (active) bookmarksLoading.value = false
  }
}, { immediate: true })

function removeBookmarkFromList({ sessionId, questionRef }) {
  liveBookmarks.value = liveBookmarks.value.filter(item => item.sessionId !== sessionId || item.questionRef !== questionRef)
}

// 모드: 주소의 ?mode= 를 따르고, 없으면 기록이 있는 쪽(최근 기록 모드)
const modeDone = (m) => (LIVE
  ? liveScores.value.filter((s) => s.mode === m)
  : p.value.sessions.filter((s) => s.mode === m && s.report >= 100))
const marksTab = computed(() => route.query.mode === 'marks')
const allTab = computed(() => route.query.mode === 'all' || !route.query.mode)
const sideTab = computed(() => marksTab.value || allTab.value)
// 끝난 회차도 북마크도 하나도 없는 제안
const none = computed(() => !modeDone('practice').length && !modeDone('real').length && !bookmarkCount.value)
const mode = computed(() => (['practice', 'real'].includes(route.query.mode) ? route.query.mode : (LIVE ? liveScores.value.at(-1)?.mode : p.value?.sessions.filter((s) => s.report >= 100).at(-1)?.mode) || 'practice'))
// 대시보드를 그냥 열면(?mode 없음) 종합 탭
const setMode = (m) => router.replace({ query: { mode: m } })

// 실서버: 회차 점수 목록엔 위원 구성이 없음 → 종합 API에서 회차별 참여 위원(우호도 점)을 받아 붙임
const livePanels = ref(new Map())
const liveQs = ref(new Map()) // 회차별 질문 · 점수 (연습 탭 '주제별 점수 변화'용)
watch(() => (LIVE && p.value?.id && liveScores.value.length ? `${p.value.id}:${liveScores.value.map((x) => x.sessionId).join(',')}` : ''), async (key, _, onCleanup) => {
  if (!key) { livePanels.value = new Map(); liveQs.value = new Map(); return }
  let active = true
  onCleanup(() => { active = false })
  try {
    const data = await projectApi.dashboardOverview(key.split(':')[0])
    if (!active) return
    livePanels.value = new Map((data?.sessions || []).map((x) => {
      const joined = new Set((x.participantPersonaIds || []).map(String))
      const seats = (x.personas || []).map(seatFromServer)
      return [String(x.sessionId), joined.size ? seats.filter((j) => joined.has(String(j.personaId))) : seats]
    }))
    liveQs.value = new Map(overviewSessions(data).map((x) => [x.sessionId, x.questions]))
  } catch { /* 못 받으면 점 없이 */ }
}, { immediate: true })
const allRes = computed(() => (LIVE
  ? modeDone(mode.value).map((s) => ({ ...s, seq: s.roundNumber, no: s.roundNumber, setup: livePanels.value.has(String(s.sessionId)) ? { panel: livePanels.value.get(String(s.sessionId)) } : s.setup, questions: liveQs.value.get(String(s.sessionId)) || [] }))
  : modeDone(mode.value).map((s) => ({ ...s, ...sessionResult(p.value, s.no) }))))
const openSessionReport = (r) => {
  if (LIVE && r.sessionId) return router.push(`/proposals/${p.value.id}/sessions/${r.sessionId}`)
  return router.push(`/proposals/${p.value.id}/sessions/${r.no}`)
}
const results = allRes
const lastR = computed(() => allRes.value.at(-1))
// 평균 점수(지표 4개, 10점 만점). 정확성 '해당 없음'(null)은 빼고 평균
const avg4 = (r) => {
  if (!r) return null
  if (LIVE && r.average != null) return r.average
  const m = meanOf(r.metrics)
  return m == null ? null : Math.round(m * 10) / 10
}
const lastAvg = computed(() => avg4(lastR.value))
// 비교 기준 = 직전 회차 (같은 모드)
const prevR = computed(() => results.value.at(-2))
// 변화: ▲ 1 / ▼ 0.5 / 같음 (빼기 기호만 쓰면 '-1회차'처럼 읽혀서 화살표로)
const chg = (x) => { const v = Math.round(x * 10) / 10; return v === 0 ? '-' : `${v > 0 ? '▲' : '▼'} ${Math.abs(v).toFixed(1)}` }
const signedN = signed1
const cls = (d) => (d > 0 ? 'up' : d < 0 ? 'dn' : '')
// 둘 중 하나라도 '해당 없음'이면 비교하지 않음(0으로 표시)

// 그래프에 보일 지표: 오른쪽 점수 칸의 지표 이름을 눌러 고름(아무것도 안 고르면 4개 모두)
// 추이 지표: 한 번에 하나 (0 = 평균, 1~4 = 지표). 같은 점수가 다른 점수처럼 보이지 않게 선 하나만 그림
const TREND_KEYS = ['평균', ...METRICS]
// 평균은 지표 4색(보라 · 파랑 · 분홍 · 초록)과 확실히 구분되게 검정 (다크 모드는 흰색)
const TREND_C = computed(() => [store.theme === 'dark' ? '#f2f0f8' : '#1f1b2e', ...COLORS])
const tPick = ref(0)
const series = computed(() => [{ label: TREND_KEYS[tPick.value], color: TREND_C.value[tPick.value], fill: tPick.value ? undefined : 'var(--pri)', values: results.value.map((r) => (tPick.value ? r.metrics[tPick.value - 1] : avg4(r))) }])
const xs = computed(() => results.value.map((r) => ({
  label: `${r.seq}회`, full: `${LIVE ? `${MODES[r.mode].label} ${r.seq}회차` : sessLabel(r)} · ${fmtMDHM(r.at)}`,
  sub: r.setup?.cats?.length ? `분야 ${r.setup.cats.join('·')}` : '',
})))
function spark(vs) {
  vs = nn(vs); if (!vs.length) return ''
  if (vs.length === 1) vs = [vs[0], vs[0]]
  const lo = Math.min(...vs) - 0.5, hi = Math.max(...vs) + 0.5
  return vs.map((v, i) => `${(i * 120) / (vs.length - 1)},${28 - ((v - lo) / (hi - lo)) * 26}`).join(' ')
}

const pick = ref(false)
const close = () => (pick.value = false)
onMounted(() => document.addEventListener('click', close))
onBeforeUnmount(() => document.removeEventListener('click', close))
function startNext() {
  if (p.value.run) return (ui.resume = p.value.id) // 이어서 하기 확인 창을 이 화면 위에
  if (gen.value) return toast('결과를 분석하는 중입니다. 잠시만 기다려 주세요.')
  openStart(p.value)
}
// 누적 보고서: 지금 보고 있는 모드만 정리
// 누적 보고서는 연습 · 실전을 한 문서에 함께 담습니다
const doneN = computed(() => (LIVE ? liveScores.value.length : p.value.sessions.filter((s) => s.report >= 100).length))
// 보고서: 2회 이상이면 누적, 1회면 그 회차 보고서
function print() {
  if (doneN.value >= 2) return router.push(`/proposals/${p.value.id}/summary`)
  if (LIVE) { const s = liveScores.value[0]; return s && router.push(`/proposals/${p.value.id}/sessions/${s.sessionId}/pdf`) }
  const s = p.value.sessions.find((x) => x.report >= 100)
  if (s) router.push(`/proposals/${p.value.id}/sessions/${s.no}/pdf`)
}
</script>

<style scoped>
/* 화면이 좁으면(창 반 나누기 + 왼쪽 목록 열림) 칸을 위아래로 - 본문 폭 기준(container query) */
.db-wrap { container-type: inline-size }
.db-dl { font-weight: 650; color: var(--ink) } /* 발표 예정일: 날짜 · 미정과 구분 */
@container (max-width: 900px) {
  .db-wrap .db-row { grid-template-columns: 1fr } /* 아래쪽 기본 규칙보다 우선하게 한 단계 더 구체적으로 */
  .db-wrap .db-recs ul { contain: none; max-height: 320px }
  .db-tw { overflow-x: auto }
  .db-tw > table { min-width: 940px }
}
/* 추이 그래프 옆에 최근 회차 점수 */
.db-avg { margin: 4px 0 12px; padding: 14px 16px; border-radius: 12px; background: var(--pri); color: #fff; display: flex; flex-direction: column; gap: 2px }
.db-avg small { font-size: 12px; font-weight: 700; opacity: .85 }
.db-avg b { font-size: 34px; font-weight: 800; line-height: 1.1; font-variant-numeric: tabular-nums }
.db-avg em { font-style: normal; font-size: 12px; font-weight: 600; opacity: .9 }
/* 변화 표시(▲▼ -)는 색 없이 같은 회색 */
.db-avg em.up { color: #c8ffe6 } .db-avg em.dn { color: #ffd0d8 }
/* 낮은 지표: 지표 이름은 줄 중간에서 끊지 않음(대응태도 한 덩어리) */
/* 기록 표: 칸 글자가 옆 칸으로 넘치지 않게 한 줄 + 말줄임 */
/* 표는 모두 가운데 정렬 (질문 주제처럼 긴 글만 왼쪽) */
.db-tabs { display: flex; align-items: flex-end; gap: 4px; border-bottom: 1px solid var(--line); margin-bottom: 18px }
.db-tabs button { display: flex; align-items: center; gap: 7px; height: 40px; padding: 0 14px; border: 0; border-bottom: 2px solid transparent; margin-bottom: -1px; background: none; font: inherit; font-size: 14px; font-weight: 600; color: var(--ink3); cursor: pointer }
.db-tabs button:hover { color: var(--ink) }
.db-tabs button.on { color: var(--ink); border-bottom-color: var(--pri) }
.db-tabs button:disabled { opacity: .4; cursor: default } .db-tabs button:disabled:hover { color: var(--ink3) } /* 기록 0개인 탭 */
.db-tabs em { font-style: normal; display: inline-flex; align-items: center; justify-content: center; height: 19px; min-width: 22px; padding: 0 6px; border-radius: 10px; background: var(--seg); color: var(--ink3); font-size: 11px; font-weight: 700; line-height: 1; font-variant-numeric: tabular-nums } /* 숫자를 배지 가운데에 */
.db-tabs button.on em { background: var(--chip); color: var(--chipT) }
.db-tabn { margin-left: auto; padding-bottom: 10px; font-size: 12px; color: var(--ink4) }

.db-card { background: var(--card); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--sh); padding: 18px 20px; margin-bottom: 16px }
.db-ch { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 14px }
.db-ch b { display: block; font-size: 15px; font-weight: 700; color: var(--ink); white-space: nowrap }
.db-ch small { display: block; margin-top: 2px; font-size: 12px; color: var(--ink3) }
.db-tools { display: flex; align-items: center; gap: 8px }
.seg span { cursor: pointer }
.btn.sm { height: 30px; padding: 0 10px; font-size: 12px }
.db-lg { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 6px }
.db-lg i { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px }
.db-lg button { display: inline-flex; align-items: center; height: 28px; padding: 0 11px; border: 1px solid var(--line); border-radius: 14px; background: var(--card); font: inherit; font-size: 12px; font-weight: 600; color: var(--ink2); cursor: pointer; transition: opacity .15s, border-color .15s }
.db-lg button:hover { border-color: var(--line2) }
.db-lg button.on { border-color: var(--pri); background: var(--chip); color: var(--chipT) }
.db-lgn { margin-left: auto; color: var(--ink3) }
.db-lgn em { font-style: normal; font-size: 10px; font-weight: 700; padding: 0 5px; border-radius: 4px; background: var(--seg); color: var(--ink3); margin-right: 3px }
.db-lgn em.low { background: var(--okBg); color: var(--ok) } .db-lgn em.high { background: var(--badBg); color: var(--bad) }
.db-warn { display: flex; align-items: center; gap: 6px; margin-top: 12px; padding: 9px 12px; border-radius: 8px; background: var(--soft); font-size: 12px; color: var(--ink2) }
.db-warn b { color: var(--pri); cursor: pointer; text-decoration: underline; text-underline-offset: 2px }

.db-strip { padding: 14px 20px }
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

.db-row { display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: 16px; align-items: stretch } /* 추이 + 회차 기록(고정 폭) */
.db-trend { --tc-h: clamp(300px, calc(100vh - 350px), 680px) } /* 추이 상자를 화면 아래까지(홈처럼 아래 여백 32px만): 세로 1~10 칸이 넉넉해짐 */
.db-row > .db-card { margin-bottom: 0 }
.db-side { display: flex; flex-direction: column; gap: 16px; min-width: 0 }
.db-side > .db-card { margin-bottom: 0 }
.db-side .db-recs { flex: 1; min-height: 0 }
.db-sum2 { font-size: 18px; font-weight: 800; color: var(--ink); font-variant-numeric: tabular-nums; white-space: nowrap }
.db-sum2 small { display: inline; margin: 0; font-size: 12px; font-weight: 600; color: var(--ink3) }
/* 회차 기록의 구성 조건 */
.db-recs .cond { display: flex; flex-wrap: wrap; align-items: center; gap: 3px; margin-top: 5px }
.db-recs .cond i { flex: none; width: 7px; height: 7px; border-radius: 50% }
.db-recs .cond i.friendly { background: var(--ok) } .db-recs .cond i.neutral { background: #8a8aa3 } .db-recs .cond i.hostile { background: var(--bad) }
.db-recs { display: flex; flex-direction: column }
.db-recs ul { flex: 1; min-height: 0; contain: size; /* 목록 길이가 줄 높이를 늘리지 않게: 추이 높이에 맞추고 스크롤 */ overflow-y: auto; scrollbar-gutter: stable; /* 스크롤바가 있든 없든 폭이 같게 (연습 · 실전) */ list-style: none; margin: 0 -8px; padding: 0 }
.db-recs li { display: grid; grid-template-columns: minmax(0, 1fr) 40px; align-items: center; gap: 8px; padding: 9px 8px; border-top: 1px solid var(--line); border-radius: 8px; cursor: pointer }
.db-recs li:first-child { border-top: 0 }
.db-recs li:hover, .db-recs li:focus-visible { background: var(--soft) } .db-recs li:focus-visible { outline: 2px solid var(--pri); outline-offset: -2px }
.db-recs li b { display: block; font-size: 13px; color: var(--ink) }
.db-recs li small { display: block; margin-top: 1px; font-size: 11.5px; color: var(--ink3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.db-recs li em { font-style: normal; font-size: 15px; font-weight: 800; color: var(--ink); text-align: right; font-variant-numeric: tabular-nums }
.db-recs li em.lo { color: var(--bad) }
.db-row > .db-card { min-width: 0 }
/* 회차가 많을 때: 추이 그래프 한 줄 전체, 최근 점수는 아래에 가로로 5칸 */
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

.db-int { font-size: 11px; font-weight: 700; padding: 1px 7px; border-radius: 5px; background: var(--seg); color: var(--ink2) }
.db-int.low { background: var(--okBg); color: var(--ok) } .db-int.high { background: var(--badBg); color: var(--bad) }
.db-empty { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 70px 20px; background: var(--card); border: 1px solid var(--line); border-radius: 14px; text-align: center }
.db-empty.bare { background: none; border: 0; min-height: calc(var(--fullH) - 140px); justify-content: center; padding: 0 20px }
.db-empty b { font-size: 16px; color: var(--ink) }
.db-empty p { font-size: 13px; color: var(--ink3); margin-bottom: 8px }
.hm-ei { width: 52px; height: 52px; border-radius: 50%; background: var(--chip); color: var(--chipT); display: flex; align-items: center; justify-content: center; margin-bottom: 4px }

@media screen and (max-width: 719px) {
  .db-kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px }
  .db-row { grid-template-columns: minmax(0, 1fr) }
  .db-cells { grid-template-columns: repeat(2, minmax(0, 1fr)) }
  .db-tw { max-width: 100%; overflow-x: auto }
  /* 탭 4개를 한 줄에 같은 폭으로 (아이콘은 빼고 글자 · 숫자만) */
  .db-tabs { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 0 }
  .db-tabs button { justify-content: center; gap: 4px; padding: 0 2px; font-size: 13px; white-space: nowrap }
  .db-tabs button svg { display: none }
  .db-tabs em { min-width: 18px; padding: 0 4px }
}
</style>
