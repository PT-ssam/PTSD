import assert from 'node:assert/strict'
import test from 'node:test'

const options = {
  fields: [{ id: '1', code: 'FIN', name: '재무' }, { id: '2', code: 'TECH', name: '기술' }],
  positions: [{ id: '10', code: 'PRACTITIONER', name: '실무진' }, { id: '11', code: 'LEAD', name: '팀장' }],
  genders: [{ id: '20', code: 'MALE', name: '남' }, { id: '21', code: 'FEMALE', name: '여' }],
  affinities: [{ id: '30', code: 'NEUTRAL', name: '중립' }, { id: '31', code: 'CHALLENGING', name: '공격' }],
  avatars: [{ avatarId: 'f1', genderCode: 'FEMALE' }, { avatarId: 'm1', genderCode: 'MALE' }],
}
const member = (id, field, extra = {}) => ({
  personaId: String(id), name: `${field.name} 심사위원`, displayOrder: 0, position: options.positions[0], field,
  specialty: null, gender: options.genders[0], affinity: options.affinities[0], avatarId: null, ...extra,
})


test('화면을 나간 뒤 도착한 티켓은 웹소켓을 열지 않는다', async t => {
  const { createLiveSession } = await import('../src/lib/liveSession.js')
  const { sessions } = await import('../src/lib/api.js')
  const ticket = Promise.withResolvers()
  t.mock.method(sessions, 'ticket', () => ticket.promise)
  const session = createLiveSession('10', { WebSocketImpl: class {
    constructor() { assert.fail('종료한 회차에 새 소켓을 열었다') }
  } })
  const connecting = session.connect()
  session.close()
  ticket.resolve({ ticket: 'test' })
  await connecting
})

test('점검 마이크는 일시정지 중 유지하고 서버 종료 확정 시 한 번 해제한다', async t => {
  const { createLiveSession } = await import('../src/lib/liveSession.js')
  const { handOffInput } = await import('../src/lib/audio.js')
  const { sessions } = await import('../src/lib/api.js')
  t.mock.method(sessions, 'ticket', async () => ({ ticket: 'test' }))
  const previous = globalThis.window
  globalThis.window = { location: { origin: 'http://localhost' } }
  t.after(() => { if (previous === undefined) delete globalThis.window; else globalThis.window = previous })
  let socket, stopped = 0
  const node = { connect() { return this }, gain: {} }
  handOffInput('10', {
    stream: { getTracks: () => [{ stop() { stopped++ } }] },
    ctx: { sampleRate: 48000, createMediaStreamSource: () => node, createScriptProcessor: () => node,
      createGain: () => node, close: async () => {} },
  })
  const session = createLiveSession('10', { WebSocketImpl: class {
    constructor() { socket = this; queueMicrotask(() => this.onopen()) }
    close() {}
  } })
  assert.ok(await session.openMic())
  await session.connect()
  const receive = type => socket.onmessage({ data: JSON.stringify({ type, data: {} }) })
  receive('session.paused')
  assert.equal(stopped, 0)
  receive('session.ended')
  assert.equal(stopped, 1)
  session.close()
  assert.equal(stopped, 1)
})

test('마이크 장치가 응답하지 않으면 제한 시간 뒤 null을 반환해 글 답변으로 진행한다', { timeout: 1000 }, async t => {
  const { createLiveSession } = await import('../src/lib/liveSession.js')
  const original = Object.getOwnPropertyDescriptor(globalThis, 'navigator')
  let resolveStream
  Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { mediaDevices: {
    getUserMedia: () => new Promise(resolve => { resolveStream = resolve }),
  } } })
  t.after(() => original ? Object.defineProperty(globalThis, 'navigator', original) : delete globalThis.navigator)
  const session = createLiveSession('99')
  const opened = await session.openMic({ timeoutMs: 30 })
  assert.equal(opened, null)
  const track = { stop: t.mock.fn() }
  resolveStream({ getTracks: () => [track] })
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(track.stop.mock.callCount(), 1)
  session.close()
})

