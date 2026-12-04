<!-- 상단 바 알림. 안 읽은 개수 숫자 · 마우스를 올리면 종이 살짝 흔들림 · 새 알림이 오면 한 번 흔들림.
     누르면 알림 목록 → 알림을 누르면 그 화면으로 이동하고 읽음.
     · 목업: 브라우저 안 알림(store.notis)
     · 백엔드 연결 모드: 서버 알림함(lib/notifications 의 inbox · markRead · destination. 받는 연결은 App에서 startInbox)
     · 알림을 누르면 그 알림의 작업으로 이동: 준비 끝 → 심사 시작 창 · 분석 실패 → 실패 이유 창 · 결과 → 회차 결과 · 현장데이터 → 그 데이터
     · 읽은 알림도 목록에 남음(숫자만 줄어듦). '읽지 않음' 스위치로 안 읽은 알림만 볼 수 있음
       (백엔드 연결 모드의 전체 목록은 GET /notifications?unread=false 로 따로 받음) -->
<template>
  <div class="nb" @click.stop>
    <button type="button" class="nb-btn" :class="{ ring, on: open }" :aria-label="unread ? `알림 ${unread}개 안 읽음` : '알림'" @click="open = !open" @mouseenter="shake">
      <Icon n="bell" :s="16" :w="2" />
      <Transition name="nb-n"><em v-if="unread" :key="unread">{{ unread > 9 ? '9+' : unread }}</em></Transition>
    </button>
    <Transition name="um">
      <div v-if="open" class="nb-pop" role="dialog" aria-label="알림">
        <div class="nb-h"><b>알림</b>
          <label class="nb-only"><input v-model="onlyUnread" type="checkbox" role="switch" /><i aria-hidden="true" />읽지 않음</label>
          <button type="button" class="nb-all" :disabled="!unread || busy" title="알림을 모두 읽음으로 표시" @click="readAll"><Icon n="ccheck" :s="14" :w="1.8" />모두 읽음</button>
        </div>
        <p v-if="LIVE && inbox.error" class="nb-err" role="alert">{{ inbox.error }} <button type="button" @click="refreshInbox()">다시 시도</button></p>
        <ul v-if="list.length">
          <li v-for="n in list" :key="n.id" :class="{ new: !n.read }" @click="go(n)">
            <span class="nb-ic" :class="kind(n).tone"><Icon :n="kind(n).icon" :s="18" :w="2" /></span>
            <!-- 첫 줄: 대상 이름(길면 …), 둘째 줄: 무슨 일인지 · 시간. 제안 이름 길이와 상관없이 같은 모양 -->
            <div class="nb-t"><b :title="n.pname">{{ n.pname }}</b><p>{{ text(n) }}</p><small>{{ ago(n.at) }}</small></div>
            <i v-if="!n.read" class="nb-dot" aria-label="안 읽음" />
          </li>
        </ul>
        <button v-if="LIVE && moreCursor" type="button" class="nb-more" :disabled="busy || loading" @click="loadMore">더 보기</button>
        <p v-if="!list.length" class="nb-none">{{ LIVE && loading ? '불러오는 중…' : onlyUnread ? '읽지 않은 알림이 없습니다.' : '알림이 없습니다.' }}</p>
      </div>
    </Transition>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, ui, getProposal, openStart, startMode, loadProjects, toast } from '../lib/store'
import { LIVE } from '../lib/mode'
import { inbox, destination, markRead, refreshInbox } from '../lib/notifications'
import { request } from '../lib/api'
import Icon from './Icon.vue'

