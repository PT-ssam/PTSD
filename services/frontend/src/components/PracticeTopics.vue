<!-- 연습 탭 첫 화면: '주제별 점수 변화' (회차 추이 대신)
     연습은 매번 위원 · 분야 · 우호도가 달라서 회차 점수끼리 비교하면 오해가 생김.
     같은 주제의 질문끼리는 위원이 달라도 비교가 공정하므로, 주제마다 '처음 받았을 때 → 최근' 점수를 비교함.
     · 표 한 줄 = 한 주제: 주제(RFP 항목) | 받은 수 | 처음 | 최근 | 변화 (빈 곳을 글로 채우지 않음: 숫자 칸을 고르게 펼침)
     · 위쪽 칩으로 정렬: 낮은 점수 순(기본) · 많이 오른 순 · 질문 많은 순. 7점(LOW) 미만 최근 점수만 빨강
     · 줄을 누르면 그 주제를 최근에 받은 회차 결과 -->
<template>
  <section class="db-card pt">
    <div class="db-ch">
      <div><b>주제별 점수 변화</b></div>
      <div class="db-lg" role="radiogroup" aria-label="정렬">
        <button v-for="o in SORTS" :key="o.k" type="button" role="radio" :class="{ on: sort === o.k }" :aria-checked="sort === o.k" @click="sort = o.k">{{ o.t }}</button>
      </div>
    </div>
    <div class="pt-head" aria-hidden="true"><span>주제</span><span>받은 수</span><span>처음</span><span>최근</span><span>변화</span></div>
    <ul class="pt-list">
      <li v-for="t in shown" :key="t.key" tabindex="0" role="link" :aria-label="`${t.title} 최근 회차 결과 보기`" @click="$emit('open', t.hits.at(-1).r)" @keydown.enter="$emit('open', t.hits.at(-1).r)">
        <div class="pt-name"><b :title="t.title">{{ t.title }}</b><small v-if="t.sub">{{ t.sub }}</small></div>
        <span class="pt-n">{{ t.hits.length }}회</span>
        <span class="pt-v">{{ t.hits.length > 1 ? t.first.toFixed(1) : '-' }}</span>
        <b class="pt-v last" :class="{ lo: t.last < LOW }">{{ t.last.toFixed(1) }}</b>
        <em class="pt-d" :class="t.hits.length < 2 || Math.round(t.last * 10) === Math.round(t.first * 10) ? 'one' : t.last - t.first >= 0 ? 'up' : 'dn'">{{ t.hits.length < 2 ? '-' : Math.round(t.last * 10) === Math.round(t.first * 10) ? '-' : (t.last - t.first >= 0 ? '+' : '-') + Math.abs(t.last - t.first).toFixed(1) }}</em>
      </li>
    </ul>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import { LOW, meanOf } from '../lib/scoring'

const props = defineProps({ rs: { type: Array, required: true } }) // 연습 회차 결과(오래된 순): { seq, no, questions }
defineEmits(['open'])

// 정렬: 낮은 점수 순(최근 점수) · 많이 오른 순(최근 - 처음) · 질문 많은 순
const SORTS = [{ k: 'low', t: '낮은 점수 순' }, { k: 'up', t: '많이 오른 순' }, { k: 'many', t: '질문 많은 순' }]
const sort = ref('low')
// 주제 = 질문 제목. 같은 회차에 두 번 나오면 둘 다 점으로
const topics = computed(() => {
  const m = new Map()
  for (const r of props.rs) {
    for (const q of r.questions || []) {
      const v = meanOf(q.scores || [])
      if (v == null || !q.title) continue
      const key = q.title
      if (!m.has(key)) m.set(key, { key, title: q.title, item: q.item, field: q.field, hits: [] })
      const t = m.get(key)
      if (!t.item && q.item) t.item = q.item
      if (!t.field && q.field) t.field = q.field
      m.get(key).hits.push({ seq: r.seq, no: r.no, v, r })
    }
  }
  // 아래 작은 글: RFP 평가 항목, 없으면 질문한 위원 분야
  return [...m.values()].map((t) => ({ ...t, sub: t.item || (t.field ? `${t.field} 분야` : ''), first: t.hits[0].v, last: t.hits.at(-1).v }))
})
const delta = (t) => (t.hits.length > 1 ? t.last - t.first : -Infinity)
const SORT_FN = {
  low: (a, b) => a.last - b.last,
  up: (a, b) => delta(b) - delta(a) || a.last - b.last,
  many: (a, b) => b.hits.length - a.hits.length || a.last - b.last,
}
const shown = computed(() => [...topics.value].sort(SORT_FN[sort.value]))
</script>

