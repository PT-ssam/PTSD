// 홈(11.18 시안 + v5): 왼쪽 '내 제안' 표(검색 · 정렬 · 제안 · 발표일 · 기록 · 최근 점수(10점 만점 평균) · 주 버튼 · 수정/삭제) + 오른쪽 '다가오는 일정' · '최근 기록'
import { h, dday, ddayHot, fmtDate, fmtMD } from '../dom.js';
import { selectBox } from '../components/select.js';
import { icon } from '../components/icons.js';
import { toast } from '../components/modal.js';
import { svgEl } from '../components/icons.js';
import { store, subscribe, loadProposals } from '../state.js';
import { navigate, proposalTarget } from '../layout.js';
import { post, enc } from '../api.js';
import { activeRound } from '../state.js';
import { loadRecords, cached, counts, reportedOf, avg4, MODE } from '../records.js';
import { startAction } from './judges.js';
import { cachedUpcoming, loadUpcoming, eventWhen, dayCell } from '../schedule.js';

// 분석 남은 시간: 일부러 거친 추정(보통 5문항 분석 약 2.5분). 3 → 2 → 1분, 3분이 지나면 "곧 끝납니다".
// 시작 시각 = analysis_started_at · 이 화면에서 본 ANALYZING 전환 시각 · created_at 중 가장 늦은 것(재분석이면 다시 3분부터).
const ANALYSIS_ESTIMATE_MIN = 3;
const seenStatus = new Map();   // id → 직전 status
const flippedAt = new Map();    // id → 이 브라우저에서 ANALYZING으로 바뀐 것을 본 시각(ms)
subscribe(() => {
  for (const p of store.proposals) {
    const prev = seenStatus.get(p.id);
    if (p.status === 'ANALYZING' && prev && prev !== 'ANALYZING') flippedAt.set(p.id, Date.now());
    if (p.status !== 'ANALYZING') flippedAt.delete(p.id);
    seenStatus.set(p.id, p.status);
  }
});
function analysisStart(p) {
  const ts = [p.analysis_started_at, p.created_at].map((v) => (v ? Date.parse(v) : NaN)).filter(Number.isFinite);
  if (flippedAt.has(p.id)) ts.push(flippedAt.get(p.id));
  return ts.length ? Math.max(...ts) : Date.now();
}
function remainingText(p) {
  const elapsed = Math.max(0, (Date.now() - analysisStart(p)) / 1000);
  const left = ANALYSIS_ESTIMATE_MIN - Math.floor(elapsed / 60);
  return left >= 1 ? `약 ${left}분 남음` : '곧 끝납니다';
}
function fileKindsText(p) {
  const kinds = Array.isArray(p.files) ? p.files.map((f) => f.kind) : null;
  const n = (k) => (kinds ? kinds.filter((x) => x === k).length : 1);
  const hasPt = kinds ? kinds.includes('PRESENTATION') : !!p.has_presentation;
  const hasQa = kinds ? kinds.includes('EXPECTED_QA') : p.has_expected_qa !== false;
  return [`RFP ${n('RFP')}`, `제안서 ${n('PROPOSAL')}`, hasQa ? `예상 Q&A ${n('EXPECTED_QA')}` : '예상 Q&A 자동 생성', ...(hasPt ? [`발표자료 ${n('PRESENTATION')}`] : [])].join(' · ');
}

// 정렬(11.18 시안: 떠 있는 목록 선택 상자)
const SORTS = [
  ['recent', '최근 연습순'],
  ['date', '발표일 가까운 순'],
  ['created', '등록순'],
];
let sortKey = 'recent';
let query = ''; // 제안 검색어(이 화면 안에서만 기억)
try { sortKey = sessionStorage.getItem('ptssam_sort') || 'recent'; } catch { /* 무시 */ }
if (!SORTS.some(([k]) => k === sortKey)) sortKey = 'recent';

