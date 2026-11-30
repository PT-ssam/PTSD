<!-- 질의응답 시뮬레이션. 자막 없이 음성으로만 진행합니다. -->
<template>
  <div v-if="p && tpl" class="shell">
    <header class="shd">
      <MascotMark :size="34" glass /><span class="sep" />
      <b>{{ p.name }}</b><span class="sep" /><span class="rn">{{ label }}</span>
      <!-- 흐른 시간 / 30:00 (상단 바 가운데). 30분을 넘기면 빨갛게 -->
      <div class="tmr c" :class="{ over: left < 0 }"><b>{{ fmtDur(1800 - left) }}</b><i>/ 30:00</i></div>
      <div class="shr">
        <span class="qno">질문 <b>{{ qCount }}</b></span>
        <span class="rec">녹음 중</span>
      </div>
    </header>

    <!-- 화상 회의처럼: 큰 화면 = 지금 질문하는 위원(답하는 동안엔 방금 질문한 위원), 오른쪽 작은 화면들 = 나머지 위원, 아래 = 내 마이크 · 일시정지 -->
    <div class="simb2 vc" :class="{ ans: answering }">
      <!-- 갤러리 보기(줌의 '갤러리'처럼): 위원 모두 같은 크기의 정사각형 칸. 화면에 맞춰 줄 · 칸 수를 자동으로 정하고, 너무 커지지 않게 최대 크기 제한.
           말하는 위원은 크게 키우지 않고 테두리 · '질문 중' 표시로만 구분. 말하지 않는 위원은 부드러운 보통 표정 -->
      <div ref="galEl" class="vc-gal">
        <div class="vc-grid" :style="{ '--w': tileW + 'px', width: gridW + 'px' }">
          <div v-for="(j, i) in seats" :key="j.id || i" class="vc-tile" :class="{ talk: speaker === i, intr: speaker === i && cur.t === 'intr' }">
            <div class="vc-tph" v-html="tileFace(j, i)" />
            <span v-if="speaker === i" class="vc-chip" :class="{ o: cur.t === 'intr' }"><span class="wv2 live" :class="{ o: cur.t === 'intr' }"><i v-for="(h, k) in WAVE.slice(0, 6)" :key="k" :style="{ height: h * 0.5 + 'px' }" /></span>{{ cur.t === 'intr' ? '끼어들기' : cur.tail ? '꼬리질문' : '질문 중' }}</span>
            <span v-else-if="cur.done && askerIndex(seats, cur.done) === i" class="vc-chip g"><Icon n="check" :s="11" :w="2.8" />확인함</span>
            <div class="vc-name"><b>{{ j.key }} 위원</b><small>{{ [j.sub, j.rank].filter(Boolean).join(' · ') }}</small></div>
          </div>
        </div>
      </div>
      <div v-if="left < 0" class="ovw"><div class="ovb"><Icon n="clock" :s="16" />30분이 지났습니다. 지금 질문까지만 진행합니다.</div></div>
      <!-- 아래 조작 줄 -->
      <div class="vc-bar">
        <div class="vc-me" :class="{ on: answering }">
          <span class="vc-mic"><Icon n="mic" :s="20" /></span>
          <span class="lv2"><i v-for="(h, k) in bars.slice(0, 10)" :key="k" :style="{ height: Math.max(4, h * 0.6) + 'px' }" /></span>
          <span class="vc-st"><template v-if="answering"><em />{{ cur.cont ? '이어서 답변' : '답변 중' }} {{ fmtDur(Math.floor(answerSec)) }}</template><template v-else>질문을 듣는 중</template></span>
        </div>
        <button type="button" class="vc-pz" aria-label="일시정지" title="일시정지" @click="pause('pause')"><Icon n="pause" :s="18" /></button>
      </div>
    </div>

    <Confirm v-if="modal === 'leave'" title="질의응답을 나갈까요?" icon="out" ok="계속 진행" cancel="나가기" :dismissable="false" @ok="resume" @cancel="leaveNow">
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ qCount }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div></div>
      <p class="note2">나가도 멈춘 곳이 저장되어<br>메인에서 이어서 할 수 있습니다.</p>
    </Confirm>
    <Confirm v-if="modal === 'pause'" title="일시정지했습니다." icon="pause" ok="이어서 진행" cancel="나가기" :dismissable="false" @ok="resume" @cancel="leave">
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ qCount }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div></div>
      <p class="note2">멈춘 동안에는 시간이 흐르지 않습니다.<br>나가도 메인에서 이어서 할 수 있습니다.</p>
    </Confirm>
    <Confirm v-if="modal === 'mic'" title="마이크 연결이 끊겼습니다." icon="micoff" tone="red" ok="마이크 다시 확인" cancel="나가기" :dismissable="false" @ok="recheckMic" @cancel="leave">
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ qCount }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div></div>
      <p class="note2">자동으로 일시정지했습니다.<br>마이크를 다시 연결한 뒤 이어서 진행해 주세요.</p>
    </Confirm>
    <Confirm v-if="modal === 'net'" title="인터넷 연결이 끊겼습니다." icon="wifi" tone="red" cancel="나가기" :dismissable="false" @cancel="leave">
      <div class="rcn"><i class="spin" />다시 연결하고 있습니다.</div>
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ qCount }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div></div>
      <p class="note2">연결되면 멈춘 곳부터 이어서 진행합니다.<br>끊긴 동안에는 시간이 흐르지 않습니다.</p>
    </Confirm>
    <Confirm v-if="modal === 'end'" title="질의응답이 끝났습니다." icon="check" tone="ok" ok="다음" :width="460" :dismissable="false" @ok="toReport">
      <div class="kv">
        <div><span>질문</span><b>{{ counts.q }}개</b></div><div><span>꼬리질문</span><b>{{ counts.tail }}개</b></div>
        <div><span>끼어들기</span><b>{{ counts.intr }}회</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div>
      </div>
      <p class="note2">{{ endCount }}초 뒤 보고서 생성으로 넘어갑니다.</p>
    </Confirm>
  </div>
