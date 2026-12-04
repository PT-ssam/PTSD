<!-- 일정: Astryx Calendar 모양(가운데 정렬 달력, 오늘은 동그라미, 이전 · 다음 달 날짜는 흐리게)을 넓게 펼친 월간 달력.
     발표일은 제안에서 자동으로, 나머지는 직접 넣습니다. 여러 날에 걸친 기간도 됩니다.
     데이터는 calendarApi로 보는 달 앞뒤 2달씩 미리 받아 둡니다. -->
<template>
  <AppShell nav="일정" :side="false" @add="openAdd()">
    <div class="cl">
      <section class="cl-box">
        <header class="cl-hd">
          <button class="cl-nav" aria-label="이전 달" @click="shift(-1)"><Icon n="right" :s="16" style="transform:rotate(180deg)" /></button>
          <b>{{ view.y }}년 {{ view.m + 1 }}월</b>
          <button class="cl-nav" aria-label="다음 달" @click="shift(1)"><Icon n="right" :s="16" /></button>
          <button class="btn sm cl-today" @click="goToday">오늘</button>
          <button v-if="narrow" class="btn sm pri cl-addn" @click="drawer = true"><Icon n="plus" :s="13" />일정 추가</button>
          <!-- 분류: 발표(고정) · 일정(기본) + 사용자가 이름 · 색을 정해 추가한 분류. 직접 만든 분류는 지울 수 있음 -->
          <div class="cl-lg">
            <!-- 항목이 많아도 한 줄로만(넘치면 옆으로 밀어 봄). 달력 상자 높이에 영향 없음 -->
            <div class="cl-lgs">
              <span v-for="c in allCats" :key="c.id" :style="{ '--k': c.color }"><i />{{ c.name }}</span>
            </div>
            <div class="cl-lgw" @click.stop>
              <button type="button" class="cl-lgb" :class="{ on: catOpen }" aria-label="일정 항목 관리" @click="openCat"><Icon n="plus" :s="13" :w="2.4" /></button>
              <div v-if="catOpen" class="cl-cp">
                <!-- 항목마다: 색 점을 누르면 색 바꾸기 · 이름은 바로 고쳐 쓰기(엔터 · 바깥 누르면 저장) · 직접 만든 항목은 X로 지우기 -->
                <ul>
                  <li v-for="c in allCats" :key="c.id" :style="{ '--k': c.color }">
                    <div class="cl-cpr">
                      <button type="button" class="cl-dot" :class="{ on: colorEdit === c.id }" aria-label="색 바꾸기" @click="colorEdit = colorEdit === c.id ? null : c.id" />
                      <input class="cl-cpt" :value="c.name" maxlength="10" aria-label="이름 고치기" @keyup.enter="$event.target.blur()" @change="renameCat(c, $event.target.value, $event)" />
                      <!-- 범례는 하나 이상 남아야 함: 마지막 하나는 지우기 버튼을 흐리게 -->
                      <button v-if="!c.fixed" type="button" class="cl-cx" :disabled="store.cats.length <= 1" :title="store.cats.length <= 1 ? '범례는 하나 이상 있어야 합니다.' : ''" aria-label="지우기" @click="dropping = dropping?.id === c.id ? null : c; colorEdit = null"><Icon n="x" :s="13" /></button>
                    </div>
                    <!-- 지우기 확인: 화면 전체 창 대신 그 항목 바로 아래 작은 경고 -->
                    <div v-if="dropping?.id === c.id" class="cl-warn">
                      <p><b>'{{ c.name }}'을(를) 지울까요?</b><span>{{ catCount(c.id) ? `이 항목의 일정 ${catCount(c.id)}개도 함께 지워집니다.` : '이 항목으로 넣은 일정은 없습니다.' }}</span></p>
                      <div><button type="button" class="cl-wb" @click="dropping = null">취소</button><button type="button" class="cl-wb red" @click="dropCat(c)">지우기</button></div>
                    </div>
                    <div v-if="colorEdit === c.id" class="cl-sws"><button v-for="col in CAT_COLORS" :key="col" type="button" :class="{ on: c.color === col }" :style="{ background: col }" :aria-label="col" @click="recolor(c, col)" /></div>
                  </li>
                </ul>
                <div class="cl-cpn">
                  <input v-model="nc.name" class="cl-in" placeholder="추가할 항목 (예: 회의)" maxlength="10" @keyup.enter="makeCat" />
                  <div class="cl-sws"><button v-for="col in CAT_COLORS" :key="col" type="button" :class="{ on: nc.color === col }" :style="{ background: col }" :aria-label="col" @click="nc.color = col" /></div>
                  <button type="button" class="btn pri full" :class="{ off: !nc.name.trim() }" :disabled="!nc.name.trim()" @click="makeCat">추가</button>
                </div>
              </div>
            </div>
          </div>
        </header>
        <div class="cl-wd"><span v-for="(d, i) in WEEK" :key="d" :class="{ sun: i === 0 }">{{ d }}</span></div>
        <div class="cl-grid">
          <div v-for="(c, ci) in cells" :key="c.key" class="cl-c" :class="{ out: !c.inMonth, sel: c.key === sel }" @click="pickDay(c.key)">
            <span class="cl-n" :class="{ today: c.key === today, on: c.key === sel }">{{ c.d }}</span>
            <div class="cl-evs">
              <template v-for="(e, n) in c.evs.slice(0, maxEv)" :key="n">
                <span v-if="e" class="cl-ev" :title="e.title" :style="{ '--k': e.color }" :class="[e.kind, { done: e.done }, { l: e.start < c.key && ci % 7, r: e.end > c.key && ci % 7 < 6 }]">{{ e.start === c.key || ci % 7 === 0 ? e.title : '\u00a0' }}</span>
                <span v-else class="cl-gap" />
              </template>
              <span v-if="c.all.length > c.evs.slice(0, maxEv).filter(Boolean).length" class="cl-more">+{{ c.all.length - c.evs.slice(0, maxEv).filter(Boolean).length }}개</span>
            </div>
          </div>
        </div>
      </section>

      <!-- 화면이 좁으면(창 반 나누기 등) 오른쪽 상자는 숨기고, 날짜를 누르거나 '일정 추가'를 누르면 오른쪽에서 밀려 나오는 서랍으로 -->
      <div v-if="narrow && drawer" class="cl-dim" @click="drawer = false" />
      <aside class="cl-side" :class="{ drawer: narrow, open: drawer }">
        <div class="cl-card">
          <div class="cl-dh"><b>{{ dayTitle(sel) }}</b><span v-if="sel === today" class="bdg pri">오늘</span><button v-if="narrow" class="cl-dx" aria-label="닫기" @click="drawer = false"><Icon n="x" :s="18" /></button></div>
          <ul v-if="selEvs.length" class="cl-list">
            <li v-for="e in selEvs" :key="e.id" :class="[e.kind, { done: e.done, editing: editing === e.id }]" :style="{ '--k': e.color }" @click="e.kind === 'pres' ? router.push(`/proposals/${e.pid}/dashboard`) : startEdit(e)">
              <!-- 완료 체크: 발표는 제외, 직접 넣은 일정만 -->
              <button v-if="e.kind === 'ev'" class="cl-chk" :class="{ on: e.done }" :aria-label="e.done ? '완료 취소' : '완료'" @click.stop="done(e, $event)"><Icon n="check" :s="10" :w="3.4" /></button>
              <i v-else />
              <div><b>{{ e.title }}</b><small>{{ [when(e), pname(e)].filter(Boolean).join(' · ') }}</small></div>
              <button v-if="e.kind === 'ev'" class="cl-del" aria-label="삭제" @click.stop="remove(e.id)"><Icon n="x" :s="15" /></button>
            </li>
          </ul>
          <p v-else class="mut cl-none">일정이 없습니다.</p>

          <form class="cl-form" @submit.prevent="add">
            <SelectBox v-model="f.pid" :options="pOpts" />
            <!-- 목록에서 일정을 누르면 이 칸들에 불러와서 고칠 수 있음 -->
            <input v-model="f.title" class="cl-in" :placeholder="editing ? '일정 이름' : '일정 추가'" maxlength="40" />
            <div class="cl-cats"><button v-for="c in store.cats" :key="c.id" type="button" :class="{ on: f.cat === c.id }" :style="{ '--k': c.color }" @click="f.cat = c.id"><i />{{ c.name }}</button></div>
            <div class="cl-when">
              <RangePicker v-model:start="f.start" v-model:end="f.end" />
              <label class="cl-sw"><input v-model="f.allDay" type="checkbox" /><span class="tg" />하루 종일</label>
              <div v-if="!f.allDay" class="cl-times">
                <TimeSelect v-model="f.t1" />
                <span>~</span>
                <TimeSelect v-model="f.t2" />
              </div>
            </div>
            <div v-if="editing" class="cl-edb"><button type="button" class="btn" @click="cancelEdit">취소</button><button class="btn pri" :class="{ off: !f.title.trim() }" :disabled="!f.title.trim()">저장</button></div>
            <button v-else class="btn pri full" :class="{ off: !f.title.trim() }" :disabled="!f.title.trim()">추가</button>
          </form>
        </div>

      </aside>
    </div>
    <!-- 완료 축하: 체크한 동그라미에서 일정 색 · 달력 색 조각이 팡 터짐 (완료로 바꿀 때만) -->
    <Teleport to="body">
      <div v-for="b in bursts" :key="b.id" class="cl-pop" :style="{ left: b.x + 'px', top: b.y + 'px' }" aria-hidden="true">
        <i class="ring" :style="{ borderColor: b.color }" />
        <i v-for="(c, k) in b.bits" :key="k" class="bit" :class="c.s" :style="{ '--dx': c.dx + 'px', '--dy': c.dy + 'px', '--r': c.r + 'deg', background: c.color, animationDelay: c.d + 's' }" />
      </div>
    </Teleport>
  </AppShell>
