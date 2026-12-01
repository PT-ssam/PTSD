<!-- 현장데이터 (도입 전 보유 데이터): 서비스를 쓰기 전부터 가진 심사 질문 · 답변 · 자료를 먼저 등록해 두는 곳.
     등록할 때는 심사위원과 연결하지 않고, 심사위원 설정에서 골라 연결함 (목업 · 브라우저 저장) -->
<template>
  <AppShell :side="false" nav="현장데이터">
    <div class="mh">
      <div>
        <h1>현장데이터</h1>
        <p>가지고 있던 현장데이터(RFP, 제안서, 질의응답 자료 등)를 등록해 두면, AI 심사위원이 질문을 만들 때 참고합니다.</p>
      </div>
      <div class="mhr"><button class="btn pri" @click="editing = 'new'"><Icon n="plus" :s="15" />데이터 등록</button></div>
    </div>

    <!-- 쓰는 순서: 실제 진행에 따라 색이 채워짐 (등록함 → 정리 끝남 → 심사위원에 연결함) -->
    <div class="fd-flow" :style="{ '--p': Math.max(0, Math.min(flow, STEPS.length) - 1) / (STEPS.length - 1) }" aria-label="쓰는 순서">
      <span class="fd-track"><i /></span>
      <ol>
        <li v-for="(t, k) in STEPS" :key="t.t" :class="{ done: flow > k, now: flow === k }">
          <span class="fd-dot"><svg v-if="flow > k" viewBox="0 0 24 24" width="14" height="14"><path d="M5 12.5l4.5 4.5L19 7.5" /></svg><i v-else-if="k === 1 && flow === 1 && analyzing" class="spin" /><template v-else>{{ k + 1 }}</template></span>
          <b>{{ t.t }}</b>
        </li>
      </ol>
    </div>

    <!-- 왼쪽 목록(고정 폭) · 오른쪽 고른 데이터 자세히 -->
    <div v-if="list.length" class="fd-wrap">
      <ul class="card fd-list">
        <li v-for="d in list" :key="d.id" :class="{ on: cur?.id === d.id }" @click="openId = d.id">
          <span class="fd-ic"><Icon n="db" :s="17" /></span>
          <div class="fd-t">
            <b>{{ d.name }}</b>
            <small v-if="d.status === 'analyzing'" class="run"><i class="spin" />정리 중 {{ d.progress }}%</small>
            <small v-else>{{ fmtMD(d.at) }} · 질문 {{ d.extracted }}개</small>
          </div>
          <span class="bdg" :class="{ ok: d.result === 'win', bad: d.result === 'lose' }">{{ resultText(d.result) }}</span>
        </li>
      </ul>
      <section v-if="cur" class="card fd-det">
        <div class="fd-dh">
          <div>
            <h2>{{ cur.name }}<span class="bdg" :class="{ ok: cur.result === 'win', bad: cur.result === 'lose' }">{{ resultText(cur.result) }}</span></h2>
            <p>{{ [cur.org, cur.year && cur.year + '년 제안', fmtMD(cur.at) + ' 등록', cur.from && '내 기록에서 가져온 자료'].filter(Boolean).join(' · ') }}</p>
          </div>
          <div class="fd-act">
            <button class="btn sm" @click="editing = cur"><Icon n="edit" :s="14" />수정</button>
            <button class="btn sm red" @click="removing = cur"><Icon n="trash" :s="14" />삭제</button>
          </div>
        </div>
        <div class="fd-sum">
          <div><span>정리한 질문</span><b>{{ cur.status === 'analyzing' ? `정리 중 ${cur.progress}%` : `${cur.extracted}개` }}</b></div>
          <div><span>연결</span><b :class="{ mut: !linkText(cur) }">{{ linkText(cur) || '연결 전' }}</b></div>
          <div><span>자료</span><b>{{ fileText(cur) }}</b></div>
        </div>
        <div class="fd-files">
          <div v-for="g in GROUPS" :key="g.k"><span class="fd-cap">{{ g.t }}</span><p v-for="f in cur.files[g.k]" :key="f.name" :title="f.name"><Icon n="file" :s="14" /><em>{{ f.name }}</em><small>{{ f.meta }}</small></p><p v-if="!cur.files[g.k].length" class="none">없음</p></div>
        </div>
        <div class="fd-qa">
          <span class="fd-cap">현장 Q&amp;A</span>
          <p v-for="f in cur.qaFiles" :key="f.name" class="fd-qfile"><Icon n="file" :s="14" />{{ f.name }}<small>{{ f.meta }}</small></p>
          <ol v-if="cur.qa.length">
            <li v-for="(x, i) in cur.qa" :key="i"><b>Q{{ i + 1 }}</b><div><p>{{ x.q }}</p><small v-if="x.bg"><i>배경</i>{{ x.bg }}</small><small v-if="x.a"><i>답변</i>{{ x.a }}</small></div></li>
          </ol>
          <p v-if="!cur.qa.length && !cur.qaFiles.length" class="none">등록한 현장 Q&A가 없습니다. RFP · 제안서에서만 정리합니다.</p>
        </div>
      </section>
    </div>
    <div v-else class="card fd-empty">
      <span class="empi"><Icon n="db" :s="40" /></span>
      <b>등록한 현장데이터가 없습니다.</b>
      <p>예전 제안의 RFP · 제안서와 그때 받은 질문을 등록해 보세요.</p>
      <button class="btn pri" @click="editing = 'new'"><Icon n="plus" :s="15" />데이터 등록</button>
    </div>

    <template #overlay>
      <FieldDataModal v-if="editing" :item="editing === 'new' ? null : editing" @close="editing = null" @save="save" />
      <Confirm v-if="removing" title="현장데이터를 지울까요?" icon="trash" tone="red" danger ok="삭제" cancel="취소" @ok="remove" @cancel="removing = null">
        <p class="fd-cm">'{{ removing.name }}'을(를) 지웁니다.<br>연결된 심사위원에서도 함께 빠집니다.</p>
      </Confirm>
    </template>
  </AppShell>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { store, toast, fmtMD } from '../lib/store'
