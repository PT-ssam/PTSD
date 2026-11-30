// 일정(11.16 시안 #/calendar + v5): 월 달력(발표·일정, 일정 항목 색) + 고른 날의 목록(완료 표시 · 삭제) + 일정 추가 폼 + 다가오는 발표.
// v5 시안: 일정 항목 관리(이름 고치기 · 색 바꾸기 · 추가 · 삭제 — 삭제하면 그 항목 일정도 함께 지움), 시간은 24시간제.
// 개인 일정은 서버(/api/schedules, 사용자별)에, 발표 예정일은 제안 정보(lab_projects)에서 온다.
import { h, dday, ddayHot, fmtDate } from '../dom.js';
import { icon } from '../components/icons.js';
import { toast, confirmModal } from '../components/modal.js';
import { store, subscribe, loadProposals } from '../state.js';
import { navigate } from '../layout.js';
import { enc } from '../api.js';
import { selectBox } from '../components/select.js';
import { ymd, WEEK as W, eventWhen, listSchedules, createSchedule, updateSchedule, deleteSchedule, createCategory, updateCategory, deleteCategory } from '../schedule.js';

export const PALETTE = ['#dc2626', '#2563eb', '#16a34a', '#eab308', '#1f2937', '#06b6d4', '#92400e'];

const plusHour = (t) => { const [hh, mm] = t.split(':').map(Number); return hh < 23 ? `${String(hh + 1).padStart(2, '0')}:${String(mm).padStart(2, '0')}` : '23:30'; };

