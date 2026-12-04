<!-- 질의응답 시뮬레이션. 자막 없이 음성으로만 진행합니다. -->
<template>
  <div v-if="isLive || ready" class="shell">
    <header class="shd">
      <MascotMark :size="34" glass /><span class="sep" />
      <b :title="title">{{ title }}</b><span class="sep" /><span class="rn">{{ label }}</span>
      <!-- 흐른 시간 / 30:00 (상단 바 가운데). 30분을 넘기면 빨갛게 -->
      <div class="tmr c" :class="{ over: left < 0 }"><b>{{ fmtDur(1800 - left) }}</b><i>/ 30:00</i></div>
      <div class="shr">
        <span class="qno">질문 <b>{{ qCount }}</b></span>
        <span v-if="!isLive || (answering && micOn)" class="rec">녹음 중</span>
      </div>
    </header>

    <!-- 갤러리 보기(줌의 '갤러리'처럼): 위원 모두 같은 크기의 정사각형 칸 화면 폭 · 높이에 맞춰 줄 수와 크기를 정함(스크롤 없음, 최대 300px, 5명 넘으면 한 줄 3 · 4명).
         말하는 위원은 크게 키우지 않고 테두리 · '질문 중' 표시로만 구분. 말하지 않는 위원은 부드러운 보통 표정 -->
    <div class="simb2 vc" :class="{ ans: answering }">
      <div ref="galEl" class="vc-gal">
        <div class="vc-grid" :class="{ sm: tileW < 150, xs: tileW < 100 }" :style="{ '--w': tileW + 'px', '--h': layout.h + 'px', gap: layout.gap + 'px' }">
          <!-- 줄마다 따로: 3 · 4명 줄로 고르게 (예: 10명 → 3 · 4 · 3) -->
          <div v-for="(row, ri) in layout.rows" :key="ri" class="vc-row" :style="{ gap: layout.gap + 'px' }">
          <!-- 칸 안 아래쪽 이름표: '위원 (직책)' / 세부분야 모두 (두 줄까지, 항목 중간에서 끊지 않고 항목째 줄바꿈, 넘치면 마우스를 올려 전체) -->
          <div v-for="{ j, i } in row" :key="j.id || i" class="vc-seat">
          <div class="vc-tile" :class="{ talk: speaker === i, intr: speaker === i && cur.t === 'intr' }">
            <div class="vc-tph" v-html="tileFace(j, i)" />
            <span v-if="speaker === i" class="vc-chip" :class="{ o: cur.t === 'intr' }"><span class="wv2 live" :class="{ o: cur.t === 'intr' }"><i v-for="(h, k) in WAVE.slice(0, 6)" :key="k" :style="{ height: h * 0.5 + 'px' }" /></span>{{ cur.t === 'intr' ? '끼어들기' : cur.tail ? '꼬리질문' : '질문 중' }}</span>
            <span v-else-if="cur.done && askerIndex(seatList, cur.done) === i" class="vc-chip g"><Icon n="check" :s="11" :w="2.8" />확인함</span>
            <div class="vc-name"><b>{{ withRank(`${j.key} 위원`, j) }}</b><small :title="subList(j).join(', ')"><template v-for="(x, xi) in subList(j)" :key="xi"><span>{{ x }}{{ xi < subList(j).length - 1 ? ' ·' : '' }}</span>{{ ' ' }}</template></small></div>
          </div>
          </div>
          </div>
        </div>
      </div>
      <div v-if="left < 0" class="ovw"><div class="ovb"><Icon n="clock" :s="16" />30분이 지났습니다. 지금 질문까지만 진행합니다.</div></div>
      <!-- 아래 조작 줄: 마이크 · 상태 · (백엔드 연결) 자막 · 회차 취소 · 일시정지.
           답변 중 마이크를 누르면 답변을 끝내고 다음으로 (가만히 두면 말이 끝날 때 자동으로 넘어감). 글 답변 · 종료는 두지 않음 -->
      <div class="vc-bar">
        <!-- 백엔드 연결 모드: 자막 · 알림 · 오류. 유튜브 자막처럼 조작 줄 바로 위에 반투명으로 겹쳐 띄움 (뒤 위원이 비쳐 보이게) -->
        <div v-if="isLive && (st.notice || (st.error && !st.error.fatal) || (st.question && (!st.question.audio || showText)))" class="vc-live">
          <span v-if="st.notice" class="vc-note">{{ NOTICE[st.notice.code] || st.notice.code }}</span>
          <span v-if="st.error && !st.error.fatal" class="vc-note bad" role="alert">{{ st.error.message }}</span>
          <span v-if="st.question && (!st.question.audio || showText)" class="vc-sub" data-testid="question-text">{{ st.question.text }}</span>
        </div>
        <div class="vc-me" :class="{ on: answering }">
          <button type="button" class="vc-mic" :disabled="!answering" :aria-label="answering ? '답변 끝내기' : '마이크'" :title="answering ? '눌러서 답변 끝내기' : ''" @click="finish"><Icon n="mic" :s="20" /></button>
          <span class="lv2"><i v-for="(h, k) in bars.slice(0, 10)" :key="k" :style="{ height: Math.max(4, h * 0.6) + 'px' }" /></span>
          <span class="vc-st" role="status"><template v-if="answering"><span class="vc-now"><em />{{ cur.cont ? '이어서 답변' : '답변 중' }} {{ fmtDur(Math.floor(answerSec)) }}</span><small>마이크를 누르면 답변 종료</small></template><template v-else>{{ isLive ? phaseText : '질문을 듣는 중' }}</template></span>
        </div>
        <div class="vc-acts">
          <button v-if="isLive && st.question?.audio" type="button" class="vc-btn" @click="showText = !showText">{{ showText ? '자막 숨기기' : '자막 보기' }}</button>
          <button v-if="isLive" class="vc-btn" :disabled="cancelling" title="이 회차를 기록 없이 지웁니다" @click="askCancel = true">회차 취소</button>
          <button type="button" class="vc-pz" aria-label="일시정지" title="일시정지" :disabled="isLive && !canControl" @click="pause('pause')"><Icon n="pause" :s="18" /></button>
        </div>
      </div>
    </div>

    <Confirm v-if="modal === 'leave'" title="질의응답을 나갈까요?" icon="out" ok="계속 진행" cancel="나가기" :dismissable="false" @ok="stay" @cancel="leaveNow">
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ qCount }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div></div>
      <p class="note2">{{ isLive ? '나가면 자동으로 일시정지되어 메인에서 이어서 할 수 있습니다.' : '나가도 멈춘 곳이 저장되어 메인에서 이어서 할 수 있습니다.' }}</p>
    </Confirm>
    <Confirm v-if="canRetryBeforeQuestion(st)" title="회차에 연결하지 못했습니다." ok="다시 연결" cancel="나가기" :dismissable="false" @ok="resume" @cancel="leave"><p>같은 회차에서 다시 연결할 수 있습니다.</p></Confirm>
    <Confirm v-else-if="st?.question && ['closed', 'error'].includes(st.phase) && ['1006', 'TICKET_RETRY', 'RESUME_FAILED', 'STREAM_FAILED'].includes(st.error?.code)" title="회차 연결이 끊겼습니다." ok="다시 연결" cancel="나가기" :dismissable="false" @ok="resume" @cancel="leave"><p>같은 회차의 마지막 저장 지점에서 다시 연결을 시도합니다.</p></Confirm>
    <Confirm v-else-if="st?.phase === 'error' || st?.phase === 'closed'" title="질의응답을 이어 갈 수 없습니다." ok="내 제안으로" :dismissable="false" @ok="leave"><p role="alert">{{ st.error?.message || '연결이 끊겼습니다.' }}</p></Confirm>
    <!-- 일시정지: 나가기 · 회차 종료(지금까지 답한 내용으로 보고서) · 이어서 진행 -->
    <Confirm v-if="modal === 'pause' || st?.phase === 'paused'" title="일시정지했습니다." icon="pause" ok="이어서 진행" cancel="나가기" alt="회차 종료" :width="480" :dismissable="false" @ok="resume" @cancel="leave" @alt="endFromPause">
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ qCount }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div></div>
      <p class="note2">멈춘 동안에는 시간이 흐르지 않습니다.<br>나가도 메인에서 이어서 할 수 있고,<br>회차를 종료하면 지금까지 답한 내용으로 보고서를 만듭니다.</p>
    </Confirm>
    <!-- 회차 취소 경고: 기록이 남지 않고 되돌릴 수 없음 -->
    <Confirm v-if="askCancel" title="이번 회차를 취소할까요?" icon="x" tone="red" danger ok="회차 취소" cancel="계속 진행" @ok="confirmCancel" @cancel="askCancel = false">
      <p class="note2">취소하면 이번 회차는 기록되지 않고 사라집니다.<br>답변 · 점수 · 보고서가 남지 않으며 되돌릴 수 없습니다.</p>
    </Confirm>
    <Confirm v-if="modal === 'mic'" title="마이크 연결이 끊겼습니다." icon="micoff" tone="red" ok="마이크 다시 확인" cancel="나가기" :dismissable="false" @ok="recheckMic" @cancel="leave">
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ qCount }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div></div>
      <p class="note2">자동으로 일시정지했습니다.<br>마이크를 다시 연결한 뒤 이어서 진행해 주세요.</p>
    </Confirm>
    <Confirm v-if="modal === 'micStart'" title="마이크를 쓸 수 없습니다." icon="micoff" tone="red" ok="다시 확인" cancel="나가기" :dismissable="false" @ok="recheckMic" @cancel="leave">
      <p class="note2">마이크가 연결되어 있어야 질의응답을 시작할 수 있습니다.<br>브라우저의 마이크 권한을 허용하고 다시 확인해 주세요.</p>
    </Confirm>
    <Confirm v-if="modal === 'net'" title="인터넷 연결이 끊겼습니다." icon="wifi" tone="red" cancel="나가기" :dismissable="false" @cancel="leave">
      <div class="rcn"><i class="spin" />다시 연결하고 있습니다.</div>
      <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ qCount }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div></div>
      <p class="note2">연결되면 멈춘 곳부터 이어서 진행합니다.<br>끊긴 동안에는 시간이 흐르지 않습니다.</p>
    </Confirm>
    <Confirm v-if="st?.phase === 'blocked' && conflict" :title="conflict.reason === 'OTHER_SESSION_PAUSED' ? '일시정지한 회차가 있습니다.' : conflict.reason === 'OTHER_SESSION_IN_USE' ? '다른 회차가 사용 중입니다.' : '다른 탭에서 진행 중입니다.'"
      :ok="conflict.reason === 'OTHER_SESSION_PAUSED' ? '일시정지한 회차로 이동' : '내 제안으로'"
      :cancel="conflict.reason === 'OTHER_SESSION_PAUSED' ? '내 제안으로' : ''" :dismissable="false"
      @ok="conflict.reason === 'OTHER_SESSION_PAUSED' ? openPausedRound() : leave()" @cancel="leave">
      <p v-if="conflict.reason === 'OTHER_SESSION_PAUSED'">「{{ conflict.projectTitle }}」의 일시정지한 회차를 이어서 종료하거나 취소한 뒤 새 회차를 시작하세요.</p>
      <p v-else-if="conflict.reason === 'OTHER_SESSION_IN_USE'">「{{ conflict.projectTitle }}」에서 진행 또는 재개 중인 회차를 먼저 일시정지하거나 취소하세요.</p>
      <p v-else>「{{ conflict.projectTitle }}」의 이 회차가 이미 열려 있습니다. 진행 중인 탭에서 계속하세요.</p>
    </Confirm>
    <Confirm v-if="modal === 'end' || st?.phase === 'ended'" title="질의응답이 끝났습니다." icon="check" tone="ok" ok="다음" :width="460" :dismissable="false" @ok="toReport">
      <div class="kv">
        <div><span>질문</span><b>{{ counts.q }}개</b></div><div><span>꼬리질문</span><b>{{ counts.tail }}개</b></div>
        <div><span>끼어들기</span><b>{{ counts.intr }}회</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - left) }}</b></div>
      </div>
      <p v-if="noAnswer" class="note2">{{ emptyTimeout ? '30분이 지나 질의응답을 마쳤습니다.' : '' }}답변이 없어 보고서를 만들지 못했습니다.</p>
      <p v-else-if="isLive" class="note2">{{ END_TEXT[st.ended?.reason] }}</p>
      <p v-else class="note2">{{ endCount }}초 뒤 보고서 생성으로 넘어갑니다.</p>
    </Confirm>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, unref } from 'vue'