function sorted(list) {
  const arr = [...list];
  const nullLast = (a, b, f) => {
    const x = f(a), y = f(b);
    if (x === null && y === null) return 0;
    if (x === null) return 1;
    if (y === null) return -1;
    return x < y ? -1 : x > y ? 1 : 0;
  };
  const byCreated = (a, b) => String(a.created_at || '').localeCompare(String(b.created_at || ''));
  if (sortKey === 'recent') arr.sort((a, b) => {
    const x = a.last_practiced_at, y = b.last_practiced_at;
    if (x && y) return String(y).localeCompare(String(x));
    if (x) return -1;
    if (y) return 1;
    return byCreated(a, b);
  });
  if (sortKey === 'date') arr.sort((a, b) => nullLast(a, b, (p) => (p.d_day === null || p.d_day === undefined || p.d_day < 0 ? null : Number(p.d_day))) || byCreated(a, b));
  if (sortKey === 'score') arr.sort((a, b) => nullLast(a, b, (p) => (p.latest?.lowest?.value ?? null)) || byCreated(a, b));
  if (sortKey === 'created') arr.sort(byCreated);
  return arr;
}

// RFP 대비 점검: 불일치·누락이 있으면 메타 줄 끝에 작은 배지(레이아웃은 그대로)
function alignBadge(p) {
  const a = p.alignment_summary;
  const c = Number(a?.contradicted) || 0, m = Number(a?.missing) || 0;
  if (!a || c + m === 0) return null;
  return h('span', { class: 'bdg bad', style: 'margin-left:6px;font-size:10px;padding:1px 6px;vertical-align:1px', title: 'RFP 대비 제안서 점검 결과', text: [c ? `불일치 ${c}` : null, m ? `누락 ${m}` : null].filter(Boolean).join(' · ') });
}


// 최근 점수 추이(작은 선)
function spark(vals, color = 'var(--pri)') {
  const pts = vals.filter((v) => v !== null && v !== undefined);
  const svg = svgEl('svg', { class: 'hm-spl', width: 62, height: 22, viewBox: '0 0 62 22', 'aria-hidden': 'true' });
  if (!pts.length) return svg;
  const x = (i) => (pts.length === 1 ? 31 : (i * 62) / (pts.length - 1));
  const lo = Math.min(...pts) - 0.5, hi = Math.max(...pts) + 0.5; // 10점 만점 평균 범위에 맞춰 그린다
  const y = (v) => 20 - ((v - lo) / (hi - lo || 1)) * 18;
  const line = pts.length === 1 ? `0,${y(pts[0])} 62,${y(pts[0])}` : pts.map((v, i) => `${x(i).toFixed(1)},${y(v).toFixed(1)}`).join(' ');
  svg.append(svgEl('polyline', { points: line, fill: 'none', stroke: color, 'stroke-width': 1.6 }));
  return svg;
}

function iconFor(p, rounds, resume) {
  if (p.status === 'ANALYZING') return ['clock', ''];
  if (resume) return ['pause', 'has'];
  if (rounds && rounds.length) return ['chart', 'has'];
  return ['file', ''];
}

