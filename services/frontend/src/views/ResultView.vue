<template>
  <AppShell nav="대시보드" :active="p?.id" @add="openAdd()">
    <div v-if="LIVE && liveLoading" class="card rs-state">회차 결과를 불러오는 중입니다.</div>
    <div v-else-if="LIVE && liveError" class="card rs-state" role="alert">
      <p>{{ liveError }}</p>
      <button type="button" class="btn pri" @click="reloadLive">다시 시도</button>
    </div>
    <template v-else-if="p && s && res">
      <!-- 이전: 이 회차가 있는 대시보드 탭(연습 · 실전 기록 목록)으로 바로 -->
      <button type="button" class="rs-back" @click="router.push({ path: `/proposals/${p.id}/dashboard`, query: { mode: s.mode } })"><Icon n="right" :s="14" :w="2.2" />{{ MODES[s.mode].label }} 기록</button>
      <div class="mh">
        <div>
          <h1>{{ p.name }}<span v-if="p.date" class="bdg" :class="{ bad: dd.n <= 3 && dd.n >= 0 }">{{ dd.label }}</span></h1>
          <p><span class="mdb" :class="s.mode">{{ MODES[s.mode].label }}</span>{{ s.seq }}회차 결과<template v-if="s.at"> · {{ fmtFull(s.at) }} {{ hhmm(s.at) }}</template></p>
        </div>
        <div class="mhr">
          <button class="btn" @click="print"><Icon n="pdf" :s="15" />{{ s.seq }}회차 보고서</button>
          <button class="btn pri" @click="startNext">{{ startLabel(p) }}<Icon n="right" :s="15" /></button>
        </div>
      </div>

      <!-- 카드 세 개: 이번 회차 점수 · RFP 평가 항목 · 심사위원 구성. 위원이 7명 이상이면 심사위원 카드는 아래 줄 전체 폭(여러 칸) -->
      <div class="rs-cards">
        <section class="card rs-c">
          <div class="ct"><b>이번 회차 점수</b><span>10점 만점</span></div>
          <ul class="rs-mets">
            <li v-for="(v, i) in res.metrics" :key="i" :class="{ lo: i === lowIdx }">
              <button type="button" :title="`${METRICS[i]} 채점 기준 보기`" @click="rubric = { m: i, v }">{{ METRICS[i] }}</button>
              <b>{{ qs(v) }}</b>
              <em v-if="prev && v != null && prev.metrics[i] != null" :class="v > prev.metrics[i] ? 'up' : v < prev.metrics[i] ? 'dn' : ''" :title="`직전 회차 ${qs(prev.metrics[i])}`">{{ v > prev.metrics[i] ? `▲${qs(v - prev.metrics[i])}` : v < prev.metrics[i] ? `▼${qs(prev.metrics[i] - v)}` : '-' }}</em>
              <em v-else />
            </li>
          </ul>
        </section>
        <section class="card rs-c">
          <div class="ct"><b>RFP 평가 항목</b></div>
          <!-- 항목 | 득점 / 배점 | 가장 높은 지표 | 가장 낮은 지표 (그 항목 질문들에서 가장 높게 · 낮게 받은 지표와 점수).
               항목 이름은 굵지 않게, 숫자는 가운데. 빨강은 가장 낮은 것 하나씩만 (가장 많이 잃은 항목의 득점 · 가장 낮은 지표 점수) -->
          <div v-if="itemBars.length" class="rs-item-scroll"><table class="rs-it2">
            <colgroup><col /><col style="width:92px" /><col style="width:96px" /><col style="width:96px" /></colgroup>
            <thead><tr><th>항목</th><th>득점 / 배점</th><th>가장 높은 지표</th><th>가장 낮은 지표</th></tr></thead>
            <tbody>
              <tr v-for="(it, k) in itemBars" :key="it.name">
                <td class="nm">{{ it.name }}</td>
                <td><b :class="{ bad: k === 0 }">{{ qs(it.got) }}</b><small> / {{ it.pts }}</small></td>
                <td class="mt">{{ METRICS[it.maxI] }} {{ qs(it.max) }}</td>
                <td class="mt" :class="{ bad: it === lowestMin }">{{ METRICS[it.minI] }} {{ qs(it.min) }}</td>
              </tr>
            </tbody>
          </table></div>
          <p v-else class="rs-empty">항목별 평가 데이터가 없습니다.</p>
        </section>
        <section class="card rs-c rs-jd">
          <div class="ct"><b>심사위원 구성</b><span>{{ judges.length }}인</span></div>
          <!-- 카드 모양은 그대로, 위원이 많으면 앞의 JMAX명만 보이고 '전체 보기'를 누르면 팝업으로 모두 -->
          <ul>
            <li v-for="j in judges.slice(0, JMAX)" :key="j.id" :title="`우호도 ${affinityOf(j).k}`">
              <i class="sdot" :class="affinityOf(j).key" />
              <b>{{ j.key }} 위원</b>
              <small :title="[j.sub || '분야 전체', j.rank].join(' · ')">{{ [j.sub || '분야 전체', j.rank].join(' · ') }}</small>
            </li>
          </ul>
          <button v-if="judges.length > JMAX" type="button" class="rs-jmore" @click="jAll = true">전체 {{ judges.length }}인 보기<Icon n="right" :s="13" /></button>
          <p class="rs-lg"><span><i class="sdot friendly" />우호</span><span><i class="sdot neutral" />중립</span><span><i class="sdot hostile" />공격</span></p>
        </section>
      </div>

      <!-- 질문 목록: 큰 질문(주 질문)마다 한 줄. 꼬리질문 · 끼어들기는 펼치면 큰 질문 안에서 실제 순서대로 -->
      <div class="qsh"><h2>질문 {{ res.counts.q }}개</h2><span>꼬리질문 {{ res.counts.tail }}개 · 끼어들기 {{ res.counts.intr }}회</span><div class="rs-sort"><SelectBox v-model="qSort" :options="qSorts" /></div></div>
      <p v-if="LIVE && ratingStatus === 'error'" role="alert">
        질문 평가를 확인하지 못했습니다.
        <button type="button" class="btn" @click="ratingRetry++">질문 평가 다시 불러오기</button>
      </p>
      <p v-else-if="LIVE && ratingStatus === 'loading'" role="status">질문 평가를 불러오는 중입니다.</p>
      <div class="card">
        <template v-for="q in list" :key="q.rowKey ?? q.no">
          <div class="qr" :class="{ open: openNo === (q.rowKey ?? q.no) }" @click="openNo = openNo === (q.rowKey ?? q.no) ? null : (q.rowKey ?? q.no)">
            <span class="qn">Q{{ q.no }}</span><span class="qw">{{ judgeLabel(q) }}</span><p><span class="qtx">{{ q.text }}</span><Icon v-if="ratingOf(q)" :n="ratingOf(q).v === 'up' ? 'thumbup' : 'thumbdown'" :s="13" class="qrt" :class="ratingOf(q).v" /></p>
            <ScoreChips :scores="q.scores" />
            <button v-if="!LIVE || q.canBookmark" class="bm" :class="{ on: isBookmarked(q) }" :disabled="LIVE && pendingBookmarks.has(q.questionRef)" :aria-label="isBookmarked(q) ? '북마크 빼기' : '북마크'" @click.stop="onToggleBookmark(q)"><Icon n="bookmark" :s="16" /></button>
            <span v-else />
            <span class="ex"><Icon n="down" :s="16" /></span>
          </div>
          <div v-if="openNo === (q.rowKey ?? q.no)" class="qd"><QDetail :q="q" :tpl="tpl" :seats="res.setup.panel" :p="p" :sno="s.no" :live-rating="LIVE ? ratingOf(q) : null" :rating-disabled="LIVE && (ratingStatus !== 'ready' || pendingRatings.has(q.questionRef))" @rate="saveRating(q, $event)" hide-main @source="src = $event; srcQ = q" @rubric="rubric = $event" /></div>
        </template>
      </div>
    </template>

    <template #overlay>
      <RubricModal v-if="rubric" :m="rubric.m" :v="rubric.v" @close="rubric = null" />
      <!-- 실서버 근거 원문: 제목 · 글 · 표를 그대로 읽기 좋게 (쪽은 서버가 줄 때만) -->
      <!-- 심사위원 전체 (위원이 많을 때): 분야마다 묶어서 -->
      <Modal v-if="jAll" title="심사위원 구성" :sub="`${judges.length}인 · ${stanceSum}`" icon="users" :width="560" @close="jAll = false">
        <div class="rs-jall">
          <div v-for="g in judgeGroups" :key="g.key" class="rs-jgp">
            <b class="rs-jgh">{{ g.key }} 위원 <em>{{ g.list.length }}인</em></b>
            <ul><li v-for="j in g.list" :key="j.id"><i class="sdot" :class="affinityOf(j).key" /><span>{{ [j.sub || '분야 전체', j.rank].join(' · ') }}</span></li></ul>
          </div>
          <p class="rs-lg"><span><i class="sdot friendly" />우호</span><span><i class="sdot neutral" />중립</span><span><i class="sdot hostile" />공격</span></p>
        </div>
      </Modal>
      <Modal v-if="src && src.live" :title="[src.file, src.page != null ? `${src.page}쪽` : ''].filter(Boolean).join(' · ')" :sub="src.section || '근거 원문'" :width="700" body-class="src" @close="src = null">
        <div class="pg qsrc">
          <!-- 앞뒤 문맥(원문 문맥 API): 흐리게, 근거 부분만 또렷하게 -->
          <div v-for="(e, ei) in srcCtx?.before || []" :key="'b' + ei" class="qsrc-ctx"><div v-if="e.rows" class="qsrc-tw"><table><tr v-for="(row, ri) in e.rows" :key="ri"><td v-for="c in row" :key="c.k" :rowspan="c.rs > 1 ? c.rs : null" :colspan="c.cs > 1 ? c.cs : null">{{ c.text }}</td></tr></table></div><p v-else>{{ e.text }}</p></div>
          <template v-for="(b, bi) in keyLines(src.quote, srcQ ? [srcQ.text, srcQ.fb, srcQ.better].join(' ') : '')" :key="bi">
            <!-- 핵심(질문 · 피드백과 가장 맞닿은 문장 · 표 줄)만 노란 형광펜 -->
            <h4 v-if="b.type === 'h'">{{ b.text }}</h4>
            <p v-else-if="b.type === 'p'"><template v-for="(seg, si) in b.segs" :key="si"><mark v-if="seg.key">{{ seg.text }}</mark><template v-else>{{ seg.text }}</template></template></p>
            <div v-else class="qsrc-tw"><table><tr v-for="(row, ri) in b.rows" :key="ri" :class="{ key: b.keyRows.includes(ri) }"><component :is="ri === 0 ? 'th' : 'td'" v-for="(c, ci) in row" :key="ci"><mark v-if="c && b.keyRows.includes(ri)">{{ c }}</mark><template v-else>{{ c }}</template></component></tr></table></div>
          </template>
          <div v-for="(e, ei) in srcCtx?.after || []" :key="'a' + ei" class="qsrc-ctx"><div v-if="e.rows" class="qsrc-tw"><table><tr v-for="(row, ri) in e.rows" :key="ri"><td v-for="c in row" :key="c.k" :rowspan="c.rs > 1 ? c.rs : null" :colspan="c.cs > 1 ? c.cs : null">{{ c.text }}</td></tr></table></div><p v-else>{{ e.text }}</p></div>
          <p v-if="srcCtxBusy" class="qsrc-cut">앞뒤 문맥을 불러오는 중…</p>
          <p v-else-if="srcCtxFail && !src.quote" class="qsrc-cut">원문을 불러오지 못했습니다. 잠시 뒤 다시 열어 주세요.</p>
          <p class="qsrc-cut">문서 전체는 제안 자료에서 확인하세요.</p>
        </div>
      </Modal>
      <Modal v-else-if="src" :title="`${src.file} · ${src.page}쪽`" :sub="`RFP · ${srcQ.item} (${itemPts(srcQ.item)}점)`" :width="660" body-class="src" @close="src = null">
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
import { computed, ref, watch, watchEffect } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ui, getProposal, dday, openAdd, prepStep, genLabel, openStart, startLabel, isMarked, toggleMark, qRate, toast } from '../lib/store'
import { LIVE } from '../lib/mode'
import { bookmarks, questionRatings, projects as projectApi, request, sessions as sessionApi } from '../lib/api'
import { createScoreLoader, getCachedScores } from '../lib/dashboardData'
import { mapServerReport, personaNameMap, keyLines } from '../lib/sessionReportData'
import { seatFromServer } from '../lib/livePanel'
import { MODES, affinityOf } from '../lib/panel'
import { TEMPLATES, METRICS, judgeOf } from '../lib/templates'
import { sessionResult, meanOf, minScore, minIdx, qs } from '../lib/scoring'
import { fmtFull } from '../lib/format'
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
const sessionId = computed(() => String(route.params.no || ''))

