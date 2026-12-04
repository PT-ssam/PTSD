<!-- 가이드 챗봇: 오른쪽 아래 마스코트(눈이 커서를 따라봄 · 누르면 표정)를 누르면 대화 창. 글자 입력 없이 '기능 안내'만.
     · 질문은 분류별 목록에서 고름(목록 높이 고정: 분류를 바꿔도 위아래로 흔들리지 않음). 물어본 뒤엔 한 줄로 접힘
     · 답은 빠르게 타자 치듯 나오고, 끝나면 '바로 가기' 버튼
     · 창은 마스코트 자리 위로 열림(열린 동안 마스코트는 창에 가려짐). 크기는 화면에 맞춰 자동, 위로는 상단 바 선까지만
     · 대화는 채팅방처럼: 로고가 말하는 모양(왼쪽 로고 + 말풍선, 꼬리 없음). 굵게는 답마다 길 안내 한 곳만
     · 창 밖 아무 곳이나 누르면 닫힘. 다른 창(심사 시작 · 제안 추가 등)이 열려도 닫힘
     · 창이 닫혀 있을 때: 진행 상태(질문 · 보고서 생성, 새 알림), 한동안 가만히 있으면 응원 한마디를 작은 말풍선으로
     · 쓰다듬기: 마스코트 위에서 마우스를 좌우로 문지르면 하트가 나오고 위에 에너지 막대가 참. 가득 차면 하트가 터지며 "힘이 나요!"
       (가만히 두면 에너지는 천천히 줄어듦)
     · 졸기: 1분 넘게 아무것도 안 하면 눈을 감고 z z Z, 아주 천천히 우측으로 꾸벅. 마우스를 움직이면 깨고, 쓰다듬어 깨우면 웃으며 깸
     · 우클릭: 네잎클로버가 사방으로 퍼짐(행운 뿌리기)
     · 터치 화면: 손가락으로 좌우로 문지르면 쓰다듬기, 길게 누르면 네잎클로버 -->
<template>
  <div class="gb-fabw" :class="{ dozing: sleeping && !open, hid: open }" :style="[posStyle, { '--ms': ms + 'px' }]">
    <Transition name="gb-st"><p v-if="bubble && !open" class="gb-st" :class="['to-' + side, { pink: cheerPink }]" @click="open = true">{{ bubble }}</p></Transition>
    <!-- 우클릭: 네잎클로버가 사방으로 퍼짐 (행운 뿌리기) -->
    <div class="gb-clovers" aria-hidden="true">
      <svg v-for="b in clovers" :key="b.id" viewBox="0 0 32 32" :style="{ '--cx': b.x + 'px', '--cy': b.y + 'px', '--cr': b.r + 'deg', '--cs': b.s, '--cd': b.d + 's', '--cf': b.c[0], '--ck': b.c[1] }">
        <path d="M16 16 Q19 22 18 30" class="stem" />
        <g transform="rotate(45 16 16)"><g v-for="a in [0, 90, 180, 270]" :key="a" :transform="`rotate(${a} 16 16)`"><path :d="LEAF" class="leaf" /><path d="M16 15 V7.5" class="vein" /></g></g>
        <circle cx="16" cy="16" r="1.3" class="core" />
      </svg>
    </div>
    <!-- 쓰다듬기: 에너지 막대 + 하트 -->
    <Transition name="gb-en"><div v-if="petShow" class="gb-en" aria-hidden="true"><i :style="{ width: energy + '%' }" /></div></Transition>
    <div class="gb-hearts" aria-hidden="true"><svg v-for="h in hearts" :key="h.id" viewBox="0 0 24 24" :style="{ '--hx': h.x + 'px', '--hs': h.s, '--hd': h.d + 's' }"><path d="M12 21C5 16 1.5 12.2 1.5 7.9 1.5 4.7 4 2.3 7 2.3c2 0 3.8 1.1 5 2.8 1.2-1.7 3-2.8 5-2.8 3 0 5.5 2.4 5.5 5.6 0 4.3-3.5 8.1-10.5 13.1z" /></svg></div>
    <!-- 조는 중: z z Z -->
    <div v-if="sleeping && !open" class="gb-zz" :class="'to-' + side" aria-hidden="true"><i>z</i><i>z</i><i>Z</i></div>
    <button type="button" class="gb-fab" :class="{ on: open }" aria-label="가이드 챗봇 열기 (끌어서 옮기기)" @pointerdown="startDrag" @click="clickFab" @pointermove="pet" @contextmenu.prevent="onMenu">
      <MascotLive ref="mascot" :size="ms" :glass="dark" :mood="sleeping && !open ? 'sleep' : open || cheer ? 'happy' : ''" />
    </button>
  </div>
  <Transition name="gb">
    <section v-if="open" ref="panelEl" class="gb" :style="panelStyle" role="dialog" aria-label="가이드 챗봇">
      <header @pointerdown="startDrag">
        <b>PTSD 가이드</b>
        <button v-if="log.length" type="button" class="gb-reset" aria-label="대화 기록 초기화" title="대화 기록 초기화" @click="restart"><Icon n="reset" :s="15" :w="2" /></button>
        <button type="button" aria-label="닫기" @click="open = false"><Icon n="x" :s="16" /></button>
      </header>
      <div ref="logEl" class="gb-log">
        <!-- 채팅방처럼: 로고가 말함 -->
        <div class="bot hello"><span class="gb-av"><MascotMark :size="30" :glass="dark" /></span>
          <div class="bm"><p>안녕하세요{{ name ? `, ${name}님` : '' }}.<br>PTSD 사용 방법을 안내합니다.<br>아래에서 질문을 골라 기능을 알아보세요.</p></div>
        </div>
        <template v-for="(m, i) in log" :key="i">
          <div v-if="m.me" class="me"><p>{{ m.t }}</p></div>
          <div v-else class="bot"><span class="gb-av"><MascotMark :size="30" :glass="dark" /></span>
            <div class="bm">
              <p v-if="m.wait" class="dots" aria-label="답을 쓰는 중"><i /><i /><i /></p>
              <p v-else><template v-for="(g, k) in shown(m)" :key="k"><b v-if="g.b">{{ g.t }}</b><template v-else>{{ g.t }}</template></template></p>
              <Transition name="acts"><div v-if="m.done && m.acts?.length" class="acts"><button v-for="a in m.acts" :key="a.t" type="button" @click="act(a)">{{ a.t }}<Icon n="right" :s="13" /></button></div></Transition>
            </div>
          </div>
        </template>
      </div>
      <!-- 질문 목록: 처음엔 펼침, 물어본 뒤엔 접힌 한 줄 (누르면 다시 펼침) -->
      <div class="gb-q" :class="{ fold: !menu }">
        <button v-if="!menu" type="button" class="gb-more" @click="menu = true"><Icon n="up" :s="15" />다른 질문하기<small>{{ total }}개</small></button>
        <template v-else>
          <button v-if="log.length" type="button" class="gb-fold" aria-label="질문 목록 접기" title="질문 목록 접기" @click="menu = false"><Icon n="down" :s="14" :w="2.2" /></button>
          <div class="gb-tabs" role="tablist">
            <div class="gb-seg"><button v-for="(c, ci) in FAQ" :key="c.c" type="button" role="tab" :aria-selected="cat === ci" :class="{ on: cat === ci }" @click="cat = ci">{{ c.c }}</button></div>
          </div>
          <ul class="gb-ql" :style="{ '--rows': maxRows }">
            <li v-for="q in FAQ[cat].qs" :key="q.q"><button type="button" @click="ask(q)"><span>{{ q.q }}</span><Icon n="right" :s="14" /></button></li>
          </ul>
        </template>
      </div>
    </section>
  </Transition>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, ui, toggleTheme, openAdd, openStart, lastAt, toast } from '../lib/store'
