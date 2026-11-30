// A01 로그인 · A02 회원가입
import { h } from '../dom.js';
import { icon } from '../components/icons.js';
import { post, ApiError } from '../api.js';
import { rememberName } from '../state.js';

function field({ label, required, hint, type = 'text', name, autocomplete, placeholder, value = '' }) {
  const id = `f_${name}`;
  const input = h('input', { id, name, type, autocomplete, placeholder, value, required: required || null });
  // v5 시안: 비밀번호 칸 오른쪽 '비밀번호 보기 / 숨기기'
  let eye = null;
  if (type === 'password') {
    eye = h('button', { type: 'button', class: 'pw-eye', 'aria-label': '비밀번호 보기', 'aria-pressed': 'false' }, icon('eye', 16));
    eye.addEventListener('click', () => {
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      eye.setAttribute('aria-label', show ? '비밀번호 숨기기' : '비밀번호 보기');
      eye.setAttribute('aria-pressed', String(show));
      eye.replaceChildren(icon(show ? 'eyeOff' : 'eye', 16));
    });
  }
  return {
    input,
    el: h('div', { class: 'row' },
      h('label', { class: 'lab', for: id }, label, required ? h('em', { text: '*' }) : null, hint ? h('i', { text: hint }) : null),
      h('div', { class: `fld${eye ? ' pw' : ''}` }, input, eye)),
  };
}

// 디자인 v2: 카드 머리에 PTSD + 풀네임(머리글자 굵게) + 한 줄 설명. 마이크 아이콘 없음.
const EN = [['P', 'resentation '], ['T', 'raining '], ['S', 'imulation & '], ['D', 'ebriefing']];
function card(title, body) {
  return h('div', { class: 'lgw' },
    h('div', { class: 'lgc' },
      h('div', { class: 'lgh lgh2' },
        h('div', { class: 'tt' }, h('b', { text: 'PTSD' }),
          h('small', { class: 'en' }, ...EN.flatMap(([b, rest]) => [h('em', { text: b }), rest])),
          h('small', { text: '제안 발표 질의응답 모의심사' }))),
      h('div', { class: 'lgb' }, h('h1', { text: title }), ...body)));
}

export function renderLogin(root, { onDone, onSwitch, initialEmail = '' }) {
  const email = field({ label: '이메일', name: 'email', type: 'email', autocomplete: 'username', placeholder: '회사 이메일', value: initialEmail });
  const pw = field({ label: '비밀번호', name: 'password', type: 'password', autocomplete: 'current-password', placeholder: '비밀번호' });
  const err = h('p', { class: 'ferr', role: 'alert', hidden: true });
  const submit = h('button', { type: 'submit', class: 'btn pri full lg' }, '로그인');
  // v5 시안: '계정이 없으신가요? 회원가입' + 비밀번호 분실 안내
  const form = h('form', { novalidate: true }, email.el, pw.el, err, submit,
    h('p', { class: 'lgf' }, '계정이 없으신가요? ', h('button', { type: 'button', onclick: onSwitch }, '회원가입')),
    h('p', { class: 'lgf2', text: '비밀번호를 잊으셨다면 관리자에게 문의해 주세요.' }));
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    err.hidden = true;
    const em = email.input.value.trim(), p = pw.input.value;
    if (!em || !p) { showErr('이메일과 비밀번호를 입력해 주세요.'); (em ? pw : email).input.focus(); return; }
    submit.disabled = true; submit.textContent = '로그인 중…';
    try {
      const body = await post('/api/auth/login', { email: em, password: p });
      onDone(body.user);
    } catch (ex) {
      showErr(ex instanceof ApiError && (ex.status === 401 || ex.status === 422) ? '이메일 또는 비밀번호가 맞지 않습니다.' : ex.message);
      submit.disabled = false; submit.textContent = '로그인';
    }
  });
  function showErr(t) { err.textContent = t; err.hidden = false; }
  root.replaceChildren(card('로그인', [form]));
  requestAnimationFrame(() => (initialEmail ? pw : email).input.focus());
}

export function renderRegister(root, { onDone, onSwitch }) {
  const name = field({ label: '이름', required: true, name: 'name', autocomplete: 'name', placeholder: '홍길동' });
  const email = field({ label: '이메일', required: true, name: 'email', type: 'email', autocomplete: 'username', placeholder: 'name@company.com' });
  // 서버 규칙(12자 이상)에 맞춘다 — 시안 문구 "8자 이상"과 다름(서버 lab_auth.Credentials min_length=12).
  const pw = field({ label: '비밀번호', required: true, hint: '12자 이상, 영문과 숫자', name: 'password', type: 'password', autocomplete: 'new-password' });
  const pw2 = field({ label: '비밀번호 확인', required: true, name: 'password2', type: 'password', autocomplete: 'new-password' });
  const err = h('p', { class: 'ferr', role: 'alert', hidden: true });
  const submit = h('button', { type: 'submit', class: 'btn pri full lg' }, '가입하기');
  const form = h('form', { novalidate: true }, name.el, email.el, pw.el, pw2.el, err, submit,
    h('p', { class: 'lgf' }, '이미 계정이 있으신가요? ', h('button', { type: 'button', onclick: onSwitch }, '로그인')));
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    err.hidden = true;
    const n = name.input.value.trim(), em = email.input.value.trim(), p = pw.input.value;
    if (!n) return fail('이름을 입력해 주세요.', name);
    if (!/^[^@\s]+@[^@\s]+$/.test(em)) return fail('이메일을 확인해 주세요.', email);
    if (p.length < 12 || !/[A-Za-z]/.test(p) || !/\d/.test(p)) return fail('비밀번호는 영문과 숫자를 섞어 12자 이상으로 정해 주세요.', pw);
    if (p !== pw2.input.value) return fail('비밀번호 확인이 일치하지 않습니다.', pw2);
    submit.disabled = true; submit.textContent = '가입 중…';
    try {
      const body = await post('/api/auth/register', { email: em, password: p });
      rememberName(em, n);
      onDone(body.user);
    } catch (ex) {
      fail(ex instanceof ApiError && ex.status === 409 ? '이미 가입된 이메일입니다.' : ex.message, ex instanceof ApiError && ex.status === 409 ? email : null);
      submit.disabled = false; submit.textContent = '가입하기';
    }
  });
  function fail(t, f) { err.textContent = t; err.hidden = false; if (f) f.input.focus(); }
  root.replaceChildren(card('회원가입', [form]));
  requestAnimationFrame(() => name.input.focus());
}
