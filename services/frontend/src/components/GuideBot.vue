<!-- 가이드 챗봇: 오른쪽 아래 마스코트(눈이 커서를 따라봄 · 누르면 표정)를 누르면 대화 창. 글자 입력 없이 '기능 안내'만.
     · 질문은 분류별 목록에서 고름(목록 높이 고정: 분류를 바꿔도 위아래로 흔들리지 않음). 물어본 뒤엔 한 줄로 접힘
     · 답은 빠르게 타자 치듯 나오고, 끝나면 '바로 가기' 버튼
     · 창 크기는 마스코트 위치와 상관없이 그대로(모서리를 끌어 직접 늘리고 줄임). 꼬리는 늘 마스코트 입 쪽, 위로는 상단 바 선까지만
     · 창이 닫혀 있을 때: 진행 상태(질문 · 보고서 생성, 새 알림), 한동안 가만히 있으면 응원 한마디를 작은 말풍선으로
     · 쓰다듬기: 마스코트 위에서 마우스를 좌우로 문지르면 하트가 나오고 위에 에너지 막대가 참. 가득 차면 하트가 터지며 "힘이 나요!"
       (가만히 두면 에너지는 천천히 줄어듦)
     · 졸기: 1분 넘게 아무것도 안 하면 눈을 감고 z z Z. 마우스를 움직이면 깨고, 쓰다듬어 깨우면 웃으며 깸 -->
<template>
  <div class="gb-fabw" :style="posStyle">
    <Transition name="gb-st"><p v-if="bubble && !open" class="gb-st" :class="'to-' + side" @click="open = true">{{ bubble }}</p></Transition>
    <!-- 쓰다듬기: 에너지 막대 + 하트 -->
    <Transition name="gb-en"><div v-if="petShow" class="gb-en" aria-hidden="true"><i :style="{ width: energy + '%' }" /></div></Transition>
    <div class="gb-hearts" aria-hidden="true"><svg v-for="h in hearts" :key="h.id" viewBox="0 0 24 24" :style="{ '--hx': h.x + 'px', '--hs': h.s, '--hd': h.d + 's' }"><path d="M12 21C5 16 1.5 12.2 1.5 7.9 1.5 4.7 4 2.3 7 2.3c2 0 3.8 1.1 5 2.8 1.2-1.7 3-2.8 5-2.8 3 0 5.5 2.4 5.5 5.6 0 4.3-3.5 8.1-10.5 13.1z" /></svg></div>
    <!-- 조는 중: z z Z -->
    <div v-if="sleeping && !open" class="gb-zz" :class="'to-' + side" aria-hidden="true"><i>z</i><i>z</i><i>Z</i></div>
    <button type="button" class="gb-fab" :class="{ on: open }" aria-label="가이드 챗봇 열기 (끌어서 옮기기)" @pointerdown="startDrag" @click="clickFab" @mouseenter="showStatus = true" @pointermove="pet">
      <MascotLive ref="mascot" :size="62" :glass="dark" :mood="sleeping && !open ? 'sleep' : open || cheer ? 'happy' : busy ? 'talk' : ''" />
    </button>
  </div>
  <Transition name="gb">
    <section v-if="open" class="gb" :class="'to-' + side" :style="panelStyle" role="dialog" aria-label="가이드 챗봇">
      <!-- 크기 조절: 마스코트 반대쪽 위 모서리를 끌기 (두 번 누르면 기본 크기) -->
      <span class="gb-rs" :class="'to-' + side" title="끌어서 크기 조절 · 두 번 누르면 기본 크기" @pointerdown.stop.prevent="startResize" @dblclick="resetSize" />
      <header @pointerdown="startDrag">
        <b>PTSD 가이드</b>
        <button v-if="log.length" type="button" aria-label="처음으로" title="처음으로" @click="restart"><Icon n="history" :s="15" /></button>
        <button type="button" aria-label="닫기" @click="open = false"><Icon n="x" :s="16" /></button>
      </header>
      <div ref="logEl" class="gb-log">
        <div class="bot hello"><p>안녕하세요{{ name ? `, ${name}님` : '' }}. PTSD 사용 방법을 안내합니다.<br>아래에서 궁금한 기능을 골라 주세요.</p></div>
        <template v-for="(m, i) in log" :key="i">
          <div v-if="m.me" class="me"><p>{{ m.t }}</p></div>
          <div v-else class="bot">
            <p v-if="m.wait" class="dots" aria-label="답을 쓰는 중"><i /><i /><i /></p>
            <p v-else>{{ m.t }}</p>
            <Transition name="acts"><div v-if="m.done && m.acts?.length" class="acts"><button v-for="a in m.acts" :key="a.t" type="button" @click="act(a)">{{ a.t }}<Icon n="right" :s="13" /></button></div></Transition>
          </div>
        </template>
      </div>
      <!-- 질문 목록: 처음엔 펼침, 물어본 뒤엔 접힌 한 줄 (누르면 다시 펼침) -->
      <div class="gb-q" :class="{ fold: !menu }">
        <button v-if="!menu" type="button" class="gb-more" @click="menu = true"><Icon n="up" :s="15" />다른 질문하기<small>{{ total }}개</small></button>
        <template v-else>
          <div class="gb-tabs" role="tablist">
            <button v-for="(c, ci) in FAQ" :key="c.c" type="button" role="tab" :aria-selected="cat === ci" :class="{ on: cat === ci }" @click="cat = ci">{{ c.c }}</button>
            <button v-if="log.length" type="button" class="gb-fold" aria-label="질문 목록 접기" @click="menu = false"><Icon n="down" :s="15" /></button>
          </div>
          <ul class="gb-ql">
            <li v-for="q in FAQ[cat].qs" :key="q.q"><button type="button" :class="{ asked: asked.has(q.q) }" @click="ask(q)">{{ q.q }}</button></li>
          </ul>
        </template>
      </div>
    </section>
  </Transition>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, ui, toggleTheme, openAdd, openStart, lastAt, prepStep, generating, toast } from '../lib/store'
