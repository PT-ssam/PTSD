// ?mock=1 전용 픽스처 서버. 명세(docs/ui-v11-implementation-spec.md)의 응답 모양을 그대로 따르고,
// 내용은 시안(v11) 예시와 같게 맞춰 1:1 비교가 가능하게 했다.
// 추가 파라미터: seed=empty|loggedout|ready|reporting|after, freeze=1(분석·보고서 진행 멈춤), admin=1, latency=ms
const q = new URLSearchParams(location.search);
const SEED = q.get('seed') || 'base';
const FREEZE = q.get('freeze') === '1';
const LATENCY = Number(q.get('latency') || 120);
// v2=1: RFP 대비 점검(alignment)·답변 주장 확인(claim_checks)·불일치 질문(gap) 필드를 켠다(기본은 시안 비교용으로 끔)
const V2 = q.get('v2') === '1';
const ALIGN_MODE = q.get('align') || 'ok'; // ok | null | failed
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const clone = (v) => JSON.parse(JSON.stringify(v));
let seq = 100;
const uid = (p) => `${p}${++seq}`;

const IND = ['accuracy', 'logic', 'persuasion', 'attitude'];
// 점수는 10점 척도 정수(10이 최고)
const ind = (a, l, p, t) => ({ accuracy: a, logic: l, persuasion: p, attitude: t });
const x2 = (v) => (v === null || v === undefined ? null : Math.round(v * 2)); // 옛 5점 예시값 → 10점 정수
const ind2 = (a, l, p, t) => ind(x2(a), x2(l), x2(p), x2(t));

// ── 제안서 ──
const J_P1 = [
  { key: 'J1', name: '재무 위원', focus: '사업 관리 · 예산', base_role: 'BIZ', item_keys: ['I4'], points: 15 },
  { key: 'J2', name: '기술 위원', focus: '데이터 아키텍처', base_role: 'TEC', item_keys: ['I1'], points: 30 },
  { key: 'J3', name: '보안 위원', focus: '정보보호 · 망분리', base_role: 'QSS', item_keys: ['I2'], points: 20 },
  { key: 'J4', name: '도메인 위원', focus: '공공 데이터 정책', base_role: 'PRF', item_keys: ['I3'], points: 20 },
  { key: 'J5', name: '운영 위원', focus: '운영 · 유지보수', base_role: 'OPS', item_keys: ['I5'], points: 15 },
];
const I_P1 = [
  { key: 'I1', name: '데이터 아키텍처', points: 30, judge_key: 'J2', evidence_refs: [] },
  { key: 'I2', name: '정보보호·망분리', points: 20, judge_key: 'J3', evidence_refs: [] },
  { key: 'I3', name: '공공 데이터 이해', points: 20, judge_key: 'J4', evidence_refs: [] },
  { key: 'I4', name: '사업 관리·예산', points: 15, judge_key: 'J1', evidence_refs: [] },
  { key: 'I5', name: '운영·유지보수', points: 15, judge_key: 'J5', evidence_refs: [] },
];
const J_P4 = [
  { key: 'J1', name: '기술 위원', focus: '자연어처리 · AI 모델', base_role: 'TEC', item_keys: ['I2'], points: 25 },
  { key: 'J2', name: '인프라 위원', focus: '시스템 구조 · 연계', base_role: 'OPS', item_keys: ['I3'], points: 20 },
  { key: 'J3', name: '보안 위원', focus: '개인정보 · 망분리', base_role: 'QSS', item_keys: ['I4'], points: 20 },
  { key: 'J4', name: '사업관리 위원', focus: '일정 · 인력 · 운영', base_role: 'BIZ', item_keys: ['I5', 'I6'], points: 25 },
  { key: 'J5', name: '도메인 위원', focus: '공공 민원 서비스', base_role: 'PRF', item_keys: ['I1'], points: 10 },
];
const I_P4 = [
  { key: 'I1', name: '사업 이해도', points: 10, judge_key: 'J5', evidence_refs: [] },
  { key: 'I2', name: 'AI 상담 모델·정확도', points: 25, judge_key: 'J1', evidence_refs: [] },
  { key: 'I3', name: '시스템 구조·연계', points: 20, judge_key: 'J2', evidence_refs: [] },
  { key: 'I4', name: '개인정보 보호·보안', points: 20, judge_key: 'J3', evidence_refs: [] },
  { key: 'I5', name: '사업 관리 (일정·인력)', points: 15, judge_key: 'J4', evidence_refs: [] },
  { key: 'I6', name: '운영·유지보수', points: 10, judge_key: 'J4', evidence_refs: [] },
];
const f = (id, kind, filename, size, pages) => ({ id, kind, filename, size, pages });

function baseProposals() {
  return [
    {
      id: 'p1', title: '○○공단 차세대 데이터 플랫폼', presentation_date: '2026-11-07', d_day: 2, status: 'READY', progress: 100, stage: '완료', eta_sec: null, error: null,
      created_at: '2026-10-20T09:00:00', round_count: 6, last_practiced_at: '2026-11-04T10:00:00',
      files: [f('f_rfp1', 'RFP', '데이터플랫폼_제안요청서.pdf', 18_400_000, 96), f('f_prop1', 'PROPOSAL', '기술제안서_v5.pdf', 42_100_000, 188), f('f_qa1', 'EXPECTED_QA', '예상질문.xlsx', 88_000, null), f('f_pt1', 'PRESENTATION', '발표자료_최종.pptx', 23_500_000, 32)],
      evaluation_items: I_P1, judges: J_P1, question_count: 125,
    },
    {
      id: 'p2', title: '△△시 스마트시티 통합관제', presentation_date: '2026-11-20', d_day: 15, status: 'READY', progress: 100, stage: '완료', eta_sec: null, error: null,
      created_at: '2026-10-25T09:00:00', round_count: 1, last_practiced_at: '2026-11-02T15:00:00',
      files: [f('f_rfp2', 'RFP', '스마트시티_제안요청서.pdf', 9_200_000, 74), f('f_prop2', 'PROPOSAL', '통합관제_기술제안서.pdf', 31_000_000, 160), f('f_qa2', 'EXPECTED_QA', '예상질문.xlsx', 61_000, null)],
      evaluation_items: I_P1, judges: J_P1, question_count: 100,
    },
    {
      id: 'p3', title: '◇◇원 클라우드 전환', presentation_date: '2026-12-04', d_day: 29, status: 'READY', progress: 100, stage: '완료', eta_sec: null, error: null,
      created_at: '2026-10-28T09:00:00', round_count: 0, last_practiced_at: null,
      files: [f('f_rfp3', 'RFP', '클라우드전환_RFP.pdf', 7_000_000, 58), f('f_prop3', 'PROPOSAL', '클라우드전환_제안서.pdf', 28_000_000, 142), f('f_qa3', 'EXPECTED_QA', '예상Q&A.docx', 52_000, null)],
      evaluation_items: I_P1, judges: J_P1, question_count: 75,
    },
    {
      id: 'p4', title: '□□청 민원 AI 상담', presentation_date: '2026-11-27', d_day: 22, status: SEED === 'ready' ? 'READY' : 'ANALYZING', progress: SEED === 'ready' ? 100 : 46, stage: SEED === 'ready' ? '완료' : '질문 생성', eta_sec: SEED === 'ready' ? null : 120, error: null, analysis_started_at: new Date(Date.now() - Number(q.get('analysis_elapsed') ?? 70) * 1000).toISOString(),
      created_at: '2026-11-08T09:00:00', round_count: 0, last_practiced_at: null,
      files: [f('f_rfp4', 'RFP', '제안요청서.pdf', 12_000_000, 132), f('f_prop4', 'PROPOSAL', '기술제안서_최종.pdf', 39_000_000, 188), f('f_qa4', 'EXPECTED_QA', '예상질문_정리.xlsx', 74_000, null), f('f_pt4', 'PRESENTATION', '발표자료_v3.pptx', 21_000_000, 24)],
      evaluation_items: I_P4, judges: J_P4, question_count: 155,
    },
  ];
}

// ── 회차 ──
// 11.18 시안처럼 연습 · 실전이 섞인 기록(연1 연2 연3 실1 연4 실2). mode: 서버 값('custom' = 연습 모드 전체 질문, 'real' = 실전)
const ROUND_HISTORY = [
  { round_no: 1, mode: 'custom', started_at: '2026-10-28T15:10:00', duration_sec: 1668, indicators: ind(6, 6, 5, 7) },
  { round_no: 2, mode: 'custom', started_at: '2026-10-30T09:30:00', duration_sec: 1800, indicators: ind(5, 5, 4, 6) },
  { round_no: 3, mode: 'custom', started_at: '2026-11-01T16:40:00', duration_sec: 1745, indicators: ind(6, 6, 5, 7) },
  { round_no: 4, mode: 'real', started_at: '2026-11-02T10:05:00', duration_sec: 1840, indicators: ind(7, 7, 6, 8) },
  { round_no: 5, mode: 'custom', started_at: '2026-11-03T14:00:00', duration_sec: 1210, indicators: ind(3, 3, 2, 4), practice: '보안 위원 · 재무 위원', judge_keys: ['J3', 'J1'] },
  { round_no: 6, mode: 'real', started_at: '2026-11-04T10:00:00', duration_sec: 1790, indicators: ind(7, 8, 6, 8) },
];
const R5 = { round_no: 7, mode: 'real', started_at: '2026-11-05T14:20:00', duration_sec: 1872, indicators: ind(7, 7, 6, 8) };

