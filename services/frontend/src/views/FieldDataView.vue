<!-- 현장데이터: 등록한 현장 Q&A를 목록에서 확인하고 삭제한다. 목업 · 백엔드 연결 모드 모두 같은 모양 (PR #148)
     심사위원 연결은 심사위원 설정에서 위원마다 같은 분야 자료 한 건 (공통 연결 없음). 제안이 없어도 등록할 수 있음 -->
<template>
  <AppShell :side="false" nav="현장데이터">
    <div class="mh">
      <div>
        <h1>현장데이터</h1>
        <p>현장에서 받은 질문과 답변을 분야별로 등록해 두면, 같은 분야 AI 심사위원이 질문을 만들 때 참고합니다.</p>
      </div>
      <div class="mhr"><button class="btn pri" :disabled="listLoading" @click="editing = 'new'"><Icon n="plus" :s="15" />현장데이터 등록</button></div>
    </div>

    <!-- 왼쪽 목록(고정 폭) · 오른쪽 고른 데이터 자세히 -->
    <div v-if="listLoading || listError" class="card fd-empty" role="status">
      <p>{{ listLoading ? '현장데이터를 불러오는 중입니다.' : listError }}</p>
      <button v-if="listError && !listLoading" type="button" class="btn" @click="loadList">다시 시도</button>
    </div>
    <div v-else-if="list.length" class="fd-wrap">
      <div class="card fd-lw">
      <!-- 정렬: 자료가 둘 이상일 때만 -->
      <div v-if="list.length > 1" class="fd-sort"><span>{{ list.length }}개</span><SelectBox v-model="sort" :options="SORT_OPTS" /></div>
      <ul class="fd-list">
        <li v-for="d in list" :key="d.id" :class="{ on: cur?.id === d.id }" @click="openId = d.id">
          <span class="fd-ic"><Icon n="db" :s="17" /></span>
          <div class="fd-t">
            <b>{{ d.name }}</b>
            <small>{{ fmtMD(d.at) }} · 질문 {{ d.extracted }}개</small>
          </div>
          <span class="bdg" :class="{ ok: d.result === 'win', bad: d.result === 'lose' }">{{ RESULT_TEXT[d.result || 'unknown'] }}</span>
        </li>
      </ul>
      </div>
      <section v-if="cur" class="card fd-det">
        <div class="fd-dh">
          <h2>{{ cur.name }}</h2>

          <div class="fd-act">
            <button class="fd-ib" aria-label="기본 정보 수정" title="기본 정보 수정" @click="openEdit('info')"><Icon n="edit" :s="15" /></button>
            <button class="fd-ib r" aria-label="삭제" title="삭제" @click="removing = cur"><Icon n="x" :s="16" /></button>
          </div>
        </div>

        <div class="fd-sum">
          <div><span>질문</span><b>{{ cur.extracted }}개</b></div>
          <div><span>분야</span><b :class="{ mut: !fieldNames(cur) }">{{ fieldNames(cur) || '-' }}</b></div>
          <div><span>제안 결과</span><b class="res" :class="cur.result || 'unknown'">{{ RESULT_TEXT[cur.result || 'unknown'] }}</b></div>
          <div><span>연결된 위원</span><b :class="{ mut: !linkedSeats }">{{ linkedSeats ? `${linkedSeats}인` : '없음' }}</b></div>
        </div>
        <div class="fd-qa">
          <!-- 제목 줄: 왼쪽 '현장 Q&A', 오른쪽 '질문 추가' -->
          <div class="fd-qh">
            <span class="fd-cap">현장 Q&amp;A</span>
            <button v-if="LIVE" type="button" class="btn sm" :disabled="saving || detailLoading || !detail || qa.length >= 24" @click="openEdit('qa')"><Icon n="plus" :s="13" />질문 추가</button>
          </div>
          <p v-if="detailLoading" class="none" role="status">질문을 불러오는 중입니다.</p>
          <div v-else-if="detailError" role="status"><p>{{ detailError }}</p><button class="btn sm" @click="detailRetry++">다시 시도</button></div>
          <ol v-else-if="qa.length">

            <li v-for="(x, i) in qa" :key="x.id ?? i"><b>Q{{ i + 1 }}</b><div><p>{{ x.q }}</p><small v-if="x.field"><i>분야</i>{{ x.field }}</small><small v-if="x.src"><i>출처</i>{{ x.src }}</small><small v-if="x.a"><i>답변</i>{{ x.a }}</small></div>
              <span class="fd-qact"><button class="fd-ib" :aria-label="`질문 ${i + 1} 수정`" @click="openEdit('qa', i)"><Icon n="edit" :s="14" /></button><button class="fd-ib r" :aria-label="`질문 ${i + 1} 빼기`" :disabled="saving || qa.length < 2" @click="dropQa(i)"><Icon n="x" :s="15" /></button></span>
            </li>
          </ol>
          <p v-else class="none">등록한 현장 Q&amp;A가 없습니다.</p>
        </div>
      </section>
    </div>
    <!-- 비어 있음: 로고 그림 + 안내 (등록 버튼은 우측 위 하나만) -->
    <div v-else class="fd-empty bare"><!-- 비어 있을 때는 큰 흰 상자 없이 배경 위에 가운데 -->
      <EmptyArt />
      <b>등록한 현장데이터가 없습니다.</b>
      <p>실제 심사나 발표 리허설에서 받은 질문을 등록해 보세요.</p>
    </div>

    <template #overlay>
      <FieldDataModal v-if="editing" :item="editing === 'new' ? null : editing.item" :mode="editing === 'new' ? 'new' : editing.mode" :qa-index="editing.qaIndex" :names="otherNames" :busy="saving" @close="editing = null" @save="save" />
      <Confirm v-if="removing" title="현장데이터를 지울까요?" icon="trash" tone="red" danger :ok="deleting ? undefined : '삭제'" :cancel="deleting ? undefined : '취소'" :dismissable="!deleting" @ok="remove" @cancel="removing = null">
        <p class="fd-cm">'{{ removing.name }}'을(를) 지웁니다.<br>연결된 심사위원에서도 함께 빠집니다.<br>내 정보 &gt; 삭제 내역에서 되돌릴 수 있습니다.</p>
      </Confirm>
    </template>
  </AppShell>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, toast, fmtMD, trashFieldData } from '../lib/store'
