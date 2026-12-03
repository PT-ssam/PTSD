// 화면 상태 저장소. 실제 서비스에서는 API 호출로 바꿉니다.
import { reactive, watch } from 'vue'
import { TEMPLATES } from './templates.js'
import { defaultPanel, affinityCodeOf, sameSetup, MODES, RANKS, OLD_RANK, subsOf } from './panel.js'
import { legacyAvatarId, FACE_IDS, FACE_META } from './faces.js'
import { canRetryFailure } from './failureDetail.js'
import { LIVE } from './mode.js'
import { clearPreparationHistory, livePreparation, rememberProgress } from './livePreparation.js'
import { prepView } from './prepProgress.js'
import { loadLivePrep } from './livePanel.js'
import { auth as authApi, clearAuth, projects as projectApi } from './api.js'

// 목업 모드와 백엔드 연결 모드는 브라우저 저장 키를 나눔 (서로의 데이터를 덮어쓰지 않게)
const KEY = LIVE ? 'ptsd-live-v1' : 'ptsd-state-v1'
const RETIRED_FIELD_DATA_IDS = new Set(['fd1', 'fd2'])
// 시안 데이터 판. 올리면 저장된 제안 · 연습 기록을 처음 상태로 되돌립니다 (계정은 유지).
const DATA_VER = 46 // 46: 기록이 아주 많은 예시(◇◇원 연습 40 · 실전 12, 심사위원 10인) · 현장데이터 예시 3건(12/2) · 45: 45: 분석 실패 예시 제안 추가(12/1) · 44: 44: 분야 이름 변경(12/1: 사업 · 기술 · 수행 · 재무 · 운영) — 예전 저장분을 새 예시로 // 5: 공유용 - 심사위원 구성 기록 · 준비 중인 질문 없이 시작

// 미리 만들어 둔 데모 계정 (회원가입 없이 바로 로그인). 실제 서비스에서는 관리자가 서버에서 발급합니다.
// 계정 목록과 비밀번호는 ptsd-web/데모계정.md 에도 적어 두었습니다.
// 배포(dev) · 로컬 같은 계정으로 통일 (2026-11-18). 비밀번호는 모두 같음
const DEMO_PW = 'Test1234!'
export const DEMO_USERS = [
  { email: 'admin1@ptsd.demo', password: DEMO_PW, name: '김한솔', dept: '시스템 운영', title: '관리자', role: 'admin' },
  { email: 'user1@ptsd.demo', password: DEMO_PW, name: '이성환', dept: '공공사업본부', title: 'PM', role: 'user' },
  { email: 'user2@ptsd.demo', password: DEMO_PW, name: '박준형', dept: '금융사업본부', title: 'PL', role: 'user' },
  { email: 'user3@ptsd.demo', password: DEMO_PW, name: '원종현', dept: '제조사업본부', title: '차장', role: 'user' },
]
// 예전 데모 계정: 저장된 상태에 남아 있으면 지웁니다
const OLD_DEMO = ['user4@ptsd.demo', 'user5@ptsd.demo', 'admin@ptsd.demo', 'pm1@ptsd.demo', 'pm2@ptsd.demo', 'pm3@ptsd.demo', 'pm4@ptsd.demo']
const DAY = 86400000

