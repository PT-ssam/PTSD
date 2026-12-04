<template>
  <header class="hdr">
    <RouterLink to="/" style="display:flex;align-items:center;gap:12px">
      <!-- 로고: 움직임 없는 그림 (움직이는 마스코트는 가이드 챗봇만) -->
      <MascotMark :size="38" glass />
      <span class="hbrand">PTSD</span>
    </RouterLink>
    <!-- 메뉴는 늘 보임. 대시보드는 연습한 제안이 있어야 눌림, 일정은 제안이 없어도 씀 -->
    <nav class="hnav">
      <span :class="{ on: nav === '홈' }" @click="router.push('/')"><Icon n="home" :s="15" />홈</span>
      <span :class="{ on: nav === '대시보드', dis: !dashTarget }" @click="goDash"><Icon n="chart" :s="15" />대시보드</span>
      <span :class="{ on: nav === '현장데이터' }" @click="router.push('/data')"><Icon n="db" :s="15" />현장데이터</span>
      <!-- 일정은 따로 쓰는 기능이라 얇은 세로선으로 구분 -->
      <i class="hnav-sep" aria-hidden="true" />
      <span :class="{ on: nav === '일정' }" @click="router.push('/calendar')"><Icon n="cal" :s="15" />일정</span>
    </nav>
    <!-- 오른쪽: 알림 · 프로필 · 테마 순서 -->
    <div class="hr">
      <!-- 알림: 목업은 브라우저 안 알림, 백엔드 연결 모드는 서버 알림함(lib/notifications)을 같은 화면으로 -->
      <NotiBell v-if="store.user" />
      <span class="uchip" @click.stop="menu = !menu">
        <span class="av"><Icon n="user" :s="16" :w="2" /></span>{{ store.user?.name }}<em v-if="store.user?.role === 'admin'" class="admb">관리자</em><Icon n="down" :s="14" />
      </span>
      <!-- 테마 전환: 다크일 때 해(라이트로), 라이트일 때 달(다크로) -->
      <button class="thm" :aria-label="store.theme === 'dark' ? '라이트 모드로' : '다크 모드로'" @click.stop="toggleTheme()"><!-- stop: 테마만 바꾸고 열려 있는 알림 · 메뉴는 그대로 -->
        <Icon :n="store.theme === 'dark' ? 'sun' : 'moon'" :s="13" />
      </button>
    </div>
    <Transition name="um">
    <div v-if="menu" class="umenu" @click.stop>
      <div class="umh"><span class="av"><Icon n="user" :s="16" :w="2" /></span><div><b>{{ store.user?.name }}</b><small>{{ store.user?.email }}</small></div></div>
      <!-- 내 정보: 계정 정보 · 삭제 내역을 함께 보는 화면 -->
      <div class="umi" @click="go('/account')"><Icon n="user" :s="15" />내 정보</div>
      <div v-if="store.user?.role === 'admin'" class="umi" @click="go('/admin/dashboard')"><Icon n="chart" :s="15" />운영자 대시보드</div>
      <div v-if="store.user?.role === 'admin'" class="umi" @click="go('/admin/users')"><Icon n="lock" :s="15" />계정 관리</div>
      <div class="umi" @click="doLogout"><Icon n="out" :s="15" />로그아웃</div>
    </div>
    </Transition>
  </header>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, ui, logout, toggleTheme, lastAt } from '../lib/store'
import Icon from './Icon.vue'
import MascotMark from './MascotMark.vue'
import NotiBell from './NotiBell.vue'

defineProps({ nav: String })
const router = useRouter()
const route = useRoute()
const menu = computed({ get: () => ui.pop === 'menu', set: (v) => { if (v) ui.pop = 'menu'; else if (ui.pop === 'menu') ui.pop = null } }) // 한 번에 하나만
const close = () => { menu.value = false }
onMounted(() => document.addEventListener('click', close))
onBeforeUnmount(() => document.removeEventListener('click', close))

