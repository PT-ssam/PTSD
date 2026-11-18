// 11.18 시안: 회차 시작 흐름 = '심사 시작'(모달: 연습/실전 · 심사위원 정보) → 장치 점검 → 질의응답.
// 심사위원 설정(모달)은 시작 모달의 '심사위원 설정'으로 연다. 심사위원 = 분석이 만든 위원(J1~Jn) 중 이번에 앉힐 위원.
// 위원마다 얼굴(남/여 · 청년/중년/장년 → 목소리 성별) · 세부 분야 · 직책 · 우호도를 고르고, 뺀 위원은 질문하지 않는다.
// 서버에는 start_round의 personas({J1:{role, attitude, gender, specialty}})와 judge_keys(앉힌 위원)로 넘긴다.
// 현재 구성과 '구성 기록'은 서버(/api/judge-panels, 사용자·제안별)에 저장한다. 예전 localStorage 기록은 처음 불러올 때 한 번 서버로 옮긴다.
import { h, judgeShort } from '../dom.js';
import { icon } from '../components/icons.js';
import { openModal, modalHeader, toast } from '../components/modal.js';
import { judgeAvatar, presetFor, faceKey, fieldOf, genderOf, FACES, FACE_INFO, GENDERS } from '../components/avatar.js';
import { selectBox } from '../components/select.js';
import { get, post, put, patch, del, enc } from '../api.js';
import { store, emit, loadProposals } from '../state.js';
import { loadRecords, counts as modeCounts, MODE } from '../records.js';

export const ROLES = ['대학 교수', '발주기관 담당자', '업계 전문가', '연구기관 연구원'];
const ROLE_BY_FIELD = { 기술: '업계 전문가', 인프라: '업계 전문가', 보안: '연구기관 연구원', 재무: '발주기관 담당자', 사업관리: '발주기관 담당자', 운영: '발주기관 담당자', 도메인: '대학 교수' };
// 세부 분야(11.18 시안): 분야마다 고를 수 있는 전문 영역. 서버 modes.SPECIALTIES와 같은 목록이어야 한다.
export const SUBS = {
  기술: ['아키텍처', '데이터', 'AI · 분석', '소프트웨어 개발', '품질 · 테스트'],
  인프라: ['클라우드', '네트워크', '서버 · 스토리지', '운영 자동화'],
  보안: ['정보보호 관리', '개인정보', '네트워크 보안', '인증 · 접근통제'],
  재무: ['사업비 산정', '원가 · 예산', '투자 효과'],
  사업관리: ['일정 관리', '위험 관리', '품질 관리', '조직 · 인력'],
  운영: ['유지보수', '서비스 운영', '교육 · 이관', '장애 대응'],
  도메인: ['정책 · 제도', '업무 프로세스', '현장 적용'],
};
export const subsOf = (name) => SUBS[fieldOf(name)] || ['일반'];
// 우호도는 말투(질문 앞 한마디·음성)와 꼬리 질문 수를 바꾼다(서버 modes.FOLLOWUP_POLICY: 불완전한 답변 뒤 꼬리 질문
// 우호 1개·질문당 1개, 중립 2개·2개, 공격 3개·4개). 끼어들기 빈도는 우호도와 무관하다(실시간 끼어들기는 바꾸지 않음).
export const STANCES = [
  { key: 'friendly', label: '우호', desc: '격려하는 말투로 묻고, 꼬리 질문이 적음' },
  { key: 'neutral', label: '중립', desc: '평가 기준대로 묻는 기본값' },
  { key: 'hostile', label: '공격', desc: '약점을 파고들고, 꼬리 질문이 많음' },
];
const STANCE_LABEL = Object.fromEntries(STANCES.map((s) => [s.key, s.label]));

// ── 저장소(서버: 사용자·제안별) ──
// 화면은 동기로 읽으므로(startAction 등) 메모리 캐시를 두고, 바꿀 때는 서버에 쓰고 캐시를 맞춘다.
const LEGACY_KEY = 'ptsd_panels_v1';
let panels = {}; // pid → { prep: {at, panel} | null, history: [{id, at, mode, from, name, panel}] }
let panelsLoaded = false;
let panelsInflight = null;
function slot(pid) { return panels[pid] || { prep: null, history: [] }; }
function setSlot(pid, s) { panels = { ...panels, [pid]: s }; emit(); }

