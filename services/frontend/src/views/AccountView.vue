<template>
  <!-- 비밀번호 변경 · 탈퇴 · 로그인 만료로 사용자 정보가 비면 로그인 화면으로 넘어가기 전까지 그리지 않음 -->
  <AppShell v-if="store.user" :side="false" nav="">
    <div class="acg two">
    <div class="accw">
      <div class="mh"><div><h1>계정 정보</h1></div></div>
      <div class="card acc">
        <div class="row"><span class="lab">이름</span><label class="fld"><input v-model="f.name" /></label></div>
        <div class="row"><span class="lab">이메일</span><label class="fld ro"><input :value="store.user.email" readonly /></label></div>
        <!-- 백엔드 연결 모드: 소속은 /user/me 값을 보여 주기만 함 (수정 API 없음) -->
        <div v-if="LIVE" class="row two">
          <div><span class="lab">부서</span><label class="fld ro"><input :value="store.user.dept || '-'" readonly /></label></div>
          <div><span class="lab">직책</span><label class="fld ro"><input :value="store.user.title || '-'" readonly /></label></div>
        </div>
        <div v-else class="row two">
          <div><span class="lab">부서</span><label class="fld"><input v-model="f.dept" placeholder="부서 입력" /></label></div>
          <div><span class="lab">직책</span><label class="fld"><select v-model="f.title"><option value="">선택</option><option v-for="t in TITLES" :key="t">{{ t }}</option></select><span class="r"><Icon n="down" :s="15" /></span></label></div>
        </div>
        <div class="row"><span class="lab">비밀번호</span>
          <div class="pwr"><label class="fld ro"><input value="••••••••••" readonly /></label><button class="btn" @click="pwOpen = true">비밀번호 변경</button></div></div>
        <p v-if="saveErr" class="ferr">{{ saveErr }}</p>
        <div class="accf"><button class="btn" :class="dirty && f.name.trim() ? 'pri' : 'off'" :disabled="!dirty || !f.name.trim() || busy" @click="save">저장</button></div>
      </div>
      <span class="wd" @click="wdOpen = true">회원 탈퇴</span>
    </div>

    <!-- 삭제 내역: 제안 · 현장데이터 (되돌리기). 목업은 완전 삭제도 있음. 백엔드 연결 모드는 휴지통 API(목록 · 되돌리기)를 씀 -->
    <section class="trw">
      <div class="mh"><div><h1>삭제 내역</h1></div></div>
      <div class="card tr">
        <!-- 제안 · 현장데이터를 나눠서 (회차는 지울 수 없음, 12/2) -->
        <div class="tr-tabs" role="tablist">
          <button v-for="k in ['proposal', 'field']" :key="k" role="tab" :aria-selected="trTab === k" :class="{ on: trTab === k }" @click="trTab = k">
            {{ k === 'proposal' ? '제안' : '현장데이터' }}<em>{{ (k === 'proposal' ? mineP : mineF).length }}</em>
          </button>
        </div>
        <ul v-if="trList.length" class="tr-l">
          <li v-for="t in trList" :key="t.id">
            <template v-if="t.kind === 'field'">
              <span class="tr-ic s"><Icon n="db" :s="16" /></span>
              <div><b>{{ t.name }}</b><small>{{ fmtMDHM(t.deletedAt) }} 삭제<template v-if="t.extracted != null"> · 질문 {{ t.extracted }}개</template></small></div>
            </template>
            <template v-else>
              <span class="tr-ic"><Icon n="file" :s="16" /></span>
              <div><b>{{ t.name }}</b><small>{{ fmtMDHM(t.deletedAt) }} 삭제{{ t.sessions?.length ? ' · 기록 ' + t.sessions.length + '회' : '' }}</small></div>
            </template>
            <button class="btn sm" :disabled="restoring === t.id" @click="restore(t)">되돌리기</button>
            <button v-if="!LIVE" class="btn sm tr-x" @click="purging = t">완전 삭제</button>
          </li>
          <li v-if="LIVE && trTab === 'field' && hasMoreFieldTrash">
            <button class="btn sm" :disabled="fieldTrashLoading || restoring !== null" @click="loadFieldTrash(false)">더 보기</button>
          </li>
        </ul>
        <div v-else-if="LIVE && trLoading" class="tr-none">삭제 내역을 불러오는 중입니다.</div>
        <div v-else-if="LIVE && trTab === 'field' && !fieldTrashReady" class="tr-none">현장데이터 삭제 내역은 서버 준비 중입니다. 지금은 지운 현장데이터를 여기서 되돌릴 수 없습니다.</div>
        <div v-else class="tr-none">{{ trTab === 'proposal' ? '삭제한 제안이 없습니다.' : '삭제한 현장데이터가 없습니다.' }}</div>
      </div>
    </section>
    </div>

    <template #overlay>
      <Modal v-if="pwOpen" title="비밀번호 변경" icon="lock" :width="480" @close="pwOpen = false">
        <div class="row" style="margin-bottom:14px"><span class="lab">현재 비밀번호</span><PwInput v-model="pw.cur" /></div>
        <div class="row" style="margin-bottom:14px"><span class="lab">새 비밀번호<i>8자 이상, 영문 · 숫자 · 특수문자</i></span><PwInput v-model="pw.next" /></div>
        <div class="row"><span class="lab">새 비밀번호 확인</span><PwInput v-model="pw.next2" /></div>
        <p v-if="pwErr" class="ferr">{{ pwErr }}</p>
        <template #foot><span class="h" /><button class="btn" @click="pwOpen = false">취소</button><button class="btn pri" :disabled="busy" @click="changePw">변경</button></template>
      </Modal>
      <Confirm v-if="purging" title="완전히 삭제할까요?" icon="x" tone="red" danger ok="완전 삭제" cancel="취소" @ok="purge" @cancel="purging = null">
        <p v-if="purging.kind === 'field'"><b>{{ purging.name }}</b><br>질문 {{ purging.extracted }}개가 함께 삭제됩니다.<br>완전히 삭제하면 되돌릴 수 없습니다.</p>
        <p v-else><b>{{ purging.name }}</b><br>{{ lossText(purging) }}<br>완전히 삭제하면 되돌릴 수 없습니다.</p>
      </Confirm>
      <Confirm v-if="wdOpen" title="회원 탈퇴할까요?" icon="alert" tone="red" danger ok="탈퇴" cancel="취소" @ok="doWithdraw" @cancel="wdOpen = false">
        <!-- 백엔드: 계정을 소프트 삭제(되돌리기 없음). 같은 이메일로 다시 가입하면 새 계정(예전 기록은 이어지지 않음).
             진행 중인 회차가 있거나 마지막 관리자면 서버가 막고 그 이유를 돌려줌(아래 빨간 글로 보임) -->
        <p>탈퇴하면 등록한 제안과 연습 기록을 더 이상 볼 수 없습니다.<br>같은 이메일로 다시 가입할 수 있지만, 예전 기록은 이어지지 않습니다.<br>진행 중인 회차가 있으면 끝낸 뒤 탈퇴할 수 있습니다.</p>
        <!-- 백엔드 연결 모드: 탈퇴는 현재 비밀번호 확인이 필요 -->
        <div v-if="LIVE" class="wd-pw"><span class="lab">현재 비밀번호</span><PwInput v-model="wdPw" autocomplete="current-password" /></div>
        <p v-if="wdErr" class="ferr">{{ wdErr }}</p>
      </Confirm>
    </template>
  </AppShell>
