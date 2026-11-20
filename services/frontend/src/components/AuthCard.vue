<template>
  <div class="shell">
    <!-- 로그인 전에도 다크 모드를 바꿀 수 있게 -->
    <button type="button" class="lg-thm" :aria-label="store.theme === 'dark' ? '라이트 모드로' : '다크 모드로'" @click="toggleTheme()"><Icon :n="store.theme === 'dark' ? 'sun' : 'moon'" :s="16" /></button>
    <div class="lgw">
      <div class="lgc">
        <div class="lgh lgh2">
          <MascotMark :size="62" glass class="lgm" />
          <div class="tt"><b>PTSD</b>
            <small class="en"><em>P</em>resentation <em>T</em>raining <em>S</em>imulation &amp; <em>D</em>ebriefing</small>
            <small>제안 발표 질의응답 모의심사</small></div>
        </div>
        <form class="lgb" novalidate @submit.prevent="emit('submit')"><slot /></form>
      </div>
    </div>
  </div>
</template>

<script setup>
import MascotMark from './MascotMark.vue'
import Icon from './Icon.vue'
import { store, toggleTheme } from '../lib/store'
const emit = defineEmits(['submit'])
</script>

<style>
/* 로그인 카드: 크게 (420 → 480), 머리 띠 왼쪽에 로고 */
.lgc { width: 480px; max-width: calc(100vw - 32px) }
.lgh2 { align-items: center; gap: 24px; padding: 26px 32px 26px 24px } /* 로고 왼쪽 여백 = 로고와 글자 사이 */
.lgb { padding: 30px 32px 0 }
.lgb h1 { font-size: 22px; margin-bottom: 22px }
.lgb .row { margin-bottom: 16px }
.lgb .lab { font-size: 13px }
.lgb .fld { height: 46px; font-size: 14px }
.lgb .sb-btn { width: 100%; height: 46px; font-size: 14px }
.lgb .btn.lg { height: 48px; font-size: 15px; margin-top: 6px }
/* 아래 안내: 버튼과 카드 아래 끝 사이 가운데 */
.lgft { padding: 18px 0 20px; display: flex; flex-direction: column; gap: 6px }
.lgft .lgf, .lgft .lgf2 { margin: 0 }
.lgft .lgf b { cursor: pointer }
.lgft .lgf2 { font-size: 12.5px }
.lg-thm { position: fixed; top: 20px; right: 24px; z-index: 5; width: 38px; height: 38px; border-radius: 50%; border: 1px solid var(--line2); background: var(--card); color: var(--ink2); display: inline-flex; align-items: center; justify-content: center; cursor: pointer }
.lg-thm:hover { border-color: var(--pri); color: var(--pri) }
</style>
