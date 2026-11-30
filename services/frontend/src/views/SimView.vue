<!-- 질의응답 시뮬레이션. 자막 없이 음성으로만 진행합니다. -->
<template>
  <div v-if="isLive || ready" class="shell">
    <header class="shd">
      <MascotMark :size="34" glass /><span class="sep" />
      <b>{{ p?.name || '질의응답' }}</b><span class="sep" /><span class="rn">{{ label }}</span>
      <!-- 흐른 시간 / 30:00 (상단 바 가운데). 30분을 넘기면 빨갛게 -->
      <div class="tmr c" :class="{ over: left < 0 }"><b>{{ fmtDur(1800 - left) }}</b><i>/ 30:00</i></div>
      <div class="shr">
        <span class="qno">질문 <b>{{ qCount }}</b></span>
        <span v-if="!isLive || (answering && micOn)" class="rec">녹음 중</span>
      </div>
    </header>

    <div class="simb2" :class="{ ans: answering }">
      <div v-if="speaker >= 0" class="spot3" :class="{ o: cur.t === 'intr' }" :style="spotStyle" />
      <!-- 같은 분야 위원은 한 자리로 묶고(명패 하나), 얼굴 아래에 세부 분야 · 직책. 분야는 최대 5개라 10명이어도 5묶음 -->
      <div ref="juryEl" class="jury2">
        <div v-for="(g, gi) in groups" :key="g.key" class="grp" :class="{ on: g.members.some((m) => m.i === speaker), intr: g.members.some((m) => m.i === speaker) && cur.t === 'intr' }" :style="{ transform: `translateY(${DY(gi)}px)`, '--pav': pav + 'px' }">
          <div class="gm">
            <div v-for="m in g.members" :key="m.j.id || m.i" :ref="(el) => (seatEls[m.i] = el)" class="seat" :class="seatCls(m.i)">
              <div class="tag">
                <template v-if="speaker === m.i">
                  <span class="wv2 live" :class="{ o: cur.t === 'intr' }"><i v-for="(h, k) in WAVE" :key="k" :style="{ height: h + 'px' }" /></span>
                  <span class="stb2" :class="{ o: cur.t === 'intr' }">{{ cur.t === 'intr' ? '끼어들기' : cur.tail ? '꼬리질문' : '질문 중' }}</span>
                </template>
                <span v-else-if="cur.done && askerIndex(seats, cur.done) === m.i" class="stb2 g"><Icon n="check" :s="12" :w="2.6" />확인함</span>
              </div>
              <div class="pav"><template v-if="speaker === m.i"><span class="r1" /><span class="r2" /></template><div class="pph" v-html="faceSvg(m.j)" /></div>
              <div class="cap"><b>{{ m.j.sub }}</b><small>{{ m.j.rank }}</small></div>
            </div>
          </div>
          <div class="plate"><b>{{ g.key }} 위원</b><small v-if="g.members.length > 1">{{ g.members.length }}명</small></div>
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
        <template v-if="isLive">
          <span role="status">{{ phaseText }}</span>
          <span v-if="st.notice">{{ NOTICE[st.notice.code] || st.notice.code }}</span>
          <span v-if="st.error && !st.error.fatal" role="alert">{{ st.error.message }}</span>
          <button v-if="st.question?.audio" class="btn" @click="showText = !showText">{{ showText ? '자막 숨기기' : '자막 보기' }}</button>
          <span v-if="st.question && (!st.question.audio || showText)" data-testid="question-text">{{ st.question.text }}</span>
          <button v-if="answering && micOn" class="btn" @click="finish">답변 완료</button>
          <details v-if="answering" :open="!micOn"><summary>글로 답변하기</summary>
            <form @submit.prevent="sendText"><input v-model="draft" aria-label="글 답변"><button :disabled="!draft.trim()">보내기</button></form>
          </details>
        </template>
      </div>
      <button v-if="isLive" class="btn sim-end" :disabled="!canControl" @click="modal = 'confirm-end'">종료</button>
      <button :disabled="isLive && !canControl" class="pz2" @click="pause('pause')"><Icon n="pause" :s="15" />일시정지</button>
    </div>

    <Confirm v-if="modal === 'confirm-end'" title="질의응답을 끝낼까요?" ok="종료" cancel="계속" @ok="endNow" @cancel="modal = null"><p>지금까지 답한 내용으로 보고서를 만듭니다.</p></Confirm>
    <Confirm v-if="st?.phase === 'error' || st?.phase === 'closed'" title="질의응답을 이어 갈 수 없습니다." ok="내 제안으로" :dismissable="false" @ok="leave"><p role="alert">{{ st.error?.message || '연결이 끊겼습니다.' }}</p></Confirm>
    <Confirm v-if="modal === 'pause' || st?.phase === 'paused'" title="일시정지했습니다." icon="pause" ok="이어서 진행" cancel="나가기" :dismissable="false" @ok="resume" @cancel="leave">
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
    <Confirm v-if="modal === 'end' || st?.phase === 'ended'" title="질의응답이 끝났습니다." icon="check" tone="ok" ok="다음" :width="460" :dismissable="false" @ok="toReport">
      <div class="kv">
        <div><span>질문</span><b>{{ counts.q }}개</b></div><div><span>꼬리질문</span><b>{{ counts.tail }}개</b></div>
        <div><span>끼어들기</span><b>{{ counts.intr }}회</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div>
      </div>
      <p v-if="isLive" class="note2">{{ END_TEXT[st.ended?.reason] }}</p>
      <p v-else class="note2">{{ endCount }}초 뒤 보고서 생성으로 넘어갑니다.</p>
    </Confirm>
  </div>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, unref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { useMockSimulation } from '../lib/useMockSimulation'
