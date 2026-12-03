<!-- 멈춘 회차 이어서 하기 확인 창. 어느 화면에서든(홈 · 대시보드 · 왼쪽 목록) 지금 화면 위에 띄움 (ui.resume = 제안 id) -->
<template>
  <Confirm v-if="p?.run" :title="`${p.run.label || p.run.no + '회차'}를 이어서 할까요?`" icon="play" ok="이어서 시작" cancel="취소" @ok="go" @cancel="close">
    <div v-if="p.run.live" class="kv">
      <div><span>모드</span><b>{{ p.run.mode === 'real' ? '실전' : '연습' }}</b></div>
      <div><span>진행 시간</span><b>{{ fmtDur(1800 - p.run.left) }}</b></div>
    </div>
    <div v-else class="kv"><div><span>멈춘 곳</span><b>질문 {{ p.run.q + 1 }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - p.run.left) }}</b></div></div>
    <p v-if="p.run.live" class="note2">시작하면 마이크가 다시 켜지고<br>멈췄던 질문부터 이어서 진행합니다.</p>
    <p v-else class="note2">시작하면 녹음이 다시 켜지고<br>{{ judge }}이 질문 {{ p.run.q + 1 }}을 다시 말합니다.</p>
    <button v-if="p.run.live" class="btn" :disabled="cancelling" @click="discard">회차 취소</button>
  </Confirm>
</template>

<script setup>
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { ui, getProposal, fmtDur, loadProjects } from '../lib/store'
import { TEMPLATES, judgeOf } from '../lib/templates'
import { useSessionCancellation } from '../lib/useSessionCancellation'
import Confirm from './Confirm.vue'

const router = useRouter()
const p = computed(() => (ui.resume ? getProposal(ui.resume) : null))
const judge = computed(() => {
  if (p.value?.run?.live) return ''
  const tpl = p.value && TEMPLATES[p.value.template]
  return tpl ? judgeOf(tpl, tpl.questions[p.value.run.q].judge).name : ''
})
const close = () => (ui.resume = null)
const { cancelRound, cancelling } = useSessionCancellation()
function discard() {
  return cancelRound(p.value.run.sessionId, async () => {
    close()
    await loadProjects()
  })
}
function go() {
  if (cancelling.value) return
  const cur = p.value
  const run = cur.run
  close()
  if (run.live && run.sessionId) {
    router.push({ name: 'live-sim', params: { id: cur.id, sessionId: run.sessionId } })
    return
  }
  router.push(`/proposals/${cur.id}/sim`)
}
</script>
