// C01 시작 대기 · C02 마이크·스피커 점검 · C03 시작 확인
import { h, dday, ddayHot, fmtDate, judgeInitial, KIND_LABEL, locatorLabel } from '../dom.js';
import { icon } from '../components/icons.js';
import { openModal, modalHeader, confirmModal, toast } from '../components/modal.js';
import { get, post, enc } from '../api.js';
import { store, loadProposals, activeRound, setActiveRound } from '../state.js';
import { navigate } from '../layout.js';
import * as voice from '../voice.js';
import { judgeAvatar } from '../components/avatar.js';
import { startAction, openJudgeSetup } from './judges.js';
import { invalidateRecords } from '../records.js';

export function renderStart(main, id) {
  let alive = true;
  let timer = 0;
  main.append(h('div', { class: 'emp' }, h('i', { class: 'spin' }), h('p', { text: '제안서를 불러오고 있습니다' })));

  async function load() {
    let d;
    try { d = await get(`/api/proposals/${enc(id)}`); }
    catch (ex) {
      if (!alive) return;
      main.replaceChildren(h('div', { class: 'errbox' }, h('h2', { text: '제안서를 불러오지 못했습니다' }), h('p', { text: ex.message }),
        h('div', { style: 'display:flex;gap:8px' }, h('a', { class: 'btn', href: '#/' }, '메인으로'), h('button', { type: 'button', class: 'btn pri', onclick: load }, '다시 시도'))));
      return;
    }
    if (!alive) return;
    document.title = `${d.title} · PTSD`;
    draw(d);
    if (d.status === 'ANALYZING') timer = setTimeout(load, 3000);
  }

  function draw(d) {
    const items = Array.isArray(d.evaluation_items) ? d.evaluation_items : [];
    const judges = Array.isArray(d.judges) ? d.judges : [];
    const judgeName = Object.fromEntries(judges.map((j) => [j.key, j.name]));
    const itemName = Object.fromEntries(items.map((i) => [i.key, i.name]));
    const maxPts = Math.max(1, ...items.map((i) => Number(i.points) || 0));
    const total = items.every((i) => i.points === null || i.points === undefined) ? null : items.reduce((s, i) => s + (Number(i.points) || 0), 0);
    const ddText = dday(d.d_day);
    const head = h('div', { class: 'mh' }, h('div', null,
      h('h1', null, h('span', { class: 'ttl', text: d.title }), ddText ? h('span', { class: `bdg${ddayHot(d.d_day) ? ' bad' : ''}`, text: ddText }) : null),
      h('p', { text: [d.presentation_date ? `발표 예정일 ${fmtDate(d.presentation_date)}` : '발표 예정일 미정', '질의응답 30분'].join(' · ') })));
    const order = ['RFP', 'PROPOSAL', 'EXPECTED_QA', 'PRESENTATION'];
    const files = [...(d.files || [])].sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind));
    const chips = h('div', { class: 'fcs' }, ...files.map((f) => h('span', { class: 'fc', title: f.filename }, icon('file', 14), h('em', { text: KIND_LABEL[f.kind] || f.kind }), h('span', { text: f.filename }))),
      generatedQaChip(d));

    const table = h('div', { class: 'card' },
      h('div', { class: 'ct' }, h('span', { class: 'num', text: '1' }), h('b', { text: 'RFP 평가 항목과 배점' }), h('span', { text: '배점이 큰 항목에서 질문이 더 많이 나옵니다' })),
      items.length ? h('div', { class: 'tw' }, h('table', { class: 'tbl' },
        h('thead', null, h('tr', null, h('th', { text: '평가 항목' }), h('th', { style: 'text-align:right', text: '배점' }), h('th', null), h('th', { text: '담당' }))),
        h('tbody', null, ...items.map((it) => h('tr', null,
          h('td', { text: it.name }),
          h('td', { class: 'n', text: it.points ?? '—' }),
          h('td', { style: 'width:38%' }, h('div', { class: 'pb' }, h('i', { style: `width:${it.points ? Math.round((Number(it.points) / maxPts) * 100) : 0}%` }))),
          h('td', null, judgeName[it.judge_key] ? h('span', { class: 'chip jc2' }, judgeAvatar(judgeName[it.judge_key], { cls: 'mini' }), judgeName[it.judge_key]) : h('span', { class: 'mut', text: '—' }))))),
        h('tfoot', null, h('tr', null, h('td', { text: '합계' }), h('td', { class: 'n', text: total ?? '—' }), h('td'), h('td')))))
        : h('p', { class: 'mut', text: d.status === 'ANALYZING' ? '자료 분석이 끝나면 평가 항목이 표시됩니다.' : 'RFP에서 평가 항목을 찾지 못했습니다.' }));

    const jcard = h('div', { class: 'card' },
      h('div', { class: 'ct' }, h('span', { class: 'num', text: '2' }), h('b', { text: 'AI 심사위원 5명' })),
      ...(judges.length ? judges.map((j) => h('div', { class: 'jr' },
        judgeAvatar(j.name, { cls: 'ja pt' }),
        h('div', null, h('b', { text: j.name }), j.focus ? h('small', { text: j.focus }) : null,
          h('div', { class: 'its' }, ...(j.item_keys || []).filter((k) => itemName[k]).map((k) => h('span', { class: 'chip', text: itemName[k] })))),
        j.points !== null && j.points !== undefined ? h('span', { class: 'pts', text: `${j.points}점` }) : null))
        : [h('p', { class: 'mut', text: '자료 분석이 끝나면 심사위원이 구성됩니다.' })]));

    const right = h('div', null, jcard);
    if (d.status === 'READY') {
      const resume = activeRound(d.id);
      if (resume) {
        right.append(h('div', { class: 'infobar', style: 'margin-top:16px' }, icon('info', 16), h('span', { text: `${resume.round_no}회차를 일시정지한 채 나갔습니다.` })),
          h('div', { style: 'display:flex;gap:8px;margin-top:10px' },
            h('button', { type: 'button', class: 'btn lg grow', onclick: () => discardRound(d, resume) }, '기록 지우기'),
            h('button', { type: 'button', class: 'btn pri lg grow', onclick: () => navigate(`#/p/${enc(d.id)}/round/${enc(resume.round_id)}`) }, '이어서 진행')));
      }
      // 11.18 시안: 심사 시작(연습/실전 · 심사위원 정보) 모달 → 장치 점검. 개념 퀴즈는 시안에 없어 이 화면에 입구를 남긴다.
      right.append(startAction(d, { cls: 'btn pri full lg', style: 'margin-top:16px' }),
        h('div', { style: 'display:flex;gap:8px;margin-top:8px' },
          h('button', { type: 'button', class: 'btn grow', onclick: () => openJudgeSetup(d, { onDone: () => load() }) }, icon('users', 15), '심사위원 설정'),
          h('a', { class: 'btn grow', href: `#/p/${enc(d.id)}/practice` }, icon('edit', 15), '개념 퀴즈')));
    } else if (d.status === 'ANALYZING') {
      right.append(h('div', { class: 'card', style: 'margin-top:16px' },
        h('div', { class: 'cp', style: 'margin-top:0' }, h('i', { class: 'spin' }), h('div', null, h('b', { text: '자료를 분석하고 있습니다' }), h('small', { text: `${d.stage || '자료 분석'} · ${d.progress || 0}%` }))),
        h('div', { class: 'pb', style: 'margin-top:14px' }, h('i', { style: `width:${d.progress || 0}%` }))),
      h('button', { type: 'button', class: 'btn off full lg', style: 'margin-top:16px', disabled: true }, '분석이 끝나면 시작할 수 있습니다'));
    } else {
      right.append(h('div', { class: 'badbar', style: 'margin-top:16px' }, icon('warn', 16), h('span', { text: d.error || '자료 분석에 실패했습니다.' })),
        h('button', { type: 'button', class: 'btn pri full lg', style: 'margin-top:12px', onclick: async (e) => {
          e.currentTarget.disabled = true;
          try { await post(`/api/proposals/${enc(d.id)}/reanalyze`, {}); toast('다시 분석을 시작했습니다.'); loadProposals(); load(); }
          catch (ex) { toast(ex.message, { iconName: 'warn' }); }
        } }, icon('refresh', 16), '다시 분석'));
    }
    main.replaceChildren(head, chips, h('div', { class: 'rg' }, h('div', { style: 'min-width:0' }, table, alignmentCard(d, load), expectedQaCard(d, itemName)), right));
  }

  load();
  return () => { alive = false; clearTimeout(timer); };
}

