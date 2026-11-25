// G01 제안 대시보드(11.16 시안): 연습/실전 탭 · 회차별 지표 추이 · 4개 지표 카드 · 반복해서 낮은 주제 · 모드별 기록
// 11.18 시안: '누적 보고서'는 모드와 상관없이 연습 · 실전 모든 회차를 묶은 A4 한 장(#/p/:id/summary)
// v5 시안: 오른쪽 'N회차 점수'(평균 + 4개 지표, 직전 회차와 비교), 탭 '북마크'(회차 결과에서 북마크한 질문 모아 보기)
import { h, dday, ddayHot, fmtDate, fmtMDHM, mmss, fmtScore, INDICATORS, IND_NAME, lowestKey, judgeShort, LOW_SCORE } from '../dom.js';
import { icon } from '../components/icons.js';
import { popover, confirmModal, toast } from '../components/modal.js';
import { trendChart, SERIES } from '../components/chart.js';
import { svgEl } from '../components/icons.js';
import { withOrdinals, counts as modeCounts, avg4, MODE, invalidateRecords } from '../records.js';
import { startAction } from './judges.js';
import { get, put, del, enc, blob as apiBlob, IS_MOCK } from '../api.js';
import { store, loadProposals } from '../state.js';
import { navigate } from '../layout.js';
import { audioPlayer } from './report.js';

const STATUS_LABEL = { IN_PROGRESS: '진행 중', ENDED: '보고서 대기', REPORTING: '보고서 생성 중', REPORT_FAILED: '보고서 실패' };

