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

    <!-- 삭제 내역: 내가 지운 제안만 (되돌리기 · 완전 삭제). 사용자마다 자기 것. 프로젝트 삭제 API가 없어 백엔드 연결 모드에서는 숨김 -->
    <section v-if="!LIVE" class="trw">
      <div class="mh"><div><h1>삭제 내역</h1></div></div>
      <div class="card tr">
        <!-- 제안 · 회차를 나눠서: 지운 것의 종류가 섞이지 않게 -->
        <div class="tr-tabs" role="tablist">
          <button v-for="k in ['proposal', 'session']" :key="k" role="tab" :aria-selected="trTab === k" :class="{ on: trTab === k }" @click="trTab = k">
            {{ k === 'proposal' ? '제안' : '회차' }}<em>{{ (k === 'proposal' ? mineP : mineS).length }}</em>
          </button>
        </div>
        <ul v-if="trList.length" class="tr-l">
          <li v-for="t in trList" :key="t.id">
            <template v-if="t.kind === 'session'">
              <span class="tr-ic s"><Icon n="history" :s="16" /></span>
              <div><b><span class="mdb" :class="t.session.mode || 'practice'">{{ MODES[t.session.mode || 'practice'].label }}</span>{{ t.session.seq || t.session.no }}회차</b><small>{{ t.name }} · {{ fmtMDHM(t.deletedAt) }} 삭제</small></div>
            </template>
            <template v-else>
              <span class="tr-ic"><Icon n="file" :s="16" /></span>
              <div><b>{{ t.name }}</b><small>{{ fmtMDHM(t.deletedAt) }} 삭제{{ t.sessions?.length ? ' · 기록 ' + t.sessions.length + '회' : '' }}</small></div>
            </template>
            <button class="btn sm" @click="restore(t)">되돌리기</button>
            <button class="btn sm tr-x" @click="purging = t">완전 삭제</button>
          </li>
        </ul>
        <div v-else class="tr-none">{{ trTab === 'proposal' ? '삭제한 제안이 없습니다.' : '삭제한 회차가 없습니다.' }}</div>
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
        <p v-if="purging.kind === 'session'"><b>{{ purging.name }} · {{ sessLabel(purging.session) }}</b><br>보고서와 녹음이 함께 삭제됩니다.<br>완전히 삭제하면 되돌릴 수 없습니다.</p>
        <p v-else><b>{{ purging.name }}</b><br>{{ lossText(purging) }}<br>완전히 삭제하면 되돌릴 수 없습니다.</p>
      </Confirm>
      <Confirm v-if="wdOpen" title="회원 탈퇴할까요?" icon="alert" tone="red" danger ok="탈퇴" cancel="취소" @ok="doWithdraw" @cancel="wdOpen = false">
        <p>등록한 제안과 연습 기록, 녹음이 모두 삭제됩니다.<br>탈퇴하면 되돌릴 수 없습니다.</p>
        <!-- 백엔드 연결 모드: 탈퇴는 현재 비밀번호 확인이 필요 -->
        <div v-if="LIVE" class="wd-pw"><span class="lab">현재 비밀번호</span><PwInput v-model="wdPw" autocomplete="current-password" /><p v-if="wdErr" class="ferr">{{ wdErr }}</p></div>
      </Confirm>
    </template>
  </AppShell>
</template>

<script setup>
import PwInput from '../components/PwInput.vue'
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { store, ui, saveAccount, changePassword, withdraw, toast, PW_RULE, isAdmin, fmtMDHM, restoreProposal, restoreTrashSession, purgeProposal, sessLabel, lossText } from '../lib/store'
import { TITLES } from '../lib/titles'
import { LIVE } from '../lib/mode'
import AppShell from '../components/AppShell.vue'
import Modal from '../components/Modal.vue'
import Confirm from '../components/Confirm.vue'
import { MODES } from '../lib/panel'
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
const mineP = computed(() => mine.value.filter((t) => t.kind !== 'session'))
const mineS = computed(() => mine.value.filter((t) => t.kind === 'session'))
const trTab = ref('proposal')
const trList = computed(() => (trTab.value === 'proposal' ? mineP.value : mineS.value))
function restore(t) {
  if (t.kind !== 'session') { restoreProposal(t.id); return toast(`${t.name} 제안을 되돌렸습니다.`) }
  const err = restoreTrashSession(t)
  toast(err || `${t.name} ${sessLabel(t.session)}를 되돌렸습니다.`)
}
function purge() {
  const t = purging.value
  purgeProposal(t.id); purging.value = null
  toast(t.kind === 'session' ? `${t.name} ${sessLabel(t.session)}를 완전히 삭제했습니다.` : `${t.name} 제안을 완전히 삭제했습니다.`)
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
  if (!wdErr.value) router.push('/login')
}
</script>

<style scoped>
/* 홈 · 일정 · 대시보드와 같은 틀: 페이지 폭을 그대로 쓰고 두 칸(계정 정보 | 삭제 내역)으로 나눔 */
.acg { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 24px; align-items: start }
.acg .accw { width: auto; margin: 0; min-height: 0 }
.acg .acc { width: 100% }
.acg .wd { position: static; display: inline-block; margin-top: 14px }
@media (max-width: 900px) { .acg { grid-template-columns: 1fr } }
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
@media (max-width: 1240px) { .acg.two { flex-direction: column; align-items: center } }
</style>
