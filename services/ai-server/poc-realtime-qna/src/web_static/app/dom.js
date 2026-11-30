// DOM 헬퍼: 사용자·서버 데이터는 항상 텍스트 노드로만 넣는다(innerHTML 금지).
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [key, value] of Object.entries(attrs)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === 'class') el.className = value;
      else if (key === 'style' && typeof value === 'object') Object.assign(el.style, value);
      else if (key === 'style') el.style.cssText = value;
      else if (key === 'dataset') Object.assign(el.dataset, value);
      else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2).toLowerCase(), value);
      else if (key === 'text') el.textContent = String(value);
      else if (value === true) el.setAttribute(key, '');
      else el.setAttribute(key, String(value));
    }
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false || child === '') continue;
    el.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

export function clear(el) { el.replaceChildren(); return el; }

export const $ = (sel, root = document) => root.querySelector(sel);

// "2026-11-27" → "26.11.27" (11.18 시안 날짜 표기)
export function fmtDate(value) {
  if (!value) return '';
  const d = parseDate(value);
  if (!d) return String(value);
  return `${String(d.getFullYear()).slice(2)}.${pad(d.getMonth() + 1)}.${pad(d.getDate())}`;
}
// → "11.03"
export function fmtMD(value) {
  const d = parseDate(value);
  return d ? `${pad(d.getMonth() + 1)}.${pad(d.getDate())}` : '';
}
// → "11.05 14:20"
export function fmtMDHM(value) {
  const d = parseDate(value);
  return d ? `${fmtMD(d)} ${pad(d.getHours())}:${pad(d.getMinutes())}` : '';
}
export function parseDate(value) {
  if (!value) return null;
  if (value instanceof Date) return value;
  const s = String(value);
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  const d = m ? new Date(+m[1], +m[2] - 1, +m[3]) : new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
}
export const pad = (n) => String(n).padStart(2, '0');
// 초 → "mm:ss" (60분 이상도 분으로 누적)
export function mmss(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  return `${pad(Math.floor(s / 60))}:${pad(s % 60)}`;
}
// 초 → "31분 12초"
export function korDuration(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  const m = Math.floor(s / 60), r = s % 60;
  return m ? `${m}분 ${r}초` : `${r}초`;
}
// 초 → "0:24"
export function shortDur(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  return `${Math.floor(s / 60)}:${pad(s % 60)}`;
}
export function dday(n) {
  if (n === null || n === undefined || n === '') return null;
  const v = Number(n);
  if (!Number.isFinite(v)) return null;
  if (v === 0) return 'D-DAY';
  return v > 0 ? `D-${v}` : `D+${-v}`;
}
export const ddayHot = (n) => n !== null && n !== undefined && Number(n) >= 0 && Number(n) <= 7;
// 점수는 1~10 정수(10이 최고). 소수는 어디에도 표시하지 않는다.
export const SCALE = 10;
export const LOW_SCORE = 6; // 이 값 미만이면 '낮은 점수'로 강조(옛 5점 척도의 3.0)
export const fmtScore = (v) => (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) ? '—' : String(Math.round(Number(v)));
export const fmt1 = fmtScore; // 옛 이름(호환)
// 부호 있는 정수 변화량: ▲ 1 / ▼ 2, 0이면 null
// RFP 환산 점수(100점 만점, 소수 첫째 자리): 72.3 / 85 / '—'
export const NEGOTIATION = 85; // 협상적격 기준(기술능력 평가점수가 배점의 85% 이상)
export const fmtRfp = (v) => (v === null || v === undefined || v === '' || !Number.isFinite(Number(v)) ? '—' : String(Math.round(Number(v) * 10) / 10));
// 부호 있는 소수 첫째 자리 변화: +1.2 / -0.3 / ±0
export const signed1 = (v) => { const n = Math.round(Number(v) * 10) / 10; return n === 0 ? '±0' : `${n > 0 ? '+' : ''}${n}`; };
export function deltaText(d) {
  if (d === null || d === undefined || Number.isNaN(Number(d))) return null;
  const n = Math.round(Number(d));
  return n === 0 ? null : `${n > 0 ? '▲' : '▼'} ${Math.abs(n)}`;
}
export function fileSize(bytes) {
  const b = Number(bytes) || 0;
  if (b >= 1024 * 1024) return `${(b / 1024 / 1024).toFixed(b >= 100 * 1024 * 1024 ? 0 : 1)}MB`;
  if (b >= 1024) return `${Math.round(b / 1024)}KB`;
  return `${b}B`;
}
export const ext = (name) => (String(name || '').split('.').pop() || '').toUpperCase();

export const INDICATORS = [
  // v5 시안: 칩에도 지표 이름 전체("정확성 3"), '대응태도'는 붙여 쓴다
  ['accuracy', '정확성', '정확성'],
  ['logic', '논리성', '논리성'],
  ['persuasion', '설득력', '설득력'],
  ['attitude', '대응태도', '대응태도'],
];
export const IND_NAME = Object.fromEntries(INDICATORS.map(([k, n]) => [k, n]));
export const IND_SHORT = Object.fromEntries(INDICATORS.map(([k, , s]) => [k, s]));
export const FILE_KINDS = [
  ['RFP', 'rfp', 'RFP', true],
  ['PROPOSAL', 'proposal', '제안서', true],
  ['EXPECTED_QA', 'expected_qa', '예상 Q&A', true],
  ['PRESENTATION', 'presentation', '발표자료', false],
];
export const KIND_LABEL = Object.fromEntries(FILE_KINDS.map(([k, , l]) => [k, l]));

// 위원 이름 → 아바타 글자 / 짧은 이름("보안 위원" → "보안")
export const judgeInitial = (name) => (String(name || '?').trim()[0] || '?');
export const judgeShort = (name) => String(name || '').replace(/\s*위원$/, '') || String(name || '');

// "p.41" → "41쪽"
export function locatorLabel(loc) {
  const raw = String(loc || '').trim().replace(/:part:\d+$/, '');  // 서버 내부 형식(page:12, paragraph:5 …)도 사람이 읽는 표기로
  const m = /^p\.?\s*(\d+)(?:\s*-\s*(\d+))?$/i.exec(raw);
  if (m) return m[2] ? `${m[1]}~${m[2]}쪽` : `${m[1]}쪽`;
  let r;
  if ((r = /^page:(\d+)$/.exec(raw))) return `${r[1]}쪽`;
  if ((r = /^slide:(\d+)$/.exec(raw))) return `슬라이드 ${r[1]}`;
  if ((r = /^sheet:(\d+)$/.exec(raw))) return `시트 ${r[1]}`;
  if ((r = /^section:(\d+):paragraph:(\d+)$/.exec(raw))) return `구역 ${r[1]} · 문단 ${r[2]}`;
  if ((r = /^paragraph:(\d+)$/.exec(raw))) return `문단 ${r[1]}`;
  return raw;
}

// 지표 중 최저값이면서 6 미만(10점 척도)이면 강조. 동점이면 정확성→논리성→설득력→대응태도 순서의 첫 지표 하나만.
export function lowKeys(values, threshold = LOW_SCORE) {
  const k = lowestKey(values);
  return k !== null && Math.round(Number(values[k])) < threshold ? new Set([k]) : new Set();
}
export function lowestKey(values) {
  let best = null;
  for (const [k] of INDICATORS) {
    const v = values?.[k];
    if (v === null || v === undefined || Number.isNaN(Number(v))) continue;
    if (best === null || Math.round(Number(v)) < Math.round(Number(values[best]))) best = k;
  }
  return best;
}

export function debounce(fn, ms) {
  let t = 0;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}
