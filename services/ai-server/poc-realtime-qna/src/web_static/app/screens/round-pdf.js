// 회차 보고서 A4(11.18 시안 sessions/:no/pdf → #/p/:id/report/:rid/pdf): 화면 결과(F01)를 종이 한 장 형식으로.
// 데이터: GET /api/rounds/:rid/report(rfp_score · item_table.expected · judge_results), 제안 정보, 회차 기록(같은 모드의 직전 회차).
// 'PDF로 저장' = window.print(print.css가 툴바를 숨김).
import { h, dday, fmtDate, fmtMDHM, mmss, fmtScore, fmtRfp, signed1, INDICATORS, IND_NAME, LOW_SCORE, locatorLabel } from '../dom.js';
import { get, enc } from '../api.js';
import { store } from '../state.js';
import { navigate } from '../layout.js';
import { loadRecords, MODE } from '../records.js';

const STANCE = { friendly: '우호', neutral: '중립', hostile: '공격' };
const updn = (v) => (v > 0 ? 'up' : v < 0 ? 'dn' : '');
const cls = (v) => (v === null || v === undefined ? '' : v < LOW_SCORE ? 'lo' : v >= 8 ? 'hi' : '');
const r1 = (v) => Math.round(v * 10) / 10;
const vals = (avg) => INDICATORS.map(([k]) => avg?.[k]).filter((v) => v !== null && v !== undefined).map(Number);
const mean = (a) => (a.length ? a.reduce((x, y) => x + y, 0) / a.length : null);
const qMean = (q) => mean(vals(q.avg));
// 가장 낮은 지표(동점이면 정확성 → 논리성 → 설득력 → 대응 태도 순서)
function lowest(avg) {
  let best = null;
  for (const [k] of INDICATORS) { const v = avg?.[k]; if (v === null || v === undefined) continue; if (best === null || v < avg[best]) best = k; }
  return best;
}
// 받침이 있으면 '을', 없으면 '를'
function eul(word) {
  const c = String(word || '').trim().slice(-1).charCodeAt(0);
  return c >= 0xac00 && c <= 0xd7a3 && (c - 0xac00) % 28 ? '을' : '를';
}