import { resultText } from '../lib/fieldData'
import AppShell from '../components/AppShell.vue'
import FieldDataModal from '../components/FieldDataModal.vue'
import Confirm from '../components/Confirm.vue'
import Icon from '../components/Icon.vue'

const STEPS = [{ t: '등록' }, { t: '자동 정리' }, { t: '심사위원에 연결' }]
// 진행: 1 등록한 데이터가 있음 → 2 정리가 끝난 데이터가 있음 → 3 심사위원에 연결한 데이터가 있음
const analyzing = computed(() => (store.fieldData || []).some((d) => d.status === 'analyzing'))
const linked = computed(() => (store.fieldData || []).some((d) => linkText(d)))
const flow = computed(() => {
  const xs = store.fieldData || []
  if (!xs.length) return 0
  if (!xs.some((d) => d.status === 'ready')) return 1
  return linked.value ? 3 : 2
})
const GROUPS = [{ k: 'rfp', t: 'RFP' }, { k: 'proposal', t: '제안서' }, { k: 'ref', t: '참고자료' }]
const list = computed(() => [...(store.fieldData || [])].sort((a, b) => b.at - a.at))
const openId = ref(null)
// 알림에서 들어오면(?item=…) 그 데이터를 바로 펼침
const route = useRoute()
watch(() => route.query.item, (v) => { if (v) openId.value = v }, { immediate: true })
const cur = computed(() => list.value.find((d) => d.id === openId.value) || list.value[0])
const editing = ref(null)
const removing = ref(null)
const fileText = (d) => `${GROUPS.reduce((n, g) => n + d.files[g.k].length, 0)}개`
// 연결: 공통(회사 전체 AI 심사위원) · 개별 위원(각 제안의 지금 구성에서 이 데이터를 쓰는 위원 수)
function linkText(d) {
  const common = (store.dataCommon || []).includes(d.id)
  const seats = store.proposals.reduce((n, p) => n + (p.prep?.panel || []).filter((j) => j.data?.includes(d.id)).length, 0)
  return [common && '공통', seats && `위원 ${seats}명`].filter(Boolean).join(' · ')
}
function save(out) {
  store.fieldData ||= []
  const i = store.fieldData.findIndex((x) => x.id === out.id)
  if (i >= 0) store.fieldData.splice(i, 1, out)
  else store.fieldData.push(out)
  editing.value = null
  openId.value = out.id
  toast(i >= 0 ? '현장데이터를 저장했습니다.' : '현장데이터를 등록했습니다. 질문 · 답변을 정리합니다.')
}
function remove() {
  const id = removing.value.id
  store.fieldData = store.fieldData.filter((x) => x.id !== id)
  store.dataCommon = (store.dataCommon || []).filter((x) => x !== id)
  for (const p of store.proposals) for (const j of p.prep?.panel || []) if (j.data) j.data = j.data.filter((x) => x !== id)
  removing.value = null
  toast('현장데이터를 지웠습니다.')
}
</script>