// ── 예상 Q&A 자동 생성 (예상 Q&A 파일 없이 등록한 제안) ──
const NEEDS_FIX = /보완이 필요/;

function isGenerated(d) {
  return d.expected_qa_source === 'GENERATED' || (d.has_expected_qa_file === false && d.status === 'ANALYZING');
}

function generatedQaChip(d) {
  if (!isGenerated(d)) return null;
  const n = Array.isArray(d.expected_qa) ? d.expected_qa.length : 0;
  return h('span', { class: 'fc gen', title: '예상 Q&A 파일이 없어 RFP·제안서로 만들었습니다' },
    icon('bulb', 14), h('em', { text: '예상 Q&A' }), h('span', { text: n ? `자동 생성 ${n}문항` : '자동 생성' }));
}

function expectedQaCard(d, itemName) {
  if (!isGenerated(d)) return null;
  const head = h('div', { class: 'ct' }, h('span', { class: 'num', text: '4' }), h('b', { text: '예상 Q&A' }),
    h('span', { class: 'bdg pri', text: '자동 생성' }),
    h('span', { text: 'RFP 평가 항목과 제안서로 만든 예상 질문입니다. 이 질문들을 바탕으로 심사 질문을 준비합니다' }));
  const card = h('section', { class: 'card alc eqa', 'aria-label': '자동 생성된 예상 Q&A' }, head);
  if (d.status === 'ANALYZING') {
    card.append(h('p', { class: 'alnote', text: '예상 Q&A 파일이 없어 분석 중에 예상 질문을 만들고 있습니다. 분석이 끝나면 여기에 표시됩니다.' }));
    return card;
  }
  const list = Array.isArray(d.expected_qa) ? d.expected_qa : [];
  if (!list.length) { card.append(h('p', { class: 'alnote', text: '만든 예상 질문이 없습니다.' })); return card; }
  const weak = list.filter((q) => NEEDS_FIX.test(q.answer || '')).length;
  const byItem = {};
  list.forEach((q) => { const k = itemName[q.item_key] ? q.item_key : ''; byItem[k] = (byItem[k] || 0) + 1; });
  card.append(h('div', { class: 'alchips' },
    h('span', { class: 'ok' }, '예상 질문', h('b', { text: list.length })),
    h('span', { class: weak ? 'warn hl' : 'mu' }, '제안서 보완 필요', h('b', { text: weak })),
    ...Object.entries(byItem).map(([k, n]) => h('span', { class: 'mu' }, k ? itemName[k] : '항목 외', h('b', { text: n })))));
  if (weak) card.append(h('p', { class: 'alnote' }, icon('info', 13), ` 제안서에 답할 근거가 없는 질문 ${weak}개는 발표 전에 답변을 준비해 두세요.`));
  const det = h('details', { class: 'alds' }, h('summary', { text: `예상 질문 ${list.length}개 보기` }));
  det.addEventListener('toggle', () => {
    if (!det.open || det.dataset.filled) return;
    det.dataset.filled = '1';
    det.append(...list.map((q) => expectedQaItem(d.id, q, itemName)));
  });
  card.append(det);
  return card;
}