test('선택한 스피커가 있으면 질문 음성 재생 컨텍스트에 출력 장치를 적용한다', async t => {
  const { createLiveSession } = await import('../src/lib/liveSession.js')
  const { device } = await import('../src/lib/audio.js')
  const { sessions } = await import('../src/lib/api.js')
  t.mock.method(sessions, 'ticket', async () => ({ ticket: 'test' }))
  const prevWin = globalThis.window
  const prevSpk = device.spkId
  const sinkCalls = []
  class FakeAudioContext {
    constructor() { this.state = 'running'; this.currentTime = 0; this.sinkId = '' }
    async setSinkId(id) { sinkCalls.push(id); this.sinkId = id }
    async resume() {}
    async close() {}
  }
  globalThis.window = { location: { origin: 'http://localhost' }, AudioContext: FakeAudioContext }
  device.spkId = 'spk-custom-1'
  t.after(() => {
    device.spkId = prevSpk
    if (prevWin === undefined) delete globalThis.window
    else globalThis.window = prevWin
  })
  let socket
  const session = createLiveSession('11', { WebSocketImpl: class {
    constructor() { socket = this; queueMicrotask(() => this.onopen()) }
    close() {}
  } })
  await session.connect()
  socket.onmessage({ data: JSON.stringify({ type: 'question.ask', data: { turnId: 't1', text: '질문', audio: { durationMs: 100 } } }) })
  assert.deepEqual(sinkCalls, ['spk-custom-1'])
  session.close()
})

test('비정상 단절 후 새 티켓으로 같은 회차에 접속하고 이전 소켓 이벤트를 무시한다', async t => {
  const { createLiveSession } = await import('../src/lib/liveSession.js')
  const { sessions } = await import('../src/lib/api.js')
  const previous = globalThis.window
  globalThis.window = { location: { origin: 'http://localhost' } }
  t.after(() => { if (previous === undefined) delete globalThis.window; else globalThis.window = previous })
  const tickets = []
  t.mock.method(sessions, 'ticket', async id => {
    tickets.push(id)
    return { ticket: String(tickets.length) }
  })
  const sockets = []
  const session = createLiveSession('42', { WebSocketImpl: class {
    constructor() { sockets.push(this); queueMicrotask(() => this.onopen()) }
    close() {}
  } })
  await session.connect()
  sockets[0].onmessage({ data: JSON.stringify({ type: 'question.ask', data: { turnId: 'q1' } }) })
  sockets[0].onclose({ code: 1006, reason: '' })
  assert.equal(session.state.phase, 'closed')
  await session.connect()
  sockets[1].onmessage({ data: JSON.stringify({ type: 'session.resumed', data: { sessionId: '42' } }) })
  sockets[0].onmessage({ data: JSON.stringify({ type: 'session.ended', data: {} }) })
  sockets[0].onclose({ code: 1006, reason: '' })
  assert.deepEqual(tickets, ['42', '42'])
  assert.equal(session.state.phase, 'thinking')
  assert.equal(session.state.question.turnId, 'q1')
  session.close()
})

test('첫 AI 연결 실패 후 같은 ID에 새 티켓을 받고 소유 WS의 취소 확인을 기다린다', async t => {
  const { sessions } = await import('../src/lib/api.js')
  const { createLiveSession } = await import('../src/lib/liveSession.js')
  const { canRetryBeforeQuestion } = await import('../src/lib/liveProtocol.js')
  const tickets = []
  t.mock.method(sessions, 'ticket', async id => {
    tickets.push(id)
    if (tickets.length === 2) throw Object.assign(new Error('티켓 서버가 잠시 응답하지 않습니다.'), { status: 503 })
    return { ticket: String(tickets.length) }
  })
  const previous = globalThis.window
  globalThis.window = { location: { origin: 'http://localhost' } }
  t.after(() => { if (previous === undefined) delete globalThis.window; else globalThis.window = previous })
  const sockets = []
  const live = createLiveSession('73', { WebSocketImpl: class {
    readyState = 1
    constructor() { sockets.push(this); queueMicrotask(() => this.onopen()) }
    send(text) { this.sent = JSON.parse(text) }
    close() {}
  } })
  await live.connect()
  sockets[0].onclose({ code: 1011, reason: 'AI_CONNECT_RETRY' })
  assert.equal(live.state.question, null)
  assert.equal(live.state.error.code, 'AI_CONNECT_RETRY')
  assert.equal(canRetryBeforeQuestion(live.state), true)
  await live.connect()
  assert.equal(live.state.error.code, 'TICKET_RETRY')
  assert.equal(canRetryBeforeQuestion(live.state), true)
  await live.connect()
  assert.deepEqual(tickets, ['73', '73', '73'])
  const sock = sockets[1]
  const receive = (type, data) => sock.onmessage({ data: JSON.stringify({ type, data }) })
  receive('session.ready', { sessionId: '74' })
  assert.equal(live.state.sessionId, '73')
  assert.equal(live.state.phase, 'connecting')
  receive('session.ready', { sessionId: '73' })
  const pending = live.cancel()
  assert.equal(sock.sent.type, 'session.cancel')
  assert.equal(live.end(), false)
  let acknowledged = false
  pending.then(() => { acknowledged = true })
  receive('session.cancelled', { sessionId: '74' })
  await Promise.resolve()
  assert.equal(acknowledged, false)
  receive('session.cancelled', { sessionId: '73' })
  await pending
  live.close()
})
