import assert from 'node:assert/strict'
import test from 'node:test'
import { documentProgress, fileStageLabel } from '../src/lib/projectProgress.js'

const project = {
  uploadedFileCount: 5,
  parsedFileCount: 3,
  embeddedFileCount: 2,
  indexedFileCount: 1,
  fileIndexingEnabled: true,
}

test('파일 단계가 겹쳐 실행돼도 완료 개수를 각각 더한다', () => {
  assert.deepEqual(documentProgress(project), { percent: 40, complete: false })
  assert.equal(fileStageLabel(project), '업로드 5/5 · 파싱 3/5 · 임베딩 2/5 · 적재 1/5')
})

test('적재를 사용하는 환경에서는 전체 적재가 끝나야 문서 준비가 완료된다', () => {
  const waiting = { ...project, parsedFileCount: 5, embeddedFileCount: 5, indexedFileCount: 4 }
  assert.deepEqual(documentProgress(waiting), { percent: 93, complete: false })
  assert.deepEqual(documentProgress({ ...waiting, indexedFileCount: 5 }), { percent: 100, complete: true })
})

test('적재가 꺼진 환경에서는 파싱과 임베딩만 진행률에 포함한다', () => {
  const withoutIndex = { ...project, parsedFileCount: 5, embeddedFileCount: 5, fileIndexingEnabled: false }
  assert.deepEqual(documentProgress(withoutIndex), { percent: 100, complete: true })
  assert.equal(fileStageLabel(withoutIndex), '업로드 5/5 · 파싱 5/5 · 임베딩 5/5')
})

test('파일이 없거나 구버전 응답에 처리 단계가 없으면 퍼센트를 표시하지 않는다', () => {
  assert.deepEqual(documentProgress({ ...project, uploadedFileCount: 0 }), { percent: null, complete: false })
  const oldResponse = { uploadedFileCount: 2, parsedFileCount: 1 }
  assert.deepEqual(documentProgress(oldResponse), { percent: null, complete: false })
  assert.equal(fileStageLabel(oldResponse), '업로드 2/2 · 파싱 1/2')
})
