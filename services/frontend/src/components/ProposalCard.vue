<template>
  <div class="pc" :class="{ proc: p.status === 'analyzing', run: !!p.run }">
    <div class="pch">
      <b>{{ p.name }}</b>
      <span v-if="p.date" class="bdg" :class="{ bad: dd.n <= 3 && dd.n >= 0 }">{{ dd.label }}</span>
      <!-- 상태 뱃지는 '지금 기다려야 하는 일'이 있을 때만. 자료 분석 중은 시작 버튼에 표시 -->
      <span v-if="p.status === 'nofiles'" class="bdg">자료 없음</span>
      <span v-else-if="p.run" class="bdg pri">{{ p.run.no }}회차 진행 중</span>
      <span v-else-if="gen" class="bdg pri">{{ gen.no }}회차 결과 분석 중</span>
      <span v-else-if="scoring" class="bdg pri">{{ scoring.sessionNo }}회차 결과 분석 중</span>
    </div>
    <span class="kb" :class="{ on: menu }" aria-label="수정 · 삭제" @click.stop="menu = !menu"><Icon n="more" :s="18" /></span>
    <div class="pcm">{{ metaLine }}</div>

    <!-- 이어서 하기 -->
    <template v-if="p.run">
      <div class="rsm"><span class="rsi"><Icon n="pause" :s="18" /></span>
        <div><b>질문 {{ p.run.q + 1 }}에서 멈췄습니다.</b><small>{{ fmtMDHM(p.run.at) }} · 남은 시간 {{ fmtDur(Math.max(0, p.run.left)) }}</small></div></div>
      <div class="pb"><i :style="{ width: Math.min(100, (1800 - p.run.left) / 18) + '%' }" /></div>
      <div class="pcb">
        <button v-if="p.sessions.length" class="btn" @click="dash">기록 보기</button>
        <button class="btn pri" @click="emit('resume', p)"><Icon n="play" :s="14" />이어서 하기</button>
      </div>
    </template>

    <!-- 자료 없음 -->
    <template v-else-if="p.status === 'nofiles'">
      <div class="cp"><span class="rsi mute"><Icon n="upload" :s="18" /></span><div><b>자료 등록 후 연습할 수 있습니다.</b><small>RFP · 제안서 · 예상 Q&amp;A</small></div></div>
      <div class="pcb"><button class="btn pri" @click="openAdd(p.id)"><Icon n="upload" :s="14" />자료 등록</button></div>
    </template>

    <!-- 분석 중 -->
    <template v-else-if="p.status === 'analyzing'">
      <div class="pcw mute"><Icon n="file" :s="14" />올린 자료 · {{ fileKinds }}</div>
      <div class="pcb"><button class="btn ldb" :style="{ '--pg': (analysisPercent ?? 0) + '%' }" @click="toast('자료를 분석하는 중입니다. 잠시만 기다려 주세요.')">
        <i class="spin" /><span>{{ analysisLabel(p) }}</span></button></div>
    </template>

    <!-- 보고서 생성 중 -->
    <template v-else-if="gen">
      <div class="cp"><i class="spin" /><div><b>{{ gen.no }}회차 연습 결과를 분석하고 있습니다.</b><small>{{ gen.report }}% · 끝나면 지표와 피드백을 볼 수 있습니다.</small></div></div>
      <div class="pb"><i :style="{ width: gen.report + '%' }" /></div>
      <div class="pcb"><button class="btn" @click="router.push(`/proposals/${p.id}/report`)">진행 상황 보기</button></div>
    </template>

    <!-- 백엔드: 회차 결과 분석 중 (점수가 아직 없을 때) -->
    <template v-else-if="scoring && !hasRecord">
      <div class="cp"><i class="spin" /><div><b>{{ scoring.sessionNo }}회차 결과를 분석하고 있습니다.</b><small>끝나면 지표와 피드백을 볼 수 있습니다.</small></div></div>
      <div class="pcb"><button class="btn" @click="router.push(reportLocation(scoring.sessionId))">진행 상황 보기</button></div>
    </template>

    <!-- 백엔드: 심사위원 · 질문 생성 중 -->
    <template v-else-if="p.live && !hasRecord && (p.personaQuestionsGenerating || p.server !== 'READY')">
      <div class="pcw mute"><Icon n="users" :s="14" />심사위원과 질문을 준비하고 있습니다.</div>
      <div class="pcb"><button class="btn off" disabled>질문 생성 중</button></div>
    </template>

    <!-- 연습 전 -->
    <template v-else-if="!hasRecord">
      <div class="pcw mute"><Icon n="chart" :s="14" />연습 기록이 없습니다. 1회차를 시작해 지표를 확인해 보세요</div>
      <div class="pcb"><button class="btn pri" @click="start">1회차 시작</button></div>
    </template>

    <!-- 연습 기록 있음 -->
    <template v-else>
      <div class="m4h">{{ lastNo }}회차 지표 <span class="mut" style="font-weight:500">· 10점 만점</span></div>
      <div class="m4s">
        <div v-for="(v, i) in res.metrics" :key="i" :class="{ lo: v != null && v < LOW }">
          <small>{{ METRICS[i] }}</small><b>{{ v ?? '–' }}</b>
          <template v-if="prev && v != null && prev.metrics[i] != null"><em v-if="v - prev.metrics[i] > 0" class="up">▲ {{ r1(v - prev.metrics[i]) }}</em><em v-else-if="v - prev.metrics[i] < 0" style="color:var(--bad)">▼ {{ r1(prev.metrics[i] - v) }}</em><em v-else class="mut">-</em></template>
        </div>
      </div>
      <div v-if="scoring" class="pcw"><i class="spin" />{{ scoring.sessionNo }}회차 결과를 분석하고 있습니다.</div>
      <div v-else-if="p.sessions.length > 1 && weak" class="pcw"><Icon n="alert" :s="14" />{{ weak.item }} 항목 질문의 {{ iga(METRICS[weak.m]) }} 가장 낮습니다.</div>
      <div v-else class="pcw mute"><Icon n="chart" :s="14" />{{ nextNo(p) }}회차를 시작해서 지표 추이를 확인해 보세요</div>
      <div class="pcb"><button class="btn" @click="dash">기록 보기</button><button v-if="p.live && p.personaQuestionsGenerating" class="btn off" disabled>질문 생성 중</button><button v-else class="btn pri" @click="start">{{ nextNo(p) }}회차 시작</button></div>
    </template>

    <div v-if="menu" class="kmenu" @click.stop>
      <div @click="menu = false; emit('edit', p)"><Icon n="edit" :s="15" />수정</div>
      <div class="r" @click="menu = false; emit('remove', p)"><Icon n="x" :s="16" />삭제</div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { analysisLabel, dday, fmtDate, fmtMD, fmtMDHM, fmtDur, generating, nextNo, openAdd, toast, lastAt } from '../lib/store'
