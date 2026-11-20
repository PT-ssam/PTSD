<!-- 질의응답 시뮬레이션. 자막 없이 음성으로만 진행합니다. -->
<template>
  <div v-if="p && tpl" class="shell">
    <header class="shd">
      <MascotMark :size="34" glass /><span class="sep" />
      <b>{{ p.name }}</b><span class="sep" /><span class="rn">{{ label }}</span>
      <div class="shr">
        <span class="qno">질문 <b>{{ cur.qi + 1 }}</b></span>
        <div v-if="left >= 0" class="tmr"><small>남은 시간</small><b>{{ fmtDur(left) }}</b><i>/ 30:00</i></div>
        <div v-else class="tmr over"><small>시간 초과</small><b>+{{ fmtDur(-left) }}</b><i>/ 30:00</i></div>
        <span class="rec">녹음 중</span>
      </div>
    </header>
    <div class="tp" :class="{ over: left < 0 }"><i :style="{ width: Math.min(100, (1800 - left) / 18) + '%' }" /></div>

    <div class="simb2" :class="{ ans: answering }">
      <div v-if="speaker >= 0" class="spot3" :class="{ o: cur.t === 'intr' }" :style="spotStyle" />
      <div class="jury2">
        <div v-for="(j, i) in seats" :key="j.id || j.key" class="seat" :class="seatCls(i)" :style="{ transform: `translateY(${DY(i)}px)`, width: seatW + 'px' }">
          <div class="pav"><template v-if="speaker === i"><span class="r1" /><span class="r2" /></template><div class="pph" v-html="faceSvg(j)" /></div>
          <div class="plate"><b>{{ seatName(seats, j) }}</b><small>{{ j.rank }}</small></div>
          <div class="tag">
            <template v-if="speaker === i">
              <span class="wv2 live" :class="{ o: cur.t === 'intr' }"><i v-for="(h, k) in WAVE" :key="k" :style="{ height: h + 'px' }" /></span>
              <span class="stb2" :class="{ o: cur.t === 'intr' }">{{ cur.t === 'intr' ? '끼어듦' : cur.tail ? '꼬리 질문' : '질문 중' }}</span>
            </template>
            <span v-else-if="cur.done && askerIndex(seats, cur.done) === i" class="stb2 g"><Icon n="check" :s="12" :w="2.6" />확인함</span>
          </div>
        </div>
      </div>
      <svg class="desk2" viewBox="0 0 1440 180" width="1440" height="180"><path d="M150 140 Q720 0 1290 140 L1290 170 Q720 30 150 170 Z" fill="#5b2ee60d" /><path d="M150 140 Q720 0 1290 140" fill="none" stroke="#5b2ee640" stroke-width="2" /></svg>
      <div v-if="left < 0" class="ovw"><div class="ovb"><Icon n="clock" :s="16" />30분이 지났습니다. 지금 질문까지만 진행합니다.</div></div>
      <div class="ctl2">
        <template v-if="answering">
          <div class="me">
            <div class="lv2"><i v-for="(h, k) in bars.slice(0, 7)" :key="k" :style="{ height: h + 'px' }" /></div>
            <div class="mic2 on"><span class="m1" /><span class="m2" /><Icon n="mic" :s="38" /></div>
            <div class="lv2"><i v-for="(h, k) in bars.slice(7)" :key="k" :style="{ height: h + 'px' }" /></div>
          </div>
          <div class="atm2"><span v-if="cur.cont" class="cont">이어서 답변</span><span><em />{{ fmtDur(Math.floor(answerSec)) }}</span></div>
        </template>
        <div v-else class="me"><div class="mic2"><Icon n="mic" :s="28" /></div></div>
      </div>
      <button class="pz2" @click="pause('pause')"><Icon n="pause" :s="15" />일시정지</button>
    </div>

    <Confirm v-if="modal === 'pause'" title="일시정지했습니다." icon="pause" ok="이어서 진행" cancel="나가기" :dismissable="false" @ok="resume" @cancel="leave">
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ cur.qi + 1 }}</b></div><div><span>남은 시간</span><b>{{ fmtDur(Math.max(0, left)) }}</b></div></div>
      <p class="note2">멈춘 동안에는 시간이 흐르지 않습니다.<br>나가도 메인에서 이어서 할 수 있습니다.</p>
    </Confirm>
    <Confirm v-if="modal === 'mic'" title="마이크 연결이 끊겼습니다." icon="micoff" tone="red" ok="마이크 다시 확인" cancel="나가기" :dismissable="false" @ok="recheckMic" @cancel="leave">
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ cur.qi + 1 }}</b></div><div><span>남은 시간</span><b>{{ fmtDur(Math.max(0, left)) }}</b></div></div>
      <p class="note2">자동으로 일시정지했습니다.<br>마이크를 다시 연결한 뒤 이어서 진행해 주세요.</p>
    </Confirm>
    <Confirm v-if="modal === 'net'" title="인터넷 연결이 끊겼습니다." icon="wifi" tone="red" cancel="나가기" :dismissable="false" @cancel="leave">
      <div class="rcn"><i class="spin" />다시 연결하고 있습니다.</div>
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ cur.qi + 1 }}</b></div><div><span>남은 시간</span><b>{{ fmtDur(Math.max(0, left)) }}</b></div></div>
      <p class="note2">연결되면 멈춘 곳부터 이어서 진행합니다.<br>끊긴 동안에는 시간이 흐르지 않습니다.</p>
    </Confirm>
    <Confirm v-if="modal === 'end'" title="질의응답이 끝났습니다." icon="check" tone="ok" ok="다음" :width="460" :dismissable="false" @ok="toReport">
      <div class="kv">
        <div><span>질문</span><b>{{ counts.q }}개</b></div><div><span>꼬리 질문</span><b>{{ counts.tail }}개</b></div>
        <div><span>끼어들기</span><b>{{ counts.intr }}회</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div>
      </div>
      <p class="note2">{{ endCount }}초 뒤 보고서 생성으로 넘어갑니다.</p>
    </Confirm>
  </div>
