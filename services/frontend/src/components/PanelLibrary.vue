<!-- 심사위원 구성 불러오기: 기록(이 제안 회차) · 내 구성 · 공유 구성(회사 사람들이 저장한 구성)을 탭으로.
     불러오면 지금 심사위원 설정에 복사됨(원본은 그대로). 내가 만든 구성만 지울 수 있고, 지워도 내 구성에서만 빠짐(공유 구성에는 남음).
     같은 분야 위원은 한 칩으로 묶어 '재무 2'처럼 보여 줌(마우스를 올리면 세부분야 · 직책). -->
<template>
  <Modal title="심사위원 구성 불러오기" :sub="p.name" icon="users" :width="980" body-class="jfix" @close="emit('closeAll')"><!-- X: 설정 창까지 모두 닫기 / 이전: 심사위원 설정으로 -->
    <div class="pl-bar">
      <div class="pl-tabs" role="tablist">
        <button v-for="t in TABS" :key="t.v" role="tab" :disabled="busy" :aria-selected="tab === t.v" :class="{ on: tab === t.v }" @click="tab = t.v">
          <span>{{ t.t }}</span><em>{{ all(t.v).length }}</em>
        </button>
      </div>
      <!-- 검색: 고를 구성이 있을 때만 (기록 탭 · 빈 목록이면 숨김) -->
      <label v-if="tab !== 'history' && all(tab).length" class="pl-q"><Icon n="search" :s="14" /><input v-model="q" :placeholder="tab === 'mine' ? '제안 이름 검색' : '제안 이름 또는 만든 사람 검색'" aria-label="구성 검색" /></label>
      <span v-else class="pl-qsp" />
      <!-- 고를 기록이 없으면 정렬도 숨김 -->
      <div v-if="all(tab).length" class="pl-sort"><SelectBox v-model="sort" :options="SORTS" /></div>
    </div>

    <div class="pl-list">
      <div v-for="k in list" :key="k.id" class="pl-row">
        <div class="pl-top">
          <span v-if="k.mode" class="pl-badge" :class="k.mode">{{ MODES[k.mode].label }}</span>
          <b>{{ k.mode ? `${k.seq}회차` : k.name }}</b>
          <!-- 내 구성: 날짜 · 인원만 / 공유 구성: 만든 사람도 -->
          <small>{{ tab === 'shared' ? `${k.ownerName} · ` : '' }}{{ fmtMD(k.at) }} · {{ size(k) }}인</small>
          <span class="pl-act">
            <button v-if="p.live && k.mine" class="btn sm" :disabled="busy" @click="changeSharing(k)">{{ k.shared ? '공유 해제' : '공유' }}</button>
            <button v-if="!k.mode && (p.live ? k.mine && tab === 'mine' : k.ownerEmail === store.user?.email)" :disabled="busy" class="pl-del" :aria-label="`${k.name} 지우기`" @click="dropping = dropping === k.id ? null : k.id"><Icon n="x" :s="15" /></button>
            <button class="btn sm pri" :disabled="busy" @click="load(k)">불러오기</button>
          </span>
        </div>
        <!-- 지우기 확인: 화면 전체 창 대신 그 줄 안에 작게 -->
        <div v-if="dropping === k.id" class="pl-warn"><span>'{{ k.name }}'을(를) 내 구성에서 지울까요? {{ k.shared || !p.live ? '공유 중인 구성은 공유 목록에 남습니다.' : '' }}</span>
          <button class="btn sm" @click="dropping = null">취소</button><button class="btn sm redf" :disabled="busy" @click="drop(k)">지우기</button></div>
        <!-- 분야별로 묶은 위원: 얼굴(겹쳐서) · 분야 · 인원 · 우호도 점 -->
        <ul v-if="k.panel" class="pl-js">
          <li v-for="g in byField(k.panel)" :key="g.key" :title="g.members.map((j) => `${j.sub} · ${j.rank} · ${affinityOf(j).k}`).join('\n')">
            <span class="pl-fs"><span v-for="(j, i) in g.members.slice(0, 3)" :key="i" class="pl-f" v-html="faceSvg(j)" /></span>
            <span class="pl-t"><b>{{ g.key }}</b><small v-if="g.members.length > 1">{{ g.members.length }}</small></span>
            <span class="pl-dots"><i v-for="(j, i) in g.members" :key="i" :class="affinityOf(j).key" /></span>
          </li>
        </ul>
      </div>
      <p v-if="tab !== 'history' && listError" role="alert">{{ listError }} <button @click="refresh">다시 시도</button></p>
      <p v-else-if="busy && !list.length">불러오는 중…</p>
      <div v-else-if="!list.length" class="pl-none">
        <!-- 비어 있음: 로고 + 빈 기록지(기록) / 빈 폴더(내 구성 · 공유 구성) -->
        <EmptyArt v-if="!q.trim()" />
        <b>{{ q.trim() ? `'${q.trim()}'에 맞는 구성이 없습니다.` : EMPTY[tab] }}</b>
        <p v-if="!q.trim() && tab === 'mine'">심사위원 설정에서 '구성 저장'을 누르면 여기에 모입니다.</p>
      </div>
    </div>
    <template #foot>
      <button class="btn" style="margin-left:auto" @click="emit('close')">이전</button>
    </template>
  </Modal>