</template>

<script setup>
import SelectBox from '../components/SelectBox.vue'
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { store, openAdd, dday, fmtDate, ymd, todayYmd, addEvent, updateEvent, deleteEvent, toggleDone, getProposal, toast, addCat, removeCat, catCount, CAT_COLORS } from '../lib/store'
import { loadAround, refresh, monthItems, ymKey } from '../lib/calendarApi'
import AppShell from '../components/AppShell.vue'
import RangePicker from '../components/RangePicker.vue'
import TimeSelect from '../components/TimeSelect.vue'
import Icon from '../components/Icon.vue'

const router = useRouter()
const pOpts = computed(() => [{ v: '', t: '제안 선택' }, ...store.proposals.map((p) => ({ v: p.id, t: p.name }))])
const WEEK = ['일', '월', '화', '수', '목', '금', '토']
const today = todayYmd()
const now = new Date()
const view = reactive({ y: now.getFullYear(), m: now.getMonth() })
// 한 칸에 보이는 일정 수: 칸 높이(화면 높이 · 주 수)에 맞춰 1~3개. 나머지는 '+N개'
const vh = ref(window.innerHeight)
const vw = ref(window.innerWidth)
const onResize = () => { vh.value = window.innerHeight; vw.value = window.innerWidth }
const narrow = computed(() => vw.value <= 1100)
const drawer = ref(false)
function pickDay(k) { sel.value = k; if (narrow.value) drawer.value = true }
onMounted(() => window.addEventListener('resize', onResize))
onBeforeUnmount(() => window.removeEventListener('resize', onResize))
const maxEv = computed(() => {
  const weeks = cells.value.length / 7
  const cellH = (Math.max(480, vh.value - 128) - 52 - 46 - 32) / weeks // 상자 - 안쪽 여백 - 머리 - 요일 줄
  return Math.max(1, Math.min(3, Math.floor((cellH - 40) / 24)))
})
const sel = ref(today)