let lastTab = {}; // pid → 'practice' | 'real' (이 화면 안에서만 기억)
export function renderDashboard(main, pid) {
  let alive = true;
  let playing = null; // {rid, btn, stop}
  let marks = null;   // v5 시안: 북마크한 질문(null = 불러오지 못함)
  if (!pid) {
    main.append(h('div', { class: 'emp' }, h('div', { class: 'empi' }, icon('chart', 30)), h('h2', { text: '아직 볼 기록이 없습니다' }),
      h('p', { text: '제안서를 추가하고 연습을 마치면 회차별 추이를 볼 수 있습니다.' }), h('a', { class: 'btn pri lg', href: '#/' }, icon('home', 16), '메인으로')));
    return () => {};
  }
  main.append(h('div', { class: 'emp' }, h('i', { class: 'spin' }), h('p', { text: '대시보드를 불러오고 있습니다' })));

  async function load() {
    let p, d, js = null, fb = null;
    try {
      // 분야별 심사위원(연습/실전별 위원 집계) · 북마크는 별도 요청 — 실패해도 나머지는 보여 준다
      [p, d, js, fb] = await Promise.all([get(`/api/proposals/${enc(pid)}`), get(`/api/proposals/${enc(pid)}/dashboard`),
        get(`/api/proposals/${enc(pid)}/dashboard/judges`).catch(() => null),
        get(`/api/proposals/${enc(pid)}/question-feedback`).catch(() => null)]);
    } catch (e) {
      if (!alive) return;
      main.replaceChildren(h('div', { class: 'errbox' }, h('h2', { text: '대시보드를 불러오지 못했습니다' }), h('p', { text: e.message }),
        h('div', { style: 'display:flex;gap:8px' }, h('a', { class: 'btn', href: '#/' }, '메인으로'), h('button', { type: 'button', class: 'btn pri', onclick: load }, '다시 시도'))));
      return;
    }
    if (!alive) return;
    document.title = `${p.title} 대시보드 · PTSD`;
    marks = fb ? fb.bookmarks || [] : null;
    draw(p, d, js?.judge_stats || null);
  }

  function picker(p) {
    const btn = h('button', { type: 'button', class: 'pddb', 'aria-haspopup': 'menu', 'aria-expanded': 'false', 'aria-label': `제안서 선택: ${p.title}` }, h('span', { class: 'ttl', text: p.title }), icon('down', 18));
    const wrap = h('span', { class: 'pdd' }, btn);
    btn.addEventListener('click', () => {
      const list = store.proposals.length ? store.proposals : [p];
      const menu = h('div', { class: 'pddm', role: 'menu' }, ...list.map((x) => h('button', {
        type: 'button', role: 'menuitemradio', 'aria-checked': String(String(x.id) === String(pid)), class: String(x.id) === String(pid) ? 'on' : '',
        onclick: () => { pop.close(); navigate(`#/p/${enc(x.id)}/dashboard`); },
      }, h('span', { text: x.title }), x.round_count ? h('small', { class: 'mut', text: `${x.round_count}회` }) : null)));
      const pop = popover(btn, menu, wrap);
    });
    return wrap;
  }

  function draw(p, d, judgeStats) {
    const rounds = withOrdinals(Array.isArray(d.rounds) ? d.rounds : []);
    const cnt = modeCounts(rounds);
    let tab = lastTab[pid] || (rounds.length ? rounds[rounds.length - 1].kind : 'practice');
    if (/[?&]mode=marks/.test(location.hash)) tab = 'marks';
    const ddText = dday(p.d_day);

    const body = h('div');
    const tabs = h('div', { class: 'db-tabs', role: 'tablist' });
    const anyReported = rounds.some((r) => r.status === 'REPORTED' && r.indicators);
    const printBtn = h('button', { type: 'button', class: `btn${anyReported ? '' : ' off'}`, disabled: !anyReported || null, onclick: () => navigate(`#/p/${enc(pid)}/summary`) }, icon('download'), '누적 보고서');
    const head = h('div', { class: 'mh' },
      h('div', { style: 'min-width:0' }, h('h1', null, picker(p), ddText ? h('span', { class: `bdg${ddayHot(p.d_day) ? ' bad' : ''}`, text: ddText }) : null),
        h('p', { text: p.presentation_date ? `발표 예정일 ${fmtDate(p.presentation_date)}` : '발표 예정일 미정' })),
      h('div', { class: 'mhr' }, printBtn,
        p.status === 'READY' ? startAction(p, { cls: 'btn pri' }) : null));

    function drawTab() {
      lastTab[pid] = tab;
      tabs.replaceChildren(...['practice', 'real'].map((k) => h('button', { type: 'button', role: 'tab', class: tab === k ? 'on' : '', 'aria-selected': String(tab === k), onclick: () => { tab = k; drawTab(); } },
        icon(MODE[k].icon, 15), MODE[k].long, h('em', { text: String(cnt[k]) }))),
        h('button', { type: 'button', role: 'tab', class: tab === 'marks' ? 'on' : '', 'aria-selected': String(tab === 'marks'), onclick: () => { tab = 'marks'; drawTab(); } },
          icon('bookmark', 15), '북마크', h('em', { text: String(marks ? marks.length : 0) })));
      if (tab === 'marks') { body.replaceChildren(bookmarkList(rounds)); return; }
      const mine = rounds.filter((r) => r.kind === tab);
      const reported = mine.filter((r) => r.status === 'REPORTED' && r.indicators);
      if (!mine.length) {
        body.replaceChildren(h('div', { class: 'db-empty' }, h('span', { class: 'hm-ei' }, icon(MODE[tab].icon, 24)),
          h('b', { text: `${MODE[tab].long} 기록이 없습니다` }), h('p', { text: '회차를 마치면 지표 추이와 피드백을 볼 수 있습니다.' }),
          p.status === 'READY' ? startAction(p, { cls: 'btn pri' }) : null));
        return;
      }
      // 추이
      const trend = {};
      for (const [k] of SERIES) trend[k] = reported.map((r) => r.indicators[k]);
      const chartCard = h('section', { class: 'db-card chart dbw' },
        h('div', { class: 'db-ch' }, h('div', null, h('b', { text: '회차별 지표 추이' }))),
        reported.length ? trendChart(reported.map((r) => `${r.no}회`), trend, { width: 1000 }) : h('p', { class: 'mut db-none', text: '결과가 나온 회차가 아직 없습니다.' }),
        h('div', { class: 'db-lg' }, ...SERIES.map(([, name, color]) => h('span', null, h('i', { style: `background:${color}` }), name))));
      // v5 시안: 오른쪽 'N회차 점수'(10점 만점) — 평균 + 4개 지표, 직전 회차와 비교
      const lastR = reported[reported.length - 1], prevR = reported[reported.length - 2] || null;
      const dv = (a, b) => (a === null || b === null || !Number.isFinite(a) || !Number.isFinite(b) ? null : Math.round((a - b) * 10) / 10);
      const mark = (v) => (v === null || v === 0 ? h('em', { text: '-' }) : h('em', { class: v > 0 ? 'up' : 'dn', text: `${v > 0 ? '▲' : '▼'} ${Math.abs(v)}` }));
      const avgNow = lastR ? avg4(lastR.indicators) : null, avgPrev = prevR ? avg4(prevR.indicators) : null;
      const scoreCard = h('section', { class: 'db-card db-score' },
        h('div', { class: 'db-ch' }, h('div', null, h('b', { text: lastR ? `${MODE[tab].label} ${lastR.no}회차 점수` : '점수' }), h('small', { text: '10점 만점' }))),
        lastR ? h('div', { class: 'db-sl' },
          h('div', { class: 'db-sr avg' }, h('span', { text: '평균' }), h('b', { text: avgNow === null ? '—' : avgNow.toFixed(1) }), mark(dv(avgNow, avgPrev))),
          ...SERIES.map(([k, name, color]) => {
            const v = Number(lastR.indicators[k]);
            const pv = prevR ? Number(prevR.indicators[k]) : null;
            return h('div', { class: 'db-sr' }, h('span', null, h('i', { style: `background:${color}` }), name),
              h('b', { class: v < LOW_SCORE ? 'lo' : '', text: fmtScore(v) }), mark(prevR ? Math.round(v) - Math.round(pv) : null));
          })) : h('p', { class: 'mut db-none', text: '결과가 나온 회차가 아직 없습니다.' }),
        h('p', { class: 'db-sf', text: '▲▼ 직전 회차와 비교' }));
      // 반복해서 낮은 주제(서버 집계는 모든 모드 합산)
      const fl = Array.isArray(d.frequent_low) ? d.frequent_low : [];
      const allReported = rounds.filter((r) => r.status === 'REPORTED' && r.indicators).length;
      const freqCard = h('section', { class: 'db-card' },
        h('div', { class: 'db-ch' }, h('div', null, h('b', { text: '반복해서 낮은 점수를 받은 주제' }), h('small', { text: '연습·실전 전체 회차 기준' }))),
        fl.length ? h('div', { class: 'tw' }, h('table', { class: 'tbl' },
          h('thead', null, h('tr', null, h('th', { text: '질문 주제' }), h('th', { text: '낮게 나온 횟수' }), h('th', { text: '낮은 지표' }))),
          h('tbody', null, ...fl.map((x) => h('tr', null,
            h('td', null, h('b', { text: x.question_text }), h('small', { text: [x.judge_name, x.item_name].filter(Boolean).join(' · ') })),
            h('td', null, h('span', { class: 'cntb', text: `${allReported}회 중 ${x.count}회` })),
            h('td', { text: (x.low_indicators || []).map((k) => IND_NAME[k] || k).join(' · ') }))))))
          : h('p', { class: 'mut', style: 'font-size:13px', text: '두 번 이상 낮은 점수를 받은 주제가 아직 없습니다.' }));
      const judgeCard = judgesCard(judgeStats ? judgeStats[tab] || [] : null);
      // 모드별 기록
      const sortedRounds = [...mine].sort((a, b) => b.round_no - a.round_no);
      const hist = h('section', { class: 'db-card' }, h('div', { class: 'db-ch' }, h('div', null, h('b', { text: `${MODE[tab].label} 기록` }))),
        h('div', { class: 'tw' }, h('table', { class: 'tbl ht db-t' },
          h('thead', null, h('tr', null, h('th', { text: '회차' }), h('th', { text: '일시' }), h('th', { text: '진행 시간' }), h('th', { text: '분야' }), h('th', { text: '심사위원' }),
            ...INDICATORS.map(([, n]) => h('th', { style: 'text-align:right', text: n })), h('th', null, h('span', { class: 'sr', text: '녹음' })), h('th', null, h('span', { class: 'sr', text: '삭제' })))),
          h('tbody', null, ...sortedRounds.map((r) => histRow(r))))));
      body.replaceChildren(h('div', { class: 'db-top' }, chartCard, scoreCard), h('div', { class: 'db-two' }, judgeCard, freqCard), hist);
    }
    main.replaceChildren(head, tabs, body);
    drawTab();
  }

  // 분야별 심사위원(11.16 시안): 분야 · 질문 수 · 우호도 분포 · 직책 · 평균(그 위원 질문들의 4개 지표 평균)
  function judgesCard(list) {
    const STANCE = [['friendly', '우호'], ['neutral', '중립'], ['hostile', '공격']];
    const rows = (list || []).filter((j) => j.questions || j.rounds);
    const head = h('div', { class: 'db-ch' }, h('div', null, h('b', { text: '분야별 심사위원' })));
    if (list === null) return h('section', { class: 'db-card' }, head, h('p', { class: 'mut db-none', text: '심사위원 집계를 불러오지 못했습니다.' }));
    if (!rows.length) return h('section', { class: 'db-card' }, head, h('p', { class: 'mut db-none', text: '결과가 나온 회차가 아직 없습니다.' }));
    return h('section', { class: 'db-card' }, head, h('div', { class: 'tw' }, h('table', { class: 'tbl db-ft' },
      h('thead', null, h('tr', null, h('th', { text: '분야' }), h('th', { text: '질문' }), h('th', { text: '우호도' }), h('th', { text: '직책' }), h('th', { style: 'text-align:right', text: '평균' }))),
      h('tbody', null, ...rows.map((j) => {
        const st = STANCE.map(([k, label]) => ({ k, label, n: (j.attitudes || {})[k] || 0 })).filter((x) => x.n);
        const stText = st.map((x) => `${x.label} ${x.n}`).join(' · ');
        const roles = j.roles || [];
        const roleText = roles.length > 1 ? roles.map((r) => `${r.role} ${r.count}`).join(' · ') : roles[0]?.role || '—';
        const tip = [`꼬리질문 ${j.followups || 0}개`, j.complete_rate === null || j.complete_rate === undefined ? null : `충분한 답변 ${Math.round(j.complete_rate * 100)}%`].filter(Boolean).join(' · ');
        return h('tr', null,
          h('td', null, h('b', { text: judgeShort(j.name) })),
          h('td', { class: 'n', title: tip, text: String(j.questions || 0) }),
          h('td', null, h('div', { class: 'db-stk', title: stText }, ...st.map((x) => h('i', { class: x.k, style: `flex:${x.n}` }))), h('small', { class: 'db-stt', text: stText })),
          h('td', { class: 'db-rk', text: roleText }),
          h('td', { class: `n${j.avg_score !== null && j.avg_score < LOW_SCORE ? ' lo' : ''}`, style: 'text-align:right', text: j.avg_score === null || j.avg_score === undefined ? '—' : String(j.avg_score) }));
      })))));
  }

  // v5 시안: 북마크 탭 — 질문 · 내 답변 · 피드백 · 모범 답안, 'N회차에서 북마크 · 날짜', 이 회차 결과 보기 / 북마크 빼기
  function bookmarkList(rounds) {
    if (marks === null) return h('section', { class: 'db-card' }, h('p', { class: 'mut db-none', text: '북마크를 불러오지 못했습니다.' }));
    if (!marks.length) return h('section', { class: 'db-card' }, h('div', { class: 'db-empty' }, h('span', { class: 'hm-ei' }, icon('bookmark', 24)),
      h('b', { text: '북마크한 질문이 없습니다' }), h('p', { text: '회차 결과에서 다시 보고 싶은 질문의 북마크를 누르세요.' })));
    return h('section', { class: 'db-card bmk-list' }, ...marks.map((m) => {
      const s2 = m.snapshot || {};
      const r = rounds.find((x) => String(x.round_id) === String(m.round_id));
      const from = r ? `${MODE[r.kind].label} ${r.no}회차` : '지운 회차';
      const at = m.bookmarked_at ? fmtDate(m.bookmarked_at).slice(3).replace('.', '.') : '';
      const unmark = async () => {
        try { await put(`/api/proposals/${enc(pid)}/question-feedback/${enc(m.key)}`, { bookmarked: false }); marks = marks.filter((x) => x.key !== m.key); toast('북마크를 해제했습니다.'); load(); }
        catch (e) { toast(e.message, { iconName: 'warn' }); }
      };
      const row = (label, text, cls = '') => (text ? h('div', { class: `bmk-r ${cls}` }, h('span', { text: label }), h('p', { text })) : null);
      return h('article', { class: 'bmk-i' },
        h('header', null, h('b', { text: m.title || s2.text || '' }), h('span', { class: 'mut', text: [s2.judge, s2.item].filter(Boolean).join(' · ') }),
          h('button', { type: 'button', class: 'dl', 'aria-label': '북마크 빼기', title: '북마크 빼기', onclick: unmark }, icon('x', 16))),
        row('질문', s2.text), row('내 답변', s2.answer), row('피드백', s2.feedback, 'fb'), row('모범 답안', s2.better, 'mdl'),
        h('footer', null, h('span', { class: 'mut', text: `${from}에서 북마크${at ? ` · ${at}` : ''}` }),
          r ? h('a', { class: 'lk', href: `#/p/${enc(pid)}/report/${enc(r.round_id)}` }, '이 회차 결과 보기', icon('right', 13)) : null));
    }));
  }

  function histRow(r) {
    const done = r.status === 'REPORTED' && r.indicators;
    // 서버 rounds[].lowest(문자열 또는 {key})를 먼저, 없으면 화면에서 계산
    const serverLow = typeof r.lowest === 'string' ? r.lowest : r.lowest?.key;
    const lows = done ? (serverLow ? new Set([serverLow]) : lowKeysAlways(r.indicators)) : new Set();
    const play = h('button', { type: 'button', class: 'play', 'aria-pressed': 'false' }, icon('play', 11), '녹음');
    play.addEventListener('click', () => toggleRoundAudio(r, play));
    const cells = done
      ? INDICATORS.map(([k]) => h('td', { class: `n${lows.has(k) ? ' lo' : ''}`, text: fmtScore(r.indicators[k]) }))
      : [h('td', { colspan: '4', style: 'text-align:right' }, h('span', { class: `bdg${r.status === 'REPORT_FAILED' ? ' bad' : ' pri'}`, text: STATUS_LABEL[r.status] || r.status || '' }))];
    // 11.16 시안: 행을 누르면 그 회차 결과로 이동(리포트 보기 열 대신)
    const tr = h('tr', { tabindex: done || r.status === 'REPORTING' ? '0' : null },
      h('td', null, h('b', { text: `${r.no || r.round_no}회차` })),
      h('td', { text: fmtMDHM(r.started_at) }),
      h('td', { text: r.duration_sec ? mmss(r.duration_sec) : '—' }),
      h('td', { text: r.practice || 'RFP 배점 기준' }),
      h('td', { text: r.judge_count ? `${r.judge_count}명` : '—' }),
      ...cells,
      h('td', { onclick: (e) => e.stopPropagation() }, play),
      h('td', { onclick: (e) => e.stopPropagation() }, h('button', { type: 'button', class: 'dl', 'aria-label': `${r.no || r.round_no}회차 기록 삭제`, onclick: () => removeRound(r) }, icon('x', 16))));
    const open = () => { if (done || r.status === 'REPORTING') navigate(`#/p/${enc(pid)}/report/${enc(r.round_id)}`); };
    tr.addEventListener('click', open);
    tr.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target === tr) open(); });
    return tr;
  }

  async function toggleRoundAudio(r, btn) {
    if (playing && playing.btn === btn) { playing.stop(); return; }
    if (playing) playing.stop();
    let stopped = false;
    const setOn = (on) => { btn.classList.toggle('on', on); btn.setAttribute('aria-pressed', String(on)); btn.replaceChildren(icon(on ? 'stop' : 'play', 11), on ? '정지' : '녹음'); };
    playing = { btn, stop: () => { stopped = true; audioPlayer.stop(); setOn(false); playing = null; } };
    setOn(true);
    try {
      const detail = await get(`/api/rounds/${enc(r.round_id)}`);
      const turns = (detail.turns || detail.state?.turns || []).filter((t) => t.answer && (t.answer.audio_file || t.answer.audio));
      if (!turns.length) { toast('이 회차에는 녹음이 없습니다.'); playing?.stop(); return; }
      for (const t of turns) {
        if (stopped || !alive) return;
        const url = `/api/rounds/${enc(r.round_id)}/turns/${enc(t.id || t.turn_id)}/audio`;
        try {
          if (IS_MOCK) await audioPlayer.playBlob(await apiBlob('GET', url));
          else await audioPlayer.playUrl(url);
        } catch { /* 없는 파일은 건너뜀 */ }
      }
    } catch (e) {
      toast(`녹음을 불러오지 못했습니다. ${e.message}`, { iconName: 'warn' });
    }
    if (!stopped && playing?.btn === btn) playing.stop();
  }

  async function removeRound(r) {
    const label = `${MODE[r.kind]?.label || ''} ${r.no || r.round_no}회차`.trim();
    const ok = await confirmModal({ iconName: 'x', tone: 'red', title: `${label} 기록을 삭제할까요?`, lines: ['보고서와 녹음이 함께 삭제됩니다.', '삭제하면 되돌릴 수 없습니다.'], okText: '삭제', okClass: 'redf' });
    if (!ok) return;
    try { await del(`/api/rounds/${enc(r.round_id)}`); invalidateRecords(pid); toast(`${label} 기록을 삭제했습니다.`); loadProposals(); load(); }
    catch (e) { toast(`삭제하지 못했습니다. ${e.message}`, { iconName: 'warn' }); }
  }

  load();
  return () => { alive = false; playing?.stop(); };
}

// 표에서는 점수와 상관없이 그 회차의 최저 지표(동점이면 앞 순서 하나)를 빨갛게 표시(시안 G01)
function lowKeysAlways(ind) {
  const k = lowestKey(ind);
  return k ? new Set([k]) : new Set();
}
