import { createApp, ref } from 'vue/dist/vue.esm-bundler.js';
import microphoneWorkletUrl from './mic-worklet.js?url&no-inline';

const SAMPLE_RATE = 16_000;
const FRAME_MS = 20;
const FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS / 1000;
const FRAME_BYTES = FRAME_SAMPLES * 2;
const MAX_SECONDS = 30;

async function request(path, options) {
  const response = await fetch(path, options);
  const payload = await response.json().catch(() => null);
  if (!response.ok) {
    throw new Error(payload?.message ?? `HTTP ${response.status}`);
  }
  return payload.data;
}

async function post(path, body, accessToken) {
  const csrf = await request('/api/user/csrf', { cache: 'no-store' });
  const headers = { [csrf.headerName]: csrf.token };
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  return request(path, {
    method: 'POST',
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

async function toPcm(file) {
  // 디코더가 16 kHz로 리샘플링한다. 채널은 아래에서 모노로 합친다.
  const decoder = new OfflineAudioContext(1, 1, SAMPLE_RATE);
  const audio = await decoder.decodeAudioData(await file.arrayBuffer());
  if (audio.length === 0 || audio.duration > MAX_SECONDS) {
    throw new Error('30초 이하의 음성 파일을 선택해.');
  }

  const channels = Array.from({ length: audio.numberOfChannels }, (_, i) => audio.getChannelData(i));
  // 마지막 프레임은 0으로 채워 모든 바이너리 메시지의 길이를 맞춘다.
  const pcm = new Uint8Array(Math.ceil(audio.length / FRAME_SAMPLES) * FRAME_BYTES);
  const view = new DataView(pcm.buffer);
  for (let index = 0; index < audio.length; index++) {
    const sample = channels.reduce((sum, channel) => sum + channel[index], 0) / channels.length;
    const clamped = Math.max(-1, Math.min(1, sample));
    view.setInt16(index * 2, Math.round(clamped * (clamped < 0 ? 32768 : 32767)), true);
  }
  return pcm;
}

async function sendPcm(socket, pcm) {
  for (let offset = 0; offset < pcm.length; offset += FRAME_BYTES) {
    if (socket.readyState !== WebSocket.OPEN) throw new Error('음성 전송 중 연결이 끊겼어.');
    socket.send(pcm.subarray(offset, offset + FRAME_BYTES));
    if (offset + FRAME_BYTES < pcm.length) {
      await new Promise(resolve => setTimeout(resolve, FRAME_MS));
    }
  }
}

async function openMicrophone() {
  if (!navigator.mediaDevices?.getUserMedia) {
    throw new Error('localhost에서 페이지를 열고 마이크 접근을 허용해.');
  }
  const context = new AudioContext({ sampleRate: SAMPLE_RATE });
  let stream;
  function close() {
    stream?.getTracks().forEach(track => track.stop());
    if (context.state !== 'closed') void context.close();
  }
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true } });
    await context.audioWorklet.addModule(microphoneWorkletUrl);
    await context.resume();
    return { context, stream, close };
  } catch (error) {
    close();
    if (error.name === 'NotAllowedError') throw new Error('브라우저에서 마이크 권한을 허용해.');
    if (error.name === 'NotFoundError') throw new Error('사용할 수 있는 마이크가 없어.');
    throw error;
  }
}

function sendMicrophone(socket, { context, stream }, setStop, signal) {
  const track = stream.getAudioTracks()[0];
  if (track.readyState !== 'live') throw new Error('마이크 연결이 끊겼어.');
  const source = context.createMediaStreamSource(stream);
  const processor = new AudioWorkletNode(context, 'pcm-frame', {
    channelCount: 1,
    channelCountMode: 'explicit',
    processorOptions: { frameSamples: FRAME_SAMPLES },
  });
  return new Promise((resolve, reject) => {
    let frames = 0;
    let finished = false;
    function finish(error) {
      if (finished) return;
      finished = true;
      setStop(null);
      source.disconnect();
      processor.disconnect();
      processor.port.close();
      signal.removeEventListener('abort', disconnected);
      track.removeEventListener('ended', ended);
      if (error) reject(error);
      else if (frames === 0) reject(new Error('마이크 입력이 없어.'));
      else resolve();
    }
    const disconnected = () => finish(new Error('음성 전송 중 연결이 끊겼어.'));
    const ended = () => finish(new Error('마이크 연결이 끊겼어.'));
    signal.addEventListener('abort', disconnected, { once: true });
    track.addEventListener('ended', ended, { once: true });
    processor.addEventListener('processorerror', () => finish(new Error('마이크 음성을 처리하지 못했어.')), { once: true });
    processor.port.onmessage = ({ data }) => {
      if (data === null) return finish();
      if (socket.readyState !== WebSocket.OPEN) return disconnected();
      socket.send(data);
      if (++frames === MAX_SECONDS * 1000 / FRAME_MS) finish();
    };
    source.connect(processor).connect(context.destination);
    setStop(() => {
      setStop(null);
      processor.port.postMessage('finish');
    });
  });
}

