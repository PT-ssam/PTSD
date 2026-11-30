// 음성 파이프라인 — 기존 ai-lab.html의 녹음·실시간 전사·발화 종료 판단 로직을 모듈로 옮겼다.
//  - 질문 음성: POST /api/stt-benchmark/question-audio (text, language) → audio/mpeg
//  - 질문 음성: judge_key(J1~J5)를 함께 보내 위원마다 다른 목소리로 받는다.
//  - 부분 전사: POST /api/stt-benchmark/partial (audio, language, model=sensevoice) 3초마다
//  - 종료 판단: 무음 약 1초 → POST /api/stt-benchmark/turn-decision (Smart Turn)
//    choice==='continuing' 이면 다음 멈춤에서 다시 판단, 아니면 답변 완료. 강제 완료(마이크 버튼)는 판단 없이 완료.
//  - 발화 임계값: 장치 점검(C02)에서 잰 주변 소음 p90·목소리 p50으로 정하고(noise + 0.3×(speech−noise)),
//    답변 중에는 최근 3초 소음 추정·목소리 EMA로 계속 보정한다(AGC가 멈춤 중 소음을 키워도 무음이 감지되게).
import { api, blob as apiBlob, ApiError } from './api.js';

const LS_KEY = 'ptssam_voice_v1';
export const settings = { micId: '', sinkId: '', noiseP90: null, speechP50: null, calibratedAt: null };
try { Object.assign(settings, JSON.parse(localStorage.getItem(LS_KEY) || '{}')); } catch { /* 저장소 없음 */ }
export function saveSettings(patch) {
  Object.assign(settings, patch);
  try { localStorage.setItem(LS_KEY, JSON.stringify(settings)); } catch { /* 무시 */ }
}
export const sinkSupported = typeof HTMLMediaElement !== 'undefined' && 'setSinkId' in HTMLMediaElement.prototype;
export const micSupported = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const pct = (arr, p) => { if (!arr.length) return null; const a = [...arr].sort((x, y) => x - y); return a[Math.min(a.length - 1, Math.floor(p * a.length))]; };
// 장치 점검 결과로 정한 임계값(없으면 null → 답변 중 적응형 추정 사용)
export function calibratedThreshold() {
  const n = Number(settings.noiseP90), sp = Number(settings.speechP50);
  if (Number.isFinite(n) && n > 0 && Number.isFinite(sp) && sp > n * 1.3) return clamp(n + 0.3 * (sp - n), 0.006, 0.08);
  if (Number.isFinite(n) && n > 0) return clamp(n * 2.5, 0.008, 0.05);
  return null;
}
export const isCalibrated = () => Number.isFinite(Number(settings.noiseP90)) && Number(settings.noiseP90) > 0;
const SILENCE_MS = 1000;        // 이만큼 조용하면 Smart Turn에 끝났는지 묻는다
const LOW_REL_MS = 2500;        // 절대 임계값을 못 넘어도 상대적으로 계속 낮으면 묻는다(안전장치)
const RECHECK_IDLE_MS = 3500;   // "continuing" 뒤 새 발화가 없으면 다시 묻는다

// 최근 3초 소음 추정(하위 15%)과 목소리 EMA로 프레임마다 무음 기준을 갱신한다.
class AdaptiveVad {
  constructor(frameMs) { this.ring = []; this.max = Math.round(3000 / frameMs); this.ema = null; }
  push(r) {
    this.ring.push(r); if (this.ring.length > this.max) this.ring.shift();
    const noiseEst = pct(this.ring, 0.15) ?? r;
    const cal = calibratedThreshold();
    const base = cal ?? Math.max(0.01, noiseEst * 2.2);
    let thr = Math.max(base, noiseEst * 1.8, (this.ema ?? 0) * 0.25);
    // 길게 이어 말해 최근 3초 추정치가 목소리 쪽으로 끌려 올라가도 목소리는 계속 발화로 잡히게 상한을 둔다
    if (this.ema !== null) thr = Math.max(cal ?? 0, Math.min(thr, this.ema * 0.6));
    const speaking = r >= thr;
    if (speaking) this.ema = this.ema === null ? r : this.ema * 0.9 + r * 0.1;
    const lowRel = this.ema !== null && r < this.ema * 0.4;
    return { speaking, lowRel, thr, noiseEst };
  }
}