const liveLoading = ref(false)
const liveError = ref('')
const liveSession = ref(null)
const liveResult = ref(null)
const livePrev = ref(null)
const bookmarkedRefs = ref(new Set())
const pendingBookmarks = ref(new Set())
const retry = ref(0)
const reloadLive = () => { retry.value++ }

const scoreLoader = createScoreLoader((id) => projectApi.sessionScores(id))

watch(() => (LIVE && p.value?.id ? `${p.value.id}:${sessionId.value}:${retry.value}` : ''), async (key, _, onCleanup) => {
  if (!LIVE || !p.value?.id || !sessionId.value) return
  let active = true
  onCleanup(() => { active = false })
  liveLoading.value = true
  liveError.value = ''
  try {
    const sid = sessionId.value
    const pid = p.value.id
    const cachedScores = getCachedScores(pid)
    const [reportRes, personaRes, scoreRes] = await Promise.all([
      sessionApi.report(sid),
      request('GET', `/project/${pid}/sessions/${sid}/personas`).catch(() => null),
      cachedScores ? Promise.resolve({ rows: cachedScores }) : scoreLoader.load(pid).catch(() => ({ rows: [] })),
    ])
    if (!active) return
    if (reportRes?.status === 'EVALUATING') {
      liveError.value = '회차 보고서를 분석 중입니다. 잠시 후 다시 시도해 주세요.'
      return
    }
    if (!reportRes?.report) {
      liveError.value = '회차 보고서를 찾을 수 없습니다.'
      return
    }
    // 보고서엔 위원 번호만 옴 → 회차 위원 구성으로 '재무 위원'처럼 (못 받으면 아래에서 분야로)
    const rep = mapServerReport(reportRes, { personaNames: personaRes ? personaNameMap(personaRes) : null })
    const scores = Array.isArray(scoreRes?.rows) ? scoreRes.rows : []
    const curScore = scores.find((x) => String(x.sessionId) === sid)
    const modeKey = curScore?.mode || (rep.mode === 'REAL' ? 'real' : 'practice')
    const sameMode = scores.filter((x) => x.mode === modeKey)
    const curIdx = sameMode.findIndex((x) => String(x.sessionId) === sid)
    const prevScore = curIdx > 0 ? sameMode[curIdx - 1] : null

    const joined = new Set((personaRes?.participantPersonaIds || []).map(String))
    const allSeats = (personaRes?.personas || []).map(seatFromServer)
    const panel = joined.size ? allSeats.filter((x) => joined.has(String(x.personaId))) : allSeats
    const byId = new Map(allSeats.map((x) => [String(x.personaId), x]))

    const ordered = rep.ordered.map((q) => {
      const seat = byId.get(String(q.personaId))
      return {
        ...q,
        who: seat?.key && /^심사위원( \d+)?$/.test(q.who || '') ? `${seat.key} 위원` : (q.who || '심사위원'),
      }
    })

    liveSession.value = {
      no: sid,
      seq: curScore?.roundNumber || rep.roundNumber || 1,
      mode: modeKey,
      at: curScore?.at || 0,
      report: 100,
    }
    liveResult.value = {
      metrics: rep.metrics,
      items: rep.items,
      counts: rep.counts,
      ordered,
      questions: ordered,
      setup: { panel },
    }
    livePrev.value = prevScore ? { metrics: prevScore.metrics } : null
    bookmarkedRefs.value = new Set(rep.bookmarkedRefs || [])
  } catch (e) {
    if (!active) return
    liveError.value = e?.message || '회차 결과를 불러오지 못했습니다.'
  } finally {
    if (active) liveLoading.value = false
  }
}, { immediate: true })

