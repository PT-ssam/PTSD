import assert from 'node:assert/strict'
import test from 'node:test'
import { clearAuth, fieldData } from '../src/lib/api.js'
import { fieldDataRow, matchingFieldData } from '../src/lib/fieldData.js'

const technology = { personaId: '7', personaFieldId: '21' }
const rows = [
  { id: '100', personaFieldIds: ['21'] },
  { id: '101', personaFieldIds: ['22'] },
  { id: '102', personaFieldIds: ['21', '22'] },
]

test('위원의 서버 분야 ID와 일치하는 현장데이터만 고를 수 있다', () => {
  assert.deepEqual(matchingFieldData(rows, 21).map(row => row.id), ['100', '102'])
  assert.deepEqual(matchingFieldData(rows, '22').map(row => row.id), ['101', '102'])
  assert.deepEqual(matchingFieldData(rows, null), [])
})

test('서버의 큰 자료 ID를 문자열로 보존한다', () => {
  const row = fieldDataRow({
    fieldDataId: '9223372036854775807', title: '기술 심사', questionCount: 2,
    createdAt: '2026-12-01T00:00:00Z', personaFieldIds: ['21'], sourceProjectId: '9223372036854775806',
  })
  assert.equal(row.id, '9223372036854775807')
  assert.equal(row.sourceProjectId, '9223372036854775806')
  assert.equal(row.extracted, 2)
  assert.deepEqual(matchingFieldData([row], technology.personaFieldId), [row])
})

const dataResponse = (data) => Response.json({ data })

test('동시 조회와 다시 연 선택 창은 빈 목록도 공유하고 60초 뒤에 다시 조회한다', async (t) => {
  clearAuth()
  let now = 0
  let calls = 0
  t.mock.method(Date, 'now', () => now)
  t.mock.method(globalThis, 'fetch', async (url) => {
    assert.equal(url, '/api/field-data')
    calls++
    return dataResponse([])
  })

  const first = fieldData.list()
  assert.equal(fieldData.list(), first)
  assert.deepEqual(await first, [])
  now = 59_999
  assert.deepEqual(await fieldData.list(), [])
  assert.equal(calls, 1)
  now = 60_000
  await fieldData.list()
  assert.equal(calls, 2)
})

test('등록·삭제 성공과 선택 거절 후 강제 갱신은 목록 캐시를 비운다', async (t) => {
  clearAuth()
  let records = [{ fieldDataId: '1' }]
  let reads = 0
  t.mock.method(globalThis, 'fetch', async (url, { method } = {}) => {
    if (url === '/api/user/csrf') return dataResponse({ headerName: 'X-CSRF', token: 'test' })
    if (method === 'GET') {
      reads++
      return dataResponse(records)
    }
    if (method === 'POST') {
      records = [...records, { fieldDataId: '2' }]
      return dataResponse({ summary: records[1] })
    }
    assert.equal(url, '/api/field-data/2')
    records = records.filter(row => row.fieldDataId !== '2')
    return new Response(null, { status: 204 })
  })

  assert.equal((await fieldData.list()).length, 1)
  await fieldData.create({ title: '자료' })
  assert.equal((await fieldData.list()).length, 2)
  await fieldData.remove('2')
  assert.equal((await fieldData.list()).length, 1)
  records = []
  assert.equal((await fieldData.list()).length, 1)
  assert.deepEqual(await fieldData.list({ refresh: true }), [])
  assert.equal(reads, 4)
})

test('계정을 바꾼 뒤 도착한 이전 조회는 새 캐시에 들어가지 않는다', async (t) => {
  clearAuth()
  let completeFirst
  let calls = 0
  t.mock.method(globalThis, 'fetch', async () => ++calls === 1
    ? new Promise(resolve => { completeFirst = resolve })
    : dataResponse([{ fieldDataId: '2' }]))

  const former = fieldData.list()
  clearAuth()
  assert.deepEqual(await fieldData.list(), [{ fieldDataId: '2' }])
  completeFirst(dataResponse([{ fieldDataId: '1' }]))
  await assert.rejects(former, error => error.status === 401)
  assert.deepEqual(await fieldData.list(), [{ fieldDataId: '2' }])
  assert.equal(calls, 2)
})

test('조회가 실패하면 그 응답을 재사용하지 않고 다시 조회한다', async (t) => {
  clearAuth()
  let calls = 0
  t.mock.method(globalThis, 'fetch', async () => ++calls === 1
    ? Response.json({ message: '잠시 사용할 수 없습니다.' }, { status: 503 })
    : dataResponse([]))

  await assert.rejects(fieldData.list(), error => error.status === 503)
  assert.deepEqual(await fieldData.list(), [])
  assert.equal(calls, 2)
})