</template>

<script setup>
import { computed, onBeforeUnmount, ref } from 'vue'
import { fmtMD, libraryFor, deleteFromLibrary, store, toast, sessLabel } from '../lib/store'
import { projects as projectApi } from '../lib/api'
import { personaPresets } from '../lib/personaPresets'
import { seatFromServer } from '../lib/livePanel'
import { MODES, affinityOf, faceSvg } from '../lib/panel'
import Modal from './Modal.vue'
import SelectBox from './SelectBox.vue'
import Icon from './Icon.vue'
import EmptyArt from './EmptyArt.vue'

const props = defineProps({ p: Object })
const emit = defineEmits(['close', 'closeAll', 'load'])
const TABS = [{ v: 'history', t: '기록' }, { v: 'mine', t: '내 구성' }, { v: 'shared', t: '공유 구성' }]
const SORTS = [{ v: 'recent', t: '최근 순' }, { v: 'name', t: '제안 이름 순' }, { v: 'size', t: '인원 많은 순' }]
const EMPTY = { history: '아직 심사 기록이 없습니다.', mine: '저장한 구성이 없습니다.', shared: '공유된 구성이 없습니다.' }
const tab = ref((props.p.live ? props.p.sessionCount > 0 : props.p.sessions?.length) ? 'history' : 'shared')
const q = ref('')
const sort = ref('recent')
const dropping = ref(null)
// 이 제안 기록: 회차마다 한 줄(연습 3회차 · 실전 1회차 …). 숫자 = 이 제안에서 한 회차 수
// 실서버: 제안 목록에 회차가 안 오므로 종합 API(dashboard-overview)의 회차별 참여 위원으로 채움
const liveHistory = ref([])
if (props.p.live && props.p.sessionCount > 0) {
  projectApi.dashboardOverview(props.p.id).then((data) => {
    liveHistory.value = (data?.sessions || []).map((x) => {
      const joined = new Set((x.participantPersonaIds || []).map(String))
      const seats = (x.personas || []).map(seatFromServer)
      const mode = String(x.mode).toUpperCase() === 'REAL' ? 'real' : 'practice'
      const seq = Number(x.roundNumber) || 1
      return {
        id: 's' + x.sessionId, mode, seq, from: `${MODES[mode].label} ${seq}회차`,
        at: Date.parse(x.startedAt || x.completedAt || x.endedAt) || 0,
        panel: joined.size ? seats.filter((j) => joined.has(String(j.personaId))) : seats,
      }
    }).filter((k) => k.panel.length)
  }).catch(() => toast('지난 회차 구성을 불러오지 못했습니다.'))
}
const history = computed(() => props.p.live ? liveHistory.value : (props.p.sessions || []).map((s) => ({ id: 's' + s.no, mode: s.mode || 'practice', seq: s.seq || s.no, from: sessLabel(s), at: s.at, panel: s.setup?.full || s.setup?.panel || [] })).filter((k) => k.panel.length))
const presets = ref({ mine: [], shared: [] })
const busy = ref(false)
const listError = ref('')
let active = true
onBeforeUnmount(() => { active = false })
async function refresh() {
  busy.value = true
  listError.value = ''
  try {
    const [mine, shared] = await Promise.all(['mine', 'shared'].map(scope => personaPresets.list(scope)))
    const rows = list => list.map(({ id, name, ownerName, mine, shared, createdAt, memberCount }) =>
      ({ id, name, ownerName, mine, shared, at: Date.parse(createdAt), memberCount }))
    presets.value = { mine: rows(mine), shared: rows(shared) }
  } catch (error) { presets.value = { mine: [], shared: [] }; listError.value = error.message }
  finally { busy.value = false }
}
if (props.p.live) refresh()
async function load(k) {
  if (!props.p.live || k.mode) { emit('load', k); return }
  if (busy.value) return
  busy.value = true
  try {
    const detail = await personaPresets.detail(k.id)
    if (active) emit('load', detail)
  } catch (error) { toast(error.message) }
  finally { busy.value = false }
}
async function mutate(action) {
  if (busy.value) return
  busy.value = true
  try { await action(); await refresh() }
  catch (error) { toast(error.message) }
  finally { busy.value = false; dropping.value = null }
}
const changeSharing = k => mutate(() => personaPresets.sharing(k.id, !k.shared))
const size = k => k.memberCount ?? k.panel.length
const all = (t) => (t === 'history' ? history.value : props.p.live ? presets.value[t] : libraryFor(t))
// 내 구성: 이름으로만 / 공유 구성: 이름 또는 만든 사람
const hit = (k) => {
  const w = q.value.trim()
  if (!w || tab.value === 'history') return true
  return [k.projectName, k.name, tab.value === 'shared' && k.ownerName].filter(Boolean).some((x) => x.includes(w))
}
// 제안 이름 순: 기록은 이 제안이라 회차 순, 저장한 구성은 저장한 제안 이름(없으면 구성 이름)
const title = (k) => (k.mode ? k.from : k.projectName || k.name) || ''
const ORDER = {
  recent: (a, b) => b.at - a.at,
  name: (a, b) => title(a).localeCompare(title(b), 'ko'),
  size: (a, b) => size(b) - size(a) || b.at - a.at,
}
const list = computed(() => all(tab.value).filter(hit).sort(ORDER[sort.value]))
// 같은 분야끼리 묶음(처음 나온 순서)
function byField(panel) {
  const out = []
  for (const j of panel) {
    const g = out.find((x) => x.key === j.key)
    if (g) g.members.push(j)
    else out.push({ key: j.key, members: [j] })
  }
  return out
}
function drop(k) {
  if (props.p.live) return mutate(() => personaPresets.hide(k.id))
  deleteFromLibrary(k.id)
  dropping.value = null
  toast(`'${k.name}' 구성을 내 구성에서 지웠습니다.`)
}
</script>