function expectedQaItem(pid, q, itemName) {
  const weak = NEEDS_FIX.test(q.answer || '');
  const refs = Array.isArray(q.evidence_refs) ? q.evidence_refs : [];
  return h('div', { class: `alf eqi${weak ? ' bad' : ''}` },
    h('div', { class: 'alfh' },
      h('span', { class: 'bdg', text: `Q${q.index}` }),
      h('b', { text: q.question || '' }),
      itemName[q.item_key] ? h('span', { class: 'aldt', text: itemName[q.item_key] }) : null,
      weak ? h('span', { class: 'aldt m', text: '보완 필요' }) : null),
    q.answer ? h('p', { class: 'eqa-a' }, h('em', { text: '모범 답변 ' }), q.answer) : null,
    refs.length ? h('div', { class: 'gpg' }, ...[['RFP', refs.filter((r) => r.source_type === 'RFP')],
      ['제안서', refs.filter((r) => r.source_type !== 'RFP')]]
      .filter(([, rs]) => rs.length).map(([title, rs]) => refList(pid, title, rs))) : null);
}

// ── RFP 대비 제안서 점검 ──
const AL = [
  ['addressed', 'ADDRESSED', '충족', 'ok'],
  ['partial', 'PARTIAL', '부분 충족', 'warn'],
  ['contradicted', 'CONTRADICTED', '불일치', 'bad'],
  ['missing', 'MISSING', '누락', 'bad'],
  ['unverifiable', 'UNVERIFIABLE', '확인 불가', 'mu'],
];
const AL_BY_STATUS = Object.fromEntries(AL.map(([k, st, label, cls]) => [st, { k, label, cls }]));
const AL_ORDER = ['CONTRADICTED', 'MISSING', 'PARTIAL', 'UNVERIFIABLE', 'ADDRESSED'];

