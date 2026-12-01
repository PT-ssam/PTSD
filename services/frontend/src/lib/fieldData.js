// 현장데이터 (도입 전 보유 데이터): 서비스를 쓰기 전부터 회사가 가지고 있던 심사 질문 · 답변 · 배경 자료.
//   1) 현장데이터 화면에서 먼저 등록 · 저장 (이때는 심사위원과 연결하지 않음)
//   2) 심사위원 설정에서 골라 '공통(회사 전체 AI 심사위원)' 또는 '개별 심사위원'에 연결 → 연결은 저장되어 다음에도 그대로
//   아래 예시·연결 상태는 목업 브라우저 저장용. 한 건의 모양:
//   { id, name, org, year, result: 'win' | 'lose' | 'unknown', at,
//     files: { rfp: [{name, meta}], proposal: [{name, meta}], ref: [] },
//     qaMode: 'write' | 'file', qa: [{ q, bg, a }], qaFiles: [{name, meta}],
//     status: 'analyzing' | 'ready', progress, extracted: 추출한 질문 수 }

export const RESULTS = [
  { v: 'win', t: '수주' },
  { v: 'lose', t: '탈락' },
  { v: 'unknown', t: '모름' },
]
export const resultText = (v) => RESULTS.find((r) => r.v === v)?.t || '모름'

export const fieldDataRow = (summary) => ({
  id: String(summary.fieldDataId),
  name: summary.title,
  sourceProjectId: summary.sourceProjectId == null ? null : String(summary.sourceProjectId),
  at: Date.parse(summary.createdAt),
  extracted: summary.questionCount,
  personaFieldIds: summary.personaFieldIds,
  status: 'ready',
})

export function matchingFieldData(rows, fieldId) {
  if (fieldId == null) return []
  return rows.filter(row => row.personaFieldIds?.some(id => String(id) === String(fieldId)))
}

// 질문 · 답변 파일로 받을 수 있는 형식 (자료 칸은 제안 등록과 같은 형식)
export const QA_FORMATS = ['txt', 'docx', 'doc', 'hwp', 'hwpx', 'xlsx', 'md', 'pdf']

const f = (name, meta) => ({ name, meta })
const DAY = 86400000

export function seedFieldData(now = Date.now()) {
  return [
    {
      id: 'fd1', name: '○○공사 통합 데이터 허브 구축', org: '○○공사', year: 2024, result: 'win', at: now - 9 * DAY,
      files: { rfp: [f('통합데이터허브_RFP.pdf', 'PDF · 3.2MB')], proposal: [f('통합데이터허브_제안서_최종.pptx', 'PPTX · 18.4MB')], ref: [f('발표평가_피드백_메모.docx', 'DOCX · 84KB')] },
      qaMode: 'write',
      qa: [
        { q: '기존 시스템과 병행 운영 기간에 데이터 정합성은 어떻게 보장합니까?', bg: '기술 위원 · 이전 사업에서 이관 사고 경험', a: '이중 적재 후 일 단위 건수 · 해시 비교, 불일치 시 자동 재처리로 대응한다고 답변.' },
        { q: '인력 투입 계획에서 PM 겸직 비율이 높은데 괜찮습니까?', bg: '재무 위원 · 단가 대비 투입 MM 질문', a: '핵심 단계(설계 · 이행)는 전담, 그 외 단계만 겸직이라고 답변.' },
        { q: '개인정보 가명처리 기준은 어디를 따릅니까?', bg: '수행 위원', a: '개인정보보호위원회 가명정보 처리 가이드라인 기준으로 답변.' },
      ],
      qaFiles: [], status: 'ready', progress: 100, extracted: 14,
    },
    {
      id: 'fd2', name: '△△시 교통 빅데이터 플랫폼', org: '△△시', year: 2023, result: 'lose', at: now - 4 * DAY,
      files: { rfp: [f('교통빅데이터_RFP.hwp', 'HWP · 1.1MB')], proposal: [f('교통빅데이터_제안서.pdf', 'PDF · 22.0MB')], ref: [] },
      qaMode: 'file', qa: [], qaFiles: [f('발표평가_질의응답_정리.txt', 'TXT · 12KB')],
      status: 'ready', progress: 100, extracted: 9,
    },
  ]
}

export const newFieldData = () => ({
  id: 'fd' + Date.now().toString(36), name: '', org: '', year: new Date().getFullYear() - 1, result: 'unknown', at: Date.now(),
  files: { rfp: [], proposal: [], ref: [] }, qaMode: 'write', qa: [{ q: '', bg: '', a: '' }], qaFiles: [],
  status: 'analyzing', progress: 0, extracted: 0,
})