<style scoped>
.pl-bar { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-bottom: 14px }
.pl-tabs { display: flex; gap: 2px; padding: 3px; border-radius: 10px; background: var(--seg) }
.pl-tabs button { height: 32px; padding: 0 12px; border: 0; border-radius: 8px; background: none; font: inherit; font-size: 13px; font-weight: 600; line-height: 1; color: var(--ink3); cursor: pointer; display: inline-flex; align-items: center; gap: 6px }
.pl-tabs button em { font-style: normal; font-size: 11px; font-weight: 700; color: var(--ink4); font-variant-numeric: tabular-nums }
.pl-tabs button.on { background: var(--card); color: var(--ink); box-shadow: 0 1px 2px rgba(20, 10, 60, .12) }
.pl-tabs button.on em { color: var(--chipT) }
.pl-q { margin-left: auto; height: 36px; width: 220px; max-width: 100%; display: flex; align-items: center; gap: 6px; padding: 0 10px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field); color: var(--ink3) }
.pl-q input { flex: 1; min-width: 0; border: 0; background: none; outline: 0; font: inherit; font-size: 13px; color: var(--ink) }
.pl-sort { width: 140px; flex: none }
.pl-qsp { margin-left: auto }
.pl-sort :deep(.sb-btn) { height: 36px }
.pl-list { flex: 1; min-height: 0; overflow-y: auto; scrollbar-gutter: stable; display: flex; flex-direction: column; gap: 8px; padding: 2px }
.pl-row { flex: none; border: 1px solid var(--line); border-radius: 12px; padding: 12px 14px; background: var(--card); display: flex; flex-direction: column; gap: 10px }
.pl-top { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-height: 30px }
.pl-top b { font-size: 14px; line-height: 1.3; color: var(--ink) }
.pl-top small { font-size: 12px; line-height: 1.3; color: var(--ink3) }
/* 배지 · 태그: 글자를 상자 가운데에 (line-height 1 + flex 가운데) */
.pl-badge { display: inline-flex; align-items: center; justify-content: center; height: 20px; padding: 0 8px; border-radius: 6px; font-size: 11px; font-weight: 700; line-height: 1 }
.pl-badge { background: var(--seg); color: var(--ink2); padding-top: 1px } /* 글자를 가운데로(글꼴이 살짝 위에 그려짐) */
.pl-badge.practice { background: var(--chip); color: var(--chipT) }
.pl-badge.real { background: var(--ink); color: var(--card) }
.pl-act { margin-left: auto; display: flex; align-items: center; gap: 4px }
.pl-del { width: 30px; height: 30px; border: 0; border-radius: 8px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.pl-del:hover { background: var(--badBg); color: var(--bad) }
.pl-warn { display: flex; align-items: center; gap: 6px; padding: 8px 10px; border-radius: 8px; background: var(--soft); font-size: 12.5px; color: var(--ink2) }
.pl-warn span { flex: 1; min-width: 0 }
.pl-warn .redf { background: var(--bad); border-color: var(--bad); color: #fff }
.pl-js { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 6px }
.pl-js li { display: flex; align-items: center; gap: 8px; height: 36px; padding: 0 12px 0 5px; border-radius: 20px; background: var(--soft); border: 1px solid var(--line) }
.pl-fs { display: flex }
.pl-f { width: 26px; height: 26px; border-radius: 7px; overflow: hidden; background: var(--seg); flex: none; box-shadow: 0 0 0 2px var(--soft) }
.pl-f + .pl-f { margin-left: -9px } /* 여러 명이면 얼굴을 겹쳐서 */
.pl-f :deep(svg) { width: 100%; height: 100%; display: block }
.pl-t { display: flex; align-items: center; gap: 4px; white-space: nowrap; line-height: 1 }
.pl-t b { font-size: 12.5px; font-weight: 700; color: var(--ink) }
.pl-t small { display: inline-flex; align-items: center; justify-content: center; min-width: 16px; height: 16px; padding: 1px 4px 0; border-radius: 8px; background: var(--chip); color: var(--chipT); font-size: 10.5px; font-weight: 700; font-variant-numeric: tabular-nums }
/* 우호도는 색 점으로만 (우호 초록 · 중립 회색 · 공격 빨강), 사람 수만큼 */
.pl-dots { display: flex; gap: 3px }
.pl-dots i { width: 7px; height: 7px; border-radius: 50%; background: var(--ink4) }
.pl-dots i.friendly { background: var(--ok) } .pl-dots i.hostile { background: var(--bad) }
.pl-none { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; padding: 40px 0; text-align: center; color: var(--ink3) }
.pl-none b { font-size: 14px; color: var(--ink2) }
.pl-none p { margin: 0; font-size: 12.5px }
.btn.sm { height: 30px; padding: 0 12px; font-size: 12px }

@media screen and (max-width: 719px) {
  .pl-tabs { flex-wrap: wrap }
  .pl-act { margin-left: auto; flex-wrap: wrap } /* 불러오기 버튼은 줄마다 오른쪽 끝 같은 자리 */
  .pl-q { flex: 1 1 160px; width: auto; margin-left: 0 } /* 검색 · 정렬을 한 줄에 */
  .pl-sort { width: 104px; min-width: 0; flex: none }
  .pl-list { scrollbar-gutter: auto }
}
</style>