function ymd(d) {
  const z = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${z(d.getMonth() + 1)}-${z(d.getDate())}`
}
const plusDays = (n) => ymd(new Date(Date.now() + n * DAY))
// 발표 예정일은 오늘부터 미래만 고를 수 있습니다.
export const todayYmd = () => ymd(new Date())
export const isPast = (date) => !!date && date < todayYmd()
const ago = (days, h, m) => {
  const d = new Date(Date.now() - days * DAY)
  d.setHours(h, m, 0, 0)
  return d.getTime()
}

// 시안용 회차 만들기. setup: { cats: 고른 질문 분야(빈 배열 = 전체), panel: 심사위원 5명 구성 }
function mk(tplKey, list) {
  const tpl = TEMPLATES[tplKey]
  const seq = { practice: 0, real: 0 }
  const clone = (x) => JSON.parse(JSON.stringify(x))
  const base = defaultPanel(tpl) // 자료 분석 때 RFP 평가 항목으로 만든 기본 구성 (모든 회차가 같은 얼굴)
  const out = list.map(([mode, at, dur, cats = [], stances = {}], i) => {
    const n = seq[mode] // 이 회차 전까지의 같은 모드 회차 수
    // 실전: RFP 기반 기본 위원 그대로(우호도만 회차마다 다르게) / 연습: 회차마다 세부분야 · 직책 · 얼굴 · 인원을 조금씩 바꿔 기록이 서로 달라 보이게
    const full = mode === 'real' ? clone(base).map((j) => ({ ...j, stance: stances[j.key] || '중립', affinityCode: affinityCodeOf({ stance: stances[j.key] || '중립' }) })) : base
      .filter((j, idx) => !(n % 3 === 2 && idx === base.length - 1 && !cats.includes(j.key)))
      .map((j, idx) => {
        const st = stances[j.key] || '중립'
        if (!n) return { ...j, stance: st, affinityCode: affinityCodeOf({ stance: st }) }
        const subs = subsOf(j.key)
        return { ...j, sub: subs[(n + idx) % subs.length], rank: RANKS[(n + idx) % RANKS.length],
          avatarId: FACE_IDS[(FACE_IDS.indexOf(j.avatarId) + n * 3) % FACE_IDS.length],
          stance: st, affinityCode: affinityCodeOf({ stance: st }) }
      }) // 그 회차의 전체 구성
    return {
      no: i + 1, mode, seq: ++seq[mode], at, dur, report: 100, counts: { q: 6, tail: 2, intr: 1 },
      setup: { cats, panel: full.filter((j) => !cats.length || cats.includes(j.key)), full },
    }
  })
  // base: 기본값(최적 구성) / prep: 다음 회차를 열 때 보이는 구성 = 직전 회차의 전체 구성
  out.extra = { base: clone(base), prep: out.length ? { panel: clone(out.at(-1).setup.full), progress: 100 } : undefined }
  return out
}
// 기록이 아주 많을 때 보기용(12/2): 심사위원 10인(기본 5인 × 2, 직책 · 우호도 · 얼굴만 다르게) · 연습 nP회 · 실전 nR회
function mkBig(tplKey, nP, nR) {
  const tpl = TEMPLATES[tplKey]
  const base = defaultPanel(tpl)
  const ST = ['중립', '우호', '공격']
  const panel = [...base, ...base].map((j, i) => {
    const stance = ST[(i * 2 + 1) % 3]
    return { ...j, id: `big${i}`, sub: subsOf(j.key)[i < 5 ? 0 : 1] || j.sub, rank: RANKS[(i + 1) % RANKS.length], avatarId: FACE_IDS[(i * 3) % FACE_IDS.length], stance, affinityCode: affinityCodeOf({ stance }) }
  })
  const list = [
    ...Array.from({ length: nP }, (_, k) => ['practice', ago(70 - Math.floor(k * 1.6), 10 + (k % 8), 0), 1500 + (k % 5) * 60]),
    ...Array.from({ length: nR }, (_, k) => ['real', ago(66 - k * 5, 15, 0), 1750]),
  ].sort((a, b) => a[1] - b[1])
  const seq = { practice: 0, real: 0 }
  const out = list.map(([mode, at, dur], i) => ({ no: i + 1, mode, seq: ++seq[mode], at, dur, report: 100, counts: { q: 6, tail: 2, intr: 1 }, setup: { cats: [], panel, full: panel } }))
  out.extra = { base: JSON.parse(JSON.stringify(base)), prep: { panel: JSON.parse(JSON.stringify(panel)), progress: 100 } }
  return out
}
// 현장데이터 예시 3건 (심사위원 설정에서 분야별 연결을 바로 해 볼 수 있게)
function seedFieldData() {
  const mkd = (id, name, days, result, src, qa) => {
    const q = qa.map(([field, sourceType, text, a]) => ({ field, sourceType, q: text, a }))
    return { id, name, sourceProjectId: src, at: Date.now() - days * DAY, status: 'ready', result, qa: q, extracted: q.length, personaFieldIds: [...new Set(q.map((x) => x.field))] }
  }
  return [
    mkd('fdsA', '○○공사 통합 데이터 허브 구축 (2024 실제 심사)', 30, 'win', 'p1', [
      ['기술', 'REVIEW', '병행 운영 기간에 데이터 정합성은 어떻게 보장합니까?', '이중 적재 후 매일 대사 결과를 리포트로 공유합니다.'],
      ['기술', 'REVIEW', '클라우드 LLM 호출 시 내부 데이터가 외부로 나가지 않습니까?', '망연계 게이트웨이에서 마스킹 후 전송하고 원문은 저장하지 않습니다.'],
      ['수행', 'REVIEW', '망분리 구간의 접근 통제는 어떻게 합니까?', '전용 게이트웨이와 2단계 인증으로만 접근합니다.'],
      ['수행', 'REVIEW', '개인정보 가명처리 기준은 무엇입니까?', '개인정보보호위원회 가명정보 처리 가이드라인을 따릅니다.'],
      ['재무', 'REVIEW', '클라우드 사용료 산정 근거를 설명해 주세요.', '3년 사용량 추정치에 단가표를 곱해 산정했습니다.'],
      ['운영', 'REVIEW', '장애 발생 시 복구 목표 시간은 얼마입니까?', '핵심 서비스 기준 RTO 4시간, RPO 1시간입니다.']]),
    mkd('fdsB', '△△시 스마트시티 발표 리허설', 12, 'unknown', 'p2', [
      ['사업', 'REHEARSAL', '이 사업이 시민에게 주는 효과를 숫자로 말해 주세요.', '민원 처리 시간을 평균 30% 줄입니다.'],
      ['사업', 'REHEARSAL', '타 지자체 사례와 다른 점은 무엇입니까?', ''],
      ['기술', 'REHEARSAL', 'CCTV 영상 분석은 어디에서 처리합니까?', '엣지 장비에서 1차 분석 후 관제 센터로 보냅니다.'],
      ['운영', 'REHEARSAL', '유지보수 인력은 몇 명이 상주합니까?', '2명 상주, 야간에는 원격 대응합니다.']]),
    mkd('fdsC', '◇◇원 클라우드 전환 (2023 탈락)', 90, 'lose', null, [
      ['재무', 'REVIEW', '단계별 대금 지급 조건은 어떻게 됩니까?', '착수 30%, 중간 40%, 완료 30%입니다.'],
      ['재무', 'REVIEW', '투입 인력 수가 제안서와 다른 이유는 무엇입니까?', ''],
      ['수행', 'REVIEW', '이관 중 서비스 중단 시간은 얼마나 됩니까?', '주말 야간 4시간 이내로 계획했습니다.'],
      ['사업', 'REVIEW', '발주기관의 기존 시스템과 어떻게 연계합니까?', '표준 API로 단계적으로 연계합니다.']]),
  ]
}
const panelsFrom = (sessions) => {
  const out = []
  for (const s of sessions) if (!out.some((x) => x.mode === s.mode && sameSetup(x, s.setup))) out.push({ id: 'k' + s.no, mode: s.mode, at: s.at, from: `${MODES[s.mode].label} ${s.seq}회차`, cats: [...s.setup.cats], panel: JSON.parse(JSON.stringify(s.setup.panel)) })
  return out.reverse()
}

// 일정 (사용자가 넣는 것). 발표일은 제안에서 바로 읽어 캘린더에 함께 보여 줍니다.
//   { id, pid, title, start, end (YYYY-MM-DD), allDay, t1, t2 (HH:MM) }  - 여러 날에 걸친 기간도 됩니다.
// 일정 분류: '발표'는 제안 발표일에서 자동으로 나오고(고정), '일정'은 기본. 나머지는 사용자가 이름 · 색을 정해 추가합니다.
// 색은 달력 칸(연하게 섞은 바탕)에서도 확실히 구별되는 5가지만: 빨강 · 파랑 · 초록 · 노랑 · 검정
// (주황은 빨강, 보라 · 청록은 파랑 · 초록과 칸에서 비슷해 보여서 뺌). 같은 색을 여러 항목에 써도 됨
export const CAT_COLORS = ['#dc2626', '#2563eb', '#16a34a', '#eab308', '#1f2937', '#06b6d4', '#92400e'] // + 하늘(청록빛) · 갈색. 보라는 파랑과 헷갈려 뺌
const seedPres = () => ({ name: '발표', color: '#dc2626' }) // 제안 발표일 항목(이름 · 색만 바꿀 수 있고 지울 수 없음)
const seedCats = () => [
  { id: 'ev', name: '일정', color: '#2563eb' }, // 기본 항목. 파랑 (2026-11-23부터 지울 수 있음)
]
function seedEvents() {
  return [
    { id: 'e1', pid: 'p1', title: '발표자료 최종 검토', start: plusDays(1), end: plusDays(1), allDay: false, t1: '14:00', t2: '16:00' },
    { id: 'e2', pid: 'p1', title: '수행 파트 리허설', start: plusDays(0), end: plusDays(0), allDay: false, t1: '16:00', t2: '17:30' },
    { id: 'e3', pid: 'p2', title: '통합관제 데모 점검', start: plusDays(5), end: plusDays(7), allDay: true, t1: '', t2: '' },
    { id: 'e4', pid: 'p3', title: '클라우드 전환 착수 회의', start: plusDays(12), end: plusDays(12), allDay: true, t1: '', t2: '' },
    { id: 'e5', pid: 'p1', title: '제안서 2차 검토', start: plusDays(-4), end: plusDays(-2), allDay: true, t1: '', t2: '' },
  ]
}
// 예전 모양(date · time · kind) 일정을 기간 모양으로
const fixEvent = (e) => (e.start ? e : { id: e.id, pid: e.pid || '', title: e.title, start: e.date, end: e.date, allDay: !e.time, t1: e.time || '', t2: '' })

// 알림 예시는 목업 모드에서만 넣는다.
function addMockExtras(st) {
  if (LIVE) return st
  if (st.notiSeeded !== 2) { st.notis = seedNotis(st.proposals || []); st.notiSeeded = 2 } // 11/30: 안 읽은 알림 7개로 다시 (숫자 배지 확인용)
  return st
}

function seed() {
  // 우호도는 회차마다 다르게 (모드별로 쌓인 우호도가 대시보드에 모두 나옴)
  // 연습 12회 · 실전 3회를 3주 동안 쌓은 기록 (회차가 지날수록 점수가 오름)
  const p1s = mk('A', [
    ['practice', ago(20, 15, 10), 1668],
    ['practice', ago(19, 9, 30), 1210, ['수행', '재무'], { 수행: '공격' }],
    ['practice', ago(18, 16, 40), 1745, [], { 기술: '우호' }],
    ['practice', ago(16, 14, 0), 1520],
    ['real', ago(15, 10, 5), 1840, [], { 수행: '공격', 기술: '우호', 운영: '우호' }],
    ['practice', ago(14, 11, 20), 1630, [], { 재무: '공격' }],
    ['practice', ago(12, 16, 10), 1702],
    ['practice', ago(11, 9, 40), 1588, [], { 수행: '공격', 기술: '우호' }],
    ['practice', ago(9, 14, 30), 1690],
    ['real', ago(8, 10, 0), 1810, [], { 수행: '공격', 재무: '공격', 기술: '우호' }],
    ['practice', ago(7, 15, 0), 1655, [], { 사업: '우호' }],
    ['practice', ago(5, 10, 30), 1720],
    ['practice', ago(4, 14, 20), 1610, [], { 수행: '공격' }],
    ['practice', ago(2, 16, 0), 1580],
    ['real', ago(1, 10, 0), 1790, [], { 수행: '공격', 재무: '공격', 기술: '우호', 사업: '우호' }],
  ])
  const p2s = mk('B', [['practice', ago(3, 14, 0), 1790]])
  const p3s = mkBig('B', 40, 12) // 기록이 아주 많을 때
  return {
    ver: DATA_VER,
    users: DEMO_USERS.map((u) => ({ ...u, createdAt: Date.now() })),
    user: null,
    theme: 'light',
    skin: 'basic', // 'basic' 기존 디자인 | 'sheet' 시트형(보관용, 지금은 안 씀)
    sideCollapsed: false,
    sort: 'recent',
    events: seedEvents(),
    cats: seedCats(),
    presCat: seedPres(),
    library: seedLibrary(), libSeeded: true, // 심사위원 구성 라이브러리(목업 예시)
    fieldData: seedFieldData(), // 현장데이터 예시 3건
    proposals: [
      {
        id: 'p1', name: '○○공단 차세대 데이터 플랫폼', date: plusDays(2), dOff: 2, template: 'A', status: 'ready', progress: 100,
        files: {
          rfp: [{ name: '데이터플랫폼_제안요청서.pdf', meta: 'PDF · 96쪽' }],
          proposal: [{ name: '기술제안서_v5.pdf', meta: 'PDF · 188쪽' }],
          qa: [{ name: '예상질문.xlsx', meta: 'XLSX · 28문항' }],
          deck: [{ name: '발표자료_최종.pptx', meta: 'PPTX · 22장' }],
        },
        sessions: p1s, panels: panelsFrom(p1s), ...p1s.extra,
        run: null, createdAt: ago(9, 10, 0),
      },
      {
        id: 'p2', name: '△△시 스마트시티 통합관제', date: plusDays(15), dOff: 15, template: 'B', status: 'ready', progress: 100,
        files: {
          rfp: [{ name: '스마트시티_제안요청서.pdf', meta: 'PDF · 120쪽' }],
          proposal: [{ name: '통합관제_기술제안서.pdf', meta: 'PDF · 204쪽' }],
          qa: [{ name: '예상질문_통합관제.xlsx', meta: 'XLSX · 24문항' }],
          deck: [],
        },
        sessions: p2s, panels: panelsFrom(p2s), ...p2s.extra,
        run: null, createdAt: ago(5, 11, 0),
      },
      {
        id: 'p3', name: '◇◇원 클라우드 전환', date: plusDays(29), dOff: 29, template: 'B', status: 'ready', progress: 100,
        files: {
          rfp: [{ name: '클라우드전환_제안요청서.pdf', meta: 'PDF · 88쪽' }],
          proposal: [{ name: '클라우드전환_제안서.pdf', meta: 'PDF · 160쪽' }],
          qa: [], // 예상 Q&A는 선택
          deck: [{ name: '클라우드전환_발표.pptx', meta: 'PPTX · 18장' }],
        },
        sessions: p3s, panels: panelsFrom(p3s), ...p3s.extra, run: null, createdAt: ago(80, 9, 0),
      },
      {
        id: 'p4', name: '□□청 민원 AI 상담', date: plusDays(22), dOff: 22, template: null, status: 'analyzing', progress: 46,
        files: {
          rfp: [{ name: '□□청_민원AI상담_제안요청서.pdf', meta: 'PDF · 132쪽' }, { name: '평가기준_배점표.xlsx', meta: 'XLSX · 2시트' }],
          proposal: [{ name: '민원AI상담_기술제안서_최종.pdf', meta: 'PDF · 188쪽' }],
          qa: [{ name: '예상질문_정리.xlsx', meta: 'XLSX · 31문항' }],
          deck: [{ name: '민원AI상담_발표자료_v3.pptx', meta: 'PPTX · 24장' }],
        },
        sessions: [], panels: [], run: null, createdAt: ago(0, 9, 0),
      },
      {
        id: 'p5', name: '☆☆도 교통 빅데이터', date: null, template: null, status: 'failed', progress: 0, failCode: 'DOCUMENT_PARSE_FAILED',
        files: {
          rfp: [{ name: '교통빅데이터_제안요청서.pdf', meta: 'PDF · 74쪽' }],
          proposal: [{ name: '교통빅데이터_제안서_스캔본.pdf', meta: 'PDF · 140쪽' }],
          qa: [], deck: [],
        },
        sessions: [], panels: [], run: null, createdAt: ago(1, 15, 0),
      },
    ],
  }
}

// 예전에 저장된 상태에도 데모 계정과 권한(role)을 채워 넣습니다.
function migrate(st) {
  if (st.ver !== DATA_VER) {
    // 시험하다 남은 '멈춘 회차' 같은 기록을 지우고 시안 처음 상태로
    st.proposals = seed().proposals
    st.trash = []
    if (!(st.fieldData || []).length) st.fieldData = seedFieldData() // 현장데이터가 비어 있으면 예시 3건
    // 시험하며 추가한 제안(위에서 예시 제안으로 교체)과 직접 추가한 일정 항목만 뺌.
    // 일정은 그대로 두되, 빠진 항목으로 넣은 일정만 함께 뺌 (기본 '일정' 항목 · 발표 이름/색은 유지)
    const added = (st.cats || []).filter((c) => c.id !== 'ev').map((c) => c.id)
    st.events = (st.events || []).filter((e) => !added.includes(e.cat))
    st.cats = (st.cats || []).filter((c) => c.id === 'ev')
    if (!st.cats.length) st.cats = null
    st.ver = DATA_VER
  }
  // 시안 제안의 발표일은 항상 오늘 기준 미래로
  for (const p of st.proposals) if (p.dOff != null) p.date = plusDays(p.dOff)
  st.users ||= []
  st.users = st.users.filter((u) => !OLD_DEMO.includes(u.email))
  if (st.user && OLD_DEMO.includes(st.user.email)) st.user = null
  for (const d of DEMO_USERS) if (!st.users.some((u) => u.email === d.email)) st.users.push({ ...d, createdAt: Date.now() })
  // 데모 계정 이름은 늘 최신으로 (2026-11-20 이름 변경)
  for (const d of DEMO_USERS) { const u = st.users.find((x) => x.email === d.email); if (u) u.name = d.name }
  if (st.user) { const d = DEMO_USERS.find((x) => x.email === st.user.email); if (d) st.user.name = d.name }
  for (const u of st.users) u.role ||= 'user'
  for (const p of st.proposals) {
    p.panels ||= []
    p.marks ||= []
    for (const r of Object.values(p.qrate || {})) r.reason = null // 세부 이유는 없앰 (좋아요 · 별로예요만)
    if (!p.panels.length && p.sessions.length) p.panels = panelsFrom(p.sessions) // 연습 기록이 있으면 구성 기록도 보이게
    // 예전 구성 기록엔 모드가 없어서 '연습 3회차' 같은 이름으로 채움
    for (const k of p.panels) k.mode ||= k.from?.startsWith('실전') ? 'real' : 'practice'
    // 분석이 끝난 제안은 자동 구성(심사위원 + 질문)이 있어야 바로 시작할 수 있음
    if (p.status === 'ready' && p.template && !p.prep) autoPrep(p)
  }
  st.events = (st.events || seedEvents()).map(fixEvent)
  st.cats ||= seedCats()
  for (const c of st.cats) delete c.fixed // 기본 '일정' 항목도 지울 수 있게 (예전 저장분의 고정 표시 제거)
  if (!st.cats.length) st.cats = seedCats() // 범례는 하나 이상 있어야 함
  st.presCat ||= seedPres()
  const ev = st.cats.find((c) => c.id === 'ev')
  if (ev && ['#7c5cff', '#3b82f6'].includes(ev.color)) ev.color = '#2563eb'
  if (ev && ev.name === '내 일정') ev.name = '일정'
  // 빠진 색을 쓰던 항목은 가까운 색으로
  const MAP = { '#9333ea': '#06b6d4', '#7c3aed': '#2563eb', '#ea580c': '#dc2626', '#0d9488': '#16a34a', '#f59e0b': '#eab308', '#374151': '#1f2937' }
  for (const c of st.cats) if (MAP[c.color]) c.color = MAP[c.color]
  // 예전 기본 분류 '기타'는 쓰는 일정이 없으면 지움(2026-11-18: 기타 없이 직접 추가하는 방식으로)
  if (!st.events.some((e) => e.cat === 'etc')) st.cats = st.cats.filter((c) => c.id !== 'etc')
  for (const e of st.events) e.cat ||= 'ev'
  st.trash ||= []
  if (!LIVE) {
    // 이전 목업의 샘플 자료와 해당 샘플을 가리키는 알림·공통 연결을 정리한다.
    st.fieldData = (st.fieldData || []).filter(data => !RETIRED_FIELD_DATA_IDS.has(data.id))
    // 회차는 지울 수 없게 바뀜(12/2): 삭제 내역에 있던 회차는 제안으로 되돌림 (제안도 지웠으면 그 제안 안으로)
    for (const t of (st.trash || []).filter((x) => x.kind === 'session')) {
      const p = (st.proposals || []).find((x) => x.id === t.pid) || (st.trash || []).find((x) => !x.kind && x.id === t.pid)
      if (p && !p.sessions.some((x) => x.no === t.session.no)) p.sessions = [...p.sessions, t.session].sort((a, b) => a.no - b.no)
    }
    st.trash = (st.trash || []).filter((x) => x.kind !== 'session')
    // 현장데이터를 백엔드와 같은 모양으로 (12/2, PR #148): 공통 연결은 없앰, 예전 자료(파일 · 결과 등)는 질문만 남김
    delete st.dataCommon
    st.fieldData = st.fieldData.map((d) => (d.personaFieldIds ? d : {
      id: d.id, name: d.name, sourceProjectId: null, at: d.at || Date.now(), status: 'ready', personaFieldIds: [],
      qa: (d.qa || []).filter((x) => x.q?.trim()).map((x) => ({ q: x.q, a: x.a || '', field: '', sourceType: 'REVIEW' })),
      extracted: (d.qa || []).filter((x) => x.q?.trim()).length,
    }))
    // 위원마다 자료는 한 건만 (예전 목업은 여러 건)
    for (const p of st.proposals || []) for (const j of p.prep?.panel || []) if (j.data?.length > 1) j.data = j.data.slice(0, 1)
    st.notis = (st.notis || []).filter(noti => noti.type !== 'FIELD_DATA_READY' || !RETIRED_FIELD_DATA_IDS.has(noti.fid))
    delete st.fieldSeeded
  }
  addMockExtras(st)
  // 심사위원 구성 라이브러리(목업 예시). 예시 구성은 한 번만 넣고, 사용자가 저장한 구성은 그대로 둠
  if (!st.libSeeded) { st.library = [...seedLibrary(), ...(st.library || [])]; st.libSeeded = true }
  { const names = Object.fromEntries(seedLibrary().map((k) => [k.id, k.projectName])); for (const k of st.library || []) { delete k.official; if (!k.projectName && names[k.id]) k.projectName = names[k.id] } } // 예전 저장분: '공식' 없앰 · 제안 이름 채움
  // 같은 사람이 똑같은 구성을 두 번 저장한 것(중복 막기 전에 생긴 것)은 최근 것 하나만 남김
  { const seen = new Set(); const sig = (k) => k.ownerEmail + '|' + k.panel.map((j) => [j.key, j.sub, j.rank, j.affinityCode || j.stance, FACE_META[j.avatarId]?.genderLabel || ''].join('/')).sort().join(',')
    st.library = [...(st.library || [])].sort((a, b) => b.at - a.at).filter((k) => k.ownerHidden || (!seen.has(sig(k)) && seen.add(sig(k)))) } // 내 구성에서 지운 것(공유 구성에 남은 것)은 그대로 둠
  delete st.site
  st.skin = 'basic' // 시트형 · 토스풍은 쓰지 않기로 함 (토스풍 시안은 _보관/2026-11-18_토스풍)
  // 목업 계정 목록에 없는 사용자(예전에 저장된 실제 로그인 정보)는 로그아웃 상태로
  if (st.user && !st.users.some((u) => u.email === st.user.email)) st.user = null
  if (st.user) st.user.role = st.users.find((u) => u.email === st.user.email)?.role || 'user'
  return st
}

function load() {
  let st = null
  try {
    const raw = localStorage.getItem(KEY)
    if (raw) st = migrate(JSON.parse(raw, (_key, value) => {
      // 준비 구성, 회차 기록, 휴지통에 저장된 구버전 심사위원도 복원한다.
      if (value && typeof value.face === 'string' && 'key' in value) {
        value.avatarId ??= legacyAvatarId(value.face)
        delete value.face
      }
      // 이전 목업에서 저장한 위원마다 사라진 샘플 연결만 제거한다.
      if (!LIVE && typeof value?.key === 'string' && Array.isArray(value.data)) {
        value.data = value.data.filter(id => !RETIRED_FIELD_DATA_IDS.has(id))
      }
      if (!LIVE && value && typeof value.rank === 'string' && Object.hasOwn(OLD_RANK, value.rank)) value.rank = OLD_RANK[value.rank] // 예전 직책 이름 (목업만. 백엔드 모드는 서버 직책 이름 그대로)
      return value
    }))
  } catch (e) { /* 저장소를 쓸 수 없으면 기본값 */ }
  st ||= addMockExtras(seed())
  st.sort = 'recent' // 첫 화면 정렬은 항상 최근 연습순 (바꾼 정렬은 그 방문 동안만)
  // 백엔드 연결 모드: 로그인 상태는 저장하지 않고, 시작할 때 서버에서 복원(restoreSession)
  if (LIVE) {
    st.user = null
    // 제안은 서버 목록(loadProjects)만 씀. 목업 제안 · 휴지통 · 목업 일정은 쓰지 않음
    st.proposals = []
    st.trash = []
    if (!st.liveInit) { st.events = []; st.liveInit = true }
  }
  return st
}

export const store = reactive(load())
if (LIVE) watch(() => store.user?.id, (id, previous) => {
  if (previous != null && id !== previous) {
    clearPreparationHistory()
    store.proposals = []
  }
}, { flush: 'sync' })

// ───────── 알림 (목업. 나중에 백엔드 SSE · API로 바꿈: 알림_SSE_API_프론트제안_1123.md)
//   { id, type, pid, pname, sno, slabel, at, read }  문구는 화면(NotiBell)이 type으로 만듦
function seedNotis(proposals) {
  const now = Date.now()
  const M = 60000
  const ps = proposals.filter((p) => p.status === 'ready')
  const out = []
  let k = 0
  const add = (o, min) => out.push({ id: 'n' + ++k, at: now - min * M, ...o })
  for (const p of ps) {
    const ss = [...(p.sessions || [])].reverse().slice(0, 2)
    for (const s of ss) add({ type: 'SESSION_REPORT_READY', pid: p.id, pname: p.name, sno: s.no, slabel: `${MODES[s.mode || 'practice'].label} ${s.seq || s.no}회차` }, 20 + k * 37)
    add({ type: 'QUESTIONS_READY', pid: p.id, pname: p.name }, 60 + k * 41)
  }
  return out.slice(0, 9).map((n, i) => ({ ...n, read: i >= 7 }))
}
export function pushNoti(n) {
  store.notis = [{ id: 'n' + Date.now().toString(36) + Math.random().toString(36).slice(2, 5), at: Date.now(), read: false, ...n }, ...(store.notis || [])].slice(0, 50)
}

export const ui = reactive({ toast: null, add: null, start: null, notice: null, welcome: false, resume: null, intro: false, pop: null }) // pop: 지금 열린 작은 창 하나('noti' 알림 · 'bot' 가이드 · 'menu' 계정). 새로 열면 다른 것은 닫힘 // resume: 이어서 하기 확인 창을 띄울 제안 id // notice: 로그인 화면에 한 번 보여 줄 안내 · welcome: 로그인 직후 전환 화면 · intro: 로그인 화면 첫 등장(로고 → 카드)

watch(store, (v) => {
  // 백엔드 연결 모드의 로그인 정보는 저장하지 않음 (목업 모드가 같은 저장소를 읽어 실제 계정으로 시작하지 않게)
  // 백엔드 연결 모드: 로그인 정보와 서버 제안 목록은 저장하지 않음 (화면 설정 · 일정만)
  try { localStorage.setItem(KEY, JSON.stringify(LIVE ? { ...v, user: null, proposals: [], trash: [] } : v)) } catch (e) { /* noop */ }
}, { deep: true })

export function resetDemo() {
  Object.assign(store, addMockExtras(seed()))
}

// ───────── 테마
export function applyTheme() {
  document.documentElement.dataset.theme = store.theme
  // 시트형은 라이트 모드 전용. 다크 모드에서는 기존 디자인을 씁니다.
  document.documentElement.dataset.skin = isSheet() ? 'sheet' : 'basic'
}
export const isSheet = () => store.skin === 'sheet' && store.theme !== 'dark'
export function toggleSkin() {
  store.skin = store.skin === 'sheet' ? 'basic' : 'sheet'
  applyTheme()
}
// 테마 전환: 바꾸는 순간에는 모든 전환 효과를 끔 → 칸마다 색이 따로 바뀌며 버벅여 보이지 않게 (빠르게 여러 번 눌러도 한 번에 바뀜)
let thmT = 0
export function toggleTheme() {
  const root = document.documentElement
  root.classList.add('thm-switch')
  store.theme = store.theme === 'dark' ? 'light' : 'dark'
  applyTheme()
  clearTimeout(thmT)
  thmT = setTimeout(() => root.classList.remove('thm-switch'), 120)
}

// ───────── 알림: 모든 알림은 같은 시간(3.5초) 동안 보입니다
export const TOAST_MS = 3500
let tt
export function toast(msg) {
  if (!store.user) return // 로그인 전(로그인 · 시작 화면)에는 알림을 띄우지 않음
  ui.toast = msg
  clearTimeout(tt)
  tt = setTimeout(() => (ui.toast = null), TOAST_MS)
}

// ───────── 인증
// 백엔드 연결 모드에서는 서버 응답만 믿음 (서버 실패 시 데모 계정으로 통과시키지 않음)
// /user/me 응답 → 화면에서 쓰는 사용자 모양. 역할은 USER · ADMIN → user · admin
const toUser = (me) => ({
  id: me.userId, email: me.email, name: me.name, role: me.role === 'ADMIN' ? 'admin' : 'user',
  company: me.company || '', dept: me.department || '', title: me.position || '',
})
// 앱을 열 때 한 번: CSRF → refresh(쿠키) → 내 정보. 실패하면 로그아웃 상태
export async function restoreSession() {
  if (!LIVE) return
  try {
    const me = await authApi.restore()
    store.user = me ? toUser(me) : null
  } catch { store.user = null }
  if (store.user) await loadProjects()
}
// 성공하면 null, 실패하면 화면에 보여 줄 문구
export async function login(email, password) {
  if (LIVE) {
    try {
      await authApi.login(email.trim(), password)
    } catch (e) { return e.message }
    try {
      store.user = toUser(await authApi.me())
      await loadProjects()
      return null
    } catch (e) {
      // 로그인은 됐는데 내 정보 조회가 실패하면 토큰 · 쿠키를 남기지 않음
      await authApi.logout().catch(() => clearAuth())
      store.user = null
      return e.message
    }
  }
  const u = store.users.find((x) => x.email === email.trim() && x.password === password)
  if (!u) return '이메일 또는 비밀번호가 맞지 않습니다.'
  const { password: _, ...rest } = u
  store.user = rest
  return null
}
export const isAdmin = () => store.user?.role === 'admin'

// ───────── 관리자: 계정 관리
export function adminCreateUser(data) {
  const email = data.email.trim()
  if (store.users.some((x) => x.email === email)) return '이미 등록된 이메일입니다.'
  store.users.push({ ...data, email, name: data.name.trim(), role: data.role || 'user', createdAt: Date.now() })
  return null
}
export function adminUpdateUser(email, patch) {
  const u = store.users.find((x) => x.email === email)
  if (!u) return
  Object.assign(u, patch)
  if (store.user?.email === email) { const { password: _, ...rest } = u; store.user = rest }
}
export function adminDeleteUser(email) {
  if (store.user?.email === email) return
  store.users = store.users.filter((u) => u.email !== email)
}

// 가입 성공 뒤 바로 로그인. 실패하면 { field, message } (field: email · pw · name · null)
export async function signup(data) {
  if (LIVE) {
    try {
      await authApi.signup({ email: data.email, password: data.password, name: data.name })
    } catch (e) {
      const field = e.status === 409 || /이메일/.test(e.message) ? 'email' : /비밀번호/.test(e.message) ? 'pw' : /이름/.test(e.message) ? 'name' : null
      return { field, message: e.message }
    }
    // 가입은 됐는데 이어지는 로그인이 실패하면: 가입 실패로 보이지 않게 로그인 화면에서 다시 로그인하도록
    const msg = await login(data.email, data.password)
    if (msg) {
      ui.notice = '가입이 완료됐습니다. 로그인해 주세요.'
      return { field: null, message: msg, created: true }
    }
    return null
  }
  if (store.users.some((x) => x.email === data.email)) return { field: 'email', message: '이미 가입된 이메일입니다.' }
  store.users.push({ ...data, role: 'user', createdAt: Date.now() })
  const { password: _, ...rest } = data
  store.user = rest
  return null
}
export async function logout() {
  if (LIVE) {
    await authApi.logout().catch(() => {}) // 서버 응답과 상관없이 이 브라우저에서는 로그아웃
    store.proposals = []
  }
  store.user = null
}
// 탈퇴: 백엔드 연결 모드에서는 현재 비밀번호 확인. 성공하면 null, 실패하면 문구
export async function withdraw(currentPassword) {
  if (LIVE) {
    try { await authApi.withdraw(currentPassword) } catch (e) { return e.message }
    store.user = null
    return null
  }
  // 목업도 백엔드와 같은 규칙: 진행 중인 회차가 있거나 마지막 관리자면 막음. 탈퇴한 이메일은 다시 가입할 수 있음
  if (store.proposals.some((p) => p.run)) return '진행 중인 회차를 끝낸 뒤 탈퇴할 수 있습니다.'
  if (store.user.role === 'admin' && store.users.filter((u) => u.role === 'admin').length <= 1) return '최소 1인의 관리자가 남아 있어야 합니다.'
  store.users = store.users.filter((u) => u.email !== store.user.email)
  store.user = null
  return null
}
// 계정 정보 저장. 백엔드 연결 모드에서는 이름만 바꿀 수 있음 (소속 수정 API 없음)
export async function saveAccount(patch) {
  if (LIVE) {
    try { store.user = toUser(await authApi.updateName(patch.name)) } catch (e) { return e.message }
    return null
  }
  Object.assign(store.user, patch)
  const u = store.users.find((x) => x.email === store.user.email)
  if (u) Object.assign(u, patch)
  return null
}
// 비밀번호 변경. 성공하면 null. 백엔드 연결 모드에서는 성공하면 로그아웃됨(다시 로그인)
export async function changePassword(cur, next) {
  if (LIVE) {
    try { await authApi.changePassword(cur, next) } catch (e) { return e.message }
    store.user = null
    return null
  }
  const u = store.users.find((x) => x.email === store.user.email)
  if (!u || u.password !== cur) return '현재 비밀번호가 맞지 않습니다.'
  u.password = next
  return null
}
export const PW_RULE = /^(?=.*[A-Za-z])(?=.*\d)(?=.*[^A-Za-z\d]).{8,}$/

// ───────── 제안
export const getProposal = (id) => store.proposals.find((p) => p.id === id)
// 같은 이름의 활성 제안이 있는지 확인한다. exceptId는 수정 중인 제안이다.
export const nameTaken = (name, exceptId = null) => Boolean(name) &&
  store.proposals.some(p => p.id !== exceptId && p.name === name)

export function dday(date) {
  if (!date) return { n: Infinity, label: '' }
  const t = new Date(date + 'T00:00:00').getTime()
  const today = new Date(ymd(new Date()) + 'T00:00:00').getTime()
  const n = Math.round((t - today) / DAY)
  return { n, label: n === 0 ? 'D-DAY' : n > 0 ? `D-${n}` : `D+${-n}` }
}
export const fmtDate = (date) => date.slice(2).replaceAll('-', '.') // 26.12.08
export function fmtMD(ts) {
  const d = new Date(ts)
  return `${String(d.getMonth() + 1).padStart(2, '0')}.${String(d.getDate()).padStart(2, '0')}`
}
export function fmtMDHM(ts) {
  const d = new Date(ts)
  return `${fmtMD(ts)} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}
