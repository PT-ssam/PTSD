<template>
  <AuthCard @submit="submit">
    <h1>로그인</h1>
    <div class="row"><span class="lab">이메일</span>
      <label class="fld"><input v-model="email" type="email" autocomplete="username" /></label></div>
    <div class="row"><span class="lab">비밀번호</span>
      <PwInput v-model="pw" autocomplete="current-password" /></div>
    <div v-if="err" class="badbar" style="margin-bottom:14px"><Icon n="alert" :s="15" />{{ err }}</div>
    <div v-else-if="notice" class="okbar" style="margin-bottom:14px"><Icon n="info" :s="15" />{{ notice }}</div>
    <button class="btn pri full lg" type="submit" :disabled="busy">{{ busy ? '로그인 중…' : '로그인' }}</button>
    <div class="lgft"><p class="lgf">계정이 없으신가요? <b @click="router.push('/signup')">회원가입</b></p><p class="lgf2">비밀번호를 잊으셨다면 관리자에게 문의해 주세요.</p></div>
  </AuthCard>
</template>

<script setup>
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { login, ui } from '../lib/store'
import AuthCard from '../components/AuthCard.vue'
import PwInput from '../components/PwInput.vue'
import Icon from '../components/Icon.vue'

const router = useRouter()
const email = ref('')
const pw = ref('')
const err = ref('')
const busy = ref(false)
// 비밀번호 변경 · 로그인 만료 뒤 한 번 보여 주는 안내
const notice = ref(ui.notice)
ui.notice = null
async function submit() {
  if (busy.value) return
  if (!email.value.trim() && !pw.value) return (err.value = '이메일과 비밀번호를 입력해 주세요.')
  if (!email.value.trim()) return (err.value = '이메일을 입력해 주세요.')
  if (!pw.value) return (err.value = '비밀번호를 입력해 주세요.')
  busy.value = true
  err.value = (await login(email.value, pw.value)) || ''
  busy.value = false
  if (err.value) return
  ui.welcome = true // 로그인 직후 잠깐 '오늘의 팁' 전환 화면 (그동안 홈을 불러옴)
  router.push('/')
}
</script>

