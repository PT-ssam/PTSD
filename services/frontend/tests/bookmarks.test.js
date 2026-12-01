import assert from 'node:assert/strict'
import test from 'node:test'
import { bookmarks } from '../src/lib/api.js'

test('저장 성공을 기다리는 도중 열린 대시보드는 성공한 뒤 새 목록을 조회한다', async (t) => {
  const { promise: putStarted, resolve: startPut } = Promise.withResolvers()
  const { promise: allowSave, resolve: completePut } = Promise.withResolvers()
  const row = { sessionId: '7', questionRef: 'ref-1' }
  let saved = false
  let refreshed
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    if (path === '/api/user/csrf') return Response.json({ data: { headerName: 'X-XSRF-TOKEN', token: 'test' } })
    if (path === '/api/project/1/bookmarks') return Response.json({ data: saved ? [row] : [] })
    assert.equal(path, '/api/sessions/7/bookmarks/ref-1')
    assert.equal(options.method, 'PUT')
    startPut()
    await allowSave
    saved = true
    return new Response(null, { status: 204 })
  })

  const saving = bookmarks.save('7', 'ref-1')
  await putStarted
  const stop = bookmarks.onChange(() => { refreshed = bookmarks.list('1') })
  t.after(stop)
  assert.deepEqual(await bookmarks.list('1'), [])
  assert.equal(refreshed, undefined)
  completePut()
  await saving
  assert.deepEqual(await refreshed, [row])
})

test('북마크 저장에 실패하거나 구독을 해제한 경우 목록 변경을 알리지 않는다', async (t) => {
  let changes = 0
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    if (path === '/api/user/csrf') return Response.json({ data: { headerName: 'X-XSRF-TOKEN', token: 'test' } })
    if (options.method === 'PUT') return Response.json({ message: '등록 거절' }, { status: 409 })
    return new Response(null, { status: 204 })
  })
  const stop = bookmarks.onChange(() => { changes++ })
  t.after(stop)
  await assert.rejects(bookmarks.save('7', 'ref-1'), { status: 409 })
  assert.equal(changes, 0)
  await bookmarks.remove('7', 'ref-1')
  assert.equal(changes, 1)
  stop()
  await bookmarks.remove('7', 'ref-1')
  assert.equal(changes, 1)
})