// RFP 평가 항목별 점수: 회차 지표에 항목별 차이를 더해 만든다(정보보호·망분리가 가장 약함)
const ITEM_OFFSET = { I1: [2, 1, 2, 2], I2: [-3, -1, -3, -2], I3: [0, 2, 0, 0], I4: [-1, -1, 0, -1], I5: [2, 2, 1, 0] };
const clip = (v) => Math.max(1, Math.min(10, v));
function itemTableFor(indicators, items = I_P1, judges = J_P1, onlyJudges = null) {
  return items.map((it, i) => {
    const asked = !onlyJudges || onlyJudges.includes(it.judge_key);
    const off = ITEM_OFFSET[it.key] || [0, 0, 0, 0];
    const row = { item_key: it.key, name: it.name, points: it.points, judge_name: judges.find((j) => j.key === it.judge_key)?.name || null, question_count: asked ? (i === 0 ? 2 : 1) : 0 };
    IND.forEach((k, n) => { row[k] = asked ? clip(indicators[k] + off[n]) : null; });
    return row;
  });
}
// 서버 rfp_score와 같은 계산: 항목마다 (지표 4개 평균 ÷ 10 × 배점)을 더하고, 질문이 있던 항목의 배점 합으로 100점 환산
const r1 = (v) => Math.round(v * 10) / 10;
const rowMean = (row) => { const v = IND.map((k) => row[k]).filter((x) => x !== null && x !== undefined); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; };
function withExpected(table) {
  return table.map((row) => {
    const m = row.question_count && row.item_key && row.points ? rowMean(row) : null;
    return { ...row, expected: m === null ? null : r1((m / 10) * row.points), ready: m === null ? null : m >= 6 };
  });
}
function rfpOf(table) {
  const rows = table.filter((r) => r.question_count && r.item_key && r.points && rowMean(r) !== null);
  const pts = rows.reduce((a, r) => a + r.points, 0);
  return pts ? r1((rows.reduce((a, r) => a + (r.points * rowMean(r)) / 10, 0) / pts) * 100) : null;
}

const QUESTIONS_P1 = [
  { no: 1, judge: 'J5', item: 'I5', title: '운영 인력 인계', text: '하자보수 기간이 끝나면 운영 인력은 누가 맡습니까?', avg: ind2(3.8, 3.9, 3.4, 4.1), fu: 0, it: 0 },
  { no: 2, judge: 'J2', item: 'I1', title: '레이크하우스 전환 이유', text: '레이크하우스로 가는 이유가 무엇입니까?', avg: ind2(3.4, 3.7, 2.9, 3.8), fu: 1, it: 0 },
  { no: 3, judge: 'J3', item: 'I2', title: '클라우드 LLM 호출 경로', text: '망분리 환경이라고 하셨는데, 클라우드 LLM 호출은 어떤 경로로 나갑니까? 제안서 41쪽에는 그 경로가 없습니다.', avg: ind2(2.3, 3.0, 2.3, 3.0), fu: 1, it: 1 },
  { no: 4, judge: 'J1', item: 'I4', title: '투입 인력 불일치', text: '투입 인력이 제안서 12명, 발표자료 10명입니다. 어느 쪽이 맞습니까?', avg: ind2(2.6, 3.2, 2.4, 3.4), fu: 1, it: 0 },
  { no: 5, judge: 'J4', item: 'I3', title: '품질 지표 기준', text: '품질 지표 98%는 무엇을 기준으로 잰 숫자입니까?', avg: ind2(3.5, 3.7, 3.0, 4.0), fu: 0, it: 0 },
  { no: 6, judge: 'J3', item: 'I2', title: '비식별 처리 단계', text: '개인정보 비식별 처리는 어느 단계에서 합니까?', avg: ind2(2.6, 3.0, 2.4, 3.4), fu: 1, it: 0 },
  { no: 7, judge: 'J2', item: 'I1', title: '실시간 수집 지연', text: '실시간 수집 지연은 몇 초까지 허용합니까?', avg: ind2(3.6, 3.8, 3.2, 3.9), fu: 0, it: 0 },
  { no: 8, judge: 'J4', item: null, title: '경쟁 우위', text: '이 정도 규모면 다른 업체도 충분히 하지 않습니까?', avg: ind2(null, 3.2, 2.9, 3.4), fu: 0, it: 1 },
  { no: 9, judge: 'J2', item: 'I1', title: 'DW 이관 순서', text: '기존 DW 데이터는 어떤 순서로 옮깁니까?', avg: ind2(3.8, 3.9, 3.2, 4.0), fu: 1, it: 0 },
];
const INTERRUPT = { judge: 'J1', text: '잠깐만요. 그 전용 회선 비용은 예산 어디에 들어가 있습니까?', reason: '답변에 전용 회선 비용이 빠져 예산 반영 여부를 확인' };

function scoresFor(avg, protectedKey) {
  const out = {};
  for (const k of IND) {
    const a = avg[k];
    if (a === null) { out[k] = { by_judge: {}, excluded: [], protected: [], avg: null, reason: '정량 근거를 묻는 질문이 아니어서 채점하지 않았습니다.' }; continue; }
    const base = Math.round(a);
    out[k] = { by_judge: { J1: base, J2: Math.min(10, base + 2), J3: base, J4: Math.max(1, base - 2), J5: base }, excluded: ['J2', 'J4'], protected: protectedKey ? [protectedKey] : [], avg: a, reason: '답변의 근거와 결론이 질문 요지와 대체로 맞습니다.' };
  }
  return out;
}

function buildReport(roundNo, indicators, prevIndicators) {
  const delta = (k) => (prevIndicators ? Math.round((indicators[k] - prevIndicators[k]) * 10) / 10 : null);
  const questions = QUESTIONS_P1.map((qq) => {
    const tid = `t${qq.no}`;
    const thread = [
      { kind: 'QUESTION', judge_key: qq.judge, text: qq.text, turn_id: tid },
      { kind: 'ANSWER', text: '제안서 기준으로 말씀드리면, 단계별로 나누어 진행하고 세부 수치는 부록에 정리해 두었습니다.', turn_id: tid, duration_sec: 18 },
    ];
    const ev = [{ file_id: 'f_prop1', file_name: '기술제안서_v5.pdf', locator: 'p.27', section: '2.3 추진 전략', quote: '단계별 전환 계획과 검증 기준을 착수 보고 시 확정한다.' }];
    let feedback = '결론부터 말한 점은 좋았지만, 제안서 쪽수와 수치를 함께 대지 않아 설득력이 떨어졌습니다.';
    let model = '"결론은 ○○입니다. 근거는 제안서 27쪽 추진 전략에 있고, 수치는 부록 3에 정리했습니다."';
    let scores = scoresFor(qq.avg, qq.judge);
    if (qq.no === 3) {
      thread.length = 0;
      thread.push(
        { kind: 'QUESTION', judge_key: 'J3', text: qq.text, turn_id: 't3' },
        { kind: 'ANSWER', text: '공단 내부망과 AWS를 전용 회선으로 연결하고, LLM 호출은 그 회선 안의 프라이빗 엔드포인트로만 나가도록 구성합니다. 외부 인터넷은 거치지 않습니다. 그리고 회선은…', turn_id: 't3', duration_sec: 24 },
        { kind: 'INTERRUPTION', judge_key: 'J1', text: INTERRUPT.text, turn_id: 't3i', reason: INTERRUPT.reason },
        { kind: 'ANSWER', text: '그 부분은 확인해서 말씀드리겠습니다.', turn_id: 't3i', duration_sec: 6 },
      );
      scores = {
        accuracy: { by_judge: { J1: 6, J2: 4, J3: 2, J4: 6, J5: 4 }, excluded: ['J1', 'J3'], protected: ['J3'], avg: 5, reason: '41쪽에 없는 경로를 있는 것처럼 답했고, 회선 비용(112쪽)을 대지 못했습니다.' },
        logic: { by_judge: { J1: 6, J2: 8, J3: 4, J4: 6, J5: 6 }, excluded: ['J2', 'J3'], protected: ['J3'], avg: 6, reason: '경로 설명은 질문 요지에 맞지만, 예산 답변에 결론이 없습니다.' },
        persuasion: { by_judge: { J1: 4, J2: 6, J3: 2, J4: 4, J5: 6 }, excluded: ['J2', 'J3'], protected: ['J3'], avg: 5, reason: '수치와 쪽수 없이 "확인해서 말씀드리겠다"로 끝냈습니다.' },
        attitude: { by_judge: { J1: 6, J2: 6, J3: 4, J4: 8, J5: 6 }, excluded: ['J3', 'J4'], protected: ['J3'], avg: 6, reason: '끼어들기에도 차분했지만 "41쪽에 없다"는 지적을 인정하지 않았습니다.' },
      };
      ev.length = 0;
      ev.push(
        { file_id: 'f_prop1', file_name: '기술제안서_v5.pdf', locator: 'p.41', section: '3.4 보안 아키텍처', quote: '내부망과 클라우드 구간은 망연계 솔루션으로 분리하며, 세부 구성은 착수 후 확정한다.' },
        { file_id: 'f_prop1', file_name: '기술제안서_v5.pdf', locator: 'p.112', section: '7.2 인프라 예산', quote: '전용 회선(10Gbps, 이중화) 구축·운영 3.2억 원' },
        { file_id: 'f_rfp1', file_name: '제안요청서.pdf', locator: 'p.58', section: '보안 요구사항 SER-004', quote: '외부 클라우드 서비스 연계 시 데이터 전송 경로와 통제 방안을 제시할 것' },
      );
      feedback = '경로는 맞게 설명했지만 "41쪽에 없다"는 지적을 인정하지 않았고, 예산 질문에는 112쪽에 있는 숫자를 대지 못했습니다.';
      model = '"41쪽에는 빠져 있어 보완 자료로 드리겠습니다. 경로는 내부망, 전용 회선, AWS 프라이빗 엔드포인트 순입니다. 회선 비용은 112쪽 인프라 예산 3.2억 원에 들어 있습니다."';
    } else if (qq.fu) {
      thread.push({ kind: 'FOLLOWUP', judge_key: qq.judge, text: '그 수치는 어떤 기준으로 산정했습니까?', turn_id: `${tid}f` },
        { kind: 'ANSWER', text: '과거 유사 사업 실적을 기준으로 산정했습니다.', turn_id: `${tid}f`, duration_sec: 9 });
    } else if (qq.it) {
      thread.push({ kind: 'INTERRUPTION', judge_key: 'J1', text: '그래서 차별점이 정확히 무엇입니까?', turn_id: `${tid}i`, reason: '답변이 일반론으로 길어져 핵심 차별점을 확인' },
        { kind: 'ANSWER', text: '공공 데이터 플랫폼 구축 경험 세 건과 전담 운영 조직입니다.', turn_id: `${tid}i`, duration_sec: 8 });
    }
    return {
      question_id: `q${qq.no}`, no: qq.no, title: qq.title, judge_key: qq.judge, item_key: qq.item,
      followup_count: qq.fu, interruption_count: qq.it, thread, scores, avg: qq.avg, evidence: ev,
      feedback, model_answer: model, audit: { status: 'PASSED', revisions: 0 },
    };
  });
  if (V2) {
    const E = (file_id, file_name, locator, section, quote) => ({ file_id, file_name, locator, section, quote });
    const q3 = questions.find((x) => x.no === 3), q4 = questions.find((x) => x.no === 4);
    q3.claim_checks = [
      { claim: '회선 비용은 112쪽 인프라 예산 3.2억 원에 들어 있다', verdict: 'SUPPORTED', reason: '112쪽 7.2 인프라 예산에 같은 금액이 있습니다.', evidence: E('f_prop1', '기술제안서_v5.pdf', 'p.112', '7.2 인프라 예산', '전용 회선(10Gbps, 이중화) 구축·운영 3.2억 원') },
      { claim: '세부 망 구성은 이미 확정되어 있다', verdict: 'CONTRADICTED', reason: '41쪽에는 "세부 구성은 착수 후 확정한다"고 적혀 있습니다.', evidence: E('f_prop1', '기술제안서_v5.pdf', 'p.41', '3.4 보안 아키텍처', '내부망과 클라우드 구간은 망연계 솔루션으로 분리하며, 세부 구성은 착수 후 확정한다.') },
      { claim: 'AWS와 전용 회선으로 직접 연결한다', verdict: 'NOT_FOUND', reason: '제안서에서 AWS 전용 회선 연결 구성을 찾지 못했습니다.', evidence: null },
      { claim: '외부 인터넷은 거치지 않는다', verdict: 'UNCLEAR', reason: '관련 문장이 있지만 클라우드 구간까지 포함하는지 분명하지 않습니다.', evidence: null },
    ];
    q3.claim_summary = { supported: 1, contradicted: 1, not_found: 1, unclear: 1 };
    q3.gap = { requirement: 'SER-004 외부 클라우드 연계 시 데이터 전송 경로와 통제 방안 제시', status: 'UNRESOLVED', reason: 'RFP는 전송 경로를 요구하지만 제안서 41쪽은 "착수 후 확정"으로 미뤘고, 답변에서도 문서 근거를 대지 못했습니다.',
      rfp: E('f_rfp1', '제안요청서.pdf', 'p.58', '보안 요구사항 SER-004', '외부 클라우드 서비스 연계 시 데이터 전송 경로와 통제 방안을 제시할 것'),
      proposal: [E('f_prop1', '기술제안서_v5.pdf', 'p.41', '3.4 보안 아키텍처', '내부망과 클라우드 구간은 망연계 솔루션으로 분리하며, 세부 구성은 착수 후 확정한다.')] };
    q4.claim_checks = [
      { claim: '투입 인력은 12명이다', verdict: 'CONTRADICTED', reason: '발표자료 14장에는 10명으로 되어 있습니다.', evidence: E('f_pt1', '발표자료_최종.pptx', 'slide:14', '추진 체계', '총 투입 인력 10명') },
      { claim: 'PM은 상주한다', verdict: 'SUPPORTED', reason: '제안서 88쪽에 PM 상주가 명시되어 있습니다.', evidence: E('f_prop1', '기술제안서_v5.pdf', 'p.88', '6.1 투입 인력', 'PM은 사업 기간 동안 상주한다.') },
    ];
    q4.claim_summary = { supported: 1, contradicted: 1, not_found: 0, unclear: 0 };
  }
  const mean = (o) => { const v = IND.map((k) => o[k]).filter((x) => x !== null); return v.reduce((a, b) => a + b, 0) / v.length; };
  questions.sort((a, b) => mean(a.avg) - mean(b.avg));
  return {
    round_no: roundNo, date: R5.started_at, duration_sec: 1872, counts: { questions: 9, followups: 5, interruptions: 2 }, rfp_threshold: 85,
    scale: 10, ...(q.get('converted') === '1' ? { scale_converted_from: 5 } : {}),
    indicators: Object.fromEntries(IND.map((k) => [k, { avg: indicators[k], delta: delta(k) }])),
    lowest_indicator: IND.reduce((m, k) => (indicators[k] < indicators[m] ? k : m), 'accuracy'),
    item_table: withExpected(itemTableFor(indicators)),
    weakest_note: `정보보호·망분리 항목의 정확성 ${clip(indicators.accuracy - 3)}, 설득력 ${clip(indicators.persuasion - 3)}로 이번 회차에서 가장 약합니다.`,
    ...(V2 ? {
      claim_summary: { supported: 2, contradicted: 2, not_found: 1, unclear: 1 },
      gap_summary: { asked: 1, resolved: 0, unresolved: 1 },
      gap_findings: ['SER-004 클라우드 전송 경로: 제안서 41쪽이 "착수 후 확정"으로 미뤄 해명 부족', '투입 인력 12명(제안서)과 10명(발표자료)이 서로 다름'],
    } : {}),
    questions,
  };
}

