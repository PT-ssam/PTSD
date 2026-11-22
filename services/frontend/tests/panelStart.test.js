import assert from 'node:assert/strict'
import test from 'node:test'
import { createPersonaOptionsCache, validPanel } from '../src/lib/personaOptionsCache.js'

const options = {
  fields: [{ name: '재무' }], positions: [{ name: '실장' }],
  affinities: [{ code: 'NEUTRAL', name: '보통' }], genders: [{ code: 'FEMALE' }],
  avatars: [{ avatarId: 'f1', genderCode: 'FEMALE' }],
}
const seat = { key: '재무', rank: '실장', affinityCode: 'NEUTRAL', avatarId: 'f1' }

test('조회 전·빈 구성·인원 초과는 시작할 수 없고 현재 선택지에 맞는 구성은 시작할 수 있다', () => {
  assert.equal(validPanel([seat], null), false)
  assert.equal(validPanel([], options), false)
  assert.equal(validPanel(Array(10).fill(seat), options), true)
  assert.equal(validPanel(Array(11).fill(seat), options), false)
  assert.equal(validPanel([seat], options), true)
})

test('전체 구성 중 하나라도 비활성 분야·직책·우호도·성별·아바타를 쓰면 시작할 수 없다', () => {
  for (const group of Object.keys(options)) {
    assert.equal(validPanel([seat], { ...options, [group]: [] }), false, group)
  }
  assert.equal(validPanel([seat, { ...seat, rank: '이전 직책' }], options), false)
})

test('조회 실패 후 재시도해 성공한 시점부터 시작할 수 있고 로그아웃하면 다시 차단한다', async () => {
  let attempts = 0
  const cache = createPersonaOptionsCache(async () => {
    if (++attempts === 1) throw new Error('offline')
    return options
  })
  const first = cache.load()
  assert.equal(validPanel([seat], cache.data.value), false)
  await first
  assert.equal(validPanel([seat], cache.data.value), false)
  await cache.load()
  assert.equal(validPanel([seat], cache.data.value), true)
  cache.invalidate()
  assert.equal(validPanel([seat], cache.data.value), false)
})
