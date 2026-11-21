// E01 보고서 생성 중 · F01 회차 결과 · F02 근거 원문
import { h, dday, ddayHot, fmtDate, korDuration, shortDur, fmtScore, deltaText, SCALE, INDICATORS, IND_SHORT, judgeShort, locatorLabel, lowKeys, lowestKey } from '../dom.js';
import { icon, svgEl } from '../components/icons.js';
import { openModal, modalHeader, toast } from '../components/modal.js';
import { api, get, blob as apiBlob, enc, IS_MOCK, ApiError } from '../api.js';
import { setReporting, loadProposals } from '../state.js';
import { navigate } from '../layout.js';
import { Player } from '../voice.js';
import { loadRecords, cached as cachedRecords, modeOf, MODE } from '../records.js';
import { startAction } from './judges.js';

const STAGES = ['답변을 글로 정리', '4개 지표로 채점', 'RFP 항목별 정리', '근거와 피드백 작성'];
const TIPS = [
  '답변은 결론부터 말하고, 제안서 쪽수와 수치를 함께 대면 설득력이 올라갑니다.',
  '한 답변은 30초~1분 안에 끝내 보세요. 길어지면 끼어들기를 부르기 쉽습니다.',
  '"제안서 41쪽 3.4절에 있습니다"처럼 쪽수·절 번호를 대면 정확성 점수가 오릅니다.',
  '끼어들기를 받으면 짧게 답한 뒤 "원래 질문으로 돌아가면"으로 마무리하세요.',
  '지적이 맞다면 먼저 인정하고, 언제까지 어떻게 보완할지 계획을 말하세요.',
  '"확인해서 말씀드리겠다"로 끝내지 말고, 확인 방법과 회신 시점까지 덧붙이세요.',
  '숫자는 단위와 기준을 함께: "98%"보다 "최근 6개월 처리 건 기준 98%"가 설득력 있습니다.',
  '질문을 한 문장으로 되짚고 답하면, 요지에서 벗어나지 않아 논리성이 지켜집니다.',
  'RFP 평가 항목의 표현을 그대로 써서 답하면 심사위원이 배점과 바로 연결합니다.',
  '모르는 내용은 추측하지 말고, 아는 범위와 확인이 필요한 부분을 나눠 말하세요.',
];

// 녹음 재생(보고서·대시보드 공용)
export const audioPlayer = new Player();
let playingBtn = null;
export async function playTurnAudio(rid, tid, btn, label) {
  if (playingBtn === btn) { audioPlayer.stop(); return; }
  audioPlayer.stop();
  const url = `/api/rounds/${enc(rid)}/turns/${enc(tid)}/audio`;
  setBtn(btn, true, label);
  playingBtn = btn;
  try {
    if (IS_MOCK) await audioPlayer.playBlob(await apiBlob('GET', url));
    else await audioPlayer.playUrl(url);
  } catch (e) {
    toast(e instanceof ApiError && e.status === 404 ? '녹음 파일이 없습니다.' : '녹음을 재생하지 못했습니다.', { iconName: 'warn' });
  } finally {
    if (playingBtn === btn) playingBtn = null;
    setBtn(btn, false, label);
  }
}
function setBtn(btn, on, label) {
  btn.classList.toggle('on', on);
  btn.setAttribute('aria-pressed', String(on));
  if (label !== undefined) btn.replaceChildren(icon(on ? 'stop' : 'play', 11), label ? (on ? '정지' : label) : '');
}
function playBtn(rid, tid, label) {
  const b = h('button', { type: 'button', class: 'play', 'aria-label': label ? `녹음 ${label}` : '답변 녹음 듣기', 'aria-pressed': 'false' }, icon('play', 11), label || '');
  if (!tid) { b.disabled = true; b.title = '녹음 없음'; }
  b.addEventListener('click', (e) => { e.stopPropagation(); playTurnAudio(rid, tid, b, label); });
  return b;
}