export function hasPrep(pid) { return !!slot(pid).prep; }
export function prepOf(pid) { return slot(pid).prep; }
export function historyOf(pid) { return slot(pid).history || []; }
export function resetPanels() { panels = {}; panelsLoaded = false; panelsInflight = null; }

// 예전 브라우저 저장분을 한 번 서버로 옮긴다. 내 제안의 기록만 지우고(다른 계정 것은 그대로), 실패하면 다음에 다시 시도.
async function migrateLegacy() {
  let raw = null;
  try { raw = localStorage.getItem(LEGACY_KEY); } catch { return; }
  if (!raw) return;
  let data = null;
  try { data = JSON.parse(raw); } catch { data = null; }
  if (!data || typeof data !== 'object' || Array.isArray(data)) { try { localStorage.removeItem(LEGACY_KEY); } catch { /* 무시 */ } return; }
  if (!store.loaded) await loadProposals();
  const mine = new Set(store.proposals.map((p) => String(p.id)));
  const ours = Object.fromEntries(Object.entries(data).filter(([pid]) => mine.has(String(pid))));
  if (Object.keys(ours).length) await post('/api/judge-panels/import', { data: ours });
  const rest = Object.fromEntries(Object.entries(data).filter(([pid]) => !mine.has(String(pid))));
  try {
    if (Object.keys(rest).length) localStorage.setItem(LEGACY_KEY, JSON.stringify(rest));
    else localStorage.removeItem(LEGACY_KEY);
  } catch { /* 무시 */ }
}

export async function loadPanels({ force = false } = {}) {
  if (panelsLoaded && !force) return panels;
  if (panelsInflight) return panelsInflight;
  panelsInflight = (async () => {
    try { await migrateLegacy(); } catch (e) { console.warn('심사위원 구성 옮기기 실패(다음에 다시 시도)', e); }
    try {
      const body = await get('/api/judge-panels');
      panels = body && body.panels && typeof body.panels === 'object' ? body.panels : {};
      panelsLoaded = true;
    } catch (e) { console.warn('심사위원 구성을 불러오지 못했습니다', e); }
    finally { panelsInflight = null; emit(); }
    return panels;
  })();
  return panelsInflight;
}

async function savePrep(pid, panel) {
  const before = slot(pid);
  setSlot(pid, { ...before, prep: { at: Date.now(), panel } });
  try {
    const saved = await put(`/api/proposals/${enc(pid)}/judge-panels/prep`, { panel });
    setSlot(pid, { ...slot(pid), prep: saved });
    return true;
  } catch (e) {
    setSlot(pid, before);
    toast(`심사위원 설정을 저장하지 못했습니다. ${e.message}`, { iconName: 'warn' });
    return false;
  }
}
// 회차를 시작하면 이번 구성을 구성 기록에 남긴다.
export async function consumePrep(pid, kind, from, panel) {
  const before = slot(pid);
  const used = panel || before.prep?.panel;
  const optimistic = used ? [{ id: `tmp${Date.now().toString(36)}`, at: Date.now(), mode: kind, from, name: '', panel: used }] : [];
  // 11.18 시안: 회차를 시작해도 지금 구성은 그대로 두고(다음 회차에도 같은 위원), 기록에만 한 줄 남긴다.
  setSlot(pid, { prep: before.prep, history: [...optimistic, ...(before.history || [])].slice(0, 20) });
  try {
    await post(`/api/proposals/${enc(pid)}/judge-panels/consume`, { mode: kind, source: from, panel: used || null });
    if (used) await put(`/api/proposals/${enc(pid)}/judge-panels/prep`, { panel: used });
    setSlot(pid, await get(`/api/proposals/${enc(pid)}/judge-panels`));
  } catch (e) { console.warn('구성 기록 저장 실패', e); }
}
async function renameHistory(pid, id, name) {
  try {
    const entry = await patch(`/api/judge-panels/history/${enc(id)}`, { name });
    setSlot(pid, { ...slot(pid), history: historyOf(pid).map((y) => (y.id === id ? entry : y)) });
  } catch (e) { toast(`이름을 바꾸지 못했습니다. ${e.message}`, { iconName: 'warn' }); }
}
async function removeHistory(pid, id) {
  try {
    await del(`/api/judge-panels/history/${enc(id)}`);
    setSlot(pid, { ...slot(pid), history: historyOf(pid).filter((y) => y.id !== id) });
  } catch (e) { toast(`지우지 못했습니다. ${e.message}`, { iconName: 'warn' }); }
}