import { LIVE } from '../lib/mode'
import { inbox } from '../lib/notifications'
import { FORMAT_TEXT, MAX_MB } from '../lib/files'
import MascotLive from './MascotLive.vue'
import Icon from './Icon.vue'

const router = useRouter()
const route = useRoute()
const dark = computed(() => store.theme === 'dark') // 다크 모드: 로고는 모두 연보라
const name = computed(() => store.user?.name || '')
const HDR = 64 // 상단 바 높이: 창 · 마스코트는 이 선 아래로만
// 위치: 화면 오른쪽 · 아래에서 떨어진 거리(px). 끌어서 바꾸고, 화면 밖으로는 못 나가게
const pos = ref({ r: 22, b: 18 })
const posStyle = computed(() => ({ right: pos.value.r + 'px', bottom: pos.value.b + 'px' }))
const vw = ref(window.innerWidth), vh = ref(window.innerHeight)
const FAB = 74, GAP = 14
const side = ref('r') // 마스코트가 창의 어느 쪽에 있나
// 한 번에 하나만: 챗봇을 열면 알림 · 계정 메뉴는 닫힘
const open = computed({ get: () => ui.pop === 'bot', set: (v) => { if (v) ui.pop = 'bot'; else if (ui.pop === 'bot') ui.pop = null } })

// ───── 창 크기: 사용자가 정함(이 브라우저에 기억). 마스코트를 옮겨도 그대로
const DEF = { w: 370, h: 620 }
const readSize = () => { try { const v = JSON.parse(localStorage.getItem('ptsd-gb-size')); return v?.w ? v : { ...DEF } } catch { return { ...DEF } } }
const size = ref(readSize())
const saveSize = () => { try { localStorage.setItem('ptsd-gb-size', JSON.stringify(size.value)) } catch { /* 저장 못 해도 됨 */ } }
const maxH = () => vh.value - HDR - 16
const fit = (w, h) => ({ w: Math.round(Math.max(300, Math.min(640, w, vw.value - 120))), h: Math.round(Math.max(380, Math.min(maxH(), h))) })
// 창 위치: 마스코트 옆(오른쪽 절반이면 왼쪽에). 꼬리는 마스코트 입 높이. 창이 위로 상단 바를 넘을 것 같으면 창을 아래로 내림(크기는 그대로)
const panelStyle = computed(() => {
  const { w, h } = fit(size.value.w, size.value.h)
  const fabLeft = vw.value - pos.value.r - FAB
  const fabTop = vh.value - pos.value.b - FAB
  const onRight = fabLeft + FAB / 2 > vw.value / 2
  const left = Math.max(8, Math.min(onRight ? fabLeft - GAP - w : fabLeft + FAB + GAP, vw.value - w - 8))
  const mouth = fabTop + 6 + 37 // 마스코트 입 높이(꼬리가 가리키는 곳)
  const top = Math.max(HDR + 8, Math.min(mouth + 30 - h, vh.value - h - 8))
  const ty = Math.max(24, Math.min(h - 24, mouth - top))
  side.value = onRight ? 'r' : 'l'
  return { left: left + 'px', top: top + 'px', width: w + 'px', height: h + 'px', '--ty': ty + 'px' }
})
let rs = null
function startResize(e) {
  rs = { x: e.clientX, y: e.clientY, ...fit(size.value.w, size.value.h) }
  window.addEventListener('pointermove', onResizeMove)
  window.addEventListener('pointerup', () => { window.removeEventListener('pointermove', onResizeMove); saveSize() }, { once: true })
}
function onResizeMove(e) {
  const dx = e.clientX - rs.x, dy = e.clientY - rs.y
  size.value = fit(side.value === 'r' ? rs.w - dx : rs.w + dx, rs.h - dy)
}
const resetSize = () => { size.value = { ...DEF }; saveSize() }
const onResize = () => { vw.value = window.innerWidth; vh.value = window.innerHeight }

