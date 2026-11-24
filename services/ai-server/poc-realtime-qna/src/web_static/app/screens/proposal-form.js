// B05 제안서 추가 · B06 등록할 수 없는 파일 · B07 제안서 수정 · B08 삭제 확인
import { h, fileSize, ext, FILE_KINDS } from '../dom.js';
import { icon } from '../components/icons.js';
import { openModal, modalHeader, confirmModal, toast } from '../components/modal.js';
import { upload, get, post, del, enc, ApiError } from '../api.js';
import { loadProposals, store } from '../state.js';
import { navigate } from '../layout.js';
import { datePicker } from '../components/datepicker.js';

// 예상 Q&A는 선택: 올리지 않으면 서비스가 제안요청서·제안서로 예상 질문을 만든다(서버 쪽 자동 생성).
// FILE_KINDS(공용)는 그대로 두고 이 폼에서만 필수 여부를 덮어쓴다.
const KINDS = FILE_KINDS.map((k) => (k[1] === 'expected_qa' ? [k[0], k[1], k[2], false] : k));
const QA_AUTO_NOTE = '올리지 않으면 제안요청서·제안서로 예상 질문을 만들어 드립니다.';

const OK_EXT = ['PDF', 'DOCX', 'TXT', 'MD', 'XLSX', 'PPTX', 'HWPX', 'HWP'];
const ACCEPT = '.pdf,.docx,.txt,.md,.xlsx,.pptx,.hwpx,.hwp';
const MAX = 400 * 1024 * 1024;
const FORMAT_HINT = {
  rfp: 'PDF, HWP, HWPX', proposal: 'PDF, HWP, HWPX', expected_qa: 'XLSX, DOCX, PDF', presentation: 'PPTX, PDF',
};

function checkFile(key, file) {
  if (!file) return null;
  if (!OK_EXT.includes(ext(file.name))) return `지원하지 않는 형식입니다. ${FORMAT_HINT[key]}로 올려 주세요.`;
  if (file.size > MAX) return '파일당 400MB까지 올릴 수 있습니다.';
  if (file.size === 0) return '빈 파일입니다. 내용이 있는 파일을 올려 주세요.';
  return null;
}

function pickFile(onPick) {
  const input = h('input', { type: 'file', accept: ACCEPT, style: 'display:none' });
  input.addEventListener('change', () => { if (input.files[0]) onPick(input.files[0]); input.remove(); });
  document.body.appendChild(input);
  input.click();
}

// 11.18 시안: 발표 예정일은 달력 팝업(DatePicker, "날짜 선택")
function dateField(value, id) {
  return datePicker(value || '', { id, label: '발표 예정일' });
}

function serverFileErrors(ex) {
  const files = ex instanceof ApiError && ex.body && typeof ex.body.files === 'object' && ex.body.files ? ex.body.files : {};
  const out = {};
  for (const [k, v] of Object.entries(files)) if (v) out[k] = String(v);
  return out;
}