// ── 구성 ↔ 서버 옵션 ──
function judgeList(d) { return (Array.isArray(d?.judges) ? d.judges : []).filter((j) => j && j.key); }
const nameOf = (d, key) => judgeList(d).find((j) => j.key === key)?.name || key;
// 겹치지 않게 얼굴을 고른다: 분야 기본 얼굴이 이미 쓰였으면 같은 성별의 안 쓴 얼굴 → 아무 안 쓴 얼굴
function distinctFace(want, used) {
  if (!used.includes(want)) return want;
  const g = FACE_INFO[want]?.gender;
  return FACES.find((f) => !used.includes(f) && FACE_INFO[f].gender === g) || FACES.find((f) => !used.includes(f)) || want;
}
function seatFor(d, j, used = []) {
  const face = distinctFace(presetFor(j.name), used);
  return { key: j.key, sub: subsOf(j.name)[0], role: ROLE_BY_FIELD[fieldOf(j.name)] || '발주기관 담당자', stance: 'neutral', face };
}
export function defaultPanel(d) {
  const used = [];
  return judgeList(d).map((j) => { const seat = seatFor(d, j, used); used.push(seat.face); return seat; });
}
// 저장된 구성을 지금 위원 목록에 맞춘다: 없어진 위원은 빼고, 뺀 위원은 빠진 그대로(11.18: 이 위원 빼기), 값은 검증.
// 저장된 구성이 없거나 남는 위원이 없으면 기본 구성.
export function normalizePanel(d, panel) {
  const judges = judgeList(d);
  const byKey = Object.fromEntries(judges.map((j) => [j.key, j]));
  const seen = new Set();
  const out = [];
  for (const x of Array.isArray(panel) ? panel : []) {
    const j = byKey[x?.key];
    if (!j || seen.has(j.key)) continue;
    seen.add(j.key);
    const def = seatFor(d, j);
    out.push({ key: j.key, sub: subsOf(j.name).includes(x.sub) ? x.sub : def.sub, role: ROLES.includes(x.role) ? x.role : def.role,
      stance: STANCE_LABEL[x.stance] ? x.stance : 'neutral', face: faceKey(x.face, j.name) });
  }
  // 분석 순서(J1, J2…)대로
  out.sort((a, b) => judges.findIndex((j) => j.key === a.key) - judges.findIndex((j) => j.key === b.key));
  return out.length ? out : defaultPanel(d);
}
export function personasOf(d, panel) {
  const names = Object.fromEntries(judgeList(d).map((j) => [j.key, j.name]));
  const out = {};
  for (const x of panel || []) {
    if (!names[x.key]) continue;
    const p = {};
    if (ROLES.includes(x.role)) p.role = x.role;
    if (STANCE_LABEL[x.stance]) p.attitude = x.stance;
    if (x.sub && subsOf(names[x.key]).includes(x.sub)) p.specialty = x.sub;
    // 기본 얼굴과 성별이 다를 때만 목소리 성별을 지정(같으면 분석 때 정한 목소리 유지)
    if (x.face && genderOf(x.face) !== genderOf(presetFor(names[x.key]))) p.gender = genderOf(x.face);
    out[x.key] = p;
  }
  return out;
}
// 앉힌 위원 키: 전원이면 null(서버 기본), 일부를 뺐으면 그 목록
function seatedKeys(d, panel) {
  const keys = (panel || []).map((x) => x.key);
  return keys.length && keys.length < judgeList(d).length ? keys : null;
}
export function stanceSummary(panel) {
  const c = { friendly: 0, neutral: 0, hostile: 0 };
  for (const x of panel || []) c[x.stance] = (c[x.stance] || 0) + 1;
  return STANCES.filter((s) => c[s.key]).map((s) => `${s.label} ${c[s.key]}`).join(' · ') || '—';
}
const sameSeats = (a, b) => JSON.stringify((a || []).map((x) => [x.key, x.face, x.sub, x.role, x.stance])) === JSON.stringify((b || []).map((x) => [x.key, x.face, x.sub, x.role, x.stance]));