// 달을 넘길 때마다 앞뒤 2달을 미리 받아 둠 (이미 받은 달은 건너뜀)
refresh().then(() => loadAround(view.y, view.m))
watch(() => [view.y, view.m], () => loadAround(view.y, view.m))

function shift(n) {
  const d = new Date(view.y, view.m + n, 1)
  view.y = d.getFullYear(); view.m = d.getMonth()
}
function goToday() { view.y = now.getFullYear(); view.m = now.getMonth(); sel.value = today }
function jump(date) { const d = new Date(date + 'T00:00:00'); view.y = d.getFullYear(); view.m = d.getMonth(); sel.value = date }

// 그날 걸친 일정: 발표 먼저, 여러 날 일정, 시간 순
const order = (a, b) => (a.kind === 'pres' ? -1 : b.kind === 'pres' ? 1 : 0) || a.start.localeCompare(b.start) || (b.end > b.start) - (a.end > a.start) || (a.t1 || '').localeCompare(b.t1 || '')
function dayItems(key) {
  const list = monthItems(key.slice(0, 7)) || []
  return list.filter((e) => e.start <= key && e.end >= key).sort(order)
}
// 그 달이 걸친 주만큼(보통 5주, 가끔 6주) 보여 줍니다. 달력 높이는 같고, 6주인 달은 한 주씩 조금 낮아집니다.
// 주마다 줄(lane)을 맞춰서 여러 날 일정이 한 줄로 이어지게 합니다.
const cells = computed(() => {
  const first = new Date(view.y, view.m, 1)
  const start = new Date(view.y, view.m, 1 - first.getDay())
  const day = (i) => {
    const d = new Date(start.getFullYear(), start.getMonth(), start.getDate() + i)
    return { key: ymd(d), d: d.getDate(), inMonth: d.getMonth() === view.m }
  }
  const weeks = Math.ceil((first.getDay() + new Date(view.y, view.m + 1, 0).getDate()) / 7)
  const out = Array.from({ length: weeks * 7 }, (_, i) => {
    const c = day(i)
    return { ...c, all: dayItems(c.key), evs: [] }
  })
  for (let w = 0; w < weeks; w++) {
    const week = out.slice(w * 7, w * 7 + 7)
    const lanes = [] // lanes[n] = 그 줄이 차 있는 마지막 칸 번호
    const seen = new Set()
    const items = []
    week.forEach((c, i) => c.all.forEach((e) => { if (!seen.has(e.id)) { seen.add(e.id); items.push({ e, from: i }) } }))
    const span = (x) => week.filter((c) => c.all.includes(x.e)).length
    items.sort((a, b) => a.from - b.from || span(b) - span(a))
    for (const it of items) {
      const to = it.from + span(it) - 1
      let n = lanes.findIndex((last) => last < it.from)
      if (n < 0) n = lanes.length
      lanes[n] = to
      for (let i = it.from; i <= to; i++) week[i].evs[n] = it.e
    }
    for (const c of week) c.evs = Array.from({ length: c.evs.length }, (_, n) => c.evs[n] || null)
  }
  return out
})
const selEvs = computed(() => dayItems(sel.value))
const dayTitle = (k) => { const d = new Date(k + 'T00:00:00'); return `${d.getMonth() + 1}월 ${d.getDate()}일 (${WEEK[d.getDay()]})` }
const shortDay = (k) => { const d = new Date(k + 'T00:00:00'); return `${d.getMonth() + 1}.${d.getDate()} (${WEEK[d.getDay()]})` }
const hm = (t) => t // 24시간 표기 (시간 고르기와 같게)
function when(e) {
  if (e.kind === 'pres') return ''
  const days = e.start === e.end ? '' : `${shortDay(e.start)} ~ ${shortDay(e.end)}`
  const time = e.allDay ? (days ? '' : '하루 종일') : [e.t1 && hm(e.t1), e.t2 && hm(e.t2)].filter(Boolean).join(' ~ ')
  return [days, time].filter(Boolean).join(' · ')
}
const pname = (e) => (e.kind === 'ev' ? getProposal(e.pid)?.name : '')

