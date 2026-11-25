import assert from 'node:assert/strict'
import test from 'node:test'
import { sessions } from '../src/lib/api.js'
import { reportLocation, scoreDelta } from '../src/lib/homeReports.js'

test('연습·실전이 섞여도 직전 점수 대비 상승·하락·동점을 표시한다', () => {
  const real = { mode: 'REAL', average: 8.1 }
  const practice = { mode: 'PRACTICE', average: 8.2 }
  assert.equal(scoreDelta(practice, real).text, '▲ 0.1')
  assert.equal(scoreDelta(real, practice).text, '▼ 0.1')
  assert.equal(scoreDelta(real, { average: 8.1 }).direction, 'same')
})

test('최신 또는 직전 점수가 비어 있으면 비교하지 않는다', () => {
  assert.equal(scoreDelta({ average: 8.4 }, null), null)
  assert.equal(scoreDelta(null, { average: 8.4 }), null)
  assert.equal(scoreDelta({ average: null }, { average: 8.4 }), null)
})

test('표시 회차 대신 문자열 세션 ID로 보고서에 이동하고 같은 ID로 API를 호출한다', async (t) => {
  const sessionId = '9007199254740993'
  assert.deepEqual(reportLocation(sessionId), { name: 'server-report', params: { sessionId } })
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/sessions/9007199254740993/report')
    assert.equal(options.method, 'GET')
    return Response.json({ data: { sessionId, status: 'EVALUATING', report: null } })
  })
  assert.deepEqual(await sessions.report(sessionId), { sessionId, status: 'EVALUATING', report: null })
})
