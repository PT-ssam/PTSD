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

    <!-- 갤러리 보기(줌의 '갤러리'처럼): 위원 모두 같은 크기의 정사각형 칸 (4명까지 한 줄, 5명부터 두 줄). 화면에 맞춰 크기를 정하고 최대 300px.
         말하는 위원은 크게 키우지 않고 테두리 · '질문 중' 표시로만 구분. 말하지 않는 위원은 부드러운 보통 표정 -->
    <div class="simb2 vc" :class="{ ans: answering }">
      <div ref="galEl" class="vc-gal">
        <div class="vc-grid" :style="{ '--w': tileW + 'px', width: gridW + 'px', gap: layout.gap + 'px' }">
          <!-- 칸 안 아래쪽 이름표: '위원 (직책)' / 세부분야 모두 (두 줄까지, 항목 중간에서 끊지 않고 항목째 줄바꿈, 넘치면 마우스를 올려 전체) -->
          <div v-for="(j, i) in seatList" :key="j.id || i" class="vc-seat">
          <div class="vc-tile" :class="{ talk: speaker === i, intr: speaker === i && cur.t === 'intr' }">
            <div class="vc-tph" v-html="tileFace(j, i)" />
            <span v-if="speaker === i" class="vc-chip" :class="{ o: cur.t === 'intr' }"><span class="wv2 live" :class="{ o: cur.t === 'intr' }"><i v-for="(h, k) in WAVE.slice(0, 6)" :key="k" :style="{ height: h * 0.5 + 'px' }" /></span>{{ cur.t === 'intr' ? '끼어들기' : cur.tail ? '꼬리질문' : '질문 중' }}</span>
            <span v-else-if="cur.done && askerIndex(seatList, cur.done) === i" class="vc-chip g"><Icon n="check" :s="11" :w="2.8" />확인함</span>
            <div class="vc-name"><b>{{ withRank(`${j.key} 위원`, j) }}</b><small :title="subList(j).join(', ')"><template v-for="(x, xi) in subList(j)" :key="xi"><span>{{ x }}{{ xi < subList(j).length - 1 ? ' ·' : '' }}</span>{{ ' ' }}</template></small></div>
          </div>
          </div>
        </div>
      </div>
      <div v-if="left < 0" class="ovw"><div class="ovb"><Icon n="clock" :s="16" />30분이 지났습니다. 지금 질문까지만 진행합니다.</div></div>
      <!-- 백엔드 연결 모드: 자막 · 알림 · 오류는 조작 줄 위에 -->
      <div v-if="isLive && (st.notice || (st.error && !st.error.fatal) || (st.question && (!st.question.audio || showText)))" class="vc-live">
        <span v-if="st.notice" class="vc-note">{{ NOTICE[st.notice.code] || st.notice.code }}</span>
        <span v-if="st.error && !st.error.fatal" class="vc-note bad" role="alert">{{ st.error.message }}</span>
        <span v-if="st.question && (!st.question.audio || showText)" class="vc-sub" data-testid="question-text">{{ st.question.text }}</span>
      </div>
      <!-- 아래 조작 줄: 마이크 · 상태 · (백엔드 연결) 자막 · 글로 답변 · 일시정지 (답변 완료 버튼은 두지 않음: 말이 끝나면 자동으로 넘어감) -->
      <div class="vc-bar">
        <div class="vc-me" :class="{ on: answering }">
          <span class="vc-mic"><Icon n="mic" :s="20" /></span>
          <span class="lv2"><i v-for="(h, k) in bars.slice(0, 10)" :key="k" :style="{ height: Math.max(4, h * 0.6) + 'px' }" /></span>
          <span class="vc-st" role="status"><template v-if="answering"><em />{{ cur.cont ? '이어서 답변' : '답변 중' }} {{ fmtDur(Math.floor(answerSec)) }}</template><template v-else>{{ isLive ? phaseText : '질문을 듣는 중' }}</template></span>
        </div>
        <template v-if="isLive">
          <button v-if="st.question?.audio" type="button" class="vc-btn" @click="showText = !showText">{{ showText ? '자막 숨기기' : '자막 보기' }}</button>
          <details v-if="answering" class="vc-text" :open="!micOn"><summary>글로 답변하기</summary>
            <form @submit.prevent="sendText"><input v-model="draft" aria-label="글 답변" placeholder="답변을 입력해 주세요."><button class="vc-btn pri" :disabled="!draft.trim()">보내기</button></form>
          </details>
        </template>
        <button v-if="isLive" class="vc-btn" :disabled="cancelling" @click="cancelRound">회차 취소</button>
        <button type="button" class="vc-pz" aria-label="일시정지" title="일시정지" :disabled="isLive && !canControl" @click="pause('pause')"><Icon n="pause" :s="18" /></button>
      </div>
      <button v-if="isLive" class="btn sim-end" :disabled="!canControl" @click="modal = 'confirm-end'">종료</button>
    </div>

    <Confirm v-if="modal === 'leave'" title="질의응답을 나갈까요?" icon="out" ok="계속 진행" cancel="나가기" :dismissable="false" @ok="stay" @cancel="leaveNow">
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ qCount }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div></div>
      <p class="note2">{{ isLive ? '나가면 자동으로 일시정지되어 메인에서 이어서 할 수 있습니다.' : '나가도 멈춘 곳이 저장되어 메인에서 이어서 할 수 있습니다.' }}</p>
    </Confirm>
    <Confirm v-if="modal === 'confirm-end'" title="질의응답을 끝낼까요?" ok="종료" cancel="계속" @ok="endNow" @cancel="modal = null"><p>지금까지 답한 내용으로 보고서를 만듭니다.</p></Confirm>
    <Confirm v-if="st?.question && ['closed', 'error'].includes(st.phase) && ['1006', 'TICKET_RETRY', 'RESUME_FAILED', 'STREAM_FAILED'].includes(st.error?.code)" title="회차 연결이 끊겼습니다." ok="다시 연결" cancel="나가기" :dismissable="false" @ok="resume" @cancel="leave"><p>같은 회차의 마지막 저장 지점에서 다시 연결을 시도합니다.</p></Confirm>
    <Confirm v-else-if="st?.phase === 'error' || st?.phase === 'closed'" title="질의응답을 이어 갈 수 없습니다." ok="내 제안으로" :dismissable="false" @ok="leave"><p role="alert">{{ st.error?.message || '연결이 끊겼습니다.' }}</p></Confirm>
    <Confirm v-if="modal === 'pause' || st?.phase === 'paused'" title="일시정지했습니다." icon="pause" ok="이어서 진행" cancel="나가기" :dismissable="false" @ok="resume" @cancel="leave">
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ qCount }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div></div>
      <button v-if="isLive" class="btn" :disabled="cancelling" @click="cancelRound">회차 취소</button>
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
    <Confirm v-if="st?.phase === 'blocked' && conflict" :title="conflict.reason === 'OTHER_SESSION_PAUSED' ? '일시정지한 회차가 있습니다.' : '다른 탭에서 진행 중입니다.'"
      :ok="conflict.reason === 'OTHER_SESSION_PAUSED' ? '일시정지한 회차로 이동' : '내 제안으로'"
      :cancel="conflict.reason === 'OTHER_SESSION_PAUSED' ? '내 제안으로' : ''" :dismissable="false"
      @ok="conflict.reason === 'OTHER_SESSION_PAUSED' ? openPausedRound() : leave()" @cancel="leave">
      <p v-if="conflict.reason === 'OTHER_SESSION_PAUSED'">「{{ conflict.projectTitle }}」의 일시정지한 회차를 이어서 종료하거나 취소한 뒤 새 회차를 시작하세요.</p>
      <p v-else>「{{ conflict.projectTitle }}」의 이 회차가 이미 열려 있습니다. 진행 중인 탭에서 계속하세요.</p>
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
import { computed, onBeforeUnmount, onMounted, ref, unref } from 'vue'
import { useRoute } from 'vue-router'
import { useMockSimulation } from '../lib/useMockSimulation'
import { useLiveSimulation } from '../lib/useLiveSimulation'
import { fmtDur } from '../lib/store'
import { faceSvg, askerIndex, withRank } from '../lib/panel'
import MascotMark from '../components/MascotMark.vue'
import Confirm from '../components/Confirm.vue'
import Icon from '../components/Icon.vue'