</template>

<script setup>
import MascotMark from '../components/MascotMark.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { getProposal, nextNo, nextSeq, fmtDur, finishSession } from '../lib/store'
import { MODES, defaultPanel, faceSvg, seatName, askerIndex } from '../lib/panel'
import { TEMPLATES } from '../lib/templates'
import { FACE } from '../lib/faces'
import { buildScript } from '../lib/script'
import { openMic, speak, hush } from '../lib/audio'
import Confirm from '../components/Confirm.vue'
import Icon from '../components/Icon.vue'

const route = useRoute()
const router = useRouter()
const p = computed(() => getProposal(route.params.id))
const tpl = computed(() => p.value?.template && TEMPLATES[p.value.template])
if (!tpl.value) router.replace('/')

const WAVE = [8, 16, 26, 14, 30, 20, 10, 24, 12, 6]
const run = p.value?.run
const no = run?.no || (p.value ? nextNo(p.value) : 1)
// 시작 화면에서 고른 모드 · 분야 · 심사위원 (이어서 하기면 멈출 때 저장한 값)
const setup = run?.setup || p.value?.pending || { mode: 'practice', cats: [], panel: tpl.value ? defaultPanel(tpl.value) : [] }
const label = run?.label || (p.value ? `${MODES[setup.mode].label} ${nextSeq(p.value, setup.mode)}회차` : '')
const seats = setup.panel
// 자리가 몇 개든 가운데가 앞으로 나온 반원 배치
const DY = (i) => { const c = (seats.length - 1) / 2; return c ? Math.round(76 * ((i - c) / c) ** 2) : 0 }
const seatW = seats.length > 5 ? Math.max(130, Math.floor(1300 / seats.length) - 36) : 220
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
const answering = computed(() => cur.value.t === 'answer' && !finished.value)
// 지금 말하는 자리 번호 (없으면 -1)
const speaker = computed(() => (cur.value.t === 'ask' || cur.value.t === 'intr') && !finished.value ? askerIndex(seats, cur.value.judge) : -1)
const answerSec = computed(() => {
  // 이어서 답변은 끼어들기 전 답변 시간부터 이어서 셉니다.
  let s = phase.value, i = idx.value - 1
  while (cur.value.cont && i >= 0 && script[i].t !== 'ask') { if (script[i].t === 'answer') s += script[i].dur; i-- }
  return s
})
const spotStyle = computed(() => {
  return { left: `calc(50% + ${(speaker.value - (seats.length - 1) / 2) * (seatW + 36)}px)` }
})
const asked = computed(() => {
  const inCats = tpl.value.questions.filter((q) => !setup.cats.length || setup.cats.includes(q.judge))
  const kept = inCats.filter((q) => !(setup.skip || []).includes(q.title))
  return kept.length ? kept : inCats
})
const counts = computed(() => ({
  q: asked.value.length,
  tail: asked.value.filter((q) => q.tail).length,
  intr: asked.value.filter((q) => q.intr && (!setup.cats.length || setup.cats.includes(q.intr.judge)) && seats.some((j) => j.key === q.intr.judge)).length,
}))
function seatCls(i) {
  if (speaker.value === i) return ['on', cur.value.t === 'intr' && 'intr']
  return answering.value ? 'listen' : 'idle'
}

// ───────── 진행
let mic = null, raf = 0, timer = 0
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
  if (phase.value >= cur.value.dur) next()
}
function end() {
  finished.value = true
  hush()
  modal.value = 'end'
  endCount.value = 7
  endTimer = setInterval(() => { if (--endCount.value <= 0) toReport() }, 1000)
}
const endCount = ref(7)
let endTimer = 0
function toReport() {
  clearInterval(endTimer)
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
  saveRun()
  router.push('/')
}
onBeforeRouteLeave(() => { hush(); saveRun() })

// ───────── 마이크
async function startMic() {
  try {
    mic = await openMic()
    mic.stream.getAudioTracks()[0].addEventListener('ended', () => pause('mic'))
  } catch { mic = null }
}
async function recheckMic() {
  mic?.close()
  try { mic = await openMic(); mic.stream.getAudioTracks()[0].addEventListener('ended', () => pause('mic')); resume() } catch { /* 계속 끊긴 상태 */ }
}
function meter() {
  const t = performance.now() / 1000
  const lv = answering.value && running() ? (mic ? mic.level() : 0.45 + 0.35 * Math.sin(t * 5.3) * Math.sin(t * 2.1)) : 0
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
  addEventListener('beforeunload', saveRun)
})
onBeforeUnmount(() => {
  clearInterval(timer); clearInterval(endTimer); cancelAnimationFrame(raf); hush(); mic?.close()
  removeEventListener('offline', offline); removeEventListener('online', online); removeEventListener('keydown', keys)
  removeEventListener('beforeunload', saveRun)
})
</script>

<style scoped>
.sbrand { font-size: 17px; font-weight: 800; letter-spacing: .06em }
.spot3 { transform: translateX(-50%); transition: left .5s cubic-bezier(.4, 0, .2, 1) }
</style>
