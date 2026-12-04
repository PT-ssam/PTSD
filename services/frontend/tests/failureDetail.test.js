import assert from 'node:assert/strict'
import test from 'node:test'
import { canRetryFailure, failedFileSummaries } from '../src/lib/failureDetail.js'
import { failReason } from '../src/lib/failReasons.js'

test('only an eligible failed detail for this project with a valid attempt permits retry', () => {
  const detail = { projectId: '7', status: 'FAILED', analysisAttempt: 3, canRetry: true }
  assert.equal(canRetryFailure('7', detail), true)
  for (const change of [{ projectId: '8' }, { status: 'PROCESSING' }, { canRetry: false },
    { canRetry: undefined }, { analysisAttempt: null }, { analysisAttempt: 0 }]) {
    assert.equal(canRetryFailure('7', { ...detail, ...change }), false)
  }
})

test('invalid expected Q&A explains both supported formats and where to submit the correction', () => {
  const reason = failReason('EXPECTED_QA_FORMAT_INVALID')
  assert.match(reason, /문항을 구분할 수 없습니다/)
  assert.match(reason, /질의 1.*다음 줄에 답변/)
  assert.match(reason, /Q1\..*A:.*새 프로젝트에 제출/)
  assert.doesNotMatch(reason, /재시도|다시 시도/)
})

test('known failures retain readable reasons without inferring a format problem or prescribing retry', () => {
  for (const [errorCode, expected] of [
    ['ANALYSIS_LLM_FAILED', 'AI가 자료를 분석하지 못했습니다.'],
    ['CONTEXT_LOAD_FAILED', '분석에 필요한 자료를 불러오지 못했습니다.'],
    ['SOURCE_NOT_FOUND', '올린 파일을 찾지 못했습니다.'],
  ]) {
    assert.equal(failReason(errorCode), expected)
  }
  assert.match(failReason('UNKNOWN_JOB_ERROR'), /UNKNOWN_JOB_ERROR/)
})

test('같은 파일은 앞 단계의 쉬운 오류 설명과 함께 한 번만 표시한다', () => {
  const failedFiles = [
    { fileId: '11', fileType: 'RFP', originalName: '표가 있는 문서.pdf', stage: 'FILE_PARSING', errorCode: 'DOCUMENT_PARSE_FAILED' },
    { fileId: '12', fileType: 'PROPOSAL', originalName: '제안.pdf', stage: 'FILE_INDEXING', errorCode: null },
    { fileId: '11', fileType: 'RFP', originalName: '표가 있는 문서.pdf', stage: 'FILE_EMBEDDING', errorCode: 'EMBEDDING_FAILED' },
    { fileId: '13', originalName: null },
  ]
  assert.deepEqual(failedFileSummaries({ failedFiles }), [
    { id: '11', name: '표가 있는 문서.pdf', reason: '파일을 읽지 못했습니다.',
      guidance: '파일이 정상적으로 열리는지, 비밀번호가 걸려 있지 않은지 확인해 주세요.' },
    { id: '12', name: '제안.pdf', reason: '분석 결과를 저장하지 못했습니다.', guidance: null },
    { id: '13', name: '파일 이름 미확인', reason: '파일 처리 중 문제가 생겼습니다.', guidance: null },
  ])
  assert.deepEqual(failedFileSummaries(null), [])
  assert.deepEqual(failedFileSummaries({ failedFiles: [] }), [])
})

test('알려진 원인은 실제로 할 수 있는 조치를 보여주고 모르는 코드는 노출하지 않는다', () => {
  const failedFiles = [
    { fileId: '1', stage: 'FILE_PARSING', errorCode: 'SOURCE_TOO_LARGE' },
    { fileId: '2', stage: 'FILE_PARSING', errorCode: 'EXPECTED_QA_FORMAT_INVALID' },
    { fileId: '3', stage: 'FILE_EMBEDDING', errorCode: 'UNKNOWN_FILE_ERROR' },
  ]
  const [large, qa, unknown] = failedFileSummaries({ failedFiles })
  assert.match(large.guidance, /용량을 줄여/)
  assert.match(qa.guidance, /Q1\. 질문.*A: 답변/)
  assert.equal(unknown.reason, '파일 내용을 분석하는 중 문제가 생겼습니다.')
  assert.equal(unknown.guidance, '파일이 정상적으로 열리는지 확인해 주세요.')
  assert.match(failedFileSummaries({ failedFiles }, true)[2].guidance, /분석 재시도 버튼/)
})