const isLive = Boolean(useRoute().params.sessionId)
const { conflict, openPausedRound, ready, p, seats, label, left, qCount, answering, speaker, cur, answerSec, bars, modal,
  pause, resume, leave, recheckMic, counts, endCount, toReport, st, micOn, phaseText,
  canControl, showText, draft, sendText, cancelRound, cancelling, endNow, NOTICE, END_TEXT, stay, leaveNow,
} = isLive ? useLiveSimulation() : useMockSimulation()
const WAVE = [8, 16, 26, 14, 30, 20, 10, 24, 12, 6]
const seatList = computed(() => unref(seats) || [])
// 갤러리 줄 나누기: 4명까지 한 줄, 5명부터 두 줄(5 → 3 · 2, 10 → 5 · 5). 칸은 정사각형, 최대 300px
const galEl = ref(null)
const gal = ref({ w: 1000, h: 500 })
const GAP = 18, MAXW = 300, CAP = 0 // CAP: 칸 밖 글 높이 (세부분야는 칸 안 이름표로 옮겨 0)
// 세부분야를 하나씩 나눠, 줄이 넘어갈 때 항목 중간이 아니라 항목째 다음 줄로
const subList = (j) => (j.subs?.length ? j.subs : (j.sub ? j.sub.split(/\s*,\s*/) : ['분야 전체']))
const layout = computed(() => {
  const n = seatList.value.length || 1
  if (window.matchMedia('(max-width: 719px)').matches) {
    const c = Math.min(n, gal.value.w < 430 ? 2 : 3)
    return { c, gap: 8, w: Math.min(180, Math.floor((gal.value.w - (c - 1) * 8) / c)) }
  }
  const c = n <= 4 ? n : Math.ceil(n / 2)
  const r = Math.ceil(n / c)
  const w = Math.min((gal.value.w - (c - 1) * GAP) / c, (gal.value.h - (r - 1) * GAP - r * CAP) / r)
  return { c, gap: GAP, w: Math.floor(Math.max(80, Math.min(MAXW, w))) }
})
const tileW = computed(() => layout.value.w)
const gridW = computed(() => layout.value.c * layout.value.w + (layout.value.c - 1) * layout.value.gap)
let ro = null
onMounted(() => { ro = new ResizeObserver(([e]) => { gal.value = { w: e.contentRect.width, h: e.contentRect.height } }); if (galEl.value) ro.observe(galEl.value) })
onBeforeUnmount(() => ro?.disconnect())
// 말하는 위원만 우호도 표정, 나머지는 보통 표정 (공격적인 얼굴이 계속 보이면 부담스럽다는 의견)
const tileFace = (j, i) => faceSvg(speaker.value === i ? j : { ...j, affinityCode: 'NEUTRAL', stance: '중립' })
</script>