</template>

<script setup>
import PwInput from '../components/PwInput.vue'
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { store, ui, saveAccount, changePassword, withdraw, toast, PW_RULE, isAdmin, fmtMDHM, restoreProposal, purgeProposal, lossText, loadProjects } from '../lib/store'
import { projects as projectApi, fieldData as fieldDataApi } from '../lib/api'
import { TITLES } from '../lib/titles'
import { LIVE } from '../lib/mode'
import AppShell from '../components/AppShell.vue'
import Modal from '../components/Modal.vue'
import Confirm from '../components/Confirm.vue'
import Icon from '../components/Icon.vue'
import EmptyArt from '../components/EmptyArt.vue'

const router = useRouter()
const f = reactive({ name: store.user.name, dept: store.user.dept || '', title: store.user.title || '' })
// 백엔드 연결 모드에서는 이름만 바꿀 수 있어 이름만 비교
const dirty = computed(() => f.name !== store.user.name || (!LIVE && (f.dept !== (store.user.dept || '') || f.title !== (store.user.title || ''))))
const busy = ref(false)
const saveErr = ref('')
async function save() {
  busy.value = true
  saveErr.value = (await saveAccount({ name: f.name.trim(), dept: f.dept.trim(), title: f.title })) || ''
  busy.value = false
  if (saveErr.value) return
  f.name = store.user.name // 서버가 정리한 이름으로
  toast('저장했습니다.')
}