import { fieldDataRow, mockFieldData, recountFieldData, RESULT_TEXT } from '../lib/fieldData'
import { fieldData } from '../lib/api'
import { LIVE } from '../lib/mode'
import { personaOptionsData, prefetchPersonaOptions } from '../lib/personaOptions'
import AppShell from '../components/AppShell.vue'
import FieldDataModal from '../components/FieldDataModal.vue'
import Confirm from '../components/Confirm.vue'
import Icon from '../components/Icon.vue'
import EmptyArt from '../components/EmptyArt.vue'
import SelectBox from '../components/SelectBox.vue'

const serverRows = ref([])
// 정렬: 최근 등록순(기본) · 이름순 · 질문 많은 순
const SORT_OPTS = [{ v: 'recent', t: '최근 등록순' }, { v: 'name', t: '이름순' }, { v: 'many', t: '질문 많은 순' }]
const sort = ref('recent')
const SORT_FN = { recent: (a, b) => b.at - a.at, name: (a, b) => a.name.localeCompare(b.name, 'ko'), many: (a, b) => b.extracted - a.extracted || b.at - a.at }
const list = computed(() => [...(LIVE ? serverRows.value : store.fieldData || [])].sort(SORT_FN[sort.value]))
const openId = ref(null)
// 알림에서 들어오면(?item=…) 그 데이터를 바로 펼침
const route = useRoute()
watch(() => route.query.item, (v) => { if (v) openId.value = v }, { immediate: true })
const cur = computed(() => list.value.find((d) => d.id === openId.value) || list.value[0])
const editing = ref(null)
// 이름 중복 막기: 등록은 모든 자료, 수정은 지금 자료 빼고
const otherNames = computed(() => list.value.filter((x) => editing.value === 'new' || String(x.id) !== String(editing.value?.item?.id)).map((x) => x.name))
const removing = ref(null)
const saving = ref(false)
const deleting = ref(false)
const listLoading = ref(LIVE)
const listError = ref('')
const detail = ref(null)
const detailError = ref('')
const detailLoading = ref(false)
const detailRetry = ref(0)
const SRC = { REVIEW: '실제 심사', REHEARSAL: '발표 리허설' }
const qa = computed(() => LIVE ? (detail.value?.qaItems || []).map(item => ({
  id: item.fieldQuestionId, personaFieldId: item.personaFieldId, q: item.question, a: item.answer, sourceType: item.sourceType, src: SRC[item.sourceType] || '',
  field: `${personaOptionsData()?.fields?.find(field => field.code === item.fieldCode)?.name ?? item.fieldCode} 위원`,
})) : (cur.value?.qa || []).map((x) => ({ ...x, field: x.field ? `${x.field} 위원` : '', src: SRC[x.sourceType] || '' })))
// 자료의 분야 이름들 (백엔드는 분야 id → 이름, 목업은 이름 그대로)
function fieldNames(d) {
  const ids = d?.personaFieldIds || []
  if (!LIVE) return ids.filter(Boolean).map((x) => `${x} 위원`).join(' · ')
  const rows = personaOptionsData()?.fields || []
  return ids.map((id) => rows.find((f) => String(f.id) === String(id))?.name).filter(Boolean).map((x) => `${x} 위원`).join(' · ')
}

