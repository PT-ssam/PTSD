<!-- 관리자 · 계정 관리: 회원가입 대신 관리자가 계정을 만들고, 권한 변경 · 비밀번호 초기화 · 삭제를 합니다. -->
<template>
  <AppShell :side="false" nav="">
    <div class="admw">
      <div class="mh">
        <div><h1>계정 관리</h1><p class="sub">관리자가 계정을 발급·관리합니다 · 전체 {{ rows.length }}인 (관리자 {{ admins }}인)</p></div>
        <div class="actw">
          <RouterLink to="/admin/dashboard" class="btn">운영자 대시보드</RouterLink>
          <button class="btn pri" @click="openNew"><Icon n="plus" :s="15" />계정 추가</button>
        </div>
      </div>

      <p v-if="LIVE && loadErr" class="ferr" role="alert">{{ loadErr }} <button class="btn sm" @click="loadLiveUsers">다시 시도</button></p>
      <p v-else-if="LIVE && loading" class="note" role="status">계정 목록을 불러오는 중입니다.</p>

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
                <button class="btn sm" :disabled="busy" @click="openReset(u)">비밀번호 초기화</button>
                <button class="btn sm red" :disabled="busy || u.email === store.user.email" @click="delTarget = u"><Icon n="x" :s="15" /></button></div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="!LIVE" class="note">데모 환경: 계정은 이 브라우저에만 저장됩니다. 실제 서비스에서는 서버 API로 연동됩니다.</p>
    </div>

    <template #overlay>
      <Modal v-if="adding" title="계정 추가" icon="user" :width="520" @close="adding = false">
        <div class="row two" style="margin-bottom:14px">
          <div><span class="lab">이름<em>*</em></span><label class="fld"><input v-model="f.name" /></label></div>
          <div><span class="lab">권한</span><label class="fld"><select v-model="f.role"><option value="user">사용자</option><option value="admin">관리자</option></select><span class="r"><Icon n="down" :s="15" /></span></label></div>
        </div>
        <div class="row" style="margin-bottom:14px"><span class="lab">이메일<em>*</em></span><label class="fld"><input v-model="f.email" type="email" placeholder="회사 이메일" /></label></div>
        <div v-if="!LIVE" class="row two" style="margin-bottom:14px">
          <div><span class="lab">부서</span><label class="fld"><input v-model="f.dept" placeholder="부서 입력" /></label></div>
          <div><span class="lab">직책</span><label class="fld"><select v-model="f.title"><option value="">선택</option><option v-for="t in TITLES" :key="t">{{ t }}</option></select><span class="r"><Icon n="down" :s="15" /></span></label></div>
        </div>
        <div class="row"><span class="lab">초기 비밀번호<em>*</em><i>8자 이상, 영문 · 숫자 · 특수문자</i></span><label class="fld"><input v-model="f.password" :type="LIVE ? 'password' : 'text'" placeholder="초기 비밀번호 입력" /></label></div>
        <p v-if="err" class="ferr">{{ err }}</p>
        <template #foot><span class="h" /><button class="btn" @click="adding = false">취소</button><button class="btn pri" @click="create">추가</button></template>
      </Modal>

      <Confirm v-if="resetTarget" title="비밀번호를 초기화할까요?" icon="lock" ok="초기화" cancel="취소" @ok="doReset" @cancel="resetTarget = null">
        <p v-if="!LIVE"><b>{{ resetTarget.name }}</b>({{ resetTarget.email }})의 비밀번호를 초기 비밀번호로 바꿉니다.<br>초기 비밀번호는 데모계정.md 에 적혀 있습니다.</p>
        <!-- 실서버: 관리자가 새 비밀번호를 정해서 알려 줌 (POST /admin/users/{id}/reset-password) -->
        <template v-else>
          <p><b>{{ resetTarget.name }}</b>({{ resetTarget.email }})의 비밀번호를 새로 정합니다.</p>
          <label class="fld" style="margin-top:10px"><input v-model="resetPw" type="password" autocomplete="new-password" placeholder="새 비밀번호 (8자 이상, 영문 · 숫자 · 특수문자)" /></label>
          <p v-if="resetErr" class="ferr">{{ resetErr }}</p>
        </template>
      </Confirm>
      <Confirm v-if="delTarget" title="계정을 삭제할까요?" icon="alert" tone="red" danger ok="삭제" cancel="취소" @ok="doDelete" @cancel="delTarget = null">
        <p><b>{{ delTarget.name }}</b>({{ delTarget.email }}) 계정을 삭제합니다.</p>
      </Confirm>
    </template>
  </AppShell>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { store, adminCreateUser, adminUpdateUser, adminDeleteUser, toast, fmtMD, PW_RULE } from '../lib/store'
import { LIVE } from '../lib/mode'
import { admin as adminApi } from '../lib/api'
import { TITLES } from '../lib/titles'
import AppShell from '../components/AppShell.vue'
import Modal from '../components/Modal.vue'
import Confirm from '../components/Confirm.vue'
import Icon from '../components/Icon.vue'