import { LIVE } from '../lib/mode'
import { FORMAT_TEXT, MAX_MB } from '../lib/files'
import { chat } from '../lib/guideChat'
import MascotLive from './MascotLive.vue'
import MascotMark from './MascotMark.vue'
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
const ms = computed(() => (vw.value < 720 ? 46 : 62)) // 마스코트 크기 (휴대폰은 작게: 화면 글자를 덜 가림)
const FABv = computed(() => ms.value + 12) // 버튼(안쪽 여백 6씩 포함)
const side = ref('r') // 마스코트가 창의 어느 쪽에 있나
// 한 번에 하나만: 챗봇을 열면 알림 · 계정 메뉴는 닫힘
const open = computed({ get: () => ui.pop === 'bot', set: (v) => { if (v) ui.pop = 'bot'; else if (ui.pop === 'bot') ui.pop = null } })

// ───── 창 크기: 화면 크기에 맞춰 자동 (가로 340~420, 세로는 상단 바 아래 남는 높이에서 최대 640)
const headerHeight = () => vw.value < 720 ? 96 : HDR
const maxH = () => vh.value - headerHeight() - 16
const fit = () => ({ w: Math.round(Math.min(vw.value - 16, Math.max(320, Math.min(420, vw.value * 0.3)))), h: Math.round(Math.max(360, Math.min(640, maxH()))) })
// 창 위치: 마스코트 자리 위로 (우측 절반이면 마스코트 우측 끝에, 좌측 절반이면 좌측 끝에 맞춤. 아래도 마스코트 아래 끝에 맞춤)
const panelStyle = computed(() => {
  const { w, h } = fit()
  const FAB = FABv.value
  const fabLeft = vw.value - pos.value.r - FAB
  const fabBottom = vh.value - pos.value.b
  const onRight = fabLeft + FAB / 2 > vw.value / 2
  const left = Math.max(8, Math.min(onRight ? fabLeft + FAB - w : fabLeft, vw.value - w - 8))
  const top = Math.max(headerHeight() + 8, Math.min(fabBottom - h, vh.value - h - 8))
  side.value = onRight ? 'r' : 'l'
  return { left: left + 'px', top: top + 'px', width: w + 'px', height: Math.min(h, vh.value - top - 8) + 'px' }
})
const onResize = () => { vw.value = window.innerWidth; vh.value = window.innerHeight }

