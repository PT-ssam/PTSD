// 계정 정보(11.16 시안 #/account): 이름 · 이메일(읽기 전용) · 부서 · 직책 · 비밀번호 변경 · 회원 탈퇴 안내.
// 서버: GET/PATCH /api/account (lab_users의 name·dept·title), POST /api/account/password (현재 비밀번호 확인).
// 11.18 시안: 관리자에게는 오른쪽에 '삭제된 제안'(되돌리기 · 완전 삭제)이 붙는다(/api/admin/proposals/trash).
import { h, fmtMDHM } from '../dom.js';
import { icon } from '../components/icons.js';
import { openModal, modalHeader, toast, confirmModal } from '../components/modal.js';
import { get, post, patch, del, enc } from '../api.js';
import { loadProposals } from '../state.js';
import { store, emit, displayName } from '../state.js';

export const TITLES = ['사원', '대리', '과장', '차장', '부장', 'PM', 'PL', '임원'];

function merge(account) {
  if (!account || !store.user || account.id !== store.user.id) return;
  store.user = { ...store.user, name: account.name || null, dept: account.dept || null, title: account.title || null,
    created_at: account.created_at, last_login_at: account.last_login_at };
  emit();
}

// 로그인 직후: 서버 프로필을 store.user에 합친다. 서버에 이름이 없고 이 브라우저가 가입 때 이름을 기억하고 있으면 한 번 옮긴다.
export async function loadAccount() {
  try {
    const { account } = await get('/api/account');
    if (account && !account.name && store.user) {
      const local = displayName({ email: account.email });
      const fallback = String(account.email || '').split('@')[0];
      if (local && local !== fallback) {
        try { merge((await patch('/api/account', { name: local })).account); return; } catch { /* 이름 옮기기 실패는 무시 */ }
      }
    }
    merge(account);
  } catch { /* 계정 정보 없이도 동작 */ }
}

function pwRow(label, hint) {
  const input = h('input', { type: 'password', autocomplete: label === '현재 비밀번호' ? 'current-password' : 'new-password' });
  return { input, el: h('div', { class: 'row', style: 'margin-bottom:14px' }, h('span', { class: 'lab' }, label, hint ? h('i', { text: hint }) : null), h('label', { class: 'fld' }, input)) };
}

function openPasswordModal() {
  const cur = pwRow('현재 비밀번호'), next = pwRow('새 비밀번호', '12자 이상, 영문 · 숫자'), next2 = pwRow('새 비밀번호 확인');
  const err = h('p', { class: 'ferr', role: 'alert', hidden: true });
  const okBtn = h('button', { type: 'button', class: 'btn pri' }, '변경');
  const fail = (t, row) => { err.textContent = t; err.hidden = false; row?.input.focus(); };
  const m = openModal({
    width: 480, label: '비밀번호 변경', initialFocus: cur.input,
    content: (mm) => [
      modalHeader('비밀번호 변경', null, 'shield', () => mm.close()),
      h('div', { class: 'mbd' }, cur.el, next.el, next2.el, err),
      h('div', { class: 'mft' }, h('span', { class: 'h' }), h('button', { type: 'button', class: 'btn', onclick: () => mm.close() }, '취소'), okBtn),
    ],
  });
  okBtn.addEventListener('click', async () => {
    err.hidden = true;
    const a = cur.input.value, b = next.input.value, c = next2.input.value;
    if (!a) return fail('현재 비밀번호를 입력해 주세요.', cur);
    if (b.length < 12 || !/[A-Za-z]/.test(b) || !/\d/.test(b)) return fail('12자 이상, 영문과 숫자를 모두 넣어 주세요.', next);
    if (b !== c) return fail('새 비밀번호가 같지 않습니다.', next2);
    okBtn.disabled = true;
    try {
      await post('/api/account/password', { current_password: a, new_password: b });
      m.close();
      toast('비밀번호를 바꿨습니다. 다른 기기의 로그인은 끝났습니다.', { iconName: 'check' });
    } catch (e) {
      fail(e.message, e.status === 403 ? cur : next);
    } finally { okBtn.disabled = false; }
  });
}