let drag = null, moved = false
function startDrag(e) {
  if (e.target.closest('header button')) return
  drag = { x: e.clientX, y: e.clientY, r: pos.value.r, b: pos.value.b }
  moved = false
  window.addEventListener('pointermove', onDrag)
  window.addEventListener('pointerup', endDrag, { once: true })
}
function onDrag(e) {
  const dx = e.clientX - drag.x, dy = e.clientY - drag.y
  if (Math.abs(dx) + Math.abs(dy) > 4) moved = true
  pos.value = { r: Math.min(window.innerWidth - 80, Math.max(8, drag.r - dx)), b: Math.min(window.innerHeight - HDR - FAB - 8, Math.max(8, drag.b - dy)) }
}
function endDrag() {
  window.removeEventListener('pointermove', onDrag)
}
// ───── 이스터에그: 쓰다듬기 · 졸기
const sleeping = ref(false)
const mascotShow = (m, ms, hop) => mascot.value?.show?.(m, ms, hop)
// 쓰다듬기: 버튼을 누르지 않은 채 마스코트 위에서 좌우로 문지름 → 방향이 바뀔 때마다 에너지 +, 두 번에 하트 하나
const energy = ref(0), petShow = ref(false), hearts = ref([])
let petX = null, petDir = 0, rubs = 0, lastPet = 0, hid = 0, petHideT = 0, fullBusy = false
function heart(burst = false) {
  const h = { id: ++hid, x: Math.round((Math.random() - 0.5) * (burst ? 70 : 30)), s: burst ? 0.8 + Math.random() * 0.6 : 0.8 + Math.random() * 0.3, d: burst ? Math.random() * 0.25 : 0 }
  hearts.value = [...hearts.value.slice(-11), h]
  setTimeout(() => { hearts.value = hearts.value.filter((x) => x !== h) }, 1300)
}
function pet(e) {
  if (e.buttons || fullBusy) return // 누른 채 움직이면 끌기
  if (petX == null) { petX = e.clientX; return }
  const step = e.clientX - petX
  if (Math.abs(step) < 6) return
  const d = Math.sign(step)
  petX = e.clientX
  if (petDir && d !== petDir) {
    lastPet = Date.now()
    if (sleeping.value) sleeping.value = false // 쓰다듬어 깨우면 웃으며 깸
    energy.value = Math.min(100, energy.value + 9)
    petShow.value = true
    clearTimeout(petHideT)
    petHideT = setTimeout(() => { petShow.value = false }, 2200)
    if (++rubs % 2 === 0) heart()
    mascotShow('happy', 1000, false)
    if (energy.value >= 100) full()
  }
  petDir = d
}
// 에너지 가득: 하트가 한꺼번에 터지고 한마디
function full() {
  fullBusy = true
  mascotShow('love', 2200)
  for (let k = 0; k < 7; k++) heart(true)
  say(name.value ? `${name.value}님 덕분에 힘이 나요!` : '힘이 나요!', 2600)
  setTimeout(() => { energy.value = 0; petShow.value = false; fullBusy = false }, 1800)
}
// 쓰다듬지 않으면 에너지가 천천히 줄어듦
const decayT = setInterval(() => { if (energy.value > 0 && Date.now() - lastPet > 1500 && !fullBusy) energy.value = Math.max(0, energy.value - 4) }, 1000)
function clickFab(e) {
  if (moved && e.detail !== 0) { moved = false; return }
  moved = false
  open.value = !open.value
}
// ───── 상태 · 응원 말풍선 (창이 닫혀 있을 때만)
const genP = computed(() => store.proposals.find((p) => p.prep && prepStep(p) === 'gen'))
const repP = computed(() => store.proposals.map((p) => ({ p, s: generating(p) })).find((x) => x.s))
const unread = computed(() => (LIVE ? inbox.unreadCount : (store.notis || []).filter((n) => !n.read).length)) // 백엔드 연결 모드는 서버 알림함 숫자
const busy = computed(() => !!(genP.value || repP.value))
const status = computed(() => {
  if (genP.value) return genP.value.live ? '질문 만드는 중…' : `질문 만드는 중 ${genP.value.prep.progress}%`
  if (repP.value) return `보고서 만드는 중 ${repP.value.s.report}%`
  if (unread.value) return `새 알림 ${unread.value}개`
  return ''
})
const showStatus = ref(false)
let stT = 0
// 상태 종류가 바뀌면 5초 보여 주고 숨김 (마우스를 올리면 다시)
watch(() => status.value.replace(/\d+%?/g, ''), (v) => { if (!v) return; showStatus.value = true; clearTimeout(stT); stT = setTimeout(() => (showStatus.value = false), 5000) }, { immediate: true })
watch(showStatus, (v) => { if (v) { clearTimeout(stT); stT = setTimeout(() => (showStatus.value = false), 5000) } })
// 응원: 30초 넘게 가만히 있으면 한마디 (6초 동안, 다음은 2분 뒤부터)
// 응원 한마디만 (팁은 넣지 않음)
const CHEERS = [(n) => `${n}님, 잘 하고 있어요!`, (n) => `${n}님, 오늘도 한 걸음 더 가 봐요!`, (n) => `${n}님의 발표를 응원합니다!`]
function say(t, ms = 6000) { clearTimeout(cheerT); cheer.value = t; cheerT = setTimeout(() => (cheer.value = ''), ms) }
const cheer = ref('')
let lastAct = Date.now(), lastCheer = 0, ci = 0, idleT = 0, cheerT = 0
const touch = () => { lastAct = Date.now(); if (sleeping.value) { sleeping.value = false; mascotShow('wow', 900) } } // 졸다가 깸
const bubble = computed(() => (showStatus.value && status.value) || cheer.value)
onMounted(() => {
  window.addEventListener('resize', onResize)
  for (const ev of ['pointermove', 'keydown', 'wheel']) window.addEventListener(ev, touch, { passive: true })
  idleT = setInterval(() => {
    const now = Date.now()
    if (!open.value && !sleeping.value && now - lastAct > 60000) { sleeping.value = true; return } // 1분 넘게 가만히 → 졸기
    if (open.value || cheer.value || sleeping.value || now - lastAct < 30000 || now - lastCheer < 120000 || !name.value) return
    lastCheer = now
    say(CHEERS[ci++ % CHEERS.length](name.value))
  }, 5000)
})
onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  for (const ev of ['pointermove', 'keydown', 'wheel']) window.removeEventListener(ev, touch)
  clearInterval(idleT); clearInterval(decayT); clearTimeout(petHideT); clearTimeout(cheerT); clearTimeout(stT); clearInterval(typeT); clearTimeout(waitT)
})

