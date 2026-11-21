// 11.18 시안 DatePicker: "날짜 선택" 버튼 + 달력 팝업(이전/다음 달 · 오늘 · 지우기). 브라우저 기본 date 입력 대신 쓴다.
// 값은 숨은 input(YYYY-MM-DD)에 두어 기존 폼 코드(date.input.value)가 그대로 동작한다.
import { h } from '../dom.js';
import { icon } from './icons.js';

const WEEK = ['일', '월', '화', '수', '목', '금', '토'];
const pad = (n) => String(n).padStart(2, '0');
const ymd = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const show = (v) => (v ? `${v.slice(2).replaceAll('-', '.')} (${WEEK[new Date(`${v}T00:00:00`).getDay()]})` : '');

export function datePicker(value, { id, min = '', label = '발표일' } = {}) {
  const input = h('input', { type: 'hidden', id, value: value || '' });
  const text = h('span');
  const btn = h('button', { type: 'button', class: 'fld dp-btn', 'aria-haspopup': 'dialog', 'aria-expanded': 'false', 'aria-label': `${label} 선택` }, text, h('span', { class: 'r' }, icon('cal', 15)));
  const el = h('div', { class: 'dp' }, btn, input);
  let pop = null;
  let view = null;
  const sync = () => { text.textContent = input.value ? show(input.value) : '날짜 선택'; text.className = input.value ? '' : 'ph'; };

  function close() {
    if (!pop) return;
    pop.remove(); pop = null;
    btn.classList.remove('on');
    btn.setAttribute('aria-expanded', 'false');
    document.removeEventListener('click', outside, true);
    document.removeEventListener('keydown', onKey, true);
    window.removeEventListener('resize', close);
  }
  const outside = (e) => { if (!el.contains(e.target) && !pop?.contains(e.target)) close(); };
  const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); btn.focus(); } };
  function set(v) { input.value = v; input.dispatchEvent(new Event('change', { bubbles: true })); sync(); close(); btn.focus(); }

  function draw() {
    const today = ymd(new Date());
    const first = new Date(view.getFullYear(), view.getMonth(), 1);
    const weeks = Math.ceil((first.getDay() + new Date(view.getFullYear(), view.getMonth() + 1, 0).getDate()) / 7);
    const cells = Array.from({ length: weeks * 7 }, (_, i) => {
      const d = new Date(view.getFullYear(), view.getMonth(), 1 - first.getDay() + i);
      const k = ymd(d);
      const past = min && k < min;
      return h('button', { type: 'button', class: `dp-c${d.getMonth() !== view.getMonth() ? ' out' : ''}${k === today ? ' today' : ''}${k === input.value ? ' sel' : ''}${past ? ' past' : ''}`,
        disabled: past || null, 'aria-label': k, 'aria-pressed': String(k === input.value), onclick: () => set(k) }, h('span', { text: String(d.getDate()) }));
    });
    const nav = (n, name, rot) => h('button', { type: 'button', class: 'dp-nav', 'aria-label': name, onclick: () => { view = new Date(view.getFullYear(), view.getMonth() + n, 1); draw(); } }, icon('right', 14, 2), rot);
    const prev = nav(-1, '이전 달'); prev.firstChild.style.transform = 'rotate(180deg)';
    pop.replaceChildren(
      h('div', { class: 'dp-hd' }, prev, h('b', { text: `${view.getFullYear()}년 ${view.getMonth() + 1}월` }), nav(1, '다음 달')),
      h('div', { class: 'dp-wd' }, ...WEEK.map((w, i) => h('span', { class: i ? '' : 'sun', text: w }))),
      h('div', { class: 'dp-grid' }, ...cells),
      h('div', { class: 'dp-ft' }, h('button', { type: 'button', onclick: () => set('') }, '지우기'),
        h('button', { type: 'button', class: 'pri', onclick: () => { view = new Date(); view.setDate(1); if (!min || today >= min) set(today); else draw(); } }, '오늘')));
  }

  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    if (pop) { close(); return; }
    const base = input.value ? new Date(`${input.value}T00:00:00`) : new Date();
    view = new Date(base.getFullYear(), base.getMonth(), 1);
    const r = btn.getBoundingClientRect();
    const up = window.innerHeight - r.bottom < 360 && r.top > window.innerHeight - r.bottom;
    pop = h('div', { class: 'dp-pop', role: 'dialog', 'aria-label': `${label} 달력`, style: `left:${Math.min(r.left, window.innerWidth - 312)}px;${up ? `bottom:${window.innerHeight - r.top + 4}px` : `top:${r.bottom + 4}px`}` });
    pop.addEventListener('click', (ev) => ev.stopPropagation());
    document.body.append(pop);
    draw();
    btn.classList.add('on');
    btn.setAttribute('aria-expanded', 'true');
    (pop.querySelector('.dp-c.sel') || pop.querySelector('.dp-c.today') || pop.querySelector('.dp-c:not(:disabled)'))?.focus();
    document.addEventListener('click', outside, true);
    document.addEventListener('keydown', onKey, true);
    window.addEventListener('resize', close);
  });
  sync();
  return { input, el, close };
}