export function fmtDur(sec) {
  return `${String(Math.floor(sec / 60)).padStart(2, '0')}:${String(sec % 60).padStart(2, '0')}`
}
export const lastAt = (p) => p.live ? p.lastSessionAt : (p.sessions.at(-1)?.at ?? 0)

// ───────── 백엔드 연결 모드: 프로젝트 · 파일 (서버 응답만 믿음. 실패를 로컬 성공으로 바꾸지 않음)
// 화면 자료 칸 ↔ 서버 파일 종류
export const FILE_TYPES = { rfp: 'RFP', proposal: 'PROPOSAL', qa: 'EXPECTED_QA', deck: 'ADDITIONAL' }
const KIND_OF = Object.fromEntries(Object.entries(FILE_TYPES).map(([k, v]) => [v, k]))
// 발표일: 화면은 날짜(YYYY-MM-DD), 서버는 시간대가 있는 ISO 이고 한국 시간 정오로 저장함
// 컴퓨터 시간대와 상관없이 한국 날짜 기준으로 읽고 보냄 (해외 시간대에서 하루씩 밀리지 않게)
export const toServerDate = (date) => (date ? `${date}T12:00:00+09:00` : null)
const KST_DAY = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit' })
const fromServerDate = (iso) => (iso ? KST_DAY.format(new Date(iso)) : '')
// 서버 상태와 파일별 처리 완료 개수를 홈과 사이드바에서 사용한다.
const STATUS = { UPLOADING: 'nofiles', PROCESSING: 'analyzing', READY: 'ready', FAILED: 'failed' }
export function applyPreparationDetail(project, detail) {
  project.server = detail.status
  project.status = STATUS[detail.status] || 'nofiles'
  project.preparationProgress = rememberProgress(store.user?.id, project.id, project.preparationProgress, detail.preparationProgress)
  project.personaQuestionsGenerating = detail.personaQuestionsGenerating ?? false
}
export async function loadPreparationDetail(project, signal) {
  const user = store.user
  const revision = project.homeRevision
  const attempt = project.analysisAttempt
  const detail = await projectApi.detail(project.id, signal)
  if (signal.aborted || user !== store.user || project !== getProposal(project.id) ||
      revision !== project.homeRevision || attempt !== project.analysisAttempt) return
  applyPreparationDetail(project, detail)
}
function fromServer(sp) {
  const counts = sp.fileCounts || {}
  return {
    id: sp.projectId, name: sp.title, date: fromServerDate(sp.presentationAt), server: sp.status,
    analysisAttempt: sp.analysisAttempt ?? 1,
    status: STATUS[sp.status] || 'nofiles',
    uploadedFileCount: sp.uploadedFileCount ?? 0,
    parsedFileCount: sp.parsedFileCount ?? 0,
    embeddedFileCount: sp.embeddedFileCount ?? 0,
    indexedFileCount: sp.indexedFileCount ?? 0,
    fileIndexingEnabled: sp.fileIndexingEnabled,
    preparationProgress: sp.preparationProgress ?? null,
    personaQuestionsGenerating: sp.personaQuestionsGenerating ?? false,
    // 목록에는 파일 개수만 옴 (이름은 파일 목록 API로)
    files: Object.fromEntries(Object.keys(FILE_TYPES).map((k) => [k, Array.from({ length: counts[FILE_TYPES[k]] || 0 }, () => ({ name: '' }))])),
    createdAt: Date.parse(sp.createdAt) || 0, sessionCount: sp.sessionCount || 0,
    lastSessionAt: Date.parse(sp.lastSessionStartedAt) || 0,
    sessionCounts: sp.sessionCounts ?? {}, latestScore: sp.latestScore ?? null,
    previousScore: sp.previousScore ?? null, scoringSession: sp.scoringSession ?? null,
    template: null, sessions: [], panels: [], marks: [],
    run: sp.pausedSession ? {
      live: true,
      sessionId: sp.pausedSession.sessionId,
      no: sp.pausedSession.sessionNo,
      mode: sp.pausedSession.mode === 'REAL' ? 'real' : 'practice',
      left: Math.max(0, 1800 - (sp.pausedSession.elapsedSec ?? 0)),
      q: 0,
      label: `${sp.pausedSession.sessionNo}회차`,
    } : null,
    live: true,
  }
}
// 홈 · 왼쪽 목록이 쓰는 제안 목록을 서버에서 다시 받음. 실패하면 문구
// 요청이 겹치면(5초 새로고침 · 등록 완료 뒤 새로고침) 가장 나중에 보낸 요청의 응답만 반영
let loadSeq = 0
export async function loadProjects(signal) {
  if (!LIVE || !store.user || signal?.aborted) return null
  const seq = ++loadSeq
  const user = store.user
  try {
    const list = (await projectApi.list(signal)).map(fromServer)
    // 받아 둔 심사위원 구성(prep · base)은 목록을 새로 받아도 이어서 씀 (질문 생성 상태 확인이 같은 객체를 봄)
    if (signal?.aborted || seq !== loadSeq || user !== store.user) return null
    const existing = new Map(store.proposals.map(project => [project.id, project]))
    store.proposals = list.map(project => {
      const old = existing.get(project.id)
      const sameAttempt = old && old.analysisAttempt === project.analysisAttempt
      project.homeRevision = (old?.homeRevision ?? 0) + 1
      project.preparationProgress = rememberProgress(user.id, project.id,
        sameAttempt ? old.preparationProgress : null, project.preparationProgress)
      if (!sameAttempt) return project
      // Keep the selected set and its in-flight poll attached across summary refreshes.
      return Object.assign(old, project)
    })
    return null
  } catch (e) { return !signal?.aborted && seq === loadSeq ? e.message : null }
}
export async function pollHomeProjects(signal) {
  if (!store.user || signal.aborted) return
  const seq = loadSeq
  const user = store.user
  const current = () => !signal.aborted && user === store.user && seq === loadSeq
  const active = store.proposals.filter(p => p.scoringSession || p.status === 'analyzing' || prepStep(p) === 'gen')
  const tasks = []
  for (let start = 0; start < active.length; start += 50) {
    const batch = active.slice(start, start + 50)
    tasks.push(projectApi.preparationProgress(batch.map(p => p.id), signal).then(rows => {
      if (!current()) return false
      const byId = new Map(rows.map(row => [String(row.projectId), row]))
      let changed = false
      for (const project of batch) {
        if (getProposal(project.id) !== project) continue
        project.homeRevision = (project.homeRevision ?? 0) + 1
        const row = byId.get(String(project.id))
        const scoring = row?.scoringSession
        const scoringChanged = scoring !== undefined && project.scoringSession &&
          project.scoringSession.sessionId !== scoring?.sessionId
        if (!row || row.status !== project.server || scoringChanged ||
            (project.preparationProgress?.stage !== row.preparationProgress?.stage &&
              (!row.preparationProgress || row.preparationProgress.stage === 'READY'))) {
          changed = true
        } else {
          if (scoring !== undefined) project.scoringSession = scoring
          project.preparationProgress = rememberProgress(user.id, project.id, project.preparationProgress, row.preparationProgress)
        }
      }
      return changed
    }))
  }
  const results = await Promise.allSettled(tasks)
  if (current() && results.some(result => result.status === 'fulfilled' && result.value)) {
    await loadProjects(signal)
  }
}

