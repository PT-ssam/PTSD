// 누적 보고서 · 발표 준비 현황(11.18 시안 #/p/:id/summary): 연습 · 실전 모든 회차를 A4 한 장으로.
// 데이터: GET /api/proposals/:id/summary (서버 집계: 평균 점수(10점 만점, v5 시안) · 항목별 준비도 · 여러 번 막힌 질문 · 발표 전 할 일).
// 'PDF로 저장' = window.print(print.css가 툴바를 숨김).
import { h, dday, fmtDate, mmss, fmtRfp, signed1, IND_NAME } from '../dom.js';
import { svgEl } from '../components/icons.js';
import { get, enc } from '../api.js';
import { store } from '../state.js';
import { navigate } from '../layout.js';
import { ymd } from '../schedule.js';

const COLOR = { real: '#5b2ee6', practice: '#9a98b3' };
const updn = (v) => (v > 0 ? 'up' : v < 0 ? 'dn' : '');

// v5 시안: 평균 점수 추이(연습 · 실전 모든 회차, 10점 만점). 상수 좌표 + 서버 숫자만 쓴다.
const KIND_LABEL = { real: '실전', practice: '연습' };
function chart(rounds) {
  const W = 640, H = 200, L = 30, T = 16, B = 20;
  const vals = rounds.map((r) => Number(r.avg)).filter(Number.isFinite);
  const min = Math.max(0, Math.min(5, Math.floor(Math.min(...vals, 10)) - 1));
  const grid = Array.from({ length: 10 - min + 1 }, (_, i) => min + i);
  const x = (i) => (rounds.length === 1 ? (L + W) / 2 : L + 16 + (i * (W - L - 40)) / (rounds.length - 1));
  const y = (v) => T + ((10 - v) / (10 - min)) * (H - T - B);
  const label = (r) => `${KIND_LABEL[r.kind] || ''} ${r.no}회`;
  const svg = svgEl('svg', { class: 'rp-chart', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': `회차별 평균 점수 추이: ${rounds.map((r) => `${label(r)} ${fmtRfp(r.avg)}`).join(', ')}` });
  for (const g of grid) {
    svg.append(svgEl('line', { x1: L, x2: W - 8, y1: y(g), y2: y(g), stroke: '#e5e5ea' }), svgEl('text', { x: L - 6, y: y(g) + 3, 'text-anchor': 'end', text: g }));
  }
  const has = (r) => r.avg !== null && r.avg !== undefined;
  for (const kind of ['practice', 'real']) {
    const pts = rounds.map((r, i) => [r, i]).filter(([r]) => r.kind === kind && has(r));
    if (pts.length > 1) svg.append(svgEl('polyline', { points: pts.map(([r, i]) => `${x(i)},${y(r.avg)}`).join(' '), fill: 'none', stroke: COLOR[kind], 'stroke-width': 2, ...(kind === 'practice' ? { 'stroke-dasharray': '4 3' } : {}) }));
  }
  rounds.forEach((r, i) => {
    if (has(r)) {
      svg.append(svgEl('circle', { cx: x(i), cy: y(r.avg), r: r.kind === 'real' ? 4 : 3, fill: COLOR[r.kind] }),
        svgEl('text', { x: x(i), y: y(r.avg) - 8, 'text-anchor': 'middle', class: 'v', text: fmtRfp(r.avg) }));
    }
    svg.append(svgEl('text', { x: x(i), y: H - 4, 'text-anchor': 'middle', text: label(r) }));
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
    const low = d.low_threshold || 6;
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
      h('div', { class: 'rp-kpi main' }, h('span', { text: `평균 점수 · ${bl} 최근` }),
        h('b', null, fmtRfp(L.avg), h('small', { text: '/10' })),
        L.avg_delta !== null && L.avg_delta !== undefined ? h('em', { class: updn(L.avg_delta), text: `첫 ${bl} 대비 ${signed1(L.avg_delta)}` }) : null),
      h('div', { class: 'rp-kpi' }, h('span', { text: '실전' }), h('b', null, String(c.real || 0), h('small', { text: '회' })),
        h('em', { text: c.real ? `최고 ${fmtRfp(c.real_best_avg)}점` : '아직 없음' })),
      h('div', { class: 'rp-kpi' }, h('span', { text: '연습' }), h('b', null, String(c.practice || 0), h('small', { text: '회' })),
        h('em', { text: mmss(c.practice_duration_sec || 0) })),
      h('div', { class: `rp-kpi${weak.count ? ' lo' : ''}` }, h('span', { text: '보완 필요 항목' }), h('b', null, String(weak.count), h('small', { text: `/${weak.total}` })),
        h('em', { text: weak.count ? `${low}점 미만 항목` : `모두 ${low}점 이상` })));

    // 2 평균 점수 추이
    const legend = h('p', { class: 'rp-legend' },
      h('span', null, h('i', { class: 'real' }), '실전'), h('span', null, h('i', { class: 'prac' }), '연습'));

    // 3 평가 항목별 준비도
    const multi = L.first_avg !== null && L.first_avg !== undefined;
    // 항목 변화: 서버 delta는 배점 환산값이라 평균 차이로 되돌린다(delta × 10 ÷ 배점)
    const avgDelta = (it) => (it.delta === null || it.delta === undefined || !it.points ? null : Math.round((it.delta * 10 / it.points) * 10) / 10);
    const itemTable = h('table', { class: 'rp-t ctr' },
      h('thead', null, h('tr', null, h('th', { text: '평가 항목' }), h('th', { text: '배점' }), h('th', { text: '평균' }), h('th', { text: '가장 낮은 지표' }),
        h('th', { text: multi ? `첫 ${bl} 대비` : '' }), h('th', { text: '판정' }))),
      h('tbody', null, ...(d.items || []).map((it) => h('tr', null,
        h('td', { class: 'b', text: it.name }), h('td', { class: 'n', text: it.points === null || it.points === undefined ? '—' : `${it.points}점` }),
        ...(it.avg !== null && it.avg !== undefined
          ? [h('td', { class: `n b${it.avg < low ? ' lo' : ''}`, text: fmtRfp(it.avg) }),
            h('td', { class: it.lowest && it.lowest.value < low ? 'lo' : '', text: it.lowest ? `${it.lowest.label.replace('대응 태도', '대응태도')} ${it.lowest.value}` : '—' }),
            h('td', { class: 'n' }, avgDelta(it) !== null ? h('span', { class: updn(avgDelta(it)), text: signed1(avgDelta(it)) }) : null),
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
      sec(2, '평균 점수 추이', '연습 · 실전 모든 회차 · 10점 만점', chart(d.rounds), legend),
      sec(3, 'RFP 평가 항목별 준비도', `${bl} 최근 회차 · 배점 순`, itemTable),
      h('section', { class: 'rp-two half' },
        h('div', null, h('h2', null, h('i', { text: '4' }), '여러 번 막힌 질문'), repEl),
        h('div', null, h('h2', null, h('i', { text: '5' }), '발표 전 할 일'),
          h('ol', { class: 'rp-todo' }, ...(d.todo || []).map((t) => h('li', null, h('b', { text: t.title.replace('대응 태도', '대응태도') }), t.detail ? h('small', { text: t.detail.replace('대응 태도', '대응태도') }) : null))))),
      h('footer', { class: 'rp-ft', text: `PTSD · 제안 발표 질의응답 모의심사 - 점수 = 지표 4개(정확성 · 논리성 · 설득력 · 대응태도) 평균, 10점 만점. 지표 점수는 심사위원 채점에서 최고 · 최저를 뺀 평균. 항목은 평균 ${low}점 이상이면 '준비됨'.` }));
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