</template>

<script setup>
import MascotMark from '../components/MascotMark.vue'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { getProposal, nextNo, nextSeq, fmtDur, finishSession } from '../lib/store'
import { MODES, defaultPanel, faceSvg, askerIndex } from '../lib/panel'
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
// 같은 분야끼리 묶음(처음 나온 순서). 묶음이 몇 개든 가운데가 앞으로 나온 반원 배치
const groups = (() => {
  const out = []
  seats.forEach((j, i) => {
    let g = out.find((x) => x.key === j.key)
    if (!g) out.push((g = { key: j.key, members: [] }))
    g.members.push({ j, i })
  })
  return out
})()
const DY = (gi) => { const c = (groups.length - 1) / 2; return c ? Math.round(64 * ((gi - c) / c) ** 2) : 0 }
// 얼굴 크기
const pav = 140
// 말하는 사람 위 조명: 그 사람 자리의 가운데에 맞춤
const juryEl = ref(null)
const seatEls = []
const spotX = ref(null)
function measureSpot() {
  const el = seatEls[speaker.value]
  const box = juryEl.value?.parentElement
  if (!el || !box) return
  const r = el.querySelector('.pav').getBoundingClientRect(), b = box.getBoundingClientRect()
  spotX.value = r.left + r.width / 2 - b.left
}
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
// 갤러리 줄 나누기: 4명까지 한 줄, 5명부터 두 줄(5 → 3 · 2, 6 → 3 · 3, … 10 → 5 · 5). 칸은 정사각형, 화면에 맞춰 크기를 정하고 최대 300px
const galEl = ref(null)
const gal = ref({ w: 1000, h: 500 })
const GAP = 18, MAXW = 300
const layout = computed(() => {
  const n = seats.length || 1
  const c = n <= 4 ? n : Math.ceil(n / 2)
  const r = Math.ceil(n / c)
  const w = Math.min((gal.value.w - (c - 1) * GAP) / c, (gal.value.h - (r - 1) * GAP) / r)
  return { c, w: Math.floor(Math.min(MAXW, w)) }
})
const tileW = computed(() => layout.value.w)
const gridW = computed(() => layout.value.c * layout.value.w + (layout.value.c - 1) * GAP)
let ro = null
onMounted(() => { ro = new ResizeObserver(([e]) => { gal.value = { w: e.contentRect.width, h: e.contentRect.height } }); if (galEl.value) ro.observe(galEl.value) })
onBeforeUnmount(() => ro?.disconnect())
// 말하는 위원만 우호도 표정, 나머지는 보통 표정 (공격적인 얼굴이 계속 보이면 무섭다는 의견)
const tileFace = (j, i) => faceSvg(speaker.value === i ? j : { ...j, affinityCode: 'NEUTRAL', stance: '중립' })
const spotStyle = computed(() => (spotX.value == null ? {} : { left: spotX.value + 'px' }))
watch(speaker, () => nextTick(measureSpot), { immediate: true })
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
  leaving = true
  saveRun()
  router.push('/')
}
// 뒤로 가기 등으로 화면을 벗어나려 하면: 먼저 '나갈까요?' 확인 (나가도 멈춘 곳은 저장되어 메인에서 이어서 할 수 있음)
let leaving = false
const nextTo = ref(null)
onBeforeRouteLeave((to) => {
  if (leaving || finished.value || to.name === 'login') { hush(); saveRun(); return true } // 로그인 만료로 로그인 화면에 보내질 때는 막지 않음
  nextTo.value = to.fullPath
  pause('leave')
  return false
})
function leaveNow() { leaving = true; saveRun(); router.push(nextTo.value || '/') }
// 새로고침 · 탭 닫기: 브라우저 기본 경고
const warnUnload = (e) => { saveRun(); if (!finished.value) { e.preventDefault(); e.returnValue = '' } }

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