<style scoped>
.sim-end { position: absolute; right: 24px; top: 16px; z-index: 2 }
/* 흐른 시간: 상단 가운데 */
.shd { position: relative }
.tmr.c { position: absolute; left: 50%; transform: translateX(-50%) }
/* ───── 갤러리 보기 */
.vc { display: flex; flex-direction: column; gap: 14px; padding: 28px 40px 20px; min-height: 0; position: relative }
.vc-gal { position: relative; z-index: 1; flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center }
.vc-grid { display: flex; flex-wrap: wrap; justify-content: center; gap: 18px }
.vc-seat { width: var(--w); display: flex; flex-direction: column }
.vc-tile { position: relative; width: var(--w); height: var(--w); border-radius: 16px; overflow: hidden; background: var(--soft); border: 2px solid transparent; box-shadow: 0 14px 32px -22px rgba(30, 15, 90, .45); transition: border-color .3s, box-shadow .3s }
.vc-tile.talk { border-color: var(--pri); box-shadow: 0 0 0 4px color-mix(in srgb, var(--pri) 18%, transparent), 0 14px 32px -18px rgba(91, 46, 230, .5) }
.vc-tile.intr { border-color: #e8590c; box-shadow: 0 0 0 4px rgba(232, 89, 12, .16), 0 14px 32px -18px rgba(232, 89, 12, .45) }
.vc-tph { position: absolute; inset: 0 }
.vc-tph :deep(img) { object-position: center 30% }
.vc-tph :deep(svg) { width: 100%; height: 100% }
.vc-chip { position: absolute; top: 10px; left: 10px; display: inline-flex; align-items: center; gap: 6px; height: 26px; padding: 0 10px; border-radius: 13px; background: rgba(255, 255, 255, .94); color: var(--chipT); font-size: 12px; font-weight: 800 }
.vc-chip .wv2 { height: 14px; gap: 2px } .vc-chip .wv2 i { width: 3px }
.vc-chip.o { color: #c2410c } .vc-chip.g { color: var(--ok); background: color-mix(in srgb, var(--okBg) 90%, #fff) }
/* 다크: 흰 바탕에 연보라 글자라 거의 안 보였음 → 어두운 바탕 + 밝은 글자 · 진한 음파 */
:global([data-theme=dark] .vc-chip) { background: rgba(18, 14, 36, .9); color: #e6deff; box-shadow: 0 0 0 1px rgba(155, 128, 255, .55) }
:global([data-theme=dark] .vc-chip .wv2 i) { background: #b8a2ff }
:global([data-theme=dark] .vc-chip.o) { color: #ffb27a; box-shadow: 0 0 0 1px rgba(255, 122, 48, .6) }
:global([data-theme=dark] .vc-chip.o .wv2 i) { background: #ff8a45 }
:global([data-theme=dark] .vc-chip.g) { background: rgba(10, 30, 22, .9); color: #6fe3b0; box-shadow: 0 0 0 1px rgba(79, 211, 154, .45) }
.vc-name { position: absolute; left: 0; right: 0; bottom: 0; display: flex; flex-direction: column; gap: 1px; padding: 22px 12px 10px; background: linear-gradient(transparent, rgba(20, 12, 50, .72)); color: #fff }
.vc-name b { font-size: 13.5px; font-weight: 800; white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.vc-name small { font-size: 12px; line-height: 1.45; color: rgba(255, 255, 255, .85); display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow: hidden }
.vc-name small span { display: inline-block; white-space: nowrap; max-width: 100%; overflow: hidden; text-overflow: ellipsis; vertical-align: top } /* 항목째 줄바꿈 */
/* 백엔드 연결 모드: 자막 · 알림 */
.vc-live { position: relative; z-index: 1; align-self: center; display: flex; flex-direction: column; align-items: center; gap: 6px; max-width: min(760px, 100%) }
.vc-sub { padding: 10px 16px; border-radius: 12px; background: rgba(20, 12, 50, .78); color: #fff; font-size: 14px; line-height: 1.55; text-align: center }
.vc-note { padding: 6px 12px; border-radius: 14px; background: var(--chip); color: var(--chipT); font-size: 12.5px; font-weight: 700 } .vc-note.bad { background: var(--badBg); color: var(--bad) }
/* 아래 조작 줄: 가운데 알약 모양 */
.vc-bar { position: relative; z-index: 1; flex: none; align-self: center; display: flex; align-items: center; gap: 10px; padding: 8px; border-radius: 30px; background: color-mix(in srgb, var(--card) 88%, transparent); border: 1px solid var(--line); box-shadow: 0 14px 34px -20px rgba(30, 15, 90, .45); backdrop-filter: blur(10px) }
.vc-me { display: flex; align-items: center; gap: 12px; padding-right: 8px }
.vc-mic { width: 44px; height: 44px; border-radius: 50%; display: flex; align-items: center; justify-content: center; background: var(--seg); color: var(--ink3); transition: background .3s, color .3s }
.vc-me.on .vc-mic { background: linear-gradient(160deg, #22b573, #128a55); color: #fff; box-shadow: 0 0 0 5px rgba(22, 146, 79, .14) }
.vc-me .lv2 { height: 26px; gap: 3px } .vc-me .lv2 i { width: 3px; background: var(--line2) } .vc-me.on .lv2 i { background: #22b573 }
.vc-st { min-width: 128px; display: flex; align-items: center; gap: 6px; font-size: 13.5px; font-weight: 700; color: var(--ink2); font-variant-numeric: tabular-nums; white-space: nowrap }
.vc-me.on .vc-st { color: var(--ok) }
.vc-st em { width: 8px; height: 8px; border-radius: 50%; background: #22b573; animation: vc-rec 1.2s ease-in-out infinite }
@keyframes vc-rec { 50% { opacity: .3 } }
.vc-btn { height: 36px; padding: 0 14px; border: 1px solid var(--line2); border-radius: 18px; background: var(--card); font: inherit; font-size: 13px; font-weight: 700; color: var(--ink2); cursor: pointer; white-space: nowrap }
.vc-btn.pri { background: var(--pri); border-color: var(--pri); color: #fff } .vc-btn:disabled { opacity: .5; cursor: default }
.vc-text { position: relative }
.vc-text summary { list-style: none; height: 36px; padding: 0 14px; border: 1px solid var(--line2); border-radius: 18px; display: flex; align-items: center; font-size: 13px; font-weight: 700; color: var(--ink2); cursor: pointer; white-space: nowrap }
.vc-text summary::-webkit-details-marker { display: none }
.vc-text form { position: absolute; bottom: calc(100% + 10px); right: 0; width: 360px; display: flex; gap: 6px; padding: 8px; border: 1px solid var(--line2); border-radius: 12px; background: var(--card); box-shadow: 0 14px 34px -18px rgba(30, 15, 90, .45) }
.vc-text input { flex: 1; min-width: 0; height: 36px; padding: 0 10px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field); font: inherit; font-size: 13px; color: var(--ink); outline: 0 }
.vc-pz { width: 44px; height: 44px; border-radius: 50%; border: 0; background: #ef4f5f; color: #fff; display: flex; align-items: center; justify-content: center; cursor: pointer }
.vc-pz:hover:not(:disabled) { background: #d93a4b } .vc-pz:disabled { opacity: .5; cursor: default }

@media screen and (max-width: 719px) {
  .shd { height: auto; min-height: 58px; padding: 8px 12px; gap: 6px; flex-wrap: wrap }
  .shd > b { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
  .shd .sep { display: none }
  .tmr.c { position: static; transform: none }
  .vc { min-height: 0; overflow-y: auto; padding: 12px 12px max(12px, env(safe-area-inset-bottom)); gap: 8px }
  .vc-gal { align-items: flex-start; min-height: 0; overflow-y: auto }
  .vc-grid { gap: 8px }
  .vc-chip { left: 4px; top: 4px; padding-inline: 5px; font-size: 11px }
  .vc-chip .wv2 { display: none }
  .vc-name { padding: 12px 5px 5px }
  .vc-name b, .vc-name small { font-size: 11px }
  .vc-bar { align-self: stretch; flex-wrap: wrap; border-radius: 14px }
  .vc-me { flex: 1 }
  .vc-st { min-width: 0 }
  .vc-text, .vc-live { max-width: 100% }
  .vc-text form { position: static; width: 100%; margin-top: 6px }
  .vc-text[open] { order: 1; width: 100% }
  .vc-text input { font-size: 16px }
  .sim-end { position: static; align-self: flex-end; flex: none }
}
</style>
