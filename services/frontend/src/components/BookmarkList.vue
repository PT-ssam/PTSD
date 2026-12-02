<!-- 북마크한 질문: 대시보드의 '북마크' 탭. 제안 하나에서 북마크한 질문과 답변을 모아 봅니다. (회차 결과 화면에서 질문 옆 북마크로 추가)
     질문마다 북마크한 회차의 질문 · 내 답변 · 모범 답안 을 보여 주고, 그 회차 결과로 갈 수 있습니다. -->
<template>
  <section class="db-card bmk">
    <template v-if="LIVE">
      <p v-if="loading" role="status">북마크를 불러오는 중입니다.</p>
      <p v-else-if="error" role="alert">{{ error }} <button class="bmk-go" @click="emit('retry')">다시 시도</button></p>
      <template v-else-if="serverItems.length">
        <p v-if="deleteError" role="alert">{{ deleteError }}</p>
        <div class="bmk-l">
          <article v-for="it in serverItems" :key="bookmarkKey(it)" class="bmk-i">
            <header>
              <button type="button" class="bmk-question" :aria-expanded="expanded?.key === bookmarkKey(it)"
                @click="toggleDetail(it)">{{ it.question || '질문' }}</button>
              <button type="button" class="bmk-x" aria-label="북마크 해제" :disabled="removing.has(bookmarkKey(it))"
                @click="removeLive(it)"><Icon n="x" :s="15" /></button>
            </header>
            <template v-if="expanded?.key === bookmarkKey(it)">
              <p v-if="expanded.loading" role="status">답변을 불러오는 중입니다.</p>
              <p v-else-if="expanded.error" role="alert">
                {{ expanded.error }} <button class="bmk-go" @click="loadDetail(it)">다시 시도</button>
              </p>
              <dl v-else-if="expanded.question">
                <template v-for="turn in expanded.question.turns" :key="turn.turnId">
                  <dt>{{ turnLabels[turn.kind] || '질문' }}</dt><dd>{{ turn.question }}</dd>
                  <dt>내 답변</dt><dd>{{ turn.transcript || '답변 없음' }}</dd>
                </template>
                <template v-if="expanded.question.fb"><dt class="fb">피드백</dt><dd class="fb">{{ expanded.question.fb }}</dd></template>
                <template v-if="expanded.question.better"><dt class="hl">모범 답안</dt><dd class="hl">{{ expanded.question.better }}</dd></template>
              </dl>
            </template>
            <footer>
              <span>{{ sessionLabel(it.sessionId) }} · {{ fmtMD(Date.parse(it.createdAt)) }}</span>
              <button type="button" class="bmk-go" @click="goLive(it.sessionId)">이 회차 결과 보기<Icon n="right" :s="13" /></button>
            </footer>
          </article>
        </div>
      </template>
      <div v-else class="bmk-none"><EmptyArt />북마크한 질문이 없습니다.<br>회차 결과에서 북마크한 질문이 이곳에 모입니다.</div>
    </template>
    <div v-else-if="items.length" class="bmk-l">
      <article v-for="it in items" :key="it.title" class="bmk-i">
        <header>
          <b>{{ it.title }}</b>
          <span class="bmk-m">{{ it.who }} · {{ it.item }}</span>
          <button class="bmk-x" aria-label="북마크 빼기" @click="toggleMark(p, it.title)"><Icon n="x" :s="15" /></button>
        </header>
        <dl>
          <dt>질문</dt><dd>{{ it.text }}</dd>
          <dt>내 답변</dt><dd>{{ it.answer }}</dd>
          <dt class="fb">피드백</dt><dd class="fb">{{ it.fb }}</dd>
          <template v-if="it.better"><dt class="hl">모범 답안</dt><dd class="hl">{{ it.better }}</dd></template>
        </dl>
        <footer>
          <span>{{ it.from }} · {{ fmtMD(it.at) }}</span>
          <button v-if="it.no" class="bmk-go" @click="go(it.no)">이 회차 결과 보기<Icon n="right" :s="13" /></button>
        </footer>
      </article>
    </div>
    <div v-else class="bmk-none"><EmptyArt />북마크한 질문이 없습니다.<br>회차 결과에서 북마크한 질문이 이곳에 모입니다.</div>
  </section>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { fmtMD, sessLabel, toggleMark } from '../lib/store'
import { TEMPLATES, judgeOf } from '../lib/templates'
import { sessionResult } from '../lib/scoring'
import { LIVE } from '../lib/mode'
import { MODES } from '../lib/panel'
import { bookmarks, sessions, request } from '../lib/api'
import { mapServerReport, personaNameMap } from '../lib/sessionReportData'
import Icon from './Icon.vue'
import EmptyArt from './EmptyArt.vue'

const props = defineProps({
  p: Object,
  serverItems: { type: Array, default: () => [] },
  sessionScores: { type: Array, default: () => [] },
  loading: Boolean, error: String,
})
const emit = defineEmits(['retry', 'removed'])
const router = useRouter()
const tpl = computed(() => TEMPLATES[props.p.template])
const expanded = ref(null)
const removing = reactive(new Set())
const deleteError = ref('')
const reports = new Map()
const turnLabels = { MAIN: '질문', FOLLOWUP: '꼬리질문', INTERRUPT: '끼어들기', INTERRUPTION: '끼어들기' }
const bookmarkKey = ({ sessionId, questionRef }) => `${sessionId}:${questionRef}`

function sessionLabel(sessionId) {
  const score = props.sessionScores.find(row => row.sessionId === sessionId)
  return score?.roundNumber != null ? `${MODES[score.mode]?.label || ''} ${score.roundNumber}회차`.trim() : `회차 #${sessionId}`
}