function rmsOf(analyser, buf) {
  analyser.getFloatTimeDomainData(buf);
  let sum = 0;
  for (let i = 0; i < buf.length; i++) sum += buf[i] * buf[i];
  return Math.sqrt(sum / buf.length);
}
export const levelOf = (rms) => Math.min(1, Math.sqrt(rms / 0.16));

// ── 마이크 스트림(회차 동안 공유) ──
let shared = null; // {stream, deviceId}
export async function getStream(deviceId = settings.micId) {
  if (shared && shared.deviceId === deviceId && shared.stream.getAudioTracks().some((t) => t.readyState === 'live')) return shared.stream;
  releaseStream();
  const audio = { echoCancellation: true, noiseSuppression: true, autoGainControl: true };
  if (deviceId) audio.deviceId = { exact: deviceId };
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio }); }
  catch (e) {
    if (deviceId && (e.name === 'OverconstrainedError' || e.name === 'NotFoundError')) {
      delete audio.deviceId;
      stream = await navigator.mediaDevices.getUserMedia({ audio });
    } else throw e;
  }
  shared = { stream, deviceId };
  return stream;
}
export function releaseStream() {
  if (shared) shared.stream.getTracks().forEach((t) => t.stop());
  shared = null;
}

export async function listDevices() {
  if (!navigator.mediaDevices?.enumerateDevices) return { inputs: [], outputs: [] };
  const all = await navigator.mediaDevices.enumerateDevices();
  return {
    inputs: all.filter((d) => d.kind === 'audioinput'),
    outputs: all.filter((d) => d.kind === 'audiooutput'),
  };
}

// 장치 점검용 레벨 미터 + 보정: 녹음과 같은 제약으로 주변 소음 3초(p90) → 테스트 문장(유성 프레임 p50)
export async function openLevelMeter(deviceId, onLevel) {
  const stream = await getStream(deviceId);
  const ctx = new AudioContext();
  const src = ctx.createMediaStreamSource(stream);
  const an = ctx.createAnalyser();
  an.fftSize = 1024;
  src.connect(an);
  const buf = new Float32Array(an.fftSize);
  const vad = new AdaptiveVad(60);
  let cal = null; // 진행 중 보정 상태
  const timer = setInterval(() => {
    const r = rmsOf(an, buf);
    const v = vad.push(r);
    onLevel(levelOf(r), v.speaking);
    if (cal) cal.tick(r, performance.now());
  }, 60);
  return {
    stop() { clearInterval(timer); cal?.cancel(); ctx.close().catch(() => {}); },
    // onPhase('noise', 남은초) → onPhase('speech') → resolve({noiseP90, speechP50, ok})
    calibrate(onPhase = () => {}) {
      cal?.cancel();
      return new Promise((resolve) => {
        const t0 = performance.now();
        const noise = [], voiced = [];
        let phase = 'noise', speechStart = 0, lastVoiced = 0, noiseP90 = null, lastSec = -1;
        onPhase('noise', 3);
        cal = {
          cancel() { cal = null; resolve(null); },
          tick(r, now) {
            if (phase === 'noise') {
              noise.push(r);
              const left = Math.ceil(3 - (now - t0) / 1000);
              if (left !== lastSec) { lastSec = left; onPhase('noise', Math.max(0, left)); }
              if (now - t0 >= 3000) {
                noiseP90 = pct(noise, 0.9) || 0.003;
                phase = 'speech'; speechStart = now; onPhase('speech');
              }
              return;
            }
            const gate = Math.max(noiseP90 * 2, 0.01);
            if (r > gate) { voiced.push(r); lastVoiced = now; }
            const enough = voiced.length >= 10 && now - lastVoiced > 700;
            if (enough || now - speechStart > 6000) {
              const speechP50 = voiced.length >= 4 ? pct(voiced, 0.5) : null;
              const result = { noiseP90: Number(noiseP90.toFixed(4)), speechP50: speechP50 ? Number(speechP50.toFixed(4)) : null, ok: !!speechP50 };
              saveSettings({ noiseP90: result.noiseP90, speechP50: result.speechP50, calibratedAt: new Date().toISOString() });
              cal = null;
              resolve(result);
            }
          },
        };
      });
    },
  };
}

// ── 재생(TTS·녹음·테스트음) ──
async function applySink(audio) {
  if (sinkSupported && settings.sinkId) {
    try { await audio.setSinkId(settings.sinkId); } catch { /* 기본 스피커로 재생 */ }
  }
}

