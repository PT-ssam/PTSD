// 누적 보고서 · 발표 준비 현황(11.18 시안 #/p/:id/summary): 연습 · 실전 모든 회차를 A4 한 장으로.
// 데이터: GET /api/proposals/:id/summary (서버 집계: RFP 환산 점수 · 항목별 준비도 · 여러 번 막힌 질문 · 발표 전 할 일).
// 'PDF로 저장' = window.print(print.css가 툴바를 숨김).
import { h, dday, fmtDate, mmss, fmtRfp, signed1, NEGOTIATION, IND_NAME } from '../dom.js';
import { svgEl } from '../components/icons.js';
import { get, enc } from '../api.js';
import { store } from '../state.js';
import { navigate } from '../layout.js';
import { ymd } from '../schedule.js';

const COLOR = { real: '#5b2ee6', practice: '#9a98b3' };
const updn = (v) => (v > 0 ? 'up' : v < 0 ? 'dn' : '');

// RFP 환산 점수 추이(연습 · 실전 모든 회차, 협상적격 기준선). 상수 좌표 + 서버 숫자만 쓴다.
function chart(rounds, goal) {
  const W = 640, H = 200, L = 30, T = 16, B = 20;
  const min = Math.max(0, Math.floor((Math.min(...rounds.map((r) => Number(r.rfp_score) || 0), goal) - 5) / 10) * 10);
  const grid = Array.from({ length: (100 - min) / 10 + 1 }, (_, i) => min + i * 10);
  const x = (i) => (rounds.length === 1 ? (L + W) / 2 : L + 16 + (i * (W - L - 40)) / (rounds.length - 1));
  const y = (v) => T + ((100 - v) / (100 - min)) * (H - T - B);
  const svg = svgEl('svg', { class: 'rp-chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `회차별 환산 점수 추이: ${rounds.map((r) => `${r.label} ${fmtRfp(r.rfp_score)}`).join(', ')}` });
  for (const g of grid) {
    svg.append(svgEl('line', { x1: L, x2: W - 8, y1: y(g), y2: y(g), stroke: '#e5e5ea' }), svgEl('text', { x: L - 6, y: y(g) + 3, 'text-anchor': 'end', text: g }));
  }
  svg.append(svgEl('line', { x1: L, x2: W - 8, y1: y(goal), y2: y(goal), stroke: '#16924f', 'stroke-dasharray': '3 3' }),
    svgEl('text', { x: W - 10, y: y(goal) - 4, 'text-anchor': 'end', fill: '#16924f', text: `협상적격 ${goal}` }));
  for (const kind of ['practice', 'real']) {
    const pts = rounds.map((r, i) => [r, i]).filter(([r]) => r.kind === kind && r.rfp_score !== null && r.rfp_score !== undefined);
    if (pts.length > 1) svg.append(svgEl('polyline', { points: pts.map(([r, i]) => `${x(i)},${y(r.rfp_score)}`).join(' '), fill: 'none', stroke: COLOR[kind], 'stroke-width': 2, ...(kind === 'practice' ? { 'stroke-dasharray': '4 3' } : {}) }));
  }
  rounds.forEach((r, i) => {
    if (r.rfp_score !== null && r.rfp_score !== undefined) {
      svg.append(svgEl('circle', { cx: x(i), cy: y(r.rfp_score), r: r.kind === 'real' ? 4 : 3, fill: COLOR[r.kind] }),
        svgEl('text', { x: x(i), y: y(r.rfp_score) - 8, 'text-anchor': 'middle', class: 'v', text: fmtRfp(r.rfp_score) }));
    }
    svg.append(svgEl('text', { x: x(i), y: H - 4, 'text-anchor': 'middle', text: r.label }));
  });
  return svg;
}

export function renderSummary(root, pid) {
  let alive = true;
  const back = () => (history.length > 1 ? history.back() : navigate(`#/p/${enc(pid)}/dashboard`));
  root.replaceChildren(h('div', { class: 'rp-wrap' }, h('div', { class: 'rp-empty' }, h('i', { class: 'spin' }), ' 누적 보고서를 만들고 있습니다.')));

  function draw(d) {
    document.title = `${d.proposal.title} · 누적 보고서 - PTSD`;
    if (!d.rounds.length || !d.latest) {
      root.replaceChildren(h('div', { class: 'rp-wrap' }, h('div', { class: 'rp-empty' },
        '완료된 회차가 없어 누적 보고서를 만들 수 없습니다. ', h('a', { href: '#', onclick: (e) => { e.preventDefault(); back(); } }, '돌아가기'))));
      return;
    }
    const goal = Number(d.threshold) || NEGOTIATION;
    const L = d.latest, c = d.counts || {}, bl = d.basis_label || (d.basis === 'real' ? '실전' : '연습');
    const author = d.author || {};
    const who = author.name ? `${author.name}${author.dept ? ` (${author.dept})` : ''}` : (store.user?.email || '');
    const dd = dday(d.proposal.d_day);
    const meta = h('table', { class: 'rp-meta' },
      h('tr', null, h('th', { text: '발표 예정일' }), h('td', { text: d.proposal.presentation_date ? `${fmtDate(d.proposal.presentation_date)}${dd ? ` (${dd})` : ''}` : '미정' })),
      h('tr', null, h('th', { text: '기간' }), h('td', { text: d.period ? `${fmtDate(d.period.start).slice(3)} ~ ${fmtDate(d.period.end).slice(3)}` : '—' })),
      h('tr', null, h('th', { text: '작성일' }), h('td', { text: fmtDate(d.generated_on) })),
      h('tr', null, h('th', { text: '연습자' }), h('td', { text: who })));

    // 1 준비 현황
    const weak = d.weak || { count: 0, total: 0, points: 0 };
    const kpis = h('div', { class: 'rp-kpis sum' },
      h('div', { class: 'rp-kpi main' }, h('span', { text: `RFP 환산 점수 · ${bl} 최근` }),
        h('b', null, fmtRfp(L.rfp_score), h('small', { text: '/100' })),
        L.delta !== null && L.delta !== undefined ? h('em', { class: updn(L.delta), text: `첫 ${bl} 대비 ${signed1(L.delta)}` }) : null),
      h('div', { class: 'rp-kpi' }, h('span', { text: '실전' }), h('b', null, String(c.real || 0), h('small', { text: '회' })),
        h('em', { text: c.real ? `최고 ${fmtRfp(c.real_best)}점` : '아직 없음' })),
      h('div', { class: 'rp-kpi' }, h('span', { text: '연습' }), h('b', null, String(c.practice || 0), h('small', { text: '회' })),
        h('em', { text: mmss(c.practice_duration_sec || 0) })),
      h('div', { class: `rp-kpi${weak.count ? ' lo' : ''}` }, h('span', { text: '보완 필요 항목' }), h('b', null, String(weak.count), h('small', { text: `/${weak.total}` })),
        h('em', { text: weak.count ? `배점 ${weak.points}점 걸림` : '모두 기준 이상' })));

    // 2 RFP 환산 점수 추이
    const legend = h('p', { class: 'rp-legend' },
      h('span', null, h('i', { class: 'real' }), '실전'), h('span', null, h('i', { class: 'prac' }), '연습'),
      h('span', null, h('i', { class: 'goal' }), `협상적격 기준 ${goal}점`),
      h('span', { class: 'mut', text: '아래 글자: 연1 = 연습 1회차, 실2 = 실전 2회차' }));

    // 3 평가 항목별 준비도
    const multi = L.first_rfp_score !== null && L.first_rfp_score !== undefined;
    const itemTable = h('table', { class: 'rp-t ctr' },
      h('thead', null, h('tr', null, h('th', { text: '평가 항목' }), h('th', { text: '배점' }), h('th', { text: '예상 득점' }), h('th', { text: '가장 낮은 지표' }),
        h('th', { text: multi ? `첫 ${bl} 대비` : '' }), h('th', { text: '판정' }))),
      h('tbody', null, ...(d.items || []).map((it) => h('tr', null,
        h('td', { class: 'b', text: it.name }), h('td', { class: 'n', text: it.points === null || it.points === undefined ? '—' : `${it.points}점` }),
        ...(it.expected !== null && it.expected !== undefined
          ? [h('td', { class: 'n b' }, fmtRfp(it.expected), h('small', { class: 'mut', text: ` / ${it.points}` })),
            h('td', { class: it.lowest && it.lowest.value < (d.low_threshold || 6) ? 'lo' : '', text: it.lowest ? `${it.lowest.label} ${it.lowest.value}` : '—' }),
            h('td', { class: 'n' }, it.delta !== null && it.delta !== undefined ? h('span', { class: updn(it.delta), text: signed1(it.delta) }) : null),
            h('td', null, h('span', { class: `rp-jd ${it.ready ? 'ok' : 'bad'}`, text: it.ready ? '준비됨' : '보완 필요' }))]
          : [h('td', { colspan: '4', class: 'mut', text: '최근 회차에 질문 없음' })])))));

    // 4 여러 번 막힌 질문 · 5 발표 전 할 일
    const rep = d.repeated || [];
    const total = d.total_rounds || d.rounds.length;
    const repEl = rep.length ? h('table', { class: 'rp-t rp-rep' },
      h('thead', null, h('tr', null, h('th', { text: '질문 주제' }), h('th', { text: '낮았던 회차' }))),
      h('tbody', null, ...rep.map((x) => h('tr', null,
        h('td', null, h('b', { text: x.title || x.question_text }), h('br'),
          h('small', { class: 'mut', text: [x.judge_name, x.item_name, (x.low_indicators || []).length ? `${x.low_indicators.map((k) => IND_NAME[k] || k).join(' · ')} 낮음` : null].filter(Boolean).join(' · ') })),
        h('td', null, `${total}회 중 `, h('b', { text: `${x.count}회` }))))))
      : h('p', { class: 'mut', text: '두 번 이상 낮게 나온 질문이 없습니다.' });

    const sec = (n, title, small, ...body) => h('section', null, h('h2', null, h('i', { text: String(n) }), title, small ? ' ' : null, small ? h('small', { text: small }) : null), ...body);
    const page = h('article', { class: 'rp' },
      h('header', { class: 'rp-hd' }, h('div', null, h('p', { class: 'rp-kind', text: 'PTSD 누적 보고서 · 발표 준비 현황' }), h('h1', { text: d.proposal.title })), meta),
      sec(1, '준비 현황', null, kpis, d.headline ? h('p', { class: 'rp-sum', text: d.headline }) : null),
      sec(2, 'RFP 환산 점수 추이', '연습 · 실전 모든 회차', chart(d.rounds, goal), legend),
      sec(3, 'RFP 평가 항목별 준비도', `${bl} 최근 회차 · 배점 순`, itemTable),
      h('section', { class: 'rp-two half' },
        h('div', null, h('h2', null, h('i', { text: '4' }), '여러 번 막힌 질문'), repEl),
        h('div', null, h('h2', null, h('i', { text: '5' }), '발표 전 할 일'),
          h('ol', { class: 'rp-todo' }, ...(d.todo || []).map((t) => h('li', null, h('b', { text: t.title }), t.detail ? h('small', { text: t.detail }) : null))))),
      h('footer', { class: 'rp-ft', text: `PTSD · 제안 발표 질의응답 모의심사 - RFP 환산 점수 = 평가 항목마다 (지표 4개 평균 ÷ 10 × 배점)을 더한 값. 지표 점수는 심사위원 채점에서 최고 · 최저를 뺀 평균. 항목은 지표 평균 ${d.low_threshold || 6}점 이상이면 '준비됨'. 협상적격 기준 ${goal}점 = 기술능력 평가점수가 배점의 85% 이상(공공 협상에 의한 계약 기준, RFP마다 다를 수 있음).` }));
    root.replaceChildren(h('div', { class: 'rp-wrap' },
      h('div', { class: 'rp-bar no-print' },
        h('button', { type: 'button', class: 'rp-btn', onclick: back }, '이전'),
        h('span', { class: 'rp-hint', text: "발표 준비 상태 공유용 - 인쇄 창에서 '대상: PDF로 저장'" }),
        h('button', { type: 'button', class: 'rp-btn pri', onclick: () => window.print() }, 'PDF로 저장')),
      page));
  }

  (async () => {
    try {
      const d = await get(`/api/proposals/${enc(pid)}/summary?today=${ymd(new Date())}`);
      if (alive) draw(d);
    } catch (e) {
      if (!alive) return;
      root.replaceChildren(h('div', { class: 'rp-wrap' }, h('div', { class: 'rp-empty' }, `누적 보고서를 불러오지 못했습니다. ${e.message} `,
        h('a', { href: '#', onclick: (ev) => { ev.preventDefault(); back(); } }, '돌아가기'))));
    }
  })();
  return () => { alive = false; };
}