export function renderReport(main, pid, rid) {
  let alive = true, pollTimer = 0, tipTimer = 0;
  let proposal = null, round = null;
  main.append(h('div', { class: 'emp' }, h('i', { class: 'spin' }), h('p', { text: '보고서를 불러오고 있습니다' })));

  function header(sub, right, kind = null) {
    const ddText = proposal ? dday(proposal.d_day) : null;
    return h('div', { class: 'mh' },
      h('div', { style: 'min-width:0' }, h('h1', null, h('span', { class: 'ttl', text: proposal?.title || '' }), ddText ? h('span', { class: `bdg${ddayHot(proposal.d_day) ? ' bad' : ''}`, text: ddText }) : null),
        h('p', null, kind ? h('span', { class: `mdb ${kind}`, text: MODE[kind].label }) : null, sub)),
      right ? h('div', { class: 'mhr' }, ...right) : null);
  }

  function roundMeta(r, rep) {
    const no = rep?.round_no ?? r?.round_no ?? r?.state?.round_no;
    const date = fmtDate(rep?.date || r?.started_at || r?.state?.started_at);
    const dur = rep?.duration_sec ?? r?.duration_sec ?? r?.state?.duration_sec;
    return { no, date, dur };
  }

  async function load() {
    try {
      [proposal, round] = await Promise.all([
        get(`/api/proposals/${enc(pid)}`).catch(() => null),
        get(`/api/rounds/${enc(rid)}`).catch((e) => (e.status === 404 ? null : Promise.reject(e))),
        loadRecords(pid).catch(() => null), // 모드별 회차 번호(연습 3회차 등)
      ]);
    } catch (e) { return fail(e); }
    if (!alive) return;
    document.title = `${proposal?.title || '보고서'} · PTSD`;
    let res;
    try { res = await api('GET', `/api/rounds/${enc(rid)}/report`); }
    catch (e) {
      if (e.status === 404 && round && ['REPORTING', 'ENDED'].includes(round.status || round.state?.status)) return generating(round);
      if (e.status === 404 && !round) return fail(new Error('회차를 찾을 수 없습니다. 삭제되었을 수 있습니다.'));
      return fail(e);
    }
    if (!alive) return;
    if (res.status === 202) return generating(round || {}, res.body);
    setReporting(pid, null);
    renderF01(res.body);
  }

  function fail(e) {
    if (!alive) return;
    main.replaceChildren(h('div', { class: 'errbox' }, h('h2', { text: '보고서를 불러오지 못했습니다' }), h('p', { text: e.message }),
      h('div', { style: 'display:flex;gap:8px' }, h('a', { class: 'btn', href: '#/' }, '메인으로'), h('button', { type: 'button', class: 'btn pri', onclick: () => { main.replaceChildren(); load(); } }, '다시 시도'))));
  }

  // ── E01 ──
  // 팁 캐러셀: 폴링으로 화면을 다시 그려도 같은 요소를 재사용(4.5초마다, 마우스 올림·포커스 중엔 멈춤)
  let tipUI = null;
  function tipCarousel() {
    if (tipUI) return tipUI;
    let idx = 0, hold = false, fadeT = 0;
    const p = h('p', { class: 'tipx', 'aria-live': 'polite', text: TIPS[0] });
    const dots = h('div', { class: 'dots', role: 'tablist', 'aria-label': '팁' });
    const sync = () => [...dots.children].forEach((d, k) => { d.classList.toggle('on', k === idx); d.setAttribute('aria-selected', String(k === idx)); });
    const set = (i) => {
      idx = (i + TIPS.length) % TIPS.length;
      sync();
      clearTimeout(fadeT);
      p.classList.add('fade');
      fadeT = setTimeout(() => { p.textContent = TIPS[idx]; p.classList.remove('fade'); }, 220);
    };
    TIPS.forEach((_, i) => dots.append(h('button', { type: 'button', role: 'tab', class: i ? '' : 'on', 'aria-label': `팁 ${i + 1}`, 'aria-selected': String(!i), onclick: () => set(i) })));
    const wrap = h('div', { class: 'tipw' }, h('div', { class: 'tip' }, h('span', { class: 'ti' }, icon('bulb', 20)), h('div', null, h('b', { text: 'TIP' }), p)), dots);
    wrap.addEventListener('mouseenter', () => { hold = true; });
    wrap.addEventListener('mouseleave', () => { hold = wrap.contains(document.activeElement); });
    wrap.addEventListener('focusin', () => { hold = true; });
    wrap.addEventListener('focusout', (e) => { if (!wrap.contains(e.relatedTarget)) hold = wrap.matches(':hover'); });
    clearInterval(tipTimer);
    tipTimer = setInterval(() => { if (!hold && !document.hidden) set(idx + 1); }, 4500);
    tipUI = { wrap };
    return tipUI;
  }
  function generating(r, early) {
    const status = r.status || r.state?.status;
    if (status === 'REPORT_FAILED') {
      setReporting(pid, null);
      main.replaceChildren(header(metaLine(r)), h('div', { class: 'errbox' }, h('h2', { text: '보고서를 만들지 못했습니다' }), h('p', { text: r.error || r.report_error || '채점 중 문제가 생겼습니다. 관리자에게 문의해 주세요.' }), h('a', { class: 'btn', href: '#/' }, icon('home'), '메인으로')));
      return;
    }
    const progress = Math.max(0, Math.min(100, Math.round(Number(r.report_progress ?? early?.progress ?? 0))));
    const stageName = r.report_stage || early?.stage || STAGES[0];
    const eta = Number(r.eta_sec);
    setReporting(pid, { round_id: rid, progress });
    const C = 2 * Math.PI * 64;
    const ring = svgEl('svg', { width: 150, height: 150, viewBox: '0 0 150 150', 'aria-hidden': 'true' });
    ring.append(svgEl('circle', { cx: 75, cy: 75, r: 64, fill: 'none', style: 'stroke:var(--seg)', 'stroke-width': 12 }),
      svgEl('circle', { cx: 75, cy: 75, r: 64, fill: 'none', style: 'stroke:var(--pri)', 'stroke-width': 12, 'stroke-linecap': 'round', 'stroke-dasharray': `${(C * progress / 100).toFixed(1)} ${C.toFixed(1)}`, transform: 'rotate(-90 75 75)' }));
    const si = STAGES.indexOf(stageName);
    const flow = h('div', { class: 'flow', 'aria-label': '진행 단계' });
    STAGES.forEach((s, i) => {
      if (i) flow.append(h('span', { 'aria-hidden': 'true' }, icon('right', 14)));
      flow.append(h('span', { class: `chip${i === si ? ' on' : ''}`, 'aria-current': i === si ? 'step' : null, text: s }));
    });
    main.replaceChildren(
      header(metaLine(r)),
      h('div', { class: 'gen' },
        h('div', { class: 'ring', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(progress), 'aria-label': '보고서 생성 진행률' }, ring, h('b', null, String(progress), h('small', { text: '%' }))),
        h('h2', { text: '보고서를 만들고 있습니다.' }),
        h('p', { text: Number.isFinite(eta) && eta > 0 ? (eta >= 90 ? `약 ${Math.round(eta / 60)}분 남았습니다.` : '약 1분 남았습니다.') : '남은 시간을 계산하고 있습니다.' }),
        flow,
        h('div', { class: 'infobar' }, icon('info', 16), h('span', { text: '이 화면을 나가도 보고서는 계속 만들어집니다. 다 되면 제안서 카드에서 바로 볼 수 있습니다.' })),
        tipCarousel().wrap,
        h('a', { class: 'btn lg', href: '#/', style: 'margin-top:20px' }, icon('home'), '메인으로')));
    clearTimeout(pollTimer);
    pollTimer = setTimeout(poll, 2000);
  }
  function metaLine(r) {
    const m = roundMeta(r);
    return [m.no ? `${m.no}회차` : null, m.date || null, m.dur ? korDuration(m.dur) : null].filter(Boolean).join(' · ');
  }
  async function poll() {
    if (!alive) return;
    try {
      round = await get(`/api/rounds/${enc(rid)}`);
      if (!alive) return;
      const st = round.status || round.state?.status;
      if (st === 'REPORTED') {
        setReporting(pid, null);
        loadProposals();
        const rep = await get(`/api/rounds/${enc(rid)}/report`);
        if (alive) renderF01(rep);
        return;
      }
      generating(round);
    } catch (e) {
      if (!alive) return;
      pollTimer = setTimeout(poll, 4000);
    }
  }

  // ── F01 ──
  function renderF01(rep) {
    clearInterval(tipTimer); tipTimer = 0; tipUI = null;
    const judges = proposal?.judges || [];
    const jName = (k) => judges.find((j) => j.key === k)?.name || k || '';
    const items = proposal?.evaluation_items || [];
    const itemRow = (k) => (rep.item_table || []).find((r) => r.item_key === k) || items.find((i) => i.key === k);
    const itemName = (k) => (k ? (itemRow(k)?.name || k) : null);
    const m = roundMeta(round, rep);
    const counts = rep.counts || {};
    const qs = Array.isArray(rep.questions) ? rep.questions : [];
    const nextNo = Math.max(Number(proposal?.round_count) || 0, Number(m.no) || 0) + 1;
    // 11.16 시안: [실전] 1회차 결과 · 날짜 · 시간 · 질문 · 꼬리 질문 · 끼어들기 · 분야
    const recRow = cachedRecords(pid)?.rounds?.find((x) => String(x.round_id) === String(rid));
    const kind = recRow?.kind || modeOf(rep.mode_info || {});
    const no = recRow?.no ?? m.no;
    const field = rep.mode_info?.practice?.section_name || recRow?.practice || 'RFP 배점 기준';
    const sub = [no ? `${no}회차 결과` : '회차 결과', m.date, m.dur ? korDuration(m.dur) : null,
      `질문 ${counts.questions ?? qs.length}개`, `꼬리 질문 ${counts.followups ?? 0}개`, `끼어들기 ${counts.interruptions ?? 0}회`, `분야 ${field}`].filter(Boolean).join(' · ');

    // 1. 4개 지표
    // 서버 lowest_indicator를 먼저, 없으면 화면에서 계산
    const lowest = rep.lowest_indicator || lowestKey(Object.fromEntries(INDICATORS.map(([k]) => [k, rep.indicators?.[k]?.avg])));
    // 11.18 시안: 변화는 같은 모드의 직전 회차와 비교한다("연습 2회차보다 1점 높음"). 기록을 못 불러오면 서버 delta(직전 회차).
    const sameMode = (cachedRecords(pid)?.rounds || []).filter((x) => x.kind === kind && x.status === 'REPORTED' && x.indicators && Number(x.round_no) < Number(recRow?.round_no ?? m.no));
    const prevRec = recRow ? sameMode[sameMode.length - 1] || null : undefined;
    const mavg = h('div', { class: 'mavg' }, ...INDICATORS.map(([k, name]) => {
      const it = rep.indicators?.[k] || {};
      const avg = it.avg;
      const d = prevRec === undefined ? it.delta : prevRec ? Math.round(Number(avg)) - Math.round(Number(prevRec.indicators[k])) : null;
      const prevNo = prevRec === undefined ? (m.no ? m.no - 1 : null) : prevRec?.no;
      const prevLabel = prevNo ? `${prevNo}회차` : '직전 회차';
      const lo = k === lowest;
      return h('div', { class: `mv${lo ? ' lo' : ''}` },
        h('small', null, name, lo ? h('span', { class: 'bdg bad', text: '가장 낮음' }) : null),
        h('b', null, fmtScore(avg), h('span', { text: `/ ${SCALE}` })),
        d !== null && d !== undefined && Number.isFinite(Number(d)) ? (Number(d) !== 0 ? h('em', { class: Number(d) > 0 ? 'up' : 'dn', text: `${prevLabel}보다 ${Math.abs(Math.round(Number(d)))}점 ${Number(d) > 0 ? '높음' : '낮음'}` })
          : h('em', { class: 'mut', text: `${prevLabel}와 같음` }))
          : h('em', { class: 'mut', text: '첫 보고서라 비교할 회차가 없습니다.' }),
        h('div', { class: 'pb' }, h('i', { style: `width:${avg ? Math.min(100, Math.round((Number(avg) / SCALE) * 100)) : 0}%` })));
    }));
    const card1 = h('section', { class: 'card' },
      h('div', { class: 'ct' }, h('span', { class: 'num', text: '1' }), h('b', { text: '4개 지표 평균' }), h('span', { text: `질문 ${counts.questions ?? qs.length}개 · 심사위원 ${judges.length || 5}명` })), mavg,
      Number(rep.scale_converted_from) === 5 ? h('p', { class: 'mut', style: 'font-size:12px;margin-top:8px', text: '이전 5점 척도 기록을 10점으로 환산해 표시합니다.' }) : null);

    // 2. RFP 항목별 약점
    // 10점 정수 구간: 4 이하 진한 빨강 · 5 연한 빨강 · 6~7 보통 · 8 이상 초록(옛 5점 구간 ×2)
    const heat = (v) => { if (v === null || v === undefined) return 'na'; const n = Math.round(Number(v)); return n <= 4 ? 'h1' : n === 5 ? 'h2' : n <= 7 ? 'h3' : 'h4'; };
    const rows = (rep.item_table || []).map((r) => h('tr', null,
      h('td', { class: 'it' }, r.name || '항목 외', r.item_key ? h('small', { text: [r.points !== null && r.points !== undefined ? `${r.points}점` : null, r.judge_name].filter(Boolean).join(' · ') }) : null),
      h('td', { class: 'qc', text: `${r.question_count ?? 0}개` }),
      ...INDICATORS.map(([k]) => h('td', { class: heat(r[k]), text: fmtScore(r[k]) }))));
    const card2 = h('section', { class: 'card', style: 'margin-top:16px' },
      h('div', { class: 'ct' }, h('span', { class: 'num', text: '2' }), h('b', { text: 'RFP 항목별 약점' })),
      rows.length ? h('div', { class: 'tw' }, h('table', { class: 'hm' },
        h('thead', null, h('tr', null, h('th', { text: 'RFP 평가 항목' }), h('th', { text: '질문' }), ...INDICATORS.map(([, n]) => h('th', { text: n })))),
        h('tbody', null, ...rows))) : h('p', { class: 'mut', text: '항목별로 정리할 질문이 없습니다.' }),
      rep.weakest_note ? h('div', { class: 'wkb' }, icon('warn', 15), weakNote(rep.weakest_note, (rep.item_table || []).map((r) => r.name))) : null);

    // 3. 질문 상세
    const ctxQ = { rid, pid, jName, itemName, judges, items, itemRow };
    const first = qs[0];
    const rest = qs.slice(1);
    void nextNo;
    const nodes = [header(sub, [
      // 11.18 시안: 'N회차 보고서' = A4 회차 보고서(#/p/:id/report/:rid/pdf), 거기서 인쇄(PDF 저장)
      h('button', { type: 'button', class: 'btn', onclick: () => navigate(`#/p/${enc(pid)}/report/${enc(rid)}/pdf`) }, icon('download'), `${no ? `${no}회차 ` : ''}보고서`),
      proposal?.status === 'READY' ? startAction(proposal, { cls: 'btn pri' }) : null,
    ].filter(Boolean), kind), card1, card2, factSummaryCard(rep),
    h('div', { class: 'qsh' }, h('h2', { text: `질문 ${qs.length}개 · 낮은 점수 순` }), h('span', { text: `꼬리 질문 ${counts.followups ?? 0}개 · 끼어들기 ${counts.interruptions ?? 0}회` }))];
    if (first) nodes.push(h('section', { class: 'card' }, questionHead(first, ctxQ), thread(first, ctxQ)));
    else nodes.push(h('div', { class: 'card' }, h('p', { class: 'mut', text: '답변한 질문이 없습니다.' })));
    if (rest.length) {
      nodes.push(h('section', { class: 'card', style: 'margin-top:16px' },
        h('div', { class: 'ct' }, h('b', { text: `나머지 질문 ${rest.length}개` })),
        ...rest.map((q) => questionRow(q, ctxQ))));
    }
    main.replaceChildren(...nodes.filter(Boolean));
    main.dataset.printable = 'report';
  }

  load();
  return () => { alive = false; clearTimeout(pollTimer); clearInterval(tipTimer); audioPlayer.stop(); delete main.dataset.printable; };
}