const router = useRouter()
const route = useRoute()
// 한 번에 하나만: 알림을 열면 가이드 챗봇 · 계정 메뉴는 닫힘
const open = computed({ get: () => ui.pop === 'noti', set: (v) => { if (v) ui.pop = 'noti'; else if (ui.pop === 'noti') ui.pop = null } })
const ring = ref(false)
// 서버 알림을 이 화면의 모양으로: { id, type, pid, pname, sno, slabel, at, read, raw }
const fromServer = (n) => ({
  id: n.notificationId, type: n.type, pid: n.projectId, pname: n.projectTitle || '제안', sessionId: n.sessionId,
  slabel: `${n.sessionMode === 'REAL' ? '실전' : '연습'} ${n.sessionSeq}회차`, at: Date.parse(n.createdAt) || Date.now(), read: !!n.readAt, raw: n,
})
// 안 읽은 것만 보기 (이 브라우저에 기억)
const readPref = () => { try { return localStorage.getItem('ptsd-noti-only-unread') === '1' } catch { return false } }
const onlyUnread = ref(readPref())
watch(onlyUnread, (v) => { try { localStorage.setItem('ptsd-noti-only-unread', v ? '1' : '0') } catch { /* 저장 못 해도 됨 */ } ; if (open.value && LIVE && !v) loadAll() })
// 백엔드 연결 모드의 전체 목록 (읽은 것 포함)
const all = reactive({ items: [], nextCursor: null, loading: false })
async function loadAll(more = false) {
  if (all.loading || (more && !all.nextCursor)) return
  all.loading = true
  try {
    const page = await request('GET', '/notifications?unread=false' + (more ? '&cursor=' + encodeURIComponent(all.nextCursor) : ''))
    const items = more ? [...all.items, ...page.items] : page.items
    all.items = [...new Map(items.map((n) => [n.notificationId, n])).values()]
    all.nextCursor = page.nextCursor
  } catch (e) { inbox.error = e.message } finally { all.loading = false }
}
const serverList = computed(() => (onlyUnread.value ? inbox.items : all.items))
const list = computed(() => LIVE ? serverList.value.map(fromServer) : [...(store.notis || [])].filter((n) => !onlyUnread.value || !n.read).sort((a, b) => b.at - a.at))
const loading = computed(() => (onlyUnread.value ? inbox.loading : all.loading))
const moreCursor = computed(() => (onlyUnread.value ? inbox.nextCursor : all.nextCursor))
const loadMore = () => (onlyUnread.value ? refreshInbox(true) : loadAll(true))
const unread = computed(() => LIVE ? inbox.unreadCount : list.value.filter((n) => !n.read).length)
const busy = ref(false)
watch(open, (v) => { if (v && LIVE) { refreshInbox(); if (!onlyUnread.value) loadAll() } })
// 새 알림이 오거나 읽음이 바뀌면 열려 있는 전체 목록도 다시 받음
watch(() => inbox.unreadCount, () => { if (open.value && LIVE && !onlyUnread.value) loadAll() })
const close = () => { open.value = false }
onMounted(() => document.addEventListener('click', close))
onBeforeUnmount(() => document.removeEventListener('click', close))
function shake() { ring.value = false; requestAnimationFrame(() => { ring.value = true; setTimeout(() => (ring.value = false), 700) }) }
watch(unread, (v, o) => { if (v > o) shake() })

