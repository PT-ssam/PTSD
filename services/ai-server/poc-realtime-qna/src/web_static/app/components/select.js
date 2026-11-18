// 11.18 시안 SelectBox: 기본 <select> 대신 버튼 + 떠 있는 목록(정렬 · 심사위원 세부 분야 · 직책 · 일정의 제안 선택).
// options: [[value, label], …]. 바꾸면 onChange(value). 반환 요소에 .value(읽기/쓰기)를 둔다.
// 목록은 body에 붙여(fixed) 모달 스크롤 영역에 잘리지 않게 하고, 밖을 누르거나 스크롤·Esc면 닫는다.
import { h } from '../dom.js';
import { icon } from './icons.js';

let openList = null;
function closeOpen() { if (openList) openList(); }

export function selectBox(options, { value = '', onChange, label = '', cls = '' } = {}) {
  let current = value;
  const text = h('span');
  const btn = h('button', { type: 'button', class: `sb-btn ${cls}`.trim(), 'aria-haspopup': 'listbox', 'aria-expanded': 'false', 'aria-label': label || null }, text, icon('down', 15));
  const wrap = h('div', { class: 'sb' }, btn);
  const labelOf = (v) => (options.find(([k]) => String(k) === String(v)) || options[0] || ['', ''])[1];
  const sync = () => { text.textContent = labelOf(current); };

  function close() {
    if (openList !== close) return;
    openList = null;
    list?.remove();
    list = null;
    btn.classList.remove('on');
    btn.setAttribute('aria-expanded', 'false');
    document.removeEventListener('click', outside, true);
    window.removeEventListener('resize', close);
    window.removeEventListener('scroll', onScroll, true);
    document.removeEventListener('keydown', onKey, true);
  }
  let list = null;
  const outside = (e) => { if (!wrap.contains(e.target) && !list?.contains(e.target)) close(); };
  const onScroll = (e) => { if (!list?.contains(e.target)) close(); };
  const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); close(); btn.focus(); } };
  function pick(v) {
    close();
    if (String(v) === String(current)) return;
    current = v;
    sync();
    if (onChange) onChange(v);
  }
  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    if (openList === close) { close(); return; }
    closeOpen();
    const r = btn.getBoundingClientRect();
    const below = window.innerHeight - r.bottom - 12, above = r.top - 12;
    const maxH = Math.min(260, Math.max(below, above));
    const up = below < 200 && above > below;
    list = h('ul', { class: 'sb-list', role: 'listbox', style: `left:${r.left}px;min-width:${r.width}px;max-height:${maxH}px;${up ? `bottom:${window.innerHeight - r.top + 4}px` : `top:${r.bottom + 4}px`}` },
      ...options.map(([k, l]) => h('li', { role: 'option', tabindex: '-1', class: String(k) === String(current) ? 'on' : '', 'aria-selected': String(String(k) === String(current)),
        onclick: (ev) => { ev.stopPropagation(); pick(k); }, onkeydown: (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); pick(k); } } }, l)));
    document.body.append(list);
    openList = close;
    btn.classList.add('on');
    btn.setAttribute('aria-expanded', 'true');
    (list.querySelector('.on') || list.firstChild)?.focus();
    document.addEventListener('click', outside, true);
    window.addEventListener('resize', close);
    window.addEventListener('scroll', onScroll, true);
    document.addEventListener('keydown', onKey, true);
  });
  Object.defineProperty(wrap, 'value', { get: () => current, set: (v) => { current = v; sync(); } });
  wrap.close = close;
  sync();
  return wrap;
}