function weakNote(note, names) {
  note = /[.!?]$/.test(String(note).trim()) ? String(note).trim() : `${String(note).trim()}.`; // 11.18 시안: 문장 끝 마침표
  const name = names.filter(Boolean).sort((a, b) => b.length - a.length).find((n) => note.startsWith(n));
  if (!name) return h('span', { text: note });
  return h('span', null, h('b', { text: name }), note.slice(name.length));
}

function avgOf(q) {
  const out = {};
  for (const [k] of INDICATORS) out[k] = q.avg?.[k] ?? q.scores?.[k]?.avg ?? null;
  return out;
}

function sc4(q) {
  const a = avgOf(q);
  const lows = lowKeys(a);
  return h('div', { class: 'sc4' }, ...INDICATORS.map(([k]) => h('span', { class: a[k] === null ? 'na' : lows.has(k) ? 'lo' : '', text: `${IND_SHORT[k]} ${fmtScore(a[k])}` })));
}

function itemTag(q, c) {
  const n = c.itemName(q.item_key);
  return n ? h('span', { class: 'chip', text: n }) : h('span', { class: 'bdg', text: '항목 외' });
}

function questionHead(q, c) {
  return h('div', { class: 'qh' },
    h('span', { class: 'qn', text: `Q${q.no ?? ''}` }), h('b', { text: q.title || firstQuestionText(q) }),
    h('span', { class: 'qby', text: c.jName(q.judge_key) }), itemTag(q, c), sc4(q));
}
const firstQuestionText = (q) => (q.thread || []).find((t) => t.kind !== 'ANSWER')?.text || '';

