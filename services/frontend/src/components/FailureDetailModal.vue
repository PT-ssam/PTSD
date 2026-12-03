<template>
  <Confirm title="분석 실패 상세" icon="alert" tone="red" :cancel="retrying ? '' : '닫기'" :dismissable="!retrying"
    :ok="retrying ? '재시도 중…' : '분석 재시도'" :ok-disabled="retrying || !eligible"
    @ok="retry" @cancel="emit('close')">
    <p><b>{{ p.name }}</b></p>
    <p v-if="!p.live">{{ failReason(p.failCode) }}</p>
    <div v-else class="failure-body" aria-live="polite">
      <p v-if="loading">실패 상세를 불러오는 중입니다.</p>
      <p v-else-if="error" role="alert">{{ error }}</p>
      <template v-else-if="detail">
        <!-- 실패 단계 · 이유: 이름표(굵게) + 내용, 빨간 띠로 눈에 띄게 -->
        <dl class="fail-key">
          <dt>실패 단계</dt><dd>{{ failureStageLabel(detail.failureStage) }}</dd>
          <dt>실패 이유</dt><dd>{{ failureReason(detail) }}</dd>
        </dl>
        <p v-if="completed">{{ completed }}</p>
        <section v-if="files.length" class="failed-files" aria-label="실패 파일">
          <h3>실패 파일</h3>
          <ul>
            <li v-for="file in files" :key="file.id + '-' + file.stage">
              <strong>{{ file.type }} · {{ file.name }}</strong>
              <p>{{ file.stage }} · {{ file.reason }}</p>
            </li>
          </ul>
        </section>
        <p v-if="detail.analysisAttempt">분석 시도 · {{ detail.analysisAttempt }}회차</p>
        <p v-if="eligible">제출한 자료로 분석을 다시 시도할 수 있습니다.</p>
        <p v-else>{{ detail.canRetry === false ? '서버에서 이 회차의 재시도를 허용하지 않습니다.' : '재시도에 필요한 회차 정보를 확인할 수 없습니다.' }}</p>
      </template>
      <button v-if="!loading" class="btn sm" :disabled="retrying" @click="refresh">상세 새로고침</button>
    </div>
  </Confirm>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import Confirm from './Confirm.vue'
import { projects as projectApi } from '../lib/api'
import { failReason } from '../lib/failReasons'
import { canRetryFailure, completedFileLabel, failedFileRows, failureReason, failureStageLabel } from '../lib/failureDetail'
import { loadProjects, retryProposalAnalysis } from '../lib/store'

const props = defineProps({ p: { type: Object, required: true } })
const emit = defineEmits(['close'])
const detail = ref(null)
const loading = ref(false)
const retrying = ref(false)
const error = ref('')
const eligible = computed(() => !props.p.live || canRetryFailure(props.p.id, detail.value))
const files = computed(() => failedFileRows(detail.value?.failureDetail))
const completed = computed(() => completedFileLabel(detail.value?.failureDetail))
let request
let active = true
async function refresh() {
  request?.abort()
  detail.value = null
  error.value = ''
  if (!props.p.live) return
  request = new AbortController()
  const { signal } = request
  loading.value = true
  try {
    const data = await projectApi.detail(props.p.id, signal)
    if (signal.aborted) return
    if (!data?.status || data.projectId !== props.p.id) throw new Error('분석 상세 정보를 확인할 수 없습니다.')
    if (data.status === 'FAILED') detail.value = data
    else {
      const message = await loadProjects()
      if (!signal.aborted) error.value = message || '분석 상태가 변경되었습니다.'
    }
  } catch (e) {
    if (signal.aborted) return
    error.value = e.message || '실패 상세를 불러오지 못했습니다.'
    if (e.status === 404) await loadProjects()
  } finally {
    if (!signal.aborted) loading.value = false
  }
}
watch(() => props.p.analysisAttempt, refresh, { immediate: true })
onBeforeUnmount(() => { active = false; request?.abort() })

async function retry() {
  if (retrying.value || !eligible.value) return
  retrying.value = true
  try {
    const started = await retryProposalAnalysis(props.p, detail.value)
    if (!active) return
    if (started) emit('close')
    else await refresh()
  } finally { retrying.value = false }
}
</script>

<style scoped>
p { margin-bottom: 8px; overflow-wrap: anywhere }
.failure-body { max-height: 48vh; overflow-y: auto }
.fail-key { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 8px 14px; margin: 4px 0 12px; padding: 12px 14px; border-radius: 10px; background: color-mix(in srgb, var(--bad) 8%, transparent); border-left: 4px solid var(--bad); text-align: left }
.fail-key dt { font-weight: 800; color: var(--bad); white-space: nowrap }
.fail-key dd { margin: 0; font-weight: 700; color: var(--ink); line-height: 1.5; overflow-wrap: anywhere }
.failed-files { margin: 12px 0; text-align: left; overflow-wrap: anywhere }
.failed-files h3 { font-size: 14px }
.failed-files ul { list-style: none; padding: 0 }
.failed-files li { padding: 8px 0; border-bottom: 1px solid var(--line) }
.failed-files strong { font-size: 14px }
.failed-files p { margin: 4px 0 0 }
</style>
