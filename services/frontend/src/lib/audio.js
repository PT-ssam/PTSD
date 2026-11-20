// 마이크 · 스피커 도우미
export const device = { micId: '', spkId: '' }

export async function openMic(id = device.micId) {
  const stream = await navigator.mediaDevices.getUserMedia({ audio: id ? { deviceId: { exact: id } } : true })
  const ctx = new (window.AudioContext || window.webkitAudioContext)()
  const src = ctx.createMediaStreamSource(stream)
  const an = ctx.createAnalyser()
  an.fftSize = 512
  src.connect(an)
  const buf = new Uint8Array(an.fftSize)
  return {
    stream,
    level() {
      an.getByteTimeDomainData(buf)
      let s = 0
      for (const v of buf) s += ((v - 128) / 128) ** 2
      return Math.min(1, Math.sqrt(s / buf.length) * 4)
    },
    close() { stream.getTracks().forEach((t) => t.stop()); ctx.close() },
  }
}

export async function listDevices() {
  const all = await navigator.mediaDevices.enumerateDevices()
  return { mics: all.filter((d) => d.kind === 'audioinput'), spks: all.filter((d) => d.kind === 'audiooutput') }
}

export function playTest() {
  const ctx = new (window.AudioContext || window.webkitAudioContext)()
  const t = ctx.currentTime
  ;[523.25, 659.25, 783.99].forEach((f, i) => {
    const o = ctx.createOscillator(), g = ctx.createGain()
    o.frequency.value = f
    g.gain.setValueAtTime(0, t + i * 0.16)
    g.gain.linearRampToValueAtTime(0.18, t + i * 0.16 + 0.02)
    g.gain.exponentialRampToValueAtTime(0.001, t + i * 0.16 + 0.5)
    o.connect(g).connect(ctx.destination)
    o.start(t + i * 0.16); o.stop(t + i * 0.16 + 0.55)
  })
  setTimeout(() => ctx.close(), 1200)
}

// 심사위원 음성. 실제 서비스에서는 서버가 만든 음성을 재생합니다.
const PITCH = { 재무: 0.8, 기술: 0.95, 보안: 1.15, 도메인: 1.1, 운영: 0.9, 인프라: 0.85, 사업관리: 1.0 }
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