const pwOpen = ref(false)
const pw = reactive({ cur: '', next: '', next2: '' })
const pwErr = ref('')
async function changePw() {
  if (busy.value) return
  if (!PW_RULE.test(pw.next)) return (pwErr.value = '8자 이상, 영문 · 숫자 · 특수문자를 모두 넣어 주세요.')
  if (pw.next !== pw.next2) return (pwErr.value = '새 비밀번호가 같지 않습니다.')
  busy.value = true
  const msg = await changePassword(pw.cur, pw.next)
  busy.value = false
  if (msg) return (pwErr.value = msg)
  // 백엔드 연결 모드: 바꾸면 로그아웃되므로 새 비밀번호로 다시 로그인
  if (LIVE) {
    ui.notice = '비밀번호를 바꿨습니다. 새 비밀번호로 다시 로그인해 주세요.'
    return router.push('/login')
  }
  pwOpen.value = false
  Object.assign(pw, { cur: '', next: '', next2: '' })
  pwErr.value = ''
  toast('비밀번호를 바꿨습니다.')
}
const admin = computed(() => isAdmin())
const purging = ref(null)
// 내가 지운 제안만 (예전 기록처럼 지운 사람 정보가 없으면 함께 보여 줌)
const mine = computed(() => store.trash.filter((t) => !t.deletedByEmail || t.deletedByEmail === store.user.email))
// 백엔드 연결 모드: 서버 휴지통 (최근 삭제순)
const serverTrash = ref([])
const serverFieldTrash = ref([])
const fieldTrashReady = ref(true) // 현장데이터 휴지통 API가 아직 없으면(404 · 405) false → 안내 문구
const trLoading = ref(false)
const fieldTrashLoading = ref(false)
const hasMoreFieldTrash = ref(false)
const fieldTrashSize = 50
let fieldTrashCursor = null
async function loadFieldTrash(reset) {
  if (fieldTrashLoading.value) return
  fieldTrashLoading.value = true
  const cursor = reset ? null : fieldTrashCursor
  try {
    const rows = await fieldDataApi.trash(0, fieldTrashSize, cursor)
    const items = rows.map(x => ({ id: x.fieldDataId, name: x.title, deletedAt: Date.parse(x.deletedAt),
      extracted: x.qaCount, kind: 'field', live: true }))
    serverFieldTrash.value = reset ? items : [...serverFieldTrash.value,
      ...items.filter(item => !serverFieldTrash.value.some(existing => existing.id === item.id))]
    fieldTrashCursor = rows.at(-1) ?? null
    hasMoreFieldTrash.value = rows.length === fieldTrashSize
    fieldTrashReady.value = true
  } catch (error) {
    if ([404, 405].includes(error.status)) fieldTrashReady.value = false
    else toast(error.message || '현장데이터 삭제 내역을 불러오지 못했습니다.')
  } finally {
    fieldTrashLoading.value = false
  }
}
async function loadTrash() {
  if (!LIVE) return
  trLoading.value = true
  try {
    await Promise.all([projectApi.trash().then(rows => {
      serverTrash.value = (rows || []).map(x => ({ id: x.projectId, name: x.title,
        deletedAt: Date.parse(x.deletedAt), live: true }))
    }).catch(error => toast(error.message || '삭제 내역을 불러오지 못했습니다.')), loadFieldTrash(true)])
  } finally {
    trLoading.value = false
  }
}
onMounted(loadTrash)
const mineP = computed(() => (LIVE ? serverTrash.value : mine.value.filter((t) => !t.kind)))
const mineF = computed(() => (LIVE ? serverFieldTrash.value : mine.value.filter((t) => t.kind === 'field')))
const trTab = ref('proposal')
const trList = computed(() => (trTab.value === 'proposal' ? mineP.value : mineF.value))
const restoring = ref(null) // 되돌리는 중인 항목 (두 번 누름 방지)
async function restore(t) {
  if (restoring.value) return
  restoring.value = t.id
  try { await restoreOne(t) } finally { restoring.value = null }
}
async function restoreOne(t) {
  if (t.live && t.kind === 'field') {
    try { await fieldDataApi.restore(t.id) } catch (e) { return toast(e.message || '되돌리지 못했습니다.') }
    serverFieldTrash.value = serverFieldTrash.value.filter((x) => x.id !== t.id)
    await loadFieldTrash(true)
    return toast(`${t.name} 현장데이터를 되돌렸습니다.`)
  }
  if (t.live) {
    try { await projectApi.restore(t.id) } catch (e) { return toast(e.message || '되돌리지 못했습니다.') }
    serverTrash.value = serverTrash.value.filter((x) => x.id !== t.id)
    await loadProjects()
    return toast(`${t.name} 제안을 되돌렸습니다.`)
  }
  restoreProposal(t.id)
  toast(t.kind === 'field' ? `${t.name} 현장데이터를 되돌렸습니다.` : `${t.name} 제안을 되돌렸습니다.`)
}
function purge() {
  const t = purging.value
  purgeProposal(t.id); purging.value = null
  toast(t.kind === 'field' ? `${t.name} 현장데이터를 완전히 삭제했습니다.` : `${t.name} 제안을 완전히 삭제했습니다.`)
}
const wdOpen = ref(false)
const wdPw = ref('')
const wdErr = ref('')
async function doWithdraw() {
  if (busy.value) return
  if (LIVE && !wdPw.value) return (wdErr.value = '현재 비밀번호를 입력해 주세요.')
  busy.value = true
  wdErr.value = (await withdraw(wdPw.value)) || ''
  busy.value = false
  if (wdErr.value) return
  ui.notice = '탈퇴했습니다. 같은 이메일로 다시 가입할 수 있습니다.' // 로그인 화면에 한 번 보임
  router.push('/login')
}
</script>