const s = computed(() => (LIVE ? liveSession.value : p.value?.sessions.find((x) => x.no === +route.params.no)))
watchEffect(() => {
  if (!LIVE) {
    if (!p.value || !s.value) router.replace('/')
    else if (s.value.report < 100) router.replace(`/proposals/${p.value.id}/report`)
  } else if (!p.value) {
    router.replace('/')
  }
})
const tpl = computed(() => (p.value?.template ? TEMPLATES[p.value.template] : null))
const dd = computed(() => dday(p.value?.date))
const res = computed(() => (LIVE ? liveResult.value : (s.value && s.value.report >= 100 && sessionResult(p.value, s.value.no))))
// 같은 모드의 바로 전 회차와 비교
const prevS = computed(() => (LIVE ? null : p.value.sessions.filter((x) => x.mode === s.value.mode && x.no < s.value.no && x.report >= 100).at(-1)))
const prev = computed(() => (LIVE ? livePrev.value : (prevS.value && sessionResult(p.value, prevS.value.no))))
const lowIdx = computed(() => (res.value ? minIdx(res.value.metrics) : -1))
// 질문 정렬 (홈의 정렬 상자와 같은 모양)
const qSorts = [{ v: 'no', t: '질문 순' }, { v: 'low', t: '낮은 점수 순' }, { v: 'high', t: '높은 점수 순' }]
const qSort = ref('no')
const list = computed(() => {
  if (!res.value) return []
  const gs = [...res.value.questions].sort((a, b) => a.no - b.no)
  if (qSort.value === 'no') return gs
  if (qSort.value === 'high') return gs.sort((a, b) => (meanOf(b.scores) ?? -1) - (meanOf(a.scores) ?? -1) || a.no - b.no)
  return gs.sort((a, b) => (meanOf(a.scores) ?? 99) - (meanOf(b.scores) ?? 99) || a.no - b.no)
})
const openNo = ref(null)
const src = ref(null)
const srcQ = ref(null) // 근거 원문을 연 질문
// 원문 문맥: 근거 앞뒤 요소(문단 · 표). 못 받으면 근거 글만 보여 줌
const srcCtx = ref(null)
const srcCtxBusy = ref(false)
function ctxElement(e) {
  if (!e) return null
  const cells = Array.isArray(e.table?.cells) ? e.table.cells : []
  if (!cells.length) return String(e.text || '').trim() ? { text: String(e.text).trim() } : null
  const rows = []
  cells.forEach((c, i) => { (rows[c.r] ||= []).push({ k: i, text: c.text || '', rs: c.rs || 1, cs: c.cs || 1, c: c.c }) })
  return { rows: rows.filter(Boolean).map((r) => r.sort((a, b) => a.c - b.c)) }
}
const srcCtxFail = ref(false) // 문맥 요청 실패 (근거 글도 없으면 '불러오지 못했습니다')
watch(src, async (r) => {
  srcCtx.value = null
  srcCtxBusy.value = false // 앞 근거의 요청이 아직 안 끝났어도 새로 연 창은 처음 상태로
  srcCtxFail.value = false
  if (!LIVE || !r?.live || !r.fileId || !r.elementId || !p.value?.id) return
  // 예전 보고서의 'paragraph:N' 근거는 서버가 문맥을 찾지 못해 항상 404 → 요청하지 않고 근거 글만 보여 줌 (백엔드 요청 18번)
  if (/^paragraph:/.test(r.elementId)) { if (!r.quote) srcCtxFail.value = true; return }
  srcCtxBusy.value = true
  try {
    const d = await projectApi.elementContext(p.value.id, r.fileId, r.elementId)
    if (src.value !== r) return
    // 근거 글에 이미 들어 있는 줄(쪽 번호 '4 / 7' 등)은 두 번 보이지 않게 뺌
    const sq = String(r.quote || '').replace(/\s+/g, '')
    const fresh = (e) => e && (e.rows || !sq.includes(e.text.replace(/\s+/g, '')))
    srcCtx.value = { before: (d?.before || []).map(ctxElement).filter(fresh), after: (d?.after || []).map(ctxElement).filter(fresh) }
  } catch { if (src.value === r) srcCtxFail.value = true /* 근거 글이 있으면 그것만 보임 */ } finally { if (src.value === r) srcCtxBusy.value = false }
})
const rubric = ref(null) // 채점 기준 보기 { m: 지표, v: 점수 }
const itemPts = (name) => tpl.value?.items.find((i) => i.name === name)?.pts
const judgeLabel = (q) => (LIVE ? (q.who || '심사위원').replace(/ \(.*\)$/, '') : judgeOf(tpl.value, q.judge).name) // 목록 칸이 좁아 직급은 뺌

