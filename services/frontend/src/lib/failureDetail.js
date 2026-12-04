export function canRetryFailure(id, detail) {
  return detail?.projectId === id && detail.status === 'FAILED' && detail.canRetry === true &&
    Number.isSafeInteger(detail.analysisAttempt) && detail.analysisAttempt > 0
}

const fileReasons = new Map([
  ['EXPECTED_QA_FORMAT_INVALID', {
    reason: '질문과 답변을 구분하지 못했습니다.',
    guidance: '“Q1. 질문”을 쓰고, 다음 줄에 “A: 답변”을 적어 주세요.',
  }],
  ['SOURCE_TOO_LARGE', {
    reason: '파일이 너무 큽니다.',
    guidance: '파일 용량을 줄여 주세요.',
  }],
  ['SOURCE_NOT_FOUND', {
    reason: '올린 파일을 찾을 수 없습니다.',
    guidance: '제출한 원본 파일을 다시 준비해 주세요.',
  }],
  ['PDF_TABLE_DETECTION_CRASH', {
    reason: 'PDF에 있는 표를 읽지 못했습니다.',
    guidance: '원본 문서에서 PDF를 다시 저장한 뒤, 표가 정상적으로 보이는지 확인해 주세요.',
  }],
  ['DOCUMENT_PARSE_TIMEOUT', {
    reason: '파일을 읽는 데 시간이 너무 오래 걸렸습니다.',
    guidance: '파일이 정상적으로 열리는지 확인해 주세요.',
  }],
  ['FILE_EXECUTION_INTERRUPTED', {
    reason: '파일을 처리하는 중에 작업이 끊겼습니다.',
    retryGuidance: '분석 재시도 버튼으로 다시 시도해 주세요.',
  }],
  ['EMBEDDING_ARTIFACT_TOO_LARGE', {
    reason: '파일 내용이 많아 분석 결과를 저장하지 못했습니다.',
    guidance: '파일 내용을 줄이거나 문서를 나눠 주세요.',
  }],
])

const stageReasons = new Map([
  ['FILE_PARSING', {
    reason: '파일을 읽지 못했습니다.',
    guidance: '파일이 정상적으로 열리는지, 비밀번호가 걸려 있지 않은지 확인해 주세요.',
  }],
  ['FILE_EMBEDDING', {
    reason: '파일 내용을 분석하는 중 문제가 생겼습니다.',
    guidance: '파일이 정상적으로 열리는지 확인해 주세요.',
    retryGuidance: '파일이 정상적으로 열린다면, 분석 재시도 버튼으로 다시 시도해 주세요.',
  }],
  ['FILE_INDEXING', {
    reason: '분석 결과를 저장하지 못했습니다.',
    retryGuidance: '분석 재시도 버튼으로 다시 시도해 주세요.',
  }],
])

export function failedFileSummaries(failureDetail, canRetry = false) {
  const files = new Map()
  // 서버가 앞 단계의 오류를 먼저 내려준다.
  for (const { fileId, originalName, stage, errorCode } of failureDetail?.failedFiles ?? []) {
    if (files.has(fileId)) continue
    const copy = fileReasons.get(errorCode) ?? stageReasons.get(stage)
    files.set(fileId, {
      id: fileId,
      name: originalName || '파일 이름 미확인',
      reason: copy?.reason ?? '파일 처리 중 문제가 생겼습니다.',
      guidance: (canRetry ? copy?.retryGuidance : undefined) ?? copy?.guidance ?? null,
    })
  }
  return [...files.values()]
}