async function loadList() {
  listLoading.value = true
  listError.value = ''
  try {
    serverRows.value = (await fieldData.list()).map(fieldDataRow)
  } catch (error) {
    listError.value = error.message || '현장데이터를 불러오지 못했습니다.'
  } finally {
    listLoading.value = false
  }
}
// 분야 이름(코드 → '사업' 등)은 심사위원 선택지에서 옴: 이 화면으로 바로 들어와도 받아 두기
onMounted(() => { if (LIVE) { loadList(); Promise.resolve(prefetchPersonaOptions()).catch(() => {}) } })
watch([() => cur.value?.id, detailRetry], async ([id], _, onCleanup) => {
  if (!LIVE) return
  detail.value = null
  detailError.value = ''
  detailLoading.value = !!id
  if (!id) return
  let current = true
  onCleanup(() => { current = false })
  try {
    const result = await fieldData.detail(id)
    if (current) detail.value = result
  } catch (error) {
    if (current) detailError.value = error.message || '질문을 불러오지 못했습니다.'
  } finally {
    if (current) detailLoading.value = false
  }
})
function applyDetail(data) {
  const row = fieldDataRow(data.summary)
  const index = serverRows.value.findIndex(item => item.id === row.id)
  if (index < 0) serverRows.value.unshift(row)
  else serverRows.value.splice(index, 1, row)
  if (cur.value?.id === row.id) detail.value = data
  return row.id
}

async function save(out) {
  if (LIVE) {
    if (saving.value) return
    saving.value = true
    const target = editing.value
    try {
      let data
      if (target === 'new') data = await fieldData.create(out)
      else if (out.info) data = await fieldData.update(target.item.id, {
        title: out.info.title, result: out.info.result.toUpperCase(),
      })
      else if (target.qaIndex == null) data = await fieldData.addQuestion(target.item.id, out.qa)
      else {
        const { personaFieldId, question, answer } = out.qa
        const original = target.item.qa[target.qaIndex]
        const patch = {}
        if (personaFieldId !== original.personaFieldId) patch.personaFieldId = personaFieldId
        if (question !== original.q) patch.question = question
        if (answer !== (original.a?.trim() || null)) patch.answer = answer
        if (Object.keys(patch).length === 0) {
          editing.value = null
          return
        }
        data = await fieldData.updateQuestion(target.item.id, target.questionId, patch)
      }
      const id = applyDetail(data)
      if (target === 'new') openId.value = id
      editing.value = null
      if (listError.value) await loadList()
      toast(target === 'new' ? '현장데이터를 등록했습니다.' : '현장데이터를 저장했습니다.')
    } catch (error) {
      toast(error.message || '현장데이터를 저장하지 못했습니다.')
    } finally {
      saving.value = false
    }
    return
  }
  // 목업: 백엔드와 같은 모양으로 저장
  if (editing.value !== 'new') {
    const d = store.fieldData.find((x) => x.id === editing.value.item.id)
    if (out.info) {
      Object.assign(d, { name: out.info.title, sourceProjectId: out.info.sourceProjectId, result: out.info.result })
      // 기본 정보 수정 창에서 새로 추가한 질문
      for (const x of out.added || []) d.qa.push({ q: x.question, a: x.answer || '', field: x.personaFieldId, sourceType: x.sourceType })
      recountFieldData(d)
    } else {
      const q = { q: out.qa.question, a: out.qa.answer || '', field: out.qa.personaFieldId, sourceType: out.qa.sourceType }
      if (out.qaIndex == null) d.qa.push(q)
      else d.qa.splice(out.qaIndex, 1, q)
      recountFieldData(d)
      unlinkGone(d)
    }
    editing.value = null
    return toast(out.info ? (out.added?.length ? `기본 정보를 수정하고 질문 ${out.added.length}개를 추가했습니다.` : '기본 정보를 수정했습니다.') : '질문을 수정했습니다.')
  }
  const row = mockFieldData(out)
  store.fieldData = [row, ...(store.fieldData || [])]
  editing.value = null
  openId.value = row.id
  toast('현장데이터를 등록했습니다.')
}
// 수정 창 열기: 'info' 기본 정보 · 'qa' 질문 하나(i 없으면 새 질문)
function openEdit(mode, i) {
  const item = LIVE ? { ...cur.value, qa: qa.value } : cur.value
  editing.value = { mode, item, qaIndex: i, questionId: qa.value[i]?.id }
}
// 실제로 연결된 서로 다른 위원 수는 서버 응답에서 받는다.
const linkedSeats = computed(() => LIVE ? detail.value?.linkedPersonaCount ?? 0
  : store.proposals.reduce((n, p) => n + (p.prep?.panel || []).filter((j) => j.data?.includes(cur.value?.id)).length, 0))