// 멈춘 회차가 있으면 '이어서 시작' = 이어서 하기 확인 창 (대시보드와 같게), 없으면 새 회차 시작 창
const startNext = () => (p.value.run ? (ui.resume = p.value.id) : openStart(p.value))
const ratings = ref(new Map())
const pendingRatings = ref(new Set())
const ratingStatus = ref('loading')
const ratingRetry = ref(0)
let ratingGeneration = 0
const toRating = (row) => ({ v: row.rating === 'LIKE' ? 'up' : 'down' })
const ratingOf = (q) => LIVE
  ? (q.canRate ? ratings.value.get(q.questionRef) : null)
  : qRate(p.value, q.title)

watch([() => p.value?.id, sessionId, ratingRetry], async ([pid, sid], _, onCleanup) => {
  if (!LIVE) return
  const controller = new AbortController()
  const generation = ++ratingGeneration
  onCleanup(() => {
    ratingGeneration++
    controller.abort()
  })
  ratings.value = new Map()
  pendingRatings.value = new Set()
  ratingStatus.value = 'loading'
  if (!pid || !sid) return
  try {
    const rows = await questionRatings.list(sid, controller.signal)
    if (generation !== ratingGeneration) return
    ratings.value = new Map(rows.map(row => [row.questionRef, toRating(row)]))
    ratingStatus.value = 'ready'
  } catch {
    if (generation === ratingGeneration) ratingStatus.value = 'error'
  }
}, { immediate: true })