// ── 상태 ──
const db = {
  user: SEED === 'loggedout' ? null : { id: 'u1', email: 'hansol.kim@sk.com', role: q.get('admin') === '1' ? 'ADMIN' : 'USER', name: '김한솔' },
  proposals: SEED === 'empty' ? [] : baseProposals(),
  rounds: {}, // rid → round
  trash: [], // 삭제된 제안(관리자 '삭제된 제안')
  panels: {}, // pid → { prep, history } (심사위원 구성)
  // v6 시안: 구성 저장 라이브러리(내 구성 · 공유 구성). 공유 구성은 다른 사용자가 저장한 것
  presets: [
    { id: 'L1', name: "내 리허설용 (공격 위주)", projectName: "○○공단 차세대 데이터 플랫폼", ownerName: "나", mine: true, at: Date.now() - 1 * 86400000, panel: [{"key": "J1", "role": "임원", "stance": "hostile", "face": "m6", "sub": "원가 · 예산"}, {"key": "J2", "role": "팀장", "stance": "hostile", "face": "m3", "sub": "품질 · 테스트"}, {"key": "J3", "role": "실무진", "stance": "hostile", "face": "f1", "sub": "개인정보"}] },
    { id: 'L2', name: "공공 SI 기술 중심", projectName: "△△시 스마트시티 통합관제", ownerName: "김한솔", mine: false, at: Date.now() - 2 * 86400000, panel: [{"key": "J2", "role": "실무진", "stance": "neutral", "face": "m3", "sub": "아키텍처"}, {"key": "J3", "role": "팀장", "stance": "neutral", "face": "f1", "sub": "정보보호 관리"}, {"key": "J5", "role": "실무진", "stance": "friendly", "face": "m8", "sub": "유지보수"}] },
    { id: 'L3', name: "공공 예산 심사 대비", projectName: "◇◇원 클라우드 전환", ownerName: "이준영", mine: false, at: Date.now() - 4 * 86400000, panel: [{"key": "J1", "role": "임원", "stance": "hostile", "face": "m6", "sub": "사업비 산정"}, {"key": "J4", "role": "대학교수", "stance": "neutral", "face": "f4", "sub": "정책 · 제도"}, {"key": "J5", "role": "팀장", "stance": "neutral", "face": "m8", "sub": "서비스 운영"}] },
    { id: 'L4', name: "금융권 보안 깐깐 구성", projectName: "◎◎은행 차세대 뱅킹", ownerName: "이성환", mine: false, at: Date.now() - 6 * 86400000, panel: [{"key": "J2", "role": "팀장", "stance": "hostile", "face": "m3", "sub": "품질 · 테스트"}, {"key": "J3", "role": "실무진", "stance": "hostile", "face": "f1", "sub": "개인정보"}, {"key": "J1", "role": "임원", "stance": "hostile", "face": "m6", "sub": "원가 · 예산"}, {"key": "J4", "role": "대학교수", "stance": "hostile", "face": "f4", "sub": "정책 · 제도"}, {"key": "J5", "role": "팀장", "stance": "hostile", "face": "m8", "sub": "장애 대응"}] },
  ],
  events: [
    { id: 'e1', title: '보안 파트 리허설', start_date: '2026-11-18', end_date: '2026-11-18', all_day: false, start_time: '16:00', end_time: '17:00', project_id: 'p1', project_title: '○○공단 차세대 데이터 플랫폼' },
    { id: 'e2', title: '발표자료 최종 검토', start_date: '2026-11-19', end_date: '2026-11-19', all_day: false, start_time: '14:00', end_time: '15:00', project_id: 'p1', project_title: '○○공단 차세대 데이터 플랫폼' },
    { id: 'e3', title: '클라우드 전환 착수 회의', start_date: '2026-11-30', end_date: '2026-11-30', all_day: true, start_time: null, end_time: null, project_id: 'p3', project_title: '◇◇원 클라우드 전환' },
  ],
  account: { name: '김한솔', dept: '공공사업본부', title: 'PM' },
};
if (SEED !== 'empty') {
  // 관리자 화면 '삭제된 제안' 예시(다른 사용자가 지운 제안)
  db.trash.push({ id: 'p9', title: '◎◎시 교통 빅데이터 분석', presentation_date: '2026-12-15', deleted_at: '2026-11-16T11:20:00', owner_id: 'u2', owner_email: 'minho.jung@sk.com', owner_name: '정민호', round_count: 2,
    _p: { id: 'p9', title: '◎◎시 교통 빅데이터 분석', presentation_date: '2026-12-15', d_day: 27, status: 'READY', progress: 100, stage: '완료', eta_sec: null, error: null, created_at: '2026-11-01T09:00:00', round_count: 0, last_practiced_at: null,
      files: [f('f_rfp9', 'RFP', '교통빅데이터_RFP.pdf', 6_000_000, 48), f('f_prop9', 'PROPOSAL', '교통빅데이터_제안서.pdf', 22_000_000, 120)], evaluation_items: I_P1, judges: J_P1, question_count: 80 } });
}
function addRound(pid, h, status = 'REPORTED') {
  const rid = `r${pid}_${h.round_no}`;
  db.rounds[rid] = {
    round_id: rid, proposal_id: pid, round_no: h.round_no, status, started_at: h.started_at, ended_at: h.started_at, duration_sec: h.duration_sec,
    mode: h.mode || 'real', practice: h.practice || null, judge_keys: h.judge_keys || null,
    time_limit_sec: 1800, indicators: h.indicators, report_progress: status === 'REPORTED' ? 100 : 0, report_stage: null,
    turns: QUESTIONS_P1.map((qq) => ({ id: `t${qq.no}`, kind: 'QUESTION', judge_key: qq.judge, text: qq.text, answer: { transcript: '…', duration_sec: 18, audio_file: `t${qq.no}.webm` } })),
    counts: { questions: 9, followups: 5, interruptions: 2 },
  };
  return rid;
}
if (SEED !== 'empty') {
  ROUND_HISTORY.forEach((r) => addRound('p1', r));
  addRound('p2', { round_no: 1, mode: 'custom', started_at: '2026-11-02T15:00:00', duration_sec: 1712, indicators: ind(6, 5, 6, 7) });
  if (SEED === 'reporting' || SEED === 'after') {
    const rid = addRound('p1', R5, SEED === 'after' ? 'REPORTED' : 'REPORTING');
    if (SEED === 'reporting') { db.rounds[rid].report_progress = 72; db.rounds[rid].report_stage = 'RFP 항목별 정리'; }
    if (SEED === 'after') { const p = db.proposals[0]; p.round_count = 7; p.last_practiced_at = R5.started_at; }
  }
}

