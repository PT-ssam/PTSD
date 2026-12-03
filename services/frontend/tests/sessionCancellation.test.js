import assert from 'node:assert/strict'
import test from 'node:test'
import { sessions } from '../src/lib/api.js'

test('평가 없이 회차를 취소하고 이미 종료한 회차의 충돌을 전달한다', async (t) => {
  let status = 204
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    if (path === '/api/user/csrf') return Response.json({ data: { headerName: 'X-XSRF-TOKEN', token: 'test' } })
    assert.equal(path, '/api/sessions/71/cancel')
    assert.equal(options.method, 'POST')
    return new Response(null, { status })
  })
  await sessions.cancel('71')
  status = 409
  await assert.rejects(sessions.cancel('71'), { status: 409 })
})