import { useRoute } from 'vue-router'
import { useMockSimulation } from '../lib/useMockSimulation'
import { useLiveSimulation } from '../lib/useLiveSimulation'
import { canRetryBeforeQuestion } from '../lib/liveProtocol'
import { fmtDur } from '../lib/store'
import { faceSvg, askerIndex, withRank } from '../lib/panel'
import MascotMark from '../components/MascotMark.vue'
import Confirm from '../components/Confirm.vue'
import Icon from '../components/Icon.vue'

const isLive = Boolean(useRoute().params.sessionId)
const { conflict, openPausedRound, ready, p, seats, label, left, qCount, answering, speaker, cur, answerSec, bars, modal,
  pause, resume, leave, recheckMic, counts, endCount, toReport, st, micOn, phaseText,
  canControl, showText, cancelRound, cancelling, emptyTimeout, noAnswer, finish, endFromPause, NOTICE, END_TEXT, stay, leaveNow,
} = isLive ? useLiveSimulation() : useMockSimulation()
const askCancel = ref(false)
function confirmCancel() { askCancel.value = false; cancelRound() }
const WAVE = [8, 16, 26, 14, 30, 20, 10, 24, 12, 6]
// 개발 서버에서만 쓰는 화면 실험용 주소 (배포 빌드에는 없음)
//   ?judges=10 위원 수 늘리기(있는 위원을 반복) · ?subs=1 첫 위원 세부분야를 아주 많이 · ?name=긴이름 상단 바 제안 이름 바꾸기
const devQ = import.meta.env.DEV ? useRoute().query : {}
const LONG_SUBS = ['필요성·목적', '사업 범위', '추진 전략', '기대 효과', '성과 관리', '예산 계획', '위험 관리', '클라우드 네이티브 아키텍처 전환']
const seatList = computed(() => {
  let list = unref(seats) || []
  const want = Math.min(10, +devQ.judges || 0)
  if (want && list.length) list = Array.from({ length: want }, (_, k) => ({ ...list[k % list.length], id: `dev${k}` }))
  if (devQ.subs && list.length) list = [{ ...list[0], subs: LONG_SUBS, sub: '' }, ...list.slice(1)]
  return list
})
const title = computed(() => devQ.name || p.value?.name || '질의응답')
// 갤러리 줄 나누기: 화면에 맞춰 칸이 가장 커지는 줄 수로. 칸은 정사각형, 최대 300px (폰 180px)
const galEl = ref(null)
const gal = ref({ w: 1000, h: 500 })
const GAP = 18, MAXW = 300, CAP = 0 // CAP: 칸 밖 글 높이 (세부분야는 칸 안 이름표로 옮겨 0)
// 세부분야를 하나씩 나눠, 줄이 넘어갈 때 항목 중간이 아니라 항목째 다음 줄로
const subList = (j) => (j.subs?.length ? j.subs : (j.sub ? j.sub.split(/\s*,\s*/) : ['분야 전체']))
const layout = computed(() => {
  const list = seatList.value
  const n = list.length || 1
  const phone = window.matchMedia('(max-width: 719px)').matches
  const gap = phone ? 8 : GAP, max = phone ? 240 : MAXW
  // 줄 수 r을 정하면 위원을 줄마다 고르게 나눔(한 줄 인원 차이는 1명까지). 한 줄 최대 인원 c로 칸 크기를 정함
  //   남은 폭 · 높이 안에서 칸이 가장 커지는 줄 수로 (같으면 줄이 적은 쪽). 위아래 여백이 남지 않게. 스크롤 없음
  const size = (r) => { const c = Math.ceil(n / r); return Math.min(max, (gal.value.w - (c - 1) * gap) / c, (gal.value.h - (r - 1) * gap - r * CAP) / r) }
  // TALL: 폰에서 칸을 세로로 최대 1.35배까지 늘려 남은 높이를 채움 → 칸 넓이(가로×세로)가 가장 큰 줄 수로
  const TALL = phone
  const rowH = (r) => (gal.value.h - (r - 1) * gap) / r
  const tallH = (r) => Math.max(size(r), Math.min(size(r) * 1.35, rowH(r)))
  const area = (r) => (TALL ? size(r) * tallH(r) : size(r) ** 2)
  let r = 1
  for (let k = 2; k <= n; k++) if (area(k) > area(r) * 1.005) r = k
  // 인원이 많은 줄은 가운데로 (3 · 4 · 3)
  const base = Math.floor(n / r), extra = n % r
  const mid = (r - 1) / 2
  const order = [...Array(r).keys()].sort((a, b) => Math.abs(a - mid) - Math.abs(b - mid) || a - b)
  const counts = Array(r).fill(base)
  order.slice(0, extra).forEach((k) => counts[k]++)
  const rows = []
  let at = 0
  for (const c of counts) { rows.push(list.slice(at, at + c).map((j, x) => ({ j, i: at + x }))); at += c }
  const w = Math.floor(Math.max(48, size(r)))
  // 폰: 남은 높이만큼 세로로 늘림(최대 1.35배). 그 밖(태블릿 · PC)은 정사각형
  const h = TALL ? Math.floor(tallH(r)) : w
  return { rows, gap, w, h }
})
const tileW = computed(() => layout.value.w)
let ro = null
onMounted(() => { ro = new ResizeObserver(([e]) => { gal.value = { w: e.contentRect.width, h: e.contentRect.height } }); if (galEl.value) ro.observe(galEl.value) })
onBeforeUnmount(() => ro?.disconnect())
// 말하는 위원만 우호도 표정, 나머지는 보통 표정 (공격적인 얼굴이 계속 보이면 부담스럽다는 의견)
const tileFace = (j, i) => faceSvg(speaker.value === i ? j : { ...j, affinityCode: 'NEUTRAL', stance: '중립' })
</script>

