<template>
  <AuthCard @submit="submit">
    <h1>회원가입</h1>
    <div class="row"><span class="lab">이름<em>*</em></span>
      <label class="fld" :class="{ err: e.name }"><input v-model="f.name" autocomplete="name" /></label><p v-if="e.name" class="ferr">{{ e.name }}</p></div>
    <div class="row"><span class="lab">이메일<em>*</em></span>
      <label class="fld" :class="{ err: e.email }"><input v-model="f.email" type="email" autocomplete="email" /></label><p v-if="e.email" class="ferr">{{ e.email }}</p></div>
    <div class="row"><span class="lab">비밀번호<em>*</em><i>8자 이상, 영문 · 숫자 · 특수문자</i></span>
      <PwInput v-model="f.password" :class="{ err: e.pw }" autocomplete="new-password" /><p v-if="e.pw" class="ferr">{{ e.pw }}</p></div>
    <div class="row"><span class="lab">비밀번호 확인<em>*</em></span>
      <PwInput v-model="pw2" :class="{ err: e.pw2 }" autocomplete="new-password" /><p v-if="e.pw2" class="ferr">{{ e.pw2 }}</p></div>
    <div v-if="e.all" class="badbar" style="margin-bottom:14px"><Icon n="alert" :s="15" />{{ e.all }}</div>
    <button class="btn pri full lg" type="submit" :disabled="busy">{{ busy ? '가입 중…' : '가입하기' }}</button>
    <div class="lgft"><p class="lgf">이미 계정이 있으신가요? <b @click="router.push('/login')">로그인</b></p></div>
  </AuthCard>
</template>

<script setup>
import { reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { signup, PW_RULE } from '../lib/store'
import AuthCard from '../components/AuthCard.vue'
import PwInput from '../components/PwInput.vue'
import Icon from '../components/Icon.vue'

const router = useRouter()
const f = reactive({ name: '', email: '', password: '' }) // 부서 · 직책은 받지 않음 (2026-11-20)
const pw2 = ref('')
const e = reactive({})
const busy = ref(false)
async function submit() {
  if (busy.value) return
  Object.keys(e).forEach((k) => delete e[k])
  if (!f.name.trim()) e.name = '이름을 입력해 주세요.'
  if (!/^\S+@\S+\.\S+$/.test(f.email.trim())) e.email = '이메일 형식이 맞지 않습니다.'
  if (!PW_RULE.test(f.password)) e.pw = '8자 이상, 영문 · 숫자 · 특수문자를 모두 넣어 주세요.'
  if (f.password !== pw2.value) e.pw2 = '비밀번호가 같지 않습니다.'
  if (Object.keys(e).length) return
  busy.value = true
  const r = await signup({ ...f, name: f.name.trim(), email: f.email.trim() })
  busy.value = false
  if (r?.created) return router.push('/login') // 가입은 됐고 자동 로그인만 실패: 로그인 화면에 안내
  if (r) return (e[r.field || 'all'] = r.message)
  router.push('/')
}
</script>