const INIT_PW = 'Test1234!'
const liveUsers = ref([])
const loading = ref(false)
const loadErr = ref('')

function mapLiveUser(u) {
  return {
    id: u.id,
    email: u.email,
    name: u.name,
    role: String(u.role || 'USER').toLowerCase(),
    dept: u.department || '',
    title: u.position || '',
    createdAt: u.createdAt,
  }
}

async function loadLiveUsers() {
  if (!LIVE) return
  loading.value = true
  loadErr.value = ''
  try {
    const list = await adminApi.listUsers()
    liveUsers.value = (list || []).map(mapLiveUser)
  } catch (e) {
    loadErr.value = e.message || '계정 목록을 불러오지 못했습니다.'
  } finally {
    loading.value = false
  }
}

onMounted(() => { if (LIVE) loadLiveUsers() })

const sourceUsers = computed(() => (LIVE ? liveUsers.value : store.users))
const rows = computed(() => [...sourceUsers.value].sort((a, b) => (a.role === b.role ? 0 : a.role === 'admin' ? -1 : 1)))
const admins = computed(() => sourceUsers.value.filter((u) => u.role === 'admin').length)

const adding = ref(false)
const busy = ref(false)
const err = ref('')
const f = reactive({})
function openNew() {
  Object.assign(f, { name: '', email: '', dept: '', title: '', role: 'user', password: LIVE ? '' : INIT_PW })
  err.value = ''
  adding.value = true
}
async function create() {
  if (!f.name.trim()) return (err.value = '이름을 입력해 주세요.')
  if (!/^\S+@\S+\.\S+$/.test(f.email.trim())) return (err.value = '이메일 형식이 맞지 않습니다.')
  if (!PW_RULE.test(f.password)) return (err.value = '초기 비밀번호는 8자 이상, 영문 · 숫자 · 특수문자를 모두 넣어 주세요.')
  if (LIVE) {
    try {
      const created = await adminApi.createUser({
        email: f.email.trim(),
        name: f.name.trim(),
        password: f.password,
        role: f.role === 'admin' ? 'ADMIN' : 'USER',
      })
      liveUsers.value = [mapLiveUser(created), ...liveUsers.value]
      adding.value = false
      toast(`${f.name.trim()} 계정을 만들었습니다.`)
    } catch (e) {
      err.value = e.message || '계정 생성에 실패했습니다.'
    }
    return
  }
  const msg = adminCreateUser({ ...f })
  if (msg) return (err.value = msg)
  adding.value = false
  toast(`${f.name.trim()} 계정을 만들었습니다.`)
}

async function setRole(u, role) {
  if (role === 'user' && admins.value <= 1 && u.role === 'admin') return toast('관리자는 최소 1인 있어야 합니다.')
  if (LIVE) {
    try {
      const updated = await adminApi.updateRole(u.id, role === 'admin' ? 'ADMIN' : 'USER')
      liveUsers.value = liveUsers.value.map((x) => (x.id === u.id ? mapLiveUser(updated) : x))
      toast(`${u.name} 권한을 ${role === 'admin' ? '관리자' : '사용자'}로 바꿨습니다.`)
    } catch (e) {
      toast(e.message || '권한 변경에 실패했습니다.')
    }
    return
  }
  adminUpdateUser(u.email, { role })
  toast(`${u.name} 권한을 ${role === 'admin' ? '관리자' : '사용자'}로 바꿨습니다.`)
}

const resetTarget = ref(null)
const resetPw = ref('')
const resetErr = ref('')
const openReset = (u) => { resetPw.value = ''; resetErr.value = ''; resetTarget.value = u }
async function doReset() {
  const target = resetTarget.value
  if (!target || busy.value) return
  if (LIVE) {
    if (!PW_RULE.test(resetPw.value)) return (resetErr.value = '새 비밀번호는 8자 이상, 영문 · 숫자 · 특수문자를 모두 넣어 주세요.')
    busy.value = true
    try {
      await adminApi.resetPassword(target.id, resetPw.value)
      resetTarget.value = null
      toast(`${target.name} 비밀번호를 초기화했습니다.`)
    } catch (e) {
      resetErr.value = e.message || '비밀번호 초기화에 실패했습니다.'
    } finally {
      busy.value = false
      resetPw.value = ''
    }
    return
  }
  resetTarget.value = null
  adminUpdateUser(target.email, { password: INIT_PW })
  toast(`${target.name} 비밀번호를 초기화했습니다.`)
}
const delTarget = ref(null)
async function doDelete() {
  const target = delTarget.value
  if (!target || busy.value) return
  delTarget.value = null
  if (LIVE) {
    busy.value = true
    try {
      await adminApi.deleteUser(target.id)
      liveUsers.value = liveUsers.value.filter((x) => x.id !== target.id)
      toast(`${target.name} 계정을 삭제했습니다.`)
    } catch (e) {
      toast(e.message || '계정 삭제에 실패했습니다.')
    } finally {
      busy.value = false
    }
    return
  }
  adminDeleteUser(target.email)
  toast(`${target.name} 계정을 삭제했습니다.`)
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
