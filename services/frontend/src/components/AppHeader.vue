<template>
  <header class="hdr">
    <RouterLink to="/" style="display:flex;align-items:center;gap:12px">
      <MascotMark :size="38" glass />
      <span class="hbrand">PTSD</span>
    </RouterLink>
    <!-- 메뉴는 늘 보임. 대시보드는 연습한 제안이 있어야 눌림, 일정은 제안이 없어도 씀 -->
    <nav class="hnav">
      <span :class="{ on: nav === '홈' }" @click="router.push('/')"><Icon n="home" :s="15" />홈</span>
      <span :class="{ on: nav === '대시보드', dis: !dashTarget }" @click="goDash"><Icon n="chart" :s="15" />대시보드</span>
      <!-- 홈 · 대시보드는 제안을 보는 묶음, 일정은 따로 쓰는 기능이라 얇은 세로선으로 구분 -->
      <i class="hnav-sep" aria-hidden="true" />
      <span :class="{ on: nav === '일정' }" @click="router.push('/calendar')"><Icon n="cal" :s="15" />일정</span>
    </nav>
    <div class="hr">
      <NotificationBell v-if="LIVE && store.user" />
      <!-- 테마 전환: 다크일 때 해(라이트로), 라이트일 때 달(다크로) -->
      <button class="thm" :aria-label="store.theme === 'dark' ? '라이트 모드로' : '다크 모드로'" @click="toggleTheme()">
        <Icon :n="store.theme === 'dark' ? 'sun' : 'moon'" :s="13" />
      </button>
      <span class="uchip" @click.stop="menu = !menu">
        <span class="av"><Icon n="user" :s="16" :w="2" /></span>{{ store.user?.name }}<em v-if="store.user?.role === 'admin'" class="admb">관리자</em><Icon n="down" :s="14" />
      </span>
    </div>
    <Transition name="um">
    <div v-if="menu" class="umenu" @click.stop>
      <div class="umh"><span class="av"><Icon n="user" :s="16" :w="2" /></span><div><b>{{ store.user?.name }}</b><small>{{ store.user?.email }}</small></div></div>
      <!-- 내 정보: 계정 정보 · 삭제 내역을 함께 보는 화면 -->
      <div class="umi" @click="go('/account')"><Icon n="user" :s="15" />내 정보</div>
      <div v-if="!LIVE && store.user?.role === 'admin'" class="umi" @click="go('/admin/users')"><Icon n="lock" :s="15" />계정 관리</div>
      <div class="umi" @click="doLogout"><Icon n="out" :s="15" />로그아웃</div>
    </div>
    </Transition>
  </header>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { store, logout, toggleTheme, lastAt } from '../lib/store'
import { LIVE } from '../lib/mode'
import NotificationBell from './NotificationBell.vue'
import Icon from './Icon.vue'
import MascotMark from './MascotMark.vue'

defineProps({ nav: String })
const router = useRouter()
const route = useRoute()
const menu = ref(false)
const close = () => (menu.value = false)
onMounted(() => document.addEventListener('click', close))
onBeforeUnmount(() => document.removeEventListener('click', close))

// 대시보드: 보고 있는 제안, 없으면 최근 연습한 제안
const dashTarget = computed(() => {
  const cur = store.proposals.find((p) => p.id === route.params.id && p.sessions.length)
  if (cur) return cur.id
  const withS = store.proposals.filter((p) => p.sessions.length).sort((a, b) => lastAt(b) - lastAt(a))
  return withS[0]?.id
})
function goDash() { if (dashTarget.value) router.push(`/proposals/${dashTarget.value}/dashboard`) }
function go(p) { menu.value = false; router.push(p) }
async function doLogout() { menu.value = false; await logout(); router.push('/login') }
</script>

<style scoped>
.umenu { top: 58px; z-index: 20; transform-origin: top right }
/* 계정 메뉴: 왼쪽 목록 접기처럼 부드럽게 열고 닫기 */
.um-enter-active, .um-leave-active { transition: opacity .2s ease, transform .24s cubic-bezier(.2, .7, .2, 1) }
.um-enter-from, .um-leave-to { opacity: 0; transform: translateY(-6px) scale(.97) }
/* 메뉴: 따로 상자 없이 글자만. 고른 칸만 옅은 흰 바탕. 칸 크기는 같게, 너무 길지 않게 */
.hnav { gap: 4px; align-items: center }
.hnav-sep { width: 1px; height: 18px; margin: 0 10px; background: rgba(255, 255, 255, .28) }
.hnav span { width: 84px; justify-content: center; padding: 7px 0; border-radius: 8px; color: rgba(255, 255, 255, .72); transition: background .15s, color .15s }
.hnav span:not(.on):not(.dis):hover { color: #fff; background: rgba(255, 255, 255, .08) }
.hnav span.on { background: rgba(255, 255, 255, .18); color: #fff }
:global([data-theme=dark] .hnav span.on) { color: #fff }
/* 로고 + 한글 이름 */
.hbrand { color: #fff; font-size: 19px; font-weight: 800; letter-spacing: .06em; margin-right: 28px; white-space: nowrap }

.thm { width: 26px; height: 26px; margin-right: 4px; display: inline-flex; align-items: center; justify-content: center; border-radius: 50%;
  border: 1px solid rgba(255, 255, 255, .28); background: rgba(255, 255, 255, .12); color: #fff; cursor: pointer }
.thm:hover { background: rgba(255, 255, 255, .22) }
.admb { font-style: normal; font-size: 10.5px; font-weight: 700; padding: 1px 6px; border-radius: 999px; background: rgba(255, 255, 255, .22); margin-left: 2px }
</style>