// 제안 만들기(이름 · 발표일). 성공하면 제안, 실패하면 { error }
export async function createProject(name, date) {
  try {
    const d = await projectApi.create(name, toServerDate(date))
    const p = fromServer({ projectId: d.projectId, title: name, status: d.status, presentationAt: toServerDate(date), createdAt: new Date().toISOString() })
    loadSeq++ // 만들기 전에 보낸 목록 요청이 늦게 와서 새 제안을 지우지 않게
    store.proposals.push(p)
    return p
  } catch (e) { return { error: e.message } }
}
// 이름 · 발표일 수정. 발표일을 지우면 null 로 보내 해제. 성공하면 null, 실패하면 문구
export async function saveProjectInfo(id, { name, date }) {
  if (!LIVE) { updateProposal(id, { name, date }); return null }
  try {
    const d = await projectApi.update(id, { title: name, presentationAt: toServerDate(date) })
    const p = getProposal(id)
    if (p) Object.assign(p, { name: d.title, date: fromServerDate(d.presentationAt) })
    return null
  } catch (e) { return e.message }
}
// 이미 올라간 파일 (다시 열었을 때 복원). 화면 자료 칸별로 묶어서
export async function projectFiles(id) {
  const out = Object.fromEntries(Object.keys(FILE_TYPES).map((k) => [k, []]))
  for (const f of await projectApi.files(id)) {
    const k = KIND_OF[f.fileType]
    if (k) out[k].push({ name: f.originalName, meta: fileMeta(f.originalName, f.fileSize), fileId: f.fileId, state: 'done' })
  }
  return out
}
const fileMeta = (name, size) => `${(name.split('.').pop() || '').toUpperCase()} · ${size >= 1048576 ? `${(size / 1048576).toFixed(1)}MB` : `${Math.max(1, Math.round(size / 1024))}KB`}`
// 파일 하나 올리기: item.state 를 up → done | fail 로 바꿈 (실패하면 item.upErr 에 서버 문구)
export async function uploadItem(id, kind, item) {
  item.state = 'up'
  item.upErr = null
  try {
    const d = await projectApi.upload(id, FILE_TYPES[kind], item.file)
    item.fileId = d.fileId
    item.state = 'done'
  } catch (e) {
    item.state = 'fail'
    item.upErr = uploadErrText(e)
  }
  return item.state === 'done'
}
// 올리기 실패 문구: 서버 문구를 쓰되, 서버 내부 문구(예: 업로드 기능이 없는 404)는 사용자가 알아들을 말로
function uploadErrText(e) {
  if (e.status === 0) return '서버에 연결하지 못했습니다.'
  if (e.status === 404 || e.status >= 500) return '지금은 파일을 받을 수 없습니다. 잠시 뒤 다시 시도해 주세요.'
  return e.message
}
// 아직 안 올린 파일만 각각 올림(실패한 것은 다시). 서버가 같은 파일로 본 줄(같은 fileId)은 하나만 남김. 실패한 파일 목록을 돌려줌
export async function uploadPending(id, files) {
  // 실제로 고른 파일(file 이 있는 줄)만 올림. 서버에서 불러온 줄 · 빈 자리는 건너뜀
  const todo = Object.entries(files).flatMap(([k, list]) => list.filter((f) => f.file && f.state !== 'done').map((f) => [k, f]))
  const ok = await Promise.all(todo.map(([k, f]) => uploadItem(id, k, f)))
  for (const k of Object.keys(files)) files[k] = files[k].filter((f, i, arr) => !f.fileId || arr.findIndex((g) => g.fileId === f.fileId) === i)
  return todo.filter((_, i) => !ok[i]).map(([, f]) => f)
}
// 실패 안내 한 줄: 몇 개가 실패했는지 + 대표 이유
export const failText = (failed) => `파일 ${failed.length}개를 올리지 못했습니다. ${failed[0].upErr}`
// 등록 중 올린 파일 취소. 성공하면 null, 실패하면 문구
export async function removeUploaded(id, fileId) {
  try { await projectApi.removeFile(id, fileId); return null } catch (e) { return e.message }
}
// 고른 파일이 모두 올라간 뒤 등록 완료. 성공하면 null, 실패하면 문구
export async function completeProject(id) {
  try {
    const { status } = await projectApi.complete(id)
    const project = getProposal(id)
    if (project) Object.assign(project, { server: status, status: STATUS[status] })
    await loadProjects()
    return null
  } catch (e) { return e.message }
}