function thread(q, c) {
  const steps = [];
  let n = 0;
  const step = (cls, title, extra, body) => h('div', { class: `st ${cls}` }, h('span', { class: 'stn', text: String(++n) }),
    h('div', { class: 'stb' }, h('div', { class: 'sth' }, h('b', { text: title }), ...(extra || [])), ...[].concat(body)));
  for (const t of q.thread || []) {
    if (t.kind === 'ANSWER') {
      steps.push(step('a', '내 답변', [t.turn_id ? playBtnFor(c.rid, t.turn_id, `듣기 ${shortDur(t.duration_sec)}`) : null], h('p', { text: t.text || '(무응답)' })));
    } else {
      const label = t.kind === 'INTERRUPTION' ? '끼어들기' : t.kind === 'FOLLOWUP' ? '꼬리 질문' : '질문';
      const extra = [];
      if (t.kind === 'INTERRUPTION') {
        const j = c.judges.find((x) => x.key === t.judge_key);
        const itemKey = t.item_key || j?.item_keys?.[0];
        const nm = c.itemName(itemKey);
        if (nm) extra.push(h('span', { class: 'chip', text: nm }));
      }
      const body = [];
      if (t.reason || t.interrupt_reason) body.push(h('div', { class: 'why' }, h('b', { text: '끼어든 사유' }), h('span', { text: t.reason || t.interrupt_reason })));
      body.push(h('p', { text: t.text }));
      steps.push(step('q', `${label} · ${c.jName(t.judge_key)}`, extra, body));
    }
  }
  // 지표 점수
  const keys = c.judges.length ? c.judges.map((j) => j.key) : ['J1', 'J2', 'J3', 'J4', 'J5'];
  const prot = new Set(Object.values(q.scores || {}).flatMap((s) => s?.protected || []));
  const lows = lowKeys(avgOf(q));
  const table = h('div', { class: 'tw' }, h('table', { class: 'sct' },
    h('thead', null, h('tr', null, h('th', { text: '지표' }),
      ...keys.map((k) => h('th', { class: prot.has(k) ? 'me' : '', title: prot.has(k) ? '이 질문 분야 전문가(점수 절사 안 함)' : null, text: judgeShort(c.jName(k)) })),
      h('th', { text: '평균' }), h('th', { text: '이유' }))),
    h('tbody', null, ...INDICATORS.map(([k, name]) => {
      const s = q.scores?.[k] || {};
      const ex = new Set(s.excluded || []);
      return h('tr', { class: lows.has(k) ? 'lo' : '' }, h('td', { text: name }),
        ...keys.map((jk) => { const v = s.by_judge?.[jk]; return h('td', null, v === undefined || v === null ? '—' : ex.has(jk) ? h('s', { title: '최고·최저 절사', text: fmtScore(v) }) : fmtScore(v)); }),
        h('td', { class: 'ag', text: fmtScore(s.avg ?? q.avg?.[k]) }), h('td', { text: s.reason || '' }));
    }))));
  steps.push(step('s', '지표 점수', [], table));
  // 판단 근거
  const ev = Array.isArray(q.evidence) ? q.evidence : [];
  if (ev.length) {
    steps.push(step('r', '판단 근거', [], ev.map((e) => h('div', { class: 'refc' },
      h('div', { class: 'rfh' }, icon('file', 15), h('b', { text: e.file_name || '' }), h('span', { text: [locatorLabel(e.locator), e.section].filter(Boolean).join(' · ') }),
        e.file_id ? h('button', { type: 'button', class: 'lk', onclick: () => openEvidence(c, q, e) }, '원본 보기', icon('ext', 13)) : null),
      e.quote ? quoteEl(e.quote) : null))));
  }
  // 말씀하신 내용 확인(답변 속 주장 ↔ 원문). 옛 보고서(claim_checks 없음)는 숨김
  const claims = Array.isArray(q.claim_checks) ? q.claim_checks : [];
  if (claims.length) {
    steps.push(step('c', '말씀하신 내용 확인', [claimSummaryText(q.claim_summary, claims)], claims.map((cl) => {
      const v = CLAIM[cl.verdict] || CLAIM.UNCLEAR;
      const ev = cl.evidence && cl.evidence.file_id ? cl.evidence : null;
      return h('div', { class: `clm ${v.cls}` },
        h('div', { class: 'clmh' }, h('span', { class: `bdg ${v.cls}`, text: v.label }), h('b', { text: cl.claim || '' }),
          ev ? h('button', { type: 'button', class: 'lk', onclick: () => openEvidenceModal(c.pid, ev, [`Q${q.no ?? ''} 주장 확인`]) }, '원본 보기', icon('ext', 13)) : null),
        cl.reason ? h('p', { text: cl.reason }) : null,
        ev ? h('p', { class: 'clmq', text: [ev.file_name, locatorLabel(ev.label || ev.locator), ev.section].filter(Boolean).join(' · ') }) : null,
        ev && ev.quote ? quoteEl(ev.quote, 'clmq') : null);
    })));
  }
  // 피드백
  if (q.feedback || q.model_answer) {
    steps.push(step('f', '피드백', [], [
      q.feedback ? h('p', { text: q.feedback }) : null,
      q.model_answer ? h('div', { class: 'better' }, h('b', { text: '이렇게 답하면 좋습니다.' }), h('p', { text: q.model_answer })) : null,
    ].filter(Boolean)));
  }
  const panel = gapPanel(q, c);
  return panel ? h('div', null, panel, h('div', { class: 'sts' }, ...steps)) : h('div', { class: 'sts' }, ...steps);
}

