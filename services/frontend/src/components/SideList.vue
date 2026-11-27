<template>
  <aside class="side">
    <div class="sh">
      <b>내 제안</b><span class="cnt">{{ store.proposals.length }}개</span>
      <button class="sl-tg" aria-label="내 제안 접기" @click="emit('fold')"><Icon n="right" :s="16" :w="2.2" style="transform:rotate(180deg)" /></button>
    </div>
    <label class="fld"><Icon n="search" :s="15" /><input v-model="q" placeholder="제안 검색" /></label>
    <div class="pl">
      <div v-for="p in list" :key="p.id" class="pi" :class="{ on: p.id === active }" @click="pick(p)">
        <div class="pit"><b>{{ p.name }}</b><span v-if="p.date" class="dd" :class="{ hot: dday(p.date).n <= 3 && dday(p.date).n >= 0 }">{{ dday(p.date).label }}</span></div>
        <small :class="{ pr: statusLine(p).hl }">{{ statusLine(p).t }}</small>
      </div>
      <p v-if="!list.length" class="mut" style="font-size:13px;padding:10px 2px">검색 결과가 없습니다.</p>
    </div>
    <button class="btn pri full lg" @click="emit('add')"><Icon n="plus" :s="16" />제안 추가</button>
  </aside>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, dday, sorted, statusLine, openProposal } from '../lib/store'
import Icon from './Icon.vue'
defineProps({ active: String })
const emit = defineEmits(['add', 'fold'])
const router = useRouter()
const route = useRoute()
// 대시보드에서 다른 제안을 누르면 그 제안의 대시보드로 (기록이 없으면 '기록이 없습니다' 화면). 자료가 준비 안 된 제안은 원래대로
const pick = (p) => (route.name === 'dashboard' && p.status === 'ready' && !p.run ? router.push(`/proposals/${p.id}/dashboard`) : openProposal(router, p))
const q = ref('')
const list = computed(() => sorted().filter((p) => p.name.includes(q.value.trim())))
</script>

<style scoped>
.sh .cnt { margin-left: 0 }
.sl-tg { margin-left: auto; width: 30px; height: 30px; border: 0; border-radius: 8px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.sl-tg:hover { background: var(--seg); color: var(--ink) }
</style>