export function createProposal(name, date) {
  const p = {
    id: 'p' + Date.now().toString(36), name, date, template: null, status: 'nofiles', progress: 0,
    files: { rfp: [], proposal: [], qa: [], deck: [] }, sessions: [], panels: [], run: null, createdAt: Date.now(),
  }
  store.proposals.push(p)
  return p
}
export function registerFiles(id, files) {
  const p = getProposal(id)
  p.files = files
  p.status = 'analyzing'
  p.progress = 0
}
export function updateProposal(id, patch) {
  const p = getProposal(id)
  if ('date' in patch && patch.date !== p.date) delete p.dOff // 사용자가 날짜를 직접 바꾸면 그 날짜를 그대로 씀
  Object.assign(p, patch)
}
// 삭제한 제안은 바로 지우지 않고 삭제 내역(store.trash)으로. 지운 사람이 계정 정보 > 삭제 내역에서 되돌리거나 완전히 지웁니다.
// 지울 때 안내: 제안이 어디까지 진행됐는지에 따라 무엇이 함께 지워지는지 다르게
export function lossText(p) {
  const files = Object.values(p.files || {}).flat().length
  const n = (p.sessions || []).length
  if (!files && !n) return '아직 올린 자료와 기록이 없는 제안입니다.'
  if (!n) return `올린 자료 ${files}개가 함께 삭제됩니다.`
  return `올린 자료와 기록 ${n}회(녹음 포함)가 함께 삭제됩니다.`
}
export function deleteProposal(id) {
  const p = getProposal(id)
  if (!p) return
  store.trash.unshift({ ...JSON.parse(JSON.stringify(p)), deletedAt: Date.now(), deletedBy: store.user?.name || '', deletedByEmail: store.user?.email || '' })
  store.proposals = store.proposals.filter((x) => x.id !== id)
}
// 백엔드 연결 모드의 제안 삭제. 성공하면 null, 실패하면 문구
export async function deleteProject(id) {
  if (!LIVE) { deleteProposal(id); return null }
  try {
    await projectApi.remove(id)
    loadSeq++ // 삭제 전에 보낸 목록 요청이 늦게 와서 되살리지 않게
    store.proposals = store.proposals.filter((x) => x.id !== id)
    return null
  } catch (e) {
    return e.status === 404 || e.status === 405 ? '제안을 삭제하지 못했습니다.' : e.message || '제안을 삭제하지 못했습니다.' // 404 · 405: 서버에 삭제 기능이 아직 없음
  }
}
// 삭제 내역 한 줄: 제안(kind 없음) 또는 현장데이터(kind 'field')
export function restoreProposal(id) {
  const t = store.trash.find((x) => x.id === id)
  if (!t) return
  if (t.kind === 'field') return restoreFieldData(t)
  const { deletedAt, deletedBy, deletedByEmail, ...p } = t
  store.proposals.push(p)
  store.trash = store.trash.filter((x) => x.id !== id)
}
export function purgeProposal(id) { store.trash = store.trash.filter((x) => x.id !== id) }
// 회차는 지울 수 없음 (12/2): 예전에 삭제 내역으로 옮긴 회차는 불러올 때 제안으로 되돌림 (migrate)
// 현장데이터 삭제(목업): 삭제 내역으로 (내 정보 > 삭제 내역 > 현장데이터에서 되돌리기 · 완전 삭제). 위원 연결은 뺌
export function trashFieldData(id) {
  const d = (store.fieldData || []).find((x) => x.id === id)
  if (!d) return
  store.trash.unshift({ ...JSON.parse(JSON.stringify(d)), kind: 'field', deletedAt: Date.now(), deletedBy: store.user?.name || '', deletedByEmail: store.user?.email || '' })
  store.fieldData = store.fieldData.filter((x) => x.id !== id)
  for (const p of store.proposals) for (const j of p.prep?.panel || []) if (j.data) j.data = j.data.filter((x) => x !== id)
}
function restoreFieldData(t) {
  const { kind, deletedAt, deletedBy, deletedByEmail, ...d } = t
  store.fieldData = [d, ...(store.fieldData || []).filter((x) => x.id !== d.id)]
  store.trash = store.trash.filter((x) => x.id !== t.id)
}

