// 개념 퀴즈(#/p/:id/practice): 평가 항목별로 내 RFP·제안서의 핵심 용어·수치를 타이핑으로 확인한다.
// 11.16 시안에는 개념 퀴즈 화면이 없어(음성 연습·심사위원 설정은 '제안 시작' 흐름으로 이동) 시안 스타일로 유지한다.
import { h } from '../dom.js';
import { icon } from '../components/icons.js';
import { get, enc } from '../api.js';
import { navigate } from '../layout.js';
import { modeHeader, loadingBox, errorBox } from './mode-select.js';

export function renderPractice(main, id) {
  let alive = true;
  main.append(loadingBox('개념 퀴즈를 준비하고 있습니다'));

  async function load() {
    let d, sec;
    try {
      [d, sec] = await Promise.all([get(`/api/proposals/${enc(id)}`), get(`/api/proposals/${enc(id)}/practice/sections`)]);
    } catch (ex) { if (alive) main.replaceChildren(errorBox('개념 퀴즈를 불러오지 못했습니다', ex, load)); return; }
    if (!alive) return;
    document.title = `개념 퀴즈 · ${d.title} · PTSD`;
    const sections = sec.sections || [];
    const maxPts = Math.max(1, ...sections.map((s) => Number(s.points) || 0));
    const card = (s) => {
      const best = s.best;
      return h('article', { class: 'psc', 'data-section': s.key },
        h('div', { class: 'psh' }, h('b', { text: s.name }), s.points !== null && s.points !== undefined ? h('span', { class: 'bdg', text: `${s.points}점` }) : null),
        h('div', { class: 'psm' }, s.judge_name ? h('span', null, icon('user', 13), s.judge_name) : null),
        s.points ? h('div', { class: 'pb', style: 'margin-top:10px' }, h('i', { style: `width:${Math.round((Number(s.points) / maxPts) * 100)}%` })) : null,
        h('div', { class: 'psb' },
          best ? h('div', { class: 'psbest' }, h('small', { text: '최고 점수' }), h('b', { text: Number(best.best_score).toLocaleString('ko-KR') }),
            h('span', { class: 'mut', text: `${best.best_correct}/${best.best_total} 정답 · ${best.plays}회 도전` }))
            : h('div', { class: 'psbest' }, h('small', { text: '최고 점수' }), h('span', { class: 'mut', text: '아직 기록이 없습니다' }))),
        h('div', { class: 'pcb' },
          h('button', { type: 'button', class: 'btn pri grow', onclick: () => navigate(`#/p/${enc(d.id)}/quiz/${enc(s.key)}`) }, icon('edit', 15), '퀴즈 시작')));
    };
    main.replaceChildren(
      modeHeader(d, '개념 퀴즈 · 평가 항목 하나를 골라 핵심 용어·수치를 타이핑으로 확인합니다'),
      sections.length ? h('div', { class: 'pcg' }, ...sections.map(card))
        : h('div', { class: 'card' }, h('p', { class: 'mut', text: 'RFP에서 평가 항목을 찾지 못해 퀴즈를 만들 수 없습니다.' })));
  }
  load();
  return () => { alive = false; };
}
