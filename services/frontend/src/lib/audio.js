// 마이크 · 스피커 도우미
export const device = { micId: '', spkId: '' }

// 브라우저 장치 요청은 취소할 수 없으므로 대기자만 즉시 분리한다.
const pendingInputs = new Map()
export async function captureMic(id = device.micId, signal) {
  if (signal?.aborted) throw signal.reason ?? new DOMException('Aborted', 'AbortError') // throwIfAborted 는 옛 Safari(15.3 이하)에 없음
  const key = id || 'default'
  let waiters = pendingInputs.get(key)
  if (!waiters) {
    waiters = new Set()
    pendingInputs.set(key, waiters)
    requestInput(key).then(stream => {
      if (pendingInputs.get(key) === waiters) pendingInputs.delete(key)
      const consumers = [...waiters]
      if (!consumers.length) stream.getTracks().forEach(track => track.stop())
      consumers.forEach((consumer, index) => {
        try {
          consumer.resolve(index === consumers.length - 1 ? stream : stream.clone())
        } catch (error) {
          consumer.reject(error)
        }
      })
    }, error => {
      if (pendingInputs.get(key) === waiters) pendingInputs.delete(key)
      for (const consumer of waiters) consumer.reject(error)
    })
  }
  return new Promise((resolve, reject) => {
    const consumer = {
      resolve(stream) { cleanup(); resolve(stream) },
      reject(error) { cleanup(); reject(error) },
    }
    function cleanup() {
      waiters.delete(consumer)
      signal?.removeEventListener('abort', cancel)
    }
    function cancel() {
      consumer.reject(signal.reason)
      if (!waiters.size && pendingInputs.get(key) === waiters) pendingInputs.delete(key)
    }
    waiters.add(consumer)
    signal?.addEventListener('abort', cancel, { once: true })
  })
}

const checkedInputs = new Map()
export function handOffInput(sessionId, input) {
  checkedInputs.set(String(sessionId), input)
}
export function takeInput(sessionId) {
  const key = String(sessionId)
  const input = checkedInputs.get(key)
  checkedInputs.delete(key)
  return input
}

async function requestInput(id) {
  // 장치 열기는 브라우저 기본 입력 설정을 사용하고, 회차 전송 시 PCM을 변환한다.
  const audio = id && id !== 'default' ? { deviceId: { ideal: id } } : true
  return navigator.mediaDevices.getUserMedia({ audio })
}

export async function openMic(id = device.micId, onStream = () => {}, signal) {
  const stream = await captureMic(id, signal)
  onStream()
  let ctx, speaker
  const Context = window.AudioContext || window.webkitAudioContext
  try {
    ctx = new Context()
    const src = ctx.createMediaStreamSource(stream)
    const an = ctx.createAnalyser()
    an.fftSize = 512
    src.connect(an)
    const buf = new Uint8Array(an.fftSize)
    return {
      stream, ctx,
      disconnectMeter() { src.disconnect(); an.disconnect() },
      resume: () => {
        // Safari: 클릭 없이 만든 소리 처리는 멈춰 있음 → 다음 클릭 · 키 입력 때 한 번 더 깨움
        const wake = () => {
          window.removeEventListener('pointerdown', wake, true)
          window.removeEventListener('keydown', wake, true)
          if (ctx.state === 'suspended') ctx.resume().catch(() => {})
        }
        window.addEventListener('pointerdown', wake, true)
        window.addEventListener('keydown', wake, true)
        return ctx.resume()
      },
      async testSpeaker(id) {
        speaker = new Context()
        const output = speaker
        try {
          if (output.setSinkId && id && id !== 'default') await output.setSinkId(id)
          await output.resume()
          await playTest(output)
        } finally {
          if (speaker === output) speaker = null
          if (output.state !== 'closed') await output.close().catch(() => {})
        }
      },
      level() {
        an.getByteTimeDomainData(buf)
        let s = 0
        for (const v of buf) s += ((v - 128) / 128) ** 2
        return Math.min(1, Math.sqrt(s / buf.length) * 4)
      },
      close() {
        stream.getTracks().forEach(t => t.stop())
        ctx.close().catch(() => {})
        speaker?.close().catch(() => {})
      },
    }
  } catch (error) {
    stream.getTracks().forEach(track => track.stop())
    if (ctx) ctx.close().catch(() => {})
    throw error
  }
}

export async function listDevices() {
  const all = await navigator.mediaDevices.enumerateDevices()
  return { mics: all.filter((d) => d.kind === 'audioinput'), spks: all.filter((d) => d.kind === 'audiooutput') }
}

function playTest(ctx) {
  return new Promise(resolve => {
    const tone = ctx.createOscillator()
    const volume = ctx.createGain()
    const start = ctx.currentTime
    tone.frequency.value = 660
    volume.gain.setValueAtTime(0, start)
    volume.gain.linearRampToValueAtTime(0.12, start + 0.03)
    volume.gain.exponentialRampToValueAtTime(0.001, start + 0.45)
    tone.connect(volume).connect(ctx.destination)
    tone.onended = () => { tone.disconnect(); volume.disconnect(); resolve() }
    tone.start(start)
    tone.stop(start + 0.46)
  })
}

// 심사위원 음성. 실제 서비스에서는 서버가 만든 음성을 재생합니다.
const PITCH = { 재무: 0.8, 기술: 0.95, 수행: 1.15, 사업: 1.1, 보안: 1.15, 도메인: 1.1, 운영: 0.9, 인프라: 0.85, 사업관리: 1.0 }
export function speak(text, judge) {
  if (!('speechSynthesis' in window)) return
  speechSynthesis.cancel()
  const u = new SpeechSynthesisUtterance(text)
  u.lang = 'ko-KR'
  u.rate = 1.05
  u.pitch = PITCH[judge] ?? 1
  const v = speechSynthesis.getVoices().find((x) => x.lang?.startsWith('ko'))
  if (v) u.voice = v
  speechSynthesis.speak(u)
}
export function hush() { if ('speechSynthesis' in window) speechSynthesis.cancel() }
