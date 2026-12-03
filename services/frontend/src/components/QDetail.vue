<!-- 질문 하나의 흐름: 질문 → 답변 → (꼬리질문 · 끼어들기, 실제 순서) → 피드백 · 모범 답안 → (판단 근거는 눌러서 열기) → 이 질문 평가 -->
<template>
  <div class="sts">
    <!-- 큰 질문 안에서 실제 순서대로: (질문) → 내 답변 → 꼬리질문 → 내 답변 → 끼어들기 → 내 답변 … → 피드백 → 모범 답안.
         목록 줄에서 펼치면 큰 질문 글이 줄에 이미 다 보이므로(hide-main) 첫 '질문' 단계는 빼고 '내 답변'부터 -->
    <template v-for="(t, ti) in flow" :key="ti">
      <template v-if="!(hideMain && t.kind === 'main')">
        <div v-if="t.kind === 'main'" class="st q"><span class="stn">{{ num(ti, 0) }}</span><div class="stb"><div class="sth"><b>질문</b></div><p>{{ t.text }}</p></div></div>
        <!-- 끼어들기: 주황 (제목 · 사유 · 질문 글) -->
        <div v-else-if="t.kind === 'intr'" class="st ir"><span class="stn">{{ num(ti, 0) }}</span><div class="stb">
          <div class="sth"><b>끼어들기<template v-if="t.judge"> · {{ jname(t.judge) }}</template></b></div>
          <div v-if="t.why" class="why"><b>끼어든 사유</b>{{ t.why }}</div><p>{{ t.text }}</p></div></div>
        <div v-else class="st r tl"><span class="stn">{{ num(ti, 0) }}</span><div class="stb"><div class="sth"><b>꼬리질문</b></div><p>{{ t.text }}</p></div></div>
      </template>
      <div class="st a"><span class="stn">{{ num(ti, 1) }}</span><div class="stb"><div class="sth"><b>내 답변</b><PlayChip v-if="!LIVE || t.turnId" :sec="LIVE ? (t.sec || 0) : t.kind === 'main' ? 24 : 9" :session-id="LIVE ? sno : ''" :turn-id="LIVE ? t.turnId : ''" /></div><p>{{ t.answer }}</p></div></div>
    </template>
    <!-- 피드백 · 모범 답안: 같은 크기 · 굵기의 단계 두 개 -->
    <div v-if="q.fb" class="st f"><span class="stn">{{ tailNo }}</span><div class="stb"><div class="sth"><b>피드백</b></div><p>{{ q.fb }}</p></div></div>
    <div v-if="q.better" class="st f hl"><span class="stn">{{ tailNo + (q.fb ? 1 : 0) }}</span><div class="stb"><div class="sth"><b>모범 답안</b></div><p>{{ q.better }}</p></div></div>
    <!-- 지표별 점수: 판단 근거처럼 눌러서 열고 닫음. 지표 이름을 누르면 1~10점 채점 기준 -->
    <div class="qd-ref">
      <button type="button" class="qd-rt" :class="{ on: mxOpen }" @click="mxOpen = !mxOpen"><Icon n="chart" :s="14" />지표별 점수<Icon n="down" :s="14" class="qd-ra" /></button>
      <div v-if="mxOpen" class="qd-mx">
        <div v-for="(name, m) in METRICS" :key="m" class="qd-m" :class="{ lo: q.scores[m] != null && q.scores[m] < LOW, na: q.scores[m] == null }">
          <button type="button" class="qd-mn" :title="`${name} 채점 기준 보기`" @click="emit('rubric', { m, v: q.scores[m] })">{{ name }}</button>
          <b class="qd-mv">{{ qs(q.scores[m]) }}</b>
          <p class="qd-mr">{{ reason(m) }}</p>
        </div>
      </div>
    </div>
    <!-- 판단 근거: 필요할 때만 열어 봄 -->
    <div v-if="q.refs?.length" class="qd-ref">
      <button type="button" class="qd-rt" :class="{ on: refOpen }" @click="refOpen = !refOpen"><Icon n="file" :s="14" />판단 근거 {{ q.refs.length }}개<Icon n="down" :s="14" class="qd-ra" /></button>
      <div v-if="refOpen" class="qd-rb">
        <div v-for="(r, ri) in q.refs" :key="r.label || (r.file + r.page) || ri" class="refc">
          <!-- 실서버 근거: 문서 · 쪽(있을 때) · 절 + 한 줄 요약(표면 표 제목). 원문(표 포함)은 '원문 보기'에서 -->
          <template v-if="r.live">
            <div class="rfh"><Icon n="file" :s="15" /><b>{{ r.file }}</b><span>{{ [r.page != null ? `${r.page}쪽` : '', r.section].filter(Boolean).join(' · ') }}</span><span v-if="r.quote || (r.fileId && r.elementId)" class="lk" @click="emit('source', r)">원문 보기<Icon n="ext" :s="13" /></span></div>
            <p v-if="r.hint" class="rf-hint" :title="r.hint">{{ r.hint }}</p>
          </template>
          <template v-else-if="r.file">
            <div class="rfh"><Icon n="file" :s="15" /><b>{{ r.file }}</b><span>{{ r.page }}쪽 · {{ r.where }}</span><span v-if="r.source" class="lk" @click="emit('source', r)">원문 보기<Icon n="ext" :s="13" /></span></div>
            <p>"{{ r.quote }}"</p>
          </template>
          <template v-else>
            <div class="rfh"><Icon n="file" :s="15" /><b>{{ r.label }}</b></div>
            <p v-if="r.hint">{{ r.hint }}</p>
          </template>
        </div>
      </div>
    </div>
    <!-- 질문 평가: 좋아요 · 별로예요만 (2026-11-20 세부 이유 없앰). 평가는 저장만 하고, 다음 회차 반영은 질문 생성 서버에서 -->
    <div v-if="p" class="qd-rate">
      <div class="qd-rr">
        <b>이 질문 어땠나요?</b>
        <button type="button" class="qd-rv up" :class="{ on: rate?.v === 'up', lift: anim === 'up' }" aria-label="좋아요" @click="onRate('up')"><Icon n="thumbup" :s="16" /></button>
        <button type="button" class="qd-rv down" :class="{ on: rate?.v === 'down', droop: anim === 'down' }" aria-label="별로예요" @click="onRate('down')"><Icon n="thumbdown" :s="16" /></button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { seatName } from '../lib/panel'