async function detail(dOrId) {
  if (dOrId && typeof dOrId === 'object' && Array.isArray(dOrId.judges)) return dOrId;
  const id = typeof dOrId === 'object' ? dOrId.id : dOrId;
  return get(`/api/proposals/${enc(id)}`);
}

// ── 심사위원 설정 ──
// onBack: '이전'(또는 바꾼 것 없이 '확인') → 보통 시작 모달로 돌아감. onDone: 바꾼 구성을 저장한 뒤.
export async function openJudgeSetup(dOrId, { onDone, onBack } = {}) {
  let d;
  try { d = await detail(dOrId); } catch (e) { toast(`제안을 불러오지 못했습니다. ${e.message}`, { iconName: 'warn' }); return; }
  if (!judgeList(d).length) { toast('자료 분석이 끝나면 심사위원을 설정할 수 있습니다.'); return; }
  await loadPanels();
  const saved = prepOf(d.id)?.panel || null;
  const start = normalizePanel(d, saved);
  let panel = start.map((x) => ({ ...x }));
  let openFace = null;
  const total = judgeList(d).length;
  const list = h('div', { class: 'js-list' });
  const count = h('em');
  const histBtn = h('button', { type: 'button', class: 'btn sm' });
  const addBtn = h('button', { type: 'button', class: 'js-add' });

  function row(x) {
    const nm = nameOf(d, x.key);
    const face = h('button', { type: 'button', class: `js-face${openFace === x.key ? ' on' : ''}`, 'aria-label': `${nm} 얼굴 바꾸기`, 'aria-expanded': String(openFace === x.key) },
      judgeAvatar(nm, { cls: 'jsf', face: x.face }));
    face.addEventListener('click', (e) => { e.stopPropagation(); openFace = openFace === x.key ? null : x.key; draw(); });
    const fw = h('div', { class: 'js-fw' }, face, h('i', { class: 'js-fe', 'aria-hidden': 'true' }, icon('edit', 10, 2.4)),
      openFace === x.key ? h('div', { class: 'js-fp', role: 'listbox', 'aria-label': '얼굴 고르기', onclick: (e) => e.stopPropagation() },
        ...GENDERS.map((g) => h('div', { class: 'js-fpr' }, ...FACES.filter((f) => FACE_INFO[f].gender === g).map((f) => h('button', {
          type: 'button', class: x.face === f ? 'on' : '', role: 'option', 'aria-selected': String(x.face === f), title: `${g} · ${FACE_INFO[f].age}`, 'aria-label': `${g} · ${FACE_INFO[f].age}`,
          onclick: () => { x.face = f; openFace = null; draw(); },
        }, judgeAvatar(nm, { cls: 'jsf', face: f })))))) : null);
    const sub = selectBox(subsOf(nm).map((v) => [v, v]), { value: x.sub, label: `${nm} 세부 분야`, onChange: (v) => { x.sub = v; } });
    const role = selectBox(ROLES.map((r) => [r, r]), { value: x.role, label: `${nm} 직책`, onChange: (v) => { x.role = v; } });
    const st = h('div', { class: 'js-st', role: 'radiogroup', 'aria-label': `${nm} 우호도` },
      ...STANCES.map((s) => h('button', { type: 'button', class: `${s.key}${x.stance === s.key ? ' on' : ''}`, role: 'radio', 'aria-checked': String(x.stance === s.key), title: s.desc, onclick: () => { x.stance = s.key; draw(); } }, h('i'), s.label)));
    const rm = h('button', { type: 'button', class: 'js-x', 'aria-label': '이 위원 빼기', title: '이 위원 빼기', disabled: panel.length <= 1 || null,
      onclick: () => { panel = panel.filter((y) => y !== x); if (openFace === x.key) openFace = null; draw(); } }, icon('x', 16));
    return h('div', { class: 'js-line' }, h('div', { class: 'js-row' }, fw,
      h('span', { class: 'js-sel ro', title: judgeList(d).find((j) => j.key === x.key)?.focus || null, text: nm }), sub, role, st), rm);
  }
  function draw() {
    count.textContent = `${panel.length}/${total}명`;
    const n = historyOf(d.id).length;
    histBtn.className = `btn sm${n ? '' : ' off'}`;
    histBtn.disabled = !n;
    histBtn.replaceChildren(icon('history', 14), '구성 기록', n ? h('em', { class: 'cntp', text: String(n) }) : '');
    // 뺀 위원만 다시 넣을 수 있다(위원은 자료 분석이 만든 분야별 위원)
    const missing = judgeList(d).filter((j) => !panel.some((x) => x.key === j.key));
    addBtn.disabled = !missing.length;
    addBtn.replaceChildren(icon('plus', 14), missing.length ? '심사위원 추가' : `최대 ${total}명까지`);
    list.replaceChildren(...panel.map(row));
  }
  addBtn.addEventListener('click', () => {
    const j = judgeList(d).find((y) => !panel.some((x) => x.key === y.key));
    if (!j) return;
    panel = normalizePanel(d, [...panel, seatFor(d, j, panel.map((x) => x.face))]);
    draw();
  });
  histBtn.addEventListener('click', () => openHistory(d, (entry) => {
    panel = normalizePanel(d, entry.panel);
    draw();
    toast(`${entry.name ? `'${entry.name}'(${entry.from})` : entry.from || '이전'} 구성을 적용했습니다.`);
  }));

  const ok = h('button', { type: 'button', class: 'btn pri' }, '확인');
  const back = () => { m.close(); if (onBack) onBack(d); };
  const m = openModal({
    width: 980, label: '심사위원 설정',
    content: (mm) => [
      modalHeader('심사위원 설정', d.title, 'users', () => mm.close()),
      h('div', { class: 'mbd', onclick: () => { if (openFace) { openFace = null; draw(); } } },
        h('div', { class: 'js-bar' }, h('b', null, '심사위원 ', count),
          h('div', { class: 'js-tools' }, histBtn, h('button', { type: 'button', class: 'btn sm', onclick: () => { panel = defaultPanel(d); draw(); } }, '기본값'))),
        h('div', { class: 'js-line js-headl' }, h('div', { class: 'js-head' }, h('span'), h('span', { text: '분야' }), h('span', { text: '세부 분야' }), h('span', { text: '직책' }), h('span', { text: '우호도' })), h('span')),
        list, addBtn,
        h('p', { class: 'js-note', text: '분야는 자료 분석이 만든 심사위원입니다. 얼굴의 성별에 맞춰 목소리가 바뀌고, 뺀 위원은 질문하지 않습니다.' })),
      h('div', { class: 'mft' }, h('button', { type: 'button', class: 'btn', style: 'margin-left:auto', onclick: back }, '이전'), ok),
    ],
  });
  ok.addEventListener('click', async () => {
    if (saved && sameSeats(normalizePanel(d, saved), panel)) { back(); return; }
    ok.disabled = true;
    const done = await savePrep(d.id, panel.map((x) => ({ ...x })));
    ok.disabled = false;
    if (!done) return;
    m.close();
    // 서버는 회차를 시작할 때 앉힌 위원 · 페르소나로 질문을 고른다(미리 다시 만드는 단계가 없어 바로 시작할 수 있음).
    toast('바뀐 심사위원에 맞춰 질문을 다시 고릅니다. 바로 시작할 수 있습니다.', { iconName: 'check' });
    if (onDone) onDone(d);
  });
  draw();
  return m;
}