export function renderRoundPdf(root, pid, rid) {
  let alive = true;
  const back = () => (history.length > 1 ? history.back() : navigate(`#/p/${enc(pid)}/report/${enc(rid)}`));
  root.replaceChildren(h('div', { class: 'rp-wrap' }, h('div', { class: 'rp-empty' }, h('i', { class: 'spin' }), ' 보고서를 만들고 있습니다.')));

  function draw(p, rep, rec) {
    const rounds = rec?.rounds || [];
    const me = rounds.find((x) => String(x.round_id) === String(rid)) || null;
    const kind = me?.kind || (rep.mode === 'custom' || rep.mode === 'practice' ? 'practice' : 'real');
    const no = me?.no ?? rep.round_no;
    const prev = rounds.filter((x) => x.kind === kind && x.status === 'REPORTED' && x.indicators && Number(x.round_no) < Number(me?.round_no ?? rep.round_no)).pop() || null;
    document.title = `${p.title} · ${MODE[kind].label} ${no}회차 보고서 - PTSD`;
    const counts = rep.counts || {};
    const qs = Array.isArray(rep.questions) ? rep.questions : [];
    const nq = counts.questions ?? qs.length;
    const judges = p.judges || [];
    const jName = (k) => judges.find((j) => j.key === k)?.name || k || '';
    const items = rep.item_table || [];
    const itemName = (k) => items.find((r) => r.item_key === k)?.name || (k ? k : '항목 외');
    const user = store.user || {};
    const dd = dday(p.d_day);
    const dur = Number(rep.duration_sec) || 0;

    const meta = h('table', { class: 'rp-meta' },
      h('tr', null, h('th', { text: '발표 예정일' }), h('td', { text: p.presentation_date ? `${fmtDate(p.presentation_date)}${dd ? ` (${dd})` : ''}` : '미정' })),
      h('tr', null, h('th', { text: '진행 일시' }), h('td', { text: `${fmtMDHM(rep.date)} · ${mmss(dur)}` })),
      h('tr', null, h('th', { text: '질문' }), h('td', { text: `${nq}개 · 꼬리 ${counts.followups ?? 0} · 끼어들기 ${counts.interruptions ?? 0}` })),
      h('tr', null, h('th', { text: '연습자' }), h('td', { text: user.name ? `${user.name}${user.dept ? ` (${user.dept})` : ''}` : (user.email || '') })));

    // 1 이번 회차 점수: 환산 점수(같은 모드 직전 회차 대비) + 4개 지표 + 잘한 점 / 고칠 점
    const score = rep.rfp_score;
    const prevScore = prev?.rfp_score;
    const dScore = score !== null && score !== undefined && prevScore !== null && prevScore !== undefined ? score - prevScore : null;
    const top = h('div', { class: 'rp-top' },
      h('div', { class: 'rp-total' }, h('span', { text: 'RFP 환산 점수' }), h('b', null, fmtRfp(score), h('small', { text: '/100' })),
        dScore !== null ? h('em', { class: updn(dScore), text: `${MODE[kind].label} ${prev.no}회차 대비 ${signed1(dScore)}` }) : null),
      h('div', { class: 'rp-kpis' }, ...INDICATORS.map(([k, name]) => {
        const v = rep.indicators?.[k]?.avg;
        const dv = prev && v !== null && v !== undefined && prev.indicators?.[k] !== null && prev.indicators?.[k] !== undefined ? Math.round(v) - Math.round(prev.indicators[k]) : null;
        return h('div', { class: `rp-kpi${v !== null && v !== undefined && v < LOW_SCORE ? ' lo' : ''}` }, h('span', { text: name }),
          h('b', null, fmtScore(v), h('small', { text: '/10' })), dv !== null ? h('em', { class: updn(dv), text: signed1(dv) }) : null);
      })));
    const scored = qs.filter((q) => qMean(q) !== null);
    const best = [...scored].sort((a, b) => qMean(b) - qMean(a) || a.no - b.no).slice(0, 3);
    const worst = [...scored].sort((a, b) => qMean(a) - qMean(b) || a.no - b.no).slice(0, 3);
    const boxes = h('div', { class: 'rp-two half', style: 'margin-top:10px' },
      h('div', { class: 'rp-box ok' }, h('b', { text: '잘한 점' }), h('ol', null, ...best.map((q) => h('li', null, `${q.title} `, h('small', { text: `· ${itemName(q.item_key)} · 평균 ${r1(qMean(q))}` }))))),
      h('div', { class: 'rp-box bad' }, h('b', { text: '고칠 점' }), h('ol', null, ...worst.map((q) => { const lk = lowest(q.avg); return h('li', null, `${q.title} `, h('small', { text: lk ? `· ${IND_NAME[lk]} ${fmtScore(q.avg[lk])}점` : '' })); }))));

    // 2 RFP 평가 항목별 점수(배점 순, 예상 득점)
    const named = items.filter((r) => r.item_key).sort((a, b) => (b.points || 0) - (a.points || 0));
    const itemTable = h('table', { class: 'rp-t ctr' },
      h('thead', null, h('tr', null, h('th', { text: '평가 항목' }), h('th', { text: '배점' }), h('th', { text: '질문' }), ...INDICATORS.map(([, n]) => h('th', { text: n })), h('th', { text: '예상 득점' }))),
      h('tbody', null, ...named.map((r) => h('tr', null,
        h('td', { class: 'b', text: r.name }), h('td', { class: 'n', text: r.points === null || r.points === undefined ? '—' : `${r.points}점` }), h('td', { class: 'n', text: `${r.question_count || 0}개` }),
        ...(r.question_count
          ? [...INDICATORS.map(([k]) => h('td', { class: `n ${cls(r[k])}`, text: fmtScore(r[k]) })),
            h('td', { class: 'n b' }, r.expected === null || r.expected === undefined ? '—' : fmtRfp(r.expected), r.points ? h('small', { class: 'mut', text: ` / ${r.points}` }) : null)]
          : [h('td', { colspan: String(INDICATORS.length + 1), class: 'mut', text: '이번 회차에 질문 없음' })])))));

    // 3 심사위원별 결과
    const jr = Array.isArray(rep.judge_results) ? rep.judge_results : [];
    const judgeTable = jr.length ? h('table', { class: 'rp-t ctr' },
      h('thead', null, h('tr', null, h('th', { text: '위원' }), h('th', { text: '우호도' }), h('th', { text: '세부 분야 · 직책' }), h('th', { text: '질문' }), h('th', { text: '받은 평균' }), h('th', { text: '가장 어려웠던 질문' }))),
      h('tbody', null, ...jr.map((j) => h('tr', null,
        h('td', { class: 'b', text: j.name || jName(j.judge_key) }),
        h('td', null, h('span', { class: `rp-st ${j.attitude || 'neutral'}`, text: STANCE[j.attitude] || '중립' })),
        h('td', { text: [j.specialty, j.role].filter(Boolean).join(' · ') || '—' }),
        h('td', { class: 'n', text: `${j.question_count || 0}개` }),
        h('td', { class: `n ${cls(j.avg)}`, text: j.avg === null || j.avg === undefined ? '-' : String(j.avg) }),
        h('td', { text: j.hardest?.title || '-' })))))
      : h('p', { class: 'mut', text: '심사위원별 결과가 없습니다.' });

    // 4 답변 습관
    const habits = h('div', { class: 'rp-kpis' },
      h('div', { class: 'rp-kpi' }, h('span', { text: '전체 시간' }), h('b', { class: 't', text: mmss(dur) })),
      h('div', { class: 'rp-kpi' }, h('span', { text: '질문당 평균' }), h('b', { class: 't', text: mmss(Math.round(dur / Math.max(1, nq))) })),
      h('div', { class: 'rp-kpi' }, h('span', { text: '꼬리 질문 받음' }), h('b', { class: 't', text: `${counts.followups ?? 0}회` }), h('em', { text: '첫 답이 부족하면 늘어남' })),
      h('div', { class: 'rp-kpi' }, h('span', { text: '끼어들기 받음' }), h('b', { class: 't', text: `${counts.interruptions ?? 0}회` }), h('em', { text: '답이 길거나 벗어나면 늘어남' })));

    // 5 질문별 기록(점수 낮은 순 = 서버 순서)
    const qCards = qs.map((q) => {
      const dl = h('dl');
      const add = (dt, dd, hl = false) => dl.append(h('dt', { class: hl ? 'hl' : null, text: dt }), h('dd', { class: hl ? 'hl' : null }, ...[].concat(dd)));
      const thread = q.thread || [];
      let i = 0;
      for (; i < thread.length; i += 1) {
        const t = thread[i];
        const ans = thread[i + 1] && thread[i + 1].kind === 'ANSWER' ? thread[i + 1] : null;
        if (t.kind === 'QUESTION') { add('질문', t.text || ''); if (ans) { add('내 답변', ans.text || '(무응답)'); i += 1; } }
        else if (t.kind === 'FOLLOWUP') { add('꼬리 질문', [t.text || '', ans ? [h('br'), h('span', { class: 'mut', text: '답변: ' }), ans.text || '(무응답)'] : null]); if (ans) i += 1; }
        else if (t.kind === 'INTERRUPTION') {
          const why = t.reason || t.interrupt_reason;
          add('끼어들기', [`${t.text || ''} `, why ? h('span', { class: 'mut', text: `(${why})` }) : null, ans ? [h('br'), h('span', { class: 'mut', text: '답변: ' }), ans.text || '(무응답)'] : null]);
          if (ans) i += 1;
        } else if (t.kind === 'ANSWER') add('내 답변', t.text || '(무응답)');
      }
      if (q.feedback) add('피드백', q.feedback);
      if (q.model_answer) add('이렇게 답하면', q.model_answer, true);
      const ev = (q.evidence || []).filter((e) => e && e.file_name);
      if (ev.length) add('근거', ev.map((e) => `${e.file_name} ${locatorLabel(e.locator)}`).join(' · '));
      return h('div', { class: 'rp-q' },
        h('div', { class: 'rp-qh' }, h('span', { class: 'qn', text: `Q${q.no ?? ''}` }), h('b', { text: q.title || '' }),
          h('span', { class: 'who', text: `${jName(q.judge_key)} · ${itemName(q.item_key)}` }),
          h('span', { class: 'sc' }, ...INDICATORS.map(([k]) => { const v = q.avg?.[k]; return h('i', { class: v !== null && v !== undefined && v < LOW_SCORE ? 'lo' : '', text: `${IND_NAME[k]} ${fmtScore(v)}` }); }))),
        dl);
    });

    // 6 다음 연습에서 집중할 곳
    const focus = [];
    let cell = null;
    for (const r of named.filter((x) => x.question_count)) for (const [k] of INDICATORS) { const v = r[k]; if (v !== null && v !== undefined && (!cell || v < cell.v)) cell = { item: r.name, k, v }; }
    if (cell) focus.push([`${cell.item} ${IND_NAME[cell.k]} 보완`, `가장 낮음(${cell.v}점) · 근거 자료와 숫자 미리 준비`]);
    for (const q of worst.slice(0, 2)) { const lk = lowest(q.avg); focus.push([`'${q.title}' 답변 다시 정리`, lk ? `${IND_NAME[lk]} ${fmtScore(q.avg[lk])}점` : null]); }
    const weakJudge = [...jr].filter((j) => j.avg !== null && j.avg !== undefined).sort((a, b) => a.avg - b.avg)[0];
    if (weakJudge) { const nm = weakJudge.name || jName(weakJudge.judge_key); focus.push([`${nm}${eul(nm)} '공격'으로 두고 다시 연습`, `받은 평균 ${weakJudge.avg}점으로 가장 낮음`]); }

    const sec = (n, title, small, ...body) => h('section', null, h('h2', null, h('i', { text: String(n) }), title, small ? ' ' : null, small ? h('small', { text: small }) : null), ...body);
    const page = h('article', { class: 'rp' },
      h('header', { class: 'rp-hd' }, h('div', null, h('p', { class: 'rp-kind', text: 'PTSD 회차 보고서' }), h('h1', { text: p.title }), h('p', { class: 'rp-sub', text: `${MODE[kind].long} ${no}회차` })), meta),
      sec(1, '이번 회차 점수', null, top, boxes),
      sec(2, 'RFP 평가 항목별 점수', '배점 순 · 예상 득점 = 지표 평균 ÷ 10 × 배점', itemTable),
      sec(3, '심사위원별 결과', null, judgeTable),
      sec(4, '답변 습관', null, habits),
      h('section', { class: 'rp-qs' }, h('h2', null, h('i', { text: '5' }), '질문별 기록 ', h('small', { text: `이번 회차 질문 ${nq}개 전부 · 점수 낮은 순 · 피드백은 질문마다 1개` })),
        ...(qCards.length ? qCards : [h('p', { class: 'mut', text: '답변한 질문이 없습니다.' })])),
      sec(6, '다음 연습에서 집중할 곳', null, h('ol', { class: 'rp-todo' }, ...focus.map(([t, d]) => h('li', null, h('b', { text: t }), d ? h('small', { text: d }) : null)))),
      h('footer', { class: 'rp-ft', text: `PTSD · 제안 발표 질의응답 모의심사 - RFP 환산 점수 = 평가 항목마다 (지표 4개 평균 ÷ 10 × 배점)을 더한 값. 지표 점수는 심사위원 채점에서 최고 · 최저를 뺀 평균(10점 만점), ${LOW_SCORE}점 미만은 붉은색.` }));
    root.replaceChildren(h('div', { class: 'rp-wrap' },
      h('div', { class: 'rp-bar no-print' },
        h('button', { type: 'button', class: 'rp-btn', onclick: back }, '이전'),
        h('span', { class: 'rp-hint', text: "인쇄 창에서 '대상: PDF로 저장'" }),
        h('button', { type: 'button', class: 'rp-btn pri', onclick: () => window.print() }, 'PDF로 저장')),
      page));
  }

  (async () => {
    try {
      const [p, rep, rec] = await Promise.all([get(`/api/proposals/${enc(pid)}`), get(`/api/rounds/${enc(rid)}/report`), loadRecords(pid).catch(() => null)]);
      if (!alive) return;
      if (!rep || !rep.indicators) throw new Error('보고서가 아직 만들어지지 않았습니다.');
      draw(p, rep, rec);
    } catch (e) {
      if (!alive) return;
      root.replaceChildren(h('div', { class: 'rp-wrap' }, h('div', { class: 'rp-empty' }, `회차 보고서를 불러오지 못했습니다. ${e.message} `,
        h('a', { href: '#', onclick: (ev) => { ev.preventDefault(); back(); } }, '돌아가기'))));
    }
  })();
  return () => { alive = false; };
}