const ref = (file_id, file_name, source_type, locator, label, section, quote) => ({ file_id, file_name, source_type, locator, label, section, quote });
const ALIGN_P4 = [
  { id: 'a1', requirement: '상담 응답 정확도 90% 이상을 검증 데이터셋으로 입증할 것', item_key: 'I2', status: 'CONTRADICTED', severity: 3, mandatory: true, guard: 'numeric_mismatch',
    reason: 'RFP는 90% 이상을 요구하지만 제안서는 시범 운영 정확도 85%를 목표로 적었습니다.',
    rfp_ref: ref('f_rfp4', '제안요청서.pdf', 'RFP', 'p.47', 'p.47', '4.3 성능 요구사항 PER-002', 'AI 상담 응답 정확도는 검증 데이터셋 기준 90% 이상이어야 한다.'),
    proposal_refs: [ref('f_prop4', '기술제안서_최종.pdf', 'PROPOSAL', 'p.63', 'p.63', '3.2 모델 성능 목표', '시범 운영 단계에서 응답 정확도 85%를 1차 목표로 한다.')] },
  { id: 'a2', requirement: '개인정보 비식별 처리 절차와 책임자를 제시할 것', item_key: 'I4', status: 'MISSING', severity: 3, mandatory: true, guard: null,
    reason: '제안서에서 비식별 처리 단계와 책임 주체를 찾지 못했습니다.',
    rfp_ref: ref('f_rfp4', '제안요청서.pdf', 'RFP', 'p.58', 'p.58', '5.1 보안 요구사항 SER-007', '민원 데이터의 비식별 처리 절차, 처리 시점, 책임자를 명시할 것'), proposal_refs: [] },
  { id: 'a3', requirement: '기존 민원 시스템과 실시간 연계 방안', item_key: 'I3', status: 'PARTIAL', severity: 2, mandatory: false, guard: null,
    reason: '연계 방식은 적었지만 장애 시 대체 경로가 빠져 있습니다.',
    rfp_ref: ref('f_rfp4', '제안요청서.pdf', 'RFP', 'p.52', 'p.52', '4.5 연계 요구사항', '기존 민원 시스템과 실시간 연계하고 장애 시 대체 경로를 제시할 것'),
    proposal_refs: [ref('f_prop4', '기술제안서_최종.pdf', 'PROPOSAL', 'p.71', 'p.71', '3.6 시스템 연계', '기존 민원 시스템과 REST API로 실시간 연계한다.')] },
  { id: 'a4', requirement: '상담 이력 보관 기간 명시', item_key: 'I4', status: 'UNVERIFIABLE', severity: 1, mandatory: false, guard: null,
    reason: 'RFP 문구가 모호해 판단하기 어렵습니다.', rfp_ref: ref('f_rfp4', '제안요청서.pdf', 'RFP', 'p.60', 'p.60', '5.3 기록 관리', '상담 이력은 관련 규정에 따라 보관한다.'), proposal_refs: [] },
  { id: 'a5', requirement: '투입 인력 구성과 역할', item_key: 'I5', status: 'ADDRESSED', severity: 1, mandatory: true, guard: null,
    reason: '역할별 인력과 투입 기간이 명시되어 있습니다.', rfp_ref: ref('f_rfp4', '제안요청서.pdf', 'RFP', 'p.30', 'p.30', '3.1 사업 관리', '투입 인력의 역할과 기간을 제시할 것'),
    proposal_refs: [ref('f_prop4', '기술제안서_최종.pdf', 'PROPOSAL', 'p.88', 'p.88', '6.1 투입 인력', 'PM 1, AI 엔지니어 4, 백엔드 3, QA 2 등 총 12명을 투입한다.')] },
];
function alignFields(p) {
  if (!V2) return {};
  if (p.id !== 'p4' && p.id !== 'p1') return { alignment_summary: null, alignment_status: null, gap_question_count: 0, alignment: [] };
  if (ALIGN_MODE === 'null') return { alignment_summary: null, alignment_status: null, gap_question_count: 0, alignment: [] };
  if (ALIGN_MODE === 'failed') return { alignment_summary: null, alignment_status: 'FAILED', gap_question_count: 0, alignment: [] };
  return { alignment_summary: { addressed: 7, partial: 3, contradicted: 1, missing: 1, unverifiable: 1 }, alignment_status: 'OK', gap_question_count: 2, alignment: ALIGN_P4 };
}

// 시연 촬영용: only=p4,p1 (보일 제안서만), retitle=p4:새 제목 (여러 개면 | 로 구분)
if (q.get('only')) { const keep = new Set(q.get('only').split(',')); db.proposals = db.proposals.filter((x) => keep.has(x.id)); }
for (const pair of (q.get('retitle') || '').split('|').filter(Boolean)) {
  const i = pair.indexOf(':'); const pr = db.proposals.find((x) => x.id === pair.slice(0, i));
  if (pr) pr.title = pair.slice(i + 1);
}

function proposalSummary(p) {
  const rounds = Object.values(db.rounds).filter((r) => r.proposal_id === p.id && r.status === 'REPORTED').sort((a, b) => a.round_no - b.round_no);
  const last = rounds[rounds.length - 1], prev = rounds[rounds.length - 2];
  let latest = null;
  if (last) {
    const key = IND.reduce((m, k) => (last.indicators[k] < last.indicators[m] ? k : m), 'accuracy');
    latest = {
      round_id: last.round_id, round_no: last.round_no, indicators: last.indicators,
      lowest: { key, value: last.indicators[key], delta: prev ? Math.round((last.indicators[key] - prev.indicators[key]) * 10) / 10 : null },
      warning: p.id === 'p1' && rounds.length >= 2 ? `보안 항목 질문의 정확성이 ${rounds.length}회 내내 가장 낮습니다` : null,
    };
  }
  const { files, evaluation_items, judges, question_count, ...rest } = p;
  void files; void evaluation_items; void judges; void question_count;
  const al = alignFields(p);
  return { ...rest, has_presentation: (files || []).some((x) => x.kind === 'PRESENTATION'), latest, ...('alignment_summary' in al ? { alignment_summary: al.alignment_summary } : {}) };
}

// 용어 사전 픽스처(제안별, 처음 조회할 때 자동 용어로 채움)
const MOCK_TERMS = [['레이크하우스', 'noun', 9], ['SER-004', 'id', 4], ['망연계', 'noun', 7], ['VDI', 'acronym', 5], ['프라이빗 엔드포인트', 'phrase', 3], ['99.5%', 'number', 2]];
function termList(pid) {
  db.terms = db.terms || {};
  if (!db.terms[pid]) db.terms[pid] = MOCK_TERMS.map(([term, kind, freq], i) => ({ id: `t_${pid}_${i}`, term, kind, source: 'auto', freq }));
  return db.terms[pid];
}

function json(status, body) { return { status, body: clone(body) }; }
const findP = (id) => db.proposals.find((p) => p.id === id);

function tickAnalysis() {
  if (FREEZE) return;
  for (const p of db.proposals) {
    if (p.status !== 'ANALYZING') continue;
    p.progress = Math.min(100, p.progress + 6);
    p.stage = p.progress < 15 ? '문서 읽기' : p.progress < 30 ? '근거 색인' : p.progress < 40 ? '평가 항목 추출' : p.progress < 50 ? '심사위원 구성' : p.progress < 100 ? '질문 생성' : '완료';
    p.eta_sec = Math.max(0, Math.round((100 - p.progress) * 2.6));
    if (p.progress >= 100) { p.status = 'READY'; p.eta_sec = null; }
  }
}

const BAD_EXT = /\.(zip|exe|hwpx?\.zip|7z|rar|jpg|png)$/i;
const OK_EXT = /\.(pdf|docx|txt|md|xlsx|pptx|hwpx|hwp)$/i;
function validateFiles(form, required) {
  const errors = {};
  for (const key of ['rfp', 'proposal', 'expected_qa', 'presentation']) {
    const file = form.get(key);
    if (!file || typeof file === 'string' || !file.name) {
      if (required && key !== 'presentation') errors[key] = '파일을 올려 주세요.';
      continue;
    }
    if (BAD_EXT.test(file.name) || !OK_EXT.test(file.name)) errors[key] = '지원하지 않는 형식입니다. PDF, HWP, HWPX로 올려 주세요.';
    else if (/암호|locked/i.test(file.name)) errors[key] = '암호가 걸린 PDF는 읽을 수 없습니다. 암호를 풀고 다시 올려 주세요.';
  }
  return errors;
}