export class Player {
  constructor() { this.audio = null; this.url = null; this._resolve = null; }
  async playBlob(b) {
    this.stop();
    this.url = URL.createObjectURL(b);
    return this.playUrl(this.url, true);
  }
  async playUrl(url, owned = false) {
    if (!owned) this.stop();
    const audio = new Audio(url);
    this.audio = audio;
    await applySink(audio);
    return new Promise((resolve, reject) => {
      this._resolve = resolve;
      audio.onended = () => { this._cleanup(); resolve('ended'); };
      audio.onerror = () => { this._cleanup(); reject(new Error('오디오를 재생할 수 없습니다.')); };
      audio.play().catch((e) => { this._cleanup(); reject(e); });
    });
  }
  pause() { this.audio?.pause(); }
  resume() { this.audio?.play().catch(() => {}); }
  get playing() { return !!this.audio && !this.audio.paused; }
  stop() {
    if (this.audio) { this.audio.pause(); const r = this._resolve; this._cleanup(); r && r('stopped'); }
  }
  _cleanup() {
    if (this.url) URL.revokeObjectURL(this.url);
    this.url = null; this.audio = null; this._resolve = null;
  }
}

// 질문 음성(위원별 목소리). 같은 turn은 한 번만 요청하도록 캐시 — 다음 turn이 오자마자 미리 받는다.
const audioCache = new Map();
// 회차 화면(#/p/:id/round/:rid)이면 회차 id를 함께 보내 커스텀 모드 위원 목소리·말투를 받는다(실전 모드는 기존과 같음).
function currentRoundId() {
  const m = /\/round\/([^/?]+)/.exec(location.hash || '');
  return m ? decodeURIComponent(m[1]) : '';
}
export function fetchQuestionAudio(text, judgeKey, cacheKey) {
  const roundId = currentRoundId();
  const key = `${roundId}|${cacheKey || `${judgeKey || ''}|${text}`}`;
  if (audioCache.has(key)) return audioCache.get(key);
  const form = new FormData();
  form.append('text', String(text || '').slice(0, 1000));
  form.append('language', 'ko');
  if (judgeKey) form.append('judge_key', String(judgeKey));
  if (roundId) form.append('round_id', roundId);
  const p = apiBlob('POST', '/api/stt-benchmark/question-audio', form);
  audioCache.set(key, p);
  p.catch(() => audioCache.delete(key));
  if (audioCache.size > 8) audioCache.delete(audioCache.keys().next().value);
  return p;
}
export const prefetchQuestionAudio = (turn) => { if (turn?.text) fetchQuestionAudio(turn.text, turn.judge_key, turn.turn_id).catch(() => {}); };