// 긴 인용문(서버가 문단 전체를 주는 경우): 3줄로 접고 "더 보기"
export function quoteEl(text, cls = '') {
  const t = `"${String(text || '').replace(/^"|"$/g, '')}"`;
  const p = h('p', { class: `qt clamp ${cls}`.trim(), text: t });
  if (t.length <= 140) { p.classList.remove('clamp'); return p; }
  const btn = h('button', { type: 'button', class: 'qtm', 'aria-expanded': 'false', text: '더 보기' });
  btn.addEventListener('click', (e) => { e.stopPropagation(); const open = p.classList.toggle('clamp') === false; btn.textContent = open ? '접기' : '더 보기'; btn.setAttribute('aria-expanded', String(open)); });
  return h('div', { class: 'qtw' }, p, btn);
}

const CLAIM = {
  SUPPORTED: { label: '일치', cls: 'ok' },
  CONTRADICTED: { label: '원문과 다름', cls: 'bad' },
  NOT_FOUND: { label: '원문에 없음', cls: 'warn' },
  UNCLEAR: { label: '판단 보류', cls: 'mu' },
};
const GAP_STATUS = {
  ADDRESSED: ['충족', 'ok'], PARTIAL: ['부분 충족', 'warn'], CONTRADICTED: ['불일치', 'bad'], MISSING: ['누락', 'bad'], UNVERIFIABLE: ['확인 불가', 'mu'],
  RESOLVED: ['해명됨', 'ok'], UNRESOLVED: ['해명 부족', 'bad'],
};
function claimSummaryText(sum, claims) {
  const cnt = sum || claims.reduce((a, x) => { const k = { SUPPORTED: 'supported', CONTRADICTED: 'contradicted', NOT_FOUND: 'not_found', UNCLEAR: 'unclear' }[x.verdict] || 'unclear'; a[k] = (a[k] || 0) + 1; return a; }, {});
  const parts = [['supported', '일치'], ['contradicted', '원문과 다름'], ['not_found', '원문에 없음'], ['unclear', '판단 보류']].filter(([k]) => cnt[k]).map(([k, l]) => `${l} ${cnt[k]}`);
  return h('span', { class: 'mut', style: 'font-size:12px', text: parts.join(' · ') });
}
function refBox(pid, title, refs, chip) {
  const list = (Array.isArray(refs) ? refs : refs ? [refs] : []).filter(Boolean);
  return h('div', { class: 'gpc' }, h('b', { class: 'gpt', text: title }),
    ...(list.length ? list.map((ref) => h('div', { class: 'gpr' },
      h('div', { class: 'rfh' }, icon('file', 14), h('b', { text: ref.file_name || '' }), h('span', { text: [locatorLabel(ref.label || ref.locator), ref.section].filter(Boolean).join(' · ') }),
        ref.file_id ? h('button', { type: 'button', class: 'lk', onclick: () => openEvidenceModal(pid, ref, [chip]) }, '원본 보기', icon('ext', 13)) : null),
      ref.quote ? quoteEl(ref.quote) : null))
      : [h('p', { class: 'mut', text: '해당 내용을 찾지 못했습니다.' })]));
}
// RFP-제안서 불일치(지적) 질문이면 스레드 위에 'RFP 요구 | 제안서 내용'을 나란히
function gapPanel(q, c) {
  const g = q.gap;
  if (!g || typeof g !== 'object') return null;
  const [label, cls] = GAP_STATUS[g.status] || [g.status || '', 'mu'];
  return h('div', { class: 'gap' },
    h('div', { class: 'gaph' }, h('b', { text: 'RFP 요구 | 제안서 내용' }), label ? h('span', { class: `bdg ${cls}`, text: label }) : null, g.requirement ? h('span', { class: 'gapq', text: g.requirement }) : null),
    g.reason ? h('p', { class: 'gapr', text: g.reason }) : null,
    h('div', { class: 'gpg' }, refBox(c.pid, 'RFP 요구', g.rfp, 'RFP 요구'), refBox(c.pid, '제안서 내용', g.proposal, '제안서 내용')));
}
// 'RFP 항목별 약점' 옆 요약: 말씀하신 내용 확인 + 지적 질문 해명 여부
function factSummaryCard(rep) {
  const cs = rep.claim_summary, gs = rep.gap_summary, gf = Array.isArray(rep.gap_findings) ? rep.gap_findings.filter(Boolean) : [];
  const rows = [];
  if (cs && ['supported', 'contradicted', 'not_found', 'unclear'].some((k) => cs[k])) {
    rows.push(h('div', { class: 'fsr' }, h('b', { text: '말씀하신 내용 확인' }),
      ...[['supported', '일치', 'ok'], ['contradicted', '원문과 다름', 'bad'], ['not_found', '원문에 없음', 'warn'], ['unclear', '판단 보류', 'mu']].map(([k, l, cls]) => h('span', { class: `bdg ${cs[k] ? cls : 'mu'}`, text: `${l} ${cs[k] || 0}` }))));
  }
  if (gs && gs.asked) {
    rows.push(h('div', { class: 'fsr' }, h('b', { text: `RFP-제안서 불일치 질문 ${gs.asked}개` }),
      h('span', { class: 'bdg ok', text: `해명됨 ${gs.resolved || 0}` }), h('span', { class: `bdg ${gs.unresolved ? 'bad' : 'mu'}`, text: `해명 부족 ${gs.unresolved || 0}` })));
  }
  if (gf.length) rows.push(h('ul', { class: 'fsl' }, ...gf.slice(0, 6).map((t) => h('li', { text: t }))));
  if (!rows.length) return null;
  return h('section', { class: 'card fsc', style: 'margin-top:16px' }, h('div', { class: 'ct' }, h('b', { text: '답변 사실 확인' }), h('span', { text: '답변 속 주장과 RFP-제안서 불일치를 원문과 대조했습니다' })), ...rows);
}
function playBtnFor(rid, tid, label) { return playBtn(rid, tid, label); }

