import assert from 'node:assert/strict'
import test from 'node:test'
import { questionRatings } from '../src/lib/api.js'

test('live question ratings list, save and remove using the original question ref', async (t) => {
  const questionRef = ' 항목?#% '
  const body = { rating: 'DISLIKE' }
  const row = { questionRef, ...body }
  const requests = []
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url === '/api/user/csrf') {
      return Response.json({ data: { headerName: 'X-XSRF-TOKEN', token: 'test' } })
    }
    requests.push([options.method, url, options.body && JSON.parse(options.body)])
    if (options.method === 'DELETE') return new Response(null, { status: 204 })
    return Response.json({ data: options.method === 'GET' ? [row] : row })
  })

  assert.deepEqual(await questionRatings.list('7'), [row])
  assert.deepEqual(await questionRatings.save('7', questionRef, body.rating), row)
  await questionRatings.remove('7', questionRef)

  const collection = '/api/sessions/7/question-ratings'
  const item = collection + '/' + encodeURIComponent(questionRef)
  assert.deepEqual(requests, [
    ['GET', collection, undefined],
    ['PUT', item, body],
    ['DELETE', item, undefined],
  ])
})