// 문구 · 아이콘은 type으로 프론트가 만듦 (서버는 type + 대상 id + 이름만)
const KIND = {
  PROJECT_ANALYSIS_DONE: { icon: 'n-doc', tone: 'pri', t: () => '심사 준비가 끝났습니다.' }, // 자료 분석 → 심사위원 → 질문까지 끝난 알림
  PROJECT_ANALYSIS_FAILED: { icon: 'n-alert', tone: 'bad', t: () => '자료 분석에 실패했습니다.' },
  QUESTIONS_READY: { icon: 'n-user', tone: 'pri', t: (n) => (n.regen ? '바꾼 심사위원 구성에 맞춰 질문을 다시 만들었습니다.' : '질문을 다 만들었습니다.') },
  SESSION_REPORT_READY: { icon: 'n-chart', tone: 'ok', t: (n) => `${n.slabel} 결과가 나왔습니다.` },
  SESSION_REPORT_FAILED: { icon: 'n-alert', tone: 'bad', t: (n) => `${n.slabel} 결과를 만들지 못했습니다.` },
  FIELD_DATA_READY: { icon: 'n-db', tone: 'pri', t: () => '현장데이터 정리가 끝났습니다.' },
}
const kind = (n) => KIND[n.type] || { icon: 'n-doc', tone: '', t: () => '새 알림이 있습니다.' }
const text = (n) => kind(n).t(n)
function ago(at) {
  const m = Math.floor((Date.now() - at) / 60000)
  if (m < 1) return '방금'
  if (m < 60) return `${m}분 전`
  if (m < 1440) return `${Math.floor(m / 60)}시간 전`
  return `${Math.floor(m / 1440)}일 전`
}
async function readAll() {
  if (!LIVE) { for (const n of store.notis) n.read = true; return }
  if (busy.value) return
  busy.value = true
  try { await markRead() } catch (e) { toast(e.message) } finally { busy.value = false }
}
// 백엔드 연결 모드: 읽음 처리 → (필요하면 목록 새로고침) → 그 화면으로. 질문이 다 됐으면 시작 창까지
async function goLive(n) {
  if (busy.value) return
  busy.value = true
  try {
    if (!await markRead(n.id)) return
    open.value = false
    const ready = n.type === 'QUESTIONS_READY' || n.type === 'PROJECT_ANALYSIS_DONE' // 준비 끝 알림: 누르면 심사 시작 창까지
    const failed = n.type === 'PROJECT_ANALYSIS_FAILED' // 분석 실패: 홈에서 실패 이유 창까지
    if (n.type === 'SESSION_REPORT_FAILED' || ready || failed) await loadProjects()
    if (failed) return router.push({ name: 'home', query: { project: n.pid, fail: '1' } })
    await router.push(destination(n.raw))
    if (ready) { const p = getProposal(n.pid); if (p) await openStart(p, startMode()) }
  } catch (e) { toast(e.message) } finally { busy.value = false }
}
function go(n) {
  if (LIVE) return goLive(n)
  n.read = true
  open.value = false
  const p = n.pid && getProposal(n.pid)
  if (n.type === 'FIELD_DATA_READY') return router.push({ path: '/data', query: n.fid ? { item: n.fid } : {} }) // 그 데이터를 펼친 채로
  if (n.pid && !p) return toast('지워진 제안입니다.')
  if (n.type === 'SESSION_REPORT_READY' && p.sessions.some((s) => s.no === n.sno)) return router.push(`/proposals/${p.id}/sessions/${n.sno}`)
  if (n.type === 'SESSION_REPORT_FAILED') return router.push(`/proposals/${p.id}/dashboard`)
  if (n.type === 'QUESTIONS_READY' || n.type === 'PROJECT_ANALYSIS_DONE') { if (route.path !== '/') router.push('/').then(() => openStart(p)); else openStart(p); return } // 준비 끝: 심사 시작 창
  if (n.type === 'PROJECT_ANALYSIS_FAILED') return router.push({ path: '/', query: { project: p.id, fail: '1' } }) // 실패 이유 창까지
  if (n.type === 'SESSION_REPORT_READY') return router.push(`/proposals/${p.id}/dashboard`) // 회차가 지워졌으면 대시보드
  router.push({ path: '/', query: { project: p.id } })
}
</script>

