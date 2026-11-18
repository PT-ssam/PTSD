// 모드 화면 공용 도우미(개념 퀴즈 화면이 씀) + 예전 모드 안내 주소 처리
import { h } from '../dom.js';
import { enc } from '../api.js';

export function modeHeader(d, sub, right = []) {
  return h('div', { class: 'mh' },
    h('div', { style: 'min-width:0' }, h('h1', null, h('span', { class: 'ttl', text: d?.title || '' })), h('p', { text: sub })),
    h('div', { class: 'mhr' }, h('a', { class: 'btn', href: `#/p/${enc(d?.id || '')}` }, '제안 화면으로'), ...right));
}

export function loadingBox(text) {
  return h('div', { class: 'emp' }, h('i', { class: 'spin' }), h('p', { text }));
}

export function errorBox(title, ex, retry) {
  return h('div', { class: 'errbox' }, h('h2', { text: title }), h('p', { text: ex?.message || String(ex || '') }),
    h('div', { style: 'display:flex;gap:8px' }, h('a', { class: 'btn', href: '#/' }, '메인으로'),
      retry ? h('button', { type: 'button', class: 'btn pri', onclick: retry }, '다시 시도') : null));
}

// 11.16 시안: 모드(연습/실전)는 '제안 시작' 모달에서 고른다 — 예전 모드 안내 주소는 그 모달을 연다.
export function renderModeSelect(main, id) {
  location.replace(`#/p/${enc(id)}`);
  import('./judges.js').then((m) => m.openStartModal(id)).catch(() => {});
  return () => {};
}