// ───── 질문 · 답 (모두 '기능 안내'. 답 아래 바로 가기 버튼)
const FAQ = [
  { c: '시작하기', qs: [
    { q: '제안은 어떻게 추가하나요?', a: '왼쪽 내 제안 목록의 + 버튼(또는 홈의 \'제안 추가\')을 누르고 이름 · 발표일과 자료를 넣습니다. RFP와 제안서는 꼭 필요하고, 예상 Q&A와 참고자료는 넣지 않아도 됩니다.', acts: [{ t: '제안 추가 열기', run: 'add' }] },
    { q: '어떤 파일을 올릴 수 있나요?', a: `${FORMAT_TEXT} 형식을 올릴 수 있고, 한 파일은 ${MAX_MB}MB까지입니다. 암호가 걸린 PDF는 읽을 수 없으니 암호를 풀고 올려 주세요.` },
    { q: '자료 분석은 얼마나 걸리나요?', a: '홈 목록에서 \'자료 분석 중 N%\'로 진행 상황이 보입니다. 끝나면 오른쪽 위 알림과 화면 아래 안내로 알려 드리고, 심사위원 5명과 질문이 자동으로 준비됩니다.' },
    { q: '심사는 어떻게 시작하나요?', a: '분석이 끝난 제안에서 \'심사 시작\'을 누르면 시작 창이 열립니다. 모드를 고르고 마이크 · 카메라를 점검하면 바로 질의응답이 시작됩니다.', acts: [{ t: '심사 시작 창 열기', run: 'start' }] },
  ] },
  { c: '연습 · 실전', qs: [
    { q: '연습 모드와 실전 모드는 뭐가 다른가요?', a: '연습 모드는 원하는 위원만 골라 약한 부분을 반복해서 연습합니다. 실전 모드는 RFP 기본 구성 위원이 모두 참여해서, 회차끼리 공정하게 비교할 수 있습니다.' },
    { q: '마이크 · 카메라 점검은 꼭 해야 하나요?', a: '답변을 녹음해서 채점하기 때문에 시작 전에 한 번 점검합니다. 소리가 잡히는지 확인한 뒤 바로 시작할 수 있습니다.' },
    { q: '질의응답 중에 나가면 어떻게 되나요?', a: '멈춘 질문 위치가 저장됩니다. 그 제안을 다시 누르면 \'이어서 하기\'로 멈춘 곳부터 계속할 수 있습니다.' },
  ] },
  { c: '심사위원', qs: [
    { q: '심사위원은 어떻게 바꾸나요?', a: '심사 시작 창의 \'심사위원 설정\'에서 분야 · 세부 분야 · 직책 · 우호도 · 프로필을 바꾸거나 위원을 추가합니다. \'기본값\'을 누르면 자동 구성으로 돌아갑니다.', acts: [{ t: '심사 시작 창 열기', run: 'start' }] },
    { q: '세부 분야를 고르지 않으면 어떻게 되나요?', a: '세부 분야를 비워 두면 그 분야 전체에서 고르게 질문합니다. 특정 부분만 집중해서 받고 싶을 때만 고르면 됩니다.' },
    { q: '직책을 고르지 않으면 어떻게 되나요?', a: '비워 두면 분야에 맞는 직책이 자동으로 정해집니다. 따로 고르지 않아도 진행할 수 있습니다.' },
    { q: '심사위원 구성을 저장해 둘 수 있나요?', a: '심사위원 설정의 \'구성 저장\'으로 이름을 붙여 저장하고, \'구성 불러오기\'로 다른 제안에서도 다시 쓸 수 있습니다. 지난 회차 구성도 불러올 수 있습니다.' },
    ...(LIVE ? [] : [{ q: '현장데이터는 어떻게 연결하나요?', a: '심사위원 설정 위쪽의 \'현장데이터\'에서 모든 위원에게 쓸 공통 데이터를 고르고, 위원 줄 오른쪽의 연결 버튼으로 위원마다 따로 연결합니다. 연결은 저장되어 다음에도 그대로 쓰입니다.', acts: [{ t: '현장데이터 보기', to: '/data' }] }]), // 현장데이터는 목업에서만
  ] },
  { c: '결과 · 대시보드', qs: [
    { q: '점수는 어떻게 매겨지나요?', a: '정확성 · 논리성 · 설득력 · 대응태도 4개 지표를 1~10점 기준표로 매기고, RFP 평가 항목 배점으로 환산합니다. 회차 결과에서 지표 이름을 누르면 기준표가 보입니다.' },
    { q: '대시보드는 어떻게 보나요?', a: '종합 탭에서 분야별 점수 오각형의 꼭짓점을 누르면 그 분야의 지표 · 위원 · 반복해서 낮은 주제가 나옵니다. 연습 · 실전 탭에서는 회차별 점수 추이를 봅니다.', acts: [{ t: '대시보드로 이동', run: 'dash' }] },
    { q: '회차 결과는 어디서 보나요?', a: '대시보드의 회차 목록에서 회차를 누르면 그 회차의 점수 · 심사위원 구성 · 질문별 피드백이 나옵니다. 결과가 나오면 알림으로도 알려 드립니다.', acts: [{ t: '대시보드로 이동', run: 'dash' }] },
    { q: '보고서를 파일로 받을 수 있나요?', a: '회차 결과 오른쪽 위 \'N회차 보고서\', 대시보드의 \'누적 보고서\'에서 인쇄용 보고서를 열고 PDF로 저장할 수 있습니다.' },
    { q: '북마크한 질문은 어디서 보나요?', a: '회차 결과에서 질문 오른쪽 북마크를 누르면, 대시보드의 \'북마크\' 탭에 제안별로 모입니다.', acts: [{ t: '대시보드로 이동', run: 'dash' }] },
  ] },
  ...(LIVE ? [] : [{ c: '현장데이터', qs: [
    { q: '현장데이터가 뭔가요?', a: '서비스를 쓰기 전부터 회사가 가지고 있던 심사 질문 · 답변 · 자료입니다. 미리 등록해 두면 AI 심사위원이 질문을 만들 때 참고합니다.', acts: [{ t: '현장데이터 열기', to: '/data' }] },
    { q: '현장데이터에는 무엇을 넣나요?', a: '당시 RFP와 제안서는 꼭 넣고, 기타 참고자료는 선택입니다. 그때 받은 질문 · 배경 · 답변과 제안 결과는 직접 쓰거나 TXT · DOCX 같은 파일로 올립니다.', acts: [{ t: '데이터 등록하기', to: '/data' }] },
    { q: '등록할 때 심사위원을 골라야 하나요?', a: '등록할 때는 연결하지 않습니다. 먼저 저장해 두고, 심사위원 설정에서 필요한 데이터를 골라 연결합니다.' },
  ] }]),
  { c: '기타', qs: [
    { q: '일정은 어떻게 쓰나요?', a: '일정 화면에서 날짜를 눌러 일정을 넣고, 항목(범례)별 색으로 나눠 봅니다. 제안의 발표일은 자동으로 들어갑니다.', acts: [{ t: '일정으로 이동', to: '/calendar' }] },
    { q: '알림은 언제 오나요?', a: '자료 분석이 끝났을 때, 질문을 다 만들었을 때, 회차 결과가 나왔을 때 오른쪽 위 종에 숫자로 쌓입니다. 알림을 누르면 그 화면으로 이동합니다.' },
    { q: '지운 제안을 되살릴 수 있나요?', a: '내 정보의 \'삭제 내역\'에서 지운 제안 · 회차를 되돌리거나 완전히 지울 수 있습니다.', acts: [{ t: '내 정보로 이동', to: '/account' }] },
    { q: '다크 모드는 어떻게 바꾸나요?', a: '오른쪽 위 달(또는 해) 버튼을 누르면 바뀝니다.', acts: [{ t: '지금 바꾸기', run: 'theme' }] },
    { q: '서비스 소개를 보고 싶어요.', a: '서비스 전체 흐름을 한 화면에 정리해 두었습니다.', acts: [{ t: '서비스 소개 보기', to: '/intro' }] },
  ] },
]
const total = FAQ.reduce((n, c) => n + c.qs.length, 0)
const cat = ref(0)
const menu = ref(true)
const log = ref([])
const logEl = ref(null)
const asked = computed(() => new Set(log.value.filter((m) => m.me).map((m) => m.t)))
const mascot = ref(null)
async function ask(q) {
  if (typing.value) return
  log.value.push({ me: true, t: q.q })
  const m = { t: '', wait: true, done: false, acts: q.acts }
  log.value.push(m)
  menu.value = false
  mascot.value?.react()
  await scrollEnd()
  // 답: 잠깐 '…' 뒤에 빠르게 타자 치듯 (한 번에 세 글자씩)
  const bot = log.value.at(-1)
  typing.value = true
  waitT = setTimeout(() => {
    bot.wait = false
    let i = 0
    typeT = setInterval(() => {
      i += 3
      bot.t = q.a.slice(0, i)
      if (i >= q.a.length) { clearInterval(typeT); bot.done = true; typing.value = false }
      scrollEnd()
    }, 16)
  }, 380)
}
const typing = ref(false)
let typeT = 0, waitT = 0
async function scrollEnd() { await nextTick(); logEl.value?.scrollTo({ top: logEl.value.scrollHeight }) }
const restart = () => { clearInterval(typeT); clearTimeout(waitT); typing.value = false; log.value = []; menu.value = true; cat.value = 0 }
// 대시보드: 보고 있는 제안, 없으면 최근 연습한 제안
function dashId() {
  const cur = store.proposals.find((p) => p.id === route.params.id && p.sessions.length)
  return cur?.id || store.proposals.filter((p) => p.sessions.length).sort((a, b) => lastAt(b) - lastAt(a))[0]?.id
}
function act(a) {
  if (a.to) { open.value = false; return router.push(a.to) }
  if (a.run === 'theme') return toggleTheme()
  if (a.run === 'add') { open.value = false; return openAdd() }
  if (a.run === 'dash') {
    const id = dashId()
    if (!id) return toast('아직 연습한 제안이 없습니다. 먼저 심사를 시작해 보세요.')
    open.value = false
    return router.push(`/proposals/${id}/dashboard`)
  }
  if (a.run === 'start') {
    const p = store.proposals.find((x) => x.id === route.params.id && x.status === 'ready') || store.proposals.find((x) => x.status === 'ready')
    if (!p) return toast('분석이 끝난 제안이 없습니다. 먼저 제안을 추가해 주세요.')
    open.value = false
    return openStart(p)
  }
}
</script>