<style scoped>
/* 대시보드 카드 · 제목 줄 · 칩 (DashboardView 와 같은 모양) */
.db-card { background: var(--card); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--sh); padding: 18px 20px }
.db-ch { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; margin-bottom: 14px }
.db-ch b { display: block; font-size: 15px; font-weight: 700; color: var(--ink) }
.db-ch small { display: block; margin-top: 2px; font-size: 12px; color: var(--ink3) }
.db-lg { flex: none; display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 6px }
.db-lg button { display: inline-flex; align-items: center; height: 28px; padding: 0 11px; border: 1px solid var(--line); border-radius: 14px; background: var(--card); font: inherit; font-size: 12px; font-weight: 600; color: var(--ink2); cursor: pointer; white-space: nowrap }
.db-lg button:hover:not(:disabled) { border-color: var(--line2) }
.db-lg button.on { border-color: var(--pri); background: var(--chip); color: var(--chipT) }
.pt { display: flex; flex-direction: column; height: calc(var(--tc-h) + 90px); min-width: 0; container-type: inline-size }
.pt .db-ch small { white-space: normal }
.pt .db-lg button:disabled { opacity: .45; cursor: default }
.pt-head, .pt-list li { display: grid; grid-template-columns: minmax(0, 1fr) repeat(4, clamp(52px, 11%, 84px)); align-items: center; gap: 10px } /* 숫자 칸은 좁게 고정 비율, 남는 폭은 모두 주제 칸 */
.pt-head { overflow-y: hidden; scrollbar-gutter: stable; padding: 0 12px 8px; border-bottom: 1px solid var(--line); font-size: 12px; font-weight: 700; color: var(--ink3) }
.pt-head span:not(:first-child) { text-align: center; white-space: nowrap }
.pt-list { flex: 1; min-height: 0; overflow-y: auto; scrollbar-gutter: stable; list-style: none; margin: 0; padding: 0 }
.pt-list li { padding: 12px; border-bottom: 1px solid var(--line); border-radius: 8px; cursor: pointer }
.pt-list li:hover, .pt-list li:focus-visible { background: var(--soft) }
.pt-list li:last-child { border-bottom: 0 }
.pt-name { min-width: 0 }
.pt-name b { display: block; font-size: 14px; font-weight: 700; color: var(--ink); line-height: 1.4; word-break: keep-all; overflow: hidden; display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2 } /* 주제는 두 줄까지 (긴 건 … · 마우스를 올리면 전체) */
.pt-name small { display: block; margin-top: 2px; font-size: 12px; color: var(--ink3) }
.pt-n { text-align: center; font-size: 13px; color: var(--ink2); font-variant-numeric: tabular-nums }
.pt-v { text-align: center; font-size: 15px; color: var(--ink3); font-variant-numeric: tabular-nums }
.pt-v.last { font-size: 17px; font-weight: 800; color: var(--ink) } .pt-v.last.lo { color: var(--bad) }
.pt-d { text-align: center; font-style: normal; font-size: 14px; font-weight: 700; font-variant-numeric: tabular-nums }
.pt-d.up { color: var(--ok) } .pt-d.dn { color: var(--bad) } .pt-d.one { color: var(--ink4) }
/* 좁으면: 주제는 위 한 줄, 숫자는 아래 */
@container (max-width: 500px) {
  .pt-head { grid-template-columns: repeat(4, 1fr) } /* 주제 칸 머리는 빼고 숫자 칸 이름만 남김 */
  .pt-head span:first-child { display: none }
  .pt-list li { grid-template-columns: repeat(4, 1fr); row-gap: 8px }
  .pt-name { grid-column: 1 / -1 }
  .db-ch { flex-direction: column }
  .db-lg { justify-content: flex-start }
}
/* 휴대폰: 카드 안 스크롤 대신 페이지와 함께 내려감 */
@media screen and (max-width: 719px) {
  .pt { height: auto }
  .pt-list { overflow: visible }
}
</style>