// ───────── 일정
export { ymd }
export function addEvent(ev) { store.events.push({ id: 'e' + Date.now().toString(36), ...ev, title: ev.title.trim() }) }
// 일정 수정: 이름 · 관련 제안 · 항목 · 기간 · 시간
export function updateEvent(id, patch) { const e = store.events.find((x) => x.id === id); if (e) Object.assign(e, patch, { title: (patch.title ?? e.title).trim() }) }
export function deleteEvent(id) { store.events = store.events.filter((e) => e.id !== id) }
// 할 일처럼 완료 체크 (일정 화면 오른쪽 목록에서)
export function toggleDone(id) { const e = store.events.find((x) => x.id === id); if (e) e.done = !e.done }
// 질문 북마크: 제안마다 따로 모읍니다. 같은 질문(제목)은 하나만. { title, no(북마크한 회차), at }
export const isMarked = (p, title) => !!p.marks?.some((m) => m.title === title)
// ───────── 질문 평가 (사용자가 받은 질문에 좋아요 · 별로예요 + 이유 하나)
//   p.qrate[질문 제목] = { v: 'up' | 'down', reason: 이유 | null, at }
//   다음 회차 반영은 '좋아요 · 별로예요'가 아니라 고른 이유로 정합니다. (이유가 없으면 기록만)
//   skip: 회차를 시작할 때 setup.skip 으로 넘겨 그 질문을 뺌 (시안에서 바로 동작)
//   include · more · deeper · easier · harder · reword: 질문 생성(서버)에 넘김
//   너무 쉬워요(harder): 이 질문을 어려운 질문으로 바꿈 / 더 깊게(deeper): 이 질문은 두고 꼬리질문을 깊게
export const QRATE = {
  up: [
    { r: '실전에 나올 법해요.', act: 'more', say: '이 질문과 관련된 질문을 더 냅니다.' },
    { r: '다시 연습하고 싶어요.', act: 'include', say: '다음 회차에 이 질문을 포함합니다.' },
    { r: '더 깊게 물어봐 주세요.', act: 'deeper', say: '(꼬리)질문을 더 깊게 합니다.' },
  ],
  down: [
    { r: '실전에 안 나올 것 같아요.', act: 'skip', say: '다음 회차부터 이 질문을 뺍니다.' },
    { r: '이미 충분히 준비했어요.', act: 'skip', say: '다음 회차부터 이 질문을 뺍니다.' },
    { r: '너무 어려워요.', act: 'easier', say: '같은 주제의 쉬운 질문을 냅니다.' },
    { r: '너무 쉬워요.', act: 'harder', say: '같은 주제의 어려운 질문을 냅니다.' },
    { r: '질문이 이해하기 어려워요.', act: 'reword', say: '같은 내용을 다른 표현으로 묻습니다.' },
  ],
}
// 실서버: 질문 평가는 서버에 보내지 않고 화면에만 (이 브라우저에 남겨 새로고침해도 유지). 키 = 회차 id:질문 ref
const LIVE_RATE_KEY = 'ptsd-qrate-live'
const liveRates = reactive((() => { try { return JSON.parse(localStorage.getItem(LIVE_RATE_KEY) || '{}') } catch { return {} } })())
if (LIVE) watch(liveRates, (v) => { try { localStorage.setItem(LIVE_RATE_KEY, JSON.stringify(v)) } catch { /* noop */ } }, { deep: true })
const rateBag = (p, make) => (LIVE ? (make ? (liveRates[p.id] ||= {}) : liveRates[p.id]) : (make ? (p.qrate ||= {}) : p.qrate))
export const qRate = (p, title) => rateBag(p)?.[title]
// 실서버 평가 키: 회차:질문 ref. 한 회차에 같은 ref가 두 번 오면(북마크도 막힌 질문) 줄 번호까지 붙여 따로
export const liveRateKey = (sessionId, q) => `${sessionId}:${q.questionRef || q.title}${q.canBookmark === false ? `:${q.rowKey}` : ''}`
export const rateInfo = (x) => (x?.reason ? QRATE[x.v].find((o) => o.r === x.reason) : null)
export function rateQuestion(p, title, v, no) {
  const bag = rateBag(p, true)
  if (bag[title]?.v === v) return delete bag[title] // 같은 버튼을 다시 누르면 취소
  bag[title] = { v, reason: null, at: Date.now(), no } // no: 평가한 회차
}
export function unrate(p, title) { if (p.qrate) delete p.qrate[title] }
export function pickRateReason(p, title, r) {
  const x = p.qrate?.[title]
  if (x) x.reason = x.reason === r ? null : r
}
const titlesBy = (p, act) => Object.entries(p.qrate || {}).filter(([, x]) => rateInfo(x)?.act === act).map(([t]) => t)
export const skipTitles = (p) => titlesBy(p, 'skip')
// 시작 창 요약: 다음 회차에 바뀌는 것만
export function rateSummary(p) {
  const n = (...acts) => acts.reduce((t, a) => t + titlesBy(p, a).length, 0)
  return [
    n('skip') && `빼기 ${n('skip')}개`, n('include') && `포함 ${n('include')}개`, n('more') && `관련 질문 더 ${n('more')}개`,
    n('deeper') && `더 깊게 ${n('deeper')}개`, n('easier', 'harder', 'reword') && `바꿔 묻기 ${n('easier', 'harder', 'reword')}개`,
  ].filter(Boolean).join(' · ')
}
export function toggleMark(p, title, no) {
  p.marks ||= []
  if (isMarked(p, title)) { p.marks = p.marks.filter((m) => m.title !== title); toast('북마크를 해제했습니다.') }
  else { p.marks.unshift({ title, no, at: Date.now() }); toast('북마크했습니다. 대시보드에서 모아 볼 수 있습니다.') }
}
// 항목을 모두 지웠거나 항목이 없는 일정은 회색 '미분류'로
const NO_CAT = { id: '', name: '미분류', color: '#9ca3af' }
export const catOf = (id) => store.cats.find((c) => c.id === id) || NO_CAT
export function addCat(name, color) {
  const c = { id: 'c' + Date.now().toString(36), name: name.trim(), color }
  store.cats.push(c)
  return c
}
// 범례를 지우면 그 범례로 넣은 일정도 함께 지웁니다. 기본 '일정' 항목도 지울 수 있음
export function removeCat(id) {
  store.events = store.events.filter((e) => e.cat !== id) // 그 항목으로 넣은 일정도 함께 지움
  store.cats = store.cats.filter((c) => c.id !== id)
}
export const catCount = (id) => store.events.filter((e) => e.cat === id).length