<style scoped>
/* 흐른 시간: 상단 가운데 */
.shd { position: relative }
.tmr.c { position: absolute; left: 50%; transform: translateX(-50%) }
/* 제안 이름이 길면 가운데 시간과 겹치지 않게 말줄임 (전체는 마우스를 올려서) */
.shd > b { min-width: 0; max-width: calc(50% - 250px); overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
.shd .rn, .shd .tmr, .shd .qno, .shd .rec { white-space: nowrap; flex: none }
/* ───── 갤러리 보기 */
.vc { display: flex; flex-direction: column; gap: 14px; padding: 28px 40px 20px; min-height: 0; position: relative }
.vc-gal { position: relative; z-index: 1; flex: 1; min-height: 0; display: flex; align-items: center; justify-content: center }
.vc-grid { display: flex; flex-direction: column; align-items: center; gap: 18px }
.vc-row { display: flex; justify-content: center }
.vc-seat { width: var(--w); display: flex; flex-direction: column }
.vc-tile { position: relative; width: var(--w); height: var(--h, var(--w)); border-radius: 16px; overflow: hidden; background: var(--soft); border: 2px solid transparent; box-shadow: 0 14px 32px -22px rgba(30, 15, 90, .45); transition: border-color .3s, box-shadow .3s }
.vc-tile.talk { border-color: var(--pri); box-shadow: 0 0 0 4px color-mix(in srgb, var(--pri) 18%, transparent), 0 14px 32px -18px rgba(91, 46, 230, .5) }
.vc-tile.intr { border-color: #e8590c; box-shadow: 0 0 0 4px rgba(232, 89, 12, .16), 0 14px 32px -18px rgba(232, 89, 12, .45) }
.vc-tph { position: absolute; inset: 0 }
.vc-tph :deep(img) { object-position: center 30% }
.vc-tph :deep(svg) { width: 100%; height: 100% }
.vc-chip { position: absolute; top: 8px; left: 8px; display: inline-flex; align-items: center; gap: 5px; height: 22px; padding: 0 8px; border-radius: 11px; background: rgba(255, 255, 255, .94); color: var(--chipT); font-size: 11px; font-weight: 800 } /* 얼굴(이마)을 가리지 않게 작게 */
.vc-chip .wv2 { height: 11px; gap: 2px } .vc-chip .wv2 i { width: 2px }
.vc-grid.sm .vc-chip { top: 5px; left: 5px; height: 18px; gap: 3px; padding: 0 6px; border-radius: 9px; font-size: 10px }
.vc-grid.sm .vc-chip .wv2 { height: 9px }
.vc-grid.xs .vc-chip { font-size: 0; gap: 0; padding: 0 5px } /* 아주 작은 칸: 음파 · 아이콘만 */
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
.vc-grid.sm .vc-name { padding: 10px 6px 5px } .vc-grid.sm .vc-name b, .vc-grid.sm .vc-name small { font-size: 10.5px }
.vc-grid.sm .vc-name small { -webkit-line-clamp: 1; line-clamp: 1 } /* 작은 칸: 세부분야는 한 줄 (많아도 이름표가 얼굴까지 안 올라가게. 전체는 마우스를 올려서) */
.vc-grid.xs .vc-name small { display: none }
.vc-grid.xs .vc-name b { white-space: normal; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; line-height: 1.3; word-break: keep-all } /* 아주 작은 칸: '운영 위원 / (실무진)' 두 줄로 다 보이게 */
.vc-name small span { display: inline-block; white-space: nowrap; max-width: 100%; overflow: hidden; text-overflow: ellipsis; vertical-align: top } /* 항목째 줄바꿈 */
/* 백엔드 연결 모드: 자막 · 알림 */
.vc-live { position: absolute; left: 50%; bottom: calc(100% + 12px); transform: translateX(-50%); width: max-content; max-width: min(760px, calc(100vw - 24px)); display: flex; flex-direction: column; align-items: center; gap: 6px; pointer-events: none }
.vc-sub { padding: 8px 14px; border-radius: 10px; background: rgba(8, 6, 20, .5); color: #fff; font-size: 14px; line-height: 1.55; text-align: center; text-shadow: 0 1px 2px rgba(0, 0, 0, .6) }
.vc-note { padding: 6px 12px; border-radius: 14px; background: var(--chip); color: var(--chipT); font-size: 12.5px; font-weight: 700 } .vc-note.bad { background: var(--badBg); color: var(--bad) }
/* 아래 조작 줄: 가운데 알약 모양 */
.vc-bar { position: relative; z-index: 1; flex: none; align-self: center; display: flex; align-items: center; gap: 10px; padding: 8px; border-radius: 30px; background: color-mix(in srgb, var(--card) 88%, transparent); border: 1px solid var(--line); box-shadow: 0 14px 34px -20px rgba(30, 15, 90, .45); backdrop-filter: blur(10px) }
.vc-me { display: flex; align-items: center; gap: 12px; padding-right: 8px }
.vc-mic { flex: none; width: 44px; height: 44px; padding: 0; border: 0; border-radius: 50%; display: flex; align-items: center; justify-content: center; background: var(--seg); color: var(--ink3); transition: background .3s, color .3s, transform .15s }
.vc-mic:disabled { cursor: default }
.vc-me.on .vc-mic { cursor: pointer } .vc-me.on .vc-mic:hover { transform: scale(1.06) } .vc-me.on .vc-mic:active { transform: scale(.95) }
.vc-me.on .vc-mic { background: linear-gradient(160deg, #22b573, #128a55); color: #fff; box-shadow: 0 0 0 5px rgba(22, 146, 79, .14) }
.vc-me .lv2 { height: 26px; gap: 3px } .vc-me .lv2 i { width: 3px; background: var(--line2) } .vc-me.on .lv2 i { background: #22b573 }
.vc-st { min-width: 128px; display: flex; flex-direction: column; align-items: flex-start; gap: 1px; font-size: 13.5px; font-weight: 700; color: var(--ink2); font-variant-numeric: tabular-nums; white-space: nowrap }
.vc-me.on .vc-st { color: var(--ok) }
.vc-now { display: flex; align-items: center; gap: 6px }
.vc-st small { font-size: 11px; font-weight: 600; color: var(--ink3) }
.vc-acts { display: flex; align-items: center; gap: 10px }
.vc-st em { width: 8px; height: 8px; border-radius: 50%; background: #22b573; animation: vc-rec 1.2s ease-in-out infinite }
@keyframes vc-rec { 50% { opacity: .3 } }
.vc-btn { height: 36px; padding: 0 14px; border: 1px solid var(--line2); border-radius: 18px; background: var(--card); font: inherit; font-size: 13px; font-weight: 700; color: var(--ink2); cursor: pointer; white-space: nowrap }
.vc-btn.pri { background: var(--pri); border-color: var(--pri); color: #fff } .vc-btn:disabled { opacity: .5; cursor: default }
.vc-pz { width: 44px; height: 44px; border-radius: 50%; border: 0; background: #ef4f5f; color: #fff; display: flex; align-items: center; justify-content: center; cursor: pointer }
.vc-pz:hover:not(:disabled) { background: #d93a4b } .vc-pz:disabled { opacity: .5; cursor: default }

/* 태블릿: 가운데 시간이 제안 이름 · 회차와 겹쳐서 오른쪽으로 */
@media screen and (min-width: 720px) and (max-width: 1023px) {
  .shd > b { flex: 0 1 auto; max-width: none }
  .tmr.c { position: static; transform: none; margin-left: auto }
  .shr { margin-left: 12px }
}
@media screen and (max-width: 719px) {
  .shd { height: auto; min-height: 54px; padding: 8px 12px; gap: 4px 8px; flex-wrap: wrap }
  /* 제안 이름이 길면 로고 옆 한 줄을 다 쓰고, 회차 · 시간 · 질문 수는 다음 줄 */
  .shd > b { flex: 1 1 auto; min-width: 0; max-width: calc(100% - 44px); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 14px }
  .shr { margin-left: auto; gap: 8px }
  .shd .sep { display: none }
  .shd .rn { font-size: 12px; padding: 2px 8px; border-radius: 999px; background: rgba(255, 255, 255, .16); white-space: nowrap }
  .shd .qno { font-size: 12.5px }
  .tmr.c { position: static; transform: none; padding: 4px 9px }
  .tmr b { font-size: 15px } .tmr i { font-size: 11px }
  .vc { min-height: 0; overflow-y: auto; padding: 12px 12px max(12px, env(safe-area-inset-bottom)); gap: 10px }
  /* 위원 칸은 남은 높이 가운데 (넘치면 위부터 스크롤) */
  .vc-gal { min-height: 0; overflow-y: auto; align-items: stretch }
  .vc-grid { gap: 8px; margin: auto }
  .vc-name { padding: 12px 7px 6px }
  .vc-name b, .vc-name small { font-size: 11px }
  /* 조작 줄: 가운데 정렬 카드 (1줄 마이크 · 음량 · 상태, 2줄 버튼) */
  .vc-bar { align-self: center; width: min(100%, 380px); flex-wrap: wrap; justify-content: center; gap: 8px; padding: 10px; border-radius: 20px }
  .vc-me { flex: 1 0 100%; justify-content: center; gap: 10px; padding-right: 0 }
  .vc-mic, .vc-pz { width: 40px; height: 40px }
  .vc-st { min-width: 0; font-size: 13px; white-space: normal }
  .vc-acts { flex-wrap: wrap; justify-content: center; gap: 8px }
  .vc-btn { height: 34px; padding: 0 12px; font-size: 12.5px }
  .vc-sub { font-size: 13px; padding: 7px 12px }
}
/* 아주 작은 폰(SE 1세대 · 폴드 접은 화면): 회차 · 시간 · 질문 수 · 녹음을 한 줄에 (총 시간 '/ 30:00'은 뺌) */
@media screen and (max-width: 379px) {
  .tmr i { display: none }
  .shd .rec { padding: 3px 8px; font-size: 11px }
  .shr { gap: 6px }
}
</style>