// 스피커 테스트음(짧은 두 음 차임) WAV 생성
export function chimeBlob() {
  const rate = 22050, dur = 0.7, n = Math.floor(rate * dur);
  const buf = new ArrayBuffer(44 + n * 2), v = new DataView(buf);
  const w = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  w(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); w(8, 'WAVE'); w(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  w(36, 'data'); v.setUint32(40, n * 2, true);
  for (let i = 0; i < n; i++) {
    const t = i / rate, f = t < dur / 2 ? 660 : 880, tl = t < dur / 2 ? t : t - dur / 2;
    const env = Math.min(1, tl * 40) * Math.exp(-tl * 6);
    v.setInt16(44 + i * 2, Math.sin(2 * Math.PI * f * t) * env * 0.45 * 32767, true);
  }
  return new Blob([buf], { type: 'audio/wav' });
}

// ── 답변 녹음 ──
async function transcribePartial(chunks, mime) {
  const f = new FormData();
  f.append('audio', new Blob(chunks, { type: mime }), 'partial.webm');
  f.append('language', 'ko');
  f.append('model', 'sensevoice');
  const { body } = await api('POST', '/api/stt-benchmark/partial', { form: f });
  return String(body.text || '').trim();
}

async function turnDecision(chunks, mime) {
  const f = new FormData();
  f.append('audio', new Blob(chunks, { type: mime }), 'answer.webm');
  f.append('language', 'ko');
  f.append('selected_jev_models', 'smart-turn');
  const { body } = await api('POST', '/api/stt-benchmark/turn-decision', { form: f });
  const text = (body.results || []).find((r) => r && r.text)?.text || '';
  return { text: String(text).trim(), choice: body.turn_decision?.choice || '', reason: body.turn_decision?.reason || '' };
}

// 하나의 답변을 처음부터 끝까지 연속 녹음한다(업로드용 파일이 온전하도록).
// 무음 경계마다 지금까지의 전체 음성으로 종료 판단을 요청한다.
export class AnswerRecorder {
  constructor({ onLevel, onPartial, onState, partialMs = 3000 } = {}) {
    this.onLevel = onLevel || (() => {});
    this.onPartial = onPartial || (() => {});
    this.onState = onState || (() => {});
    this.partialMs = partialMs;
    this.chunks = []; this.partialText = ''; this.finalText = '';
    this.activeMs = 0; this._lastTick = 0; this.paused = false; this.finished = false;
    this.done = new Promise((res, rej) => { this._res = res; this._rej = rej; });
  }
  get elapsedSec() { return (this.activeMs + (this.paused || !this._lastTick ? 0 : performance.now() - this._lastTick)) / 1000; }
  get mime() { return this.recorder?.mimeType || 'audio/webm'; }

  async start() {
    const stream = await getStream();
    this.ctx = new AudioContext();
    const src = this.ctx.createMediaStreamSource(stream);
    this.an = this.ctx.createAnalyser();
    this.an.fftSize = 1024;
    src.connect(this.an);
    this.buf = new Float32Array(this.an.fftSize);
    this.recorder = new MediaRecorder(stream);
    this.recorder.ondataavailable = (e) => { if (e.data.size) this.chunks.push(e.data); };
    this.recorder.start(250);
    this.heard = false; this.lastSpeech = performance.now(); this.startedAt = performance.now();
    this._lastTick = performance.now();
    this.deciding = false; this.speechSinceDecision = false;
    this.vad = new AdaptiveVad(50); this.voicedRun = 0; this.lowRelSince = 0; this.idleContinuing = 0; this.lastDecisionAt = 0;
    this.timer = setInterval(() => this._tick(), 50);
    this.partialTimer = setInterval(() => this._preview(), this.partialMs);
    this.onState('listening');
  }

  _tick() {
    if (this.paused || this.finished) return;
    const r = rmsOf(this.an, this.buf);
    const v = this.vad.push(r);
    this.onLevel(levelOf(r), v.speaking);
    const now = performance.now();
    this.voicedRun = v.speaking ? this.voicedRun + 1 : 0;
    if (this.voicedRun >= 2) { // 짧은 잡음(클릭) 한 프레임은 발화로 보지 않음
      this.heard = true; this.lastSpeech = now; this.idleContinuing = 0;
      if (this.deciding) this.speechSinceDecision = true;
    }
    this.lowRelSince = v.lowRel ? (this.lowRelSince || now) : 0;
    if (!this.heard || this.deciding || now - this.startedAt < 1200) return;
    const silent = now - this.lastSpeech > SILENCE_MS;
    const lowLong = this.lowRelSince && now - this.lowRelSince > LOW_REL_MS && now - this.lastDecisionAt > LOW_REL_MS;
    if (silent || lowLong) this._decide(false);
  }

  async _preview() {
    if (this.paused || this.finished || this._previewBusy || !this.chunks.length) return;
    this._previewBusy = true;
    try {
      const text = await transcribePartial(this.chunks, this.mime);
      if (!this.finished && text) { this.partialText = text; this.onPartial(text); }
    } catch { /* 실시간 전사 실패는 무시(최종 판단에서 다시 전사) */ }
    finally { this._previewBusy = false; }
  }

  async _decide(force) {
    if (this.finished) return;
    this.deciding = true; this.speechSinceDecision = false;
    this.onState('deciding');
    let result = null;
    try { result = await turnDecision(this.chunks, this.mime); }
    catch (e) { result = { text: this.partialText, choice: force ? 'complete' : '', error: e }; }
    if (this.finished) return;
    if (result.text) { this.finalText = result.text; this.onPartial(result.text); }
    this.lastDecisionAt = performance.now();
    // "continuing"이어도 새 발화 없이 두 번 연속이면 끝난 것으로 본다(무한 대기 방지).
    const continuing = result.choice === 'continuing' || (!this.finalText && !this.partialText && !result.error);
    const keepGoing = !force && (this.speechSinceDecision || (continuing && this.idleContinuing < 2));
    if (keepGoing) {
      if (!this.speechSinceDecision) this.idleContinuing++;
      this.deciding = false; this.lowRelSince = 0;
      // 다음 멈춤에서 다시 판단: 새 발화가 없으면 RECHECK_IDLE_MS 뒤에 다시 묻는다
      this.heard = true;
      const t = performance.now();
      this.lastSpeech = this.speechSinceDecision ? t : t + RECHECK_IDLE_MS - SILENCE_MS; // 무음 조건이 RECHECK_IDLE_MS 뒤에 다시 충족됨
      this.onState('listening');
      return;
    }
    this._finish();
  }

  async _stopRecorder() {
    clearInterval(this.timer); clearInterval(this.partialTimer);
    if (this._lastTick && !this.paused) this.activeMs += performance.now() - this._lastTick;
    this._lastTick = 0;
    if (this.recorder && this.recorder.state !== 'inactive') {
      await new Promise((res) => { this.recorder.onstop = res; try { this.recorder.stop(); } catch { res(); } });
    }
    this.ctx?.close().catch(() => {});
  }

  async _finish() {
    if (this.finished) return;
    this.finished = true;
    await this._stopRecorder();
    this.onLevel(0, false);
    this._res(this.result());
  }

  result() {
    return {
      transcript: (this.finalText || this.partialText || '').trim(),
      blob: this.chunks.length ? new Blob(this.chunks, { type: this.mime }) : null,
      duration: Math.round(this.elapsedSec * 10) / 10,
    };
  }

  // 마이크 버튼 = 강제 완료(판단 없이 바로 전사 후 제출)
  async finishNow() {
    if (this.finished || this.forcing) return;
    this.forcing = true;
    this.paused = false;
    await this._decide(true);
  }

  // 끼어들기: 즉시 멈추고 지금까지의 전사로 마무리
  async cutForInterrupt() {
    if (this.finished) return this.result();
    this.finished = true;
    await this._stopRecorder();
    this.onLevel(0, false);
    if (this.chunks.length) {
      try { const t = await transcribePartial(this.chunks, this.mime); if (t) this.partialText = t; } catch { /* 마지막 부분 전사 사용 */ }
    }
    const r = this.result();
    this._res(r);
    return r;
  }

  pause() {
    if (this.finished || this.paused) return;
    this.paused = true;
    if (this._lastTick) this.activeMs += performance.now() - this._lastTick;
    this._lastTick = 0;
    try { if (this.recorder?.state === 'recording') this.recorder.pause(); } catch { /* 무시 */ }
  }
  resume() {
    if (this.finished || !this.paused) return;
    this.paused = false;
    this._lastTick = performance.now();
    this.lastSpeech = performance.now();
    try { if (this.recorder?.state === 'paused') this.recorder.resume(); } catch { /* 무시 */ }
  }
  cancel() {
    if (this.finished) return;
    this.finished = true;
    this._stopRecorder();
    this._rej(Object.assign(new Error('cancelled'), { cancelled: true }));
  }
}

// D04: "이어서 할게요" / "넘어갈게요" 음성 선택 인식
export class ChoiceListener {
  constructor(onChoice) { this.onChoice = onChoice; this.stopped = false; }
  async start() {
    const stream = await getStream();
    this._begin(stream);
    this.timer = setInterval(() => this._check(), 1500);
  }
  _begin(stream) {
    this.chunks = [];
    this.rec = new MediaRecorder(stream);
    this.rec.ondataavailable = (e) => { if (e.data.size) this.chunks.push(e.data); };
    this.rec.start(250);
    this.began = performance.now();
  }
  async _check() {
    if (this.stopped || this.busy || !this.chunks.length) return;
    this.busy = true;
    try {
      const text = await transcribePartial(this.chunks, this.rec.mimeType || 'audio/webm');
      const choice = matchChoice(text);
      if (choice && !this.stopped) { this.stop(); this.onChoice(choice, text); return; }
      if (performance.now() - this.began > 9000 && !this.stopped) {
        const stream = this.rec.stream;
        try { this.rec.stop(); } catch { /* 무시 */ }
        this._begin(stream);
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) this.stop();
    } finally { this.busy = false; }
  }
  stop() {
    this.stopped = true;
    clearInterval(this.timer);
    try { if (this.rec && this.rec.state !== 'inactive') this.rec.stop(); } catch { /* 무시 */ }
  }
}
export function matchChoice(text) {
  const t = String(text || '').replace(/\s+/g, '');
  if (/넘어가|넘어갈|넘어|다음질문|다음으로|패스/.test(t)) return 'next';
  if (/이어서|이어갈|계속할|계속하|마저/.test(t)) return 'continue';
  return null;
}