// ───────── 모드 · 회차
// 회차 번호(no)는 제안 안에서 하나로 이어지는 기록 번호이고, 화면에는 모드별 회차(seq)를 보여 줍니다.
export const modeSessions = (p, mode) => p.sessions.filter((s) => s.mode === mode)
export const nextSeq = (p, mode) => modeSessions(p, mode).length + 1
export const sessLabel = (s) => `${MODES[s.mode || 'practice'].label} ${s.seq || s.no}회차`
export const nextNo = (p) => (p.live ? (p.sessionCount || 0) : (p.sessions.at(-1)?.no || 0)) + 1
export const generating = (p) => p.sessions.find((s) => s.report < 100)

// 시작 화면에서 고른 모드 · 분야 · 심사위원. 질의응답 화면이 이 값을 씁니다.
export function setPending(id, setup) { getProposal(id).pending = JSON.parse(JSON.stringify(setup)) }

// 심사위원 구성 기록: 연습 · 실전 따로 쌓습니다. 같은 모드에서 같은 구성은 한 번만 남깁니다.
export function savePanel(p, setup, from, mode = 'practice') {
  const clean = JSON.parse(JSON.stringify({ cats: setup.cats, panel: setup.panel }))
  const i = p.panels.findIndex((x) => x.mode === mode && sameSetup(x, clean))
  const prev = i >= 0 ? p.panels.splice(i, 1)[0] : null
  p.panels.unshift({ id: prev?.id || 'k' + Date.now().toString(36), mode, name: prev?.name, at: Date.now(), from, ...clean })
}

// ───────── 심사위원 구성 라이브러리 (회사 안 공유, 목업 시안)
//   구성 하나 = 심사위원 세트(분야 · 세부분야 · 직책 · 우호도 · 얼굴). 저장하면 회사 사람들이 '공유 구성'에서 불러올 수 있음(공개 범위 없음)
//   불러오면 내 제안에 복사됨(원본은 그대로). 만든 사람이 지워도 그 사람 '내 구성'에서만 빠지고 공유 구성에는 남음. 저장할 때 그 제안 이름(projectName)도 함께 남김
// function 으로 선언: 모듈을 읽는 중(load → migrate)에 불려도 쓸 수 있게
function seat(key, sub, rank, stance, avatarId) { return { key, sub, rank, stance, affinityCode: affinityCodeOf({ stance }), avatarId } }
function seedLibrary() {
  const day = (n) => Date.now() - n * DAY
  return [
    { id: 'L1', name: '조달청 표준 평가위원 5인', projectName: '○○공단 차세대 데이터 플랫폼', ownerEmail: 'admin1@ptsd.demo', ownerName: '김한솔', at: day(20),
      panel: [seat('재무', '사업비 산정', '임원', '중립', 'm2'), seat('기술', '아키텍처', '대학교수', '중립', 'm1'), seat('수행', '정보보호 관리', '팀장', '공격', 'f1'), seat('사업', '정책 · 제도', '대학교수', '중립', 'f2'), seat('운영', '유지보수', '실무진', '우호', 'm4')] },
    { id: 'L2', name: '금융권 보안 깐깐 구성', projectName: '◎◎은행 차세대 뱅킹', ownerEmail: 'user2@ptsd.demo', ownerName: '박준형', at: day(9),
      panel: [seat('수행', '개인정보', '임원', '공격', 'f3'), seat('수행', '인증 · 접근통제', '팀장', '공격', 'm5'), seat('기술', '데이터', '실무진', '중립', 'm3'), seat('재무', '원가 · 예산', '팀장', '중립', 'f4'), seat('운영', '장애 대응', '실무진', '중립', 'm6')] },
    { id: 'L3', name: '공공 SI 기술 중심', projectName: '△△시 스마트시티 통합관제', ownerEmail: 'user1@ptsd.demo', ownerName: '이성환', at: day(5),
      panel: [seat('기술', '아키텍처', '실무진', '공격', 'm7'), seat('기술', '소프트웨어 개발', '팀장', '중립', 'f5'), seat('수행', '네트워크 보안', '실무진', '중립', 'm8'), seat('사업', '업무 프로세스', '대학교수', '우호', 'f6'), seat('운영', '교육 · 이관', '팀장', '중립', 'f7')] },
    { id: 'L4', name: '공공 예산 심사 대비', projectName: '◇◇원 클라우드 전환', ownerEmail: 'admin1@ptsd.demo', ownerName: '김한솔', at: day(3),
      panel: [seat('재무', '사업비 산정', '임원', '공격', 'm2'), seat('재무', '투자 효과', '팀장', '중립', 'f8'), seat('사업', '현장 적용', '실무진', '우호', 'f2'), seat('기술', 'AI · 분석', '대학교수', '중립', 'm1'), seat('운영', '서비스 운영', '실무진', '중립', 'm4')] },
    { id: 'L5', name: '내 리허설용 (공격 위주)', projectName: '○○공단 차세대 데이터 플랫폼', ownerEmail: 'user1@ptsd.demo', ownerName: '이성환', at: day(1),
      panel: [seat('기술', '품질 · 테스트', '팀장', '공격', 'm3'), seat('수행', '개인정보', '실무진', '공격', 'f1'), seat('재무', '원가 · 예산', '임원', '공격', 'm6'), seat('사업', '정책 · 제도', '대학교수', '공격', 'f4'), seat('운영', '장애 대응', '팀장', '공격', 'm8')] },
  ]
}
const SEED_LIB_IDS = new Set(['L1', 'L2', 'L3', 'L4', 'L5']) // seedLibrary() 예시 구성
// 내 구성(내가 저장한 것) · 공유 구성(회사 다른 사람이 저장한 것)
export function libraryFor(tab) {
  const me = store.user
  if (!me) return []
  // 만든 사람이 지운 구성(ownerHidden)은 그 사람 '내 구성'에서만 빠지고, 다른 사람 '공유 구성'에는 그대로 남음
  // 실서버: 목업 예시 구성(L1~L5)은 빼고, 이 브라우저에 저장한 것만 (서버 API 전 임시)
  const mine = (store.library || []).filter((k) => !(LIVE && SEED_LIB_IDS.has(k.id)))
  return mine.filter((k) => (tab === 'mine' ? k.ownerEmail === me.email && !k.ownerHidden : k.ownerEmail !== me.email))
}
export function saveToLibrary({ name, panel, projectName = '' }) {
  const me = store.user
  const k = { id: 'L' + Date.now().toString(36), name: name.trim(), projectName, ownerEmail: me.email, ownerName: me.name, at: Date.now(),
    panel: JSON.parse(JSON.stringify(panel.map(({ id, added, fixed, personaId, ...j }) => j))) }
  store.library = [k, ...(store.library || [])]
  return k
}
// 내 구성에서 빼기: 이미 공유된 구성은 다른 사람이 쓰고 있을 수 있어 공유 구성에서는 지우지 않음
export function deleteFromLibrary(id) {
  store.library = (store.library || []).map((k) => (k.id === id && k.ownerEmail === store.user?.email ? { ...k, ownerHidden: true } : k))
}