function questionRow(q, c) {
  const firstAnswer = (q.thread || []).find((t) => t.kind === 'ANSWER' && t.turn_id);
  const detail = h('div', { class: 'qd', hidden: true });
  const wrap = h('div', { class: 'qrw' });
  const ex = h('button', { type: 'button', class: 'ex', 'aria-expanded': 'false', 'aria-label': `Q${q.no} 자세히 보기` }, icon('down', 16));
  const sub = q.followup_count ? `꼬리 질문 ${q.followup_count}` : q.interruption_count ? `끼어들기 ${q.interruption_count}` : null;
  const row = h('div', { class: 'qr' },
    h('span', { class: 'qn', text: `Q${q.no ?? ''}` }), h('span', { class: 'qw', text: c.jName(q.judge_key) }),
    h('p', { text: firstQuestionText(q) || q.title || '' }),
    q.claim_summary?.contradicted > 0 ? h('span', { class: 'cdot', title: `원문과 다른 주장 ${q.claim_summary.contradicted}건`, 'aria-label': `원문과 다른 주장 ${q.claim_summary.contradicted}건`, text: String(q.claim_summary.contradicted) }) : null,
    q.gap ? h('span', { class: 'bdg mu', title: 'RFP-제안서 불일치 지적 질문', text: '지적' }) : null,
    itemTag(q, c), sub ? h('span', { class: 'sub', text: sub }) : null, sc4(q),
    playBtn(c.rid, firstAnswer?.turn_id, ''), ex);
  ex.addEventListener('click', () => {
    const open = detail.hidden;
    if (open && !detail.childElementCount) detail.append(thread(q, c));
    detail.hidden = !open;
    wrap.classList.toggle('open', open);
    ex.setAttribute('aria-expanded', String(open));
  });
  wrap.append(row, detail);
  return wrap;
}

