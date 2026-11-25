// E01 보고서 생성 중 · F01 회차 결과 · F02 근거 원문
import { h, dday, ddayHot, fmtDate, korDuration, shortDur, fmtScore, fmtRfp, SCALE, LOW_SCORE, INDICATORS, IND_NAME, IND_SHORT, judgeShort, locatorLabel, lowKeys, lowestKey, parseDate } from '../dom.js';
import { icon, svgEl } from '../components/icons.js';
import { openModal, modalHeader, toast } from '../components/modal.js';
import { openRubric, rubricText } from '../components/rubric.js';
import { api, get, put, blob as apiBlob, enc, IS_MOCK, ApiError } from '../api.js';
import { selectBox } from '../components/select.js';
import { setReporting, loadProposals } from '../state.js';
import { navigate } from '../layout.js';
import { Player } from '../voice.js';
import { loadRecords, cached as cachedRecords, modeOf, MODE } from '../records.js';
import { startAction } from './judges.js';

// v6 시안: 보고서를 만드는 동안 보여 주는 '보고서 활용 TIP'(시안 문구 그대로)
const TIPS = [
  "4개 지표 중 점수가 가장 낮은 지표부터\n확인해 보세요.",
  "정확성은 답변의 사실이 RFP · 제안서와 맞는지 봅니다.\n자료로 확인할 수 없는 내용을 단정하지 않았는지 확인해 보세요.",
  "논리성은 전제와 이유가 결론까지 이어지는지 봅니다.\n결론으로 가는 중간 연결이 빠지지 않았는지 확인해 보세요.",
  "설득력은 질문이 묻는 핵심에 직접 답했는지 봅니다.\n근거를 들었다면 그 근거가 왜 중요한지도 말했는지 확인해 보세요.",
  "대응태도는 존중 · 우려 인정 · 한계 인정을 봅니다.\n모르는 부분은 인정하고 확인할 방법을 말했는지 확인해 보세요.",
  "대시보드에서 지난 회차 점수와\n함께 비교해 보세요.",
  "질문마다 내 답변과 모범 답안을 나란히 보세요.\n빠진 내용이 한눈에 보입니다.",
  "같은 피드백이 여러 질문에 반복되면\n그 부분부터 고쳐 보세요.",
  "판단 근거의 \"원문 보기\"를 누르면\n제안서의 해당 쪽과 문장을 볼 수 있습니다.",
  "꼬리질문이 붙은 질문은\n처음 답변에 빠진 내용이 없었는지 확인해 보세요.",
  "끼어들기를 받은 답변은\n핵심이 앞부분에 나왔는지 확인해 보세요.",
  "녹음을 다시 들어 보세요.\n글로 읽을 때와 들을 때 고칠 점이 다르게 보입니다.",
  "다시 연습하고 싶은 질문은 북마크해 두세요.\n대시보드에서 모아 볼 수 있습니다.",
  "대시보드에서 질문마다\n평가를 남겨 보세요.",
  "약한 분야만 골라 연습 모드로 다시 해 보세요.\n심사위원 설정에서 그 분야 위원만 고를 수 있습니다.",
  "회차 보고서는 대시보드에서\nPDF로도 저장할 수 있습니다."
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
  let qSort = 'low';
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
    const wrap = h('div', { class: 'tipw' }, h('div', { class: 'tip' }, h('span', { class: 'ti' }, icon('bulb', 20)), h('div', null, h('b', { text: '보고서 활용 TIP' }), p)), dots);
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
    const eta = Number(r.eta_sec);
    setReporting(pid, { round_id: rid, progress });
    const C = 2 * Math.PI * 64;
    const ring = svgEl('svg', { width: 150, height: 150, viewBox: '0 0 150 150', 'aria-hidden': 'true' });
    ring.append(svgEl('circle', { cx: 75, cy: 75, r: 64, fill: 'none', style: 'stroke:var(--seg)', 'stroke-width': 12 }),
      svgEl('circle', { cx: 75, cy: 75, r: 64, fill: 'none', style: 'stroke:var(--pri)', 'stroke-width': 12, 'stroke-linecap': 'round', 'stroke-dasharray': `${(C * progress / 100).toFixed(1)} ${C.toFixed(1)}`, transform: 'rotate(-90 75 75)' }));
    main.replaceChildren(
      header(metaLine(r)),
      h('div', { class: 'gen' },
        h('div', { class: 'ring', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': String(progress), 'aria-label': '보고서 생성 진행률' }, ring, h('b', null, String(progress), h('small', { text: '%' }))),
        h('h2', { text: '보고서를 만들고 있습니다.' }),
        h('p', { text: Number.isFinite(eta) && eta > 0 ? (eta >= 90 ? `약 ${Math.round(eta / 60)}분 남았습니다.` : '약 1분 남았습니다.') : '남은 시간을 계산하고 있습니다.' }),
        h('div', { class: 'infobar' }, icon('info', 16), h('span', { text: '화면을 나가도 보고서는 계속 만들어집니다. 분석이 완료되면 대시보드에서 확인할 수 있습니다.' })),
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
    // v5 시안: [실전] 2회차 결과 · 2026.11.23 10:00
    const recRow = cachedRecords(pid)?.rounds?.find((x) => String(x.round_id) === String(rid));
    const kind = recRow?.kind || modeOf(rep.mode_info || {});
    const no = recRow?.no ?? m.no;
    const startedRaw = rep?.date || round?.started_at || round?.state?.started_at;
    const sd = parseDate(startedRaw);
    const when = sd ? `20${fmtDate(startedRaw)}${/T\d|:\d/.test(String(startedRaw)) ? ` ${String(sd.getHours()).padStart(2, '0')}:${String(sd.getMinutes()).padStart(2, '0')}` : ''}` : '';
    const sub = [no ? `${no}회차 결과` : '회차 결과', when].filter(Boolean).join(' · ');

    // 1. 이번 회차 점수(10점 만점 · ▲▼ 직전 회차와 비교) — 같은 모드의 직전 회차(기록을 못 불러오면 서버 delta)
    const lowest = rep.lowest_indicator || lowestKey(Object.fromEntries(INDICATORS.map(([k]) => [k, rep.indicators?.[k]?.avg])));
    const sameMode = (cachedRecords(pid)?.rounds || []).filter((x) => x.kind === kind && x.status === 'REPORTED' && x.indicators && Number(x.round_no) < Number(recRow?.round_no ?? m.no));
    const prevRec = recRow ? sameMode[sameMode.length - 1] || null : undefined;
    const tiles = h('div', { class: 'v5s' }, ...INDICATORS.map(([k, name], mi) => {
      const avg = rep.indicators?.[k]?.avg;
      const d = prevRec === undefined ? rep.indicators?.[k]?.delta : prevRec ? Math.round(Number(avg)) - Math.round(Number(prevRec.indicators[k])) : null;
      const dn = d === null || d === undefined || !Number.isFinite(Number(d)) ? 0 : Math.round(Number(d));
      // v6 시안: 칸을 누르면 그 지표의 채점 기준(1~10점)을 연다
      return h('button', { type: 'button', class: `v5t${k === lowest ? ' lo' : ''}`, title: `${name} 채점 기준 보기`, onclick: () => openRubric(mi, avg) }, h('span', { text: name }), h('b', { text: fmtScore(avg) }),
        h('em', { class: dn > 0 ? 'up' : dn < 0 ? 'dn' : '', text: dn > 0 ? `▲ ${dn}` : dn < 0 ? `▼ ${-dn}` : '-' }));
    }));
    // RFP 평가 항목 | 배점 | 질문 | 점수(4개 지표 평균) | 가장 낮은 지표
    const heat = (v) => { if (v === null || v === undefined) return 'na'; const n = Number(v); return n < 5 ? 'h1' : n < LOW_SCORE ? 'h2' : n < 8 ? 'h3' : 'h4'; };
    const rowAvg = (r) => { const vals = INDICATORS.map(([k]) => r[k]).filter((v) => v !== null && v !== undefined).map(Number); return vals.length ? vals.reduce((a, b) => a + b, 0) / vals.length : null; };
    const rowLow = (r) => { const vals = INDICATORS.filter(([k]) => r[k] !== null && r[k] !== undefined); if (!vals.length) return null; const [k] = vals.reduce((a, b) => (Number(r[b[0]]) < Number(r[a[0]]) ? b : a)); return [k, Number(r[k])]; };
    const rows = (rep.item_table || []).map((r) => {
      const a = rowAvg(r), lo = rowLow(r);
      return h('tr', null,
        h('td', { class: 'it', text: r.name || '항목 외' }),
        h('td', { class: 'qc', text: r.points !== null && r.points !== undefined ? `${r.points}점` : '-' }),
        h('td', { class: 'qc', text: `${r.question_count ?? 0}개` }),
        h('td', { class: 'sc' }, a === null ? '-' : h('span', { class: `v5h ${heat(a)}`, text: fmtRfp(a) })),
        h('td', { class: `qc${lo && lo[1] < LOW_SCORE ? ' bad' : ''}`, text: lo ? `${Math.round(lo[1])} (${IND_NAME[lo[0]]})` : '-' }));
    });
    const card1 = h('section', { class: 'card' },
      h('div', { class: 'ct' }, h('b', { text: '이번 회차 점수' }), h('span', { class: 'ctr', text: `${SCALE}점 만점 · ▲▼ 직전 회차와 비교` })), tiles,
      rows.length ? h('div', { class: 'tw' }, h('table', { class: 'hm v5rt' },
        h('thead', null, h('tr', null, h('th', { text: 'RFP 평가 항목' }), h('th', { text: '배점' }), h('th', { text: '질문' }), h('th', { text: '점수' }), h('th', { text: '가장 낮은 지표' }))),
        h('tbody', null, ...rows))) : h('p', { class: 'mut', text: '항목별로 정리할 질문이 없습니다.' }),
      rep.weakest_note ? h('div', { class: 'wkb' }, icon('warn', 15), weakNote(rep.weakest_note, (rep.item_table || []).map((r) => r.name))) : null,
      Number(rep.scale_converted_from) === 5 ? h('p', { class: 'mut', style: 'font-size:12px;margin-top:8px', text: '이전 5점 척도 기록을 10점으로 환산해 표시합니다.' }) : null);

    // 2. 질문 목록(낮은 점수 순 / 질문 순) · 행마다 북마크 · 펼치면 질문 → 내 답변 → 피드백 + '이 질문 어땠나요?'
    const ctxQ = { rid, pid, jName, itemName, judges, items, itemRow, fb: feedbackState };
    const listBox = h('section', { class: 'card v5q' });
    const order = (by) => (by === 'no' ? [...qs].sort((a, b) => (Number(a.no) || 0) - (Number(b.no) || 0)) : qs);
    const drawList = () => listBox.replaceChildren(...(qs.length ? order(qSort).map((q) => questionRow(q, ctxQ)) : [h('p', { class: 'mut', text: '답변한 질문이 없습니다.' })]));
    const sortSel = selectBox([['low', '낮은 점수 순'], ['no', '질문 순']], { value: qSort, label: '정렬', cls: 'v5sort', onChange: (v) => { qSort = v; drawList(); } });
    drawList();
    const nodes = [header(sub, [
      // 11.18 시안: 'N회차 보고서' = A4 회차 보고서(#/p/:id/report/:rid/pdf), 거기서 인쇄(PDF 저장)
      h('button', { type: 'button', class: 'btn', onclick: () => navigate(`#/p/${enc(pid)}/report/${enc(rid)}/pdf`) }, icon('download'), `${no ? `${no}회차 ` : ''}보고서`),
      proposal?.status === 'READY' ? startAction(proposal, { cls: 'btn pri' }) : null,
    ].filter(Boolean), kind), card1, factSummaryCard(rep),
    h('div', { class: 'qsh' }, h('h2', { text: `질문 ${qs.length}개` }), h('span', { text: `꼬리질문 ${counts.followups ?? 0}개 · 끼어들기 ${counts.interruptions ?? 0}회` }), h('div', { class: 'qsr' }, sortSel)),
    listBox];
    main.replaceChildren(...nodes.filter(Boolean));
    main.dataset.printable = 'report';
    loadFeedback(pid).then(() => { if (alive) drawList(); }).catch(() => {});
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
      const label = t.kind === 'INTERRUPTION' ? '끼어들기' : t.kind === 'FOLLOWUP' ? '꼬리질문' : '질문';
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

// ── v5 시안: 질문 평가(좋아요/별로예요 + 이유) · 북마크 ──
// 서버: GET/PUT /api/proposals/:id/question-feedback[/:key]. 이유가 다음 회차 동작(빼기·포함·바꿔 묻기 등)을 정한다.
const feedbackState = { pid: null, items: new Map(), reasons: null };
const FALLBACK_REASONS = {
  up: [['실전에 나올 법해요.', '이 질문과 관련된 질문을 더 냅니다.'], ['다시 연습하고 싶어요.', '다음 회차에 이 질문을 포함합니다.'], ['더 깊게 물어봐 주세요.', '(꼬리)질문을 더 깊게 합니다.']],
  down: [['실전에 안 나올 것 같아요.', '다음 회차부터 이 질문을 뺍니다.'], ['이미 충분히 준비했어요.', '다음 회차부터 이 질문을 뺍니다.'], ['너무 어려워요.', '같은 주제의 쉬운 질문을 냅니다.'], ['너무 쉬워요.', '같은 주제의 어려운 질문을 냅니다.'], ['질문이 이해하기 어려워요.', '같은 내용을 다른 표현으로 묻습니다.']],
};
const reasonsOf = (side) => (feedbackState.reasons?.[side]?.map((r) => [r.reason, r.say]) || FALLBACK_REASONS[side]);
export async function loadFeedback(pid) {
  const d = await get(`/api/proposals/${enc(pid)}/question-feedback`);
  feedbackState.pid = pid;
  feedbackState.items = new Map([...(d.ratings || []), ...(d.bookmarks || [])].map((x) => [x.key, x]));
  feedbackState.reasons = d.reasons || null;
  return d;
}
const qKey = (q) => String(q.question_id || q.title || `Q${q.no}`);
async function saveFeedback(c, q, body) {
  const key = qKey(q);
  const saved = await put(`/api/proposals/${enc(c.pid)}/question-feedback/${enc(key)}`, { title: q.title || firstQuestionText(q) || null, round_id: c.rid, question_no: Number(q.no) || null, ...body });
  feedbackState.items.set(key, saved);
  return saved;
}
function snapshot(q, c) {
  const ans = (q.thread || []).find((t) => t.kind === 'ANSWER');
  return { text: firstQuestionText(q), answer: ans?.text || '', feedback: q.feedback || '', better: q.model_answer || '', judge: c.jName(q.judge_key), item: c.itemName(q.item_key) || '' };
}
function bookmarkBtn(q, c) {
  const on = () => !!feedbackState.items.get(qKey(q))?.bookmarked;
  const b = h('button', { type: 'button', class: 'bmk' });
  const sync = () => { b.classList.toggle('on', on()); b.setAttribute('aria-label', on() ? '북마크 빼기' : '북마크'); b.setAttribute('aria-pressed', String(on())); b.replaceChildren(icon(on() ? 'bookmarkOn' : 'bookmark', 16)); };
  sync();
  b.addEventListener('click', async (e) => {
    e.stopPropagation();
    const next = !on();
    try {
      await saveFeedback(c, q, { bookmarked: next, ...(next ? { snapshot: snapshot(q, c) } : {}) });
      toast(next ? '북마크했습니다. 대시보드에서 모아 볼 수 있습니다.' : '북마크를 해제했습니다.', { iconName: next ? 'check' : 'info' });
    } catch (ex) { toast(ex.message || '요청을 처리하지 못했습니다.', { iconName: 'warn' }); }
    sync();
  });
  return b;
}
function ratingBox(q, c) {
  const box = h('div', { class: 'qrate' });
  const draw = () => {
    const cur = feedbackState.items.get(qKey(q)) || {};
    const side = cur.rating || null;
    const pick = async (body) => { try { await saveFeedback(c, q, body); } catch (ex) { toast(ex.message || '요청을 처리하지 못했습니다.', { iconName: 'warn' }); } draw(); };
    const thumb = (v, label, ic) => h('button', { type: 'button', class: `qr-b${side === v ? ' on' : ''}`, 'aria-pressed': String(side === v), onclick: () => pick({ rating: side === v ? null : v }) }, icon(ic, 14), label);
    const say = cur.reason ? (reasonsOf(side).find(([r]) => r === cur.reason) || [])[1] : null;
    box.replaceChildren(
      h('div', { class: 'qr-h' }, h('span', { text: '이 질문 어땠나요?' }), thumb('up', '좋아요', 'thumbUp'), thumb('down', '별로예요', 'thumbDown')),
      side ? h('div', { class: 'qr-rs' }, ...reasonsOf(side).map(([r]) => h('button', { type: 'button', class: `chip${cur.reason === r ? ' on' : ''}`, 'aria-pressed': String(cur.reason === r), onclick: () => pick({ reason: cur.reason === r ? null : r }) }, r))) : '',
      say ? h('p', { class: 'qr-say' }, icon('check', 13), say) : '');   // replaceChildren은 null을 'null' 글자로 넣는다
  };
  draw();
  return box;
}
// (꼬리질문)/(끼어들기): 이 행의 첫 질문이 꼬리질문·끼어들기면 앞에 붙인다
function qPrefix(q) {
  const t = (q.thread || []).find((x) => x.kind !== 'ANSWER');
  return t?.kind === 'FOLLOWUP' ? '(꼬리질문)' : t?.kind === 'INTERRUPTION' ? '(끼어들기)' : (q.interruption_count && !t ? '(끼어들기)' : '');
}

// v6 시안: 펼친 질문의 '지표별 점수' — 지표 이름을 누르면 채점 기준, 점수 옆에 그 점수의 판단 이유
function metricBox(q) {
  const a = avgOf(q);
  const lows = lowKeys(a);
  const body = h('div', { class: 'qd-mx', hidden: true }, ...INDICATORS.map(([k, name], mi) => h('div', { class: `qd-m${a[k] === null ? ' na' : lows.has(k) ? ' lo' : ''}` },
    h('button', { type: 'button', class: 'qd-mn', title: `${name} 채점 기준 보기`, onclick: () => openRubric(mi, a[k]) }, name),
    h('b', { class: 'qd-mv', text: a[k] === null ? '–' : fmtScore(a[k]) }),
    h('p', { class: 'qd-mr', text: q.scores?.[k]?.reason || rubricText(mi, a[k]) }))));
  const btn = h('button', { type: 'button', class: 'qd-rt', 'aria-expanded': 'false' }, icon('chart', 14), '지표별 점수', icon('down', 14));
  btn.addEventListener('click', () => { body.hidden = !body.hidden; btn.classList.toggle('on', !body.hidden); btn.setAttribute('aria-expanded', String(!body.hidden)); });
  return h('div', { class: 'qd-ref' }, btn, body);
}

function questionRow(q, c) {
  const detail = h('div', { class: 'qd', hidden: true });
  const wrap = h('div', { class: 'qrw' });
  const ex = h('button', { type: 'button', class: 'ex', 'aria-expanded': 'false', 'aria-label': `Q${q.no} 자세히 보기` }, icon('down', 16));
  const pre = qPrefix(q);
  const row = h('div', { class: 'qr' },
    h('span', { class: 'qn', text: `Q${q.no ?? ''}` }), h('span', { class: 'qw', text: c.jName(q.judge_key) }),
    h('p', null, pre ? h('em', { class: 'qpre', text: pre }) : null, firstQuestionText(q) || q.title || ''),
    q.claim_summary?.contradicted > 0 ? h('span', { class: 'cdot', title: `원문과 다른 주장 ${q.claim_summary.contradicted}건`, 'aria-label': `원문과 다른 주장 ${q.claim_summary.contradicted}건`, text: String(q.claim_summary.contradicted) }) : null,
    q.gap ? h('span', { class: 'bdg mu', title: 'RFP-제안서 불일치 지적 질문', text: '지적' }) : null,
    sc4(q), bookmarkBtn(q, c), ex);
  const toggle = () => {
    const open = detail.hidden;
    if (open && !detail.childElementCount) detail.append(thread(q, c), metricBox(q), ratingBox(q, c));
    detail.hidden = !open;
    wrap.classList.toggle('open', open);
    ex.setAttribute('aria-expanded', String(open));
  };
  ex.addEventListener('click', (e) => { e.stopPropagation(); toggle(); });
  row.addEventListener('click', (e) => { if (!e.target.closest('button')) toggle(); });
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
