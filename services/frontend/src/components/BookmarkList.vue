<!-- 북마크한 질문: 대시보드의 '북마크' 탭. 제안 하나에서 북마크한 질문과 답변을 모아 봅니다. (회차 결과 화면에서 질문 옆 북마크로 추가)
     질문마다 북마크한 회차의 질문 · 내 답변 · 모범 답안 을 보여 주고, 그 회차 결과로 갈 수 있습니다. -->
<template>
  <section class="db-card bmk">
    <div v-if="items.length" class="bmk-l">
      <article v-for="it in items" :key="it.title" class="bmk-i">
        <header>
          <b>{{ it.title }}</b>
          <span class="bmk-m">{{ it.who }} · {{ it.item }}</span>
          <button class="bmk-x" aria-label="북마크 빼기" @click="toggleMark(p, it.title)"><Icon n="x" :s="15" /></button>
        </header>
        <dl>
          <dt>질문</dt><dd>{{ it.text }}</dd>
          <dt>내 답변</dt><dd>{{ it.answer }}</dd>
          <dt class="fb">피드백</dt><dd class="fb">{{ it.fb }}</dd>
          <template v-if="it.better"><dt class="hl">모범 답안</dt><dd class="hl">{{ it.better }}</dd></template>
        </dl>
        <footer>
          <span>{{ it.from }}에서 북마크 · {{ fmtMD(it.at) }}</span>
          <button v-if="it.no" class="bmk-go" @click="go(it.no)">이 회차 결과 보기<Icon n="right" :s="13" /></button>
        </footer>
      </article>
    </div>
    <div v-else class="bmk-none"><EmptyArt />북마크한 질문이 없습니다.<br>회차 결과에서 북마크한 질문이 이곳에 모입니다.</div>
  </section>
</template>

<script setup>
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { fmtMD, sessLabel, toggleMark } from '../lib/store'
import { TEMPLATES, judgeOf } from '../lib/templates'
import { sessionResult } from '../lib/scoring'
import Icon from './Icon.vue'
import EmptyArt from './EmptyArt.vue'

const props = defineProps({ p: Object })
const router = useRouter()
const tpl = computed(() => TEMPLATES[props.p.template])

const items = computed(() => props.p.marks.map((m) => {
  // 북마크한 회차가 지워졌으면 그 질문이 나온 가장 최근 회차로
  const sess = props.p.sessions.find((s) => s.no === m.no && s.report >= 100)
    || [...props.p.sessions].reverse().find((s) => s.report >= 100 && sessionResult(props.p, s.no).questions.some((q) => q.title === m.title))
  const q = sess && sessionResult(props.p, sess.no).questions.find((x) => x.title === m.title)
  const base = q || tpl.value?.questions.find((x) => x.title === m.title) || {}
  return {
    title: m.title, at: m.at, no: sess?.no, from: sess ? sessLabel(sess) : '지운 회차',
    text: base.text, answer: base.answer, fb: base.fb, better: base.better,
    who: base.judge ? judgeOf(tpl.value, base.judge).name : '', item: base.item || '',
  }
}))
function go(no) { router.push(`/proposals/${props.p.id}/sessions/${no}`) }
</script>

<style scoped>
/* 홈 목록처럼 한 줄에 하나씩 길게 */
.bmk-l { display: flex; flex-direction: column; gap: 12px }
.bmk-i { border: 1px solid var(--line); border-radius: 12px; padding: 14px 16px; background: var(--card) }
.bmk-i header { display: flex; align-items: center; gap: 8px; margin-bottom: 10px }
.bmk-i header b { font-size: 15px; color: var(--ink) }
.bmk-m { font-size: 12px; color: var(--ink3) }
.bmk-x { margin-left: auto; width: 28px; height: 28px; border: 0; border-radius: 8px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.bmk-x:hover { background: var(--badBg); color: var(--bad) }
.bmk-i dl { display: grid; grid-template-columns: 96px 1fr; gap: 4px 12px; font-size: 13px; line-height: 1.55; align-items: start }
/* 모든 줄을 같은 안쪽 여백으로 - 바탕색이 있는 줄(피드백 · 모범 답안)도 글자 시작 위치가 같게 */
.bmk-i dt, .bmk-i dd { padding: 4px 0 }
.bmk-i dd { padding-left: 8px; padding-right: 8px; border-radius: 6px }
.bmk-i dt { color: var(--ink3); font-weight: 700 }
.bmk-i dd { color: var(--ink) }
.bmk-i .hl { color: var(--chipT) }
/* 피드백은 회차 결과 화면처럼 초록 */
.bmk-i dt.fb { color: var(--ok) }
.bmk-i dd.fb { background: var(--okBg) }
.bmk-i dd.hl { background: var(--chip); color: var(--ink) }
.bmk-i footer { display: flex; align-items: center; gap: 8px; margin-top: 10px; padding-top: 10px; border-top: 1px solid var(--line); font-size: 12px; color: var(--ink3) }
.bmk-go { margin-left: auto; border: 0; background: none; font: inherit; font-size: 12px; font-weight: 700; color: var(--pri); cursor: pointer; display: inline-flex; align-items: center; gap: 2px }
.bmk-none { padding: 50px 20px; text-align: center; font-size: 14px; line-height: 1.6; color: var(--ink3) }
</style>
