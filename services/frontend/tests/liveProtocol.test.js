import assert from 'node:assert/strict'
import test from 'node:test'
import { AUDIO_IN, createFramer, createResampler, floatToPcm16, pcm16ToFloat } from '../src/lib/pcm.js'
import { applyClose, applyEvent, counts, envelope, initialState } from '../src/lib/liveProtocol.js'

test('마이크 소리는 16 kHz pcm_s16le 640 B 프레임으로 잘린다', () => {
  const resample = createResampler(48000)
  const framer = createFramer()
  let frames = []
  // 48 kHz 2048 표본 × 15 → 16 kHz 10240 표본 = 20480 B
  for (let i = 0; i < 15; i++) frames = frames.concat(framer.push(floatToPcm16(resample(new Float32Array(2048).fill(0.5)))))
  assert.equal(AUDIO_IN.frameBytes, 640)
  assert.ok(frames.every((f) => f.length === 640))
  assert.equal(frames.length * 640 + framer.pending, (15 * 2048 / 3) * 2)
  const view = new DataView(frames[3].buffer)
  assert.equal(view.getInt16(0, true), Math.round(0.5 * 0x7fff))
})

test('표본율 변환은 덩어리를 나눠 넣어도 한 번에 넣은 것과 같다', () => {
  const input = Float32Array.from({ length: 4410 }, (_, i) => Math.sin(i / 7))
  const whole = createResampler(44100)(input)
  const split = createResampler(44100)
  const parts = [...split(input.subarray(0, 1000)), ...split(input.subarray(1000, 3333)), ...split(input.subarray(3333))]
  assert.equal(parts.length, whole.length)
  parts.forEach((v, i) => assert.ok(Math.abs(v - whole[i]) < 1e-6))
  assert.ok(Math.abs(whole.length - 1600) <= 1)
})

test('pcm_s16le 24 kHz 청크는 홀수 바이트로 끊겨도 이어서 읽는다', () => {
  const bytes = floatToPcm16(Float32Array.from([0.25, -0.5, 1, -1]))
  const a = pcm16ToFloat(bytes.slice(0, 3))
  assert.equal(a.samples.length, 1)
  assert.equal(a.carry.length, 1)
  const b = pcm16ToFloat(bytes.slice(3), a.carry)
  assert.deepEqual([...a.samples, ...b.samples].map((v) => Math.round(v * 100) / 100), [0.25, -0.5, 1, -1])
  assert.equal(b.carry, null)
})

test('음성이 없는 질문(audio=null)은 글자로 보여 주고 바로 답변을 받는다', () => {
  const st = initialState()
  const fx1 = applyEvent(st, 'session.ready', { sessionId: '7', mode: 'PRACTICE', personas: [{ personaId: 3 }], totalMainQuestions: 5 })
  assert.equal(st.phase, 'ready')
  assert.equal(st.totalMain, 5)
  assert.deepEqual(fx1, [])
  const fx = applyEvent(st, 'question.ask', { turnId: 't1', personaId: 3, kind: 'MAIN', questionNo: 1, text: '위험은?', audio: null })
  assert.equal(st.phase, 'listening')
  assert.equal(st.question.text, '위험은?')
  assert.equal(st.question.personaId, '3')
  assert.deepEqual(fx[0], { stopAudio: true })
  assert.deepEqual(fx[1], { listen: true })
})

test('음성 질문 자체로 24 kHz 재생을 시작하고 턴 종료 시 마이크를 멈춘다', () => {
  const st = initialState()
  const effects = applyEvent(st, 'question.ask', { turnId: 't2', kind: 'FOLLOWUP', text: '근거는?', audio: { utteranceId: 'u1', durationMs: 900 } })
  assert.deepEqual(effects, [{ listen: false }, { playBegin: { turnId: 't2', utteranceId: 'u1', durationMs: 900, sampleRateHz: 24000 } }])
  assert.equal(st.phase, 'asking')
  const begin = applyEvent(st, 'tts.start', { utteranceId: 'u1', encoding: 'pcm_s16le', sampleRateHz: 24000 })
  assert.equal(begin[0].playBegin.sampleRateHz, 24000)
  assert.deepEqual(applyEvent(st, 'tts.end', { utteranceId: 'u1', bytes: 100 })[0], { playEnd: { utteranceId: 'u1' } })
  applyEvent(st, 'turn.end', { turnId: 't2', reason: 'VAD' })
  assert.equal(st.phase, 'thinking')
  assert.deepEqual(counts(st), { q: 0, tail: 1, intr: 0, total: 1 })
  applyEvent(st, 'session.resumed', {})
  applyEvent(st, 'question.ask', { turnId: 't2', kind: 'FOLLOWUP', text: '근거는?', audio: null })
  assert.equal(counts(st).total, 1)
})

test('종료 · 일시정지 · 치명 오류 · 끊김을 구분한다', () => {
  const st = initialState()
  applyEvent(st, 'error', { code: 'INVALID_EVENT', message: '알 수 없는 메시지: ping', fatal: false })
  assert.equal(st.error, null)
  applyEvent(st, 'session.paused', { sessionId: '1' })
  assert.equal(st.phase, 'paused')
  applyClose(st, 1000, '')
  assert.equal(st.phase, 'paused')
  applyEvent(st, 'session.ended', { reason: 'QUESTIONS_EXHAUSTED', completedTurns: 3 })
  assert.equal(st.phase, 'ended')
  const st2 = initialState()
  applyEvent(st2, 'error', { code: 'CONTEXT_LOAD_FAILED', message: '질문 없음', fatal: true })
  assert.equal(st2.phase, 'error')
  const st3 = initialState()
  applyClose(st3, 1008, 'SESSION_IN_USE')
  assert.equal(st3.phase, 'closed')
  assert.equal(st3.error.message, '현재 회차에 접속할 수 없습니다.')
  assert.equal(JSON.parse(envelope('answer.text', { turnId: 't1' }, 4)).seq, 4)
})
