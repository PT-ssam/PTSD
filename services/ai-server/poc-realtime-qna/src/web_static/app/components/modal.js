// 모달(포커스 가두기·Esc 닫기·포커스 복원), 확인 모달, 토스트, 팝오버 메뉴.
import { h } from '../dom.js';
import { icon } from './icons.js';

const stack = [];
const FOCUSABLE = 'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])';

function root() { return document.getElementById('app') || document.body; }

document.addEventListener('keydown', (e) => {
  const top = stack[stack.length - 1];
  if (!top) return;
  if (e.key === 'Escape') {
    if (top.dismissible) { e.preventDefault(); e.stopPropagation(); top.close(); }
    return;
  }
  if (e.key === 'Tab') {
    const items = [...top.el.querySelectorAll(FOCUSABLE)].filter((n) => n.offsetParent !== null || n === document.activeElement);
    if (!items.length) { e.preventDefault(); top.el.focus(); return; }
    const first = items[0], last = items[items.length - 1];
    if (e.shiftKey && (document.activeElement === first || !top.el.contains(document.activeElement))) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (document.activeElement === last || !top.el.contains(document.activeElement))) { e.preventDefault(); first.focus(); }
  }
}, true);

// content: (api) => Node | Node[] ; api = {close}
// top: 시안의 모달 세로 위치(px). 화면에 다 안 들어가면 가운데 정렬로 돌아간다.
export function openModal({ width = 440, label = '', content, onClose, dismissible = true, initialFocus, top = null }) {
  const prev = document.activeElement;
  const dim = h('div', { class: 'dim' });
  const el = h('div', { class: 'modal', role: 'dialog', 'aria-modal': 'true', 'aria-label': label || null, tabindex: '-1', style: `width:${width}px` });
  let closed = false;
  const entry = {
    el, dismissible,
    close(result) {
      if (closed) return;
      closed = true;
      const i = stack.indexOf(entry);
      if (i >= 0) stack.splice(i, 1);
      dim.remove(); el.remove();
      window.removeEventListener('resize', fit);
      if (prev && document.contains(prev) && typeof prev.focus === 'function') prev.focus();
      onClose && onClose(result);
    },
    get closed() { return closed; },
    setDismissible(v) { entry.dismissible = v; },
  };
  dim.addEventListener('click', () => { if (entry.dismissible) entry.close(); });
  const nodes = content(entry);
  for (const n of [].concat(nodes)) if (n) el.appendChild(n);
  stack.push(entry);
  root().append(dim, el);
  function fit() {
    const ok = top !== null && el.offsetHeight + top + 16 <= window.innerHeight;
    el.style.top = ok ? `${top}px` : '';
    el.style.transform = ok ? 'translateX(-50%)' : '';
  }
  fit();
  window.addEventListener('resize', fit);
  if (window.ResizeObserver) new ResizeObserver(fit).observe(el);
  entry.refit = fit;
  entry.setTop = (t) => { top = t; fit(); };
  requestAnimationFrame(() => {
    const target = (initialFocus && el.querySelector(initialFocus)) || el.querySelector('[data-autofocus]') || el.querySelector(FOCUSABLE) || el;
    target.focus();
  });
  return entry;
}

export const anyModalOpen = () => stack.length > 0;
export function closeAllModals() { while (stack.length) stack[stack.length - 1].close(); }

// 시안의 모달 헤더(보라 그라데이션)
export function modalHeader(title, sub, iconName, onClose) {
  return h('div', { class: 'mhd' },
    h('span', { class: 'tile' }, icon(iconName, 18)),
    h('div', null, h('b', { text: title }), sub ? h('small', { text: sub }) : null),
    onClose ? h('button', { class: 'x', type: 'button', 'aria-label': '닫기', onclick: onClose }, icon('x', 20)) : null);
}

// 확인 모달(.cm). lines: 문자열 배열(줄바꿈), kv: [[k,v]], note: 문자열 배열
// raw=true 이면 true(확인)/false(취소 버튼)/undefined(Esc·바깥 클릭)를 그대로 돌려준다.
export function confirmModal({ iconName = 'info', tone = '', title, lines = [], kv = null, note = null, cancelText = '취소', okText = '확인', okClass = 'pri', width = 440, dismissible = true, onOpen, raw = false, top = null }) {
  return new Promise((resolve) => {
    const m = openModal({
      width, label: title, dismissible, top,
      onClose: (r) => resolve(raw ? r : r === true),
      content: (api) => {
        const p = lines.length ? h('p', null, ...lines.flatMap((l, i) => (i ? [h('br'), l] : [l]))) : null;
        const kvEl = kv ? h('div', { class: 'kv' }, ...kv.map(([k, v]) => h('div', null, h('span', { text: k }), h('b', { text: v })))) : null;
        const noteEl = note ? h('p', { class: 'note2' }, ...note.flatMap((l, i) => (i ? [h('br'), l] : [l]))) : null;
        const buttons = [];
        if (cancelText) buttons.push(h('button', { type: 'button', class: 'btn grow', onclick: () => api.close(false) }, cancelText));
        buttons.push(h('button', { type: 'button', class: `btn ${okClass} grow`, 'data-ok': '', onclick: () => api.close(true) }, okText));
        return h('div', { class: 'cm' },
          h('div', { class: `cmi ${tone}` }, icon(iconName, 24, iconName === 'check' ? 2.4 : 1.8)),
          h('h2', { text: title }), p, kvEl, noteEl,
          h('div', { class: 'ma' }, ...buttons));
      },
    });
    onOpen && onOpen(m);
  });
}

// 토스트
export function toast(text, { iconName = 'info', ms = 3800 } = {}) {
  let box = document.querySelector('.toasts');
  if (!box) { box = h('div', { class: 'toasts' }); root().appendChild(box); }
  box.setAttribute('role', 'status');
  box.setAttribute('aria-live', 'polite');
  const t = h('div', { class: 'toast' }, icon(iconName, 16), h('span', { text }));
  box.appendChild(t);
  setTimeout(() => t.remove(), ms);
  return t;
}

// 팝오버 메뉴: anchor 버튼 기준으로 menu를 열고, 바깥 클릭·Esc로 닫는다.
let openPop = null;
export function popover(anchor, menu, container, { onClose } = {}) {
  closePopover();
  container.appendChild(menu);
  anchor.setAttribute('aria-expanded', 'true');
  const items = () => [...menu.querySelectorAll('button:not([disabled]),a[href]')];
  const onDoc = (e) => { if (!menu.contains(e.target) && !anchor.contains(e.target)) close(); };
  const onKey = (e) => {
    if (e.key === 'Escape') { e.preventDefault(); close(); anchor.focus(); }
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const list = items(); if (!list.length) return;
      const i = list.indexOf(document.activeElement);
      const n = e.key === 'ArrowDown' ? (i + 1) % list.length : (i - 1 + list.length) % list.length;
      list[n].focus();
    }
  };
  function close() {
    if (openPop !== state) return;
    openPop = null;
    menu.remove();
    anchor.setAttribute('aria-expanded', 'false');
    document.removeEventListener('mousedown', onDoc, true);
    document.removeEventListener('keydown', onKey, true);
    onClose && onClose();
  }
  const state = { close };
  openPop = state;
  setTimeout(() => {
    document.addEventListener('mousedown', onDoc, true);
    document.addEventListener('keydown', onKey, true);
  });
  requestAnimationFrame(() => { const f = items()[0]; if (f) f.focus(); });
  return state;
}
export function closePopover() { if (openPop) openPop.close(); }
