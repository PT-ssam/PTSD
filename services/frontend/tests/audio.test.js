import test from 'node:test'
import assert from 'node:assert/strict'
import { captureMic } from '../src/lib/audio.js'

test('다른 장치는 즉시 열고 늦게 도착한 이전 장치만 닫는다', { timeout: 1000 }, async t => {
  const requests = new Map()
  const calls = []
  const original = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { mediaDevices: {
    getUserMedia({ audio }) {
      const id = audio.deviceId.ideal
      calls.push(id)
      return new Promise(resolve => requests.set(id, resolve))
    },
  } } })
  t.after(() => original ? Object.defineProperty(globalThis, 'navigator', original) : delete globalThis.navigator)
  function stream() {
    const track = { stopped: false, stop() { this.stopped = true } }
    return { getTracks: () => [track], clone: stream }
  }
  const controller = new AbortController()
  const a = captureMic('A', controller.signal)
  controller.abort()
  await assert.rejects(a, { name: 'AbortError' })
  const b = captureMic('B')
  const anotherB = captureMic('B')
  assert.deepEqual(calls, ['A', 'B'])
  const sourceB = stream()
  requests.get('B')(sourceB)
  const cloneB = await b
  assert.equal(await anotherB, sourceB)
  cloneB.getTracks()[0].stop()
  const sourceA = stream()
  requests.get('A')(sourceA)
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(sourceA.getTracks()[0].stopped, true)
  assert.equal(sourceB.getTracks()[0].stopped, false)
})

test('같은 장치에서 한 호출만 취소하면 나머지 호출은 열린 트랙을 받는다', { timeout: 1000 }, async t => {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  let finish, calls = 0
  const getUserMedia = () => {
    calls++
    return new Promise(resolve => { finish = resolve })
  }
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { mediaDevices: { getUserMedia } } })
  t.after(() => original ? Object.defineProperty(globalThis, 'navigator', original) : delete globalThis.navigator)
  for (const cancelledFirst of [true, false]) {
    const controller = new AbortController()
    const first = captureMic('mic', cancelledFirst ? controller.signal : undefined)
    const second = captureMic('mic', cancelledFirst ? undefined : controller.signal)
    controller.abort()
    await assert.rejects(cancelledFirst ? first : second, { name: 'AbortError' })
    const track = { stop: t.mock.fn() }
    const source = { getTracks: () => [track] }
    finish(source)
    assert.equal(await (cancelledFirst ? second : first), source)
    assert.equal(track.stop.mock.callCount(), 0)
  }
  assert.equal(calls, 2)
})