<style scoped>
.nb { position: relative }
.nb-btn { position: relative; width: 32px; height: 32px; border: 0; border-radius: 50%; background: rgba(255, 255, 255, .12); color: #fff; display: flex; align-items: center; justify-content: center; cursor: pointer; transition: background .15s }
.nb-btn:hover, .nb-btn.on { background: rgba(255, 255, 255, .24) }
.nb-btn :deep(svg) { transform-origin: 50% 10% }
.nb-btn.ring :deep(svg) { animation: nb-ring .7s ease-in-out }
@keyframes nb-ring { 0%, 100% { transform: rotate(0) } 15% { transform: rotate(16deg) } 30% { transform: rotate(-14deg) } 45% { transform: rotate(10deg) } 60% { transform: rotate(-6deg) } 75% { transform: rotate(3deg) } }
.nb-btn em { position: absolute; top: -5px; right: -6px; box-sizing: border-box; min-width: 20px; height: 20px; padding: 0 4px; border-radius: 10px; background: #ff4f6d; color: #fff; border: 2px solid #5a30e0; display: flex; align-items: center; justify-content: center; font-family: Pretendard, sans-serif; font-size: 11px; font-weight: 700; font-style: normal; line-height: 1; letter-spacing: 0; font-variant-numeric: tabular-nums } /* 숫자가 눌려 보이지 않게: 가로 · 세로 가운데, 굵기 한 단계 낮춤 */
.nb-n-enter-active { transition: transform .35s cubic-bezier(.3, 1.8, .5, 1) } .nb-n-enter-from { transform: scale(.3) }
.nb-pop { position: absolute; right: -8px; top: 46px; z-index: 30; width: 360px; border-radius: 18px; background: var(--card); color: var(--ink); border: 1px solid color-mix(in srgb, var(--pri) 35%, var(--line)); box-shadow: 0 24px 60px -24px rgba(40, 20, 120, .45); transform-origin: top right } /* 가이드 챗봇 창과 같은 모양 */
/* 위쪽 꼬리: 종을 가리킴 */
.nb-pop::before { content: ''; position: absolute; top: -8px; right: 20px; width: 14px; height: 14px; background: var(--card); border: 1px solid color-mix(in srgb, var(--pri) 35%, var(--line)); border-right: 0; border-bottom: 0; transform: rotate(45deg) }
.nb-h { display: flex; align-items: center; gap: 10px; padding: 14px 16px 12px 18px; border-bottom: 1px solid var(--line) }
.nb-h b { margin-right: auto }
.nb-h button:disabled { opacity: .4; cursor: default }
/* 모두 읽음: 테두리 없는 글자 버튼 (작은 동그라미 체크 + 글자) */
.nb-h .nb-all { display: inline-flex; align-items: center; gap: 4px; height: 26px; padding: 0 8px; margin-right: -6px; border-radius: 8px; font-size: 12px; font-weight: 600; color: var(--ink2) }
.nb-h .nb-all:hover:not(:disabled) { background: var(--seg); color: var(--chipT) }
/* 안 읽은 것만: 작은 켜고 끄기 스위치 */
.nb-only { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 600; color: var(--ink2); cursor: pointer; user-select: none }
.nb-only input { position: absolute; opacity: 0; pointer-events: none }
.nb-only i { position: relative; width: 28px; height: 16px; border-radius: 8px; background: var(--line2); transition: background .2s }
.nb-only i::after { content: ''; position: absolute; top: 2px; left: 2px; width: 12px; height: 12px; border-radius: 50%; background: #fff; box-shadow: 0 1px 2px rgba(0, 0, 0, .25); transition: transform .2s }
.nb-only input:checked + i { background: var(--pri) } .nb-only input:checked + i::after { transform: translateX(12px) }
.nb-only input:focus-visible + i { outline: 2px solid var(--pri); outline-offset: 2px }
.nb-h b { font-size: 15px; font-weight: 800; color: var(--chipT) }
.nb-h button { border: 0; background: none; font: inherit; font-size: 12.5px; font-weight: 700; color: var(--chipT); cursor: pointer }
ul { list-style: none; margin: 0; padding: 8px; max-height: 380px; overflow-y: auto }
li { position: relative; display: grid; grid-template-columns: 32px minmax(0, 1fr) 8px; gap: 10px; align-items: start; padding: 10px 8px; border-radius: 10px; cursor: pointer }
li:hover { background: var(--soft) }
.nb-t { min-width: 0 }
.nb-t b { display: block; font-size: 12px; font-weight: 600; color: var(--ink3); white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
li p { margin: 1px 0 0; font-size: 13.5px; line-height: 1.45; font-weight: 700; color: var(--ink2) }
li.new p { color: var(--ink) }
li small { display: block; margin-top: 2px; font-size: 12px; color: var(--ink3) }
.nb-ic { width: 32px; height: 32px; border-radius: 50%; display: flex; align-items: center; justify-content: center; background: var(--seg); color: var(--ink2) }
.nb-ic.pri { background: var(--chip); color: var(--pri) } .nb-ic.ok { background: var(--okBg); color: var(--ok) } .nb-ic.bad { background: var(--badBg); color: var(--bad) }
.nb-dot { width: 8px; height: 8px; margin-top: 6px; border-radius: 50%; background: var(--pri) }
.nb-err { margin: 0; padding: 10px 16px; font-size: 12.5px; color: var(--bad) } .nb-err button { border: 0; background: none; font: inherit; font-weight: 700; color: var(--chipT); cursor: pointer }
.nb-more { display: block; width: calc(100% - 16px); margin: 0 8px 8px; height: 34px; border: 0; border-radius: 8px; background: var(--soft); font: inherit; font-size: 12.5px; font-weight: 700; color: var(--chipT); cursor: pointer }
.nb-more:disabled { opacity: .5; cursor: default }
.nb-none { margin: 0; padding: 28px 0; text-align: center; font-size: 13px; color: var(--ink3) }
.um-enter-active, .um-leave-active { transition: opacity .2s ease, transform .24s cubic-bezier(.2, .7, .2, 1) }
.um-enter-from, .um-leave-to { opacity: 0; transform: translateY(-6px) scale(.97) }
@media (prefers-reduced-motion: reduce) { .nb-btn.ring :deep(svg) { animation: none } }

@media screen and (max-width: 719px) {
  .nb-pop { position: fixed; top: 48px; left: 12px; right: 12px; width: auto; max-height: calc(100dvh - 60px); overflow-y: auto }
}
</style>