async function dropQa(i) {
  if (LIVE) {
    if (saving.value || qa.value.length < 2) return
    saving.value = true
    const id = cur.value.id
    try {
      await fieldData.removeQuestion(id, qa.value[i].id)
      applyDetail(await fieldData.detail(id))
      toast('질문을 뺐습니다.')
    } catch (error) {
      toast(error.message || '질문을 삭제하지 못했습니다.')
    } finally {
      saving.value = false
    }
    return
  }
  const d = store.fieldData.find((x) => x.id === cur.value.id)
  if (!d || d.qa.length < 2) return
  d.qa.splice(i, 1)
  recountFieldData(d)
  unlinkGone(d)
  toast('질문을 뺐습니다.')
}
// 분야가 더는 없는 위원의 연결은 뺌
function unlinkGone(d) {
  for (const p of store.proposals) for (const j of p.prep?.panel || []) if (j.data?.includes(d.id) && !d.personaFieldIds.includes(j.key)) j.data = []
}
async function remove() {
  const id = removing.value.id
  if (LIVE) {
    if (deleting.value) return
    deleting.value = true
    try {
      await fieldData.remove(id)
      serverRows.value = serverRows.value.filter(row => row.id !== id)
      removing.value = null
      toast('현장데이터를 지웠습니다.')
    } catch (error) {
      toast(error.message || '현장데이터를 지우지 못했습니다.')
    } finally {
      deleting.value = false
    }
    return
  }
  // 목업: 삭제 내역(내 정보)으로 옮김 → 되돌리거나 완전 삭제
  trashFieldData(id)
  removing.value = null
  toast('현장데이터를 삭제 내역으로 옮겼습니다.')
}
// 가이드 '현장데이터 등록 바로가기'(?new=1): 등록 창을 바로 엶
const router = useRouter()
watch(() => route.query.new, (v) => { if (v) { editing.value = 'new'; router.replace({ query: {} }) } }, { immediate: true })
</script>