function toggleDetail(item) {
  if (expanded.value?.key === bookmarkKey(item)) expanded.value = null
  else loadDetail(item)
}

async function loadDetail(item) {
  const detail = reactive({ key: bookmarkKey(item), loading: true, question: null, error: '' })
  expanded.value = detail
  try {
    if (!reports.has(item.sessionId)) {
      // 위원 이름(재무 위원 (대학교수))은 회차 위원 구성에서. 못 받으면 번호로 표시
      const names = request('GET', `/project/${props.p.id}/sessions/${item.sessionId}/personas`).then(personaNameMap, () => null)
      reports.set(item.sessionId, Promise.all([sessions.report(item.sessionId), names]).then(([payload, personaNames]) => {
        const report = mapServerReport(payload, { personaNames })
        if (!report) throw new Error('평가 보고서를 불러오지 못했습니다.')
        return report
      }).catch(error => {
        reports.delete(item.sessionId)
        throw error
      }))
    }
    const report = await reports.get(item.sessionId)
    detail.question = report.ordered.find(question => question.questionRef === item.questionRef && question.canBookmark)
    if (!detail.question) detail.error = '해당 회차에서 질문을 찾을 수 없습니다.'
  } catch (error) {
    detail.error = error.message || '답변을 불러오지 못했습니다.'
  } finally {
    detail.loading = false
  }
}

async function removeLive(item) {
  const key = bookmarkKey(item)
  if (removing.has(key)) return
  removing.add(key)
  deleteError.value = ''
  try {
    await bookmarks.remove(item.sessionId, item.questionRef)
    if (expanded.value?.key === key) expanded.value = null
    emit('removed', item)
  } catch (error) {
    deleteError.value = error.message || '북마크 해제에 실패했습니다.'
  } finally {
    removing.delete(key)
  }
}

function goLive(sessionId) {
  const score = props.sessionScores.find(row => row.sessionId === sessionId)
  router.push({
    name: 'server-report', params: { sessionId },
    query: { projectName: props.p.name, round: score?.roundNumber, projectId: props.p.id },
  })
}

const items = computed(() => (props.p.marks || []).map((m) => {
  // 북마크한 회차가 지워졌으면 그 질문이 나온 가장 최근 회차로
  const sess = props.p.sessions.find((s) => s.no === m.no && s.report >= 100)
    || [...props.p.sessions].reverse().find((s) => s.report >= 100 && sessionResult(props.p, s.no).questions.some((q) => q.title === m.title))
  const q = sess && sessionResult(props.p, sess.no).questions.find((x) => x.title === m.title)
  const base = q || tpl.value?.questions.find((x) => x.title === m.title) || {}
  return {
    title: m.title, at: m.at, no: sess?.no, from: sess ? sessLabel(sess) : '지운 회차',
    text: base.text, answer: base.answer, fb: base.fb, better: base.better,
    who: base.judge ? judgeOf(tpl.value, base.judge).name : '', item: base.item || '',
  }
}))
function go(no) { router.push(`/proposals/${props.p.id}/sessions/${no}`) }
</script>

<style scoped>
.bmk-question { padding: 0; border: 0; background: none; color: var(--ink); font: inherit; font-weight: 700; text-align: left; cursor: pointer }
.bmk-question:hover { color: var(--pri) }
.bmk-x:disabled { opacity: .55; cursor: default }
/* 홈 목록처럼 한 줄에 하나씩 길게 */
.bmk-l { display: flex; flex-direction: column; gap: 12px }
.bmk-i { border: 1px solid var(--line); border-radius: 12px; padding: 14px 16px; background: var(--card) }
.bmk-i header { display: flex; align-items: center; gap: 8px; margin-bottom: 10px }
.bmk-i header b { font-size: 15px; color: var(--ink) }
.bmk-m { font-size: 12px; color: var(--ink3) }
.bmk-x { margin-left: auto; width: 28px; height: 28px; border: 0; border-radius: 8px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.bmk-x:hover { background: var(--badBg); color: var(--bad) }
.bmk-i dl { display: grid; grid-template-columns: 96px 1fr; gap: 4px 12px; font-size: 13px; line-height: 1.55; align-items: start }
/* 모든 줄을 같은 안쪽 여백으로 - 바탕색이 있는 줄(피드백 · 모범 답안)도 글자 시작 위치가 같게 */
.bmk-i dt, .bmk-i dd { padding: 4px 0 }
.bmk-i dd { padding-left: 8px; padding-right: 8px; border-radius: 6px }
.bmk-i dt { color: var(--ink3); font-weight: 700 }
.bmk-i dd { color: var(--ink) }
.bmk-i .hl { color: var(--chipT) }
/* 피드백은 회차 결과 화면처럼 초록 */
.bmk-i dt.fb { color: var(--ok) }
.bmk-i dd.fb { color: var(--ok) } /* 바탕 상자 없이 글자만 초록 */
.bmk-i dd.hl { background: var(--chip); color: var(--ink) }
.bmk-i footer { display: flex; align-items: center; gap: 8px; margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--line); font-size: 12px; color: var(--ink3) }
.bmk-go { margin-left: auto; border: 0; background: none; font: inherit; font-size: 12px; font-weight: 700; color: var(--pri); cursor: pointer; display: inline-flex; align-items: center; gap: 2px }
.bmk-none { padding: 50px 20px; text-align: center; font-size: 14px; line-height: 1.6; color: var(--ink3) }
</style>
