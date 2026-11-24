<!-- 멈춘 회차 이어서 하기 확인 창. 어느 화면에서든(홈 · 대시보드 · 왼쪽 목록) 지금 화면 위에 띄움 (ui.resume = 제안 id) -->
<template>
  <Confirm v-if="p?.run" :title="`${p.run.label || p.run.no + '회차'}를 이어서 할까요?`" icon="play" ok="이어서 시작" cancel="취소" @ok="go" @cancel="close">
    <div class="kv"><div><span>멈춘 곳</span><b>질문 {{ p.run.q + 1 }}</b></div><div><span>진행 시간</span><b>{{ fmtDur(1800 - p.run.left) }}</b></div></div>
    <p class="note2">시작하면 녹음이 다시 켜지고<br>{{ judge }}이 질문 {{ p.run.q + 1 }}을 다시 말합니다.</p>
  </Confirm>
</template>

<script setup>
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { ui, getProposal, fmtDur } from '../lib/store'
import { TEMPLATES, judgeOf } from '../lib/templates'
import Confirm from './Confirm.vue'

const router = useRouter()
const p = computed(() => (ui.resume ? getProposal(ui.resume) : null))
const judge = computed(() => {
  const tpl = p.value && TEMPLATES[p.value.template]
  return tpl ? judgeOf(tpl, tpl.questions[p.value.run.q].judge).name : ''
})
const close = () => (ui.resume = null)
function go() {
  const id = p.value.id
  close()
  router.push(`/proposals/${id}/sim`)
}
</script>