async function saveRating(q, next) {
  const key = q.questionRef
  if (!LIVE || !q.canRate || ratingStatus.value !== 'ready' || pendingRatings.value.has(key)) return
  const generation = ratingGeneration
  const sid = sessionId.value
  pendingRatings.value.add(key)
  try {
    if (next) {
      const row = await questionRatings.save(sid, key, next.v === 'up' ? 'LIKE' : 'DISLIKE')
      if (generation === ratingGeneration) ratings.value.set(key, toRating(row))
    } else {
      await questionRatings.remove(sid, key)
      if (generation === ratingGeneration) ratings.value.delete(key)
    }
  } catch (e) {
    if (generation === ratingGeneration) {
      toast(e?.message || '질문 평가를 변경하지 못했습니다.')
      ratingStatus.value = 'error'
    }
  } finally {
    if (generation === ratingGeneration) pendingRatings.value.delete(key)
  }
}

const isBookmarked = (q) => (LIVE ? bookmarkedRefs.value.has(q.questionRef) : isMarked(p.value, q.title))
async function onToggleBookmark(q) {
  if (!LIVE) return toggleMark(p.value, q.title, s.value.no)
  const refKey = q.questionRef
  if (!q.canBookmark || !refKey || pendingBookmarks.value.has(refKey)) return
  const nextPending = new Set(pendingBookmarks.value)
  nextPending.add(refKey)
  pendingBookmarks.value = nextPending
  const active = bookmarkedRefs.value.has(refKey)
  try {
    if (active) await bookmarks.remove(sessionId.value, refKey)
    else await bookmarks.save(sessionId.value, refKey)
    const next = new Set(bookmarkedRefs.value)
    if (active) next.delete(refKey)
    else next.add(refKey)
    bookmarkedRefs.value = next
  } catch (e) {
    toast(e?.message || '북마크를 변경하지 못했습니다.')
  } finally {
    const done = new Set(pendingBookmarks.value)
    done.delete(refKey)
    pendingBookmarks.value = done
  }
}

