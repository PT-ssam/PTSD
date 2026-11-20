<!-- 관리자 · 계정 관리: 회원가입 대신 관리자가 계정을 만들고, 권한 변경 · 비밀번호 초기화 · 삭제를 합니다. -->
<template>
  <AppShell :side="false" nav="">
    <div class="admw">
      <div class="mh">
        <div><h1>계정 관리</h1><p class="sub">회원가입 없이 관리자가 계정을 발급합니다 · 전체 {{ store.users.length }}명 (관리자 {{ admins }}명)</p></div>
        <button class="btn pri" @click="openNew"><Icon n="plus" :s="15" />계정 추가</button>
      </div>

      <div class="card tblc">
        <table class="ut">
          <thead><tr><th>이름</th><th>이메일</th><th>부서</th><th>직책</th><th>권한</th><th>등록일</th><th></th></tr></thead>
          <tbody>
            <tr v-for="u in rows" :key="u.email">
              <td><b>{{ u.name }}</b><span v-if="u.email === store.user.email" class="mebadge">나</span></td>
              <td class="em">{{ u.email }}</td>
              <td>{{ u.dept || '-' }}</td>
              <td>{{ u.title || '-' }}</td>
              <td>
                <select class="role" :class="u.role" :value="u.role" :disabled="u.email === store.user.email" @change="setRole(u, $event.target.value)">
                  <option value="user">사용자</option><option value="admin">관리자</option>
                </select>
              </td>
              <td class="dt">{{ u.createdAt ? fmtMD(u.createdAt) : '-' }}</td>
              <td class="act"><div class="actw">
                <button class="btn sm" @click="resetTarget = u">비밀번호 초기화</button>
                <button class="btn sm red" :disabled="u.email === store.user.email" @click="delTarget = u"><Icon n="x" :s="15" /></button></div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="note">데모 환경: 계정은 이 브라우저에만 저장됩니다. 실제 서비스에서는 사내 인증(SSO)이나 서버 API로 바꿉니다.</p>
    </div>

    <template #overlay>
      <Modal v-if="adding" title="계정 추가" icon="user" :width="520" @close="adding = false">
        <div class="row two" style="margin-bottom:14px">
          <div><span class="lab">이름<em>*</em></span><label class="fld"><input v-model="f.name" /></label></div>
          <div><span class="lab">권한</span><label class="fld"><select v-model="f.role"><option value="user">사용자</option><option value="admin">관리자</option></select><span class="r"><Icon n="down" :s="15" /></span></label></div>
        </div>
        <div class="row" style="margin-bottom:14px"><span class="lab">이메일<em>*</em></span><label class="fld"><input v-model="f.email" type="email" placeholder="회사 이메일" /></label></div>
        <div class="row two" style="margin-bottom:14px">
          <div><span class="lab">부서</span><label class="fld"><input v-model="f.dept" placeholder="부서 입력" /></label></div>
          <div><span class="lab">직책</span><label class="fld"><select v-model="f.title"><option value="">선택</option><option v-for="t in TITLES" :key="t">{{ t }}</option></select><span class="r"><Icon n="down" :s="15" /></span></label></div>
        </div>
        <div class="row"><span class="lab">초기 비밀번호<em>*</em><i>8자 이상, 영문 · 숫자 · 특수문자</i></span><label class="fld"><input v-model="f.password" /></label></div>
        <p v-if="err" class="ferr">{{ err }}</p>
        <template #foot><span class="h" /><button class="btn" @click="adding = false">취소</button><button class="btn pri" @click="create">추가</button></template>
      </Modal>

      <Confirm v-if="resetTarget" title="비밀번호를 초기화할까요?" icon="lock" ok="초기화" cancel="취소" @ok="doReset" @cancel="resetTarget = null">
        <p><b>{{ resetTarget.name }}</b>({{ resetTarget.email }})의 비밀번호를 초기 비밀번호로 바꿉니다.<br>초기 비밀번호는 데모계정.md 에 적혀 있습니다.</p>
      </Confirm>
      <Confirm v-if="delTarget" title="계정을 삭제할까요?" icon="alert" tone="red" danger ok="삭제" cancel="취소" @ok="doDelete" @cancel="delTarget = null">
        <p><b>{{ delTarget.name }}</b>({{ delTarget.email }}) 계정을 삭제합니다.</p>
      </Confirm>
    </template>
  </AppShell>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { store, adminCreateUser, adminUpdateUser, adminDeleteUser, toast, fmtMD, PW_RULE } from '../lib/store'