// ───────── 회차 준비
//   자료 분석이 끝나면 RFP 평가 항목에 맞춘 심사위원 · 질문이 자동으로 만들어집니다(p.base = 자동 구성).
//   p.prep = { panel, progress }: 지금 쓰는 구성. 시작 모달에서 '심사위원 설정'으로 바꾸면 질문을 다시 만듭니다(progress 0 → 100).
export { MAX_JUDGES } from './panel.js'
export function autoPrep(p) {
  const panel = defaultPanel(TEMPLATES[p.template])
  p.base = JSON.parse(JSON.stringify(panel))
  p.prep = { panel, progress: 100 }
}
export function prepStep(p) {
  if (!p.live) return p.prep && p.prep.progress < 100 ? 'gen' : 'ready'
  if (livePreparation(p)) return 'gen'
  if (!p.preparationProgress && (p.status === 'analyzing' || p.personaQuestionsGenerating)) return 'gen'
  return 'ready'
}
export function prepare(p, panel) { p.prep = { panel: JSON.parse(JSON.stringify(panel)), progress: 0 } }
// cats: 미리 골라 둘 분야 (대시보드 '이 분야만 연습')
export async function openStart(p, mode, cats) {
  // 백엔드 연결 모드: 서버의 심사위원 구성을 받아 둔 뒤 시작 창 (최근 회차 구성, 없으면 최초 5명)
  if (p.live && p.server !== 'READY') return toast(analysisLabel(p))
  if (LIVE && p.live && !p.prep) {
    try { await loadLivePrep(p) } catch (e) { return toast(e.message || '심사위원 구성을 불러오지 못했습니다.') }
  }
  if (!p.prep && p.template) autoPrep(p)
  if (!p.prep) return toast('심사위원 구성을 불러오지 못했습니다.')
  if (p.prep.failed) {
    toast('질문을 만들지 못했습니다. 심사위원 설정에서 다시 저장해 주세요.')
    ui.start = { id: p.id, step: 'setup', mode, cats }
    return
  }
  if (prepStep(p) === 'gen') return toast(prepView(p)?.hint || '질문을 만드는 중입니다.')
  ui.start = { id: p.id, step: 'start', mode, cats }
}
export const startMode = () => 'practice' // 모드는 시작 모달에서 고릅니다. 지난 기록과 상관없이 연습이 기본
export function startLabel(p) {
  if (p?.run) return '이어서 시작' // 멈춘 회차가 있으면 누르면 이어서 하기 확인 창
  return prepStep(p) === 'gen' ? genLabel(p) : '심사 시작'
}
// 준비 중인 단계와 서버가 제공한 진행률을 표시한다.
export const genLabel = (p) => prepView(p)?.label || '질문 생성 중'
export function deletePanel(p, id) { p.panels = p.panels.filter((x) => x.id !== id) }

// 질의응답이 끝나면 회차를 기록하고 보고서를 만들기 시작합니다.
export function finishSession(id, { dur, counts, setup }) {
  const p = getProposal(id)
  const no = nextNo(p)
  const mode = setup?.mode || 'practice'
  const seq = nextSeq(p, mode)
  const st = { cats: setup?.cats || [], panel: setup?.panel || defaultPanel(TEMPLATES[p.template]) }
  st.full = setup?.full || st.panel // 연습에서 일부만 골랐어도 그 회차의 전체 구성
  if (setup?.skip?.length) st.skip = [...setup.skip] // 이 회차에서 뺀 질문 (결과 계산에 그대로 씀)
  p.sessions.push({ no, mode, seq, at: Date.now(), dur, counts, report: 0, setup: st })
  savePanel(p, { cats: st.cats, panel: st.panel }, `${MODES[mode].label} ${seq}회차`, mode)
  // 다음 회차의 심사위원 설정은 이 회차 구성으로 열림 (기본값 버튼은 처음 자동 구성)
  p.prep = { panel: JSON.parse(JSON.stringify(st.full)), progress: 100 }
  p.run = null
  p.pending = null
  return no
}
// 시안 전용 분석과 보고서 타이머. 실제 프로젝트 상태는 BE 응답으로만 갱신한다.
if (!LIVE) setInterval(() => {
  for (const p of store.proposals) {
    if (p.status === 'analyzing') {
      p.progress = Math.min(100, p.progress + 3)
      if (p.progress >= 100) {
        p.status = 'ready'
        p.template = 'B'
        autoPrep(p)
        toast(`${p.name} 심사 준비가 끝났습니다.`)
        pushNoti({ type: 'PROJECT_ANALYSIS_DONE', pid: p.id, pname: p.name })
      }
    }
    for (const s of p.sessions) if (s.report < 100) {
      s.report = Math.min(100, s.report + 4)
      if (s.report >= 100) pushNoti({ type: 'SESSION_REPORT_READY', pid: p.id, pname: p.name, sno: s.no, slabel: `${MODES[s.mode || 'practice'].label} ${s.seq || s.no}회차` })
    }
    if (p.prep && p.prep.progress < 100) {
      p.prep.progress = Math.min(100, p.prep.progress + 5)
      if (p.prep.progress >= 100) { toast(`${p.name} 질문을 다시 만들었습니다.`); pushNoti({ type: 'QUESTIONS_READY', pid: p.id, pname: p.name, regen: true }) }
    }
  }
}, 1000)

// ───────── 목록 정렬 · 상태 문구 · 이동
export const SORTS = [['recent', '최근 연습순'], ['date', '발표일 가까운 순'], ['created', '등록순']]
export function sorted(list = store.proposals) {
  const xs = [...list]
  if (store.sort === 'date') xs.sort((a, b) => (a.date || '9999').localeCompare(b.date || '9999')) // 발표일이 없으면(미정) 맨 뒤
  else if (store.sort === 'created') xs.sort((a, b) => a.createdAt - b.createdAt)
  else xs.sort((a, b) => (lastAt(b) || b.createdAt) - (lastAt(a) || a.createdAt))
  return xs
}
export function analysisLabel(p, label = '자료 분석 중') {
  if (!p.live) return `${label} ${p.progress}%`
  return prepView(p)?.label || '준비 중'
}
export function statusLine(p) {
  const g = generating(p)
  if (p.status === 'analyzing') return { t: analysisLabel(p), hl: true }
  if (p.status === 'nofiles') return { t: '자료 없음', hl: true }
  if (p.status === 'failed') return { t: '자료 분석 실패', hl: true }
  if (p.live && prepStep(p) === 'gen') return { t: prepView(p)?.label || '질문 생성 중', hl: true }
  if (p.run) return { t: `${p.run.label || p.run.no + '회차'} 진행 중 · 질문 ${p.run.q + 1}에서 멈춤`, hl: true }
  if (g) return { t: `보고서 생성 중 · ${g.report}%`, hl: true }
  if (p.sessions.length) return { t: `${countText(p)} · 최근 ${fmtMD(lastAt(p))}`, hl: false }
  return { t: '기록 없음', hl: false }
}
export const countText = (p) => ['practice', 'real'].map((m) => [MODES[m].label, modeSessions(p, m).length]).filter(([, n]) => n).map(([l, n]) => `${l} ${n}회`).join(' · ')
export function openAdd(id = null) { ui.add = { id } }
export async function retryProposalAnalysis(p, detail) {
  if (p && !p.live) { p.status = 'analyzing'; p.progress = 0; p.failCode = null; toast('자료 분석을 다시 시작했습니다.'); return true } // 목업
  if (!p?.live || p.status !== 'failed' || getProposal(p.id) !== p || !canRetryFailure(p.id, detail)) return false
  const user = store.user
  try {
    const res = await projectApi.retry(p.id, detail.analysisAttempt)
    if (store.user !== user) return false
    if (getProposal(p.id) === p && p.status === 'failed' && res?.status && res.status !== 'FAILED') {
      p.prep = null
      p.preparationProgress = null
      p.base = null
      p.server = res.status
      p.status = STATUS[res.status] || p.status
      p.analysisAttempt = res.analysisAttempt
    }
    const started = res?.status === 'PROCESSING'
    toast(started ? '자료 분석을 다시 시작했습니다.' : '분석 상태가 변경되었습니다.')
    return started
  } catch (e) {
    if (store.user === user) toast(e?.message || '분석 재시도에 실패했습니다.')
    return false
  } finally {
    if (store.user === user) {
      const err = await loadProjects()
      if (err) toast(err)
    }
  }
}
export function openProposal(router, p) {
  if (p.status === 'failed') return router.push({ name: 'home', query: { project: p.id, fail: '1' } })
  if (p.status === 'analyzing') return toast('자료를 분석하는 중입니다. 잠시만 기다려 주세요.')
  if (p.status === 'nofiles') return openAdd(p.id)
  const g = generating(p)
  if (g) return router.push(`/proposals/${p.id}/report`)
  if (p.run) return (ui.resume = p.id) // 이어서 하기 확인 창을 지금 화면 위에
  if (p.sessions.length || (p.live && p.server === 'READY')) return router.push(`/proposals/${p.id}/dashboard`)
  return openStart(p)
}
