<!-- 질문 하나의 흐름: 질문 → 답변 → (끼어들기 · 꼬리질문) → 피드백 · 모범 답안 → (판단 근거는 눌러서 열기) → 이 질문 평가 -->
<template>
  <div class="sts">
    <div class="st q"><span class="stn">{{ n(1) }}</span><div class="stb"><div class="sth"><b>질문</b></div><p>{{ q.text }}</p></div></div>
    <div class="st a"><span class="stn">{{ n(2) }}</span><div class="stb"><div class="sth"><b>내 답변</b><PlayChip v-if="!LIVE || q.turnId" :sec="LIVE ? 0 : 24" :session-id="LIVE ? sno : ''" :turn-id="LIVE ? q.turnId : ''" /></div><p>{{ q.answer }}</p></div></div>
    <template v-for="(ir, ii) in intrList" :key="`ir-${ii}`">
      <!-- 끼어들기: 주황 (제목 · 사유 · 질문 글) -->
      <div class="st ir"><span class="stn">{{ n(3) }}</span><div class="stb">
        <div class="sth"><b>끼어들기<template v-if="ir.judge"> · {{ jname(ir.judge) }}</template></b><span v-if="ir.item" class="chip">{{ ir.item }}</span></div>
        <div v-if="ir.why" class="why"><b>끼어든 사유</b>{{ ir.why }}</div><p>{{ ir.text }}</p></div></div>
      <div class="st a"><span class="stn">{{ n(4) }}</span><div class="stb"><div class="sth"><b>내 답변</b><PlayChip v-if="!LIVE || ir.turnId" :sec="LIVE ? 0 : 6" :session-id="LIVE ? sno : ''" :turn-id="LIVE ? ir.turnId : ''" /></div><p>{{ ir.answer }}</p></div></div>
    </template>
    <template v-for="(tl, ti) in tailList" :key="`tl-${ti}`">
      <div class="st r tl"><span class="stn">{{ n(3) }}</span><div class="stb"><div class="sth"><b>꼬리질문</b></div><p>{{ tl.text }}</p></div></div>
      <div class="st a"><span class="stn">{{ n(4) }}</span><div class="stb"><div class="sth"><b>내 답변</b><PlayChip v-if="!LIVE || tl.turnId" :sec="LIVE ? 0 : 9" :session-id="LIVE ? sno : ''" :turn-id="LIVE ? tl.turnId : ''" /></div><p>{{ tl.answer }}</p></div></div>
    </template>
    <div v-if="q.fb || q.better" class="st f"><span class="stn">{{ n(base + 1) }}</span><div class="stb"><div class="sth"><b>피드백</b></div><p>{{ q.fb }}</p>
      <div v-if="q.better" class="better"><b>모범 답안</b><p>{{ q.better }}</p></div></div></div>
    <!-- 지표별 점수: 판단 근거처럼 눌러서 열고 닫음. 지표 이름을 누르면 1~10점 채점 기준 -->
    <div class="qd-ref">
      <button type="button" class="qd-rt" :class="{ on: mxOpen }" @click="mxOpen = !mxOpen"><Icon n="chart" :s="14" />지표별 점수<Icon n="down" :s="14" class="qd-ra" /></button>
      <div v-if="mxOpen" class="qd-mx">
        <div v-for="(name, m) in METRICS" :key="m" class="qd-m" :class="{ lo: q.scores[m] != null && q.scores[m] < LOW, na: q.scores[m] == null }">
          <button type="button" class="qd-mn" :title="`${name} 채점 기준 보기`" @click="emit('rubric', { m, v: q.scores[m] })">{{ name }}</button>
          <b class="qd-mv">{{ q.scores[m] ?? '–' }}</b>
          <p class="qd-mr">{{ reason(m) }}</p>
        </div>
      </div>
    </div>
    <!-- 판단 근거: 필요할 때만 열어 봄 -->
    <div v-if="q.refs?.length" class="qd-ref">
      <button type="button" class="qd-rt" :class="{ on: refOpen }" @click="refOpen = !refOpen"><Icon n="file" :s="14" />판단 근거 {{ q.refs.length }}개<Icon n="down" :s="14" class="qd-ra" /></button>
      <div v-if="refOpen" class="qd-rb">
        <div v-for="(r, ri) in q.refs" :key="r.label || (r.file + r.page) || ri" class="refc">
          <template v-if="r.file">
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
    <div v-if="p && !LIVE" class="qd-rate">
      <div class="qd-rr">
        <b>이 질문 어땠나요?</b>
        <button type="button" class="qd-rv up" :class="{ on: rate?.v === 'up' }" aria-label="좋아요" @click="rateQuestion(p, q.title, 'up', sno)"><Icon n="thumbup" :s="16" /></button>
        <button type="button" class="qd-rv down" :class="{ on: rate?.v === 'down' }" aria-label="별로예요" @click="rateQuestion(p, q.title, 'down', sno)"><Icon n="thumbdown" :s="16" /></button>
      </div>
    </div>
  </div>
