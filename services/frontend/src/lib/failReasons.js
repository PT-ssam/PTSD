// 분석 · 작업 실패 이유: 서버 에러 코드 → 사람이 읽는 말. 모르는 코드는 기본 문구
const REASONS = {
  DOCUMENT_PARSE_FAILED: '문서를 읽지 못했습니다. 파일이 손상되었거나 암호가 걸려 있을 수 있습니다.',
  DOCUMENT_PARSE_TIMEOUT: '문서를 읽는 데 시간이 너무 오래 걸렸습니다. 쪽수가 아주 많은 파일인지 확인해 주세요.',
  SOURCE_NOT_FOUND: '올린 파일을 찾지 못했습니다. 파일을 다시 올려 주세요.',
  SOURCE_TOO_LARGE: '파일이 너무 큽니다. 크기를 줄여서 다시 올려 주세요.',
  PARSED_DOCUMENT_NOT_FOUND: '읽어 둔 문서를 찾지 못했습니다. 분석을 다시 시도해 주세요.',
  EMBEDDING_FAILED: '문서 내용을 정리(임베딩)하지 못했습니다. 분석을 다시 시도해 주세요.',
  EMBEDDING_ARTIFACT_NOT_FOUND: '정리한 문서 내용을 찾지 못했습니다. 분석을 다시 시도해 주세요.',
  EMBEDDING_ARTIFACT_READ_FAILED: '정리한 문서 내용을 읽지 못했습니다. 분석을 다시 시도해 주세요.',
  EMBEDDING_INDEX_WRITE_FAILED: '문서 내용을 저장하지 못했습니다. 분석을 다시 시도해 주세요.',
  VECTOR_STORE_FAILED: '문서 내용을 저장하지 못했습니다. 분석을 다시 시도해 주세요.',
  STORAGE_WRITE_FAILED: '파일을 저장하지 못했습니다. 분석을 다시 시도해 주세요.',
  ANALYSIS_LLM_FAILED: 'AI가 자료를 분석하지 못했습니다. 분석을 다시 시도해 주세요.',
  ANALYSIS_TIMEOUT: '자료 분석 시간이 초과되었습니다. 분석을 다시 시도해 주세요.',
  PERSONA_LLM_FAILED: 'AI가 심사위원을 만들지 못했습니다. 분석을 다시 시도해 주세요.',
  PERSONA_DRAFT_INVALID: '만들어진 심사위원 정보가 올바르지 않습니다. 분석을 다시 시도해 주세요.',
  PERSONA_DRAFT_REJECTED: '심사위원을 만들지 못했습니다. 분석을 다시 시도해 주세요.',
  QUESTION_GENERATION_FAILED: 'AI가 질문을 만들지 못했습니다. 다시 시도해 주세요.',
  QUESTION_VALIDATION_FAILED: '만들어진 질문이 올바르지 않습니다. 다시 시도해 주세요.',
  AI_JOB_INTERRUPTED: '처리 중에 작업이 끊겼습니다. 분석을 다시 시도해 주세요.',
  FILE_EXECUTION_INTERRUPTED: '파일 처리 중에 작업이 끊겼습니다. 분석을 다시 시도해 주세요.',
  CONTEXT_LOAD_FAILED: '분석에 필요한 자료를 불러오지 못했습니다. 분석을 다시 시도해 주세요.',
  EVALUATION_LLM_FAILED: 'AI가 답변을 채점하지 못했습니다.',
  REPORT_FAILED: '보고서를 만들지 못했습니다.',
  INTERNAL_ERROR: '서버 내부 오류입니다. 분석을 다시 시도해 주세요.',
}
export const DEFAULT_FAIL = '자료를 분석하지 못했습니다. 파일이 손상되었거나 암호가 걸려 있지 않은지 확인한 뒤 다시 시도해 주세요.'
export const failReason = (code) => (code && REASONS[code]) || DEFAULT_FAIL
// 작업 종류 → 한국어
const JOBS = { PARSING: '파싱', PARSE: '파싱', EMBEDDING: '임베딩', EVALUATION: '평가', PERSONA: '심사위원 생성', QUESTION: '질문 생성', REPORT: '보고서' }
export const jobLabel = (t) => JOBS[String(t || '').toUpperCase()] || t || '-'