// F02
function openEvidence(c, q, e) {
  const it = q.item_key ? c.itemRow(q.item_key) : null;
  const chips = [];
  if (it) chips.push(`RFP · ${it.name}${it.points !== null && it.points !== undefined ? ` (${it.points}점)` : ''}`);
  chips.push(`Q${q.no ?? ''} 근거`);
  openEvidenceModal(c.pid, e, chips);
}
// F02 근거 원문 모달(시작 화면 RFP 점검 카드에서도 재사용). ref = {file_id, file_name, locator, section, quote}
export function openEvidenceModal(pid, e, chipTexts = []) {
  const body = h('div', { class: 'src' }, h('div', { class: 'pg', style: 'text-align:center' }, h('i', { class: 'spin' })));
  const loc = e.label || e.locator;
  const title = `${e.file_name || '근거 파일'}${loc ? ` · ${locatorLabel(loc)}` : ''}`;
  const m = openModal({
    width: 660, label: title,
    content: (mm) => [
      modalHeader(title, '근거 원문', 'file', () => mm.close()),
      body,
      h('div', { class: 'mft' }, h('span', { class: 'h' }), h('button', { type: 'button', class: 'btn', onclick: () => mm.close() }, '닫기')),
    ],
  });
  const qs = new URLSearchParams({ file_id: e.file_id || '', locator: e.locator || '', quote: e.quote || '' });
  get(`/api/proposals/${enc(pid)}/evidence?${qs}`).then((d) => {
    if (m.closed) return;
    const text = String(d.text || '');
    let hl = d.highlight && Number.isFinite(d.highlight.start) ? d.highlight : null;
    if (!hl && e.quote) { const i = text.indexOf(String(e.quote)); if (i >= 0) hl = { start: i, end: i + String(e.quote).length }; }
    const pg = h('div', { class: 'pg' });
    if (d.section || e.section) pg.append(h('h4', { text: d.section || e.section }));
    if (hl && hl.end > hl.start) pg.append(text.slice(0, hl.start), h('mark', { text: text.slice(hl.start, hl.end) }), text.slice(hl.end));
    else pg.append(text || '원문을 찾지 못했습니다.');
    if (d.page_no) pg.append(h('span', { class: 'pgn', text: d.page_count ? `${d.page_no} / ${d.page_count}` : String(d.page_no) }));
    const chips = h('div', { style: 'display:flex;gap:6px;margin-top:12px;flex-wrap:wrap' });
    chipTexts.forEach((t, i) => chips.append(h('span', { class: i === chipTexts.length - 1 ? 'bdg' : 'chip', text: t })));
    body.replaceChildren(pg, chips);
    pg.querySelector('mark')?.scrollIntoView({ block: 'center' });
  }).catch((err) => {
    if (m.closed) return;
    body.replaceChildren(h('div', { class: 'badbar' }, icon('warn', 16), h('span', { text: `원문을 불러오지 못했습니다. ${err.message}` })),
      e.quote ? h('div', { class: 'pg', style: 'margin-top:12px' }, h('mark', { text: e.quote })) : null);
  });
}
