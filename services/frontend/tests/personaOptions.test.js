import test from 'node:test'
import assert from 'node:assert/strict'
import { createPersonaOptionsCache, groupAvatars } from '../src/lib/personaOptionsCache.js'

const options = { fields: [], positions: [], genders: [], affinities: [], avatars: [] }

test('concurrent views share a request and subsequent views reuse the result', async () => {
  let calls = 0
  const cache = createPersonaOptionsCache(async () => { calls++; return options })
  assert.equal(cache.load(), cache.load())
  await cache.load()
  await cache.load()
  assert.equal(calls, 1)
  assert.equal(cache.data.value, options)
})

test('logout discards pending responses even after a new login', async () => {
  const requests = []
  const cache = createPersonaOptionsCache(() => new Promise(resolve => requests.push(resolve)))
  const old = cache.load()
  await Promise.resolve()
  cache.invalidate()
  const current = cache.load()
  await Promise.resolve()
  requests[0]({ ...options, fields: ['old'] })
  await old
  assert.equal(cache.loading.value, true)
  assert.equal(cache.data.value, null)
  requests[1](options)
  await current
  assert.equal(cache.data.value, options)
  cache.invalidate()
  assert.equal(cache.data.value, null)
})

test('retry after a failed request or malformed response', async () => {
  let attempts = 0
  const cache = createPersonaOptionsCache(async () => {
    attempts++
    if (attempts === 1) throw new Error('offline')
    return attempts === 2 ? {} : options
  })
  await cache.load()
  assert.equal(cache.failed.value, true)
  await cache.load()
  assert.equal(cache.failed.value, true)
  await cache.load()
  assert.equal(cache.failed.value, false)
  assert.equal(cache.data.value, options)
})

test('avatar labels resolve through gender code and unknown codes remain neutral', () => {
  const groups = groupAvatars([{ avatarId: 'a', genderCode: 'G9', voicePackId: 'v' },
    { avatarId: 'b', genderCode: 'other' }], [{ id: '1', code: 'G9', name: '여' }])
  assert.equal(groups.get('G9')[0].genderName, '여')
  assert.equal(groups.get('G9')[0].voicePackId, 'v')
  assert.equal(groups.get('other')[0].genderName, '미지정')
})

test('refresh keeps showing cached options and swaps in newer ones quietly', async () => {
  let version = 0
  let fail = false
  const cache = createPersonaOptionsCache(async () => {
    if (fail) throw new Error('down')
    return { ...options, fields: [`v${++version}`] }
  })
  await cache.load()
  assert.deepEqual(cache.data.value.fields, ['v1'])
  const pending = cache.refresh()
  assert.deepEqual(cache.data.value.fields, ['v1']) // 새 값이 오기 전에는 이전 값 그대로
  await pending
  assert.deepEqual(cache.data.value.fields, ['v2'])
  fail = true
  await cache.refresh()
  assert.deepEqual(cache.data.value.fields, ['v2']) // 실패하면 가지고 있던 값 유지
  assert.equal(cache.failed.value, false)
})