import { flowOf } from '../lib/sessionReportData'
import { computed, nextTick, ref } from 'vue'
import { LIVE } from '../lib/mode'
import { METRICS, judgeOf } from '../lib/templates'
import { LOW, qs } from '../lib/scoring'
import { RUBRIC } from '../lib/rubric'
import { qRate, rateQuestion, liveRateKey } from '../lib/store'
import PlayChip from './PlayChip.vue'
import Icon from './Icon.vue'
const props = defineProps({ q: Object, tpl: Object, seats: Array, p: Object, sno: [Number, String], hideMain: Boolean })
const emit = defineEmits(['source', 'rubric'])
// 이번 회차에 앉은 심사위원 자리
const judges = computed(() => props.seats || props.tpl?.judges || [])
const jname = (k) => (props.tpl ? judgeOf(props.tpl, k).name : (k || '심사위원'))
const flow = computed(() => flowOf(props.q))
// 단계 번호: 큰 질문 단계를 뺄 때(hide-main)는 하나씩 당김. part 0 = 질문, 1 = 내 답변
const skip = computed(() => (props.hideMain && flow.value[0]?.kind === 'main' ? 1 : 0))
const num = (ti, part) => ti * 2 + 1 + part - skip.value
const tailNo = computed(() => flow.value.length * 2 + 1 - skip.value)
const refOpen = ref(false)
const mxOpen = ref(false)
// 실서버는 같은 제목이 회차마다 나올 수 있어 회차 · 질문 ref로 구분
const rateKey = computed(() => (LIVE ? liveRateKey(props.sno, props.q) : props.q.title))
const rate = computed(() => (props.p ? qRate(props.p, rateKey.value) : null))
// 누를 때 반응 (취소할 때는 없음)
//   메신저 리액션처럼 엄지가 크게 튀어 올랐다 제자리로: 좋아요는 위로 젖히며, 별로예요는 아래로 숙이며
const anim = ref('')
let animT = 0
function onRate(v) {
  const turningOn = rate.value?.v !== v
  rateQuestion(props.p, rateKey.value, v, props.sno)
  if (!turningOn || matchMedia('(prefers-reduced-motion: reduce)').matches) return
  anim.value = ''
  nextTick(() => { anim.value = v; clearTimeout(animT); animT = setTimeout(() => { anim.value = '' }, 700) })
}
// 지표별 판단 근거: AI가 준 근거(q.reasons[m])가 있으면 그것, 없으면(목업) 받은 점수의 기준 문장. 정확성 해당 없음은 그 이유
function reason(m) {
  const v = props.q.scores[m]
  if (v == null) return '사실 주장이 없어 채점하지 않았습니다.'
  const idx = Math.max(0, Math.min(9, Math.round(v) - 1))
  return props.q.reasons?.[m] || RUBRIC[m][idx]
}
</script>