// 새 일정의 기본 시간: 지금 시각 다음 30분 단위부터 1시간 (예: 14:12 → 14:30~15:30, 23:10 → 23:30~다음 날 00:30)
const pad2 = (n) => String(n).padStart(2, '0')
const hhmm = (min) => `${pad2(Math.floor(min / 60) % 24)}:${pad2(min % 60)}`
const toMin = (t) => { const [h, m] = t.split(':').map(Number); return h * 60 + m }
const addHour = (t) => hhmm(toMin(t) + 60)
const nextDay = (d) => { const x = new Date(d + 'T12:00:00'); x.setDate(x.getDate() + 1); return ymd(x) }
function nextSlot() {
  const d = new Date()
  const m = Math.min(23 * 60 + 30, Math.floor((d.getHours() * 60 + d.getMinutes()) / 30) * 30 + 30)
  return { t1: hhmm(m), t2: hhmm(m + 60) }
}
const f = reactive({ cat: store.cats[0]?.id || '', pid: '', title: '', start: today, end: today, allDay: false, ...nextSlot() })
// 끝 시간은 아무 때나 고를 수 있음. 하루 일정에서 끝이 시작보다 이르거나 같으면 자정을 넘긴 것으로 보고 끝 날짜를 다음 날로
// (예: 23:30~00:30). 다시 끝을 시작보다 늦게 고르면 같은 날로 되돌림.
//   overnight: '자정을 넘긴 하루 일정'으로 다루는 중인지. 기간을 직접 고르면(끝 날짜를 손으로 바꾸면) 꺼짐
//   loading: 폼에 값을 한꺼번에 채우는 동안(일정 열기 · 취소 · 날짜 고르기)은 아래 자동 조정을 멈춤
let overnight = false
let loading = false
let selfEnd = false
const setEnd = (v) => { if (f.end !== v) { selfEnd = true; f.end = v } }
const isOvernight = () => !f.allDay && f.end === nextDay(f.start) && f.t2 <= f.t1
function fixDays() {
  if (f.allDay) return
  if (f.start === f.end && f.t2 <= f.t1) { setEnd(nextDay(f.start)); overnight = true }
  else if (overnight && f.end === nextDay(f.start) && f.t2 > f.t1) { setEnd(f.start); overnight = false }
}
// 폼 채우기: 값을 넣고 나서 지금 값 기준으로 자정 넘김 여부를 다시 판단
async function loadForm(v) {
  loading = true
  Object.assign(f, v)
  await nextTick()
  loading = false
  selfEnd = false
  overnight = isOvernight()
  fixDays()
}
watch(() => f.end, () => { if (loading) return; if (selfEnd) { selfEnd = false; return } overnight = false }) // 끝 날짜를 손으로 바꿈
watch(() => f.t1, (t) => { if (!loading && !f.allDay && ((f.start === f.end && f.t2 <= t) || overnight)) f.t2 = addHour(t) }) // 시작을 바꾸면 끝은 1시간 뒤로
watch(() => [f.t1, f.t2, f.start, f.allDay], () => { if (!loading) fixDays() })
loadForm({})
watch(sel, (k) => {
  // 날짜를 고르면 그 날로. 수정 중이었으면 수정을 취소하고 새 일정 칸으로
  const wasEditing = !!editing.value
  editing.value = null
  loadForm({ start: k, end: k, ...(wasEditing ? { title: '', ...nextSlot() } : {}) })
})
// 일정 수정
const editing = ref(null)
function startEdit(e) {
  const src = store.events.find((x) => x.id === e.id)
  if (!src) return
  editing.value = src.id
  // 끝 시간이 없는 예전 일정은 시작 1시간 뒤로 (하루를 넘긴 일정으로 바뀌지 않게)
  loadForm({ cat: src.cat || '', pid: src.pid || '', title: src.title, start: src.start, end: src.end, allDay: !!src.allDay, ...(src.t1 ? { t1: src.t1, t2: src.t2 || addHour(src.t1) } : nextSlot()) })
}
function cancelEdit() { editing.value = null; loadForm({ title: '', start: sel.value, end: sel.value, ...nextSlot() }) }
async function add() {
  if (!f.title.trim()) return
  if (editing.value) {
    updateEvent(editing.value, { cat: f.cat, pid: f.pid, title: f.title, start: f.start, end: f.end, allDay: f.allDay, t1: f.allDay ? '' : f.t1, t2: f.allDay ? '' : f.t2 })
    editing.value = null
    loadForm({ title: '', ...nextSlot() })
    await refresh()
    return toast('일정을 수정했습니다.')
  }
  addEvent({ cat: f.cat, pid: f.pid, title: f.title, start: f.start, end: f.end, allDay: f.allDay, t1: f.allDay ? '' : f.t1, t2: f.allDay ? '' : f.t2 })
  loadForm({ title: '', ...nextSlot() })
  await refresh()
  toast('일정을 추가했습니다.')
}
async function remove(id) { deleteEvent(id); await refresh() }
// 완료로 바꿀 때 축하 조각 (취소할 때는 없음)
const bursts = ref([])
let bid = 0
function celebrate(el, color) {
  const r = el.getBoundingClientRect()
  const pal = [color, color, ...CAT_COLORS.slice(0, 5), '#7c5cff']
  const bits = Array.from({ length: 16 }, (_, k) => {
    const a = (k / 16) * Math.PI * 2 + Math.random() * 0.3
    const dist = 26 + Math.random() * 26
    return { dx: Math.round(Math.cos(a) * dist), dy: Math.round(Math.sin(a) * dist), r: Math.round(Math.random() * 360), color: pal[k % pal.length], s: k % 3 === 0 ? 'dot' : 'bar', d: Math.random() * 0.06 }
  })
  const b = { id: ++bid, x: r.left + r.width / 2, y: r.top + r.height / 2, color, bits }
  bursts.value = [...bursts.value, b]
  setTimeout(() => { bursts.value = bursts.value.filter((x) => x.id !== b.id) }, 900)
}
async function done(e, ev) {
  const was = e.done
  toggleDone(e.id)
  if (!was && ev?.currentTarget && !matchMedia('(prefers-reduced-motion: reduce)').matches) celebrate(ev.currentTarget, e.color)
  await refresh()
}
// 일정 항목(발표 · 내 일정 · 직접 만든 것) 관리. 같은 색도 쓸 수 있고, 열 때는 아직 안 쓴 색을 먼저 골라 둠
const catOpen = ref(false)
const colorEdit = ref(null)
const pres = computed(() => ({ id: 'pres', fixed: true, ...store.presCat }))
const allCats = computed(() => [pres.value, ...store.cats])
const target = (c) => (c.id === 'pres' ? store.presCat : c)
const nc = reactive({ name: '', color: CAT_COLORS[2] })
function openCat() {
  catOpen.value = !catOpen.value
  colorEdit.value = null
  dropping.value = null
  if (catOpen.value) nc.color = CAT_COLORS.find((col) => !allCats.value.some((c) => c.color === col)) || CAT_COLORS[2]
}
const dup = (name, self) => allCats.value.some((x) => x.id !== self && x.name === name)
async function makeCat() {
  const name = nc.name.trim()
  if (!name) return
  if (dup(name)) return toast(`'${name}'은(는) 이미 있습니다.`)
  const c = addCat(name, nc.color)
  f.cat = c.id
  nc.name = ''
  catOpen.value = false
  toast(`'${c.name}'을(를) 추가했습니다.`)
}
async function renameCat(c, v, ev) {
  const name = v.trim()
  if (!name || name === c.name) { ev.target.value = c.name; return }
  if (dup(name, c.id)) { ev.target.value = c.name; return toast(`'${name}'은(는) 이미 있습니다.`) }
  target(c).name = name
  await refresh()
}
async function recolor(c, col) {
  target(c).color = col
  colorEdit.value = null
  await refresh()
}
const dropping = ref(null) // 지우기 확인 창
async function dropCat(c) {
  if (store.cats.length <= 1) return // 마지막 범례는 지울 수 없음
  const n = catCount(c.id)
  removeCat(c.id)
  if (f.cat === c.id) f.cat = store.cats[0]?.id || ''
  dropping.value = null
  await refresh()
  toast(n ? `'${c.name}'과(와) 일정 ${n}개를 지웠습니다.` : `'${c.name}'을(를) 지웠습니다.`)
}
const closeCat = () => (catOpen.value = false)
onMounted(() => document.addEventListener('click', closeCat))
onBeforeUnmount(() => document.removeEventListener('click', closeCat))
</script>

