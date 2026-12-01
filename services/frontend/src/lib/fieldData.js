// 현장데이터 (도입 전 보유 데이터): 서비스를 쓰기 전부터 회사가 가지고 있던 심사 질문 · 답변 · 배경 자료.
//   1) 현장데이터 화면에서 먼저 등록 · 저장 (이때는 심사위원과 연결하지 않음)
//   2) 심사위원 설정에서 같은 분야의 자료를 위원에게 연결한다. 목업에서는 공통 연결도 지원한다.
//   목업에서 브라우저에 저장하는 자료의 형태:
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

export const newFieldData = () => ({
  id: 'fd' + Date.now().toString(36), name: '', org: '', year: new Date().getFullYear() - 1, result: 'unknown', at: Date.now(),
  files: { rfp: [], proposal: [], ref: [] }, qaMode: 'write', qa: [{ q: '', bg: '', a: '' }], qaFiles: [],
  status: 'analyzing', progress: 0, extracted: 0,
})