import { documentProgress } from '../lib/projectProgress'
import { reportLocation } from '../lib/homeReports'
import { sessionResult, weakest, iga, LOW } from '../lib/scoring'
import { METRICS } from '../lib/templates'
import Icon from './Icon.vue'

const props = defineProps({ p: Object })
const emit = defineEmits(['edit', 'remove', 'resume'])
const router = useRouter()
const menu = ref(false)
const close = () => (menu.value = false)
onMounted(() => document.addEventListener('click', close))
onBeforeUnmount(() => document.removeEventListener('click', close))

const dd = computed(() => dday(props.p.date))
const gen = computed(() => generating(props.p))
const analysisPercent = computed(() => props.p.live ? documentProgress(props.p).percent : props.p.progress)
const done = computed(() => props.p.sessions.filter((s) => s.report >= 100))
const last = computed(() => done.value.at(-1))
// 백엔드 연결: 홈 목록 응답의 최근 · 직전 점수(채점이 끝난 회차)를 그대로 씀
const liveMetrics = (sc) => sc && { metrics: [sc.metrics?.accuracy, sc.metrics?.logic, sc.metrics?.persuasion, sc.metrics?.attitude].map((v) => (v == null ? null : Number(v))) }
const res = computed(() => (props.p.live ? liveMetrics(props.p.latestScore) : last.value && sessionResult(props.p, last.value.no)))
const prev = computed(() => (props.p.live ? liveMetrics(props.p.previousScore) : done.value.length > 1 && sessionResult(props.p, done.value.at(-2).no)))
const hasRecord = computed(() => (props.p.live ? !!props.p.latestScore : props.p.sessions.length > 0))
const lastNo = computed(() => (props.p.live ? props.p.latestScore?.sessionNo : last.value?.no))
const r1 = (x) => Math.round(x * 10) / 10 // 백엔드 점수는 소수라 차이를 소수 한 자리로
const scoring = computed(() => (props.p.live ? props.p.scoringSession : null))
const weak = computed(() => !props.p.live && res.value && weakest(res.value))
const fileKinds = computed(() => ['RFP', '제안서', '예상 Q&A', '참고자료'].filter((_, i) => props.p.files[['rfp', 'proposal', 'qa', 'deck'][i]]?.length).join(' · '))
const metaLine = computed(() => {
  const a = [props.p.date ? `발표 예정일 ${fmtDate(props.p.date)}` : '발표 예정일 미정']
  const n = props.p.live ? props.p.sessionCount : props.p.sessions.length
  if (props.p.status === 'ready') a.push(n ? `연습 ${n}회 · 최근 ${fmtMD(lastAt(props.p))}` : '연습 기록 없음')
  return a.join(' · ')
})
const start = () => router.push(`/proposals/${props.p.id}/ready`)
const dash = () => router.push(`/proposals/${props.p.id}/dashboard`)
</script>
