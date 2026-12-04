// 백엔드 연결 모드의 회차 진행: 티켓 → WebSocket → 질문 음성 재생 · 마이크 PCM 송신 · 글 답변
//   상태 변화 규칙은 liveProtocol.js(순수 함수), 오디오 변환은 pcm.js
import { reactive } from 'vue'
import { sessions as sessionApi, sessionSocketUrl } from './api.js'
import { applyClose, applyEvent, envelope, initialState } from './liveProtocol.js'
import { AUDIO_OUT, createFramer, createResampler, floatToPcm16, pcm16ToFloat } from './pcm.js'
import { captureMic, device, takeInput } from './audio.js'

// 질문 음성(pcm_s16le 24 kHz) 재생: 청크가 오는 대로 이어서 예약하고, 끝나면 onDone
class PcmPlayer {
  constructor() { this.ctx = null; this.cur = null }
  ensure() {
    if (!this.ctx) this.ctx = new (window.AudioContext || window.webkitAudioContext)()
    if (this.ctx.setSinkId && device.spkId && device.spkId !== 'default' && this.ctx.sinkId !== device.spkId) {
      this.ctx.setSinkId(device.spkId).catch(() => {})
    }
    if (this.ctx.state === 'suspended') this.ctx.resume().catch(() => {})
    return this.ctx
  }
  begin(u) {
    this.stop()
    const ctx = this.ensure()
    this.cur = { ...u, at: ctx.currentTime + 0.05, carry: null, sources: new Set(), bytes: 0 }
  }
  push(bytes) {
    const u = this.cur
    if (!u) return
    const ctx = this.ensure()
    const { samples, carry } = pcm16ToFloat(bytes, u.carry)
    u.carry = carry
    u.bytes += bytes.byteLength ?? bytes.length
    if (!samples.length) return
    const buf = ctx.createBuffer(1, samples.length, u.sampleRateHz || AUDIO_OUT.sampleRateHz)
    buf.copyToChannel(samples, 0)
    const src = ctx.createBufferSource()
    src.buffer = buf
    src.connect(ctx.destination)
    const at = Math.max(u.at, ctx.currentTime + 0.01)
    src.start(at)
    u.at = at + buf.duration
    u.sources.add(src)
    src.onended = () => u.sources.delete(src)
  }
  // 남은 소리가 끝나기 earlyMs(기본 300ms) 전에 onDone 을 먼저 호출해 마이크 · 초록 표시를 미리 연다.
  // (마지막 0.3초 오디오는 끊지 않고 끝까지 재생하며, stop() 시 두 타이머 모두 정리)
  end(onDone, earlyMs = 300) {
    const u = this.cur
    if (!u) return onDone()
    const wait = Math.max(0, (u.at - (this.ctx?.currentTime ?? 0)) * 1000)
    const fire = () => { if (!u.done && this.cur === u) { u.done = true; onDone() } }
    if (wait <= earlyMs) fire()
    else u.earlyTimer = setTimeout(fire, wait - earlyMs)
    u.timer = setTimeout(() => { if (this.cur === u) { this.cur = null; fire() } }, wait + 30)
  }
  stop() {
    const u = this.cur
    this.cur = null
    if (!u) return
    clearTimeout(u.earlyTimer)
    clearTimeout(u.timer)
    for (const s of u.sources) { try { s.stop() } catch { /* 이미 끝남 */ } }
  }
  close() { this.stop(); this.ctx?.close().catch(() => {}); this.ctx = null }
}