// ── 구성 기록 ──
function openHistory(d, onLoad) {
  let tab = historyOf(d.id)[0]?.mode || 'practice';
  let editing = null;
  const seg = h('div', { class: 'ph-seg', role: 'tablist' });
  const listEl = h('div', { class: 'ph-list' });
  function draw() {
    const all = historyOf(d.id);
    seg.replaceChildren(...['practice', 'real'].map((k) => h('button', { type: 'button', role: 'tab', class: tab === k ? 'on' : '', 'aria-selected': String(tab === k), onclick: () => { tab = k; draw(); } },
      MODE[k].label, h('em', { text: String(all.filter((x) => x.mode === k).length) }))));
    const rows = all.filter((x) => x.mode === tab);
    listEl.replaceChildren(...(rows.length ? rows.map((x) => {
      let top;
      if (editing === x.id) {
        const inp = h('input', { class: 'ph-in', maxlength: '20', placeholder: '구성 이름', value: x.name || '' });
        const saveName = async () => { const name = inp.value.trim(); editing = null; await renameHistory(d.id, x.id, name); draw(); };
        inp.addEventListener('keyup', (e) => { if (e.key === 'Enter') saveName(); if (e.key === 'Escape') { editing = null; draw(); } });
        top = h('div', { class: 'ph-top' }, inp, h('button', { type: 'button', class: 'btn sm pri', onclick: saveName }, '저장'));
        requestAnimationFrame(() => inp.focus());
      } else {
        top = h('div', { class: 'ph-top' }, h('b', { text: x.name || x.from || '구성' }),
          h('button', { type: 'button', class: 'ph-ib', title: '이름 바꾸기', 'aria-label': '이름 바꾸기', onclick: () => { editing = x.id; draw(); } }, icon('edit', 13)),
          h('small', { text: `${x.name ? `${x.from} · ` : ''}${new Date(x.at).toLocaleString('ko-KR', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })}` }));
      }
      return h('div', { class: 'ph-row' }, top,
        h('ul', { class: 'ph-js' }, ...(x.panel || []).map((y) => h('li', null, h('b', { text: nameOf(d, y.key) }), h('span', { text: [y.sub, y.role].filter(Boolean).join(' · ') }), h('i', { class: y.stance, text: STANCE_LABEL[y.stance] || '' })))),
        h('div', { class: 'ph-act' },
          h('button', { type: 'button', class: 'ph-del', onclick: async () => { await removeHistory(d.id, x.id); draw(); } }, '지우기'),
          h('button', { type: 'button', class: 'btn sm pri', onclick: () => { m.close(); onLoad(x); } }, '불러오기')));
    }) : [h('p', { class: 'mut', style: 'padding:30px;text-align:center', text: `${MODE[tab].label} 기록이 없습니다.` })]));
  }
  const m = openModal({
    width: 620, label: '심사위원 구성 기록',
    content: (mm) => [modalHeader('심사위원 구성 기록', d.title, 'users', () => mm.close()), h('div', { class: 'mbd' }, seg, listEl)],
  });
  draw();
}