// ── 진행 중 회차 시뮬레이션 ──
function turnFor(round, idx) {
  const qq = QUESTIONS_P1[idx];
  if (!qq) return null;
  return { turn_id: `${round.round_id}_t${qq.no}`, kind: 'QUESTION', judge_key: qq.judge, text: qq.text, question_no: qq.no };
}

export async function handle(method, url, opts = {}) {
  await sleep(LATENCY);
  const u = new URL(url, location.origin);
  const path = u.pathname;
  let m;
  const SAMPLE = '공단 내부망과 AWS를 전용 회선으로 연결하고, LLM 호출은 그 회선 안의 프라이빗 엔드포인트로만 나가도록 구성합니다.';
  if (path === '/api/stt-benchmark/partial') return json(200, { model: opts.form?.get('model') || 'sensevoice', text: SAMPLE.slice(0, 40), seconds: 0.2, partial: true });
  if (path === '/api/stt-benchmark/turn-decision') return json(200, { results: [{ text: SAMPLE }], turn_decision: { choice: 'complete', reason: 'mock' } });
  // 인증
  if (path === '/api/auth/me') return json(200, { user: db.user });
  if (path === '/api/auth/login' || path === '/api/auth/register') {
    const body = opts.json || {};
    if (!body.email || !body.password) return json(422, { detail: [{ msg: 'required' }] });
    if (String(body.password).length < 12) return json(422, { detail: [{ msg: 'short' }] });
    db.user = { id: 'u1', email: body.email, role: 'USER' };
    return json(200, { user: db.user });
  }
  if (path === '/api/auth/logout') { db.user = null; return json(200, { ok: true }); }
  if (!db.user) return json(401, { error: '로그인이 필요합니다.' });

  if (path === '/api/proposals' && method === 'GET') { tickAnalysis(); return json(200, { proposals: db.proposals.map(proposalSummary) }); }
  if (path === '/api/proposals' && method === 'POST') {
    const form = opts.form;
    const errors = validateFiles(form, true);
    if (Object.keys(errors).length) return json(422, { error: `파일 ${Object.keys(errors).length}개를 바꿔야 등록할 수 있습니다.`, files: errors });
    const id = uid('p');
    const files = [];
    for (const [key, kind] of [['rfp', 'RFP'], ['proposal', 'PROPOSAL'], ['expected_qa', 'EXPECTED_QA'], ['presentation', 'PRESENTATION']]) {
      const file = form.get(key);
      if (file && file.name) files.push(f(uid('f'), kind, file.name, file.size, null));
    }
    const p = { id, title: form.get('title'), presentation_date: form.get('presentation_date') || null, d_day: 20, status: 'ANALYZING', progress: 0, stage: '문서 읽기', eta_sec: 260, error: null, created_at: new Date().toISOString(), analysis_started_at: new Date().toISOString(), round_count: 0, last_practiced_at: null, files, evaluation_items: I_P4, judges: J_P4, question_count: 0 };
    db.proposals.push(p);
    return json(202, { proposal: proposalSummary(p) });
  }
  if ((m = /^\/api\/proposals\/([^/]+)$/.exec(path))) {
    const p = findP(m[1]);
    if (!p) return json(404, { error: '제안서를 찾을 수 없습니다.' });
    if (method === 'GET') {
      const { latest, ...s } = proposalSummary(p); void latest;
      return json(200, { ...s, files: p.files, evaluation_items: p.evaluation_items, judges: p.judges, question_count: p.question_count, ...alignFields(p) });
    }
    if (method === 'DELETE') {
      // 11.18: 삭제는 휴지통으로(관리자가 되돌리기 · 완전 삭제)
      db.proposals.splice(db.proposals.indexOf(p), 1);
      db.trash.unshift({ id: p.id, title: p.title, presentation_date: p.presentation_date, deleted_at: new Date().toISOString(), owner_id: db.user.id, owner_email: db.user.email, owner_name: db.account.name, round_count: p.round_count, _p: p });
      return json(200, { deleted: true });
    }
  }
  if ((m = /^\/api\/proposals\/([^/]+)\/reanalyze$/.exec(path))) {
    const p = findP(m[1]); if (!p) return json(404, {});
    Object.assign(p, { status: 'ANALYZING', progress: 0, stage: '문서 읽기', error: null, eta_sec: 260, analysis_started_at: new Date().toISOString() });
    return json(202, { proposal: proposalSummary(p) });
  }
  if ((m = /^\/api\/proposals\/([^/]+)\/evidence$/.exec(path))) {
    const loc = u.searchParams.get('locator') || 'p.41';
    const page = Number((/\d+/.exec(loc) || ['41'])[0]);
    const fileId = u.searchParams.get('file_id');
    const fileName = db.proposals.flatMap((x) => x.files || []).find((x) => x.id === fileId)?.filename || (fileId === 'f_rfp1' ? '제안요청서.pdf' : '기술제안서_v5.pdf');
    const quote = u.searchParams.get('quote') || '내부망과 클라우드 구간은 망연계 솔루션으로 분리하며, 세부 구성은 착수 후 확정한다.';
    const before = page === 41 ? '공단 내부망은 업무망과 인터넷망으로 분리하며, 사용자 접근은 VDI를 통해서만 허용한다.\n' : '앞 문단: 이 절은 해당 요구사항에 대한 제안 내용을 설명한다.\n';
    const after = page === 41 ? '\n데이터 반출은 승인 절차를 거쳐 비식별화된 데이터에 한해 허용한다.' : '\n뒤 문단: 세부 수행 방안은 착수 보고 시 확정한다.';
    const section = page === 41 ? '3.4 보안 아키텍처' : page === 112 ? '7.2 인프라 예산' : page === 58 && fileId === 'f_rfp1' ? '보안 요구사항 SER-004' : '해당 절';
    return json(200, { file_name: fileName, locator: loc, section, text: before + quote + after, highlight: { start: before.length, end: before.length + quote.length }, page_no: page, page_count: fileId === 'f_rfp1' ? 96 : 188 });
  }
  if ((m = /^\/api\/proposals\/([^/]+)\/rounds$/.exec(path)) && method === 'POST') {
    const p = findP(m[1]); if (!p) return json(404, {});
    if (p.status !== 'READY') return json(409, { error: '자료 분석이 끝나야 시작할 수 있습니다.' });
    const roundNo = p.round_count + 1;
    const rid = uid('round');
    const o = opts.json || {};
    const round = { round_id: rid, proposal_id: p.id, round_no: roundNo, mode: o.mode || 'real', judge_keys: o.judge_keys || null, practice: o.section_name || null, status: 'IN_PROGRESS', started_at: new Date().toISOString(), duration_sec: null, time_limit_sec: 1800, idx: 0, interrupted: false, turns: [], counts: { questions: 1, followups: 0, interruptions: 0 }, report_progress: 0 };
    db.rounds[rid] = round;
    const turn = turnFor(round, 0);
    round.current = turn;
    return json(200, { round_id: rid, round_no: roundNo, time_limit_sec: 1800, judges: p.judges, turn });
  }
  if ((m = /^\/api\/proposals\/([^/]+)\/dashboard$/.exec(path))) {
    const rounds = Object.values(db.rounds).filter((r) => r.proposal_id === m[1] && r.round_no).sort((a, b) => a.round_no - b.round_no);
    const done = rounds.filter((r) => r.status === 'REPORTED');
    return json(200, {
      rounds: rounds.map((r) => ({ round_id: r.round_id, round_no: r.round_no, started_at: r.started_at, duration_sec: r.duration_sec, indicators: r.status === 'REPORTED' ? r.indicators : null, status: r.status,
        mode: r.mode || 'real', practice: r.practice || null, judge_count: (r.judge_keys || J_P1).length, rfp_score: r.status === 'REPORTED' ? roundRfp(r) : null })),
      rfp_threshold: 85,
      trend: Object.fromEntries(IND.map((k) => [k, done.map((r) => r.indicators[k])])),
      frequent_low: m[1] === 'p1' && done.length >= 2 ? [
        { question_text: '클라우드 LLM 호출 경로는 어떻게 됩니까?', judge_name: '보안 위원', item_name: '정보보호·망분리', count: Math.min(4, done.length), low_indicators: ['accuracy', 'persuasion'] },
        { question_text: '투입 인력 12명과 10명, 어느 쪽이 맞습니까?', judge_name: '재무 위원', item_name: '사업 관리·예산', count: 3, low_indicators: ['accuracy', 'persuasion'] },
        { question_text: '레이크하우스 전환 비용은 계산하셨습니까?', judge_name: '기술 위원', item_name: '데이터 아키텍처', count: 2, low_indicators: ['persuasion'] },
      ] : [],
      insights: m[1] === 'p1' && done.length >= 3 ? {
        caution: [`정보보호·망분리 항목의 정확성이 ${done.length}회 내내 5점 이하`, '"확인해서 말씀드리겠다"로 끝낸 답변이 누적 5회'],
        improve: [`설득력 4 → ${done[done.length - 1].indicators.persuasion}: 숫자 근거를 바로 대기 시작`, '끼어들기 뒤 원래 답변으로 돌아가는 연습'],
        keep: ['운영·유지보수 항목은 3회 연속 모든 지표 7 이상', '결론부터 말하는 답변이 늘었습니다'],
      } : { caution: [], improve: [], keep: [] },
    });
  }
  if ((m = /^\/api\/rounds\/([^/]+)(\/[a-z-]+)?$/.exec(path))) {
    const round = db.rounds[m[1]];
    if (!round) return json(404, { error: '회차를 찾을 수 없습니다.' });
    const action = m[2] || '';
    if (action === '' && method === 'GET') {
      if (round.status === 'REPORTING' && !FREEZE) {
        round.report_progress = Math.min(100, round.report_progress + 12);
        const st = ['답변을 글로 정리', '4개 지표로 채점', 'RFP 항목별 정리', '근거와 피드백 작성'];
        round.report_stage = st[Math.min(3, Math.floor(round.report_progress / 25))];
        if (round.report_progress >= 100) { round.status = 'REPORTED'; round.indicators = R5.indicators; const p = findP(round.proposal_id); p.round_count = Math.max(p.round_count, round.round_no); p.last_practiced_at = round.started_at; }
      }
      // 백엔드 계약: turn(복귀 선택 대기 중이면 null), current_turn_id, pending_return
      const { current, pending, interruption, awaitingReturn, ...pub } = round;
      void pending; void interruption;
      return json(200, { ...pub, judges: findP(round.proposal_id)?.judges, turn: awaitingReturn ? null : (current || null), current_turn_id: current?.turn_id || null, pending_return: awaitingReturn ? pendingReturn(round) : null, eta_sec: Math.round((100 - round.report_progress) * 2.2) });
    }
    if (action === '' && method === 'DELETE') { delete db.rounds[m[1]]; const p = findP(round.proposal_id); if (p && round.status === 'REPORTED') p.round_count = Math.max(0, p.round_count - 1); return json(200, { ok: true }); }
    if (action === '/report') {
      if (round.status !== 'REPORTED') return round.status === 'REPORTING' ? json(202, { progress: round.report_progress, stage: round.report_stage }) : json(404, { error: '보고서가 없습니다.' });
      const hist = Object.values(db.rounds).filter((r) => r.proposal_id === round.proposal_id && r.status === 'REPORTED' && r.round_no < round.round_no).sort((a, b) => b.round_no - a.round_no);
      const rep = buildReport(round.round_no, round.indicators, hist[0]?.indicators);
      rep.date = round.started_at; rep.duration_sec = round.duration_sec;
      rep.item_table = withExpected(itemTableFor(round.indicators, I_P1, J_P1, round.judge_keys));
      rep.rfp_score = rfpOf(rep.item_table);
      rep.mode = round.mode || 'real';
      rep.mode_info = { mode: rep.mode, practice: round.practice ? { section_name: round.practice } : null };
      rep.judge_results = judgeResults(rep, round);
      return json(200, rep);
    }
    if (action === '/interrupt-check') {
      const body = opts.json || {};
      if (round.current && round.current.question_no === 3 && !round.interrupted && body.elapsed_sec >= 8) {
        round.interrupted = true;
        round.counts.interruptions++;
        round.pending = round.current;
        const t = { turn_id: `${rid(round)}_int`, kind: 'INTERRUPTION', judge_key: INTERRUPT.judge, text: INTERRUPT.text, reason: INTERRUPT.reason, question_no: 3 };
        round.interruption = t; round.current = t;
        return json(200, { interrupt: true, turn: t });
      }
      return json(200, { interrupt: false });
    }
    if (action === '/answer') {
      round.answered = (round.answered || 0) + 1;
      round.turns.push({ id: opts.form?.get('turn_id'), answer: { transcript: opts.form?.get('transcript'), audio_file: 'a.webm' } });
      if (q.get('slow')) await sleep(Number(q.get('slow')));
      const turnId = opts.form?.get('turn_id');
      if (round.pending && String(turnId).endsWith('_int')) {
        round.awaitingReturn = true;
        return json(200, { judgment: null, judgment_pending: true, turn: null, ended: false, notices: [], propagations: [], counts: round.counts, pending_return: pendingReturn(round) });
      }
      if (round.pending && turnId === round.pending.turn_id) return json(200, { judgment: null, judgment_pending: true, turn: null, ended: false, notices: [], propagations: [], counts: round.counts });
      round.idx++;
      const next = turnFor(round, round.idx);
      round.current = next;
      if (next) round.counts.questions++;
      // 비동기 채점 계약: 다음 turn을 바로 주고, 판정은 대부분 백그라운드(judgment null + judgment_pending true)
      const pendingJudge = round.idx % 3 !== 0;
      return json(200, { judgment: pendingJudge ? null : { status: 'ANSWERED' }, judgment_pending: pendingJudge, turn: next, ended: !next, notices: [], propagations: [], counts: round.counts });
    }
    if (action === '/return') {
      const choice = opts.json?.choice;
      const pending = round.pending; round.pending = null; round.awaitingReturn = false;
      if (choice === 'continue' && pending) { round.current = pending; return json(200, { turn: pending }); }
      round.idx++;
      const next = turnFor(round, round.idx); round.current = next;
      return json(200, { turn: next, ended: !next });
    }
    if (action === '/end') {
      const body = opts.json || {};
      round.status = 'REPORTING'; round.duration_sec = body.duration_sec; round.report_progress = 0; round.report_stage = '답변을 글로 정리';
      // 요약은 실제 진행분 기준(끝내기로 일찍 끝내도 답변한 만큼)
      const answeredQ = new Set(round.turns.map((t) => String(t.id)).filter((id) => !id.endsWith('_int'))).size;
      return json(200, { summary: { questions: answeredQ, followups: round.counts.followups || 0, interruptions: round.counts.interruptions || 0, duration_sec: body.duration_sec, reason: body.reason } });
    }
  }
  return extraRoutes(method, u, path, opts);
}
const rid = (round) => round.round_id;

