// 회차별 4개 지표 추이(시안 G01과 같은 좌표계 560×250, y축은 10점 정수 1~10)
import { svgEl } from './icons.js';
import { SCALE } from '../dom.js';

export const SERIES = [
  ['accuracy', '정확성', '#7c5cff'],
  ['logic', '논리성', '#3a8bf5'],
  ['persuasion', '설득력', '#e0448f'],
  ['attitude', '대응 태도', '#22a565'],
];

// width: 가로 좌표계 폭(11.16 대시보드는 카드 전체 폭으로 그린다). 세로 좌표계는 그대로 250.
export function trendChart(labels, trend, { width = 560 } = {}) {
  const W = width, H = 250, X0 = 30, X1 = width - 30;
  const y = (v) => 220 - (Math.max(1, Math.min(SCALE, v)) - 1) * (208 / (SCALE - 1)); // 1 → 220, 10 → 12
  const n = labels.length;
  const x = (i) => (n <= 1 ? (X0 + X1) / 2 : X0 + ((X1 - X0) * i) / (n - 1));
  const svg = svgEl('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'img' });
  const desc = SERIES.map(([k, name]) => `${name} ${(trend[k] || []).map((v) => (v === null || v === undefined ? '—' : String(Math.round(Number(v))))).join('→')}`).join(', ');
  svg.setAttribute('aria-label', `회차별 지표 추이: ${desc}`);
  svg.append(svgEl('line', { x1: X0, x2: X1, y1: y(1), y2: y(1), style: 'stroke:var(--line)' })); // 바닥선(1)
  for (let v = 2; v <= SCALE; v += 2) {
    svg.append(svgEl('line', { x1: X0, x2: X1, y1: y(v), y2: y(v), style: 'stroke:var(--line)' }),
      svgEl('text', { x: 20, y: y(v) + 4, 'text-anchor': 'end', style: 'fill:var(--ink4);font-size:11px', text: v }));
  }
  // 회차가 많으면 라벨을 솎아낸다
  const step = Math.ceil(n / 12);
  labels.forEach((lab, i) => {
    if (i % step && i !== n - 1) return;
    svg.append(svgEl('text', { x: x(i), y: 242, 'text-anchor': 'middle', style: 'fill:var(--ink3);font-size:12px', text: lab }));
  });
  for (const [k, , color] of SERIES) {
    const vals = (trend[k] || []).slice(0, n);
    const pts = vals.map((v, i) => (v === null || v === undefined ? null : [x(i), y(Math.round(Number(v))), Math.round(Number(v)), i])).filter(Boolean);
    if (!pts.length) continue;
    if (pts.length > 1) svg.append(svgEl('polyline', { points: pts.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' '), fill: 'none', stroke: color, 'stroke-width': 2.5 }));
    pts.forEach((p, i) => {
      const lastPt = i === pts.length - 1;
      const c = svgEl('circle', { cx: p[0].toFixed(1), cy: p[1].toFixed(1), r: lastPt ? 5 : 3.5, fill: color, style: 'stroke:var(--card)', 'stroke-width': 2 });
      c.append(svgEl('title', { text: `${labels[p[3]] || ''} ${p[2]} / ${SCALE}` }));
      svg.append(c);
      if (lastPt) svg.append(svgEl('text', { x: (p[0] + 9).toFixed(1), y: (p[1] + 4).toFixed(1), style: `fill:${color};font-size:12px;font-weight:700`, text: String(p[2]) }));
    });
  }
  return svg;
}