function alignmentCard(d, reload) {
  // 옛 서버(필드 자체가 없음)면 카드를 그리지 않는다
  if (!('alignment_summary' in d) && !('alignment_status' in d)) return null;
  const head = h('div', { class: 'ct' }, h('span', { class: 'num', text: '3' }), h('b', { text: 'RFP 대비 제안서 점검' }), h('span', { text: 'RFP 요구사항을 제안서가 어떻게 다루는지 대조했습니다' }));
  const card = h('section', { class: 'card alc', 'aria-label': 'RFP 대비 제안서 점검' }, head);
  if (d.status === 'ANALYZING') { card.append(h('p', { class: 'alnote', text: '자료 분석이 끝나면 점검 결과가 표시됩니다.' })); return card; }
  if (String(d.alignment_status || '').toUpperCase() === 'FAILED') {
    card.append(h('div', { class: 'badbar' }, icon('warn', 16), h('span', { text: '점검에 실패했습니다(분석은 정상 완료).' })),
      reanalyzeButton(d, reload));
    return card;
  }
  const sum = d.alignment_summary;
  if (!sum) {
    card.append(h('p', { class: 'alnote', text: '이 제안서는 RFP 대비 점검이 생기기 전에 분석되었습니다.' }), reanalyzeButton(d, reload));
    return card;
  }
  card.append(h('div', { class: 'alchips' }, ...AL.map(([k, , label, cls]) => {
    const n = Number(sum[k]) || 0;
    return h('span', { class: `${n ? cls : 'mu'}${n && (k === 'contradicted' || k === 'missing') ? ' hl' : ''}` }, label, h('b', { text: n }));
  })));
  const gq = Number(d.gap_question_count) || 0;
  if (gq) card.append(h('p', { class: 'alnote' }, icon('info', 13), ` 지적 질문 ${gq}개가 질문 세트에 추가되었습니다.`));
  const list = (Array.isArray(d.alignment) ? d.alignment : []).slice().sort((a, b) =>
    (Number(b.severity) || 0) - (Number(a.severity) || 0) || AL_ORDER.indexOf(a.status) - AL_ORDER.indexOf(b.status));
  if (list.length) {
    const det = h('details', { class: 'alds' }, h('summary', { text: `점검 결과 ${list.length}건 보기` }));
    det.addEventListener('toggle', () => {
      if (!det.open || det.dataset.filled) return;
      det.dataset.filled = '1';
      det.append(...list.map((f) => finding(d.id, f)));
    }, { once: false });
    card.append(det);
  }
  return card;
}

function finding(pid, f) {
  const st = AL_BY_STATUS[f.status] || { label: f.status || '', cls: 'mu' };
  const sev = Math.max(0, Math.min(3, Number(f.severity) || 0));
  return h('div', { class: `alf${st.cls === 'bad' ? ' bad' : ''}` },
    h('div', { class: 'alfh' },
      h('span', { class: `bdg ${st.cls}`, text: st.label }),
      h('span', { class: 'sev', title: `심각도 ${sev}/3`, 'aria-label': `심각도 ${sev}/3` }, ...[1, 2, 3].map((i) => h('i', { class: i <= sev ? 'on' : '' }))),
      h('b', { text: f.requirement || '' }),
      f.mandatory ? h('span', { class: 'aldt m', text: '필수' }) : null,
      f.guard === 'numeric_mismatch' ? h('span', { class: 'aldt', text: '수치 확인 필요' }) : null),
    f.reason ? h('p', { text: f.reason }) : null,
    h('div', { class: 'gpg' }, refList(pid, 'RFP', f.rfp_ref ? [f.rfp_ref] : []), refList(pid, '제안서', f.proposal_refs || [])));
}