<style scoped>
.cl { display: grid; grid-template-columns: minmax(0, 1fr) 360px; gap: 20px; align-items: stretch; }
/* 화면 높이에 맞춰 꽉 채우고, 주 수(5 · 6)만큼 칸을 똑같이 나눔. 오른쪽 상자도 같은 높이 */
.cl-box { height: var(--fullH); display: flex; flex-direction: column; background: var(--card); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--sh); padding: 26px 26px }
.cl-hd { display: flex; align-items: center; gap: 10px; margin-bottom: 20px }
.cl-hd > b { font-size: 18px; font-weight: 800; min-width: 110px; text-align: center; color: var(--ink) }
.cl-nav { width: 32px; height: 32px; border: 0; border-radius: 8px; background: none; color: var(--ink); cursor: pointer; display: flex; align-items: center; justify-content: center }
.cl-nav:hover { background: var(--seg) }
.btn.sm { height: 30px; padding: 0 12px; font-size: 12px }
.cl-today { margin-left: 4px }
.cl-lg { margin-left: auto; min-width: 0; display: flex; align-items: center; gap: 10px; font-size: 12px; color: var(--ink3) }
.cl-lgs { min-width: 0; display: flex; gap: 12px; overflow-x: auto; scrollbar-width: none; white-space: nowrap }
.cl-lgs::-webkit-scrollbar { display: none }
.cl-lgs > span { flex: none; display: inline-flex; align-items: center }
.cl-lgw { flex: none }
.cl-lgw { position: relative }
/* 분류 추가: 작은 동그라미 + 버튼 */
.cl-lgb { width: 24px; height: 24px; padding: 0; border: 0; border-radius: 50%; background: var(--seg); color: var(--ink2); cursor: pointer; display: inline-flex; align-items: center; justify-content: center }
.cl-lgb:hover, .cl-lgb.on { background: var(--chip); color: var(--pri) }
.cl-cp { position: absolute; z-index: 30; top: 32px; right: 0; width: 272px; padding: 14px; background: var(--card); border: 1px solid var(--line2); border-radius: 12px; box-shadow: 0 16px 40px -16px rgba(20, 10, 60, .4); text-align: left }
.cl-cp ul { list-style: none; display: flex; flex-direction: column; gap: 2px; margin-bottom: 10px }
.cl-cp li { display: flex; flex-direction: column; gap: 6px; padding: 2px 4px; border-radius: 6px; font-size: 13px; color: var(--ink) }
.cl-cpr { display: flex; align-items: center; gap: 6px; height: 30px }
.cl-dot { width: 14px; height: 14px; flex: none; margin: 0 4px; padding: 0; border: 0; border-radius: 50%; background: var(--k); cursor: pointer; box-shadow: 0 0 0 2px var(--card), 0 0 0 3px transparent }
.cl-dot:hover, .cl-dot.on { box-shadow: 0 0 0 2px var(--card), 0 0 0 3.5px var(--k) }
.cl-cp li .cl-sws { padding: 2px 0 6px 24px; gap: 6px }
.cl-cp li:hover { background: var(--soft) }
.cl-cpt { flex: 1; min-width: 0; height: 26px; padding: 0 6px; border: 1px solid transparent; border-radius: 6px; background: none; font: inherit; font-size: 13px; color: var(--ink); line-height: 26px }
input.cl-cpt:hover { border-color: var(--line2) }
input.cl-cpt:focus { outline: 0; border-color: var(--pri); background: var(--field) }
.cl-cx { margin-left: auto; width: 24px; height: 24px; flex: none; border: 0; border-radius: 6px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.cl-cx:hover:not(:disabled) { background: var(--badBg); color: var(--bad) }
.cl-cx:disabled { opacity: .35; cursor: default }
/* 지우기 확인: 목록을 늘리지 않고 그 항목 오른쪽에 작은 말풍선으로 */
.cl-cp li { position: relative }
.cl-warn { position: absolute; z-index: 2; top: -6px; left: calc(100% + 22px); padding: 14px; border: 1px solid var(--line2); border-radius: 12px; background: var(--card); box-shadow: 0 16px 40px -16px rgba(20, 10, 60, .4); display: flex; flex-direction: column; gap: 12px; white-space: nowrap } /* + 버튼 창과 같은 모양 */
.cl-warn p { display: flex; flex-direction: column; gap: 3px }
.cl-warn p b { font-size: 13px; color: var(--ink) }
.cl-warn p span { font-size: 12px; color: var(--ink3) }
.cl-warn > div { display: flex; justify-content: flex-end; gap: 6px }
.cl-wb { height: 28px; padding: 0 12px; border: 0; border-radius: 8px; background: var(--seg); font: inherit; font-size: 12.5px; font-weight: 600; color: var(--ink2); cursor: pointer }
.cl-wb:hover { background: var(--line2) }
.cl-wb.red { background: var(--bad); color: #fff }
.cl-cpn { display: flex; flex-direction: column; gap: 8px; padding-top: 10px; border-top: 1px solid var(--line) }
.cl-cpn .btn { height: 34px }
.cl-sws { display: flex; gap: 8px; align-items: center }
.cl-sws button { flex: none; width: 22px; height: 22px; border-radius: 50%; border: 2px solid var(--card); box-shadow: 0 0 0 1px var(--line2); cursor: pointer; padding: 0 }
.cl-sws button.on { box-shadow: 0 0 0 2px var(--ink) }
/* 일정 추가: 범례 고르기 (작은 알약) */
.cl-cats { display: flex; gap: 6px; overflow-x: auto; scrollbar-width: none; flex: none } /* 항목이 많아도 한 줄(옆으로 넘김) - 상자 높이 그대로 */
.cl-cats::-webkit-scrollbar { display: none }
.cl-cats button { flex: none; white-space: nowrap }
.cl-cats button { height: 28px; padding: 0 10px; border: 1px solid var(--line2); border-radius: 999px; background: var(--card); font: inherit; font-size: 12px; font-weight: 600; color: var(--ink2); cursor: pointer; display: inline-flex; align-items: center; gap: 6px }
.cl-cats button i { width: 8px; height: 8px; border-radius: 50%; background: var(--k) }
.cl-cats button.on { border-color: var(--k); background: color-mix(in srgb, var(--k) 12%, var(--card)); color: var(--ink); font-weight: 700 }
.cl-lg i { display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 5px }
.cl-wd { display: grid; grid-template-columns: repeat(7, 1fr); padding: 0 0 10px }
.cl-wd span { text-align: center; font-size: 12px; font-weight: 600; color: var(--ink3) }
.cl-wd .sun { color: var(--bad) }
.cl-grid { flex: 1; min-height: 0; display: grid; grid-template-columns: repeat(7, 1fr); grid-auto-rows: minmax(0, 1fr); /* 칸 높이는 화면에 맞춰 줄고, 한 칸에 보이는 일정 수도 그만큼 줄어듦(나머지는 +N개) */ border-top: 1px solid var(--line); border-left: 1px solid var(--line) }
.cl-c { min-height: 0; overflow: hidden; padding: 6px; border-right: 1px solid var(--line); border-bottom: 1px solid var(--line); cursor: pointer; display: flex; flex-direction: column; align-items: center; gap: 4px; min-width: 0 } /* 바탕색 전환 효과 없음: 다크 · 라이트를 바꿀 때 칸 색만 늦게 따라오지 않게 */
.cl-c:hover { background: var(--soft) }
.cl-c.sel { background: var(--chip) }
.cl-c.out .cl-n { color: var(--ink4) }
.cl-c.out .cl-evs { opacity: .5 }
.cl-n { width: 28px; height: 28px; border-radius: 50%; display: flex; align-items: center; justify-content: center; font-size: 13px; font-weight: 600; color: var(--ink); font-variant-numeric: tabular-nums; border: 1px solid transparent; flex: none }
.cl-n.today { border-color: var(--ink2) }
.cl-n.on { background: var(--pri); color: #fff; border-color: var(--pri) }
.cl-evs { width: 100%; align-self: stretch; display: flex; flex-direction: column; gap: 2px; min-width: 0 }
.cl-ev { display: block; font-size: 12px; font-weight: 600; padding: 2px 6px; border-radius: 4px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; border-left: 3px solid }
.cl-gap { display: block; height: 22px }
.cl-ev { height: 22px; line-height: 18px }
.cl-more { font-size: 11px; color: var(--ink3); padding-left: 6px }
/* 종류별 색: 발표 · 일정 */
.pres { --k: #d92d4b } .ev { --k: #3b82f6 }
.cl-ev { border-color: var(--k); background: color-mix(in srgb, var(--k) 14%, transparent); color: var(--ink) }
/* 여러 날 일정은 칸을 이어서 한 줄로 */
.cl-ev.l { margin-left: -7px; border-left: 0; border-top-left-radius: 0; border-bottom-left-radius: 0; padding-left: 9px }
.cl-ev.r { margin-right: -7px; border-top-right-radius: 0; border-bottom-right-radius: 0 }
.cl-lg i { background: var(--k) }

/* 오른쪽 상자는 달력 상자와 같은 높이(둘 중 큰 쪽에 맞춤). 내용이 더 길면 달력 상자도 같이 늘어나서 겹치지 않음 */
.cl-side { height: var(--fullH); min-height: 0; display: flex; flex-direction: column }
.cl-side > .cl-card { flex: 1; min-height: 0 }
@media (max-width: 1360px) { .cl { grid-template-columns: minmax(0, 1fr) 300px } } /* 홈과 같은 기준으로 오른쪽 폭 줄임 */
@media (max-width: 1180px) { .cl { grid-template-columns: minmax(0, 1fr) 270px } }
@media (max-width: 1100px) { .cl { grid-template-columns: 1fr } }
.cl-side.drawer { position: fixed; z-index: 40; top: 64px; right: 0; bottom: 0; width: 384px; height: auto; padding: 32px 24px 32px 0; transform: translateX(100%); transition: transform .25s ease }
.cl-side.drawer.open { transform: none }
.cl-side.drawer:not(.open) { visibility: hidden; transition: transform .25s ease, visibility 0s .25s }
.cl-side.drawer > .cl-card { box-shadow: -20px 0 40px -20px rgba(20, 10, 60, .35) }
.cl-dim { position: fixed; z-index: 39; inset: 64px 0 0 0; background: var(--dim) }
.cl-dx { margin-left: auto; width: 30px; height: 30px; border: 0; border-radius: 8px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center }
.cl-dx:hover { background: var(--seg); color: var(--ink) }
.cl-addn { margin-left: 4px }
.cl-card { background: var(--card); border: 1px solid var(--line); border-radius: 14px; box-shadow: var(--sh); padding: 16px 18px }
.cl-dh { display: flex; align-items: center; gap: 8px; margin-bottom: 12px }
.cl-dh b { font-size: 15px; color: var(--ink) }
.cl-list { list-style: none; display: flex; flex-direction: column; gap: 6px; margin-bottom: 14px }
.cl-list li { display: flex; align-items: center; gap: 10px; padding: 8px 10px; border-radius: 8px; background: var(--soft); cursor: default }
.cl-list li.pres, .cl-list li.ev { cursor: pointer }
.cl-list li.ev:hover { box-shadow: inset 0 0 0 1px var(--line2) }
.cl-list li.editing { background: var(--seg) } /* 고치는 중인 일정: 보라 테두리 대신 회색 바탕 */
.cl-edb { display: grid; grid-template-columns: 1fr 2fr; gap: 8px }
.cl-side .cl-edb .btn { height: 46px; font-size: 15px }
.cl-chk { width: 18px; height: 18px; flex: none; padding: 0; border: 1.5px solid var(--k); border-radius: 50%; background: var(--card); color: transparent; cursor: pointer; display: flex; align-items: center; justify-content: center }
.cl-chk:hover { background: color-mix(in srgb, var(--k) 12%, var(--card)) }
.cl-chk.on { background: var(--k); color: #fff; animation: cl-chk-pop .32s cubic-bezier(.3, 1.6, .5, 1) }
@keyframes cl-chk-pop { 0% { transform: scale(.7) } 100% { transform: scale(1) } }
.cl-list li.done b { text-decoration: line-through; color: var(--ink3) }
.cl-ev.done { opacity: .5; text-decoration: line-through }
.cl-list li > i { width: 3px; align-self: stretch; border-radius: 2px; background: var(--k); flex: none }
.cl-list li > div { flex: 1; min-width: 0 }
.cl-list b { display: block; font-size: 13px; color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.cl-list small { display: block; font-size: 11px; color: var(--ink3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.cl-del { width: 26px; height: 26px; border: 0; border-radius: 6px; background: none; color: var(--ink3); cursor: pointer; display: flex; align-items: center; justify-content: center; flex: none }
.cl-del:hover { background: var(--badBg); color: var(--bad) }
.cl-none { font-size: 13px; padding: 4px 0 14px }
.cl-form { display: flex; flex-direction: column; gap: 6px; padding-top: 12px; border-top: 1px solid var(--line) }
.cl-row { display: grid; grid-template-columns: 1fr 1fr; gap: 6px }
.cl-in { height: 36px; padding: 0 10px; border: 1px solid var(--line2); border-radius: 8px; background: var(--field); color: var(--ink); font: inherit; font-size: 13px; outline: 0; min-width: 0 }
.cl-in:focus { border-color: var(--pri) }
.cl-when { display: flex; flex-direction: column; gap: 8px; padding: 10px; border: 1px solid var(--line2); border-radius: 10px }
.cl-range { display: flex; align-items: center; gap: 6px; font-size: 13px; color: var(--ink) }
.cl-range svg { color: var(--ink3) }
.cl-sw { display: flex; align-items: center; gap: 8px; font-size: 13px; font-weight: 600; color: var(--ink2); cursor: pointer; padding-top: 8px; border-top: 1px solid var(--line) }
.cl-sw input { position: absolute; opacity: 0; pointer-events: none }
.cl-sw .tg { width: 32px; height: 18px; border-radius: 9px; background: var(--line2); position: relative; transition: background .15s; flex: none }
.cl-sw .tg::after { content: ''; position: absolute; top: 2px; left: 2px; width: 14px; height: 14px; border-radius: 50%; background: #fff; transition: transform .15s }
.cl-sw input:checked + .tg { background: var(--pri) }
.cl-sw input:checked + .tg::after { transform: translateX(14px) }
.cl-times { display: flex; align-items: center; gap: 6px }
.cl-times > span { color: var(--ink3); font-size: 13px }

/* 오른쪽 상자: 달력 높이에 맞춰 안의 요소도 큼직하게 */
.cl-side .cl-card { padding: 26px; display: flex; flex-direction: column }
.cl-side .cl-dh { margin-bottom: 14px }
.cl-side .cl-dh b { font-size: 17px }
.cl-side .cl-list { margin-bottom: 18px }
.cl-side .cl-list li { padding: 10px 12px }
.cl-side .cl-list b { font-size: 14px }
.cl-side .cl-list small { font-size: 12px }
.cl-side .cl-none { font-size: 14px }
.cl-side .cl-form { flex: 1; min-height: 0; gap: 10px; padding-top: 16px }
.cl-side .cl-in { height: 44px; font-size: 14px; padding: 0 12px }
.cl-side .cl-when { flex: 1; min-height: 0; gap: 10px; padding: 14px 16px }
/* 미니 달력이 남는 높이를 나눠 가져서 위아래 여백 비율이 맞음 */
.cl-side :deep(.rp) { flex: 1; display: flex; flex-direction: column }
.cl-side :deep(.rp-grid) { flex: 1; grid-auto-rows: minmax(26px, 1fr) }
.cl-side .cl-sw { font-size: 14px; padding-top: 12px }
.cl-side .cl-times > span { font-size: 14px }
.cl-side :deep(.sb-btn) { height: 44px; font-size: 14px; padding: 0 12px }
.cl-side :deep(.ts-btn) { height: 42px; font-size: 14px }
.cl-side :deep(.rp-hd b) { font-size: 15px }
.cl-side :deep(.rp-wd span) { font-size: 12px; padding: 6px 0 }
.cl-side :deep(.rp-c) { height: auto; min-height: 26px }
.cl-side :deep(.rp-c span) { width: 28px; height: 28px; font-size: 13.5px }
.cl-side .btn.full { height: 46px; font-size: 15px }

/* 화면 높이가 낮으면 오른쪽 상자 안 요소를 작게 해서 상자 안에 다 들어가게 (페이지 스크롤 없음) */
.cl-side .cl-list { max-height: 22%; overflow-y: auto; flex: none } /* 그날 일정이 많으면 이 목록 안에서만 넘김 */
@media (max-height: 860px) {
  .cl-side .cl-card { padding: 18px 20px }
  .cl-side .cl-dh { margin-bottom: 8px }
  .cl-side .cl-dh b { font-size: 15px }
  .cl-side .cl-list { margin-bottom: 10px }
  .cl-side .cl-list li { padding: 7px 10px }
  .cl-side .cl-form { gap: 8px; padding-top: 10px }
  .cl-side .cl-in, .cl-side :deep(.sb-btn) { height: 36px; font-size: 13px }
  .cl-side .cl-when { gap: 6px; padding: 10px 12px }
  .cl-side :deep(.rp-hd) { margin-bottom: 0 }
  .cl-side :deep(.rp-wd span) { padding: 2px 0 }
  .cl-side :deep(.rp-grid) { grid-auto-rows: minmax(20px, 1fr) }
  .cl-side :deep(.rp-c) { min-height: 20px }
  .cl-side :deep(.rp-c span) { width: 24px; height: 24px; font-size: 12px }
  .cl-side .cl-list { max-height: 58px } /* 낮은 화면: 그날 일정은 한 줄만 보이고 목록 안에서 넘김 */
  .cl-side .cl-cats button { height: 24px; font-size: 11.5px }
  .cl-side .cl-sw { padding-top: 6px; font-size: 13px }
  .cl-side :deep(.ts-btn) { height: 34px; font-size: 13px }
  .cl-side .btn.full { height: 38px; font-size: 14px }
  .cl-side .cl-edb .btn { height: 38px; font-size: 14px }
  .cl-box { padding: 20px }
  .cl-hd { margin-bottom: 12px }
}
@media (max-height: 700px) {
  .cl-side .cl-card { padding: 14px 16px }
  .cl-side .cl-in, .cl-side :deep(.sb-btn) { height: 32px }
  .cl-side .cl-form { gap: 6px; padding-top: 8px }
  .cl-side .cl-when { gap: 4px; padding: 8px 10px }
  .cl-side :deep(.rp-grid) { grid-auto-rows: minmax(19px, 1fr) }
  .cl-side :deep(.rp-c) { min-height: 19px }
  .cl-side :deep(.rp-c span) { width: 22px; height: 22px; font-size: 11.5px }
  .cl-side :deep(.ts-btn) { height: 30px }
  .cl-side .btn.full { height: 34px }
}
/* 오른쪽이 좁으면 시간 칸의 시계 아이콘을 빼고 한 줄로 */
.cl-side :deep(.ts-btn) { white-space: nowrap; overflow: hidden }
@media (max-width: 1180px) { .cl-side :deep(.ts-btn svg) { display: none } .cl-side :deep(.ts-btn) { padding: 0 8px; justify-content: center } }
/* 완료 축하 조각 (body로 옮겨져 scoped 밖이라 :global) */
:global(.cl-pop) { position: fixed; z-index: 2000; width: 0; height: 0; pointer-events: none }
:global(.cl-pop .ring) { position: absolute; left: -9px; top: -9px; width: 18px; height: 18px; border: 2px solid; border-radius: 50%; animation: cl-ring .5s ease-out forwards }
:global(.cl-pop .bit) { position: absolute; left: -3px; top: -3px; width: 6px; height: 6px; border-radius: 50%; opacity: 0; animation: cl-bit .75s cubic-bezier(.15, .7, .3, 1) forwards }
:global(.cl-pop .bit.bar) { width: 3px; height: 8px; border-radius: 2px; left: -1.5px; top: -4px }
@keyframes cl-ring { 0% { transform: scale(.6); opacity: .9 } 100% { transform: scale(2.6); opacity: 0 } }
@keyframes cl-bit { 0% { opacity: 1; transform: translate(0, 0) rotate(0) } 70% { opacity: 1 } 100% { opacity: 0; transform: translate(var(--dx), calc(var(--dy) + 8px)) rotate(var(--r)) } }

@media screen and (max-width: 719px) {
  .cl { height: auto; min-width: 0 }
  .cl-box { padding: 8px; min-width: 0 }
  .cl-hd, .cl-lg { flex-wrap: wrap; gap: 4px }
  .cl-grid { grid-template-columns: repeat(7, minmax(0, 1fr)) }
  .cl-c { min-width: 0; min-height: 50px; padding: 2px }
  .cl-side.drawer { top: 96px; max-width: 100%; padding: 8px; overflow-y: auto }
  .cl-cp { right: 0; max-width: calc(100vw - 44px) }
  /* 칸이 좁아 이름이 '수…'로 잘리므로 색 막대만 (이름은 날짜를 누르면 나오는 목록에서) */
  .cl-evs { gap: 3px }
  .cl-ev { height: 6px; line-height: 0; padding: 0; font-size: 0; border-left: 0; border-radius: 3px; background: var(--k) }
  .cl-ev.l { padding-left: 0 }
  .cl-ev.done { opacity: .45 }
}
</style>
