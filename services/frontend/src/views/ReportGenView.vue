<template>
  <AppShell nav="대시보드" :active="p?.id" @add="openAdd()">
    <template v-if="p && s">
      <div class="mh"><div>
        <h1>{{ p.name }}<span v-if="p.date" class="bdg" :class="{ bad: dd.n <= 3 && dd.n >= 0 }">{{ dd.label }}</span></h1>
        <p>{{ sessLabel(s) }} · {{ fmtFull(s.at) }} · {{ durText(s.dur) }}</p>
      </div></div>
      <div class="gen">
        <div class="ring">
          <svg width="150" height="150" viewBox="0 0 150 150">
            <circle cx="75" cy="75" r="64" fill="none" style="stroke:var(--seg)" stroke-width="12" />
            <circle cx="75" cy="75" r="64" fill="none" style="stroke:var(--pri);transition:stroke-dasharray .8s" stroke-width="12" stroke-linecap="round"
              :stroke-dasharray="`${C * s.report / 100} ${C}`" transform="rotate(-90 75 75)" />
          </svg>
          <b>{{ s.report }}<small>%</small></b>
        </div>
        <h2>보고서를 만들고 있습니다.</h2>
        <p>약 {{ Math.max(1, Math.ceil((100 - s.report) / 4)) }}초 남았습니다.</p>
        <div class="flow">
          <template v-for="(t, i) in STEPS" :key="t">
            <span v-if="i" style="display:flex"><Icon n="right" :s="14" /></span>
            <span class="chip" :class="{ on: s.report >= i * 25 }">{{ t }}</span>
          </template>
        </div>
        <div class="infobar"><Icon n="info" :s="16" />이 화면을 나가도 보고서는 계속 만들어집니다. 완료되면 제안 기록에서 바로 볼 수 있습니다.</div>
        <div class="tip"><span class="ti"><Icon n="bulb" :s="20" /></span><div><b>TIP</b><p>{{ TIPS[tip] }}</p></div></div>
        <div class="dots"><i v-for="(_, i) in TIPS" :key="i" :class="{ on: i === tip }" /></div>
        <button class="btn lg" style="margin-top:20px" @click="router.push('/')"><Icon n="home" :s="15" />메인으로</button>
      </div>
    </template>
  </AppShell>
</template>

<script setup>
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { getProposal, dday, openAdd, sessLabel } from '../lib/store'
import { fmtFull, durText } from '../lib/format'
import AppShell from '../components/AppShell.vue'
import Icon from '../components/Icon.vue'

const route = useRoute()
const router = useRouter()
const C = 2 * Math.PI * 64
const STEPS = ['답변을 글로 정리', '4개 지표로 채점', 'RFP 항목별 정리', '근거와 피드백 작성']
const TIPS = [
  '질문을 받으면 요지를 한 문장으로 되짚은 뒤 답하세요. 질문과 어긋난 답을 줄일 수 있습니다.',
  '숫자를 물으면 숫자부터 말하고, 제안서 쪽수를 함께 대면 설득력이 올라갑니다.',
  '끼어들기를 받으면 짧게 답한 뒤 원래 하던 답변으로 돌아가세요.',
]
const p = computed(() => getProposal(route.params.id))
const s = computed(() => p.value?.sessions.find((x) => x.report < 100) || p.value?.sessions.at(-1))
const dd = computed(() => dday(p.value.date))
watch(s, (v) => {
  if (!v) router.replace('/')
  else if (v.report >= 100) router.replace(`/proposals/${p.value.id}/sessions/${v.no}`)
}, { immediate: true, deep: true })
const tip = ref(0)
const tt = setInterval(() => (tip.value = (tip.value + 1) % TIPS.length), 5000)
onBeforeUnmount(() => clearInterval(tt))
</script>