function actionCell(p, rounds) {
  const rep = store.reporting[p.id];
  const resume = p.status === 'READY' ? activeRound(p.id) : null;
  if (p.status === 'ANALYZING') {
    const pct = Math.max(2, Math.min(100, Number(p.progress) || 0));
    return h('span', { class: 'btn sm ldb', style: `--pg:${pct}%`, title: `${fileKindsText(p)} · ${remainingText(p)}` }, h('i', { class: 'spin' }), h('span', { text: `분석 중 ${Math.round(pct)}%` }));
  }
  if (p.status === 'FAILED') {
    return h('button', { type: 'button', class: 'btn sm hm-wide', title: p.error || '자료 분석에 실패했습니다.', onclick: async (e) => {
      e.stopPropagation(); e.currentTarget.disabled = true;
      try { await post(`/api/proposals/${enc(p.id)}/reanalyze`, {}); toast('다시 분석을 시작했습니다.'); loadProposals(); }
      catch (ex) { toast(ex.message, { iconName: 'warn' }); e.currentTarget.disabled = false; }
    } }, icon('refresh', 14), '다시 분석');
  }
  if (rep) return h('button', { type: 'button', class: 'btn sm ldb', style: `--pg:${Math.round(rep.progress || 0)}%`, onclick: (e) => { e.stopPropagation(); navigate(proposalTarget(p)); } }, h('span', { text: `결과 분석 중 ${Math.round(rep.progress || 0)}%` }));
  if (resume) return h('button', { type: 'button', class: 'btn sm pri hm-wide', onclick: (e) => { e.stopPropagation(); navigate(`#/p/${enc(p.id)}/round/${enc(resume.round_id)}`); } }, icon('play', 13), '이어서 하기');
  return startAction(p, { cls: 'btn sm pri hm-wide' });
}

function row(p) {
  const rec = cached(p.id);
  const rounds = rec?.rounds || null;
  const ddText = dday(p.d_day);
  const resume = p.status === 'READY' ? activeRound(p.id) : null;
  const [ic, icCls] = iconFor(p, rounds, resume);
  const c = rounds ? counts(rounds) : null;
  // 최근 점수 = 4개 지표 평균(10점 만점, v5 시안). 실전 기록이 있으면 실전, 없으면 연습 기준(최근 6회 추이)
  const done = reportedOf(rounds);
  const base = done.some((r) => r.kind === 'real') ? 'real' : 'practice';
  const trend = done.filter((r) => r.kind === base && avg4(r.indicators) !== null).slice(-6).map((r) => avg4(r.indicators));
  const edit = h('button', { type: 'button', class: 'hm-ib', title: '수정', 'aria-label': `${p.title} 수정`, onclick: async (e) => { e.stopPropagation(); const m = await import('./proposal-form.js'); m.openProposalForm({ id: p.id }); } }, icon('edit', 15));
  const delBtn = h('button', { type: 'button', class: 'hm-ib r', title: '삭제', 'aria-label': `${p.title} 삭제`, onclick: async (e) => { e.stopPropagation(); const m = await import('./proposal-form.js'); m.confirmDelete(p); } }, icon('x', 16));
  const tr = h('tr', { tabindex: '0', 'aria-label': p.title },
    h('td', null, h('div', { class: 'hm-name' }, h('span', { class: `hm-ic ${icCls}` }, icon(ic, 16)),
      h('div', null, h('b', { text: p.title || '(이름 없음)' }), h('small', null, fileKindsText(p), alignBadge(p))))),
    h('td', null, h('span', { class: 'hm-d', text: p.presentation_date ? fmtDate(p.presentation_date) : '미정' }),
      ddText ? h('span', { class: `bdg${ddayHot(p.d_day) ? ' bad' : ''}`, text: ddText }) : null),
    h('td', null, c && (c.practice || c.real) ? h('div', { class: 'hm-cnt' },
      c.practice ? h('span', null, '연습 ', h('b', { text: String(c.practice) })) : null,
      c.real ? h('span', { class: 'real' }, '실전 ', h('b', { text: String(c.real) })) : null)
      : h('span', { class: 'mut', text: p.round_count && !rounds ? `${p.round_count}회` : '-' })),
    h('td', null, trend.length ? h('div', { class: 'hm-sc' }, h('span', { class: `mdb ${base}`, text: MODE[base].label }), h('b', { text: trend[trend.length - 1].toFixed(1) }), spark(trend)) : h('span', { class: 'mut', text: '-' })),
    h('td', { class: 'hm-act' }, actionCell(p, rounds)),
    h('td', { class: 'hm-ops' }, edit, delBtn));
  const open = () => {
    if (p.status === 'ANALYZING') { toast('자료 분석이 끝나면 시작할 수 있습니다.'); return; }
    navigate(rounds && rounds.length ? `#/p/${enc(p.id)}/dashboard` : `#/p/${enc(p.id)}`);
  };
  tr.addEventListener('click', open);
  tr.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target === tr) open(); });
  return tr;
}

