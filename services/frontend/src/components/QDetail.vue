<!-- 질문 하나의 흐름: 질문 → 답변 → (끼어들기 · 꼬리 질문) → 피드백 · 모범 답안 → (판단 근거는 눌러서 열기) → 이 질문 평가 -->
<template>
  <div class="sts">
    <div class="st q"><span class="stn">{{ n(1) }}</span><div class="stb"><div class="sth"><b>질문 · {{ jname(q.judge) }}</b></div><p>{{ q.text }}</p></div></div>
    <div class="st a"><span class="stn">{{ n(2) }}</span><div class="stb"><div class="sth"><b>내 답변</b><PlayChip :sec="24" /></div><p>{{ q.answer }}</p></div></div>
    <template v-if="q.intr">
      <div class="st q"><span class="stn">{{ n(3) }}</span><div class="stb">
        <div class="sth"><b>끼어들기 · {{ jname(q.intr.judge) }}</b><span class="chip">{{ q.intr.item }}</span></div>
        <div class="why"><b>끼어든 사유</b>{{ q.intr.why }}</div><p>{{ q.intr.text }}</p></div></div>
      <div class="st a"><span class="stn">{{ n(4) }}</span><div class="stb"><div class="sth"><b>내 답변</b><PlayChip :sec="6" /></div><p>{{ q.intr.answer }}</p></div></div>
    </template>
    <template v-if="q.tail">
      <div class="st q"><span class="stn">{{ n(3) }}</span><div class="stb"><div class="sth"><b>꼬리 질문 · {{ jname(q.judge) }}</b></div><p>{{ q.tail.text }}</p></div></div>
      <div class="st a"><span class="stn">{{ n(4) }}</span><div class="stb"><div class="sth"><b>내 답변</b><PlayChip :sec="9" /></div><p>{{ q.tail.answer }}</p></div></div>
    </template>
    <div class="st f"><span class="stn">{{ n(base + 1) }}</span><div class="stb"><div class="sth"><b>피드백</b></div><p>{{ q.fb }}</p>
      <div v-if="q.better" class="better"><b>모범 답안</b><p>{{ q.better }}</p></div></div></div>
    <!-- 판단 근거: 필요할 때만 열어 봄 -->
    <div v-if="q.refs" class="qd-ref">
      <button type="button" class="qd-rt" :class="{ on: refOpen }" @click="refOpen = !refOpen"><Icon n="file" :s="14" />판단 근거 {{ q.refs.length }}개<Icon n="down" :s="14" class="qd-ra" /></button>
      <div v-if="refOpen" class="qd-rb">
        <div v-for="r in q.refs" :key="r.file + r.page" class="refc">
          <div class="rfh"><Icon n="file" :s="15" /><b>{{ r.file }}</b><span>{{ r.page }}쪽 · {{ r.where }}</span><span class="lk" @click="emit('source', r)">원문 보기<Icon n="ext" :s="13" /></span></div>
          <p>"{{ r.quote }}"</p>
        </div>
      </div>
    </div>
    <!-- 질문 평가: 좋아요 · 별로예요만 (2026-11-20 세부 이유 없앰). 평가는 저장만 하고, 다음 회차 반영은 질문 생성 서버에서 -->
    <div v-if="p" class="qd-rate">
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
import { METRICS, judgeOf } from '../lib/templates'
import { LOW } from '../lib/scoring'
import { qRate, rateQuestion } from '../lib/store'
import PlayChip from './PlayChip.vue'
import Icon from './Icon.vue'
const props = defineProps({ q: Object, tpl: Object, seats: Array, p: Object, sno: Number })
const emit = defineEmits(['source'])
// 이번 회차에 앉은 심사위원 자리
const judges = computed(() => props.seats || props.tpl.judges)
const jname = (k) => judgeOf(props.tpl, k).name
const base = computed(() => 2 + (props.q.intr || props.q.tail ? 2 : 0))
const n = (x) => x
const refOpen = ref(false)
const rate = computed(() => (props.p ? qRate(props.p, props.q.title) : null))
</script>

<style scoped>
.qd-ref { margin: 0 0 4px 42px }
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