export function renderCalendar(main) {
  let alive = true;
  const today = new Date();
  const todayKey = ymd(today);
  const q = new URLSearchParams(location.hash.split('?')[1] || '');
  let sel = /^\d{4}-\d{2}-\d{2}$/.test(q.get('d') || '') ? q.get('d') : todayKey;
  const sd0 = new Date(`${sel}T00:00:00`);
  let view = new Date(sd0.getFullYear(), sd0.getMonth(), 1);
  let events = [];           // 이 화면 범위(6주)의 개인 일정
  let cats = [];             // v5 시안: 일정 항목(이름 · 색)
  let catOpen = false, colorFor = null, newCat = '';
  let loadedRange = '';
  let loadError = null;
  // 추가 폼 상태(시안: 제안 선택 · 제목 · 기간 · 하루 종일 · 시간)
  const form = { pid: '', cat: '', title: '', start: sel, end: sel, allDay: false, t1: '10:00', t2: '11:00', busy: false };

  function range() {
    const first = new Date(view.getFullYear(), view.getMonth(), 1);
    const start = new Date(first); start.setDate(1 - first.getDay());
    const end = new Date(start); end.setDate(start.getDate() + 41);
    return [ymd(start), ymd(end), start];
  }

  async function fetchEvents(force = false) {
    const [a, b] = range();
    const key = `${a}~${b}`;
    if (!force && key === loadedRange) return;
    loadedRange = key;
    try {
      const body = await listSchedules(a, b);
      if (!alive || loadedRange !== key) return;
      events = Array.isArray(body.events) ? body.events : [];
      cats = Array.isArray(body.categories) ? body.categories : cats;
      loadError = null;
    } catch (e) { if (alive) { loadError = e; events = []; } }
    if (alive) draw();
  }

  // 그날의 항목: 발표(먼저) → 일정(시작일 · 여러 날 먼저 · 시간 순)
  function itemsOn(key) {
    const out = [];
    for (const p of store.proposals) {
      if (p.presentation_date && String(p.presentation_date).slice(0, 10) === key) out.push({ kind: 'pres', id: `p${p.id}`, title: `${p.title} 발표`, p });
    }
    const evs = events.filter((e) => e.start_date <= key && e.end_date >= key)
      .sort((x, y) => x.start_date.localeCompare(y.start_date) || (y.end_date > y.start_date) - (x.end_date > x.start_date) || (x.start_time || '').localeCompare(y.start_time || ''));
    for (const e of evs) out.push({ kind: 'ev', id: e.id, title: e.title, e });
    return out;
  }

  async function addEvent() {
    if (!form.title.trim() || form.busy) return;
    form.busy = true;
    try {
      await createSchedule({ title: form.title.trim(), start_date: form.start, end_date: form.end, all_day: form.allDay,
        start_time: form.allDay ? null : form.t1, end_time: form.allDay ? null : form.t2, project_id: form.pid || null,
        category_id: form.cat || null });
      form.title = '';
      toast('일정을 추가했습니다.', { iconName: 'check' });
      await fetchEvents(true);
    } catch (e) { toast(`일정을 추가하지 못했습니다. ${e.message}`, { iconName: 'warn' }); }
    finally { form.busy = false; if (alive) draw(); }
  }

  async function removeEvent(e) {
    try {
      await deleteSchedule(e.id);
      toast(`'${e.title}' 일정을 삭제했습니다.`);
      await fetchEvents(true);
    } catch (err) { toast(`삭제하지 못했습니다. ${err.message}`, { iconName: 'warn' }); }
  }

  async function toggleDone(e) {
    try { await updateSchedule(e.id, { done: !e.done }); await fetchEvents(true); }
    catch (err) { toast(`바꾸지 못했습니다. ${err.message}`, { iconName: 'warn' }); }
  }

  // v5 시안: 일정 항목 관리
  async function catAction(fn, okMsg) {
    try { await fn(); if (okMsg) toast(okMsg); await fetchEvents(true); }
    catch (err) { toast(err.message, { iconName: 'warn' }); }
  }
  function addCat() {
    const name = newCat.trim();
    if (!name) return;
    if (cats.some((c) => c.name === name)) { toast(`'${name}'은(는) 이미 있습니다.`, { iconName: 'warn' }); return; }
    const color = PALETTE[cats.length % PALETTE.length];
    newCat = '';
    catAction(() => createCategory({ name, color }), `'${name}'을(를) 추가했습니다.`);
  }
  async function removeCat(c) {
    const n = Number(c.event_count) || 0;
    const ok = await confirmModal({ iconName: 'warn', tone: 'bad', title: `'${c.name}' 항목을 지울까요?`, lines: [n ? `이 항목의 일정 ${n}개도 함께 지워집니다.` : '이 항목에 연결된 일정은 없습니다.'], okText: '삭제', okClass: 'redf' });
    if (!ok) return;
    if (form.cat === c.id) form.cat = '';
    catAction(() => deleteCategory(c.id), n ? `'${c.name}'과(와) 일정 ${n}개를 지웠습니다.` : `'${c.name}'을(를) 지웠습니다.`);
  }
  function catPanel() {
    const input = h('input', { class: 'cl-cpt', placeholder: '일정 항목 이름', maxlength: '10', value: newCat, 'aria-label': '새 일정 항목 이름' });
    input.addEventListener('input', () => { newCat = input.value; });
    input.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') { ev.preventDefault(); addCat(); } });
    return h('div', { class: 'cl-catp', onclick: (ev) => ev.stopPropagation() },
      h('b', { class: 'cl-catt', text: '일정 항목 관리' }),
      h('ul', null, ...cats.map((c) => {
        const name = h('input', { class: 'cl-cpt', value: c.name, maxlength: '10', 'aria-label': '이름 고치기' });
        name.addEventListener('change', () => {
          const v = name.value.trim();
          if (!v || v === c.name) { name.value = c.name; return; }
          catAction(() => updateCategory(c.id, { name: v }));
        });
        return h('li', { style: `--k:${c.color}` },
          h('div', { class: 'cl-cr' },
            h('button', { type: 'button', class: `cl-dot${colorFor === c.id ? ' on' : ''}`, 'aria-label': '색 바꾸기', onclick: () => { colorFor = colorFor === c.id ? null : c.id; draw(); } }),
            name, h('small', { class: 'mut', text: `${c.event_count || 0}개` }),
            h('button', { type: 'button', class: 'cl-del', 'aria-label': `${c.name} 항목 삭제`, onclick: () => removeCat(c) }, icon('x', 14))),
          colorFor === c.id ? h('div', { class: 'cl-pal' }, ...PALETTE.map((col) => h('button', { type: 'button', class: col === c.color ? 'on' : '', style: `--k:${col}`, 'aria-label': col,
            onclick: () => { colorFor = null; catAction(() => updateCategory(c.id, { color: col })); } }))) : null);
      })),
      h('div', { class: 'cl-cr add' }, input, h('button', { type: 'button', class: 'btn sm pri', onclick: addCat }, icon('plus', 13), '추가')));
  }

  function pick(key) {
    sel = key; form.start = key; form.end = key;
    const d = new Date(`${key}T00:00:00`);
    if (d.getMonth() !== view.getMonth() || d.getFullYear() !== view.getFullYear()) { view = new Date(d.getFullYear(), d.getMonth(), 1); fetchEvents(); }
    draw();
  }

  function formEl() {
    // 11.18 시안: 제안 선택도 떠 있는 목록(SelectBox)
    const pidSel = selectBox([['', '제안 선택'], ...store.proposals.map((p) => [p.id, p.title])], { value: form.pid, label: '연결할 제안', cls: 'cl-in', onChange: (v) => { form.pid = v; } });
    const catSel = selectBox([['', '미지정'], ...cats.map((c) => [c.id, c.name])], { value: form.cat, label: '일정 항목', cls: 'cl-in', onChange: (v) => { form.cat = v; } });
    const title = h('input', { class: 'cl-in', placeholder: '일정 이름', maxlength: '40', value: form.title, 'aria-label': '일정 이름' });
    const addBtn = h('button', { type: 'submit', class: `btn pri full${form.title.trim() ? '' : ' off'}`, disabled: !form.title.trim() || form.busy }, '추가');
    title.addEventListener('input', () => { form.title = title.value; addBtn.disabled = !form.title.trim(); addBtn.className = `btn pri full${form.title.trim() ? '' : ' off'}`; });
    const s = h('input', { type: 'date', class: 'cl-in', value: form.start, 'aria-label': '시작일' });
    const e = h('input', { type: 'date', class: 'cl-in', value: form.end, min: form.start, 'aria-label': '종료일' });
    s.addEventListener('change', () => { if (!s.value) return; form.start = s.value; if (form.end < form.start) form.end = form.start; draw(); });
    e.addEventListener('change', () => { if (!e.value) return; form.end = e.value < form.start ? form.start : e.value; draw(); });
    const all = h('input', { type: 'checkbox' });
    all.checked = form.allDay;
    all.addEventListener('change', () => { form.allDay = all.checked; draw(); });
    let times = null;
    if (!form.allDay) {
      const t1 = h('input', { type: 'time', class: 'cl-in', step: '1800', value: form.t1, 'aria-label': '시작 시간' });
      const t2 = h('input', { type: 'time', class: 'cl-in', step: '1800', value: form.t2, min: form.start === form.end ? form.t1 : null, 'aria-label': '종료 시간' });
      t1.title = '시간 (예: 10:07)';
      t1.addEventListener('change', () => { if (!t1.value) return; form.t1 = t1.value; if (form.start === form.end && form.t2 <= form.t1) form.t2 = plusHour(form.t1); draw(); });
      t2.addEventListener('change', () => { if (t2.value) form.t2 = t2.value; });
      times = h('div', { class: 'cl-times' }, t1, h('span', { text: '~' }), t2);
    }
    const f = h('form', { class: 'cl-form' }, h('div', { class: 'cl-two' }, pidSel, catSel), title,
      h('div', { class: 'cl-when' },
        h('div', { class: 'cl-range' }, s, h('span', { text: '~' }), e),
        h('label', { class: 'cl-sw' }, all, h('span', { class: 'tg' }), '하루 종일'),
        times),
      addBtn);
    f.addEventListener('submit', (ev) => { ev.preventDefault(); addEvent(); });
    return f;
  }

  function draw() {
    if (!alive) return;
    const [, , start] = range();
    const cells = [];
    for (let i = 0; i < 42; i++) {
      const d = new Date(start); d.setDate(start.getDate() + i);
      const k = ymd(d);
      const items = itemsOn(k);
      const col = i % 7;
      const shown = items.slice(0, 3);
      cells.push(h('div', { class: `cl-c${d.getMonth() !== view.getMonth() ? ' out' : ''}${k === sel ? ' sel' : ''}`, role: 'gridcell', tabindex: '0',
        'aria-label': `${d.getMonth() + 1}월 ${d.getDate()}일${items.length ? ` · ${items.length}건` : ''}`,
        onclick: () => pick(k), onkeydown: (e) => { if (e.key === 'Enter') pick(k); } },
      h('span', { class: `cl-n${k === todayKey ? ' today' : ''}`, text: String(d.getDate()) }),
      h('div', { class: 'cl-evs' }, ...shown.map((it) => {
        const cont = it.kind === 'ev' && it.e.start_date < k && col !== 0; // 여러 날 일정의 이어지는 칸은 제목 생략
        const more = it.kind === 'ev' && it.e.end_date > k && col !== 6;
        return h('span', { class: `cl-ev ${it.kind}${cont ? ' l' : ''}${more ? ' r' : ''}`, title: it.title, text: cont ? ' ' : it.title });
      }), items.length > shown.length ? h('span', { class: 'cl-more', text: `+${items.length - shown.length}개` }) : null)));
    }
    const box = h('section', { class: 'cl-box' },
      h('div', { class: 'cl-hd' },
        h('button', { type: 'button', class: 'cl-nav', 'aria-label': '이전 달', onclick: () => { view = new Date(view.getFullYear(), view.getMonth() - 1, 1); draw(); fetchEvents(); } }, icon('left', 18)),
        h('b', { text: `${view.getFullYear()}년 ${view.getMonth() + 1}월` }),
        h('button', { type: 'button', class: 'cl-nav', 'aria-label': '다음 달', onclick: () => { view = new Date(view.getFullYear(), view.getMonth() + 1, 1); draw(); fetchEvents(); } }, icon('right', 18)),
        h('button', { type: 'button', class: 'btn sm cl-today', onclick: () => pick(todayKey) }, '오늘'),
        h('div', { class: 'cl-lg' }, h('span', { class: 'pres' }, h('i'), '발표'),
          ...(cats.length ? cats.map((c) => h('span', { class: 'ev', style: `--k:${c.color}` }, h('i'), c.name)) : [h('span', { class: 'ev' }, h('i'), '일정')]),
          h('div', { class: 'cl-lgw' },
            h('button', { type: 'button', class: `cl-lgb${catOpen ? ' on' : ''}`, 'aria-label': '일정 항목 관리', 'aria-expanded': String(catOpen), onclick: (ev) => { ev.stopPropagation(); catOpen = !catOpen; colorFor = null; draw(); } }, icon('plus', 13, 2.4)),
            catOpen ? catPanel() : null))),
      h('div', { class: 'cl-wd' }, ...W.map((w, i) => h('span', { class: i === 0 ? 'sun' : '', text: w }))),
      h('div', { class: 'cl-grid', role: 'grid' }, ...cells));

    const sd = new Date(`${sel}T00:00:00`);
    const dayItems = itemsOn(sel);
    const dayCard = h('section', { class: 'cl-card' },
      h('div', { class: 'cl-dh' }, h('b', { text: `${sd.getMonth() + 1}월 ${sd.getDate()}일 (${W[sd.getDay()]})` }), sel === todayKey ? h('span', { class: 'bdg pri', text: '오늘' }) : null),
      loadError ? h('p', { class: 'cl-none mut', text: `개인 일정을 불러오지 못했습니다. ${loadError.message}` }) : null,
      dayItems.length ? h('ul', { class: 'cl-list' }, ...dayItems.map((it) => {
        if (it.kind === 'pres') {
          return h('li', { class: 'pres', onclick: () => navigate(`#/p/${enc(it.p.id)}`) }, h('i'),
            h('div', null, h('b', { text: it.title }), h('small', { text: dday(it.p.d_day) || fmtDate(it.p.presentation_date) })));
        }
        const chk = h('input', { type: 'checkbox', class: 'cl-done', 'aria-label': `${it.title} 완료`, onclick: (ev) => ev.stopPropagation(), onchange: () => toggleDone(it.e) });
        chk.checked = !!it.e.done;
        return h('li', { class: `ev${it.e.project_id ? ' lk' : ''}${it.e.done ? ' done' : ''}`, style: it.e.color ? `--k:${it.e.color}` : null, onclick: it.e.project_id ? () => navigate(`#/p/${enc(it.e.project_id)}`) : null }, chk,
          h('div', null, h('b', { text: it.title }), h('small', { text: [it.e.category_name, eventWhen(it.e), it.e.project_title].filter(Boolean).join(' · ') }),
            it.e.memo ? h('small', { class: 'cl-memo', text: it.e.memo }) : null),
          h('button', { type: 'button', class: 'cl-del', title: '삭제', 'aria-label': `${it.title} 일정 삭제`, onclick: (ev) => { ev.stopPropagation(); removeEvent(it.e); } }, icon('x', 15)));
      })) : h('p', { class: 'cl-none mut', text: '일정이 없습니다.' }),
      formEl());
    const ups = store.proposals.filter((p) => p.presentation_date && Number(p.d_day) >= 0).sort((a, b) => Number(a.d_day) - Number(b.d_day));
    const upCard = h('section', { class: 'cl-card' }, h('div', { class: 'cl-dh' }, h('b', { text: '다가오는 발표' })),
      ups.length ? h('ul', { class: 'cl-up' }, ...ups.map((p) => h('li', { onclick: () => pick(String(p.presentation_date).slice(0, 10)) },
        h('span', { class: `bdg${ddayHot(p.d_day) ? ' bad' : ''}`, text: dday(p.d_day) || '' }), h('b', { text: p.title }), h('small', { text: fmtDate(p.presentation_date) }))))
        : h('p', { class: 'cl-none mut', text: '다가오는 발표가 없습니다.' }));
    const focusedTitle = document.activeElement?.matches?.('.cl-form input[maxlength]');
    main.replaceChildren(h('div', { class: 'cl' }, box, h('aside', { class: 'cl-side' }, dayCard, upCard)));
    if (focusedTitle) main.querySelector('.cl-form input[maxlength]')?.focus();
  }
  draw();
  fetchEvents();
  const unsub = subscribe(() => { if (!document.activeElement?.closest?.('.cl-form, .cl-catp')) draw(); });
  const closeCat = () => { if (catOpen) { catOpen = false; colorFor = null; draw(); } };
  document.addEventListener('click', closeCat);
  if (!store.loaded) loadProposals();
  return () => { alive = false; unsub(); document.removeEventListener('click', closeCat); };
}