// 마이크 → 16 kHz pcm_s16le 640 B 프레임. sending 일 때만 onFrame 으로 넘김
class MicStreamer {
  constructor(onFrame) { this.onFrame = onFrame; this.sending = false; this.rms = 0 }
  async open(input, signal, id = device.micId) {
    this.stream = input?.stream ?? await captureMic(id, signal)
    this.ctx = input?.ctx ?? new (window.AudioContext || window.webkitAudioContext)()
    const src = this.ctx.createMediaStreamSource(this.stream)
    this.resample = createResampler(this.ctx.sampleRate)
    this.framer = createFramer()
    // ScriptProcessor: 별도 worklet 파일 없이 한 파일 빌드(build:single)에서도 동작
    this.node = this.ctx.createScriptProcessor(2048, 1, 1)
    this.node.onaudioprocess = (e) => {
      const input = e.inputBuffer.getChannelData(0)
      let s = 0
      for (let i = 0; i < input.length; i++) s += input[i] * input[i]
      this.rms = Math.sqrt(s / input.length)
      if (!this.sending) return
      for (const frame of this.framer.push(floatToPcm16(this.resample(input)))) this.onFrame(frame)
    }
    const mute = this.ctx.createGain()
    mute.gain.value = 0
    src.connect(this.node).connect(mute).connect(this.ctx.destination)
    return this
  }
  setSending(on) {
    if (on && this.ctx?.state === 'suspended') this.ctx.resume().catch(() => {}) // Safari: 멈춰 있으면 소리가 안 넘어감
    if (on === this.sending) return
    this.sending = on
    this.framer?.reset()
  }
  level() { return Math.min(1, this.rms * 6) }
  close() {
    this.sending = false
    this.stream?.getTracks().forEach((t) => t.stop())
    this.ctx?.close().catch(() => {})
    this.ctx = null
  }
}