import { useLiveSimulation } from '../lib/useLiveSimulation'
import { fmtDur } from '../lib/store'
import { faceSvg, askerIndex } from '../lib/panel'
import MascotMark from '../components/MascotMark.vue'
import Confirm from '../components/Confirm.vue'
import Icon from '../components/Icon.vue'

const isLive = Boolean(useRoute().params.sessionId)
const { ready, p, seats, label, left, qCount, answering, speaker, cur, answerSec, bars, modal,
  pause, resume, leave, recheckMic, counts, endCount, toReport, st, micOn, phaseText,
  canControl, showText, draft, sendText, finish, endNow, NOTICE, END_TEXT,
} = isLive ? useLiveSimulation() : useMockSimulation()
const WAVE = [8, 16, 26, 14, 30, 20, 10, 24, 12, 6]
// 자리가 몇 개든 가운데가 앞으로 나온 반원 배치
// 같은 분야끼리 묶음(처음 나온 순서). 묶음이 몇 개든 가운데가 앞으로 나온 반원 배치
const groups = computed(() => {
  const out = []
  unref(seats).forEach((j, i) => {
    let g = out.find((x) => x.key === j.key)
    if (!g) out.push((g = { key: j.key, members: [] }))
    g.members.push({ j, i })
  })
  return out
})
const DY = (gi) => { const c = (groups.value.length - 1) / 2; return c ? Math.round(64 * ((gi - c) / c) ** 2) : 0 }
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
const spotStyle = computed(() => (spotX.value == null ? {} : { left: spotX.value + 'px' }))
watch(speaker, () => nextTick(measureSpot), { immediate: true })
function seatCls(i) {
  if (speaker.value === i) return ['on', cur.value.t === 'intr' && 'intr']
  return answering.value ? 'listen' : 'idle'
}

onMounted(() => window.addEventListener('resize', measureSpot))
onBeforeUnmount(() => window.removeEventListener('resize', measureSpot))
</script>

<style scoped>
.sim-end { position: absolute; right: 24px; top: 16px; z-index: 2 }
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
</style>