export function renderAccount(main) {
  let alive = true;
  main.append(h('div', { class: 'emp' }, h('i', { class: 'spin' }), h('p', { text: '계정 정보를 불러오고 있습니다' })));

  function draw(acc) {
    const name = h('input', { value: acc.name || displayName(store.user), maxlength: '40', autocomplete: 'name' });
    const dept = h('input', { value: acc.dept || '', maxlength: '40', placeholder: '부서 입력' });
    const title = h('select', null, h('option', { value: '', text: '선택' }), ...TITLES.map((t) => h('option', { value: t, text: t })));
    title.value = acc.title || '';
    const save = h('button', { type: 'button', class: 'btn off', disabled: true }, '저장');
    const changed = () => name.value.trim() !== (acc.name || '') || dept.value.trim() !== (acc.dept || '') || title.value !== (acc.title || '');
    const sync = () => { const ok = changed() && name.value.trim(); save.disabled = !ok; save.className = `btn ${ok ? 'pri' : 'off'}`; };
    for (const el of [name, dept]) el.addEventListener('input', sync);
    title.addEventListener('change', sync);
    save.addEventListener('click', async () => {
      save.disabled = true;
      try {
        const { account } = await patch('/api/account', { name: name.value.trim(), dept: dept.value.trim(), title: title.value });
        acc = account;
        merge(account);
        toast('저장했습니다.', { iconName: 'check' });
      } catch (e) { toast(`저장하지 못했습니다. ${e.message}`, { iconName: 'warn' }); }
      sync();
    });
    const roleLabel = acc.role === 'ADMIN' ? '서비스 관리자' : acc.role === 'REVIEWER' ? '운영진' : '일반 사용자';
    const admin = acc.role === 'ADMIN' || store.user?.role === 'ADMIN';
    const accBox = h('div', { class: 'accw' },
      h('div', { class: 'mh' }, h('div', null, h('h1', { text: '계정 정보' }))),
      h('div', { class: 'card acc' },
        h('div', { class: 'row' }, h('span', { class: 'lab', text: '이름' }), h('label', { class: 'fld' }, name)),
        h('div', { class: 'row' }, h('span', { class: 'lab' }, '이메일', h('i', { text: roleLabel })), h('label', { class: 'fld ro' }, h('input', { value: acc.email || '', readonly: true }))),
        h('div', { class: 'row two' },
          h('div', null, h('span', { class: 'lab', text: '부서' }), h('label', { class: 'fld' }, dept)),
          h('div', null, h('span', { class: 'lab', text: '직책' }), h('label', { class: 'fld' }, title, h('span', { class: 'r' }, icon('down', 15))))),
        h('div', { class: 'row' }, h('span', { class: 'lab', text: '비밀번호' }),
          h('div', { class: 'pwr' }, h('label', { class: 'fld ro' }, h('input', { value: '••••••••••', readonly: true, 'aria-label': '비밀번호(가려짐)' })),
            h('button', { type: 'button', class: 'btn', onclick: openPasswordModal }, '비밀번호 변경'))),
        h('div', { class: 'accf' }, save)),
      h('button', { type: 'button', class: 'wd', onclick: withdrawInfo }, '회원 탈퇴'));
    main.replaceChildren(admin ? h('div', { class: 'acg two' }, accBox, trashSection()) : accBox);
    sync();
  }

  // 삭제된 제안(관리자): 목록 · 되돌리기 · 완전 삭제
  function trashSection() {
    const box = h('div', { class: 'card tr' }, h('p', { class: 'tr-none' }, h('i', { class: 'spin' })));
    async function load() {
      let list;
      try { list = (await get('/api/admin/proposals/trash')).proposals || []; }
      catch (e) { if (alive) box.replaceChildren(h('p', { class: 'tr-none', text: `삭제된 제안을 불러오지 못했습니다. ${e.message}` })); return; }
      if (!alive) return;
      box.replaceChildren(list.length ? h('ul', { class: 'tr-l' }, ...list.map((x) => h('li', null,
        h('span', { class: 'tr-ic' }, icon('file', 16)),
        h('div', null, h('b', { text: x.title || '(이름 없음)' }),
          h('small', { text: `${fmtMDHM(x.deleted_at)} 삭제${x.owner_name || x.owner_email ? ` · ${x.owner_name || x.owner_email}` : ''}${x.round_count ? ` · 기록 ${x.round_count}회` : ''}` })),
        h('button', { type: 'button', class: 'btn sm', onclick: (e) => restore(x, e.currentTarget) }, '되돌리기'),
        h('button', { type: 'button', class: 'btn sm tr-x', onclick: () => purge(x) }, '완전 삭제'))))
        : h('p', { class: 'tr-none', text: '삭제된 제안이 없습니다.' }));
    }
    async function restore(x, btn) {
      btn.disabled = true;
      try { await post(`/api/admin/proposals/${enc(x.id)}/restore`, {}); toast(`${x.title} 제안을 되돌렸습니다.`, { iconName: 'check' }); loadProposals(); load(); }
      catch (e) { btn.disabled = false; toast(`되돌리지 못했습니다. ${e.message}`, { iconName: 'warn' }); }
    }
    async function purge(x) {
      const ok = await confirmModal({ iconName: 'x', tone: 'red', title: '완전히 삭제할까요?', lines: [x.title, '기록과 녹음이 함께 지워지고, 되돌릴 수 없습니다.'], okText: '완전 삭제', okClass: 'redf' });
      if (!ok) return;
      try { await del(`/api/admin/proposals/${enc(x.id)}`); toast(`${x.title} 제안을 완전히 삭제했습니다.`); load(); }
      catch (e) { toast(`삭제하지 못했습니다. ${e.message}`, { iconName: 'warn' }); }
    }
    load();
    return h('section', { class: 'trw' }, h('div', { class: 'mh' }, h('div', null, h('h1', { text: '삭제된 제안' }))), box);
  }

  (async () => {
    try {
      const { account } = await get('/api/account');
      if (alive) draw(account);
    } catch (e) {
      if (!alive) return;
      main.replaceChildren(h('div', { class: 'errbox' }, h('h2', { text: '계정 정보를 불러오지 못했습니다' }), h('p', { text: e.message }), h('a', { class: 'btn', href: '#/' }, '메인으로')));
    }
  })();
  return () => { alive = false; };
}

// 회원 탈퇴: 스스로 지우는 API가 없어(제안·녹음 일괄 삭제 미구현) 관리자에게 요청하도록 안내한다.
export async function withdrawInfo() {
  await confirmModal({ iconName: 'trash', tone: 'red', title: '회원 탈퇴', lines: ['탈퇴는 아직 화면에서 처리할 수 없습니다.', '서비스 관리자에게 계정 삭제를 요청해 주세요.'], cancelText: '', okText: '확인' });
}
