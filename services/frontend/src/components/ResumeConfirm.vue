<!-- 멈춘 회차 이어서 하기 확인 창. 어느 화면에서든(홈 · 대시보드 · 왼쪽 목록) 지금 화면 위에 띄움 (ui.resume = 제안 id) -->
<template>
  <Confirm v-if="p?.run && !check" :title="`${p.run.label || p.run.no + '회차'}를 이어서 할까요?`" icon="play" ok="장치 점검 후 시작" cancel="취소" @ok="check = true" @cancel="close">
    <div v-if="p.run.live" class="kv">
      <div><span>모드</span><b>{{ p.run.mode === 'real' ? '실전' : '연습' }}</b></div>
      <div><span>진행 시간</span><b>{{ fmtDur(1800 - p.run.left) }}</b></div>
    </div>
    <div v-else class="kv"><div><span>멈춘 곳</span><b>질문 {{ p.run.q + 1 }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - p.run.left) }}</b></div></div>
    <p v-if="p.run.live" class="note2">시작하면 마이크가 다시 켜지고<br>멈췄던 질문부터 이어서 진행합니다.</p>
    <p v-else class="note2">시작하면 녹음이 다시 켜지고<br>{{ judge }}이 질문 {{ p.run.q + 1 }}을 다시 말합니다.</p>
  </Confirm>
  <!-- 이어서 하기도 처음 시작처럼 마이크 · 스피커 점검을 거친 뒤 시뮬레이션 화면으로 -->
  <MicCheckModal v-if="p?.run && check" :keep-input="!!p.run.live" @close="check = false" @done="go" />
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ui, getProposal, fmtDur } from '../lib/store'
import { TEMPLATES, judgeOf } from '../lib/templates'
import Confirm from './Confirm.vue'
import MicCheckModal from './MicCheckModal.vue'
import { handOffInput } from '../lib/audio'

const router = useRouter()
const p = computed(() => (ui.resume ? getProposal(ui.resume) : null))
const judge = computed(() => {
  if (p.value?.run?.live) return ''
  const tpl = p.value && TEMPLATES[p.value.template]
  return tpl ? judgeOf(tpl, tpl.questions[p.value.run.q].judge).name : ''
})
const check = ref(false)
const close = () => { check.value = false; ui.resume = null }
// 회차 취소는 시뮬레이션 화면에서만 (이 창에서는 이어서 시작 · 닫기만)
function go(input) {
  const cur = p.value
  const run = cur.run
  close()
  if (run.live && run.sessionId) {
    if (input) handOffInput(run.sessionId, input) // 점검한 마이크를 그대로 회차에 넘김
    router.push({ name: 'live-sim', params: { id: cur.id, sessionId: run.sessionId } })
    return
  }
  router.push(`/proposals/${cur.id}/sim`)
}
</script>
