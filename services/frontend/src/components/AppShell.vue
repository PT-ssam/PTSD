<!-- 헤더 + 왼쪽 내 제안 목록 + 본문. 왼쪽 목록은 폭이 스르륵 줄었다 늘었다 하며 접히고 펼쳐집니다. -->
<template>
  <div class="shell">
    <AppHeader :nav="nav" />
    <div class="body">
      <div v-if="side && store.proposals.length" class="sw" :class="{ c: store.sideCollapsed }">
        <SideList :active="active" :inert="store.sideCollapsed || null" @add="emit('add')" @fold="store.sideCollapsed = true" />
        <div class="sw-rail" :inert="!store.sideCollapsed || null">
          <button class="sw-tg" aria-label="내 제안 펼치기" @click="store.sideCollapsed = false"><Icon n="right" :s="16" :w="2.2" /></button>
          <button class="sw-add" aria-label="제안 추가" @click="emit('add')"><Icon n="plus" :s="17" :w="2.2" /></button>
        </div>
      </div>
      <main class="main" :class="{ fold: side && store.proposals.length && store.sideCollapsed }"><div class="page"><slot /></div></main>
    </div>
    <slot name="overlay" />
    <GuideBot />
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted } from 'vue'
import { store } from '../lib/store'
import AppHeader from './AppHeader.vue'
import SideList from './SideList.vue'
import Icon from './Icon.vue'
import GuideBot from './GuideBot.vue'
defineProps({ nav: { type: String, default: '홈' }, side: { type: Boolean, default: true }, active: { type: String, default: null } })
const emit = defineEmits(['add'])
// 화면이 좁아지면(1100px 이하) 내 제안 목록을 자동으로 접어 본문 폭을 확보. 넓어질 때 다시 펴지는 않음(사용자가 고른 상태 유지)
// 처음 화면을 열 때 한 번만 접음(화면을 옮길 때마다 다시 접지 않음) + 창이 좁아지는 순간
const narrow = globalThis.matchMedia?.('(max-width: 1100px)')
const fold = () => { if (narrow?.matches) store.sideCollapsed = true }
onMounted(() => {
  if (!globalThis.__ptsdSideFolded) { globalThis.__ptsdSideFolded = true; fold() }
  narrow?.addEventListener('change', fold)
})
onBeforeUnmount(() => narrow?.removeEventListener('change', fold))
</script>

<style scoped>
.sw { position: relative; flex: none; width: 280px; overflow: hidden; background: color-mix(in srgb, var(--panel) 72%, transparent); backdrop-filter: blur(8px); /* 뒤 그러데이션이 살짝 비치게 */ border-right: 1px solid var(--line); transition: width .34s cubic-bezier(.4, 0, .2, 1) }
.sw.c { width: 60px }
/* 목록을 접어도 본문 좌우 여백은 같게(접힌 줄 오른쪽 끝 ~ 본문 = 본문 ~ 화면 오른쪽 끝) */
.sw :deep(.side) { width: 280px; height: 100%; border-right: 0; background: transparent; transition: opacity .2s ease .1s }
.sw.c :deep(.side) { opacity: 0; transition-delay: 0s }
.sw-rail { position: absolute; inset: 0 auto 0 0; width: 60px; display: flex; flex-direction: column; align-items: center; gap: 10px; padding-top: 18px; opacity: 0; pointer-events: none; transition: opacity .15s ease }
.sw.c .sw-rail { opacity: 1; pointer-events: auto; transition-delay: .18s }
.sw-tg, .sw-add { width: 34px; height: 34px; border: 0; border-radius: 9px; display: flex; align-items: center; justify-content: center; cursor: pointer }
.sw-tg { background: none; color: var(--ink3) }
.sw-tg:hover { background: var(--seg); color: var(--ink) }
.sw-add { background: var(--chip); color: var(--chipT) }
.sw-add:hover { background: var(--pri); color: #fff }

@media screen and (max-width: 719px) {
  .body { flex-direction: column }
  .sw, .sw.c { width: 100%; border-right: 0; border-bottom: 1px solid var(--line); transition: none }
  .sw :deep(.side) { width: 100%; max-height: min(280px, 38dvh); padding: 8px 12px }
  .sw.c :deep(.side) { display: none }
  .sw.c .sw-rail { position: static; width: auto; flex-direction: row; padding: 2px 12px; gap: 6px; transition: none }
  .sw-tg { transform: rotate(90deg) }
}
</style>