// 대시보드: 보고 있는 제안, 없으면 최근 연습한 제안 (LIVE 모드는 READY 프로젝트 포함)
const hasDash = (p) => p.sessions.length || (p.live && p.server === 'READY')
const dashTarget = computed(() => {
  const cur = store.proposals.find((p) => p.id === route.params.id && hasDash(p))
  if (cur) return cur.id
  const withS = store.proposals.filter(hasDash).sort((a, b) => lastAt(b) - lastAt(a))
  return withS[0]?.id
})
function goDash() { if (dashTarget.value) router.push(`/proposals/${dashTarget.value}/dashboard`) }
function go(p) { menu.value = false; router.push(p) }
async function doLogout() { menu.value = false; await logout(); router.push('/login') }
</script>

<style scoped>
.umenu { top: 58px; right: 66px; z-index: 20; transform-origin: top right } /* 프로필 아래 (오른쪽 끝은 테마 버튼) */
/* 계정 메뉴: 왼쪽 목록 접기처럼 부드럽게 열고 닫기 */
.um-enter-active, .um-leave-active { transition: opacity .2s ease, transform .24s cubic-bezier(.2, .7, .2, 1) }
.um-enter-from, .um-leave-to { opacity: 0; transform: translateY(-6px) scale(.97) }
/* 메뉴: 따로 상자 없이 글자만. 고른 칸만 옅은 흰 바탕. 칸 크기는 같게, 너무 길지 않게 */
.hnav { gap: 4px; align-items: center }
.hnav-sep { width: 1px; height: 18px; margin: 0 6px; background: rgba(255, 255, 255, .28) } /* 선 양옆 간격 같게 (칸은 글자 폭 + 같은 안쪽 여백) */
.hnav span { justify-content: center; padding: 7px 14px; border-radius: 8px; color: rgba(255, 255, 255, .72); transition: background .15s, color .15s }
.hnav span:not(.on):not(.dis):hover { color: #fff; background: rgba(255, 255, 255, .08) }
.hnav span.on { background: rgba(255, 255, 255, .18); color: #fff }
:global([data-theme=dark] .hnav span.on) { color: #fff }
/* 로고 + 한글 이름 */
.hbrand { color: #fff; font-size: 19px; font-weight: 800; letter-spacing: .06em; margin-right: 28px; white-space: nowrap }

.thm { width: 26px; height: 26px; display: inline-flex; align-items: center; justify-content: center; border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, .28); background: rgba(255, 255, 255, .12); color: #fff; cursor: pointer }
.thm:hover { background: rgba(255, 255, 255, .22) }
.admb { font-style: normal; font-size: 10.5px; font-weight: 700; padding: 1px 6px; border-radius: 999px; background: rgba(255, 255, 255, .22); margin-left: 2px }

/* 태블릿(720~1023px): 한 줄 그대로, 간격 · 메뉴 칸 안쪽 여백을 줄이고 이름 옆 관리자 표시는 뺌 */
@media screen and (min-width: 720px) and (max-width: 1023px) {
  .hbrand { margin-right: 12px }
  .hnav { gap: 2px }
  .hnav span { padding: 7px 9px; gap: 5px }
  .hnav-sep { margin: 0 2px }
  .uchip .admb { display: none }
}
@media screen and (max-width: 719px) {
  .hdr { position: relative; height: auto; padding: 8px 12px 4px; flex-wrap: wrap; gap: 6px }
  .hbrand { margin-right: 0 }
  .hr { max-width: 67%; gap: 6px }
  .uchip { min-width: 0; overflow-wrap: anywhere; line-height: 1.15 }
  .uchip svg, .thm { flex-shrink: 0 }
  .hnav { order: 1; flex: 1 0 100%; display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); margin-left: 0 }
  .hnav span { padding: 6px 0; min-height: 36px; gap: 4px; font-size: 12px }
  .hnav-sep { display: none }
  .umenu { top: 46px; right: 12px; max-width: calc(100vw - 24px) }
}
/* 아주 작은 폰(SE · 폴드 접은 화면): 이름 · 관리자 표시는 빼고 사람 아이콘만 (이름은 메뉴 안에 있음) */
@media screen and (max-width: 379px) {
  .hr { max-width: none }
  .uchip { font-size: 0; gap: 2px; padding-right: 6px }
  .uchip .admb { display: none }
  .hnav span { font-size: 11px; gap: 2px }
}
</style>