<style scoped>
/* 꼬리질문 = 파랑(본 질문 보라와 구분) · 피드백 글 = 초록 */
.st.tl .stb > p { color: #2741a8; font-weight: 600 }
:global([data-theme=dark] .st.tl .stb > p) { color: #9fb2ff }
.st.f .stb > p { color: var(--ok) }
/* 모범 답안: 피드백과 같은 크기 · 굵기, 색만 보라 */
.st.f.hl .stn { border-color: #4a22c9; color: #4a22c9 } .st.f.hl .sth b, .st.f.hl .stb > p { color: #4a22c9 } /* 진한 보라 (보고서 모범 답안과 같은 색) */
:global([data-theme=dark] .st.f.hl .stn), :global([data-theme=dark] .st.f.hl .sth b), :global([data-theme=dark] .st.f.hl .stb > p) { color: #c3b2ff; border-color: #c3b2ff }
.st.ir .stn { border-color: #d9824a; color: #d9824a } .st.ir .sth b, .st.ir .stb > p { color: #c9733a } .st.ir .stb > p { font-weight: 600 } /* 끼어들기 = 차분한 주황 */
.st.ir .why { background: none; padding: 0; color: var(--ink3) } .st.ir .why b { color: var(--ink3) } /* 끼어든 사유: 상자 없이 회색 글자 */
:global([data-theme=dark] .st.ir .stn), :global([data-theme=dark] .st.ir .sth b), :global([data-theme=dark] .st.ir .stb > p) { color: #f0a774; border-color: #f0a774 }
.qd-ref { margin: 0 0 4px 42px }
.rf-hint { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; line-clamp: 3; overflow: hidden; line-height: 1.6 } /* 근거 요약 2~3줄, 넘치면 … (전체는 원문 보기) */
/* 지표별 점수 (열면 보임): 이름 · 점수 · 근거 한 줄씩, 세로 가운데 맞춤 */
.qd-mx { margin-top: 10px; display: flex; flex-direction: column; gap: 8px }
/* 판단 근거 상자와 같은 연파랑 상자 (다크 모드도 같은 색 규칙) */
.qd-m { display: grid; grid-template-columns: 72px 32px minmax(0, 1fr); align-items: center; gap: 10px; padding: 10px 14px; border: 1px solid #c9d2fb; border-radius: 8px; background: #f1f4ff }
:global([data-theme=dark] .qd-m) { border-color: rgba(111, 140, 255, .35); background: rgba(111, 140, 255, .08) }
.qd-mn { justify-self: start; padding: 0; border: 0; background: none; font: inherit; font-size: 13px; font-weight: 700; line-height: 1.4; color: var(--ink2); cursor: pointer }
.qd-mn:hover { color: var(--pri); text-decoration: underline }
.qd-mv { font-size: 16px; font-weight: 800; line-height: 1.4; color: var(--ink); font-variant-numeric: tabular-nums; text-align: center }
.qd-m.lo .qd-mv { color: var(--bad) }
.qd-m.na .qd-mv { color: var(--ink4) }
.qd-mr { margin: 0; font-size: 13px; line-height: 1.6; color: var(--ink2); word-break: keep-all }
.qd-rt { height: 32px; padding: 0 12px; border: 1px solid var(--line2); border-radius: 8px; background: var(--card); font: inherit; font-size: 13px; font-weight: 600; color: var(--ink2); cursor: pointer; display: inline-flex; align-items: center; gap: 6px }
.qd-rt:hover { border-color: var(--pri); color: var(--pri) }
.qd-ra { transition: transform .2s }
.qd-rt.on .qd-ra { transform: rotate(180deg) }
.qd-rb { margin-top: 10px }
.qd-rate { margin: 14px 0 4px 42px; padding-top: 14px; border-top: 1px dashed var(--line2) }
.qd-rr { display: flex; align-items: center; gap: 8px; flex-wrap: wrap }
.qd-rr > b { font-size: 13px; font-weight: 700; color: var(--ink2); margin-right: 4px }
.qd-rv { width: 36px; height: 32px; padding: 0; justify-content: center; border: 1px solid var(--line2); border-radius: 8px; background: var(--card); font: inherit; font-size: 13px; font-weight: 600; color: var(--ink2); cursor: pointer; display: inline-flex; align-items: center; gap: 6px }
.qd-rv:hover { border-color: var(--ink3) }
.qd-rv.up.on { border-color: var(--ok); background: var(--okBg); color: var(--ok) }
.qd-rv.down.on { border-color: var(--bad); background: var(--badBg); color: var(--bad) }
.qd-rv.lift :deep(svg) { animation: qd-react-up .35s ease-out }
.qd-rv.droop :deep(svg) { animation: qd-react-down .35s ease-out }
@keyframes qd-react-up { 0% { transform: scale(1) } 40% { transform: translateY(-2px) rotate(-10deg) scale(1.18) } 100% { transform: none } }
@keyframes qd-react-down { 0% { transform: scale(1) } 40% { transform: translateY(2px) rotate(10deg) scale(1.18) } 100% { transform: none } }
.qd-rn { display: inline-flex; align-items: center; gap: 4px; margin-left: 4px; font-size: 12.5px; font-weight: 700; color: var(--ink) }
.qd-rs { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px }
.qd-rs button { height: 28px; padding: 0 11px; border: 1px solid var(--line2); border-radius: 14px; background: var(--card); font: inherit; font-size: 12px; font-weight: 700; color: var(--ink2); cursor: pointer } /* 고르기 전후 굵기 같게: 글자 폭이 안 바뀜 */
.qd-rs.down button.on { border-color: var(--bad); background: var(--badBg); color: var(--bad) }
.qd-rs.up button.on { border-color: var(--ok); background: var(--okBg); color: var(--ok) }
</style>
