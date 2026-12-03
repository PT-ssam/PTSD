import test from 'node:test'
import assert from 'node:assert/strict'
import { setImmediate as tick } from 'node:timers/promises'
import { destination, eventParser, inbox, markRead, refreshInbox, startInbox } from '../src/lib/notifications.js'
import { auth, clearAuth } from '../src/lib/api.js'

const n = { notificationId: '90071992547409931', projectId: '42', sessionId: '90071992547409932',
  projectTitle: '발표', sessionMode: 'REAL', sessionSeq: 3, type: 'SESSION_REPORT_READY', readAt: null }
const frame = 'event: notification\r\nid: ' + n.notificationId + '\r\ndata: ' + JSON.stringify(n) + '\r\n\r\n'

test('fragmented UTF-8 frames ignore ready and ping comments and preserve decimal IDs', () => {
  const items = []
  const feed = eventParser(item => items.push(item))
  for (const byte of new TextEncoder().encode(': ready\r\n\r\n: ping\r\n\r\n' + frame)) feed(Uint8Array.of(byte))
  assert.deepEqual(items, [n])
  assert.deepEqual(destination(n), { name: 'server-report', params: { sessionId: n.sessionId }, query: { projectId: n.projectId } })
})

test('stream refreshes the bearer, merges duplicate events, pages and reconciles reads across tabs', async t => {
  const calls = [], notices = []
  let stream, peer, count = 2
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    calls.push([path, options])
    const json = data => Response.json({ data })
    if (path.endsWith('/csrf')) return json({ headerName: 'X-CSRF', token: 'csrf' })
    if (path.endsWith('/login')) return json({ accessToken: 'old' })
    if (path.endsWith('/refresh')) return json({ accessToken: 'new' })
    if (path.endsWith('/stream')) {
      if (options.headers.Authorization === 'Bearer old') return new Response(null, { status: 401 })
      assert.equal(options.headers.Authorization, 'Bearer new')
      return new Response(new ReadableStream({ start(c) { stream = c } }), { headers: { 'Content-Type': 'text/event-stream' } })
    }
    if (path.includes('?')) {
      const second = path.endsWith('cursor=next')
      return json({ items: count ? [{ ...n, notificationId: second ? '2' : '1' }] : [], unreadCount: count, nextCursor: second || !count ? null : 'next' })
    }
    if (options.method === 'PATCH') assert.equal(path, '/api/notifications/' + n.notificationId + '/read')
    else assert.equal(path, '/api/notifications/read-all')
    return new Response(null, { status: 204 })
  })
  await auth.login('user', 'pw')
  peer = new BroadcastChannel('ptsd-notifications-user')
  const stop = startInbox('user', msg => notices.push(msg), () => {})
  t.after(() => { stop(); peer.close(); clearAuth() })
  await tick()
  assert.equal(inbox.connected, true)
  assert.equal(inbox.unreadCount, 2)
  await refreshInbox(true)
  assert.deepEqual(inbox.items.map(x => x.notificationId), ['1', '2'])
  stream.enqueue(new TextEncoder().encode(frame + frame))
  await tick()
  assert.equal(inbox.unreadCount, 3)
  assert.equal(notices.length, 1)
  const broadcast = new Promise(resolve => { peer.onmessage = resolve })
  await markRead(n.notificationId)
  await broadcast
  assert.equal(inbox.unreadCount, 2)
  count = 1
  peer.postMessage('refresh')
  await new Promise(resolve => setTimeout(resolve, 20))
  assert.equal(inbox.unreadCount, 1)
  count = 0
  await markRead()
  assert.deepEqual(inbox.items, [])
  assert.equal(calls.filter(([url]) => url.endsWith('/refresh')).length, 1)
})

test('returning to a visible tab reloads unread state once and releases the listener on cleanup', async t => {
  const doc = new EventTarget()
  globalThis.document = doc
  t.after(() => { delete globalThis.document })
  const removed = t.mock.method(doc, 'removeEventListener')
  let requests = 0
  let items = []
  t.mock.method(globalThis, 'fetch', async path => {
    if (path.endsWith('/stream')) return new Response(null, { status: 503 })
    assert.equal(path, '/api/notifications?unread=true&cursor=')
    requests++
    return Response.json({ data: { items, unreadCount: items.length, nextCursor: null } })
  })
  const stop = startInbox('visibility-test', () => {}, () => {})
  try {
    await tick()
    assert.equal(requests, 1)
    items = [n]
    doc.visibilityState = 'hidden'
    doc.dispatchEvent(new Event('visibilitychange'))
    assert.equal(requests, 1)
    doc.visibilityState = 'visible'
    doc.dispatchEvent(new Event('visibilitychange'))
    await tick()
    assert.equal(requests, 2)
    assert.deepEqual(inbox.items, items)
    assert.equal(inbox.unreadCount, 1)
  } finally {
    stop()
  }
  assert.equal(removed.mock.calls[0].arguments[0], 'visibilitychange')
  doc.dispatchEvent(new Event('visibilitychange'))
  assert.equal(requests, 2)
})