// 다가오는 일정(11.16 시안): 발표 예정일 + 개인 일정(서버 /api/schedules/upcoming). 불러오기 전·실패 시엔 발표 예정일만.
function upcoming() {
  let items = cachedUpcoming();
  loadUpcoming(); // 30초 캐시: 이미 있으면 요청하지 않음
  if (!items) {
    items = store.proposals.filter((p) => p.presentation_date && Number(p.d_day) >= 0)
      .sort((a, b) => Number(a.d_day) - Number(b.d_day)).slice(0, 5)
      .map((p) => ({ kind: 'presentation', date: String(p.presentation_date).slice(0, 10), title: `${p.title} 발표`, project_id: p.id }));
  }
  const ddOf = (pid) => store.proposals.find((p) => String(p.id) === String(pid))?.d_day;
  return h('section', { class: 'hm-card' },
    h('div', { class: 'hm-ch' }, h('b', { text: '다가오는 일정' }), h('a', { class: 'hm-more', href: '#/calendar' }, '일정 보기', icon('right', 13))),
    items.length ? h('ul', { class: 'hm-soon' }, ...items.map((it) => {
      const pres = it.kind === 'presentation';
      // v5 시안: '16:00~17:30 · 제안', 여러 날이면 날짜 칸에 '11.29~12.1' / '일~화'
      const sub = pres ? (dday(ddOf(it.project_id)) || '') : [eventWhen(it, { range: false, sep: '~' }), it.project_title].filter(Boolean).join(' · ');
      const [dayTxt, wdTxt] = dayCell(it);
      return h('li', { class: pres ? 'pres' : 'ev', style: it.color ? `--k:${it.color}` : null, onclick: () => navigate(`#/calendar?d=${it.date}`) },
        h('span', { class: 'hm-day' }, h('b', { text: dayTxt }), h('small', { text: wdTxt })),
        h('div', null, h('b', { text: it.title }), h('small', { text: sub })));
    })) : h('p', { class: 'hm-none mut', text: '다가오는 일정이 없습니다.' }));
}

function recent() {
  const all = [];
  for (const p of store.proposals) for (const r of reportedOf(cached(p.id)?.rounds)) all.push({ p, r });
  all.sort((a, b) => String(b.r.started_at || '').localeCompare(String(a.r.started_at || '')));
  const top = all.slice(0, 5);
  return h('section', { class: 'hm-card' },
    h('div', { class: 'hm-ch' }, h('b', { text: '최근 기록' })),
    top.length ? h('ul', { class: 'hm-rec' }, ...top.map(({ p, r }) => h('li', { onclick: () => navigate(`#/p/${enc(p.id)}/report/${enc(r.round_id)}`) },
      h('span', { class: `mdb ${r.kind}`, text: MODE[r.kind].label }),
      h('div', null, h('b', { text: p.title }), h('small', { text: `${r.no}회차 · ${fmtMD(r.started_at)}` })),
      h('em', { text: avg4(r.indicators) === null ? '-' : avg4(r.indicators).toFixed(1) }))))
      : h('p', { class: 'hm-none mut', text: '아직 기록이 없습니다.' }));
}