<style scoped>
/* 홈 · 일정 · 대시보드와 같은 틀: 페이지 폭을 그대로 쓰고 두 칸(계정 정보 | 삭제 내역)으로 나눔 */
.acg { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 24px; align-items: start }
.acg .accw { width: auto; margin: 0; min-height: 0 }
.acg .acc { width: 100% }
.acg .wd { position: static; display: inline-block; margin-top: 14px }
@media (max-width: 900px) { .acg { grid-template-columns: minmax(0, 1fr) } }
.wd-pw { margin-top: 14px; text-align: left }
.wd-pw .lab { display: block; margin-bottom: 6px }
.trw { min-width: 0 }
.tr { padding: 8px 20px }
.tr-l { list-style: none }
.tr-l li { display: flex; align-items: center; gap: 12px; padding: 14px 0; border-top: 1px solid var(--line) }
.tr-l li:first-child { border-top: 0 }
.tr-l li > div { flex: 1; min-width: 0 }
.tr-l b { display: block; font-size: 14px; color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis }
.tr-l small { display: block; margin-top: 2px; font-size: 12px; color: var(--ink3) }
.tr-ic { width: 32px; height: 32px; border-radius: 50%; background: var(--seg); color: var(--ink3); display: flex; align-items: center; justify-content: center; flex: none }
.tr-ic.s { border-radius: 9px; background: var(--chip); color: var(--chipT) } /* 회차: 네모 · 보라로 제안과 구분 */
.tr-l b .mdb { vertical-align: 1px }
.tr-tabs { display: flex; gap: 4px; padding: 12px 0 4px; border-bottom: 1px solid var(--line) }
.tr-tabs button { display: inline-flex; align-items: center; gap: 6px; height: 34px; padding: 0 12px; border: 0; border-bottom: 2px solid transparent; margin-bottom: -1px; background: none; font: inherit; font-size: 13px; font-weight: 600; color: var(--ink3); cursor: pointer }
.tr-tabs button.on { color: var(--ink); border-bottom-color: var(--pri) }
.tr-tabs em { font-style: normal; font-size: 11px; font-weight: 700; min-width: 18px; padding: 1px 6px; border-radius: 10px; background: var(--seg); color: var(--ink3) }
.tr-tabs button.on em { background: var(--chip); color: var(--chipT) }
.btn.sm { height: 32px; padding: 0 12px; font-size: 12px; flex: none }
.tr-l .btn.sm { width: 84px; padding: 0; justify-content: center } /* 되돌리기 · 완전 삭제 같은 크기 */
.tr-x:hover { color: var(--bad); border-color: var(--badLn); background: var(--badBg) }
.tr-none { padding: 40px 0; text-align: center; font-size: 14px; color: var(--ink3) }
/* 두 칸은 늘 위쪽 선(제목 줄)에 맞춤: 예전 1240px 이하 align-items: center 때문에 삭제 내역이 세로 가운데로 내려가 있었음 */
</style>