// ── 11.16 · 11.18 시안 화면용 픽스처(누적 보고서 · 심사위원 구성 · 일정 · 계정 · 삭제된 제안) ──
function roundRfp(r) { return rfpOf(itemTableFor(r.indicators, I_P1, J_P1, r.judge_keys)); }
const kindOf = (r) => (r.mode === 'custom' || r.mode === 'practice' ? 'practice' : 'real');
const LABEL_IND = { accuracy: '정확성', logic: '논리성', persuasion: '설득력', attitude: '대응태도' };
const STANCE_BY_ROUND = { J1: 'hostile', J2: 'friendly', J3: 'hostile', J4: 'neutral', J5: 'neutral' };
const SUB_BY_JUDGE = { J1: ['사업비 산정', '임원'], J2: ['아키텍처', '실무진'], J3: ['정보보호 관리', '팀장'], J4: ['정책 · 제도', '대학교수'], J5: ['유지보수', '실무진'] };
function judgeResults(rep, round) {
  const keys = round.judge_keys || J_P1.map((j) => j.key);
  return keys.map((k) => {
    const qs = rep.questions.filter((q) => q.judge_key === k);
    const vals = qs.flatMap((q) => IND.map((i) => q.avg[i]).filter((v) => v !== null && v !== undefined));
    const hardest = [...qs].sort((a, b) => IND.reduce((t, i) => t + (a.avg[i] ?? 0), 0) - IND.reduce((t, i) => t + (b.avg[i] ?? 0), 0))[0];
    return { judge_key: k, name: J_P1.find((j) => j.key === k)?.name || k, attitude: STANCE_BY_ROUND[k], specialty: SUB_BY_JUDGE[k]?.[0] || null, role: SUB_BY_JUDGE[k]?.[1] || null,
      question_count: qs.length, avg: vals.length ? r1(vals.reduce((a, b) => a + b, 0) / vals.length) : null, hardest: hardest ? { title: hardest.title, no: hardest.no } : null };
  });
}
const fmtN = (v) => String(r1(v));
function buildSummary(pid) {
  const p = findP(pid);
  const all = Object.values(db.rounds).filter((r) => r.proposal_id === pid && r.round_no).sort((a, b) => a.round_no - b.round_no);
  const seen = { practice: 0, real: 0 };
  const rounds = all.filter((r) => r.status === 'REPORTED').map((r) => {
    const kind = kindOf(r); seen[kind] += 1;
    return { round_id: r.round_id, round_no: r.round_no, kind, no: seen[kind], label: `${kind === 'real' ? '실' : '연'}${seen[kind]}`, started_at: r.started_at, duration_sec: r.duration_sec, rfp_score: roundRfp(r), indicators: r.indicators, _r: r };
  });
  const base = { proposal: { id: p.id, title: p.title, presentation_date: p.presentation_date, d_day: p.d_day }, generated_on: new Date().toISOString().slice(0, 10),
    author: { name: db.account.name, dept: db.account.dept, title: db.account.title, email: db.user.email }, threshold: 85, low_threshold: 6, scale: 10, round_count: rounds.length };
  if (!rounds.length) return { ...base, period: null, rounds: [], basis: 'practice', basis_label: '연습', latest: null, counts: { real: 0, practice: 0, real_best: null, practice_duration_sec: 0 }, items: [], weak: { count: 0, total: 0, points: 0 }, headline: null, repeated: [], total_rounds: 0, todo: [] };
  const real = rounds.filter((r) => r.kind === 'real'), prac = rounds.filter((r) => r.kind === 'practice');
  const basis = real.length ? 'real' : 'practice', bl = basis === 'real' ? '실전' : '연습';
  const list = basis === 'real' ? real : prac;
  const last = list[list.length - 1], first = list.length > 1 ? list[0] : null;
  const lastT = itemTableFor(last._r.indicators, I_P1, J_P1, last._r.judge_keys), firstT = first ? itemTableFor(first._r.indicators, I_P1, J_P1, first._r.judge_keys) : null;
  const items = withExpected(lastT).map((row) => {
    const m = row.question_count ? rowMean(row) : null;
    const low = m === null ? null : IND.reduce((x, k) => (row[k] < row[x] ? k : x), 'accuracy');
    const fr = firstT?.find((x) => x.item_key === row.item_key);
    const fm = fr && fr.question_count ? rowMean(fr) : null;
    return { ...row, avg: m === null ? null : r1(m), lowest: low ? { indicator: low, label: LABEL_IND[low], value: row[low] } : null, delta: m !== null && fm !== null ? r1(((m - fm) / 10) * row.points) : null };
  }).sort((a, b) => b.points - a.points);
  const weakItems = items.filter((x) => x.ready === false);
  const score = last.rfp_score;
  const top = [...weakItems].sort((a, b) => b.points - a.points)[0];
  // v5 시안: 10점 만점 평균
  const avgOf = (r) => { const v = IND.map((k) => r.indicators?.[k] ?? r._r?.indicators?.[k]).filter((x) => x !== null && x !== undefined); return v.length ? r1(v.reduce((a, b) => a + b, 0) / v.length) : null; };
  rounds.forEach((r) => { r.avg = avgOf(r); });
  const avgNow = last.avg, avgFirst = first ? first.avg : null, avgDelta = avgNow !== null && avgFirst !== null ? r1(avgNow - avgFirst) : null;
  const headline = `최근 ${bl} 평균 ${fmtN(avgNow)}점(10점 만점)입니다.`
    + (avgDelta !== null ? ` 첫 ${bl}보다 ${avgDelta === 0 ? '±0' : `${avgDelta > 0 ? '+' : ''}${fmtN(avgDelta)}`}점.` : '')
    + (top ? ` 배점이 가장 큰 보완 항목은 '${top.name}'(${top.points}점, ${top.lowest.label} ${top.lowest.value})입니다.` : '')
    + (real.length ? '' : ' 아직 실전 모드 기록이 없습니다.');
  const repeated = pid === 'p1' && rounds.length >= 2 ? [
    { question_text: '망분리 환경에서 클라우드 LLM 호출은 어떤 경로로 나갑니까?', title: '클라우드 LLM 호출 경로', judge_name: '보안 위원', item_name: '정보보호·망분리', count: Math.min(rounds.length, 6), low_indicators: ['accuracy', 'logic', 'persuasion', 'attitude'] },
    { question_text: '투입 인력이 제안서 12명, 발표자료 10명입니다. 어느 쪽이 맞습니까?', title: '투입 인력 수 불일치', judge_name: '재무 위원', item_name: '사업 관리·예산', count: Math.min(rounds.length, 4), low_indicators: ['accuracy', 'logic', 'persuasion'] },
    { question_text: '품질 지표 98%는 무엇을 기준으로 잰 숫자입니까?', title: '품질 지표 98%의 기준', judge_name: '도메인 위원', item_name: '공공 데이터 이해', count: 2, low_indicators: ['accuracy', 'persuasion'] },
  ] : [];
  const todo = [];
  for (const x of [...weakItems].sort((a, b) => b.points - a.points).slice(0, 2)) todo.push({ title: `${x.name} ${x.lowest.label} 보완`, detail: `배점 ${x.points}점 · 근거 자료와 숫자 준비` });
  for (const x of repeated.slice(0, 2)) todo.push({ title: `'${x.title}' 답변 다시 정리`, detail: `${x.count}번 막힘 · ${x.low_indicators.map((k) => LABEL_IND[k]).join(' · ')} 낮음` });
  if (real.length) { if (p.d_day >= 0 && p.d_day <= 7) todo.push({ title: '발표 전 실전 모드로 마지막 점검', detail: `발표까지 ${p.d_day ? `D-${p.d_day}` : 'D-DAY'}` }); }
  else todo.push({ title: '실전 모드로 한 번 이상 진행', detail: null });
  if (!todo.length) todo.push({ title: '실전 모드로 한 번 더 진행해 점수 유지 확인', detail: null });
  return { ...base, period: { start: rounds[0].started_at, end: rounds[rounds.length - 1].started_at },
    rounds: rounds.map(({ _r, ...r }) => r), basis, basis_label: bl,
    latest: { round_id: last.round_id, kind: basis, no: last.no, rfp_score: score, first_rfp_score: first ? first.rfp_score : null, delta: first ? r1(score - first.rfp_score) : null, avg: avgNow, first_avg: avgFirst, avg_delta: avgDelta },
    counts: { real: real.length, practice: prac.length, real_best: real.length ? Math.max(...real.map((r) => r.rfp_score)) : null, real_best_avg: real.length ? Math.max(...real.map((r) => r.avg ?? 0)) : null, practice_duration_sec: prac.reduce((a, r) => a + (r.duration_sec || 0), 0) },
    items, weak: { count: weakItems.length, total: items.length, points: weakItems.reduce((a, x) => a + x.points, 0) }, headline, repeated, total_rounds: rounds.length, todo };
}
function judgeStatsMock(pid, kind) {
  const rounds = Object.values(db.rounds).filter((r) => r.proposal_id === pid && r.status === 'REPORTED' && kindOf(r) === kind);
  if (!rounds.length) return [];
  const p = findP(pid);
  return (p.judges || []).map((j, i) => ({ judge_key: j.key, name: j.name, rounds: rounds.length, questions: rounds.length * (i === 1 ? 2 : 1), followups: i % 2,
    attitudes: { friendly: j.key === 'J2' ? rounds.length : 0, neutral: ['J4', 'J5'].includes(j.key) ? rounds.length : j.key === 'J1' ? 1 : 0, hostile: j.key === 'J3' ? rounds.length : j.key === 'J1' ? rounds.length - 1 : 0 },
    roles: [{ role: SUB_BY_JUDGE[j.key]?.[1] || '실무진', count: rounds.length }], avg_score: [6.4, 8.8, 3.9, 7.5, 8.3][i] ?? 6, indicators: {}, complete_rate: 0.6 }));
}
function panelSlot(pid) { return db.panels[pid] || (db.panels[pid] = { prep: null, history: [] }); }
function extraRoutes(method, u, path, opts) {
  let m;
  const body = opts.json || {};
  if ((m = /^\/api\/proposals\/([^/]+)\/summary$/.exec(path))) { if (!findP(m[1])) return json(404, { error: '제안서를 찾을 수 없습니다.' }); return json(200, buildSummary(m[1])); }
  if ((m = /^\/api\/proposals\/([^/]+)\/dashboard\/judges$/.exec(path))) {
    const mode = u.searchParams.get('mode');
    const kinds = mode ? [mode] : ['practice', 'real'];
    return json(200, { judge_stats: Object.fromEntries(kinds.map((k) => [k, judgeStatsMock(m[1], k)])) });
  }
  // 용어 사전
  if ((m = /^\/api\/proposals\/([^/]+)\/terms$/.exec(path))) {
    if (!findP(m[1])) return json(404, { error: '제안서를 찾을 수 없습니다.' });
    const list = termList(m[1]);
    if (method === 'GET') return json(200, { terms: list, max_terms: 400 });
    if (method === 'POST') {
      const term = String(body.term || '').trim();
      if (!term) return json(422, { error: '용어를 입력해 주세요.' });
      if (term.length > 60) return json(422, { error: '용어는 60자까지 입력할 수 있습니다.' });
      const found = list.find((t) => t.term === term);
      if (found) return json(201, { term: found });
      const t = { id: uid('t'), term, kind: /[A-Za-z]/.test(term) ? 'acronym' : 'noun', source: 'user', freq: 0 };
      list.unshift(t);
      return json(201, { term: t });
    }
  }
  if ((m = /^\/api\/proposals\/([^/]+)\/terms\/([^/]+)$/.exec(path)) && method === 'DELETE') {
    const list = termList(m[1]);
    const i = list.findIndex((t) => t.id === m[2]);
    if (i < 0) return json(404, { error: '용어를 찾을 수 없습니다.' });
    list.splice(i, 1);
    return json(200, { deleted: true });
  }
  // 구성 저장(v6 시안)
  if (path === '/api/judge-panels/presets' && method === 'GET') return json(200, { mine: db.presets.filter((x) => x.mine), shared: db.presets.filter((x) => !x.mine) });
  if (path === '/api/judge-panels/presets' && method === 'POST') {
    const name = String(body.name || '').trim();
    if (!name || name.length > 30) return json(422, { error: '구성 이름은 1~30자여야 합니다.' });
    const sig = (p) => JSON.stringify((p || []).map((x) => [x.key, x.role || '', x.stance || '', x.face || '', x.sub || '']).sort());
    const dup = db.presets.find((x) => x.mine && sig(x.panel) === sig(body.panel));
    if (dup) return json(409, { error: `이미 내 구성에 '${dup.name}'(으)로 저장되어 있습니다.`, name: dup.name });
    const e = { id: uid('L'), name, projectName: body.projectName || '', ownerName: '나', mine: true, at: Date.now(), panel: body.panel || [] };
    db.presets.unshift(e);
    return json(200, e);
  }
  if ((m = /^\/api\/judge-panels\/presets\/([^/]+)$/.exec(path)) && method === 'DELETE') {
    const before = db.presets.length;
    db.presets = db.presets.filter((x) => !(x.id === m[1] && x.mine));
    return before === db.presets.length ? json(404, { error: '구성을 찾을 수 없습니다.' }) : json(200, { ok: true });
  }
  // 심사위원 구성
  if (path === '/api/judge-panels' && method === 'GET') return json(200, { panels: db.panels });
  if (path === '/api/judge-panels/import') return json(200, { imported: 0 });
  if ((m = /^\/api\/proposals\/([^/]+)\/judge-panels$/.exec(path))) return json(200, panelSlot(m[1]));
  if ((m = /^\/api\/proposals\/([^/]+)\/judge-panels\/prep$/.exec(path))) {
    const sl = panelSlot(m[1]);
    if (method === 'PUT') { sl.prep = { at: Date.now(), panel: body.panel || [] }; return json(200, sl.prep); }
    if (method === 'DELETE') { sl.prep = null; return json(200, { ok: true }); }
  }
  if ((m = /^\/api\/proposals\/([^/]+)\/judge-panels\/consume$/.exec(path))) {
    const sl = panelSlot(m[1]);
    if (body.panel) sl.history.unshift({ id: uid('h'), at: Date.now(), mode: body.mode, from: body.source, name: '', panel: body.panel });
    sl.prep = null;
    return json(200, sl);
  }
  if ((m = /^\/api\/judge-panels\/history\/([^/]+)$/.exec(path))) {
    for (const sl of Object.values(db.panels)) {
      const e = sl.history.find((x) => x.id === m[1]);
      if (!e) continue;
      if (method === 'PATCH') { e.name = body.name || ''; return json(200, e); }
      if (method === 'DELETE') { sl.history = sl.history.filter((x) => x !== e); return json(200, { ok: true }); }
    }
    return json(404, { error: '기록을 찾을 수 없습니다.' });
  }
  // 계정
  if (path === '/api/account' && method === 'GET') return json(200, { account: { id: db.user.id, email: db.user.email, role: db.user.role, ...db.account } });
  if (path === '/api/account' && method === 'PATCH') { Object.assign(db.account, body); return json(200, { account: { id: db.user.id, email: db.user.email, role: db.user.role, ...db.account } }); }
  if (path === '/api/account/password') return json(200, { ok: true });
  // v5 시안: 일정 항목 · 질문 평가 · 북마크
  db.cats = db.cats || [{ id: 'c1', name: '리허설', color: '#dc2626' }, { id: 'c2', name: '검토', color: '#2563eb' }];
  db.qfb = db.qfb || {};
  const catOut = (c) => ({ ...c, event_count: db.events.filter((e) => e.category_id === c.id).length });
  const withCat = (e) => { const c = db.cats.find((x) => x.id === e.category_id); return { ...e, done: !!e.done, category_id: c ? c.id : null, category_name: c ? c.name : null, color: c ? c.color : '#9ca3af' }; };
  if (path === '/api/schedules/categories' && method === 'GET') return json(200, { categories: db.cats.map(catOut) });
  if (path === '/api/schedules/categories' && method === 'POST') {
    if (db.cats.some((c) => c.name === String(body.name).trim())) return json(422, { error: `'${body.name}'은(는) 이미 있습니다.` });
    const c = { id: uid('c'), name: String(body.name).trim(), color: body.color || '#9ca3af' }; db.cats.push(c); return json(201, catOut(c));
  }
  if ((m = /^\/api\/schedules\/categories\/([^/]+)$/.exec(path))) {
    const c = db.cats.find((x) => x.id === m[1]); if (!c) return json(404, { error: '일정 항목을 찾을 수 없습니다.' });
    if (method === 'PATCH') { Object.assign(c, Object.fromEntries(Object.entries(body).filter(([, v]) => v !== null && v !== undefined))); return json(200, catOut(c)); }
    if (method === 'DELETE') { const n = db.events.filter((e) => e.category_id === c.id).length; db.events = db.events.filter((e) => e.category_id !== c.id); db.cats = db.cats.filter((x) => x !== c); return json(200, { ok: true, removed_events: n }); }
  }
  if ((m = /^\/api\/proposals\/([^/]+)\/question-feedback(?:\/([^/]+))?$/.exec(path))) {
    const store2 = (db.qfb[m[1]] = db.qfb[m[1]] || {});
    const REASONS = { up: [['실전에 나올 법해요.', 'more'], ['다시 연습하고 싶어요.', 'include'], ['더 깊게 물어봐 주세요.', 'deeper']],
      down: [['실전에 안 나올 것 같아요.', 'skip'], ['이미 충분히 준비했어요.', 'skip'], ['너무 어려워요.', 'easier'], ['너무 쉬워요.', 'harder'], ['질문이 이해하기 어려워요.', 'reword']] };
    const actOf = (x) => (REASONS[x.rating] || []).find(([r]) => r === x.reason)?.[1] || null;
    if (method === 'GET') {
      const all = Object.values(store2);
      const counts = {}; all.forEach((x) => { const a = actOf(x); if (a) counts[a] = (counts[a] || 0) + 1; });
      const rw = (counts.easier || 0) + (counts.harder || 0) + (counts.reword || 0);
      const summary = [['빼기', counts.skip], ['포함', counts.include], ['관련 질문 더', counts.more], ['더 깊게', counts.deeper], ['바꿔 묻기', rw]].filter(([, n]) => n).map(([l, n]) => `${l} ${n}개`).join(' · ');
      return json(200, { ratings: all.filter((x) => x.rating), bookmarks: all.filter((x) => x.bookmarked), counts, summary });
    }
    if (method === 'PUT') {
      const key = decodeURIComponent(m[2]);
      const cur = store2[key] || { key, rating: null, reason: null, bookmarked: false };
      if ('rating' in body) { if (body.rating !== cur.rating) cur.reason = null; cur.rating = body.rating; }
      if ('reason' in body) cur.reason = body.reason;
      if ('bookmarked' in body) { cur.bookmarked = !!body.bookmarked; cur.bookmarked_at = cur.bookmarked ? new Date().toISOString() : null; }
      for (const f of ['title', 'round_id', 'question_no', 'snapshot']) if (body[f] !== undefined && body[f] !== null) cur[f] = body[f];
      cur.act = actOf(cur);
      if (!cur.rating && !cur.bookmarked) delete store2[key]; else store2[key] = cur;
      return json(200, cur);
    }
  }
  // 일정
  if (path === '/api/schedules/upcoming') {
    const today = u.searchParams.get('today') || new Date().toISOString().slice(0, 10);
    const items = [...db.proposals.filter((p) => p.presentation_date && p.presentation_date >= today).map((p) => ({ kind: 'presentation', date: p.presentation_date, title: `${p.title} 발표`, project_id: p.id, project_title: p.title })),
      ...db.events.filter((e) => e.end_date >= today).map((e) => ({ kind: 'event', date: e.start_date < today ? today : e.start_date, ...e }))]
      .sort((a, b) => a.date.localeCompare(b.date)).slice(0, Number(u.searchParams.get('limit') || 5));
    return json(200, { today, items });
  }
  if (path === '/api/schedules' && method === 'GET') {
    const a = u.searchParams.get('start') || '0000', b = u.searchParams.get('end') || '9999';
    return json(200, { categories: db.cats.map(catOut), events: db.events.filter((e) => e.end_date >= a && e.start_date <= b).map(withCat),
      presentations: db.proposals.filter((p) => p.presentation_date && p.presentation_date >= a && p.presentation_date <= b).map((p) => ({ project_id: p.id, title: p.title, date: p.presentation_date })) });
  }
  if (path === '/api/schedules' && method === 'POST') {
    const e = { id: uid('e'), title: body.title, start_date: body.start_date, end_date: body.end_date || body.start_date, all_day: !!body.all_day, start_time: body.all_day ? null : body.start_time || null, end_time: body.all_day ? null : body.end_time || null, project_id: body.project_id || null, project_title: findP(body.project_id)?.title || null, category_id: body.category_id || null, done: false };
    db.events.push(e); return json(201, withCat(e));
  }
  if ((m = /^\/api\/schedules\/([^/]+)$/.exec(path)) && method === 'DELETE') { db.events = db.events.filter((e) => e.id !== m[1]); return json(200, { ok: true }); }
  if ((m = /^\/api\/schedules\/([^/]+)$/.exec(path)) && method === 'PATCH') { const e = db.events.find((x) => x.id === m[1]); if (!e) return json(404, { error: '일정을 찾을 수 없습니다.' }); Object.assign(e, body); return json(200, withCat(e)); }
  // 삭제된 제안(관리자)
  if (path.startsWith('/api/admin/') && db.user.role !== 'ADMIN') return json(403, { error: '관리자만 사용할 수 있습니다.' });
  if (path === '/api/admin/proposals/trash') return json(200, { proposals: db.trash.map(({ _p, ...x }) => x) });
  if ((m = /^\/api\/admin\/proposals\/([^/]+)\/restore$/.exec(path)) && method === 'POST') {
    const t = db.trash.find((x) => x.id === m[1]); if (!t) return json(404, { error: '삭제된 제안을 찾을 수 없습니다.' });
    db.trash = db.trash.filter((x) => x !== t);
    if (t.owner_id === db.user.id) db.proposals.push(t._p);
    return json(200, { proposal: { id: t.id, title: t.title } });
  }
  if ((m = /^\/api\/admin\/proposals\/([^/]+)$/.exec(path)) && method === 'DELETE') {
    const t = db.trash.find((x) => x.id === m[1]); if (!t) return json(404, { error: '삭제된 제안을 찾을 수 없습니다.' });
    db.trash = db.trash.filter((x) => x !== t);
    for (const [k, r] of Object.entries(db.rounds)) if (r.proposal_id === t.id) delete db.rounds[k];
    return json(200, { purged: true });
  }
  return json(404, { detail: 'Not Found' });
}
function pendingReturn(round) {
  const o = round.pending, it = round.interruption;
  return o ? { turn_id: o.turn_id, judge_key: o.judge_key, question_no: o.question_no, interruption_turn_id: it?.turn_id || null, interruption_judge_key: it?.judge_key || null } : null;
}

