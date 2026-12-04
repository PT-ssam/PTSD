
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { getProposal, fmtDur, loadProjects, toast } from '../lib/store'
import { loadLivePrep } from '../lib/livePanel'
import { sessions } from './api'
import { useSessionCancellation } from './useSessionCancellation'
import { MODES } from '../lib/panel'
import { createLiveSession } from '../lib/liveSession'
import { counts, kindOf } from '../lib/liveProtocol'

export function useLiveSimulation() {
  const route = useRoute()
  const router = useRouter()
  const sessionId = String(route.params.sessionId)
  const p = computed(() => getProposal(route.params.id))
  const setup = p.value?.pending?.sessionId === sessionId ? p.value.pending : null
  // 상단 바: '실전 3회차'처럼 모드 + 회차. 시작할 때 정한 번호, 이어서 하기면 제안 목록의 모드별 회차 수(멈춘 회차 포함)
  const modeLabel = computed(() => {
    const run = String(p.value?.run?.sessionId) === sessionId ? p.value.run : null
    const mode = setup?.mode || run?.mode || (st.mode === 'REAL' ? 'real' : 'practice')
    const seq = setup?.seq || (run && (Number(p.value.sessionCounts?.[mode.toUpperCase()]) || run.no))
    return seq ? `${MODES[mode].label} ${seq}회차` : MODES[mode].long
  })

  const NOTICE = { TIME_WARNING: '곧 30분이 됩니다. 지금 질문까지만 진행합니다.', QUESTIONS_EXHAUSTED: '준비한 질문을 모두 마쳤습니다.' }
  const END_TEXT = {
    USER: '보고서를 만들기 시작했습니다.', QUESTIONS_EXHAUSTED: '준비한 질문을 모두 마쳤습니다. 보고서를 만들기 시작했습니다.',
    TIME_LIMIT: '30분이 지나 질의응답을 마쳤습니다. 보고서를 만들기 시작했습니다.', ERROR: '오류로 질의응답을 마쳤습니다.',
  }

  const live = createLiveSession(sessionId)
  const st = live.state
  const conflict = ref(null)
  watch(() => [st.phase, st.error?.code], async ([phase, code], _, onCleanup) => {
    if (phase !== 'closed' || !['SESSION_IN_USE', 'TICKET', '1006', 'STREAM_FAILED'].includes(code)) return
    const controller = new AbortController()
    onCleanup(() => controller.abort())
    try {
      const detail = await sessions.connectionConflict(sessionId, controller.signal)
      if (detail && !controller.signal.aborted) {
        conflict.value = detail
        st.phase = 'blocked'
      }
    } catch { /* 조회 실패 시 기존 연결 오류 안내를 유지한다. */ }
  })
  function openPausedRound() {
    const target = conflict.value
    if (target?.reason !== 'OTHER_SESSION_PAUSED') return
    leaving = true
    return router.replace({ name: 'live-sim', params: { id: target.projectId, sessionId: target.sessionId } })
  }
  const cnt = computed(() => counts(st))
  const showText = ref(false)
  const draft = ref('')
  const modal = ref(null)
  const micOn = ref(false)
  const elapsed = ref(0)
  const left = computed(() => 1800 - elapsed.value)
  const bars = ref(Array(14).fill(6))

  // 심사위원 자리: 시작 창에서 고른 위원(없으면 BE 페르소나 구성 + 서버 session.ready/resumed 의 personas 매칭)
  const seats = computed(() => {
    if (setup?.panel?.length) return setup.panel
    const known = new Map((p.value?.prep?.panel || p.value?.base || []).map((j) => [String(j.personaId ?? j.id), j]))
    return st.personas.map((x) => {
      const pid = String(x.personaId)
      const m = known.get(pid)
      if (m) return { ...m, id: pid, personaId: pid }
      return { id: pid, personaId: pid, key: x.fieldName || x.name || '', sub: '', rank: '', avatarId: x.avatarId ?? null }
    })
  })
  const speaker = computed(() => {
    const pid = st.question?.personaId
    if (pid == null || st.phase !== 'asking') return -1
    return seats.value.findIndex((j) => String(j.personaId) === pid)
  })
  const PHASE = {
    connecting: '회차에 접속하고 있습니다.', resuming: '멈춘 곳부터 다시 접속하고 있습니다.', ready: '질문을 준비하고 있습니다.',
    asking: '심사위원이 질문하고 있습니다.', listening: '답변해 주세요.', thinking: '다음 질문을 준비하고 있습니다.',
    paused: '일시정지', ended: '질의응답이 끝났습니다.', error: '오류', closed: '연결 끊김',
  }
  const ending = ref(false)
  const phaseText = computed(() => {
    if (ending.value && st.phase !== 'ended') return '질의응답을 마무리하고 있습니다.'
    if (st.phase === 'thinking' && left.value <= 0) return '마지막 답변을 정리하고 있습니다.'
    return PHASE[st.phase] || ''
  })
  const canControl = computed(() => !ending.value && ['ready', 'asking', 'listening', 'thinking'].includes(st.phase))

  function sendText() {
    if (!draft.value.trim() || st.phase !== 'listening') return
    if (live.answerText(draft.value)) draft.value = ''
  }
  function finish() { live.finishAnswer() }
  function askPause() { if (!live.pause()) toast('연결이 끊겨 일시정지할 수 없습니다.') }
  async function resume() { await live.connect() }
  const { cancelling, cancelRound: requestCancel } = useSessionCancellation()
  function cancelRound() {
    return requestCancel(sessionId, () => {
      live.close()
      leave()
    }, async id => {
      const pending = live.cancel()
      if (!pending) return sessions.cancel(id)
      try { await pending } catch (error) {
        if (!['paused', 'closed'].includes(st.phase)) throw error
        await sessions.cancel(id)
      }
    })
  }
  function endNow() {
    modal.value = null
    if (ending.value) return
    if (!live.end()) return toast('연결이 끊겨 종료 요청을 보내지 못했습니다.')
    ending.value = true
    clearInterval(timer)
    timer = 0
  }
  // 일시정지 창의 '회차 종료': 멈추면 BE 가 연결을 닫으므로, 다시 접속해 이어지는 즉시 종료 요청을 보냄
  let endAfterResume = false
  async function endFromPause() {
    modal.value = null
    if (ending.value) return
    if (canControl.value) return endNow()
    endAfterResume = true
    ending.value = true
    await live.connect()
  }
  watch(() => st.phase, (ph) => {
    if (!endAfterResume) return
    if (['ready', 'asking', 'listening', 'thinking'].includes(ph)) {
      endAfterResume = false
      ending.value = false
      endNow()
    } else if (['closed', 'error', 'ended', 'paused'].includes(ph)) {
      endAfterResume = false
      ending.value = false
    }
  })
  const emptyTimeout = computed(() => st.ended?.reason === 'TIME_LIMIT' && st.ended.completedTurns === 0)
  // 답한 질문 없이 끝남(회차 종료 · 시간 초과): 보고서를 만들 수 없으니 '다음'은 홈으로. 오류 종료는 기존 안내 그대로
  const noAnswer = computed(() => st.ended?.completedTurns === 0 && st.ended.reason !== 'ERROR')
  function toReport() {
    if (noAnswer.value) return leave()
    leaving = true
    router.replace({ name: 'live-report', params: { id: route.params.id, sessionId } })
  }
  function leave() { leaving = true; loadProjects().catch(() => {}); router.push('/') }
  // 진행 중에 뒤로 가기 등으로 벗어나려 하면 먼저 '나갈까요?' 확인. 끝났거나 · 일시정지 · 오류 · 연결이 끊겼거나 · 로그인 만료 이동은 막지 않음
  let leaving = false, nextTo = null
  onBeforeRouteLeave((to) => {
    if (leaving || ['paused', 'ended', 'error', 'closed', 'blocked'].includes(st.phase) || to.name === 'login' || to.name === 'server-report' || to.name === 'live-report') {
      if (st.phase === 'paused') loadProjects().catch(() => {})
      return true
    }
    nextTo = to.fullPath
    modal.value = 'leave'
    return false
  })
  function stay() { modal.value = null }
  async function leaveNow() {
    if (leaving) return
    leaving = true
    modal.value = null
    if (canControl.value && live.pause()) {
      await new Promise((resolve) => {
        const stop = watch(() => st.phase, (ph) => {
          if (ph === 'paused' || ph === 'ended' || ph === 'closed' || ph === 'error') {
            clearTimeout(t)
            stop()
            resolve()
          }
        })
        const t = setTimeout(() => { stop(); resolve() }, 1500)
      })
    }
    loadProjects().catch(() => {})
    router.push(nextTo || '/')
  }
  const warnUnload = (e) => { if (canControl.value) { e.preventDefault(); e.returnValue = '' } }
  window.addEventListener('beforeunload', warnUnload)
  onBeforeUnmount(() => window.removeEventListener('beforeunload', warnUnload))

  const answerSec = ref(0)
  watch(() => st.question?.turnId, () => { answerSec.value = 0 })
  watch(() => st.resumedElapsedSec, (sec) => { if (typeof sec === 'number' && sec > elapsed.value) elapsed.value = sec }, { immediate: true })
  let disposed = false
  let timer = 0
  let raf = 0
  function meter() {
    const t = performance.now() / 1000
    const lv = st.phase === 'listening' ? live.level() : 0
    bars.value = bars.value.map((_, k) => Math.max(6, Math.round(6 + lv * 34 * (0.55 + 0.45 * Math.abs(Math.sin(t * 7 + k * 1.7))))))
    raf = requestAnimationFrame(meter)
  }
  onMounted(async () => {
    if (!setup?.panel?.length && p.value?.live && !p.value?.prep?.panel?.length) {
      loadLivePrep(p.value).catch(() => {})
    }
    micOn.value = !!(await live.openMic())
    if (disposed) return
    // 마이크를 못 쓰면 회차에 접속하지 않음(처음 시작 · 이어서 하기 모두). 마이크를 연결하고 다시 확인해야 시작
    if (!micOn.value) { modal.value = 'micStart'; return }
    start()
  })
  let started = false
  async function start() {
    if (started) return
    started = true
    await live.connect()
    if (disposed) return
    timer = setInterval(() => { if (['asking', 'listening', 'thinking'].includes(st.phase)) elapsed.value++; if (st.phase === "listening") answerSec.value++ }, 1000)
    meter()
  }
  async function recheckMic() {
    micOn.value = !!(await live.openMic())
    if (disposed) return
    if (!micOn.value) return toast('아직 마이크를 쓸 수 없습니다. 브라우저의 마이크 권한과 연결을 확인해 주세요.')
    modal.value = null
    start()
  }
  onBeforeUnmount(() => { disposed = true; clearInterval(timer); cancelAnimationFrame(raf); live.close() })
  return {
    conflict, openPausedRound, p, seats, label: modeLabel, left,
    qCount: computed(() => cnt.value.total), answering: computed(() => st.phase === 'listening'),
    speaker, cur: computed(() => ({ t: kindOf(st.question) === 'intr' ? 'intr' : 'ask', tail: kindOf(st.question) === 'tail' })),
    answerSec, bars, modal, recheckMic, pause: askPause, resume, leave, counts: cnt, toReport,
    st, micOn, phaseText, canControl, showText, draft, sendText, cancelRound, cancelling, emptyTimeout, noAnswer, finish, endNow, endFromPause, NOTICE, END_TEXT, stay, leaveNow,
  }
}