function refList(pid, title, refs) {
  return h('div', { class: 'gpc' }, h('b', { class: 'gpt', text: title }),
    ...(refs.length ? refs.map((ref) => h('div', { class: 'gpr' },
      h('div', { class: 'rfh' }, icon('file', 14), h('b', { text: ref.file_name || '' }), h('span', { text: [locatorLabel(ref.label || ref.locator), ref.section].filter(Boolean).join(' · ') }),
        ref.file_id ? h('button', { type: 'button', class: 'lk', onclick: async () => { const m = await import('./report.js'); m.openEvidenceModal(pid, ref, [`${title} 근거`]); } }, '원본 보기', icon('ext', 13)) : null),
      ref.quote ? quoteSlot(ref.quote) : null))
      : [h('p', { class: 'mut', style: 'font-size:13px', text: title === '제안서' ? '제안서에서 대응하는 내용을 찾지 못했습니다.' : '—' })]));
}

// 긴 인용문 접기(report.js의 quoteEl과 같은 모양; 모듈은 필요할 때만 불러 C01 첫 화면을 가볍게)
function quoteSlot(text) {
  const t = `"${String(text || '').replace(/^"|"$/g, '')}"`;
  const p = h('p', { class: `qt${t.length > 140 ? ' clamp' : ''}`, text: t });
  if (t.length <= 140) return p;
  const btn = h('button', { type: 'button', class: 'qtm', 'aria-expanded': 'false', text: '더 보기' });
  btn.addEventListener('click', () => { const open = p.classList.toggle('clamp') === false; btn.textContent = open ? '접기' : '더 보기'; btn.setAttribute('aria-expanded', String(open)); });
  return h('div', { class: 'qtw' }, p, btn);
}

function reanalyzeButton(d, reload) {
  const btn = h('button', { type: 'button', class: 'btn', style: 'margin-top:10px' }, icon('refresh', 15), '다시 분석');
  btn.addEventListener('click', async () => {
    btn.disabled = true;
    try {
      await post(`/api/proposals/${enc(d.id)}/reanalyze`, {});
      toast('다시 분석을 시작했습니다. 끝나면 카드에 시작 버튼이 생깁니다.');
      await loadProposals();
      navigate('#/');
    } catch (ex) {
      btn.disabled = false;
      toast(ex.status === 409 ? '이미 분석 중입니다. 끝난 뒤 다시 시도해 주세요.' : `다시 분석하지 못했습니다. ${ex.message}`, { iconName: 'warn', ms: 5000 });
      if (ex.status === 409) reload();
    }
  });
  return btn;
}

async function discardRound(d, resume) {
  const ok = await confirmModal({ iconName: 'trash', tone: 'red', title: '진행 중인 회차를 지울까요?', lines: [`${resume.round_no}회차 녹음과 답변이 삭제됩니다.`, '리포트는 만들지 않습니다.'], okText: '지우기', okClass: 'redf' });
  if (!ok) return;
  try { const { del } = await import('../api.js'); await del(`/api/rounds/${enc(resume.round_id)}`); } catch { /* 이미 없는 회차 */ }
  setActiveRound(d.id, null);
  window.dispatchEvent(new HashChangeEvent('hashchange'));
}

