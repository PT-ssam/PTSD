import { createApp, ref } from 'vue/dist/vue.esm-bundler.js';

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

function exchangeAudio(sessionId, ticket, pcm, onStatus) {
  const url = new URL(`/api/ws/sessions/${sessionId}`, location.href);
  url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:';
  url.searchParams.set('ticket', ticket);
  const socket = new WebSocket(url);
  socket.binaryType = 'arraybuffer';

  return new Promise((resolve, reject) => {
    let settled = false;
    let started = false;
    let finishedAt;
    const timer = setTimeout(() => settle(new Error('STT 응답 시간이 초과됐어.')), 75_000);

    function settle(error, result) {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (socket.readyState < WebSocket.CLOSING) socket.close(1000);
      if (error) reject(error);
      else resolve(result);
    }

    socket.addEventListener('message', async ({ data }) => {
      if (typeof data !== 'string' || settled) return;
      try {
        const event = JSON.parse(data);
        if (event.type === 'stream.ready' && !started) {
          if (event.data.sessionId !== sessionId) throw new Error('AI 세션 ID가 일치하지 않아.');
          started = true;
          onStatus('음성 전송 중');
          await sendPcm(socket, pcm);
          finishedAt = performance.now();
          socket.send(JSON.stringify({ v: 1, type: 'answer.finish', data: {} }));
          onStatus('AI 음성 인식 중');
        } else if (event.type === 'answer.finalized') {
          if (finishedAt === undefined || event.data.sessionId !== sessionId) {
            throw new Error('STT 응답의 세션 ID 또는 순서가 올바르지 않아.');
          }
          settle(null, { ...event.data, roundTripMs: Math.round(performance.now() - finishedAt) });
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
      <p>한국어 WAV를 보내고 로컬 모델의 인식 결과를 확인해.</p>
      <form @submit.prevent="start">
        <label>이메일 <input v-model="email" type="email" required :disabled="busy"></label>
        <label>비밀번호 <input v-model="password" type="password" required :disabled="busy"></label>
        <label>프로젝트 ID <input v-model.number="projectId" type="number" min="1" required :disabled="busy"></label>
        <label>한국어 WAV <input type="file" accept=".wav,audio/wav" required :disabled="busy" @change="file = $event.target.files[0]"></label>
        <button type="submit" :disabled="busy">음성 테스트 시작</button>
      </form>
      <section aria-label="검증 결과">
        <p role="status">{{ status }}</p>
        <template v-if="result">
          <h2>인식 결과</h2>
          <p id="transcript">{{ result.transcript || '인식된 음성 없음' }}</p>
          <p id="metrics">세션 {{ result.sessionId }} · 수신 {{ result.receivedBytes }} B · STT {{ result.sttMs }} ms · 종료 신호부터 응답까지 {{ result.roundTripMs }} ms</p>
        </template>
      </section>
    </main>
  `,
  setup() {
    const email = ref('session01@example.invalid');
    const password = ref('');
    const projectId = ref(1);
    const file = ref(null);
    const busy = ref(false);
    const status = ref('대기 중');
    const result = ref(null);

    async function start() {
      busy.value = true;
      result.value = null;
      status.value = '음성 파일 준비 중';
      try {
        const pcm = await toPcm(file.value);
        status.value = '로그인 및 세션 생성 중';
        const { accessToken } = await post('/api/user/login', { email: email.value, password: password.value });
        const { sessionId } = await post('/api/sessions', { projectId: projectId.value }, accessToken);
        const { ticket } = await post(`/api/ws/sessions/${sessionId}/ticket`, undefined, accessToken);
        status.value = 'AI 연결 대기 중';
        result.value = await exchangeAudio(sessionId, ticket, pcm, value => { status.value = value; });
        status.value = '음성 왕복 완료';
      } catch (error) {
        status.value = error.message;
      } finally {
        busy.value = false;
      }
    }

    return { email, password, projectId, file, busy, status, result, start };
  },
}).mount('#app');