export async function openProposalForm({ id = null }) {
  if (id) return openEdit(id);
  const state = { files: {}, errors: {}, general: '', busy: false, progress: 0 };
  const titleInput = h('input', { id: 'pf_title', type: 'text', maxlength: '120', placeholder: '예) ○○공단 차세대 데이터 플랫폼', 'data-autofocus': '' });
  const date = dateField('', 'pf_date');
  const bar = h('div', { class: 'badbar', style: 'margin-bottom:14px', role: 'alert', hidden: true });
  const slots = h('div', { class: 'slots' });
  const hint = h('span', { class: 'h', text: 'PDF · HWP · HWPX · XLSX · PPTX · 파일당 400MB' });
  const cancel = h('button', { type: 'button', class: 'btn' }, '취소');
  const submit = h('button', { type: 'button', class: 'btn pri' }, '등록');
  const foot = h('div', { class: 'mft' }, hint, cancel, submit);

  function setFile(key, file) {
    state.files[key] = file;
    const err = checkFile(key, file);
    if (err) state.errors[key] = err; else delete state.errors[key];
    state.general = '';
    draw();
  }

  function slot([, key, label, required]) {
    const file = state.files[key];
    const err = state.errors[key];
    const el = h('div', { class: `slot${err ? ' bad' : ''}` },
      h('div', { class: 'slh' }, label, required ? h('em', { text: '*' }) : h('i', { text: '선택' }),
        file && !required ? h('button', { type: 'button', class: 'rm', 'aria-label': `${label} 빼기`, onclick: () => { delete state.files[key]; delete state.errors[key]; draw(); } }, '빼기') : null));
    if (file) {
      el.append(h('button', { type: 'button', class: 'sf', 'aria-label': `${label}: ${file.name}. 눌러서 다른 파일로 바꾸기`, onclick: () => pickFile((f2) => setFile(key, f2)) },
        h('span', { class: 'fi' }, icon('file', 18)),
        h('div', null, h('b', { text: file.name }), h('small', { text: `${ext(file.name) || '파일'} · ${fileSize(file.size)}` })),
        h('span', { class: 'st' }, err ? icon('x', 16, 2.2) : icon('okc', 18))));
    } else {
      el.append(h('button', { type: 'button', class: 'se', 'aria-label': `${label} 올리기`, onclick: () => pickFile((f2) => setFile(key, f2)) }, icon('upload', 16), '끌어 놓거나 눌러서 올리기'));
    }
    if (err) el.append(h('p', { class: 'em', text: err }));
    else if (key === 'expected_qa' && !file) el.append(h('p', { class: 'slnote', text: QA_AUTO_NOTE }));
    el.addEventListener('dragover', (e) => { e.preventDefault(); el.classList.add('drag'); });
    el.addEventListener('dragleave', () => el.classList.remove('drag'));
    el.addEventListener('drop', (e) => { e.preventDefault(); el.classList.remove('drag'); const f2 = e.dataTransfer?.files?.[0]; if (f2) setFile(key, f2); });
    return el;
  }

  function ready() {
    return titleInput.value.trim() && KINDS.every(([, key, , req]) => !req || state.files[key]) && !Object.keys(state.errors).length && !state.busy;
  }

  function draw() {
    const nBad = Object.keys(state.errors).length;
    bar.hidden = !nBad && !state.general;
    if (typeof modal !== 'undefined') modal.setTop(bar.hidden ? 110 : 80);
    bar.replaceChildren(icon('warn', 16), h('span', { text: nBad ? `파일 ${nBad}개를 바꿔야 등록할 수 있습니다.` : state.general }));
    slots.replaceChildren(...KINDS.map(slot));
    const ok = ready();
    submit.className = `btn ${ok ? 'pri' : 'off'}`;
    submit.setAttribute('aria-disabled', String(!ok));
    submit.textContent = state.busy ? '등록 중…' : '등록';
    cancel.disabled = state.busy;
    if (state.busy) {
      const pct = Math.round(state.progress * 100);
      hint.replaceWith(Object.assign(h('div', { class: 'upg h' }, h('span', { text: pct < 100 ? `올리는 중 ${pct}%` : '분석 준비 중…' }), h('div', { class: 'pb' }, h('i', { style: `width:${pct}%` }))), {}));
    }
  }

  titleInput.addEventListener('input', () => draw());

  const modal = openModal({
    width: 820, label: '제안 추가', top: 110,
    content: (m) => [
      modalHeader('제안 추가', 'RFP와 제안서는 꼭 올려 주세요 · 예상 Q&A와 발표자료는 선택', 'file', () => { if (!state.busy) m.close(); }),
      h('div', { class: 'mbd' }, bar,
        h('div', { class: 'nrow' },
          h('div', null, h('label', { class: 'lab', for: 'pf_title' }, '제안서 이름', h('em', { text: '*' })), h('div', { class: 'fld' }, titleInput)),
          h('div', null, h('label', { class: 'lab', for: 'pf_date' }, '발표 예정일', h('i', { text: '선택' })), date.el)),
        slots),
      foot,
    ],
  });
  cancel.addEventListener('click', () => modal.close());
  submit.addEventListener('click', async () => {
    if (!ready()) {
      if (!titleInput.value.trim()) { state.general = '제안서 이름을 입력해 주세요.'; draw(); titleInput.focus(); }
      else if (!Object.keys(state.errors).length) { state.general = 'RFP와 제안서를 올려 주세요.'; draw(); }
      return;
    }
    const fd = new FormData();
    fd.append('title', titleInput.value.trim());
    if (date.input.value) fd.append('presentation_date', date.input.value);
    for (const [, key] of FILE_KINDS) if (state.files[key]) fd.append(key, state.files[key]);
    state.busy = true; state.progress = 0; modal.setDismissible(false); draw();
    const upg = () => foot.querySelector('.upg');
    try {
      await upload('POST', '/api/proposals', fd, (p) => {
        state.progress = p;
        const el = upg();
        if (el) { const pct = Math.round(p * 100); el.firstChild.textContent = pct < 100 ? `올리는 중 ${pct}%` : '분석 준비 중…'; el.querySelector('i').style.width = `${pct}%`; }
      });
      modal.close();
      toast('자료 분석을 시작했습니다. 끝나면 카드에 시작 버튼이 생깁니다.');
      loadProposals();
      if (location.hash && location.hash !== '#/') navigate('#/');
    } catch (ex) {
      state.busy = false; modal.setDismissible(true);
      const errs = serverFileErrors(ex);
      Object.assign(state.errors, errs);
      state.general = Object.keys(errs).length ? '' : ex.message;
      const u = upg(); if (u) u.replaceWith(hint);
      draw();
    }
  });
  draw();
}