<style scoped>
.fd-flow { position: relative; width: min(460px, 100%); margin: 0 auto 22px }
.fd-track { position: absolute; left: calc(100% / 6); right: calc(100% / 6); top: 13px; height: 3px; border-radius: 2px; background: var(--line2) }
.fd-track i { position: absolute; inset: 0 auto 0 0; width: calc(var(--p) * 100%); border-radius: 2px; background: var(--pri); transition: width .6s cubic-bezier(.4, 0, .2, 1) }
.fd-flow ol { position: relative; list-style: none; margin: 0; padding: 0; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)) }
.fd-flow li { display: flex; flex-direction: column; align-items: center; gap: 6px }
.fd-dot { width: 28px; height: 28px; border-radius: 50%; display: flex; align-items: center; justify-content: center; background: var(--card); border: 2px solid var(--line2); color: var(--ink4); font-size: 12.5px; font-weight: 800; transition: background .3s, border-color .3s, color .3s }
.fd-dot svg { fill: none; stroke: #fff; stroke-width: 2.8; stroke-linecap: round; stroke-linejoin: round }
.fd-dot .spin { width: 14px; height: 14px; border-width: 2px }
.fd-flow li.done .fd-dot { background: var(--pri); border-color: var(--pri) }
.fd-flow li.now .fd-dot { border-color: var(--pri); color: var(--pri) }
.fd-flow b { font-size: 12.5px; font-weight: 700; color: var(--ink3) } .fd-flow li.done b, .fd-flow li.now b { color: var(--ink) }
.fd-wrap { display: grid; grid-template-columns: 340px minmax(0, 1fr); gap: 16px; align-items: start }
.fd-list { list-style: none; margin: 0; padding: 8px; display: flex; flex-direction: column; gap: 2px; position: sticky; top: 16px }
.fd-list li { display: grid; grid-template-columns: 36px minmax(0, 1fr) auto; align-items: center; gap: 10px; padding: 10px; border-radius: 10px; cursor: pointer }
.fd-list li:hover { background: var(--soft) }
.fd-list li.on { background: var(--chip) }
.fd-ic { width: 36px; height: 36px; flex: none; border-radius: 10px; background: var(--chip); color: var(--pri); display: flex; align-items: center; justify-content: center }
.fd-list li.on .fd-ic { background: var(--pri); color: #fff }
.fd-t { min-width: 0; display: flex; flex-direction: column; gap: 2px }
.fd-t b { font-size: 13.5px; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
.fd-t small { font-size: 12px; color: var(--ink3); display: flex; align-items: center; gap: 5px }
.fd-t small.run { color: var(--pri); font-weight: 600 }
.fd-t .spin { width: 12px; height: 12px; border-width: 2px }
.fd-det { padding: 22px 24px; display: flex; flex-direction: column; gap: 20px; min-width: 0 }
.fd-dh { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px }
.fd-dh h2 { margin: 0; font-size: 18px; font-weight: 800; color: var(--ink); display: flex; align-items: center; gap: 8px }
.fd-dh p { margin: 4px 0 0; font-size: 12.5px; color: var(--ink3) }
.fd-sum { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); padding: 14px 0; border-top: 1px solid var(--line); border-bottom: 1px solid var(--line) }
.fd-sum div { display: flex; flex-direction: column; gap: 4px; padding: 0 16px; border-left: 1px solid var(--line) }
.fd-sum div:first-child { border-left: 0; padding-left: 0 }
.fd-sum span { font-size: 12px; font-weight: 600; color: var(--ink3) }
.fd-sum b { font-size: 15px; font-weight: 800; color: var(--ink) }
.fd-sum b.mut { color: var(--ink4) }
.fd-files { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px }
.fd-cap { display: block; margin-bottom: 8px; font-size: 12px; font-weight: 700; color: var(--ink3) }
.fd-files p, .fd-qfile { margin: 0 0 4px; display: flex; align-items: center; gap: 6px; font-size: 13px; color: var(--ink); min-width: 0 }
.fd-files p em { font-style: normal; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap }
.fd-files p small, .fd-qfile small { color: var(--ink3); font-size: 12px; white-space: nowrap }
.none { color: var(--ink4) !important; font-size: 12.5px !important }
.fd-qa ol { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column }
.fd-qa li { display: grid; grid-template-columns: 34px minmax(0, 1fr); gap: 6px; padding: 12px 0; border-top: 1px solid var(--line) }
.fd-qa li:first-child { border-top: 0; padding-top: 2px }
.fd-qa li b { font-size: 12.5px; color: var(--pri) }
.fd-qa li p { margin: 0 0 6px; font-size: 13.5px; font-weight: 700; color: var(--ink); line-height: 1.5 }
.fd-qa li small { display: grid; grid-template-columns: 64px minmax(0, 1fr); font-size: 12.5px; color: var(--ink2); line-height: 1.6 }
.fd-qa li small i { font-style: normal; font-weight: 700; color: var(--ink3) }
.fd-act { display: flex; gap: 6px; flex: none }
.btn.sm { height: 32px; padding: 0 12px; font-size: 12px }
.fd-empty { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 48px 20px; text-align: center }
.fd-empty b { font-size: 16px; color: var(--ink) }
.fd-empty p { margin: 0 0 8px; font-size: 13px; color: var(--ink3) }
.fd-cm { margin: 0 0 18px; text-align: center; font-size: 13.5px; line-height: 1.6; color: var(--ink2) }
@media (max-width: 960px) { .fd-wrap, .fd-files { grid-template-columns: 1fr } .fd-list { position: static } }
</style>
