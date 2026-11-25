<template>
  <AppShell :side="false" @add="openAdd()">
    <section class="server-report">
      <RouterLink :to="{ name: 'home' }">내 제안</RouterLink>
      <h1>회차 보고서</h1>
      <p v-if="error" role="alert">{{ error }} <button class="btn sm" @click="retry++">다시 시도</button></p>
      <p v-else-if="!result" role="status">보고서를 불러오는 중입니다.</p>
      <p v-else-if="result.status === 'EVALUATING'" role="status">분석 중</p>
      <p v-else-if="result.status === 'EVALUATION_FAILED'" role="alert">평가에 실패했습니다.</p>
      <template v-else-if="result.report">
        <h2>평가 지표</h2>
        <dl class="report-metrics">
          <div v-for="[code, label] in metrics" :key="code">
            <dt>{{ label }}</dt><dd>{{ result.report.summary?.[code] ?? '해당 없음' }}</dd>
          </div>
        </dl>
        <template v-if="result.report.questions?.length">
          <h2>질문별 기록</h2>
          <article v-for="question in result.report.questions" :key="question.questionRef">
            <h3>질문 {{ question.no }}</h3>
            <dl v-for="turn in question.turns" :key="turn.turnId">
              <dt>질문</dt><dd>{{ turn.question }}</dd>
              <dt>답변</dt><dd>{{ turn.transcript || '답변 없음' }}</dd>
            </dl>
            <p v-if="question.feedback">{{ question.feedback }}</p>
          </article>
        </template>
      </template>
    </section>
  </AppShell>
</template>

<script setup>
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppShell from '../components/AppShell.vue'
import { sessions } from '../lib/api'
import { openAdd } from '../lib/store'

const route = useRoute()
const result = ref(null)
const error = ref('')
const retry = ref(0)
const metrics = [
  ['ACCURACY', '정확성'], ['LOGIC', '논리성'], ['PERSUASIVENESS', '설득력'], ['ATTITUDE', '대응태도'],
]

watch([() => route.params.sessionId, retry], ([sessionId], _, onCleanup) => {
  result.value = null
  error.value = ''
  if (!sessionId) return
  let active = true
  let timer
  onCleanup(() => {
    active = false
    clearTimeout(timer)
  })

  async function load() {
    try {
      const report = await sessions.report(sessionId)
      if (!active) return
      result.value = report
      if (report.status === 'EVALUATING') timer = setTimeout(load, 5000)
    } catch (err) {
      if (active) error.value = err.message
    }
  }

  load()
}, { immediate: true })
</script>

<style scoped>
.server-report { width: min(100%, 840px); margin: 0 auto; padding: 24px; background: var(--card); border: 1px solid var(--line); border-radius: 14px }
.server-report h2 { margin-top: 24px }
.server-report article { padding: 12px 0; border-top: 1px solid var(--line) }
.server-report dt { color: var(--ink3) }
.server-report dd { margin: 0 0 8px; white-space: pre-wrap; overflow-wrap: anywhere }
.report-metrics { display: flex; flex-wrap: wrap; gap: 16px 28px }
.report-metrics dd { font-weight: 700 }
</style>