// 용어 사전: 문서에서 자동으로 뽑은 용어(자동)와 직접 넣은 용어(직접). 최종 음성 인식 힌트 · 교정과 답변 판정에 쓴다.
// 추가 · 삭제는 바로 저장된다(제안서 저장 버튼과 별개).
function termsSection(id) {
  const state = { terms: null, error: '', busy: false };
  const list = h('div', { class: 'terms', style: 'display:flex;flex-wrap:wrap;gap:6px;max-height:150px;overflow:auto;margin-top:6px' });
  const input = h('input', { id: 'pe_term', type: 'text', maxlength: '60', placeholder: '예) 레이크하우스, SER-004' });
  const addBtn = h('button', { type: 'button', class: 'btn' }, '추가');
  const note = h('p', { class: 'hint', style: 'margin:6px 0 0' });
  const el = h('div', { style: 'margin-top:16px' },
    h('label', { class: 'lab', for: 'pe_term' }, '용어 사전', h('i', { text: '음성 인식 교정 · 답변 판정에 씀' })),
    h('div', { style: 'display:flex;gap:8px' }, h('div', { class: 'fld', style: 'flex:1' }, input), addBtn),
    list, note);

  function draw() {
    if (state.terms === null) { list.replaceChildren(h('span', { class: 'hint', text: '용어를 불러오는 중…' })); return; }
    list.replaceChildren(...(state.terms.length ? state.terms.map((t) => h('span', { class: 'chip', title: t.source === 'user' ? '직접 추가한 용어' : `문서에서 ${t.freq}번 나온 용어` },
      h('span', { text: t.term }),
      h('small', { style: 'font-weight:500;opacity:.7', text: t.source === 'user' ? '직접' : '자동' }),
      h('button', { type: 'button', class: 'rm', style: 'border:0;background:none;padding:0 0 0 2px;cursor:pointer;color:inherit', 'aria-label': `${t.term} 용어 지우기`, onclick: () => remove(t) }, icon('x', 12, 2.2)),
    )) : [h('span', { class: 'hint', text: '아직 용어가 없습니다. 자주 틀리게 받아 적히는 이름이나 약어를 넣어 주세요.' })]));
    note.textContent = state.error || (state.terms.length ? `${state.terms.length}개 · 앞쪽 용어부터 음성 인식 힌트로 씁니다(숫자 용어 제외).` : '');
    note.style.color = state.error ? 'var(--bad)' : '';
    addBtn.disabled = state.busy;
  }

  async function load() {
    try { state.terms = (await get(`/api/proposals/${enc(id)}/terms`)).terms || []; state.error = ''; }
    catch (ex) { state.terms = []; state.error = `용어 사전을 불러오지 못했습니다. ${ex.message}`; }
    draw();
  }

  async function add() {
    const term = input.value.trim();
    if (!term || state.busy) return;
    state.busy = true; draw();
    try {
      const res = await post(`/api/proposals/${enc(id)}/terms`, { term });
      state.terms = [res.term, ...(state.terms || []).filter((t) => t.id !== res.term.id)];
      input.value = ''; state.error = '';
    } catch (ex) { state.error = ex.message; }
    state.busy = false; draw();
    input.focus();
  }

  async function remove(t) {
    if (state.busy) return;
    state.busy = true; draw();
    try {
      await del(`/api/proposals/${enc(id)}/terms/${enc(t.id)}`);
      state.terms = state.terms.filter((x) => x.id !== t.id); state.error = '';
    } catch (ex) { state.error = `지우지 못했습니다. ${ex.message}`; }
    state.busy = false; draw();
  }

  addBtn.addEventListener('click', add);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); add(); } });
  draw();
  load();
  return el;
}