async function openSpeaker() {
  const context = new AudioContext();
  try {
    await context.resume();
  } catch (error) {
    void context.close();
    throw error;
  }
  let sampleRate;
  let playAt = 0;
  let playback;
  return {
    configure(data) {
      if (data.encoding !== 'pcm_s16le' || !Number.isInteger(data.sampleRateHz)) {
        throw new Error('지원하지 않는 AI 음성 형식이야.');
      }
      sampleRate = data.sampleRateHz;
    },
    play(frame) {
      if (!sampleRate || frame.byteLength % 2 !== 0) throw new Error('AI 음성 프레임 형식이 올바르지 않아.');
      const pcm = new DataView(frame);
      const buffer = context.createBuffer(1, frame.byteLength / 2, sampleRate);
      const samples = buffer.getChannelData(0);
      for (let i = 0; i < samples.length; i++) samples[i] = pcm.getInt16(i * 2, true) / 32768;
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(context.destination);
      playback = new Promise(resolve => { source.onended = resolve; });
      if (playAt < context.currentTime) playAt = context.currentTime + 0.04;
      source.start(playAt);
      playAt += buffer.duration;
    },
    drain: () => playback,
    close: () => context.close(),
  };
}

function exchangeAudio(sessionId, ticket, sendAudio, onStatus, onPartial, speaker) {
  const url = new URL(`/api/ws/sessions/${sessionId}`, location.href);
  url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  url.searchParams.set('ticket', ticket);
  const socket = new WebSocket(url);
  socket.binaryType = 'arraybuffer';
  const capture = new AbortController();

  return new Promise((resolve, reject) => {
    let settled = false;
    let started = false;
    let finishedAt;
    let finalResult;
    let ttsError;
    const timer = setTimeout(() => settle(new Error('STT 응답 시간이 초과됐어.')), 75_000);

    function settle(error, result) {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      capture.abort();
      if (socket.readyState < WebSocket.CLOSING) socket.close(1000);
      if (error) reject(error);
      else resolve(result);
    }

    socket.addEventListener('message', async ({ data }) => {
      if (settled) return;
      try {
        if (data instanceof ArrayBuffer) {
          speaker?.play(data);
          return;
        }
        if (typeof data !== 'string') return;
        const event = JSON.parse(data);
        if (event.type === 'stream.ready' && !started) {
          if (event.data.sessionId !== sessionId) throw new Error('AI 세션 ID가 일치하지 않아.');
          started = true;
          if (speaker) socket.send(JSON.stringify({ v: 1, type: 'answer.configure', data: { mode: 'echo' } }));
          await sendAudio(socket, capture.signal);
          if (settled) return;
          finishedAt = performance.now();
          socket.send(JSON.stringify({ v: 1, type: 'answer.finish', data: {} }));
          onStatus('최종 전사 확인 중');
        } else if (event.type === 'answer.partial') {
          if (event.data.sessionId !== sessionId) throw new Error('AI 세션 ID가 일치하지 않아.');
          if (started) onPartial(event.data.transcript);
        } else if (event.type === 'answer.finalized') {
          if (finishedAt === undefined || event.data.sessionId !== sessionId) {
            throw new Error('STT 응답의 세션 ID 또는 순서가 올바르지 않아.');
          }
          finalResult = { ...event.data, roundTripMs: Math.round(performance.now() - finishedAt) };
          if (!speaker) settle(null, finalResult);
          else onStatus('남은 AI 음성 수신 중');
        } else if (event.type === 'tts.start') {
          if (event.data.sessionId !== sessionId) throw new Error('AI 세션 ID가 일치하지 않아.');
          speaker?.configure(event.data);
        } else if (event.type === 'tts.error') {
          ttsError = event.data.code;
        } else if (event.type === 'tts.end' && speaker) {
          if (!finalResult || event.data.sessionId !== sessionId) throw new Error('AI 음성 종료 순서가 올바르지 않아.');
          settle(null, { ...finalResult, ttsError });
        } else if (event.type === 'error') {
          settle(new Error(`AI 오류 ${event.data.code}`));
        }
      } catch (error) {
        settle(error);
      }
    });
    socket.addEventListener('error', () => settle(new Error('WebSocket 연결에 실패했어.')));
    socket.addEventListener('close', ({ code }) => settle(new Error(`WebSocket 종료 (${code})`)));
  });
}

