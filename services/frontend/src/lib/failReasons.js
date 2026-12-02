// 분석 · 작업 실패 이유: 서버 에러 코드 → 사람이 읽는 말. 모르는 코드는 기본 문구
const REASONS = {
  DOCUMENT_PARSE_FAILED: '파일에서 문서 내용을 읽지 못했습니다.',
  PDF_TABLE_DETECTION_CRASH: 'PDF에서 표를 찾는 중에 문서 분석기가 비정상 종료되었습니다. 원본에서 PDF를 다시 내보낸 뒤 새 프로젝트에 제출해 주세요.',
  DOCUMENT_PARSE_TIMEOUT: '문서를 읽는 데 시간이 너무 오래 걸렸습니다.',
  SOURCE_NOT_FOUND: '올린 파일을 찾지 못했습니다.',
  SOURCE_TOO_LARGE: '파일이 너무 큽니다. 파일 크기를 줄여 새 프로젝트에 제출해 주세요.',
  EXPECTED_QA_FORMAT_INVALID: '예상 질의응답 자료에서 문항을 구분할 수 없습니다. “질의 1. …” 다음 줄에 답변을 적거나, 질문은 “Q1. …”, 답변은 “A: …”로 표시한 뒤 수정한 파일을 새 프로젝트에 제출해 주세요.',
  DOCUMENT_EMBEDDING_FAILED: '문서 임베딩을 만들지 못했습니다.',
  DOCUMENT_INDEX_FAILED: '문서 색인을 저장하지 못했습니다.',
  EMBEDDING_ARTIFACT_TOO_LARGE: '임베딩 결과가 저장 가능한 크기를 초과했습니다. 더 작은 파일을 새 프로젝트에 제출해 주세요.',
  PARSED_DOCUMENT_NOT_FOUND: '읽어 둔 문서를 찾지 못했습니다.',
  EMBEDDING_FAILED: '문서 내용을 정리(임베딩)하지 못했습니다.',
  EMBEDDING_ARTIFACT_NOT_FOUND: '정리한 문서 내용을 찾지 못했습니다.',
  EMBEDDING_ARTIFACT_READ_FAILED: '정리한 문서 내용을 읽지 못했습니다.',
  EMBEDDING_INDEX_WRITE_FAILED: '문서 내용을 저장하지 못했습니다.',
  VECTOR_STORE_FAILED: '문서 내용을 저장하지 못했습니다.',
  STORAGE_WRITE_FAILED: '파일을 저장하지 못했습니다.',
  ANALYSIS_LLM_FAILED: 'AI가 자료를 분석하지 못했습니다.',
  ANALYSIS_TIMEOUT: '자료 분석 시간이 초과되었습니다.',
  PERSONA_LLM_FAILED: 'AI가 심사위원을 만들지 못했습니다.',
  PERSONA_DRAFT_INVALID: '만들어진 심사위원 정보가 올바르지 않습니다.',
  PERSONA_DRAFT_REJECTED: '심사위원을 만들지 못했습니다.',
  QUESTION_GENERATION_FAILED: 'AI가 질문을 만들지 못했습니다.',
  QUESTION_VALIDATION_FAILED: '생성된 질문이 검증을 통과하지 못했습니다.',
  AI_JOB_INTERRUPTED: '처리 중에 작업이 끊겼습니다.',
  FILE_EXECUTION_INTERRUPTED: '파일 처리 중에 작업이 끊겼습니다.',
  CONTEXT_LOAD_FAILED: '분석에 필요한 자료를 불러오지 못했습니다.',
  EVALUATION_LLM_FAILED: 'AI가 답변을 채점하지 못했습니다.',
  REPORT_FAILED: '보고서를 만들지 못했습니다.',
  INTERNAL_ERROR: '서버 내부 오류입니다.',
}
export const DEFAULT_FAIL = '서버에서 상세 원인을 제공하지 않았습니다.'
export const failReason = code => Object.hasOwn(REASONS, code) ? REASONS[code] : (code ? `서버에서 보고한 오류 코드: ${code}` : DEFAULT_FAIL)
// 작업 종류 → 한국어
const JOBS = { PARSING: '파싱', PARSE: '파싱', EMBEDDING: '임베딩', EVALUATION: '평가', PERSONA: '심사위원 생성', QUESTION: '질문 생성', REPORT: '보고서' }
export const jobLabel = (t) => JOBS[String(t || '').toUpperCase()] || t || '-'