async function openEdit(id) {
  let detail;
  try { detail = await get(`/api/proposals/${enc(id)}`); }
  catch (ex) { toast(`제안서를 불러오지 못했습니다. ${ex.message}`, { iconName: 'warn' }); return; }
  // v5 시안: 한 번 등록한 자료는 바꾸지 않는다(이름 · 발표 예정일만). 자료가 없을 때만 올릴 수 있다.
  const registered = (detail.files || []).length > 0;
  const locked = registered || Number(detail.round_count) > 0;
  const state = { files: {}, errors: {}, general: '', busy: false };
  const titleInput = h('input', { id: 'pe_title', type: 'text', maxlength: '120', value: detail.title || '', 'data-autofocus': '' });
  const date = dateField(detail.presentation_date || '', 'pe_date');
  const list = h('div', { class: 'lfs' });
  const msg = h('div');
  const cancel = h('button', { type: 'button', class: 'btn' }, '취소');
  const save = h('button', { type: 'button', class: 'btn pri' }, '저장');
  const byKind = Object.fromEntries((detail.files || []).map((f) => [f.kind, f]));

  function draw() {
    list.replaceChildren(...FILE_KINDS.map(([kind, key, label]) => {
      const cur = byKind[kind];
      const nf = state.files[key];
      const name = nf ? nf.name : cur ? cur.filename : '올린 파일 없음';
      const inner = [icon('file', 15), h('em', { text: label }), h('span', { text: name })];
      if (locked) return h('div', { class: 'lf' }, ...inner);
      return h('button', { type: 'button', class: `lf${nf ? ' new' : ''}`, 'aria-label': `${label} 바꾸기 (현재 ${name})`, onclick: () => pickFile((f2) => {
        state.files[key] = f2;
        const err = checkFile(key, f2);
        if (err) state.errors[key] = `${label}: ${err}`; else delete state.errors[key];
        draw();
      }) }, ...inner, h('span', { class: 'chg', text: nf ? '바뀜' : '바꾸기' }));
    }));
    const errs = Object.values(state.errors);
    const nodes = [];
    if (locked) nodes.push(h('div', { class: 'infobar', style: 'margin-top:14px' }, icon('info', 16), registered ? '등록한 자료는 바꿀 수 없습니다. 이름과 발표 예정일만 바꿀 수 있습니다.' : '연습 기록이 있어 이름과 발표 예정일만 바꿀 수 있습니다.'));
    else nodes.push(h('div', { class: 'infobar', style: 'margin-top:14px' }, icon('info', 16), 'RFP와 제안서를 올리고 저장하면 자료 등록이 끝나고 분석을 시작합니다.'));
    for (const e of errs) nodes.push(h('div', { class: 'badbar', style: 'margin-top:10px', role: 'alert' }, icon('warn', 16), h('span', { text: e })));
    if (state.general) nodes.push(h('div', { class: 'badbar', style: 'margin-top:10px', role: 'alert' }, icon('warn', 16), h('span', { text: state.general })));
    msg.replaceChildren(...nodes);
    const ok = titleInput.value.trim() && !errs.length && !state.busy;
    save.className = `btn ${ok ? 'pri' : 'off'}`;
    save.setAttribute('aria-disabled', String(!ok));
    save.textContent = state.busy ? '저장 중…' : '저장';
    cancel.disabled = state.busy;
  }
  titleInput.addEventListener('input', draw);
  const modal = openModal({
    width: 640, label: '제안서 수정', top: 190,
    content: (m) => [
      modalHeader('제안서 수정', detail.title || '', 'edit', () => { if (!state.busy) m.close(); }),
      h('div', { class: 'mbd' },
        h('div', { class: 'nrow' },
          h('div', null, h('label', { class: 'lab', for: 'pe_title' }, '제안서 이름', h('em', { text: '*' })), h('div', { class: 'fld' }, titleInput)),
          h('div', null, h('label', { class: 'lab', for: 'pe_date' }, '발표 예정일', h('i', { text: '선택' })), date.el)),
        h('span', { class: 'lab', text: '올린 자료' }), list, msg, termsSection(id)),
      h('div', { class: 'mft' }, h('span', { class: 'h' }), cancel, save),
    ],
  });
  cancel.addEventListener('click', () => modal.close());
  save.addEventListener('click', async () => {
    if (save.getAttribute('aria-disabled') === 'true') { if (!titleInput.value.trim()) titleInput.focus(); return; }
    const fd = new FormData();
    const title = titleInput.value.trim();
    if (title !== detail.title) fd.append('title', title);
    if ((date.input.value || '') !== (detail.presentation_date || '')) fd.append('presentation_date', date.input.value || '');
    for (const [k, f] of Object.entries(state.files)) fd.append(k, f);
    if (![...fd.keys()].length) { modal.close(); return; }
    state.busy = true; state.general = ''; modal.setDismissible(false); draw();
    try {
      await upload('PATCH', `/api/proposals/${enc(id)}`, fd);
      modal.close();
      toast(Object.keys(state.files).length ? '저장했습니다. 바뀐 자료로 다시 분석합니다.' : '저장했습니다.');
      await loadProposals();
      window.dispatchEvent(new HashChangeEvent('hashchange'));
    } catch (ex) {
      state.busy = false; modal.setDismissible(true);
      const errs = serverFileErrors(ex);
      for (const [k, v] of Object.entries(errs)) state.errors[k] = v;
      state.general = Object.keys(errs).length ? '' : ex.message;
      draw();
    }
  });
  draw();
}