<style scoped>
.gb-fabw { position: fixed; z-index: 42 }
.gb-fab { display: block; padding: 6px; border: 0; border-radius: 22px; background: none; cursor: grab; touch-action: none }
.gb-fab:active { cursor: grabbing }
/* 상태 말풍선: 마스코트 머리 옆 */
.gb-st { position: absolute; bottom: 58px; margin: 0; padding: 7px 11px; border-radius: 12px; background: var(--card); border: 1px solid color-mix(in srgb, var(--pri) 35%, var(--line)); box-shadow: 0 10px 24px -12px rgba(40, 20, 120, .45); font-size: 12.5px; font-weight: 700; color: var(--chipT); white-space: nowrap; cursor: pointer }
.gb-st.to-r { right: 58px; border-bottom-right-radius: 4px } .gb-st.to-l { left: 58px; border-bottom-left-radius: 4px }
.gb-st-enter-active, .gb-st-leave-active { transition: opacity .25s, transform .3s cubic-bezier(.3, 1.5, .5, 1) }
.gb-st-enter-from, .gb-st-leave-to { opacity: 0; transform: translateY(6px) scale(.9) }

.gb { position: fixed; z-index: 41; display: flex; flex-direction: column; border-radius: 18px; background: var(--card); border: 1px solid color-mix(in srgb, var(--pri) 35%, var(--line)); box-shadow: 0 24px 60px -24px rgba(40, 20, 120, .45) }
.gb-enter-active, .gb-leave-active { transition: opacity .2s, transform .25s cubic-bezier(.2, .7, .2, 1) }
.gb-enter-from, .gb-leave-to { opacity: 0; transform: translateY(12px) }
/* 말풍선 꼬리: 늘 마스코트 입 높이(--ty)에서 마스코트 쪽으로 */
.gb::after { content: ''; position: absolute; top: calc(var(--ty) - 7px); width: 14px; height: 14px; background: var(--card); border: 1px solid color-mix(in srgb, var(--pri) 35%, var(--line)); transform: rotate(45deg) }
.gb.to-r::after { right: -8px; border-left: 0; border-bottom: 0 } .gb.to-l::after { left: -8px; border-right: 0; border-top: 0 }
header { border-radius: 18px 18px 0 0; display: flex; align-items: center; gap: 4px; padding: 10px 10px 10px 18px; border-bottom: 1px solid var(--line); cursor: grab; touch-action: none; user-select: none }
header b { flex: 1; font-size: 15px; font-weight: 800; color: var(--chipT) }
header button { width: 30px; height: 30px; border: 0; border-radius: 8px; background: none; color: var(--ink2); display: flex; align-items: center; justify-content: center; cursor: pointer }
header button:hover { background: var(--seg); color: var(--ink) }
.gb-log { flex: 1; min-height: 0; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 10px }
.bot { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; max-width: 88% }
.bot p, .me p { margin: 0; padding: 9px 13px; border-radius: 14px; font-size: 13.5px; line-height: 1.6 }
.bot p { background: var(--soft); border-top-left-radius: 4px; color: var(--ink) }
.me { display: flex; justify-content: flex-end } .me p { max-width: 82%; background: var(--pri); color: #fff; border-top-right-radius: 4px; font-weight: 600 }
.acts { display: flex; flex-wrap: wrap; gap: 6px }
.acts button { display: inline-flex; align-items: center; gap: 4px; height: 30px; padding: 0 10px 0 12px; border: 1px solid color-mix(in srgb, var(--pri) 45%, var(--line)); border-radius: 15px; background: var(--card); font: inherit; font-size: 12.5px; font-weight: 700; color: var(--chipT); cursor: pointer }
.acts button:hover { background: var(--pri); border-color: var(--pri); color: #fff }
/* 질문 목록 */
.gb-q { flex: none; display: flex; flex-direction: column; border-top: 1px solid var(--line); border-radius: 0 0 18px 18px; background: color-mix(in srgb, var(--soft) 55%, var(--card)) }
.gb-q.fold { background: var(--card) }
.gb-tabs { flex: none; display: flex; flex-wrap: wrap; gap: 4px; padding: 10px 44px 6px 12px; position: relative } /* 분류가 모두 보이게 두 줄까지 */
.gb-tabs button { flex: none; height: 28px; padding: 0 10px; border: 0; border-radius: 14px; background: none; font: inherit; font-size: 12.5px; font-weight: 700; color: var(--ink3); cursor: pointer }
.gb-tabs button:hover { color: var(--ink) }
.gb-tabs button.on { background: var(--pri); color: #fff }
.gb-tabs .gb-fold { position: absolute; top: 10px; right: 10px; width: 28px; padding: 0; display: flex; align-items: center; justify-content: center }
.gb-ql { list-style: none; margin: 0; padding: 2px 8px 10px; overflow-y: auto; height: min(168px, 24vh); scrollbar-gutter: stable } /* 분류마다 질문 수가 달라도 높이 고정 */
.gb-ql button { width: 100%; padding: 7px 10px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; border: 0; border-radius: 8px; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink); text-align: left; cursor: pointer; line-height: 1.45 }
.gb-ql button:hover { background: var(--card); color: var(--pri) }
.gb-ql button.asked { color: var(--ink3); font-weight: 500 }
.gb-more { display: flex; align-items: center; gap: 6px; width: 100%; height: 44px; padding: 0 16px; border: 0; border-radius: 0 0 18px 18px; background: none; font: inherit; font-size: 13px; font-weight: 700; color: var(--chipT); cursor: pointer }
.gb-more small { margin-left: auto; font-size: 12px; font-weight: 600; color: var(--ink3) }
.gb-more:hover { background: var(--soft) }
/* 크기 조절 손잡이: 마스코트 반대쪽 위 모서리 */
.gb-rs { position: absolute; z-index: 2; top: -5px; width: 18px; height: 18px; cursor: nwse-resize; touch-action: none }
.gb-rs.to-r { left: -5px } .gb-rs.to-l { right: -5px; cursor: nesw-resize }
.gb-rs::after { content: ''; position: absolute; top: 8px; width: 8px; height: 8px; border-top: 2px solid color-mix(in srgb, var(--pri) 45%, var(--line)); opacity: 0; transition: opacity .15s }
.gb-rs.to-r::after { left: 8px; border-left: 2px solid color-mix(in srgb, var(--pri) 45%, var(--line)); border-top-left-radius: 4px }
.gb-rs.to-l::after { right: 8px; border-right: 2px solid color-mix(in srgb, var(--pri) 45%, var(--line)); border-top-right-radius: 4px }
.gb:hover .gb-rs::after { opacity: 1 }
/* 답 쓰는 중 … */
.bot p.dots { display: flex; gap: 4px; padding: 13px 14px }
.dots i { width: 6px; height: 6px; border-radius: 50%; background: var(--ink4); animation: gb-dot 1s ease-in-out infinite }
.dots i:nth-child(2) { animation-delay: .15s } .dots i:nth-child(3) { animation-delay: .3s }
@keyframes gb-dot { 0%, 100% { opacity: .35; transform: none } 50% { opacity: 1; transform: translateY(-2px) } }
.acts-enter-active { transition: opacity .25s, transform .25s } .acts-enter-from { opacity: 0; transform: translateY(4px) }
/* 졸기: z 글자가 차례로 떠오름 */
.gb-zz { position: absolute; bottom: 62px; width: 40px; height: 40px; pointer-events: none }
.gb-zz.to-r { left: 44px } .gb-zz.to-l { right: 44px; transform: scaleX(-1) }
.gb-zz i { position: absolute; left: 0; bottom: 0; font: 800 13px/1 Pretendard, sans-serif; font-style: normal; color: var(--chipT); opacity: 0; animation: zz 2.4s ease-out infinite }
.gb-zz.to-l i { transform: scaleX(-1) }
.gb-zz i:nth-child(2) { animation-delay: .8s; font-size: 15px } .gb-zz i:nth-child(3) { animation-delay: 1.6s; font-size: 18px }
@keyframes zz { 0% { opacity: 0; translate: 0 0 } 20% { opacity: 1 } 100% { opacity: 0; translate: 16px -30px } }
/* 쓰다듬기: 에너지 막대 · 하트 */
.gb-en { position: absolute; left: 50%; bottom: 80px; translate: -50% 0; width: 46px; height: 7px; padding: 1px; border-radius: 5px; background: var(--card); border: 1px solid color-mix(in srgb, var(--pri) 35%, var(--line)); box-shadow: 0 4px 10px -6px rgba(40, 20, 120, .4) }
.gb-en i { display: block; height: 100%; border-radius: 3px; background: linear-gradient(90deg, #a78bff, #ff6b9a); transition: width .25s ease-out }
.gb-en-enter-active, .gb-en-leave-active { transition: opacity .25s } .gb-en-enter-from, .gb-en-leave-to { opacity: 0 }
.gb-hearts { position: absolute; left: 50%; bottom: 66px; width: 0; height: 0; pointer-events: none }
.gb-hearts svg { position: absolute; left: var(--hx); bottom: 0; width: 16px; height: 16px; translate: -50% 0; fill: #ff5c8a; opacity: 0; animation: gb-heart 1.2s ease-out var(--hd) forwards }
@keyframes gb-heart { 0% { opacity: 0; transform: translateY(6px) scale(calc(var(--hs) * .5)) } 20% { opacity: 1; transform: translateY(-4px) scale(var(--hs)) } 100% { opacity: 0; transform: translateY(-46px) scale(var(--hs)) } }
@media (prefers-reduced-motion: reduce) { .gb-zz i, .gb-hearts svg { animation: none; opacity: 1 } }
</style>

<style>
/* 모달(심사 시작 · 심사위원 설정 등)이 열려 있으면 챗봇을 숨김: 확인 버튼을 가리지 않게 */
body:has(.modal) .gb-fabw, body:has(.modal) .gb { display: none }
</style>
