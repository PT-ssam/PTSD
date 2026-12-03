// 현장데이터 (현장 Q&A): 실제 심사 · 발표 리허설에서 받은 질문과 답변을 분야별로 등록해 두는 자료.
//   1) 현장데이터 화면에서 등록 (자료 이름 · 출처 프로젝트(선택) · 질문마다 분야 · 출처 · 질문 · 답변)
//   2) 심사위원 설정에서 위원 한 명에 같은 분야의 자료 한 건을 연결 (공통 연결은 없음, PR #148)
//   목업도 백엔드와 같은 모양으로 브라우저에 저장:
//   { id, name, sourceProjectId, at, extracted: 질문 수, personaFieldIds: [분야 이름], status: 'ready', result,
//     qa: [{ q, a, field, sourceType: 'REVIEW' | 'REHEARSAL' }] }

export const fieldDataRow = (summary) => ({
  id: String(summary.fieldDataId),
  name: summary.title,
  sourceProjectId: summary.sourceProjectId == null ? null : String(summary.sourceProjectId),
  at: Date.parse(summary.createdAt),
  extracted: summary.questionCount,
  personaFieldIds: summary.personaFieldIds,
  result: summary.result?.toLowerCase() ?? 'unknown',
  status: 'ready',
})

export function matchingFieldData(rows, fieldId) {
  if (fieldId == null) return []
  return rows.filter(row => row.personaFieldIds?.some(id => String(id) === String(fieldId)))
}

// 목업: 등록 창이 만든 요청(백엔드와 같은 모양) → 브라우저에 저장할 자료. 목업의 분야 id는 분야 이름
export function mockFieldData(body, id = 'fd' + Date.now().toString(36)) {
  const qa = body.qaItems.map((x) => ({ q: x.question, a: x.answer || '', field: x.personaFieldId, sourceType: x.sourceType }))
  return {
    id, name: body.title, sourceProjectId: body.sourceProjectId ?? null, at: Date.now(),
    extracted: qa.length, personaFieldIds: [...new Set(qa.map((x) => x.field))], status: 'ready', qa,
    result: body.result || 'unknown', // 제안 결과(목업): win 수주 · lose 탈락 · unknown 모름
  }
}

// 목업 자료의 질문이 바뀐 뒤 질문 수 · 분야를 다시 셈
export function recountFieldData(d) {
  d.extracted = d.qa.length
  d.personaFieldIds = [...new Set(d.qa.map((x) => x.field).filter(Boolean))]
  return d
}
export const RESULT_TEXT = { win: '수주', lose: '탈락', unknown: '모름' }
