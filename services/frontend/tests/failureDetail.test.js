import assert from 'node:assert/strict'
import test from 'node:test'
import { canRetryFailure, completedFileLabel, failedFileRows, failureReason, failureStageLabel } from '../src/lib/failureDetail.js'

test('only an eligible failed detail for this project with a valid attempt permits retry', () => {
  const detail = { projectId: '7', status: 'FAILED', analysisAttempt: 3, canRetry: true }
  assert.equal(canRetryFailure('7', detail), true)
  for (const change of [{ projectId: '8' }, { status: 'PROCESSING' }, { canRetry: false },
    { canRetry: undefined }, { analysisAttempt: null }, { analysisAttempt: 0 }]) {
    assert.equal(canRetryFailure('7', { ...detail, ...change }), false)
  }
})

test('reported failure stage selects the matching job reason and unknowns remain generic', () => {
  const detail = { failureStage: 'FILE_PARSING', errorCode: 'DOCUMENT_PARSE_FAILED',
    initialPersonaGeneration: { generationStatus: 'FAILED', errorCode: 'QUESTION_VALIDATION_FAILED' } }
  assert.match(failureReason(detail), /문서 내용을 읽지/)
  assert.match(failureReason({ ...detail, failureStage: 'QUESTION_GENERATION' }), /질문이 검증/)
  assert.match(failureReason({}), /상세 원인/)
  assert.match(failureStageLabel(null), /확인되지/)
})

test('invalid expected Q&A explains both supported formats and where to submit the correction', () => {
  const reason = failureReason({ errorCode: 'EXPECTED_QA_FORMAT_INVALID', canRetry: false })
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
    assert.equal(failureReason({ errorCode, canRetry: false }), expected)
  }
  assert.match(failureReason({ errorCode: 'UNKNOWN_JOB_ERROR' }), /UNKNOWN_JOB_ERROR/)
})

test('only backend-attributed files receive a stage and cause, including for historical PDFs', () => {
  const failedFiles = [
    { fileId: '11', fileType: 'RFP', originalName: '표가 있는 문서.pdf', stage: 'FILE_PARSING', errorCode: 'DOCUMENT_PARSE_FAILED' },
    { fileId: '12', fileType: 'PROPOSAL', originalName: '제안.pdf', stage: 'FILE_INDEXING', errorCode: null },
  ]
  assert.deepEqual(failedFileRows({ failedFiles }), [
    { id: '11', type: '제안요청서(RFP)', name: '표가 있는 문서.pdf', stage: '파일 읽기', reason: '파일에서 문서 내용을 읽지 못했습니다.' },
    { id: '12', type: '제안서', name: '제안.pdf', stage: '문서 색인 저장', reason: '서버에서 상세 원인을 제공하지 않았습니다.' },
  ])
  assert.deepEqual(failedFileRows(null), [])
  assert.deepEqual(failedFileRows({ failedFiles: [] }), [])
})

test('completed submitted file count comes directly from the backend and honors indexing mode', () => {
  assert.equal(completedFileLabel({ successfulFileCount: 0, fileIndexingEnabled: false }), '제출 파일 중 파싱·임베딩 완료 · 0개')
  assert.equal(completedFileLabel({ successfulFileCount: 2, fileIndexingEnabled: true }), '제출 파일 중 파싱·임베딩·색인 저장 완료 · 2개')
  assert.equal(completedFileLabel(null), '')
})