// 회차 하나. state 는 화면이 그대로 읽는 반응형 객체
export function createLiveSession(sessionId, { WebSocketImpl = globalThis.WebSocket } = {}) {
  const state = reactive(initialState())
  const routeSessionId = String(sessionId)
  state.sessionId = routeSessionId
  let ws = null
  let seq = 0
  let mic = null
  const micLifetime = new AbortController()
  const player = new PcmPlayer()
  let cancelPending = null

  function settleCancel(ok) {
    if (!cancelPending) return
    clearTimeout(cancelPending.timer)
    if (ok) cancelPending.resolve()
    else cancelPending.reject(new Error('회차 취소를 확인하지 못했습니다. 다시 시도해 주세요.'))
    cancelPending = null
  }

  function send(type, data) {
    if (ws?.readyState !== 1 || (cancelPending && type !== 'session.cancel')) return false
    ws.send(envelope(type, data, ++seq))
    return true
  }
  function sendBinary(frame) { if (!cancelPending && ws?.readyState === 1) ws.send(frame) }

  function run(effects) {
    for (const fx of effects) {
      if ('listen' in fx) mic?.setSending(fx.listen && state.phase === 'listening')
      if (fx.stopAudio) player.stop()
      if (fx.playBegin) player.begin(fx.playBegin)
      if (fx.playEnd) {
        const turnId = state.utterance?.turnId ?? state.question?.turnId

        player.end(() => {
          if (state.phase !== 'asking') return
          if (state.question?.turnId !== turnId) return
          state.phase = 'listening'
          mic?.setSending(true)
        })
      }
    }
    if (state.phase === 'ended') releaseAudio()
  }

  function releaseAudio() {
    micLifetime.abort()
    player.close()
    mic?.close()
    mic = null
  }

  function onMessage(ev) {
    if (typeof ev.data !== 'string') {
      player.push(new Uint8Array(ev.data))
      // AI는 question.ask 바로 뒤에 PCM을 보내며 별도 종료 프레임은 보내지 않는다.
      const current = player.cur
      if (current && !current.timer && current.bytes >= current.durationMs * AUDIO_OUT.sampleRateHz * 2 / 1000) {
        run([{ playEnd: current }])
      }
      return
    }
    let msg
    try { msg = JSON.parse(ev.data) } catch { return }
    if (!msg || typeof msg.type !== 'string') return
    const reportedId = msg.data?.sessionId
    if (msg.type === 'session.cancelled') {
      if (String(reportedId) === routeSessionId) settleCancel(true)
      return
    }
    if (['session.ready', 'session.resumed'].includes(msg.type) &&
        reportedId != null && String(reportedId) !== routeSessionId) return
    run(applyEvent(state, msg.type, msg.data || {}))
  }

  // 새 티켓을 받아 접속. 일시정지 뒤 다시 접속하면 BE 가 AI 에 session.resume(체크포인트)을 보냄
  async function connect() {
    if (micLifetime.signal.aborted) return
    state.error = null
    state.phase = state.question ? 'resuming' : 'connecting'
    let ticket
    try {
      ticket = (await sessionApi.ticket(routeSessionId)).ticket
    } catch (e) {
      if (micLifetime.signal.aborted) return
      state.phase = 'closed'
      state.error = { code: e.status === 0 || e.status >= 500 ? 'TICKET_RETRY' : 'TICKET', message: e.message, fatal: true }
      return
    }
    if (micLifetime.signal.aborted) return
    await new Promise((resolve) => {
      const sock = new WebSocketImpl(sessionSocketUrl(routeSessionId, ticket))
      sock.binaryType = 'arraybuffer'
      ws = sock
      sock.onmessage = event => { if (ws === sock) onMessage(event) }
      sock.onopen = () => resolve()
      sock.onerror = () => resolve()
      sock.onclose = (e) => {
        if (ws !== sock) { resolve(); return }
        ws = null
        settleCancel(false)
        player.stop()
        mic?.setSending(false)
        applyClose(state, e.code, e.reason)
        resolve()
      }
    })
  }

  async function openMic({ timeoutMs = 5000 } = {}) {
    const candidate = new MicStreamer(sendBinary)
    const input = takeInput(sessionId)
    const attempt = new AbortController()
    const onLifetimeAbort = () => attempt.abort(micLifetime.signal.reason)
    if (micLifetime.signal.aborted) attempt.abort(micLifetime.signal.reason)
    else micLifetime.signal.addEventListener('abort', onLifetimeAbort, { once: true })
    const timer = input ? 0 : setTimeout(() => attempt.abort(new DOMException('Mic open timeout', 'TimeoutError')), timeoutMs)
    try {
      mic = await candidate.open(input, attempt.signal)
      if (micLifetime.signal.aborted) throw micLifetime.signal.reason
    } catch {
      mic = null
      candidate.close()
    } finally {
      clearTimeout(timer)
      micLifetime.signal.removeEventListener('abort', onLifetimeAbort)
    }
    return mic
  }

  return {
    state,
    connect,
    openMic,
    level: () => (mic ? mic.level() : 0),
    // 글로 답하기(개발 · 마이크 없는 환경, AI 텍스트 모드의 answer.text)
    answerText(text) {
      const q = state.question
      if (!q || !text.trim()) return false
      mic?.setSending(false)
      state.phase = 'thinking'
      return send('answer.text', { turnId: q.turnId, transcript: text.trim(), reason: 'MANUAL' })
    },
    // '답변 완료' 버튼: 음성 답변을 지금 끝냄 → AI 가 turn.end reason=MANUAL
    finishAnswer() {
      const q = state.question
      if (!q) return false
      return send('answer.finish', { turnId: q.turnId })
    },
    cancel() {
      if (!['ready', 'asking', 'listening', 'thinking'].includes(state.phase) || ws?.readyState !== 1) return null
      return new Promise((resolve, reject) => {
        if (cancelPending) return reject(new Error('회차 취소를 확인하고 있습니다.'))
        cancelPending = { resolve, reject, timer: setTimeout(() => settleCancel(false), 10000) }
        if (!send('session.cancel', {})) return settleCancel(false)
        player.stop()
      })
    },
    pause() { player.stop(); mic?.setSending(false); return send('session.pause', {}) },
    end() { player.stop(); mic?.setSending(false); return send('session.end', { reason: 'USER' }) },
    close() {
      settleCancel(false)
      releaseAudio()
      if (ws) { const s = ws; ws = null; try { s.close(1000) } catch { /* 이미 닫힘 */ } }
    },
  }
}