let modalObs = null
const panelEl = ref(null)
// 창 밖을 누르면 닫힘 (마스코트는 창에 가려져 있으므로 마스코트 버튼도 '밖')
function outside(e) {
  if (!open.value || panelEl.value?.contains(e.target)) return
  if (e.target.closest?.('.gb-fabw')) return // 마스코트 버튼은 자기가 열고 닫음
  if (e.target.closest?.('.thm')) return // 다크/라이트 전환은 열려 있는 창을 닫지 않음
  open.value = false
}
let drag = null, moved = false
// 터치(폰 · 태블릿): 마우스가 없어 올려 문지르기 · 우클릭이 안 되므로
//   좌우로 문지르면(방향이 두 번 바뀌면) 쓰다듬기(자리는 그대로), 길게 누르면 네잎클로버
let lpT = 0, lpFired = false, menuAt = 0
function startDrag(e) {
  lpFired = false // 지난번 길게 누르기 뒤 click이 안 와도(안드로이드) 다음 탭이 막히지 않게
  if (e.target.closest('header button')) return
  const onFab = !!e.target.closest('.gb-fab')
  drag = { x: e.clientX, y: e.clientY, r: pos.value.r, b: pos.value.b, touch: onFab && e.pointerType !== 'mouse', flips: 0, petting: false }
  moved = false
  if (drag.touch) {
    petX = null; petDir = 0
    clearTimeout(lpT)
    lpT = setTimeout(() => { if (!moved && drag) { lpFired = true; onMenu() } }, 550)
  }
  window.addEventListener('pointermove', onDrag)
  window.addEventListener('pointerup', endDrag, { once: true })
  window.addEventListener('pointercancel', endDrag, { once: true })
}
function onDrag(e) {
  const dx = e.clientX - drag.x, dy = e.clientY - drag.y
  if (Math.abs(dx) + Math.abs(dy) > 4) { moved = true; clearTimeout(lpT) }
  if (drag.touch) {
    if (rub(e.clientX)) drag.flips++
    if (drag.flips >= 2 && !drag.petting) { drag.petting = true; pos.value = { r: drag.r, b: drag.b } } // 문지르기로 판단: 끌던 자리는 되돌림
    if (drag.petting) return
  }
  pos.value = { r: Math.min(window.innerWidth - 80, Math.max(8, drag.r - dx)), b: Math.min(window.innerHeight - HDR - FABv.value - 8, Math.max(8, drag.b - dy)) }
}
function endDrag() {
  clearTimeout(lpT)
  window.removeEventListener('pointermove', onDrag)
  window.removeEventListener('pointerup', endDrag)
  window.removeEventListener('pointercancel', endDrag)
}
// 우클릭 · 길게 누르기 (안드로이드는 길게 누르면 contextmenu도 와서 한 번만)
function onMenu() {
  if (Date.now() - menuAt < 700) return
  menuAt = Date.now()
  popUp()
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
  setTimeout(() => { hearts.value = hearts.value.filter((x) => x.id !== h.id) }, 1300) // id로 비교 (반응형 목록 안은 프록시라 객체 비교가 안 맞음)
}
function pet(e) {
  if (e.buttons || e.pointerType !== 'mouse') return // 누른 채 움직이면 끌기 (터치는 끌기 중에 rub으로)
  rub(e.clientX)
}
// 좌우 문지르기 한 번: 방향이 바뀌면 에너지 + (바뀐 경우 true)
function rub(x) {
  if (fullBusy) return false
  if (petX == null) { petX = x; return false }
  const step = x - petX
  if (Math.abs(step) < 6) return false
  const d = Math.sign(step)
  petX = x
  const flip = !!petDir && d !== petDir
  if (flip) {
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
  return flip
}
// 에너지 가득: 하트가 한꺼번에 터지고 한마디
function full() {
  fullBusy = true
  mascotShow('love', 2200)
  for (let k = 0; k < 7; k++) heart(true)
  const msg = name.value ? `${name.value}님 덕분에 힘이 나요!` : '힘이 나요!'
  say(msg, 2600, true)
  setTimeout(() => { energy.value = 0; petShow.value = false; fullBusy = false }, 1800)
}
// 쓰다듬지 않으면 에너지가 천천히 줄어듦
const decayT = setInterval(() => { if (energy.value > 0 && Date.now() - lastPet > 1500 && !fullBusy) energy.value = Math.max(0, energy.value - 4) }, 1000)
function clickFab(e) {
  if (lpFired) { lpFired = false; moved = false; return } // 길게 눌러 클로버를 뿌렸으면 창은 열지 않음
  if (moved && e.detail !== 0) { moved = false; return }
  moved = false
  open.value = !open.value
}
// ───── 응원 말풍선 (창이 닫혀 있을 때만). 진행 상태 · 새 알림은 알려 주지 않음 (상단 바 알림이 있으므로)
// 응원: 30초 넘게 가만히 있으면 한마디 (6초 동안, 다음은 2분 뒤부터)
// 응원 한마디만 (팁은 넣지 않음)
const CHEERS = [(n) => `${n}님, 잘 하고 있어요!`, (n) => `${n}님, 오늘도 한 걸음 더 가 봐요!`, (n) => `${n}님의 발표를 응원합니다!`]
function say(t, ms = 6000, pink = false) { clearTimeout(cheerT); cheer.value = t; cheerPink.value = pink; cheerT = setTimeout(() => (cheer.value = ''), ms) }
const cheer = ref('')
const cheerPink = ref(false) // 쓰다듬어 힘이 날 때: 분홍 말풍선
// 우클릭: 네잎클로버가 위쪽 사방으로 와르르 퍼졌다가 떨어짐 (행운 뿌리기)
// 하트 모양 잎(끝이 가운데를 향함). 네 장을 90도씩 돌려 붙이고 전체를 45도 기울임
// 잎 색: 연두 · 초록 · 진초록 · 민트 · 올리브 (잎 · 테두리 · 줄기)
const CLOVER_C = [['#7fd45a', '#4c9e2f'], ['#3fbf5a', '#24873a'], ['#2a9a4a', '#17682f'], ['#5ccf9a', '#2f8f66'], ['#a6c94a', '#6d8a24'], ['#46b86e', '#2a7d47']]
const LEAF = 'M16 16 C12.6 13.4 9.6 10.6 10.4 7.2 C11 4.6 14.4 4.2 16 6.6 C17.6 4.2 21 4.6 21.6 7.2 C22.4 10.6 19.4 13.4 16 16 Z'
const clovers = ref([])
let pid = 0, popN = 0
function popUp() {
  if (sleeping.value) { sleeping.value = false }
  mascotShow(['wink', 'happy', 'wow'][popN++ % 3], 1200)
  const N = 12
  const burst = Array.from({ length: N }, (_, k) => {
    const from = side.value === 'r' ? -165 : -105 // 위쪽, 화면 안쪽(마스코트 반대편)으로 기울게 뿌림: 화면 밖으로 안 나가게
    const a = (from + (90 * k) / (N - 1) + (Math.random() - 0.5) * 12) * (Math.PI / 180)
    const dist = 60 + Math.random() * 60
    return { id: ++pid, x: Math.round(Math.cos(a) * dist), y: Math.round(Math.sin(a) * dist), r: Math.round((Math.random() - 0.5) * 300), s: (0.8 + Math.random() * 0.6).toFixed(2), d: (Math.random() * 0.15).toFixed(2), c: CLOVER_C[(k + popN) % CLOVER_C.length] }
  })
  clovers.value = [...clovers.value.slice(-24), ...burst]
  const ids = new Set(burst.map((b) => b.id))
  // id로 지움: 객체로 비교하면 (반응형 프록시라) 안 지워져서 남은 클로버가 다른 창을 닫을 때 다시 터졌음
  setTimeout(() => { clovers.value = clovers.value.filter((x) => !ids.has(x.id)) }, 2300)
}
let lastAct = Date.now(), lastCheer = 0, ci = 0, idleT = 0, cheerT = 0
const touch = () => { lastAct = Date.now(); if (sleeping.value) { sleeping.value = false; mascotShow('wow', 900) } } // 졸다가 깸
const bubble = computed(() => cheer.value)
onMounted(() => {
  window.addEventListener('resize', onResize)
  // 다른 창(.modal: 심사 시작 · 제안 추가 등)이 열리면 가이드를 닫음 → 그 창을 닫아도 가이드가 다시 떠 있지 않음
  // 다른 창이 열리면 날고 있던 클로버 · 하트도 바로 지움 (창이 닫혀 마스코트가 다시 보일 때 다시 터지지 않게)
  // 새로 붙은 것 안에 .modal 이 있을 때만 (창 안의 드롭다운 목록 등이 body에 붙을 때는 그대로)
  const hasModal = (n) => n.nodeType === 1 && (n.classList.contains('modal') || n.querySelector('.modal'))
  modalObs = new MutationObserver((ms) => {
    if (!ms.some((m) => [...m.addedNodes].some(hasModal))) return
    if (open.value) open.value = false
    if (clovers.value.length) clovers.value = []
    if (hearts.value.length) hearts.value = []
  })
  modalObs.observe(document.body, { childList: true })
  document.addEventListener('pointerdown', outside, true)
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
  modalObs?.disconnect()
  document.removeEventListener('pointerdown', outside, true)
  for (const ev of ['pointermove', 'keydown', 'wheel']) window.removeEventListener(ev, touch)
  clearInterval(idleT); clearInterval(decayT); clearTimeout(petHideT); clearTimeout(cheerT); clearInterval(typeT); clearTimeout(waitT)
  // 답을 쓰는 중에 화면을 옮기면 그 답은 다 쓴 것으로 남김
  const last = log.value.at(-1)
  if (last && !last.me && !last.done) Object.assign(last, { wait: false, n: Infinity, done: true })
  typing.value = false
})

// ───── 질문 · 답 (모두 '기능 안내'. 답 아래 바로 가기 버튼)
// 답은 '어디 → 어디' 경로 위주로 짧게. 꼭 넣는 것은 '필수', 아니면 '선택'. 위치는 좌측 · 우측
// 굵게(**)는 답마다 '어디로 가는지' 한 곳만 (많으면 오히려 안 읽힘)
const FAQ = [
  { c: '시작하기', qs: [
    { q: '제안은 어떻게 추가하나요?', a: '**홈 → 내 제안 → 제안 추가**\n1단계에서 제안 이름과 발표 예정일을, 2단계에서 자료를 등록합니다.\nRFP · 제안서는 필수, 예상 Q&A · 참고자료는 선택입니다.', acts: [{ t: '제안 추가 바로가기', run: 'add' }] },
    { q: '어떤 파일을 올릴 수 있나요?', a: `형식: ${FORMAT_TEXT.replaceAll(', ', ' · ')}\n크기: **파일당 ${MAX_MB}MB까지**\n암호가 걸린 PDF는 암호를 풀고 올려 주세요.` },
    { q: '자료 분석은 얼마나 걸리나요?', a: '**홈 → 내 제안** 목록에서 진행률을 볼 수 있습니다.\n자료 분석 → 심사위원 생성 → 질문 생성 순서로 진행됩니다.\n끝나면 알림으로 알려 드립니다.' },
    { q: '심사는 어떻게 시작하나요?', a: '**홈 → 내 제안 → 심사 시작**\n모드 선택 → 심사위원 확인 → 장치 점검 → 시작 순서입니다.', acts: [{ t: '심사 시작 바로가기', run: 'start' }] },
    { q: '지운 제안을 되살릴 수 있나요?', a: '**내 정보 → 삭제 내역**\n지운 제안 · 현장데이터를 되돌리거나 완전히 지울 수 있습니다.', acts: [{ t: '삭제 내역 바로가기', to: '/account' }] },
  ] },
  { c: '연습·실전', qs: [
    { q: '연습 모드와 실전 모드의 다른 점은 무엇인가요?', a: '연습 모드: 원하는 위원만 골라 약한 부분을 반복해서 연습합니다.\n실전 모드: RFP 기본 위원(분야 고정) 5명과 추가한 위원 전원이 참여합니다. 연습 모드는 1~10명을 골라 진행합니다.' },
    { q: '질의응답 중에 나가면 어떻게 되나요?', a: '나가기 전에 한 번 더 확인합니다.\n멈춘 곳이 저장되어 **홈 → 내 제안**에서 이어서 할 수 있습니다.' },
  ] },
  { c: '심사위원', qs: [
    { q: '심사위원은 어떻게 바꾸나요?', a: '**심사 시작 → 심사위원 설정**\n분야 · 세부분야 · 직책 · 우호도 · 프로필을 바꾸거나 위원을 추가합니다.\n기본값을 누르면 자동 구성으로 되돌립니다.', acts: [{ t: '심사 시작 바로가기', run: 'start' }] },
    { q: '세부분야는 꼭 골라야 하나요?', a: '네, 위원마다 **1개 이상** 골라야 합니다.\n여러 개를 고를 수 있고, **전체 선택**을 누르면 그 분야의 세부분야를 모두 고릅니다.' },
    { q: '직책을 고르지 않으면 어떻게 되나요?', a: '분야에 맞는 직책이 **자동으로** 정해집니다.\n직책은 선택입니다.' },
    { q: '심사위원 구성을 저장해 둘 수 있나요?', a: '**심사위원 설정 → 구성 저장**\n저장한 구성은 구성 불러오기에서 다른 제안에도 쓸 수 있습니다.' },
    { q: '현장데이터는 어떻게 연결하나요?', a: '**심사위원 설정 → 위원 줄 우측 현장데이터 버튼**\n위원마다 같은 분야의 자료 한 건을 연결합니다.\n분야를 바꾸면 연결이 풀립니다.', acts: [{ t: '현장데이터 바로가기', to: '/data' }] },
  ] },
  { c: '결과', qs: [
    { q: '점수는 어떻게 매겨지나요?', a: '정확성 · 논리성 · 설득력 · 대응태도 4개 지표를 1~10점으로 채점합니다.\n그 점수를 **RFP 평가 항목 배점**으로 환산합니다.\n회차 결과에서 지표 이름을 누르면 채점 기준이 보입니다.' },
    { q: '대시보드는 어떻게 보나요?', a: '**상단 바 → 대시보드**\n종합: 분야별 점수와 낮은 점수 주제\n연습: 주제별 점수 변화\n실전: 회차별 점수 추이', acts: [{ t: '대시보드 바로가기', run: 'dash' }] },
    { q: '회차 결과는 어디서 보나요?', a: '**대시보드 → 회차 목록 → 회차 선택**\n점수 · 심사위원 구성 · 질문별 피드백을 볼 수 있습니다.', acts: [{ t: '대시보드 바로가기', run: 'dash' }] },
    { q: '보고서를 파일로 받을 수 있나요?', a: '**회차 결과 → 우측 상단 회차 보고서**\n누적 보고서는 대시보드에 있습니다.\n인쇄 화면에서 PDF로 저장합니다.' },
    { q: '북마크한 질문은 어디서 보나요?', a: '회차 결과에서 질문 우측 북마크를 누르면\n**대시보드 → 북마크 탭**에 모입니다.', acts: [{ t: '대시보드 바로가기', run: 'dash' }] },
  ] },
  { c: '현장데이터', qs: [
    { q: '현장데이터는 무엇인가요?', a: '실제 심사나 발표 리허설에서 받은 질문과 답변입니다.\n등록해 두면 **같은 분야 AI 심사위원이 질문을 만들 때 참고**합니다.', acts: [{ t: '현장데이터 바로가기', to: '/data' }] },
    { q: '현장데이터에는 무엇을 넣나요?', a: '자료 이름과 질문마다 **분야 · 받은 질문**을 넣습니다.\n출처(실제 심사 · 발표 리허설)와 답변, 출처 프로젝트는 선택입니다.', acts: [{ t: '현장데이터 등록 바로가기', to: '/data?new=1' }] }, // 현장데이터 화면에서 등록 창까지
    { q: '제안이 없어도 등록할 수 있나요?', a: '네, **상단 바 → 현장데이터**에서 언제든 등록할 수 있습니다.\n심사위원 연결은 제안을 만든 뒤 심사위원 설정에서 합니다.' },
  ] },
]
const total = FAQ.reduce((n, c) => n + c.qs.length, 0)
const maxRows = Math.max(...FAQ.map((c) => c.qs.length)) // 질문 목록 높이 = 가장 긴 분류 (스크롤 없이 · 분류를 바꿔도 높이 그대로)
// 대화는 lib/guideChat 에 둠: 화면을 옮겨도 남음 ('새 대화'로 지움)
const { cat, menu, log } = chat
const me = store.user?.email || store.user?.id || null
if (chat.owner !== me) { chat.owner = me; log.value = []; menu.value = true; cat.value = 0 } // 다른 계정이면 새 대화
const logEl = ref(null)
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
  bot.segs = parse(lines(q.a))
  const len = bot.segs.reduce((n, g) => n + g.t.length, 0)
  bot.n = 0
  typing.value = true
  waitT = setTimeout(() => {
    bot.wait = false
    typeT = setInterval(() => {
      bot.n += 3
      if (bot.n >= len) { clearInterval(typeT); bot.done = true; typing.value = false }
      scrollEnd()
    }, 16)
  }, 380)
}
// **굵게** 표시를 조각으로: [{ t, b }]
function parse(t) {
  return t.split(/(\*\*[^*]+\*\*)/).filter(Boolean).map((x) => (x.startsWith('**') ? { t: x.slice(2, -2), b: true } : { t: x, b: false }))
}
// 타자 치는 중이면 보인 글자 수만큼만
function shown(m) {
  let left = m.n ?? Infinity
  const out = []
  for (const g of m.segs || []) {
    if (left <= 0) break
    out.push({ t: g.t.slice(0, left), b: g.b })
    left -= g.t.length
  }
  return out
}
// 답은 문장마다 줄을 바꿔 읽기 쉽게 (창이 좁아도 문장 단위로 끊김)
const lines = (t) => t.replace(/([.?!])\s+(?=\S)/g, '$1\n')
const typing = ref(false)
let typeT = 0, waitT = 0
async function scrollEnd() { await nextTick(); logEl.value?.scrollTo({ top: logEl.value.scrollHeight }) }
const restart = () => { clearInterval(typeT); clearTimeout(waitT); typing.value = false; log.value = []; menu.value = true; cat.value = 0 }
// 대시보드: 보고 있는 제안, 없으면 최근 연습한 제안
// 실서버는 제안 목록에 회차가 안 와서(sessions 빈 배열) 회차 수(sessionCount)로 봄
const hasRuns = (p) => (p.live ? p.sessionCount > 0 : p.sessions.length > 0)
function dashId() {
  const cur = store.proposals.find((p) => String(p.id) === String(route.params.id) && hasRuns(p))
  return cur?.id || store.proposals.filter(hasRuns).sort((a, b) => lastAt(b) - lastAt(a))[0]?.id
}
function act(a) {
  if (a.to) { open.value = false; return router.push(a.to) }
  if (a.run === 'theme') return toggleTheme()
  if (a.run === 'add') { open.value = false; if (route.path !== '/') return router.push('/').then(() => openAdd()); return openAdd() } // 홈으로 옮긴 뒤 제안 추가 창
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
.gb-fab { display: block; padding: 6px; border: 0; border-radius: 22px; background: none; cursor: grab; touch-action: none; user-select: none; -webkit-user-select: none; -webkit-touch-callout: none }
.gb-fab:active { cursor: grabbing }
/* 상태 말풍선: 마스코트 머리 옆 */
.gb-st { position: absolute; bottom: calc(var(--ms) - 4px); margin: 0; padding: 7px 11px; border-radius: 12px; background: var(--card); border: 1px solid color-mix(in srgb, var(--pri) 35%, var(--line)); box-shadow: 0 10px 24px -12px rgba(40, 20, 120, .45); font-size: 12.5px; font-weight: 700; color: var(--chipT); white-space: nowrap; cursor: pointer }
.gb-st.to-r { right: calc(var(--ms) - 4px); border-bottom-right-radius: 4px } .gb-st.to-l { left: calc(var(--ms) - 4px); border-bottom-left-radius: 4px }
.gb-st-enter-active, .gb-st-leave-active { transition: opacity .25s, transform .3s cubic-bezier(.3, 1.5, .5, 1) }
.gb-st-enter-from, .gb-st-leave-to { opacity: 0; transform: translateY(6px) scale(.9) }

.gb { position: fixed; z-index: 41; display: flex; flex-direction: column; border-radius: 18px; background: var(--card); border: 1px solid color-mix(in srgb, var(--pri) 35%, var(--line)); box-shadow: 0 24px 60px -24px rgba(40, 20, 120, .45) }
.gb-enter-active, .gb-leave-active { transition: opacity .2s, transform .25s cubic-bezier(.2, .7, .2, 1) }
.gb-enter-from, .gb-leave-to { opacity: 0; transform: translateY(16px) scale(.97) }
/* 창이 열린 동안 마스코트는 창 뒤에 가려짐 */
.gb-fabw.hid { opacity: 0; pointer-events: none; transition: opacity .15s }
header { border-radius: 18px 18px 0 0; display: flex; align-items: center; gap: 4px; padding: 10px 10px 10px 18px; border-bottom: 1px solid var(--line); cursor: grab; touch-action: none; user-select: none }
header b { flex: 1; font-size: 15px; font-weight: 800; color: var(--chipT) }
header button { width: 30px; height: 30px; border: 0; border-radius: 8px; background: none; color: var(--ink2); display: flex; align-items: center; justify-content: center; cursor: pointer }
header button:hover { background: var(--seg); color: var(--ink) }
.gb-log { flex: 1; min-height: 0; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 10px }
.bot { display: flex; align-items: flex-start; gap: 8px; max-width: 92% }
/* 채팅방처럼: 왼쪽에 로고 + 말풍선 */
.bot .gb-av { flex: none; width: 30px; height: 30px; display: flex; align-items: center; justify-content: center } /* 로고만 (원 없이, 상단 바 로고와 같은 정색) */
.bot .bm { min-width: 0; display: flex; flex-direction: column; align-items: flex-start; gap: 6px }
.bot p b { font-weight: 700; color: var(--chipT) }
.bot p, .me p { margin: 0; padding: 9px 13px; border-radius: 14px; font-size: 13.5px; line-height: 1.6; white-space: pre-line; word-break: keep-all; overflow-wrap: anywhere } /* 문장마다 줄바꿈 · 낱말 중간에서 안 끊김 */
.bot p { background: color-mix(in srgb, var(--pri) 9%, var(--card)); border: 1px solid color-mix(in srgb, var(--pri) 16%, transparent); border-top-left-radius: 4px; color: var(--ink) } /* 라이트에서도 흰 창과 구분되게 */
header .gb-reset { color: var(--ink3) } /* 대화 기록 초기화: 아이콘만 (닫기 버튼과 같은 크기) */
header .gb-reset:hover { color: var(--pri) }
.me { display: flex; justify-content: flex-end } .me p { max-width: 82%; background: var(--pri); color: #fff; border-top-right-radius: 4px; font-weight: 600 }
.acts { display: flex; flex-wrap: wrap; gap: 6px }
.acts button { display: inline-flex; align-items: center; gap: 4px; height: 30px; padding: 0 10px 0 12px; border: 1px solid color-mix(in srgb, var(--pri) 45%, var(--line)); border-radius: 15px; background: var(--card); font: inherit; font-size: 12.5px; font-weight: 700; color: var(--chipT); cursor: pointer }
.acts button:hover { background: var(--pri); border-color: var(--pri); color: #fff }
/* 질문 목록 */
.gb-q { flex: none; display: flex; flex-direction: column; border-top: 1px solid var(--line); border-radius: 0 0 18px 18px; background: color-mix(in srgb, var(--soft) 55%, var(--card)) }
.gb-q.fold { background: var(--card) }
.gb-tabs { flex: none; display: flex; align-items: center; gap: 6px; padding: 10px 10px 8px }
/* 분류: 회색 트랙 안에서 칸이 폭을 나눠 가짐(우측 빈칸 없음), 고른 칸만 흰 알약 */
.gb-seg { flex: 1; min-width: 0; display: flex; padding: 3px; border-radius: 10px; background: var(--seg) }
.gb-seg button { flex: 1 1 auto; min-width: 0; height: 28px; padding: 0 6px; border: 0; border-radius: 8px; background: none; font: inherit; font-size: 12.5px; font-weight: 700; color: var(--ink3); cursor: pointer; white-space: nowrap; transition: background .15s, color .15s }
.gb-seg button:hover { color: var(--ink) }
.gb-seg button.on { background: var(--card); color: var(--chipT); box-shadow: 0 1px 3px rgba(20, 10, 60, .14) }
/* 접기: 서랍 손잡이처럼 목록 위 가운데 */
.gb-fold { align-self: center; width: 56px; height: 16px; margin: 4px 0 -6px; padding: 0; border: 0; border-radius: 8px; background: none; color: var(--ink4); cursor: pointer; display: flex; align-items: center; justify-content: center }
.gb-fold:hover { background: var(--seg); color: var(--ink) }
.gb-ql { list-style: none; margin: 0; padding: 0 10px 10px; min-height: calc(var(--rows) * 39px + 9px); max-height: 46vh; overflow-y: auto } /* 가장 긴 분류에 맞춘 높이 (분류를 바꿔도 높이 그대로) */
.gb-ql li + li { border-top: 1px solid var(--line) }
.gb-ql button { width: 100%; min-height: 38px; display: flex; align-items: center; gap: 8px; padding: 6px 6px 6px 8px; border: 0; border-radius: 8px; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink); text-align: left; cursor: pointer }
.gb-ql button span { flex: 1; min-width: 0; line-height: 1.4; word-break: keep-all; overflow-wrap: anywhere } /* 길면 줄바꿈 (잘리지 않게) */
.gb-ql button :deep(svg) { flex: none; color: var(--ink4); transition: transform .15s, color .15s }
.gb-ql button:hover { background: var(--card); color: var(--chipT) } .gb-ql button:hover :deep(svg) { color: var(--chipT); transform: translateX(2px) }
.gb-more { display: flex; align-items: center; gap: 6px; width: 100%; height: 44px; padding: 0 16px; border: 0; border-radius: 0 0 18px 18px; background: none; font: inherit; font-size: 13px; font-weight: 700; color: var(--chipT); cursor: pointer }
.gb-more small { margin-left: auto; font-size: 12px; font-weight: 600; color: var(--ink3) }
.gb-more:hover { background: var(--soft) }
/* 답 쓰는 중 … */
.bot p.dots { display: flex; gap: 4px; padding: 13px 14px }
.dots i { width: 6px; height: 6px; border-radius: 50%; background: var(--ink4); animation: gb-dot 1s ease-in-out infinite }
.dots i:nth-child(2) { animation-delay: .15s } .dots i:nth-child(3) { animation-delay: .3s }
@keyframes gb-dot { 0%, 100% { opacity: .35; transform: none } 50% { opacity: 1; transform: translateY(-2px) } }
.acts-enter-active { transition: opacity .25s, transform .25s } .acts-enter-from { opacity: 0; transform: translateY(4px) }
/* 졸기: z 글자가 차례로 떠오름 */
.gb-zz { position: absolute; bottom: var(--ms); width: 40px; height: 40px; pointer-events: none }
.gb-zz.to-r { left: calc(var(--ms) * .7) } .gb-zz.to-l { right: calc(var(--ms) * .7); transform: scaleX(-1) }
.gb-zz i { position: absolute; left: 0; bottom: 0; font: 800 13px/1 Pretendard, sans-serif; font-style: normal; color: var(--chipT); opacity: 0; animation: zz 2.4s ease-out infinite }
.gb-zz.to-l i { transform: scaleX(-1) }
.gb-zz i:nth-child(2) { animation-delay: .8s; font-size: 15px } .gb-zz i:nth-child(3) { animation-delay: 1.6s; font-size: 18px }
@keyframes zz { 0% { opacity: 0; translate: 0 0 } 20% { opacity: 1 } 100% { opacity: 0; translate: 16px -30px } }
/* 쓰다듬기: 에너지 막대 · 하트 */
.gb-en { position: absolute; left: 50%; bottom: calc(var(--ms) + 18px); translate: -50% 0; width: 46px; height: 7px; padding: 1px; border-radius: 5px; background: var(--card); border: 1px solid color-mix(in srgb, var(--pri) 35%, var(--line)); box-shadow: 0 4px 10px -6px rgba(40, 20, 120, .4) }
.gb-en i { display: block; height: 100%; border-radius: 3px; background: linear-gradient(90deg, #a78bff, #ff6b9a); transition: width .25s ease-out }
.gb-en-enter-active, .gb-en-leave-active { transition: opacity .25s } .gb-en-enter-from, .gb-en-leave-to { opacity: 0 }
.gb-hearts { position: absolute; left: 50%; bottom: calc(var(--ms) + 4px); width: 0; height: 0; pointer-events: none }
.gb-hearts svg { position: absolute; left: var(--hx); bottom: 0; width: 16px; height: 16px; translate: -50% 0; fill: #ff5c8a; opacity: 0; animation: gb-heart 1.2s ease-out var(--hd) forwards }
@keyframes gb-heart { 0% { opacity: 0; transform: translateY(6px) scale(calc(var(--hs) * .5)) } 20% { opacity: 1; transform: translateY(-4px) scale(var(--hs)) } 100% { opacity: 0; transform: translateY(-46px) scale(var(--hs)) } }
@media (prefers-reduced-motion: reduce) { .gb-zz i, .gb-hearts svg { animation: none; opacity: 1 } }
/* 졸기: 아주 느리게 우측으로만 살짝 기울었다가 돌아옴 (눈은 감은 채, 깜빡이지 않음) */
.gb-fabw.dozing .gb-fab { transform-origin: 50% 92%; animation: gb-doze 7s ease-in-out infinite }
@keyframes gb-doze { 0%, 12% { rotate: 0deg; translate: 0 0 } 55%, 62% { rotate: 7deg; translate: 1px 2px } 100% { rotate: 0deg; translate: 0 0 } }
/* 분홍 말풍선: 쓰다듬어 힘이 날 때 */
.gb-st.pink { background: #fff4f8; border-color: #f7cfdd; color: #c7668a }
:global([data-theme='dark']) .gb-st.pink { background: #33262d; border-color: #5c4350; color: #eab8cb }
/* 우클릭: 네잎클로버를 위로 뿌리면 퍼졌다가 떨어지며 서서히 사라짐 (행운 뿌리기) */
.gb-clovers { position: absolute; left: 50%; top: 45%; width: 0; height: 0; pointer-events: none }
.gb-clovers svg { position: absolute; left: -12px; top: -12px; width: 24px; height: 24px; opacity: 0; overflow: visible; animation: gb-cl-move 2s var(--cd) both, gb-cl-spin 2s linear var(--cd) both, gb-cl-fade 2s ease-out var(--cd) both; filter: drop-shadow(0 2px 2px rgba(20, 90, 40, .28)) }
.gb-clovers .leaf { fill: var(--cf); stroke: var(--ck); stroke-width: .7 }
.gb-clovers .vein { stroke: #c9f2d1; stroke-width: .8; stroke-linecap: round; opacity: .75 }
.gb-clovers .stem { fill: none; stroke: var(--ck); stroke-width: 1.6; stroke-linecap: round }
.gb-clovers .core { fill: var(--ck) }
/* 던진 것처럼: 위로 빠르게 퍼졌다가(감속) 중력처럼 점점 빨라지며 떨어짐. 회전은 내내 일정하게, 끝 무렵에만 서서히 투명해짐 */
@keyframes gb-cl-move {
  0% { translate: 0 0; animation-timing-function: cubic-bezier(.2, .8, .4, 1) }
  30% { translate: var(--cx) var(--cy); animation-timing-function: cubic-bezier(.45, 0, .85, .55) }
  100% { translate: calc(var(--cx) * 1.25) calc(var(--cy) + 110px) }
}
@keyframes gb-cl-spin { from { rotate: 0deg } to { rotate: var(--cr) } }
@keyframes gb-cl-fade { 0% { opacity: 0; scale: .2 } 12% { opacity: 1; scale: var(--cs) } 65% { opacity: 1 } 100% { opacity: 0; scale: var(--cs) } }
@media (prefers-reduced-motion: reduce) { .gb-clovers svg { animation-duration: .01s } }
@media (prefers-reduced-motion: reduce) { .gb-fabw.dozing .gb-fab { animation: none } }
</style>

<style>
/* 모달(심사 시작 · 심사위원 설정 등)이 열려 있으면 챗봇을 숨김: 확인 버튼을 가리지 않게 */
body:has(.modal) .gb-fabw, body:has(.modal) .gb { display: none }
</style>
