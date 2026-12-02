import { failReason } from './failReasons.js'

const stages = new Map([
  ['FILE_PARSING', '파일 읽기'],
  ['FILE_EMBEDDING', '문서 임베딩'],
  ['FILE_INDEXING', '문서 색인 저장'],
  ['INITIAL_DRAFT', '초기 심사위원 초안 생성'],
  ['QUESTION_GENERATION', '질문 생성'],
])

export const failureStageLabel = stage => stages.get(stage) || '확인되지 않음'

export function canRetryFailure(id, detail) {
  return detail?.projectId === id && detail.status === 'FAILED' && detail.canRetry === true &&
    Number.isSafeInteger(detail.analysisAttempt) && detail.analysisAttempt > 0
}

export function failureReason(detail) {
  const generation = detail.initialPersonaGeneration
  const questionFailure = detail.failureStage === 'QUESTION_GENERATION' ||
    (!detail.failureStage && generation?.generationStatus === 'FAILED' && !detail.errorCode)
  const code = questionFailure ? generation?.errorCode : detail.errorCode
  return failReason(code)
}

const fileTypes = new Map([
  ['RFP', '제안요청서(RFP)'],
  ['PROPOSAL', '제안서'],
  ['EXPECTED_QA', '예상 질의응답'],
  ['ADDITIONAL', '참고자료'],
])

export function failedFileRows(failureDetail) {
  return (failureDetail?.failedFiles ?? []).map(file => ({
    id: file.fileId,
    type: fileTypes.get(file.fileType) || '파일 유형 미확인',
    name: file.originalName || '파일 이름 미확인',
    stage: failureStageLabel(file.stage),
    reason: failReason(file.errorCode),
  }))
}

export function completedFileLabel(failureDetail) {
  const count = failureDetail?.successfulFileCount
  if (!Number.isSafeInteger(count) || count < 0) return ''
  const stages = failureDetail.fileIndexingEnabled ? '파싱·임베딩·색인 저장' : '파싱·임베딩'
  return `제출 파일 중 ${stages} 완료 · ${count}개`
}