onMounted(() => window.addEventListener('resize', measureSpot))
onBeforeUnmount(() => window.removeEventListener('resize', measureSpot))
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
</script>

<style scoped>
.sbrand { font-size: 17px; font-weight: 800; letter-spacing: .06em }
.spot3 { transform: translateX(-50%); transition: left .5s cubic-bezier(.4, 0, .2, 1) }
/* 흐른 시간: 상단 가운데 */
.shd { position: relative }
.tmr.c { position: absolute; left: 50%; transform: translateX(-50%) }
/* 분야 묶음: 얼굴들 + 명패 하나 */
.jury2 { top: 70px; gap: 28px; align-items: flex-start }
.grp { display: flex; flex-direction: column; align-items: center; transition: transform .3s }
.gm { display: flex; gap: 14px }
.seat { width: calc(var(--pav) + 16px) }
.pav { width: var(--pav); height: var(--pav) }
.tag { height: 58px; padding-top: 0; justify-content: flex-end; padding-bottom: 12px }
.cap { position: relative; z-index: 1; margin-top: 30px; text-align: center; line-height: 1.3 }
/* 말하는 사람 둘레 물결: 얼굴 크기에 맞춰 작게(아래 세부 분야 · 직책 글자를 덮지 않게) */
.pav .r1 { inset: -8px }
.pav .r2 { inset: -15px }
.cap b { display: block; font-size: 15px; font-weight: 700; color: var(--ink); white-space: nowrap }
.cap small { display: block; margin-top: 1px; font-size: 13px; color: var(--ink3) }
.seat.idle .cap { opacity: .55 }
.plate { margin-top: 12px; display: flex; align-items: baseline; gap: 6px; justify-content: center }
.plate small { display: inline }
.grp.on .plate { background: var(--pri2) }
.grp.on.intr .plate { background: #c2410c }
:global([data-theme=dark] .grp.on .plate) { background: var(--pri) }
:global([data-theme=dark] .grp.on.intr .plate) { background: #e8590c }
/* ───── 갤러리 보기 */
.vc { display: flex; flex-direction: column; gap: 18px; padding: 28px 40px 20px; min-height: 0; position: relative }
.vc-gal { position: relative; z-index: 1; flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center }
.vc-grid { display: flex; flex-wrap: wrap; justify-content: center; gap: 18px }
.vc-tile { position: relative; width: var(--w); height: var(--w); border-radius: 16px; overflow: hidden; background: var(--soft); border: 2px solid transparent; box-shadow: 0 14px 32px -22px rgba(30, 15, 90, .45); transition: border-color .3s, box-shadow .3s, transform .3s }
.vc-tile.talk { border-color: var(--pri); box-shadow: 0 0 0 4px color-mix(in srgb, var(--pri) 18%, transparent), 0 14px 32px -18px rgba(91, 46, 230, .5) }
.vc-tile.intr { border-color: #e8590c; box-shadow: 0 0 0 4px rgba(232, 89, 12, .16), 0 14px 32px -18px rgba(232, 89, 12, .45) }
.vc-tph { position: absolute; inset: 0 }
.vc-tph :deep(img) { object-position: center 30% }
.vc-tph :deep(svg) { width: 100%; height: 100% }
.vc-chip { position: absolute; top: 10px; left: 10px; display: inline-flex; align-items: center; gap: 6px; height: 26px; padding: 0 10px; border-radius: 13px; background: rgba(255, 255, 255, .94); color: var(--chipT); font-size: 12px; font-weight: 800 }
.vc-chip .wv2 { height: 14px; gap: 2px } .vc-chip .wv2 i { width: 3px }
.vc-chip.o { color: #c2410c } .vc-chip.g { color: var(--ok); background: color-mix(in srgb, var(--okBg) 90%, #fff) }
.vc-name { position: absolute; left: 0; right: 0; bottom: 0; display: flex; flex-direction: column; gap: 1px; padding: 22px 12px 10px; background: linear-gradient(transparent, rgba(20, 12, 50, .72)); color: #fff }
.vc-name b { font-size: 13.5px; font-weight: 800; white-space: nowrap }
.vc-name small { font-size: 11.5px; color: rgba(255, 255, 255, .82); white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
/* 아래 조작 줄: 가운데 알약 모양 */
.vc-bar { position: relative; z-index: 1; flex: none; align-self: center; display: flex; align-items: center; gap: 10px; padding: 8px; border-radius: 30px; background: color-mix(in srgb, var(--card) 88%, transparent); border: 1px solid var(--line); box-shadow: 0 14px 34px -20px rgba(30, 15, 90, .45); backdrop-filter: blur(10px) }
.vc-me { display: flex; align-items: center; gap: 12px; padding-right: 8px }
.vc-mic { width: 44px; height: 44px; border-radius: 50%; display: flex; align-items: center; justify-content: center; background: var(--seg); color: var(--ink3); transition: background .3s, color .3s }
.vc-me.on .vc-mic { background: linear-gradient(160deg, #22b573, #128a55); color: #fff; box-shadow: 0 0 0 5px rgba(22, 146, 79, .14) }
.vc-me .lv2 { height: 26px; gap: 3px } .vc-me .lv2 i { width: 3px; background: var(--line2) } .vc-me.on .lv2 i { background: #22b573 }
.vc-st { min-width: 128px; display: flex; align-items: center; gap: 6px; font-size: 13.5px; font-weight: 700; color: var(--ink2); font-variant-numeric: tabular-nums }
.vc-me.on .vc-st { color: var(--ok) }
.vc-st em { width: 8px; height: 8px; border-radius: 50%; background: #22b573; animation: vc-rec 1.2s ease-in-out infinite }
@keyframes vc-rec { 50% { opacity: .3 } }
.vc-pz { width: 44px; height: 44px; border-radius: 50%; border: 0; background: #ef4f5f; color: #fff; display: flex; align-items: center; justify-content: center; cursor: pointer }
.vc-pz:hover { background: #d93a4b }
</style>