createApp({
  template: `
    <main>
      <h1>PT쌤 음성 왕복 테스트</h1>
      <p>마이크로 말하고 로컬 모델의 인식 결과를 확인해.</p>
      <form @submit.prevent="start">
        <label>이메일 <input v-model="email" type="email" required :disabled="busy"></label>
        <label>비밀번호 <input v-model="password" type="password" required :disabled="busy"></label>
        <label>프로젝트 ID <input v-model.number="projectId" type="number" min="1" required :disabled="busy"></label>
        <label>입력 방식
          <select v-model="inputMode" :disabled="busy">
            <option value="microphone">마이크</option>
            <option value="file">WAV 파일</option>
          </select>
        </label>
        <label>AI 응답 방식
          <select v-model="responseMode" :disabled="busy">
            <option value="transcript">STT만</option>
            <option value="echo">STT + 음성 되듣기</option>
          </select>
        </label>
        <label v-if="inputMode === 'file'">한국어 WAV <input type="file" accept=".wav,audio/wav" required :disabled="busy" @change="file = $event.target.files[0]"></label>
        <button type="submit" :disabled="busy">{{ inputMode === 'microphone' ? '마이크 테스트 시작' : '음성 테스트 시작' }}</button>
        <button v-if="stopRecording" type="button" @click="stopRecording()">말하기 종료</button>
      </form>
      <section aria-label="검증 결과">
        <p role="status">{{ status }}</p>
        <template v-if="result || partialTranscript">
          <h2>{{ result ? '최종 전사' : '실시간 전사' }}</h2>
          <p id="transcript" aria-live="polite">{{ result ? (result.transcript || '인식된 음성 없음') : partialTranscript }}</p>
          <p v-if="result" id="metrics">세션 {{ result.sessionId }} · 수신 {{ result.receivedBytes }} B · STT {{ result.sttMs }} ms · 종료 신호부터 응답까지 {{ result.roundTripMs }} ms</p>
        </template>
      </section>
    </main>
  `,
  setup() {
    const email = ref('session01@example.invalid');
    const password = ref('');
    const projectId = ref(1);
    const inputMode = ref('microphone');
    const responseMode = ref('transcript');
    const file = ref(null);
    const busy = ref(false);
    const stopRecording = ref(null);
    const status = ref('대기 중');
    const result = ref(null);
    const partialTranscript = ref('');

    async function start() {
      busy.value = true;
      result.value = null;
      partialTranscript.value = '';
      let microphone;
      let speaker;
      try {
        if (responseMode.value === 'echo') speaker = await openSpeaker();
        let sendAudio;
        if (inputMode.value === 'microphone') {
          status.value = '마이크 권한 확인 중';
          microphone = await openMicrophone();
          sendAudio = async (socket, signal) => {
            status.value = '마이크 전송 중 · 최대 30초';
            try {
              await sendMicrophone(socket, microphone, stop => { stopRecording.value = stop; }, signal);
            } finally {
              microphone.close();
              microphone = undefined;
            }
          };
        } else {
          status.value = '음성 파일 준비 중';
          const pcm = await toPcm(file.value);
          sendAudio = socket => {
            status.value = '음성 전송 중';
            return sendPcm(socket, pcm);
          };
        }
        status.value = '로그인 및 세션 생성 중';
        const { accessToken } = await post('/api/user/login', { email: email.value, password: password.value });
        const { sessionId } = await post('/api/sessions', { projectId: projectId.value }, accessToken);
        const { ticket } = await post(`/api/ws/sessions/${sessionId}/ticket`, undefined, accessToken);
        status.value = 'AI 연결 대기 중';
        result.value = await exchangeAudio(sessionId, ticket, sendAudio,
          value => { status.value = value; }, transcript => { partialTranscript.value = transcript; }, speaker);
        if (speaker) {
          status.value = 'AI 음성 재생 마무리 중';
          await speaker.drain();
        }
        status.value = result.value.ttsError ? '전사 완료 · AI 음성 합성 실패' : '음성 왕복 완료';
      } catch (error) {
        status.value = error.message;
      } finally {
        microphone?.close();
        if (speaker) void speaker.close();
        stopRecording.value = null;
        busy.value = false;
      }
    }

    return { email, password, projectId, inputMode, responseMode, file, busy, status, result, partialTranscript, start, stopRecording };
  },
}).mount('#app');