const itemAvg = (it) => Math.round(meanOf(it.scores) * 10) / 10
// 배점 대비 득점: 항목 평균(10점 만점)을 배점으로 환산. 많이 잃은 항목부터
const itemBars = computed(() => (res.value?.items || []).filter((x) => x.count && x.scores).map((it) => {
  const avg = itemAvg(it)
  const pts = it.pts ?? 10
  const sc = it.scores.map((v) => (v == null ? -Infinity : v))
  const maxI = sc.indexOf(Math.max(...sc))
  return { name: it.name, pts, count: it.count, avg, got: (pts * avg) / 10, min: minScore(it.scores), minI: minIdx(it.scores), max: it.scores[maxI], maxI }
}).sort((a, b) => (b.pts - b.got) - (a.pts - a.got))) // 많이 잃은 항목부터 (맨 위 = 가장 낮은 항목)
// 가장 낮은 지표 점수가 제일 낮은 항목 하나 (빨강)
const lowestMin = computed(() => itemBars.value.reduce((lo, it) => (!lo || it.min < lo.min ? it : lo), null))
// 이 회차에 참여한 심사위원 (연습에서 일부만 골랐으면 고른 위원만)
const judges = computed(() => res.value?.setup?.panel || [])
// 위원이 많을 때: 분야별 묶음(처음 나온 순서) · 우호도 수 요약
const JMAX = 5 // 카드에 보이는 위원 수 (넘으면 '전체 보기' 팝업)
const jAll = ref(false)
const judgeGroups = computed(() => {
  const m = new Map()
  for (const j of judges.value) { if (!m.has(j.key)) m.set(j.key, []); m.get(j.key).push(j) }
  return [...m].map(([key, list]) => ({ key, list }))
})
const stanceSum = computed(() => ['friendly', 'neutral', 'hostile'].map((k) => [k, judges.value.filter((j) => affinityOf(j).key === k).length]).filter(([, n]) => n).map(([k, n]) => `${{ friendly: '우호', neutral: '중립', hostile: '공격' }[k]} ${n}`).join(' · '))
const hhmm = (ts) => { const d = new Date(ts); return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}` }
const print = () => router.push(`/proposals/${p.value.id}/sessions/${s.value.no}/pdf`)
</script>

<style scoped>
.rs-state { padding: 48px 24px; text-align: center; font-size: 14px; color: var(--ink3); display: flex; flex-direction: column; align-items: center; gap: 12px }
.rs-empty { padding: 24px 0; text-align: center; font-size: 13px; color: var(--ink3) }
.rs-sum { margin-bottom: 0 }
.rs-back { display: inline-flex; align-items: center; gap: 4px; height: 28px; margin: -6px 0 6px -6px; padding: 0 10px 0 4px; border: 0; border-radius: 8px; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink3); cursor: pointer }
.rs-back :deep(svg) { transform: scaleX(-1) } /* 왼쪽 화살표 */
.rs-back:hover { background: var(--seg); color: var(--ink) }
.rs-cards { display: grid; grid-template-columns: 210px minmax(0, 1fr) 300px; gap: 16px; align-items: stretch }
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
/* 세 카드 모두 줄 위아래에 선: 첫 줄 위 · 마지막 줄 아래가 같아 보이게 */
.rs-mets li:last-child, .rs-jd li:last-child { border-bottom: 1px solid var(--line) }
/* 심사위원: 글자만 + 우호도는 색 점 (아래 범례) */
.rs-jd ul { flex: 1; list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column } /* 카드 높이에 맞춰 줄이 고르게 늘어남 */
/* 7인 이상: 분야별 칸 */
.rs-jmore { align-self: flex-start; margin-top: 10px; padding: 0; border: 0; background: none; font: inherit; font-size: 12.5px; font-weight: 700; color: var(--pri); cursor: pointer; display: inline-flex; align-items: center; gap: 2px }
.rs-jmore:hover { text-decoration: underline }
.rs-jall { display: flex; flex-direction: column; gap: 14px }
.rs-jgp ul { list-style: none; margin: 6px 0 0; padding: 0 }
.rs-jgp li { display: grid; grid-template-columns: 9px minmax(0, 1fr); align-items: center; gap: 8px; padding: 8px 0; border-top: 1px solid var(--line); font-size: 13px; color: var(--ink2) }
.rs-jall .rs-lg { margin-top: 0 }
.rs-jgh { display: flex; align-items: baseline; gap: 6px; margin-bottom: 4px; font-size: 13px; color: var(--ink) } .rs-jgh em { font-style: normal; font-size: 12px; font-weight: 600; color: var(--ink3) }
.rs-jd li { flex: 1; min-height: 40px; display: grid; grid-template-columns: 9px auto minmax(0, 1fr); align-items: center; gap: 8px; border-top: 1px solid var(--line) }
.rs-jd li b { font-size: 13px; line-height: 20px; color: var(--ink); white-space: nowrap }
.rs-jd li small { min-width: 0; font-size: 12px; line-height: 20px; color: var(--ink3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis } /* 한 줄: 길면 … (마우스를 올리면 전체) · 이름과 같은 줄 높이로 가운데 */
.sdot { display: block; flex: none; width: 9px; height: 9px; padding: 0; border-radius: 50%; background: var(--ink4) } /* 우호도 점: 늘 동그라미 (다른 .st 규칙과 겹치지 않게 이름 따로) */
.sdot.friendly { background: var(--ok) } .sdot.hostile { background: var(--bad) }
.rs-lg { margin: 18px 0 0; display: flex; gap: 12px; font-size: 11.5px; line-height: 1; color: var(--ink3) } /* 위 가로선과의 간격 = 카드 아래 여백(18px) */
.rs-lg span { display: inline-flex; align-items: center; gap: 5px }
.rs-wk { margin-top: 12px }
/* RFP 표도 카드 높이를 채움: 남는 높이를 줄마다 고르게 */
.rs-item-scroll { flex: 1; min-width: 0 }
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
.rs-it2 th { height: 26px; padding: 0 8px 6px; font-size: 12px; font-weight: 600; color: var(--ink3); text-align: center; border-bottom: 1px solid var(--line); white-space: nowrap }
.rs-it2 th:first-child { text-align: left }
.rs-it2 td { height: 40px; padding: 0 8px; border-top: 1px solid var(--line); text-align: center; font-size: 13.5px; color: var(--ink2); font-variant-numeric: tabular-nums }
.rs-it2 thead + tbody tr:first-child td { border-top: 0 }
.rs-it2 td.nm { text-align: left; font-weight: 500; color: var(--ink); word-break: keep-all; line-height: 1.4; padding-top: 6px; padding-bottom: 6px } /* 항목 이름: 굵지 않게, 길면 줄바꿈 */
.rs-it2 td small { font-size: 12px; color: var(--ink3) }
.rs-it2 td.mt { font-size: 12.5px; font-weight: 600; color: var(--ink2); white-space: nowrap } .rs-it2 td.mt.bad { color: var(--bad) } /* 지표: 상자 없이 글자만 */
.rs-it2 td b { font-weight: 800; color: var(--ink) } .rs-it2 td b.bad, .rs-it2 td.loss.bad { color: var(--bad) }
.rs-it2 td.loss { font-weight: 800; color: var(--ink2) }
.rs-it2 tbody tr:last-child td { border-bottom: 1px solid var(--line) }
.chip-m { display: inline-flex; align-items: center; height: 20px; padding: 0 7px; border-radius: 6px; background: var(--seg); color: var(--ink2); font-size: 11.5px; font-weight: 700; white-space: nowrap }
.chip-m.bad { background: var(--badBg); color: var(--bad) }
.wkb .chip-m { background: var(--card) } /* 빨간 띠 안에서는 흰 칩 */
/* RFP 항목: 배점 대비 득점 막대 */
@media (max-width: 1400px) { .rs-cards { grid-template-columns: 210px minmax(0, 1fr) } .rs-jd { grid-column: 1 / -1 } .rs-jd ul { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); column-gap: 24px } }
@media (max-width: 900px) { .rs-cards { grid-template-columns: minmax(0, 1fr) } } /* 태블릿 세로: 점수 · RFP 표를 위아래로 (표 항목 이름이 세 줄로 꺾이지 않게) */
/* 나머지 질문 줄: 칸 위치를 모든 줄에서 같게 */
.qr { display: grid !important; grid-template-columns: 34px 84px minmax(0, 1fr) auto 30px 18px; /* 평가 항목 칩 · 재생 버튼은 빼고(재생은 펼치면 있음) 남는 폭은 질문 글에 */ align-items: center; column-gap: 10px }
.qr .qi { justify-self: start; max-width: 100%; overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
.qsrc h4 { margin: 4px 0 8px; font-size: 14px }
.qsrc-ctx { color: var(--ink3); font-size: 13px }
.qsrc-ctx p { white-space: pre-line }
.qsrc mark { background: #fff1a8; color: inherit; padding: 1px 2px; border-radius: 2px; box-decoration-break: clone; -webkit-box-decoration-break: clone }
:global([data-theme=dark] .qsrc mark) { background: rgba(255, 221, 87, .28) }
.qsrc p { margin: 0 0 8px; line-height: 1.65 }
.qsrc-tw { overflow-x: auto; margin: 4px 0 12px }
.qsrc table { border-collapse: collapse; width: 100%; font-size: 12.5px }
.qsrc th, .qsrc td { border: 1px solid var(--line); padding: 6px 8px; text-align: left; vertical-align: top; line-height: 1.5 }
.qsrc th { background: var(--soft); font-weight: 700; white-space: nowrap }
.qsrc .qsrc-cut { margin-top: 10px; font-size: 12px; color: var(--ink3) }
.qr > p { display: flex; align-items: baseline; gap: 8px; min-width: 0 }
.qr .qtx { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
.qr.open p { white-space: normal; overflow: visible }
.qr.open .qtx { white-space: normal; overflow: visible; font-weight: 600; color: var(--ink); line-height: 1.6 } /* 펼치면 질문 전문을 줄에서 보여 주고, 아래 단계에는 다시 쓰지 않음 */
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
/* 좁은 화면: 질문 줄을 두 줄로 - 위(번호 · 위원 · 질문 글 · 북마크 · 펼치기), 아래(지표 점수 칩) */
@media (max-width: 1100px) {
  .qr { grid-template-columns: 34px 76px minmax(0, 1fr) 30px 18px; row-gap: 8px }
  .qr :deep(.sc4) { grid-column: 3 / -1; grid-row: 2 }
  .qr :deep(.sc4 span) { width: auto; min-width: 72px; padding: 0 8px }
}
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
.qsh h2, .qsh > span { line-height: 1.3 } .qsh > span { padding-top: 2px } /* '질문 n개' 옆 글자를 줄 가운데에 */
.rs-sort { margin-left: auto; width: 140px; flex: none }
.qrt { margin-left: 6px; vertical-align: -2px }
.qrt.up { color: var(--ok) } .qrt.down { color: var(--bad) }

@media screen and (max-width: 719px) {
  .rs-top, .rs-cards { grid-template-columns: minmax(0, 1fr); gap: 10px }
  /* 휴대폰: 1줄 번호 · 위원 · 북마크 · 펼치기 / 2줄 질문 글 / 3줄 지표 점수 칩 */
  .qr { grid-template-columns: 30px minmax(0, 1fr) 30px 18px; gap: 6px }
  .qr > * { min-width: 0 }
  .qr > .qn { grid-column: 1; grid-row: 1 }
  .qr > .qw { grid-column: 2; grid-row: 1 }
  .qr > .bm, .qr > span:empty { grid-column: 3; grid-row: 1 }
  .qr > .ex { grid-column: 4; grid-row: 1 }
  .qr > p { grid-column: 1 / -1; grid-row: 2 }
  .qr .qtx { white-space: normal; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2 }
  .qr.open .qtx { display: block; -webkit-line-clamp: none; line-clamp: none } /* 펼치면 두 줄 자르기 해제 (잘린 줄이 점수 칩 위로 겹쳐 보였음) */
  .qr :deep(.sc4) { grid-column: 1 / -1; grid-row: 3; display: flex; flex-wrap: wrap; gap: 4px }
  .qr :deep(.sc4 span) { min-width: 0; flex: 1 0 auto }
  .qd { padding-left: 0 }
  .qsh { flex-wrap: wrap }
  .rs-item-scroll { overflow-x: auto }
  .rs-it2 { min-width: 440px }
}
</style>
