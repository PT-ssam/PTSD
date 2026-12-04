import test from 'node:test'
import assert from 'node:assert/strict'
import { projects } from '../src/lib/api.js'
import { rejectReservationRetry, applyUploadResult, restoredFile, canCompleteFiles, SLOTS } from '../src/lib/files.js'

test('project completion checks required files and each category limit', () => {
  for (const [key, min, max] of [['rfp', 1, 5], ['proposal', 1, 5], ['deck', 0, 5], ['qa', 0, 1]]) {
    const slot = SLOTS.find(s => s.key === key)
    assert.equal(Boolean(slot.multi), max > 1)
    for (let n = 0; n <= max + 1; n++) {
      const files = { rfp: [{}], proposal: [{}], [key]: Array.from({ length: n }, () => ({})) }
      assert.equal(canCompleteFiles(files), n >= min && n <= max, key + '/' + n)
    }
  }
  assert.equal(canCompleteFiles({ rfp: [{}], proposal: [{ err: '빈 파일' }] }), false)
})

test('existing over-limit RFP and additional files can complete without accepting another file', () => {
  const restored = Array.from({ length: 6 }, (_, fileId) => ({ fileId, state: 'done' }))
  const files = { rfp: restored, proposal: [{}], deck: restored }
  assert.equal(canCompleteFiles(files), true)
  assert.equal(canCompleteFiles({ ...files, rfp: [...restored, { file: {} }] }), false)
  assert.equal(canCompleteFiles({ ...files, proposal: restored }), false)
  assert.equal(canCompleteFiles({ ...files, qa: restored }), false)
})

const apiFile = (id, status) => ({ fileId: id, fileType: 'PROPOSAL', originalName: id + '.txt', fileSize: 7, status })

test('unfinished reservation at capacity needs the original and keeps its ID through retry', () => {
  const proposal = Array.from({ length: 5 }, (_, i) => restoredFile(apiFile(String(i), i ? 'UPLOADED' : 'UPLOADING')))
  const files = { rfp: [{}], proposal }
  const original = proposal[0]
  assert.equal(original.state, 'reselect')
  assert.equal(canCompleteFiles(files), false)
  Object.assign(original, { file: {}, state: 'selected' })
  assert.equal(canCompleteFiles(files), true)
  assert.equal(applyUploadResult(proposal, original, apiFile('0', 'UPLOADED')), true)
  assert.equal(original.fileId, '0')
  assert.equal(original.state, 'done')
  assert.equal(proposal.length, 5)
})

test('5/5 conflicts and unexpected response IDs preserve the reservation for reselection or removal', () => {
  for (const reject of [
    (rows, row) => rejectReservationRetry(row),
    (rows, row) => applyUploadResult(rows, row, apiFile('unexpected', 'UPLOADED')),
  ]) {
    const rows = Array.from({length: 5}, (_, i) => restoredFile(apiFile(String(i), i ? 'UPLOADED' : 'UPLOADING')))
    Object.assign(rows[0], {file: {}, state: 'up'})
    assert.equal(reject(rows, rows[0]), false)
    assert.deepEqual(rows.map(row => row.fileId), ['0', '1', '2', '3', '4'])
    assert.equal(rows[0].state, 'reselect')
    assert.equal(rows[0].file, null)
    assert.match(rows[0].upErr, /같은 원본/)
    assert.equal(canCompleteFiles({rfp: [{}], proposal: rows}), false)
  }
})

test('파일 PUT에 수정 창의 분석 회차를 유지하고 예약 재시도에만 retryFileId를 보낸다', async t => {
  const paths = []
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    if (path.endsWith('/csrf')) return Response.json({data: {headerName: 'X-Test', token: 'test'}})
    assert.equal(options.method, 'PUT')
    assert.equal(options.body.get('file').size, 1)
    paths.push(path)
    return Response.json({data: {}})
  })
  const file = new Blob(['x'])
  await projects.upload(33, 'PROPOSAL', file)
  await projects.upload(33, 'PROPOSAL', file, null, 1)
  await projects.upload(33, 'PROPOSAL', file, null, 2)
  await projects.upload(33, 'PROPOSAL', file, '123', 2)
  assert.deepEqual(paths, [
    '/api/project/33/files/PROPOSAL',
    '/api/project/33/files/PROPOSAL?analysisAttempt=1',
    '/api/project/33/files/PROPOSAL?analysisAttempt=2',
    '/api/project/33/files/PROPOSAL?retryFileId=123&analysisAttempt=2',
  ])
})