<style scoped>
.fd-wrap { display: grid; grid-template-columns: 340px minmax(0, 1fr); gap: 16px; align-items: start }
.fd-lw { padding: 0; position: sticky; top: 16px; overflow: hidden }
.fd-sort { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 12px 10px 16px; border-bottom: 1px solid var(--line) }
.fd-sort > span { font-size: 12.5px; font-weight: 600; color: var(--ink3) }
.fd-sort :deep(.sb-btn) { width: 132px; height: 32px; font-size: 12.5px; line-height: 1 }
.fd-sort :deep(.sb-btn span) { line-height: 1; padding-top: 1px } /* 글자가 위로 떠 보이지 않게 가운데 */
.fd-list { list-style: none; margin: 0; padding: 8px; display: flex; flex-direction: column; gap: 2px }
.fd-list li { display: grid; grid-template-columns: 36px minmax(0, 1fr) auto; align-items: center; gap: 10px; padding: 10px; border-radius: 10px; cursor: pointer }
.fd-list li:hover { background: var(--soft) }
.fd-list li.on { background: var(--chip) }
.fd-ic { width: 36px; height: 36px; flex: none; border-radius: 10px; background: var(--chip); color: var(--pri); display: flex; align-items: center; justify-content: center }
.fd-list li.on .fd-ic { background: var(--pri); color: #fff }
.fd-t { min-width: 0; display: flex; flex-direction: column; gap: 2px }
.fd-t b { font-size: 13.5px; color: var(--ink); line-height: 1.4; word-break: keep-all; overflow-wrap: anywhere } /* 긴 이름은 줄바꿈 (잘리지 않게) */
.fd-t small { font-size: 12px; color: var(--ink3); display: flex; align-items: center; gap: 5px }
.fd-det { padding: 22px 24px; display: flex; flex-direction: column; gap: 20px; min-width: 0 }
.fd-dh { display: flex; align-items: flex-start; justify-content: space-between; gap: 16px }
.fd-dh h2 { margin: 0; font-size: 18px; font-weight: 800; color: var(--ink); display: flex; align-items: center; gap: 8px }
.fd-sum { display: grid; grid-template-columns: 100px minmax(0, 1fr) 110px 110px; padding: 14px 0; border-top: 1px solid var(--line); border-bottom: 1px solid var(--line) }
.fd-sum div { display: flex; flex-direction: column; gap: 4px; padding: 0 16px; border-left: 1px solid var(--line) }
.fd-sum div:first-child { border-left: 0; padding-left: 0 }
.fd-sum span { font-size: 12px; font-weight: 600; color: var(--ink3) }
.fd-sum b { font-size: 15px; font-weight: 800; color: var(--ink) }
.fd-sum b.mut { color: var(--ink4) }
.fd-sum.two { grid-template-columns: 110px minmax(0, 1fr) }
.fd-sum b.res.win { color: var(--ok) } .fd-sum b.res.lose { color: var(--bad) } .fd-sum b.res.unknown { color: var(--ink3) } /* 제안 결과: 수주 초록 · 탈락 빨강 · 모름 회색 */
.fd-sum b small { font-size: 12px; font-weight: 600; color: var(--ink3); margin-left: 2px }
.fd-qh { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 10px }
.fd-cap { display: block; font-size: 15px; font-weight: 700; color: var(--ink2) }
.none { color: var(--ink4) !important; font-size: 12.5px !important }
.fd-qa ol { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column }
.fd-qa li { display: grid; grid-template-columns: 34px minmax(0, 1fr) auto; gap: 6px; padding: 12px 0; border-top: 1px solid var(--line) }
.fd-qa li:first-child { border-top: 0; padding-top: 2px }
.fd-qa li b { font-size: 12.5px; color: var(--pri) }
.fd-qa li p { margin: 0 0 6px; font-size: 13.5px; font-weight: 700; color: var(--ink); line-height: 1.5 }
.fd-qa li small { display: grid; grid-template-columns: 64px minmax(0, 1fr); font-size: 12.5px; color: var(--ink2); line-height: 1.6 }
.fd-qa li small i { font-style: normal; font-weight: 700; color: var(--ink3) }
.fd-act { display: flex; gap: 2px; flex: none }
.fd-qact { display: flex; gap: 2px; align-self: start }
.fd-ib:disabled { opacity: .3; cursor: default; background: none !important; color: var(--ink3) !important }
.fd-ib { width: 30px; height: 30px; border: 0; border-radius: 8px; background: transparent; color: var(--ink3); cursor: pointer; display: inline-flex; align-items: center; justify-content: center }
.fd-ib:hover { background: var(--seg); color: var(--ink) }
.fd-ib.r:hover { color: var(--bad); background: var(--badBg) }
.btn.sm { height: 32px; padding: 0 12px; font-size: 12px }
.fd-empty { display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 48px 20px; text-align: center }
.fd-empty.bare { min-height: calc(var(--fullH) - 90px); justify-content: center; padding: 0 20px }
.fd-empty b { font-size: 16px; color: var(--ink) }
.fd-empty p { margin: 0 0 8px; font-size: 13px; color: var(--ink3) }
.fd-cm { margin: 0 0 18px; text-align: center; font-size: 13.5px; line-height: 1.6; color: var(--ink2) }
@media (max-width: 960px) { .fd-wrap { grid-template-columns: minmax(0, 1fr) } .fd-list, .fd-lw { position: static } } /* 한 줄로 쌓이면 목록이 위에 붙어 있지 않게 (상세가 목록을 덮음) */

@media screen and (max-width: 719px) {
  .fd-wrap { grid-template-columns: minmax(0, 1fr) }
  .fd-sum, .fd-sum.two { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 14px 0 }
  .fd-sum div:nth-child(odd) { border-left: 0; padding-left: 0 } /* 두 칸씩 줄 바꿈: 줄마다 왼쪽 칸은 선 · 여백 없이 (질문 아래 제안 결과가 같은 자리에) */
  .fd-qa li { grid-template-columns: minmax(0, 1fr) auto }
  .fd-qa li small { grid-column: 1 / -1 }
}
</style>