export async function confirmDelete(p) {
  // 11.18 시안: 삭제는 휴지통으로(관리자가 되돌리거나 완전히 지울 수 있음)
  const n = Number(p.round_count) || 0;
  let detail = '';
  try {
    const { cached, counts } = await import('../records.js');
    const rounds = cached(p.id)?.rounds;
    if (rounds && rounds.length) { const c = counts(rounds); detail = [c.practice ? `연습 ${c.practice}` : null, c.real ? `실전 ${c.real}` : null].filter(Boolean).join(' · '); }
  } catch { /* 기록 수 없이도 진행 */ }
  const ok = await confirmModal({
    iconName: 'x', tone: 'red', title: '제안을 삭제할까요?',
    lines: [p.title, n ? `기록 ${n}회${detail ? `(${detail})` : ''}도 함께 삭제됩니다.` : '올린 자료도 함께 삭제됩니다.', '잘못 지웠다면 관리자에게 되돌려 달라고 요청할 수 있습니다.'],
    okText: '삭제', okClass: 'redf', top: 280,
  });
  if (!ok) return;
  try {
    await del(`/api/proposals/${enc(p.id)}`);
    toast(`${p.title} 제안을 삭제했습니다.`);
    if (String(store.selectedId) === String(p.id)) navigate('#/');
    loadProposals();
  } catch (ex) {
    toast(`삭제하지 못했습니다. ${ex.message}`, { iconName: 'warn' });
  }
}
