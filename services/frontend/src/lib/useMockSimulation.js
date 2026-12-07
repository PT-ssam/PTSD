
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { getProposal, nextNo, nextSeq, fmtDur, finishSession } from '../lib/store'
import { MODES, defaultPanel, askerIndex } from '../lib/panel'
import { TEMPLATES } from '../lib/templates'
import { buildScript } from '../lib/script'
import { openMic, speak, hush } from '../lib/audio'

export function useMockSimulation() {
  const route = useRoute()
  const router = useRouter()
  const p = computed(() => getProposal(route.params.id))
  const tpl = computed(() => p.value?.template && TEMPLATES[p.value.template])
  if (!tpl.value) router.replace('/')

  const run = p.value?.run
  const no = run?.no || (p.value ? nextNo(p.value) : 1)
  // 시작 화면에서 고른 모드 · 분야 · 심사위원 (이어서 하기면 멈출 때 저장한 값)
  const setup = run?.setup || p.value?.pending || { mode: 'practice', cats: [], panel: tpl.value ? defaultPanel(tpl.value) : [] }
  const label = run?.label || (p.value ? `${MODES[setup.mode].label} ${nextSeq(p.value, setup.mode)}회차` : '')
  const seats = setup.panel
  const script = tpl.value ? buildScript(tpl.value, setup.cats, seats.map((j) => j.key), setup.skip || []) : []
  // 개발 중에는 /sim?step=8&freeze=1 처럼 특정 단계에 멈춰 볼 수 있습니다.
  const dev = import.meta.env.DEV ? route.query : {}
  const idx = ref(dev.step ? +dev.step : run ? script.findIndex((s) => s.qi === run.q) : 0)
  const left = ref(dev.left ? +dev.left : run ? run.left : 1800)
  const phase = ref(dev.phase ? +dev.phase : 0) // 현재 단계에서 흐른 시간(초)
  const modal = ref(null)
  const finished = ref(false)
  const bars = ref(Array(14).fill(6))
  const cur = computed(() => script[idx.value] || script[script.length - 1])
  // 질문 수: 꼬리질문 · 끼어들기도 질문 하나로 셈 (지금까지 나온 질문 · 꼬리질문 · 끼어들기 수)
  const qCount = computed(() => Math.max(1, script.slice(0, idx.value + 1).filter((x) => x.t === 'ask' || x.t === 'intr').length))
  const answering = computed(() => cur.value.t === 'answer' && !finished.value)
  // 지금 말하는 자리 번호 (없으면 -1)
  const speaker = computed(() => (cur.value.t === 'ask' || cur.value.t === 'intr') && !finished.value ? askerIndex(seats, cur.value.judge) : -1)
  const answerSec = computed(() => {
    // 이어서 답변은 끼어들기 전 답변 시간부터 이어서 셉니다.
    let s = phase.value, i = idx.value - 1
    while (cur.value.cont && i >= 0 && script[i].t !== 'ask') { if (script[i].t === 'answer') s += script[i].dur; i-- }
    return s
  })
  const asked = computed(() => {
    const inCats = tpl.value.questions.filter((q) => !setup.cats.length || setup.cats.includes(q.judge))
    const kept = inCats.filter((q) => !(setup.skip || []).includes(q.title))
    return kept.length ? kept : inCats
  })
  // 중간에 회차를 끝내면(일시정지 → 회차 종료) 지금까지 나온 질문만 셈
  const early = ref(false)
  const counts = computed(() => early.value ? (() => {
    const upto = script.slice(0, idx.value + 1)
    return { q: new Set(upto.filter((x) => x.t === 'ask').map((x) => x.qi)).size, tail: upto.filter((x) => x.t === 'ask' && x.tail).length, intr: upto.filter((x) => x.t === 'intr').length }
  })() : ({
    q: asked.value.length,
    tail: asked.value.filter((q) => q.tail).length,
    intr: asked.value.filter((q) => q.intr && (!setup.cats.length || setup.cats.includes(q.intr.judge)) && seats.some((j) => j.key === q.intr.judge)).length,
  }))
  // ───────── 진행
  let mic = null, raf = 0, timer = 0, lastVoice = 0
  const micOn = ref(false)
  const running = () => !modal.value && !finished.value
  function enter() {
    phase.value = 0
    const s = cur.value
    if (s.t !== 'answer') speak(s.text, s.judge)
  }
  function next() {
    const prevQ = cur.value.qi
    if (idx.value >= script.length - 1) return end()
    // 30분이 지나면 지금 질문까지만 진행합니다.
    if (left.value < 0 && script[idx.value + 1].qi !== prevQ) return end()
    idx.value++
    enter()
  }
  function tick() {
    if (!running()) return
    left.value--
    phase.value++
    if (phase.value < cur.value.dur) return
    // 답변: 정해진 시간이 지나도 아직 말하고 있으면 기다림 (조용해진 지 2.5초, 마지막 답변은 4초 뒤에 넘어감).
    //   주변 소음이 커서 계속 말하는 것처럼 들려도 정해진 시간 + 20초가 지나면 넘어감 (멈추지 않게)
    if (cur.value.t === 'answer' && micOn.value && phase.value < cur.value.dur + 20) {
      const need = idx.value >= script.length - 1 ? 4 : 2.5
      if ((performance.now() - lastVoice) / 1000 < need) return
    }
    next()
  }
  // 마이크 버튼: 답변 중에 누르면 답변을 끝내고 다음으로
  function finish() { if (answering.value && running()) next() }
  function end(fromPause = false) {
    early.value = fromPause && idx.value < script.length - 1
    // 끝낸 답변도, 지금 하던 답변도 없으면(질문만 듣고 끝냄) 보고서 없이 홈으로
    noAnswer.value = !script.slice(0, idx.value + (answering.value ? 1 : 0)).some((x) => x.t === 'answer')
    finished.value = true
    hush()
    modal.value = 'end'
    if (noAnswer.value) return
    endCount.value = 7
    endTimer = setInterval(() => { if (--endCount.value <= 0) toReport() }, 1000)
  }
  const endCount = ref(7)
  const noAnswer = ref(false)
  let endTimer = 0
  function toReport() {
    clearInterval(endTimer)
    if (noAnswer.value) { leaving = true; router.push('/'); return }
    if (!p.value || p.value.sessions.some((s) => s.no === no)) return
    finishSession(p.value.id, { dur: 1800 - left.value, counts: counts.value, setup })
    router.replace(`/proposals/${p.value.id}/report`)
  }
  function pause(kind) {
    if (finished.value) return
    modal.value = kind
    hush()
  }
  function resume() { modal.value = null; enter() }
  function saveRun() {
    if (!p.value || finished.value) return
    p.value.run = { no, label, setup, q: cur.value.qi, left: left.value, at: Date.now() }
  }
  function leave() {
    leaving = true
    saveRun()
    router.push('/')
  }
  // 뒤로 가기 등으로 화면을 벗어나려 하면 먼저 '나갈까요?' 확인 (나가도 멈춘 곳은 저장됨). 로그인 만료 이동은 막지 않음
  let leaving = false, nextTo = null
  onBeforeRouteLeave((to) => {
    if (leaving || finished.value || to.name === 'login') { hush(); saveRun(); return true }
    nextTo = to.fullPath
    pause('leave')
    return false
  })
  function stay() { resume() }
  function leaveNow() { leaving = true; saveRun(); router.push(nextTo || '/') }
  // 새로고침 · 탭 닫기: 브라우저 기본 경고
  const warnUnload = (e) => { saveRun(); if (!finished.value) { e.preventDefault(); e.returnValue = '' } }

  // ───────── 마이크
  async function startMic() {
    try {
      mic = await openMic()
      mic.stream.getAudioTracks()[0].addEventListener('ended', () => pause('mic'))
      micOn.value = true
    } catch { mic = null; micOn.value = false }
  }
  async function recheckMic() {
    mic?.close()
    try { mic = await openMic(); mic.stream.getAudioTracks()[0].addEventListener('ended', () => pause('mic')); resume() } catch { /* 계속 끊긴 상태 */ }
  }
  function meter() {
    const t = performance.now() / 1000
    const lv = answering.value && running() ? (mic ? mic.level() : 0.45 + 0.35 * Math.sin(t * 5.3) * Math.sin(t * 2.1)) : 0
    if (mic && lv > 0.06) lastVoice = performance.now() // 말하는 중
    bars.value = bars.value.map((_, k) => Math.max(6, Math.round(6 + lv * 34 * (0.55 + 0.45 * Math.abs(Math.sin(t * 7 + k * 1.7))))))
    raf = requestAnimationFrame(meter)
  }

  // ───────── 연결
  const offline = () => pause('net')
  const online = () => { if (modal.value === 'net') resume() }
  function keys(e) {
    if (!import.meta.env.DEV || e.target.tagName === 'INPUT') return
    if (e.key === 's' && running()) next() // 다음 단계로
    if (e.key === 'o') left.value = Math.min(left.value, 3) // 30분 초과 확인용
    if (e.key === 'm') pause('mic')
    if (e.key === 'n') { if (modal.value === 'net') resume(); else pause('net') }
  }

  onMounted(() => {
    if (!tpl.value) return
    if (p.value.run) p.value.run = null
    startMic()
    meter()
    if (dev.modal) modal.value = dev.modal
    if (dev.freeze) return
    enter()
    timer = setInterval(tick, 1000)
    addEventListener('offline', offline)
    addEventListener('online', online)
    addEventListener('keydown', keys)
    addEventListener('beforeunload', warnUnload)
  })
  onBeforeUnmount(() => {
    clearInterval(timer); clearInterval(endTimer); cancelAnimationFrame(raf); hush(); mic?.close()
    removeEventListener('offline', offline); removeEventListener('online', online); removeEventListener('keydown', keys)
    removeEventListener('beforeunload', warnUnload)
  })
  return { ready: tpl, p, seats, label, left, qCount, answering, speaker, cur, answerSec, bars, modal, pause, resume, leave, recheckMic, counts, endCount, toReport, stay, leaveNow, micOn, finish, endFromPause: () => end(true), noAnswer }
}