// 업로드(진행률 흉내)
export async function upload(method, url, form, onProgress) {
  for (let i = 1; i <= 10; i++) { await sleep(80); onProgress && onProgress(i / 10); }
  const pathM = /^\/api\/proposals\/([^/]+)$/.exec(url);
  if (method === 'PATCH' && pathM) {
    const p = findP(pathM[1]);
    if (!p) throw Object.assign(new Error('제안서를 찾을 수 없습니다.'), { status: 404, body: {} });
    const errors = validateFiles(form, false);
    if (Object.keys(errors).length) { const { ApiError } = await import('./api.js'); throw new ApiError(422, '파일을 확인해 주세요.', { files: errors }); }
    if (form.get('title')) p.title = form.get('title');
    if (form.has('presentation_date')) p.presentation_date = form.get('presentation_date') || null;
    if (['rfp', 'proposal', 'expected_qa', 'presentation'].some((k) => form.get(k) && form.get(k).name)) Object.assign(p, { status: 'ANALYZING', progress: 0, stage: '문서 읽기', eta_sec: 260, analysis_started_at: new Date().toISOString() });
    return { proposal: proposalSummary(p) };
  }
  const res = await handle(method, url, { form });
  if (res.status >= 400) { const { ApiError } = await import('./api.js'); throw new ApiError(res.status, res.body.error || '요청 실패', res.body); }
  return res.body;
}

// 바이너리: TTS·녹음은 무음 WAV
function silentWav(sec) {
  const rate = 8000, n = Math.floor(rate * sec);
  const buf = new ArrayBuffer(44 + n), v = new DataView(buf);
  const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  w(0, 'RIFF'); v.setUint32(4, 36 + n, true); w(8, 'WAVE'); w(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, rate, true); v.setUint32(28, rate, true); v.setUint16(32, 1, true); v.setUint16(34, 8, true);
  w(36, 'data'); v.setUint32(40, n, true);
  for (let i = 0; i < n; i++) v.setUint8(44 + i, 128);
  return new Blob([buf], { type: 'audio/wav' });
}
export async function blob(method, url, form) {
  await sleep(LATENCY);
  if (url.includes('question-audio')) { (window.__ptMockTts ||= []).push(form?.get('judge_key') || null); }
  if (url.includes('question-audio')) return silentWav(Math.min(3, Math.max(1, String(form?.get('text') || '').length * 0.03)));
  return silentWav(1.5);
}

