// 회차 WebSocket 오디오 규격 (BE 는 바이너리 프레임을 그대로 중계, 02-be-ai-contracts 6.2 · AI session.ready.audioIn/audioOut)
//   올림(FE→AI): pcm_s16le 16 kHz mono, 프레임 640 B(20 ms). 다른 길이는 AI 가 INVALID_AUDIO_FRAME 으로 버림
//   내림(AI→FE): pcm_s16le 24 kHz mono, 직전 tts.start 의 utteranceId 에 속함
export const AUDIO_IN = { encoding: 'pcm_s16le', sampleRateHz: 16000, channels: 1, frameBytes: 640 }
export const AUDIO_OUT = { encoding: 'pcm_s16le', sampleRateHz: 24000, channels: 1 }

// 마이크 소리(Float32, 브라우저 표본율) → 16 kHz 로 줄이기. 선형 보간.
// 덩어리 사이를 이어 붙이려고 앞 덩어리의 마지막 표본(prev)을 0번 자리로 둔 ext 위치로 계산함
export function createResampler(fromRate, toRate = AUDIO_IN.sampleRateHz) {
  const step = fromRate / toRate
  let prev = 0
  let pos = 1 // ext 위치. ext[0] = prev, ext[k] = input[k - 1]
  return function resample(input) {
    const len = input.length
    if (!len) return new Float32Array(0)
    const ext = (k) => (k === 0 ? prev : input[k - 1])
    const out = []
    while (Math.floor(pos) + 1 <= len) {
      const i = Math.floor(pos)
      const f = pos - i
      const a = ext(i)
      out.push(f ? a + (ext(i + 1) - a) * f : a)
      pos += step
    }
    pos -= len
    prev = input[len - 1]
    return Float32Array.from(out)
  }
}

// Float32(-1~1) → Int16 little-endian 바이트
export function floatToPcm16(samples) {
  const buf = new ArrayBuffer(samples.length * 2)
  const view = new DataView(buf)
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    view.setInt16(i * 2, s < 0 ? Math.round(s * 0x8000) : Math.round(s * 0x7fff), true)
  }
  return new Uint8Array(buf)
}

// 바이트를 정확히 frameBytes 크기 프레임으로 자름. 남은 조각은 다음 호출에 이어 붙임
export function createFramer(frameBytes = AUDIO_IN.frameBytes) {
  let rest = new Uint8Array(0)
  return {
    push(bytes) {
      const all = new Uint8Array(rest.length + bytes.length)
      all.set(rest)
      all.set(bytes, rest.length)
      const frames = []
      let off = 0
      for (; off + frameBytes <= all.length; off += frameBytes) frames.push(all.slice(off, off + frameBytes))
      rest = all.slice(off)
      return frames
    },
    reset() { rest = new Uint8Array(0) },
    get pending() { return rest.length },
  }
}

// pcm_s16le 바이트 → Float32 (재생용). 홀수 바이트 조각은 다음 청크에 이어 붙이도록 carry 로 돌려줌
export function pcm16ToFloat(bytes, carry = null) {
  let src = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes)
  if (carry?.length) {
    const all = new Uint8Array(carry.length + src.length)
    all.set(carry)
    all.set(src, carry.length)
    src = all
  }
  const n = Math.floor(src.length / 2)
  const view = new DataView(src.buffer, src.byteOffset, n * 2)
  const out = new Float32Array(n)
  for (let i = 0; i < n; i++) out[i] = view.getInt16(i * 2, true) / 0x8000
  return { samples: out, carry: src.length % 2 ? src.slice(n * 2) : null }
}