// C02 (options: 커스텀·연습 모드의 회차 시작 옵션. 없으면 실전 모드)
export async function openDeviceCheck(d, options = null) {
  let meter = null;
  let micOk = false;
  const LV = 24;
  const bars = Array.from({ length: LV }, () => h('i'));
  const micBadge = h('span', { class: 'bdg' }, '마이크 연결 중…');
  const calBadge = h('span', { hidden: true });
  const calGuide = h('div', { class: 'calg', 'aria-live': 'polite', hidden: true });
  const againSlot = h('span', { class: 'labx' });
  const SENTENCE = '안녕하세요. 준비한 제안 내용을 차분히 말씀드리겠습니다.';
  const micSel = h('select', { id: 'dv_mic', 'aria-label': '마이크 선택' });
  const spkSel = h('select', { id: 'dv_spk', 'aria-label': '스피커 선택', disabled: !voice.sinkSupported || null });
  const spkBadge = h('span');
  const err = h('div');
  const testBtn = h('button', { type: 'button', class: 'btn' }, icon('speaker'), '테스트 소리 재생');
  const player = new voice.Player();

  function setLevel(level, speaking) {
    const on = Math.round(level * LV);
    bars.forEach((b, i) => b.classList.toggle('on', i < on));
    if (speaking && !micOk) {
      micOk = true;
      micBadge.className = 'bdg ok';
      micBadge.replaceChildren(icon('okc', 12), '소리가 들어옵니다.');
    }
  }

  async function startMeter() {
    meter?.stop();
    micOk = false;
    micBadge.className = 'bdg';
    micBadge.textContent = '말해 보세요';
    err.replaceChildren();
    if (!voice.micSupported) { showErr('이 브라우저는 녹음을 지원하지 않습니다. 최신 Chrome 또는 Edge를 사용해 주세요.'); return; }
    try {
      meter = await voice.openLevelMeter(micSel.value || voice.settings.micId, setLevel);
      await fillDevices();
      runCalibration();
    } catch (e) {
      showErr(e && e.name === 'NotAllowedError' ? '마이크 권한이 꺼져 있습니다. 주소창의 자물쇠 아이콘에서 마이크를 허용해 주세요.' : '마이크를 열 수 없습니다. 다른 앱이 쓰고 있지 않은지 확인해 주세요.');
    }
  }
  // 주변 소음 3초 → 테스트 문장. 녹음과 같은 마이크 설정으로 재서 답변 중 무음 판단의 기준이 된다.
  async function runCalibration() {
    if (!meter) return;
    calBadge.hidden = false;
    calBadge.className = 'bdg pri';
    againSlot.replaceChildren();
    calGuide.hidden = false;
    const res = await meter.calibrate((phase, left) => {
      if (phase === 'noise') {
        calBadge.replaceChildren(h('span', { class: 'spin', style: 'width:10px;height:10px;border-width:2px' }), `주변 소음 확인 중 ${left}초`);
        calGuide.replaceChildren(icon('info', 14), h('span', { text: '잠시 조용히 해 주세요. 주변 소음을 먼저 듣습니다.' }));
      } else {
        calBadge.replaceChildren(icon('mic2', 12), '테스트 문장을 읽어 주세요');
        calGuide.replaceChildren(icon('mic2', 14), h('span', null, '평소 목소리로 읽어 주세요: ', h('b', { text: `“${SENTENCE}”` })));
      }
    });
    if (!res) return; // 취소됨
    calGuide.hidden = true;
    const again = h('button', { type: 'button', class: 'lnk', onclick: () => runCalibration() }, icon('refresh', 12), '소음 다시 측정');
    if (res.ok) { calBadge.className = 'bdg ok'; calBadge.replaceChildren(icon('okc', 12), '주변 소음 확인 완료'); }
    else { calBadge.className = 'bdg bad'; calBadge.replaceChildren('목소리가 작게 들렸습니다.'); }
    againSlot.replaceChildren(again);
  }
  function showErr(t) {
    micBadge.className = 'bdg bad'; micBadge.textContent = '소리가 들어오지 않습니다';
    err.replaceChildren(h('div', { class: 'badbar', style: 'margin-top:4px;margin-bottom:14px' }, icon('warn', 16), h('span', { text: t })));
  }
  async function fillDevices() {
    const { inputs, outputs } = await voice.listDevices();
    const curMic = micSel.value || voice.settings.micId;
    micSel.replaceChildren(...(inputs.length ? inputs : [{ deviceId: '', label: '' }]).map((dv, i) => h('option', { value: dv.deviceId, text: dv.label || (dv.deviceId === 'default' ? '기본 마이크' : `마이크 ${i + 1}`) })));
    if (inputs.some((x) => x.deviceId === curMic)) micSel.value = curMic;
    const curSpk = spkSel.value || voice.settings.sinkId;
    if (voice.sinkSupported && outputs.length) {
      spkSel.replaceChildren(...outputs.map((dv, i) => h('option', { value: dv.deviceId, text: dv.label || (dv.deviceId === 'default' ? '기본 스피커' : `스피커 ${i + 1}`) })));
      if (outputs.some((x) => x.deviceId === curSpk)) spkSel.value = curSpk;
    } else {
      spkSel.replaceChildren(h('option', { value: '', text: '시스템 기본 스피커' }));
    }
  }
  micSel.addEventListener('change', () => { voice.saveSettings({ micId: micSel.value }); voice.releaseStream(); startMeter(); });
  spkSel.addEventListener('change', () => voice.saveSettings({ sinkId: spkSel.value }));
  testBtn.addEventListener('click', async () => {
    voice.saveSettings({ sinkId: spkSel.value || '' });
    testBtn.disabled = true;
    spkBadge.replaceChildren(h('span', { class: 'bdg pri', text: '재생 중…' }));
    try {
      await player.playBlob(voice.chimeBlob());
      spkBadge.replaceChildren(
        h('button', { type: 'button', class: 'bdg', onclick: () => spkBadge.replaceChildren(h('span', { class: 'bdg ok' }, icon('okc', 12), '들렸습니다.')) }, '들렸으면 눌러 주세요'));
    } catch {
      spkBadge.replaceChildren(h('span', { class: 'bdg bad', text: '재생하지 못했습니다' }));
    } finally { testBtn.disabled = false; }
  });

  const modal = openModal({
    width: 560, label: '마이크 · 스피커 점검', top: 170,
    onClose: () => { meter?.stop(); player.stop(); },
    content: (m) => [
      modalHeader('마이크 · 스피커 점검', '시작 전에 소리가 잘 들어오고 나가는지 확인합니다.', 'mic2', () => m.close()),
      h('div', { class: 'mbd' },
        h('div', { class: 'labr' }, h('label', { class: 'lab', for: 'dv_mic' }, '마이크'), againSlot),
        h('div', { class: 'fld' }, micSel, h('span', { class: 'r' }, icon('down', 15))),
        h('div', { style: 'display:flex;align-items:center;gap:12px;margin:12px 0 18px;flex-wrap:wrap' }, h('div', { class: 'lv', 'aria-hidden': 'true' }, ...bars), micBadge, calBadge),
        calGuide,
        err,
        h('label', { class: 'lab', for: 'dv_spk' }, '스피커'),
        h('div', { class: 'fld' }, spkSel, h('span', { class: 'r' }, icon('down', 15))),
        h('div', { class: 'dvt', style: 'margin-top:12px' }, testBtn, spkBadge),
        voice.sinkSupported ? null : h('p', { class: 'note2', text: '이 브라우저에서는 스피커를 고를 수 없어 시스템 기본 스피커로 재생합니다.' })),
      h('div', { class: 'mft' }, h('span', { class: 'h' }),
        h('button', { type: 'button', class: 'btn', onclick: () => m.close() }, '취소'),
        h('button', { type: 'button', class: 'btn pri', onclick: () => { voice.saveSettings({ micId: micSel.value || voice.settings.micId, sinkId: spkSel.value || '' }); m.close(); confirmStart(d, options); } }, '다음')),
    ],
  });
  void modal;
  await fillDevices().catch(() => {});
  startMeter();
}