// ── 심사 시작 ──
export async function openStartModal(dOrId, { mode = null } = {}) {
  let d, rec = null;
  try { d = await detail(dOrId); } catch (e) { toast(`제안을 불러오지 못했습니다. ${e.message}`, { iconName: 'warn' }); return; }
  if (d.status !== 'READY') { toast('자료 분석이 끝나면 시작할 수 있습니다.'); return; }
  if (!judgeList(d).length) { toast('자료 분석이 끝나면 심사위원을 설정할 수 있습니다.'); return; }
  try { rec = await loadRecords(d.id); } catch { /* 기록 없이도 시작 가능 */ }
  await loadPanels();
  const rounds = rec?.rounds || [];
  const cnt = modeCounts(rounds);
  const panel = normalizePanel(d, prepOf(d.id)?.panel || null);
  let kind = mode || 'practice';
  let picked = []; // 연습: 고른 위원(비어 있으면 모두)

  const modesEl = h('div', { class: 'sm-modes' });
  const pickEl = h('div', { class: 'sm-pick' });
  const sumEl = h('dl', { class: 'sm-sum' });
  const go = h('button', { type: 'button', class: 'btn pri' }, '장치 점검 후 시작', icon('right', 15));
  const DESC = { practice: '원하는 위원만 골라 연습', real: 'RFP 평가 항목 배점에 맞춰 출제' };

  const isPartial = () => kind === 'practice' && picked.length > 0;
  function chosen() { return isPartial() ? panel.filter((x) => picked.includes(x.key)) : panel; }
  function draw() {
    modesEl.replaceChildren(...['practice', 'real'].map((k) => h('button', { type: 'button', class: `sm-mode${kind === k ? ' on' : ''}`, 'aria-pressed': String(kind === k), onclick: () => { kind = k; draw(); } },
      h('span', { class: 'sm-mi' }, icon(MODE[k].icon, 18)),
      h('div', null, h('b', null, MODE[k].long, h('em', { text: `${cnt[k] + 1}회차` })), h('p', { text: DESC[k] })))));
    const practice = kind === 'practice';
    pickEl.replaceChildren(
      h('b', { class: 'sm-lab' }, '심사위원 정보', h('em', { text: practice ? '연습할 위원만 고를 수 있습니다.' : '모든 위원이 참여합니다.' })),
      h('div', { class: `sm-js${practice ? '' : ' ro'}` }, ...panel.map((x) => {
        const on = !practice || picked.includes(x.key);
        return h('button', { type: 'button', class: on ? 'on' : '', 'aria-pressed': practice ? String(on) : null, 'aria-disabled': practice ? null : 'true', tabindex: practice ? '0' : '-1',
          onclick: () => { if (!practice) return; picked = picked.includes(x.key) ? picked.filter((k) => k !== x.key) : [...picked, x.key]; draw(); } },
        judgeAvatar(nameOf(d, x.key), { cls: 'sm-f', face: x.face }),
        h('span', { class: 'sm-ck', 'aria-hidden': 'true' }, icon('check', 8, 3.4)),
        h('div', null, h('b', null, nameOf(d, x.key), h('i', { class: x.stance, text: STANCE_LABEL[x.stance] || '' })), h('small', { text: [x.sub, x.role].filter(Boolean).join(' · ') })));
      })));
    const sel = chosen();
    sumEl.replaceChildren(
      h('div', null, h('dt', { text: '질문 분야' }), h('dd', { text: isPartial() ? sel.map((x) => judgeShort(nameOf(d, x.key))).join(' · ') : 'RFP 배점 기준' })),
      h('div', null, h('dt', { text: '심사위원' }), h('dd', { text: `${sel.length}명 · ${stanceSummary(sel)}` })));
  }

  const m = openModal({
    width: 720, label: '심사 시작',
    content: (mm) => [
      modalHeader('심사 시작', d.title, 'play', () => mm.close()),
      h('div', { class: 'mbd' }, modesEl, pickEl, sumEl),
      h('div', { class: 'mft' },
        h('button', { type: 'button', class: 'btn sm-re', onclick: () => { mm.close(); openJudgeSetup(d, { onDone: () => openStartModal(d, { mode: kind }), onBack: () => openStartModal(d, { mode: kind }) }); } }, '심사위원 설정'),
        go),
    ],
  });
  go.addEventListener('click', async () => {
    const sel = chosen();
    const personas = personasOf(d, panel);
    const seated = seatedKeys(d, panel);
    // 연습 · 전체 = 서버 'custom'(전체 질문 + 심사위원 설정) / 연습 · 일부 = 'practice' + judge_keys / 실전 = 'real' + personas
    // 심사위원 설정에서 뺀 위원이 있으면 judge_keys로 앉힌 위원만 넘긴다(서버가 그 위원들의 질문만 출제).
    const options = kind === 'real' ? { mode: 'real', personas, ...(seated ? { judge_keys: seated } : {}) }
      : isPartial() ? { mode: 'practice', judge_keys: sel.map((x) => x.key), personas, section_name: sel.map((x) => nameOf(d, x.key)).join(' · ') }
        : { mode: 'custom', personas, ...(seated ? { judge_keys: seated } : {}) };
    options.mode_label = MODE[kind].long;
    const used = panel.map((x) => ({ ...x }));
    options.onStarted = () => consumePrep(d.id, kind, `${MODE[kind].label} ${cnt[kind] + 1}회차`, used);
    m.close();
    const s = await import('./start.js');
    s.openDeviceCheck(d, options);
  });
  draw();
  return m;
}

// 홈·대시보드·상세 화면의 주 버튼(11.18 시안: 항상 '심사 시작' → 시작 모달, 심사위원 설정은 모달 안에서)
export function startAction(p, { cls = 'btn pri', label, style = null } = {}) {
  return h('button', {
    type: 'button', class: cls, style,
    onclick: (e) => { e.stopPropagation(); openStartModal(p); },
  }, label || '심사 시작');
}