import { TITLES } from '../lib/titles'
import AppShell from '../components/AppShell.vue'
import Modal from '../components/Modal.vue'
import Confirm from '../components/Confirm.vue'
import Icon from '../components/Icon.vue'

const INIT_PW = 'Test1234!' // 데모용 초기 비밀번호 (데모 계정과 같음)
const rows = computed(() => [...store.users].sort((a, b) => (a.role === b.role ? 0 : a.role === 'admin' ? -1 : 1)))
const admins = computed(() => store.users.filter((u) => u.role === 'admin').length)

const adding = ref(false)
const err = ref('')
const f = reactive({})
function openNew() {
  Object.assign(f, { name: '', email: '', dept: '', title: '', role: 'user', password: INIT_PW })
  err.value = ''
  adding.value = true
}
function create() {
  if (!f.name.trim()) return (err.value = '이름을 입력해 주세요.')
  if (!/^\S+@\S+\.\S+$/.test(f.email.trim())) return (err.value = '이메일 형식이 맞지 않습니다.')
  if (!PW_RULE.test(f.password)) return (err.value = '초기 비밀번호는 8자 이상, 영문 · 숫자 · 특수문자를 모두 넣어 주세요.')
  const msg = adminCreateUser({ ...f })
  if (msg) return (err.value = msg)
  adding.value = false
  toast(`${f.name.trim()} 계정을 만들었습니다.`)
}

function setRole(u, role) {
  if (role === 'user' && admins.value <= 1 && u.role === 'admin') return toast('관리자는 최소 한 명 있어야 합니다.')
  adminUpdateUser(u.email, { role })
  toast(`${u.name} 권한을 ${role === 'admin' ? '관리자' : '사용자'}로 바꿨습니다.`)
}

const resetTarget = ref(null)
function doReset() {
  adminUpdateUser(resetTarget.value.email, { password: INIT_PW })
  toast(`${resetTarget.value.name} 비밀번호를 초기화했습니다.`)
  resetTarget.value = null
}
const delTarget = ref(null)
function doDelete() {
  adminDeleteUser(delTarget.value.email)
  toast(`${delTarget.value.name} 계정을 삭제했습니다.`)
  delTarget.value = null
}
</script>

<style scoped>
.admw { max-width: 1080px; margin: 0 auto; padding: 28px 24px 40px }
.mh { display: flex; align-items: flex-end; justify-content: space-between; gap: 16px; margin-bottom: 16px }
.mh h1 { font-size: 22px; font-weight: 800 }
.sub { font-size: 13px; color: var(--ink3); margin-top: 4px }
.tblc { padding: 0; overflow-x: auto }
.ut { width: 100%; border-collapse: collapse; font-size: 13px }
.ut th { text-align: left; font-size: 12px; font-weight: 700; color: var(--ink3); padding: 12px 14px; border-bottom: 1px solid var(--line); white-space: nowrap }
.ut td { padding: 11px 14px; border-bottom: 1px solid var(--line); color: var(--ink2); white-space: nowrap }
.ut tr:last-child td { border-bottom: 0 }
.ut td b { color: var(--ink); font-weight: 700 }
.mebadge { margin-left: 6px; font-size: 10.5px; font-weight: 700; color: var(--pri); background: var(--chip); padding: 1px 6px; border-radius: 999px }
.em { color: var(--ink3) }
.dt { color: var(--ink3); font-variant-numeric: tabular-nums }
.role { height: 28px; padding: 0 8px; border: 1px solid var(--line2); border-radius: 6px; background: var(--field); color: var(--ink); font: inherit; font-size: 12px }
.role.admin { border-color: var(--pri); color: var(--pri); font-weight: 700 }
.act { text-align: right }
.actw { display: inline-flex; gap: 6px }
.btn.sm { height: 28px; padding: 0 10px; font-size: 12px }
.btn:disabled { opacity: .4; cursor: default }
.note { margin-top: 12px; font-size: 12px; color: var(--ink4) }
</style>