// C03
async function confirmStart(d, options = null) {
  // 11.16 시안: "연습 모드로 시작할까요?" + "시작하면 녹음이 켜집니다."
  const lines = ['시작하면 녹음이 켜집니다.'];
  if (options?.mode === 'practice' && options.section_name) lines.unshift(`‘${options.section_name}’ 질문만 나옵니다.`);
  const title = options?.mode_label ? `${options.mode_label}로 시작할까요?` : '질의응답을 시작할까요?';
  const ok = await confirmModal({ iconName: 'mic2', title, lines, okText: '시작', top: 270 });
  if (!ok) { voice.releaseStream(); return; }
  try {
    const body = options ? Object.fromEntries(Object.entries(options).filter(([k]) => ['mode', 'personas', 'section_key', 'judge_keys'].includes(k))) : {};
    const res = await post(`/api/proposals/${enc(d.id)}/rounds`, body);
    try { sessionStorage.setItem(`ptssam_round_${res.round_id}`, JSON.stringify({ ...res, proposal_title: d.title })); } catch { /* 저장소 없음: 회차 화면이 서버 상태로 복원 */ }
    // v5 시안: 사이드 목록 '연습 5회차 진행 중 · 질문 1에서 멈춤'용 라벨
    setActiveRound(d.id, { round_id: res.round_id, round_no: res.round_no, kind: options?.mode === 'real' ? 'real' : 'practice' });
    try { options?.onStarted?.(res); } catch { /* 기록 저장 실패는 무시 */ }
    invalidateRecords(d.id);
    navigate(`#/p/${enc(d.id)}/round/${enc(res.round_id)}`);
  } catch (ex) {
    voice.releaseStream();
    toast(`시작하지 못했습니다. ${ex.message}`, { iconName: 'warn', ms: 5000 });
  }
}