export function renderHome(main) {
  let alive = true;
  const fetching = new Set();
  // 회차가 있는 제안만 기록(대시보드 API)을 불러온다 — 기록 열·최근 점수·최근 기록에 사용
  function fetchRecords() {
    for (const p of store.proposals) {
      if (!p.round_count || fetching.has(p.id)) continue;
      fetching.add(p.id);
      loadRecords(p.id).then(() => { if (alive) draw(); }).catch(() => {}).finally(() => fetching.delete(p.id));
    }
  }
  const draw = () => {
    const children = [];
    if (!store.loaded) {
      children.push(h('div', { class: 'emp' }, h('i', { class: 'spin' }), h('p', { text: '제안을 불러오고 있습니다' })));
      main.replaceChildren(...children);
      return;
    }
    if (store.error && !store.proposals.length) {
      main.replaceChildren(h('div', { class: 'errbox' },
        h('h2', { text: '제안 목록을 불러오지 못했습니다' }), h('p', { text: store.error.message }),
        h('button', { type: 'button', class: 'btn pri', onclick: () => loadProposals() }, '다시 시도')));
      return;
    }
    const add = h('button', { type: 'button', class: 'btn pri', onclick: async () => { const m = await import('./proposal-form.js'); m.openProposalForm({}); } }, icon('plus', 15), '제안 추가');
    const sortSel = selectBox(SORTS, { value: sortKey, label: '정렬', cls: 'hm-sort', onChange: (v) => { sortKey = v; try { sessionStorage.setItem('ptssam_sort', sortKey); } catch { /* 무시 */ } draw(); } });
    const q = query.trim().toLowerCase();
    const shown = sorted(store.proposals).filter((p) => !q || String(p.title || '').toLowerCase().includes(q));
    const qInput = h('input', { value: query, placeholder: '제안 검색', 'aria-label': '제안 검색' });
    qInput.addEventListener('input', () => { query = qInput.value; draw(); });
    const search = h('label', { class: 'hm-q' }, icon('search', 15), qInput,
      query ? h('button', { type: 'button', 'aria-label': '지우기', onclick: (e) => { e.preventDefault(); query = ''; draw(); } }, icon('x', 13)) : null);
    const box = h('section', { class: 'hm-box' },
      h('div', { class: 'hm-hd' }, h('div', null, h('h1', { text: '내 제안' }), h('p', { text: q ? `${shown.length} / ${store.proposals.length}개` : `${store.proposals.length}개` })),
        h('div', { class: 'hm-tools' }, store.proposals.length ? search : null, store.proposals.length ? sortSel : null, add)),
      store.proposals.length ? h('div', { class: 'tw' }, h('table', { class: 'hm-t' },
        h('colgroup', null, h('col'), h('col', { style: 'width:150px' }), h('col', { style: 'width:130px' }), h('col', { style: 'width:180px' }), h('col', { style: 'width:150px' }), h('col', { style: 'width:84px' })),
        h('thead', null, h('tr', null, h('th', { text: '제안' }), h('th', { text: '발표일' }), h('th', { text: '기록' }), h('th', { text: '최근 점수' }), h('th', null, h('span', { class: 'sr', text: '시작' })), h('th', null, h('span', { class: 'sr', text: '수정·삭제' })))),
        h('tbody', null, ...shown.map(row))),
        q && !shown.length ? h('p', { class: 'hm-none mut', style: 'padding:30px;text-align:center', text: `'${query.trim()}'에 맞는 제안이 없습니다.` }) : null)
        : h('div', { class: 'hm-empty' }, h('span', { class: 'hm-ei' }, icon('file', 26, 1.6)), h('b', { text: '제안을 추가해 주세요' }),
          h('p', { text: 'RFP와 제안서를 올리면 AI 심사위원이 질문을 준비합니다.' })));
    // 다시 그려도 검색창 입력이 끊기지 않게 포커스·커서 위치를 되살린다
    const searching = document.activeElement?.closest?.('.hm-q') ? document.activeElement.selectionStart : null;
    main.replaceChildren(h('div', { class: 'hm-wrap' }, box, h('aside', { class: 'hm-side' }, upcoming(), recent())));
    if (searching !== null) { const el = main.querySelector('.hm-q input'); if (el) { el.focus(); el.setSelectionRange(searching, searching); } }
    fetchRecords();
  };
  draw();
  const unsub = subscribe(draw);
  if (store.loaded) loadProposals();
  return () => { alive = false; unsub(); };
}