</template>

<script setup>
import { seatName } from '../lib/panel'
import { computed, ref } from 'vue'
import { LIVE } from '../lib/mode'
import { METRICS, judgeOf } from '../lib/templates'
import { LOW } from '../lib/scoring'
import { RUBRIC } from '../lib/rubric'
import { qRate, rateQuestion } from '../lib/store'
import PlayChip from './PlayChip.vue'
import Icon from './Icon.vue'
const props = defineProps({ q: Object, tpl: Object, seats: Array, p: Object, sno: [Number, String] })
const emit = defineEmits(['source', 'rubric'])
// 이번 회차에 앉은 심사위원 자리
const judges = computed(() => props.seats || props.tpl?.judges || [])
const jname = (k) => (props.tpl ? judgeOf(props.tpl, k).name : (k || '심사위원'))
const intrList = computed(() => (Array.isArray(props.q.intrs) ? props.q.intrs : (props.q.intr ? [props.q.intr] : [])))
const tailList = computed(() => (Array.isArray(props.q.tails) ? props.q.tails : (props.q.tail ? [props.q.tail] : [])))
const base = computed(() => 2 + (intrList.value.length || tailList.value.length ? 2 : 0))
const n = (x) => x
const refOpen = ref(false)
const mxOpen = ref(false)
const rate = computed(() => (props.p ? qRate(props.p, props.q.title) : null))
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
:global([data-theme=dark]) .st.tl .stb > p { color: #9fb2ff }
.st.f .stb > p { color: var(--ok) }
.st.ir .stn { border-color: #d9824a; color: #d9824a } .st.ir .sth b, .st.ir .stb > p { color: #c9733a } .st.ir .stb > p { font-weight: 600 } /* 끼어들기 = 차분한 주황 */
.st.ir .why { background: none; padding: 0; color: var(--ink3) } .st.ir .why b { color: var(--ink3) } /* 끼어든 사유: 상자 없이 회색 글자 */
:global([data-theme=dark]) .st.ir .stn, :global([data-theme=dark]) .st.ir .sth b, :global([data-theme=dark]) .st.ir .stb > p { color: #f0a774; border-color: #f0a774 }
.qd-ref { margin: 0 0 4px 42px }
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
.qd-rn { display: inline-flex; align-items: center; gap: 4px; margin-left: 4px; font-size: 12.5px; font-weight: 700; color: var(--ink) }
.qd-rs { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px }
.qd-rs button { height: 28px; padding: 0 11px; border: 1px solid var(--line2); border-radius: 14px; background: var(--card); font: inherit; font-size: 12px; font-weight: 700; color: var(--ink2); cursor: pointer } /* 고르기 전후 굵기 같게: 글자 폭이 안 바뀜 */
.qd-rs.down button.on { border-color: var(--bad); background: var(--badBg); color: var(--bad) }
.qd-rs.up button.on { border-color: var(--ok); background: var(--okBg); color: var(--ok) }
</style>
