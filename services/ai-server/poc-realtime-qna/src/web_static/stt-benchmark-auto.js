(() => {
  const $ = (selector) => document.querySelector(selector);
  const $$ = (selector) => [...document.querySelectorAll(selector)];
  const startButton = $('#startBtn');
  const recordButton = $('#recBtn');
  const speechIds = ['gpt-transcribe', 'mlx-whisper', 'faster-whisper', 'sensevoice', 'zipformer-ko'];
  const modelNames = {
    'gpt-transcribe': 'OpenAI GPT Transcribe', 'mlx-whisper': 'Whisper Large v3 Turbo',
    'faster-whisper': 'faster-whisper small INT8', sensevoice: 'SenseVoiceSmall INT8',
    'zipformer-ko': 'Zipformer Korean',
  };
  const jevNames = {
    'namo-ko': 'Namo Korean FP32', 'namo-en': 'Namo English FP32',
    'namo-multilingual': 'Namo Multilingual FP32', 'smart-turn': 'Pipecat Smart Turn v3.2',
    'livekit-turn': 'LiveKit Turn Detector', 'laya-multilingual': 'Laya Multilingual',
    'rule-baseline': '한국어 규칙 Baseline',
  };
  const state = {
    active: false, recording: false, evaluating: false, waitingForSpeech: false, previewBusy: false, batchBusy: false,
    questions: [], questionIndex: 0, lap: 1, turns: 0, currentQuestion: null,
    stream: null, recorder: null, chunks: [], audioContext: null, analyser: null,
    questionAudio: null, questionAudioUrl: null,
    animation: 0, timer: 0, startedAt: 0, speechStartedAt: 0, lastVoice: 0,
    speechVersion: 0, lastProbeBody: null, lastDecision: null, turnPayload: null, silenceStartedAt: 0,
    previewModel: null, lastPartialAt: 0, noiseFloor: 0.003,
    calibration: null, lastPitchAt: 0, currentPitch: null, turnId: 0,
    sessionId: '', language: 'ko', selection: { stt: [], jev: [] }, benchmarkQueue: [], lastProbeAudio: null,
    logs: [],
  };

  function currentLanguage() {
    return $('#language button.active')?.dataset.lang || 'ko';
  }

  function addLog(tag, detail, kind = '') {
    const time = new Date().toLocaleTimeString('ko-KR', { hour12: false });
    state.logs.push({ time, tag, detail });
    const row = document.createElement('div');
    row.className = `log-row ${kind}`;
    row.innerHTML = `<span class="log-time">${escapeHtml(time)}</span><span class="log-tag">${escapeHtml(tag)}</span><span class="log-detail">${escapeHtml(detail)}</span>`;
    const logs = $('#logs');
    logs.append(row);
    logs.scrollTop = logs.scrollHeight;
  }

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (char) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    })[char]);
  }

  function updateControls() {
    const label = state.batchBusy ? '모델 비교 중…' : state.active ? '■　테스트 종료' : '▶　테스트 시작';
    startButton.textContent = label;
    recordButton.textContent = label;
    startButton.disabled = state.batchBusy;
    recordButton.disabled = state.batchBusy;
    startButton.classList.toggle('recording', state.active);
    recordButton.classList.toggle('recording', state.active && state.recording);
    $('#led').classList.toggle('on', state.active && (state.recording || state.calibration));
  }

  function getSelections() {
    const selected = $$('input[type="checkbox"][value]:checked:not(:disabled)').map((input) => input.value);
    return {
      stt: selected.filter((id) => speechIds.includes(id)),
      jev: selected.filter((id) => !speechIds.includes(id)),
    };
  }

  async function startTest() {
    if (state.active || state.batchBusy) return;
    const selected = getSelections();
    if (!selected.stt.length) {
      addLog('설정 오류', '비교할 STT 모델을 하나 이상 선택해 주세요.', 'warn');
      return;
    }
    try {
      const response = await fetch('/api/stt-benchmark/questions');
      const body = await response.json();
      if (!response.ok || !body.questions?.length) throw new Error('테스트 질문 목록을 불러오지 못했습니다.');
      state.questions = body.questions;
      await choosePreviewModel();
      state.acousticProfile = null;
      state.noiseFloor = 0.003;
      state.lastPitchAt = 0;
      state.currentPitch = null;
      state.questionIndex = 0;
      state.lap = 1;
      state.turns = 0;
      state.benchmarkQueue = [];
      state.sessionId = crypto.randomUUID ? crypto.randomUUID() : `bench-${Date.now()}`;
      state.language = currentLanguage();
      state.selection = selected;
      state.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      state.audioContext = new (window.AudioContext || window.webkitAudioContext)();
      const source = state.audioContext.createMediaStreamSource(state.stream);
      state.analyser = state.audioContext.createAnalyser();
      state.analyser.fftSize = 2048;
      source.connect(state.analyser);
      state.active = true;
      updateControls();
      addLog('테스트 시작', `주변 소음·화자 음성 보정 후 질문 ${state.questions.length}개 진행 · 실시간 JEV ${selected.jev.length ? selected.jev.join(', ') : '선택 모델 없음(규칙만 사용)'}`, 'good');
      startCalibration();
    } catch (error) {
      addLog('시작 오류', error.message || '마이크 권한을 확인해 주세요.', 'warn');
      $('#liveStatus').textContent = '테스트 시작 실패';
      await stopTest(false);
    }
  }

  async function choosePreviewModel() {
    const response = await fetch('/api/stt-benchmark/models');
    const body = await response.json();
    const installed = body.local_models || {};
    const priorities = currentLanguage() === 'ko'
      ? ['zipformer-ko', 'faster-whisper', 'sensevoice']
      : ['sensevoice', 'faster-whisper'];
    state.previewModel = priorities.find((model) => installed[model]) || null;
    if (!state.previewModel) throw new Error('실시간 STT용 로컬 모델을 찾지 못했습니다. 모델 설치 상태를 확인해 주세요.');
  }

  function questionText(question) {
    return currentLanguage() === 'en' ? question.question_en : question.question_ko;
  }

  async function previewQuestionVoice() {
    if (state.active || state.batchBusy) return;
    const button = $('#previewTtsBtn');
    button.disabled = true;
    try {
      let question = state.questions[state.questionIndex];
      if (!question) {
        const response = await fetch('/api/stt-benchmark/questions');
        const body = await response.json();
        if (!response.ok || !body.questions?.length) throw new Error('질문 목록을 불러오지 못했습니다.');
        state.questions = body.questions;
        question = body.questions[0];
      }
      const isEnglish = currentLanguage() === 'en';
      const prompt = questionText(question);
      const form = new FormData();
      form.append('text', prompt);
      form.append('language', isEnglish ? 'en' : 'ko');
      $('#questionText').textContent = prompt;
      $('#questionNote').textContent = isEnglish ? 'Preparing a natural AI voice…' : '자연스러운 질문 음성을 준비하고 있습니다…';
      const response = await fetch('/api/stt-benchmark/question-audio', { method: 'POST', body: form });
      if (!response.ok) throw new Error(await response.text());
      const url = URL.createObjectURL(await response.blob());
      const audio = new Audio(url);
      await audio.play();
      await new Promise((resolve, reject) => {
        audio.onended = resolve;
        audio.onerror = () => reject(new Error('미리듣기 재생에 실패했습니다.'));
      });
      $('#questionNote').textContent = isEnglish ? 'Natural AI voice preview finished.' : '미리듣기를 마쳤습니다. 목소리가 괜찮으면 테스트를 시작하세요.';
      URL.revokeObjectURL(url);
    } catch (error) {
      $('#questionNote').textContent = `음성 미리듣기 실패: ${error.message}`;
      addLog('질문 TTS 미리듣기 오류', error.message || '음성 생성 또는 재생에 실패했습니다.', 'warn');
    } finally {
      button.disabled = false;
    }
  }

  async function playQuestion() {
    if (!state.active) return;
    const question = state.questions[state.questionIndex];
    state.currentQuestion = question;
    const isEnglish = currentLanguage() === 'en';
    const prompt = questionText(question);
    const jurorNames = { business: '사업 심사위원', technical: '기술 심사위원', operations: '운영 심사위원' };
    const juror = isEnglish ? ({ business: 'Business juror', technical: 'Technical juror', operations: 'Operations juror' }[question.juror] || 'Juror') : (jurorNames[question.juror] || '심사위원');
    $('#questionMeta').textContent = `${isEnglish ? 'Round' : '라운드'} ${state.lap} · ${isEnglish ? 'Question' : '질문'} ${state.questionIndex + 1}/${state.questions.length} · ${juror}`;
    $('#questionText').textContent = prompt;
    $('#questionNote').textContent = isEnglish ? 'A natural AI voice reads the question; the microphone opens automatically afterward.' : '자연스러운 AI 음성으로 질문을 읽고, 끝나면 마이크가 자동으로 열립니다.';
    $('#expected').value = isEnglish ? '' : question.answer;
    $('#liveStatus').textContent = isEnglish ? 'Question playback' : '질문 읽는 중';
    $('#micState').textContent = isEnglish ? 'Microphone waiting' : '마이크 대기';
    addLog('다음 질문', `Q${question.index + 1} · ${prompt}`);

    const beginAfterPlayback = () => {
      if (!state.active) return;
      if (state.questionAudioUrl) URL.revokeObjectURL(state.questionAudioUrl);
      state.questionAudioUrl = null;
      state.questionAudio = null;
      window.setTimeout(beginTurn, 350);
    };
    if (state.questionAudio) state.questionAudio.pause();
    if (state.questionAudioUrl) URL.revokeObjectURL(state.questionAudioUrl);
    try {
      const form = new FormData();
      form.append('text', prompt);
      form.append('language', isEnglish ? 'en' : 'ko');
      $('#questionNote').textContent = isEnglish ? 'Preparing the natural AI voice…' : '자연스러운 질문 음성을 준비하고 있습니다…';
      const response = await fetch('/api/stt-benchmark/question-audio', { method: 'POST', body: form });
      if (!response.ok) throw new Error(await response.text());
      if (!state.active) return;
      const audio = await response.blob();
      state.questionAudioUrl = URL.createObjectURL(audio);
      state.questionAudio = new Audio(state.questionAudioUrl);
      state.questionAudio.onended = beginAfterPlayback;
      state.questionAudio.onerror = () => fallbackQuestionVoice(prompt, isEnglish, beginAfterPlayback);
      $('#questionNote').textContent = isEnglish ? 'Natural AI voice · microphone opens after playback.' : '자연스러운 AI 음성 · 재생이 끝나면 마이크가 열립니다.';
      addLog('질문 TTS', 'OpenAI 자연스러운 음성으로 질문을 읽습니다. 질문 문장만 TTS 서비스로 전송됩니다.');
      await state.questionAudio.play();
    } catch (error) {
      addLog('질문 TTS 대체', `자연스러운 음성 연결 실패 · 브라우저 음성으로 이어갑니다: ${error.message}`, 'warn');
      fallbackQuestionVoice(prompt, isEnglish, beginAfterPlayback);
    }
  }

  function fallbackQuestionVoice(prompt, isEnglish, onDone) {
    if (!state.active) return;
    if (!('speechSynthesis' in window) || !window.SpeechSynthesisUtterance) {
      addLog('음성 안내', '브라우저 음성 재생을 사용할 수 없어 1초 뒤 듣기를 시작합니다.', 'warn');
      window.setTimeout(onDone, 1000);
      return;
    }
    const utterance = new SpeechSynthesisUtterance(prompt);
    utterance.lang = isEnglish ? 'en-US' : 'ko-KR';
    utterance.rate = 0.92;
    const voices = window.speechSynthesis.getVoices();
    const voice = voices.find((item) => item.lang.toLowerCase().startsWith(isEnglish ? 'en' : 'ko'));
    if (voice) utterance.voice = voice;
    utterance.onend = onDone;
    utterance.onerror = onDone;
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(utterance);
  }

  function beginTurn() {
    if (!state.active || !state.stream) return;
    state.turnId += 1;
    state.chunks = [];
    state.evaluating = false;
    state.waitingForSpeech = false;
    state.previewBusy = false;
    state.lastProbeBody = null;
    state.lastDecision = null;
    state.speechStartedAt = 0;
    state.lastVoice = 0;
    state.lastPartialAt = 0;
    state.speechVersion = 0;
    state.speechOn = false;
    state.silenceDetected = false;
    state.silenceLogged = false;
    state.silenceStartedAt = 0;
    state.ambientNoiseReported = false;
    state.manualCompleting = false;
    state.turnPayload = null;
    const mime = ['audio/webm;codecs=opus', 'audio/mp4', 'audio/webm'].find((value) => MediaRecorder.isTypeSupported(value));
    state.recorder = new MediaRecorder(state.stream, mime ? { mimeType: mime } : undefined);
    state.recorder.ondataavailable = (event) => { if (event.data.size) state.chunks.push(event.data); };
    state.recorder.onstop = onTurnStopped;
    state.recorder.start(250);
    state.recording = true;
    state.startedAt = Date.now();
    $('#liveStatus').textContent = '질문에 답해 주세요';
    $('#micState').textContent = '마이크 사용 중';
    $('#recordHint').textContent = '답변을 마치고 잠시 멈추면 JEV가 종료 여부를 판단합니다. 계속 말하면 그대로 이어서 들을게요.';
    $('#partialText').textContent = '말하는 동안 전사 결과가 여기에 갱신됩니다.';
    $('#partialStatus').textContent = `${modelNames[state.previewModel] || state.previewModel} 준비됨`;
    $('#speechState').textContent = '발화 대기';
    $('#silence').parentElement.querySelector('span').textContent = '무음 시간';
    $('#silence').textContent = '0.0s';
    $('#forceCompleteBtn').hidden = false;
    $('#forceCompleteBtn').disabled = false;
    $('#speechPill').textContent = '발화 감지 대기';
    $('#pausePill').textContent = '침묵 구간 감지 대기';
    $('#pausePill').classList.remove('active');
    updateControls();
    state.timer = window.setInterval(() => {
      const seconds = Math.floor((Date.now() - state.startedAt) / 1000);
      $('#timer').textContent = `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
    }, 200);
    addLog('마이크 열림', `Q${state.currentQuestion.index + 1} 답변 녹음 시작 · ${state.recorder.mimeType || 'audio'}`, 'good');
    monitor();
  }

  function quantile(values, fraction) {
    if (!values.length) return null;
    const sorted = [...values].sort((a, b) => a - b);
    return sorted[Math.min(sorted.length - 1, Math.floor((sorted.length - 1) * fraction))];
  }

  function estimatePitch(samples, sampleRate) {
    // Downsample the 2048-frame analyser window before autocorrelation.
    const signal = [];
    for (let i = 0; i < samples.length; i += 2) signal.push(samples[i]);
    const rate = sampleRate / 2;
    const minLag = Math.floor(rate / 350);
    const maxLag = Math.min(Math.floor(rate / 75), signal.length - 2);
    let bestLag = 0;
    let best = 0;
    for (let lag = minLag; lag <= maxLag; lag += 1) {
      let cross = 0;
      let left = 0;
      let right = 0;
      for (let i = 0; i < signal.length - lag; i += 1) {
        const a = signal[i];
        const b = signal[i + lag];
        cross += a * b;
        left += a * a;
        right += b * b;
      }
      const score = cross / Math.sqrt((left * right) || 1);
      if (score > best) { best = score; bestLag = lag; }
    }
    return best >= 0.52 && bestLag ? { hz: rate / bestLag, confidence: best } : null;
  }

  function setCalibrationDisplay(stage, detail, sentence = '') {
    $('#questionMeta').textContent = stage === 'ambient' ? '시작 보정 · 주변 소음 측정' : '시작 보정 · 화자 음성 측정';
    $('#questionText').textContent = sentence || detail;
    $('#questionNote').textContent = detail;
    $('#previewTtsBtn').hidden = true;
    $('#liveStatus').textContent = stage === 'ambient' ? '주변 소리 듣는 중' : '기준 문장을 읽어 주세요';
    $('#micState').textContent = '보정 중 · 음성은 저장하지 않음';
    $('#recordHint').textContent = stage === 'ambient'
      ? '잠시 말하지 말고 주변 소리를 그대로 두세요. 5초 동안 음량과 반복적인 소음을 측정합니다.'
      : '화면의 기준 문장을 5초 안에 평소 목소리로 읽어 주세요. 먼저 읽기를 마치면 일찍 다음 질문으로 넘어갑니다.';
    $('#speechState').textContent = stage === 'ambient' ? '주변 소음 측정' : '화자 음성 측정';
    $('#speechPill').textContent = stage === 'ambient' ? '주변 소음 샘플 수집' : '기준 음성 샘플 수집';
    $('#silence').parentElement.querySelector('span').textContent = stage === 'ambient' ? '소음 측정 남은 시간' : '화자 보정 남은 시간';
    $('#partialStatus').textContent = '시작 보정 단계';
    $('#partialText').textContent = stage === 'ambient'
      ? '주변 소음을 측정하고 있습니다. 잠시 조용히 있어 주세요.'
      : '기준 문장을 읽으면 피치와 음량 범위를 측정합니다. 보정 음성은 전사하거나 저장하지 않습니다.';
  }

  function startCalibration() {
    const sentence = currentLanguage() === 'en'
      ? 'Hello, I will calmly explain the proposal and answer your questions.'
      : '안녕하세요. 제가 준비한 제안 내용을 차분히 말씀드리겠습니다.';
    state.calibration = {
      stage: 'ambient', startedAt: performance.now(), noiseRms: [], noisePitches: [],
      voiceRms: [], voicePitches: [], sentence, voiceStarted: false, lastVoiceAt: 0,
    };
    setCalibrationDisplay('ambient', '5초 동안 주변 소음을 먼저 듣습니다. 이 단계에서는 말하지 말아 주세요.');
    addLog('주변 소음 보정 시작', '5초간 RMS 음량과 주기적 소음의 피치를 측정합니다.');
    monitorCalibration();
  }

  function monitorCalibration() {
    if (!state.active || !state.calibration || !state.analyser) return;
    const calibration = state.calibration;
    const buffer = new Uint8Array(state.analyser.fftSize);
    state.analyser.getByteTimeDomainData(buffer);
    const samples = Float32Array.from(buffer, (value) => (value - 128) / 128);
    let sum = 0;
    for (const sample of samples) sum += sample * sample;
    const rms = Math.sqrt(sum / samples.length);
    const now = performance.now();
    if (now - state.lastPitchAt >= 100) {
      state.currentPitch = estimatePitch(samples, state.audioContext.sampleRate);
      state.lastPitchAt = now;
    }
    $('#rms').textContent = rms.toFixed(3);
    $('#pitch').textContent = state.currentPitch ? `${state.currentPitch.hz.toFixed(0)} Hz` : '—';
    const elapsed = (now - calibration.startedAt) / 1000;
    if (calibration.stage === 'ambient') {
      $('#voiceThreshold').textContent = '측정 중';
      calibration.noiseRms.push(rms);
      if (state.currentPitch) calibration.noisePitches.push(state.currentPitch.hz);
      $('#silence').textContent = `${Math.max(0, 5 - elapsed).toFixed(1)}s`;
      if (elapsed >= 5) {
        calibration.noiseRmsValue = quantile(calibration.noiseRms, 0.5) || 0.003;
        calibration.noisePitch = calibration.noisePitches.length >= 4 ? quantile(calibration.noisePitches, 0.5) : null;
        calibration.stage = 'voice';
        calibration.startedAt = now;
        setCalibrationDisplay('voice', '5초 안에 기준 문장을 평소 목소리로 읽어 주세요.', calibration.sentence);
        addLog('주변 소음 측정 완료', `중앙 RMS ${calibration.noiseRmsValue.toFixed(3)} · 소음 피치 ${calibration.noisePitch ? `${calibration.noisePitch.toFixed(0)} Hz` : '뚜렷한 주기음 없음'} · 이제 기준 문장을 읽어 화자 음역을 측정합니다.`);
      }
    } else {
      const onsetThreshold = Math.max(0.006, calibration.noiseRmsValue * 1.16);
      $('#voiceThreshold').textContent = onsetThreshold.toFixed(3);
      const pitch = state.currentPitch;
      const tonalVoice = pitch?.confidence >= 0.57 && rms > Math.max(0.004, calibration.noiseRmsValue * 1.04)
        && (!calibration.noisePitch || Math.abs(pitch.hz - calibration.noisePitch) > 13 || rms > calibration.noiseRmsValue * 1.35);
      const voiced = rms > onsetThreshold || tonalVoice;
      if (voiced) {
        calibration.voiceStarted = true;
        calibration.lastVoiceAt = now;
        calibration.voiceRms.push(rms);
        if (pitch?.confidence >= 0.52) calibration.voicePitches.push(pitch.hz);
        $('#speechState').textContent = '기준 음성 감지';
      } else if (calibration.voiceStarted) {
        if (now - calibration.lastVoiceAt >= 1600 && calibration.voiceRms.length >= 20) {
          finishCalibration('문장 읽기와 잠깐의 멈춤 감지');
          return;
        }
      }
      const voiceElapsed = now - calibration.startedAt;
      $('#silence').textContent = `${Math.max(0, 5 - voiceElapsed / 1000).toFixed(1)}s`;
      if (voiceElapsed >= 5000) {
        const reason = calibration.voiceStarted ? '화자 보정 5초 제한 종료' : '5초 동안 기준 음성 미감지';
        addLog(calibration.voiceStarted ? '화자 보정 시간 종료' : '화자 음성 미감지', calibration.voiceStarted
          ? '5초 제한에 도달해 현재까지 수집한 피치·음량으로 보정을 마칩니다.'
          : '5초 안에 기준 음성이 감지되지 않아 주변 소음 기준의 RMS 방식으로 질문을 시작합니다.', calibration.voiceStarted ? '' : 'warn');
        finishCalibration(reason);
        return;
      }
    }
    state.animation = requestAnimationFrame(monitorCalibration);
  }

  async function finishCalibration(reason = '보정 완료') {
    const calibration = state.calibration;
    if (!calibration || !state.active) return;
    const lower = quantile(calibration.voicePitches, 0.1);
    const upper = quantile(calibration.voicePitches, 0.9);
    const validPitchRange = calibration.voicePitches.length >= 5 && lower && upper;
    state.acousticProfile = {
      noiseRms: calibration.noiseRmsValue,
      noisePitch: calibration.noisePitch,
      speakerPitchLow: validPitchRange ? Math.max(65, lower - 22) : null,
      speakerPitchHigh: validPitchRange ? Math.min(420, upper + 22) : null,
      speakerRms: quantile(calibration.voiceRms, 0.25),
    };
    const profile = state.acousticProfile;
    const threshold = Math.max(0.006, profile.noiseRms * 1.5);
    addLog('음향 보정 완료', `${reason} · 주변 RMS ${profile.noiseRms.toFixed(3)} · 시작 임계값 ${threshold.toFixed(3)} · 화자 피치 ${profile.speakerPitchLow && profile.speakerPitchHigh ? `${profile.speakerPitchLow.toFixed(0)}–${profile.speakerPitchHigh.toFixed(0)} Hz` : '신뢰도 낮음, 음량 중심'} · 소음 피치 ${profile.noisePitch ? `${profile.noisePitch.toFixed(0)} Hz` : '없음'} · 피치는 발화 확인 보조 신호로 사용합니다.`, 'good');
    state.calibration = null;
    $('#previewTtsBtn').hidden = false;
    $('#questionNote').textContent = '보정을 마쳤습니다. 화자 음역과 주변 소음에 맞춘 발화 감지를 시작합니다.';
    $('#liveStatus').textContent = '첫 질문 준비';
    $('#micState').textContent = '보정 완료';
    $('#recordHint').textContent = '보정 결과를 적용해 질문을 진행합니다. 보정 음성은 저장하지 않았습니다.';
    await playQuestion();
  }

  function monitor() {
    if (!state.recording) return;
    const buffer = new Uint8Array(state.analyser.fftSize);
    state.analyser.getByteTimeDomainData(buffer);
    let sum = 0;
    for (const value of buffer) {
      const sample = (value - 128) / 128;
      sum += sample * sample;
    }
    const rms = Math.sqrt(sum / buffer.length);
    const now = Date.now();
    if (!state.acousticProfile && !state.speechOn && rms < 0.04) {
      state.noiseFloor = Math.min(0.012, state.noiseFloor * 0.96 + rms * 0.04);
    }
    if (now - state.lastPitchAt >= 100) {
      state.currentPitch = estimatePitch(Float32Array.from(buffer, (value) => (value - 128) / 128), state.audioContext.sampleRate);
      state.lastPitchAt = now;
    }
    const profile = state.acousticProfile;
    const voiceThreshold = profile
      ? Math.min(0.06, Math.max(0.006, profile.noiseRms * 1.5))
      : Math.min(0.025, Math.max(0.008, state.noiseFloor * 2.8));
    const pitch = state.currentPitch;
    const pitchMatchesSpeaker = profile?.speakerPitchLow && profile?.speakerPitchHigh
      && pitch?.confidence >= 0.57 && pitch.hz >= profile.speakerPitchLow && pitch.hz <= profile.speakerPitchHigh;
    const pitchNearAmbientNoise = Boolean(profile?.noisePitch && pitch?.confidence >= 0.57
      && Math.abs(pitch.hz - profile.noisePitch) <= 13);
    const pitchSeparatesNoise = !pitchNearAmbientNoise
      || rms > profile.noiseRms * 1.35;
    const pitchSupportsVoice = Boolean(pitchMatchesSpeaker && pitchSeparatesNoise);
    const ambientToneOnly = Boolean(pitchNearAmbientNoise && rms < profile.noiseRms * 1.7);
    const energySupportsVoice = rms > voiceThreshold && !ambientToneOnly;
    const voiced = energySupportsVoice || (pitchSupportsVoice && rms > Math.max(0.004, (profile?.noiseRms || 0) * 1.06));
    if (ambientToneOnly && !state.ambientNoiseReported) {
      addLog('주변 소음 억제', `입력 피치 ${pitch.hz.toFixed(0)} Hz가 보정된 소음 피치 ${profile.noisePitch.toFixed(0)} Hz와 겹쳐 음량만으로 발화를 시작하지 않습니다.`, 'warn');
      state.ambientNoiseReported = true;
    }
    $('#rms').textContent = rms.toFixed(3);
    $('#pitch').textContent = pitch ? `${pitch.hz.toFixed(0)} Hz` : '—';
    $('#voiceThreshold').textContent = voiceThreshold.toFixed(3);
    const bars = $$('#wave i');
    const amplitude = Math.min(1, rms * 16);
    for (const bar of bars) {
      bar.style.height = `${3 + Math.random() * (4 + amplitude * 24)}px`;
      bar.style.background = voiced ? '#9270ff' : '';
    }
    if (voiced) {
      state.lastVoice = now;
      if (!state.speechOn || state.silenceDetected) {
        const resumed = state.speechOn && state.silenceDetected;
        state.speechOn = true;
        state.speechStartedAt = now;
        state.speechVersion += 1;
        state.waitingForSpeech = false;
        state.silenceDetected = false;
        state.silenceLogged = false;
        state.lastProbeBody = null;
        state.lastDecision = null;
        $('#speechState').textContent = '발화';
        $('#speechPill').textContent = '발화 감지';
        $('#speechPill').classList.add('active');
        $('#pausePill').classList.remove('active');
        $('#liveStatus').textContent = '답변 듣는 중';
        const evidence = pitchSupportsVoice ? ` · 화자 피치 ${pitch.hz.toFixed(0)} Hz 일치` : '';
        addLog(resumed ? '발화 재개' : '발화 감지', `RMS ${rms.toFixed(3)} · 임계값 ${voiceThreshold.toFixed(3)}${evidence}`, 'good');
      }
      if (!state.evaluating && !state.previewBusy && now - state.speechStartedAt >= 1700 && now - state.lastPartialAt >= 2200) {
        previewTranscription();
      }
    } else if (state.speechOn) {
      if (!state.silenceDetected) state.silenceStartedAt = performance.now();
      state.silenceDetected = true;
      const quiet = (now - state.lastVoice) / 1000;
      $('#silence').textContent = `${quiet.toFixed(1)}s`;
      if (!state.silenceLogged) {
        state.silenceLogged = true;
        addLog('침묵 확인', `RMS ${rms.toFixed(3)} · 임계값 ${voiceThreshold.toFixed(3)}${pitchSupportsVoice ? ` · 화자 피치 ${pitch.hz.toFixed(0)} Hz 감지` : ' · 화자 피치 범위 신호 없음'} 상태가 0.9초 지속되어 빠른 JEV 판정을 요청합니다.`, 'warn');
      }
      if (quiet >= 0.9 && !state.evaluating && !state.waitingForSpeech && now - state.speechStartedAt > 350) {
        probeTurn();
      }
      if (state.waitingForSpeech && state.lastProbeBody && quiet >= 3.5) {
        const fallback = { ...state.lastProbeBody, turn_decision: { ...(state.lastDecision || {}), choice: 'complete', controller: 'silence-safety', reason: '발화 종료 후 3.5초 동안 새 발화가 없어 안전 타임아웃으로 턴을 마쳤습니다.' } };
        addLog('안전 타임아웃', '발화 종료 후 3.5초간 새 발화가 없어 다음 질문으로 넘어갑니다.', 'warn');
        closeTurn(fallback);
      }
    } else {
      $('#silence').textContent = '0.0s';
    }
    state.animation = requestAnimationFrame(monitor);
  }

  async function probeTurn() {
    if (!state.recording || state.evaluating || state.previewBusy || state.manualCompleting) return;
    const capturedTurnId = state.turnId;
    state.evaluating = true;
    state.waitingForSpeech = true;
    $('#liveStatus').textContent = '무음 감지 · STT/JEV 판정 중';
    $('#partialStatus').textContent = '턴 종료 후보 확인 중';
    const capturedSpeechVersion = state.speechVersion;
    const type = state.recorder.mimeType || 'audio/webm';
    try {
      state.recorder.requestData();
      await new Promise((resolve) => window.setTimeout(resolve, 280));
      if (!state.recording || state.manualCompleting || capturedTurnId !== state.turnId || capturedSpeechVersion !== state.speechVersion) {
        state.evaluating = false;
        state.waitingForSpeech = false;
        addLog('판정 갱신', '분석 도중 새 발화가 시작되어 이전 판정을 버립니다.');
        return;
      }
      const audio = new Blob([...state.chunks], { type });
      if (!audio.size) throw new Error('분석할 오디오가 비어 있습니다.');
      addLog('턴 종료 확인', `침묵 ${((Date.now() - state.lastVoice) / 1000).toFixed(1)}초 · 로컬 STT + 선택 JEV 후보 ${state.selection.jev.length}종`);
      const form = new FormData();
      const extension = type.includes('mp4') ? 'mp4' : type.includes('ogg') ? 'ogg' : 'webm';
      form.append('audio', audio, `answer.${extension}`);
      form.append('language', currentLanguage());
      form.append('selected_jev_models', state.selection.jev.join(','));
      addLog('실시간 JEV 호출', `${state.selection.jev.length ? state.selection.jev.join(', ') : '선택 모델 없음'} · Smart Turn에는 오디오, 텍스트 JEV에는 로컬 STT 전사문을 전달합니다.`);
      const response = await fetch('/api/stt-benchmark/turn-decision', { method: 'POST', body: form });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || '빠른 STT/JEV 요청에 실패했습니다.');
      if (!state.recording || state.manualCompleting || capturedTurnId !== state.turnId) return;
      if (capturedSpeechVersion !== state.speechVersion) {
        state.evaluating = false;
        state.waitingForSpeech = false;
        addLog('판정 갱신', '분석 도중 새 발화가 시작되어 이전 판정을 버립니다.');
        return;
      }
      body.response_seconds = state.silenceStartedAt
        ? Number(((performance.now() - state.silenceStartedAt) / 1000).toFixed(3)) : null;
      state.lastProbeBody = body;
      state.lastProbeAudio = audio;
      state.lastDecision = body.turn_decision || { choice: 'undetermined', reason: '턴 판정 결과가 없습니다.' };
      renderResults(body);
      const decision = state.lastDecision;
      addLog('JEV 턴 판정', `${decision.controller || 'JEV'} → ${decision.choice} · 무음 시작 후 ${body.response_seconds ?? '—'}초 · ${decision.reason}`, decision.choice === 'complete' || decision.choice === 'clarification' ? 'good' : 'warn');
      if (decision.choice === 'complete' || decision.choice === 'clarification') {
        closeTurn(body, audio);
      } else {
        state.evaluating = false;
        state.waitingForSpeech = true;
        $('#liveStatus').textContent = decision.choice === 'continuing' ? '계속 발화 대기' : '판정 보류 · 계속 듣는 중';
        $('#recordHint').textContent = 'JEV가 아직 종료를 확정하지 않았습니다. 이어서 말하거나, 발화 종료 후 3.5초 동안 새 발화가 없으면 다음 질문으로 넘어갑니다.';
      }
    } catch (error) {
      if (state.manualCompleting || capturedTurnId !== state.turnId) return;
      state.evaluating = false;
      state.waitingForSpeech = true;
      $('#liveStatus').textContent = '판정 오류 · 계속 듣는 중';
      $('#recordHint').textContent = `빠른 JEV 요청을 완료하지 못했습니다: ${error.message}. 말을 이어가면 다시 확인합니다.`;
      addLog('판정 오류', error.message || 'STT/JEV 요청에 실패했습니다.', 'warn');
    }
  }

  async function previewTranscription() {
    if (!state.recording || state.previewBusy || state.manualCompleting || !state.previewModel) return;
    const capturedTurnId = state.turnId;
    state.previewBusy = true;
    state.lastPartialAt = Date.now();
    const capturedSpeechVersion = state.speechVersion;
    const recorder = state.recorder;
    const type = recorder.mimeType || 'audio/webm';
    $('#partialStatus').textContent = `부분 전사 중 · ${state.previewModel}`;
    try {
      recorder.requestData();
      await new Promise((resolve) => window.setTimeout(resolve, 260));
      if (!state.recording || state.manualCompleting || capturedTurnId !== state.turnId || capturedSpeechVersion !== state.speechVersion) return;
      const audio = new Blob([...state.chunks], { type });
      const form = new FormData();
      const extension = type.includes('mp4') ? 'mp4' : type.includes('ogg') ? 'ogg' : 'webm';
      form.append('audio', audio, `partial.${extension}`);
      form.append('language', currentLanguage());
      form.append('model', state.previewModel);
      const response = await fetch('/api/stt-benchmark/partial', { method: 'POST', body: form });
      const body = await response.json();
      if (!response.ok) throw new Error(body.error || '실시간 전사 요청에 실패했습니다.');
      if (!state.recording || state.manualCompleting || capturedTurnId !== state.turnId || capturedSpeechVersion !== state.speechVersion) return;
      $('#partialText').textContent = body.text || '음성을 인식 중입니다…';
      $('#partialStatus').textContent = `${body.model} · ${(body.seconds ?? 0).toFixed(2)}초 · ${new Date().toLocaleTimeString('ko-KR', { hour12: false })}`;
      addLog('실시간 STT', `${body.model} · ${body.seconds}s · “${body.text || '(텍스트 없음)'}”`, 'good');
    } catch (error) {
      if (state.manualCompleting || capturedTurnId !== state.turnId) return;
      $('#partialStatus').textContent = '실시간 전사 오류';
      addLog('실시간 STT 오류', error.message || '부분 전사에 실패했습니다.', 'warn');
    } finally {
      if (capturedTurnId === state.turnId) state.previewBusy = false;
    }
  }

  function closeTurn(body, audio = state.lastProbeAudio) {
    if (!state.recording) return;
    state.recording = false;
    $('#forceCompleteBtn').hidden = true;
    state.turnPayload = { body, audio };
    cancelAnimationFrame(state.animation);
    clearInterval(state.timer);
    $('#liveStatus').textContent = '턴 종료 · 결과 정리 중';
    $('#micState').textContent = '분석 완료';
    $('#recordHint').textContent = '턴 종료 판정이 끝났습니다. 다음 질문을 준비하고 있습니다.';
    updateControls();
    state.recorder.stop();
  }

  function onTurnStopped() {
    if (!state.active) return;
    const payload = state.turnPayload;
    state.turnPayload = null;
    if (!payload) return;
    const body = payload.body;
    const choice = body.turn_decision?.choice;
    if (payload.audio?.size) enqueuePayload(payload);
    if (choice === 'clarification') {
      addLog('질문 재안내', '재질문 판정으로 현재 질문을 다시 읽습니다.');
    } else {
      state.questionIndex += 1;
      if (state.questionIndex >= state.questions.length) {
        void finishTestAndCompare();
        return;
      }
    }
    state.speechOn = false;
    state.silenceLogged = false;
    updateControls();
    window.setTimeout(playQuestion, 450);
  }

  async function finishTestAndCompare() {
    state.active = false;
    state.recording = false;
    cancelAnimationFrame(state.animation);
    clearInterval(state.timer);
    state.stream?.getTracks().forEach((track) => track.stop());
    state.stream = null;
    if (state.audioContext && state.audioContext.state !== 'closed') await state.audioContext.close();
    state.audioContext = null;
    state.analyser = null;
    updateControls();
    addLog('스크립트 완료', `${state.questions.length}개 답변을 모았습니다. 전체 설치 모델 조합을 순차 측정합니다.`, 'good');
    await processBenchmarkQueue();
  }

  function renderResults(body) {
    const results = body.results || [];
    const finalTranscript = results.find((result) => !result.error && result.text)?.text;
    if (finalTranscript) {
      $('#partialText').textContent = finalTranscript;
      $('#partialStatus').textContent = '이번 턴 최종 비교 전사';
    }
    const resultHtml = results.map((result) => {
      const cer = result.cer == null ? '—' : `${(result.cer * 100).toFixed(1)}%`;
      return `<article class="model-result"><div class="result-top"><i class="model-dot" style="background:${result.error ? '#dd596e' : ''}"></i>${escapeHtml(modelNames[result.model] || result.model)}<span class="timing">${result.seconds ?? '—'} s</span></div>${result.error ? `<div class="error">${escapeHtml(result.error)}</div>` : `<div class="transcript">${escapeHtml(result.text || '(인식된 텍스트 없음)')}</div><div class="result-meta"><span>CER ${cer}</span><span>${result.cer == null ? '기준 대본 없음' : '기준 대본 대비 문자 오류율'}</span></div>`}</article>`;
    }).join('');
    $('#sttResults').innerHTML = resultHtml || '<div class="empty">인식 결과가 없습니다.</div>';
    const decision = body.turn_decision || {};
    const choiceLabel = { complete: '발화 완료', continuing: '계속 발화', clarification: '재질문 / 확인', undetermined: '판단 보류' }[decision.choice] || '판단 보류';
    const votes = (decision.votes || []).map((vote) => `<div class="reason">${escapeHtml(jevNames[vote.model] || vote.model)} → ${escapeHtml(vote.choice)}</div>`).join('');
    const perModel = results.flatMap((result) => (result.jev_models || []).map((item) => ({ ...item, stt: result.model })));
    const modelCards = perModel.map((item) => {
      const label = { complete: '발화 완료', continuing: '계속 발화', clarification: '재질문 / 확인', undetermined: '판단 보류' }[item.choice] || item.choice;
      return `<article class="model-result"><div class="result-top">${escapeHtml(jevNames[item.model] || item.model)}<span class="timing">${item.seconds ?? '—'} s</span></div>${item.error ? `<div class="error">${escapeHtml(item.error)}</div>` : `<div class="decision ${escapeHtml(item.choice)}"><div class="decision-name">${escapeHtml(label)}<small>${escapeHtml(item.choice)}</small></div><div class="confidence">${item.confidence ? `${Math.round(item.confidence * 100)}%` : '—'}<small>모델 출력</small></div></div><div class="reason-title">판단 근거</div><div class="reason">${escapeHtml(item.reason || '')}</div>`}</article>`;
    }).join('');
    $('#jevResult').innerHTML = `<div class="model-result"><div class="result-top">자동 턴 제어 <span class="timing">${escapeHtml(decision.controller || 'JEV')}</span></div><div class="decision ${escapeHtml(decision.choice || 'undetermined')}"><div class="decision-name">${choiceLabel}<small>${escapeHtml(decision.choice || 'undetermined')}</small></div></div><div class="reason-title">판정 근거</div><div class="reason">${escapeHtml(decision.reason || '')}</div>${votes}</div>${modelCards}`;
    $('#resultCount').textContent = `${results.filter((result) => !result.error).length}/${results.length}개 STT 응답`;
    for (const result of results) {
      if (result.error) addLog('STT 오류', `${result.model}: ${result.error}`, 'warn');
      else addLog('STT 결과', `${result.model} · ${result.seconds}s · CER ${result.cer == null ? '—' : `${(result.cer * 100).toFixed(1)}%`} · “${result.text}”`, 'good');
      if (result.jev_rule) addLog('규칙 baseline', `${result.jev_rule.choice} · ${result.jev_rule.reason}`, result.jev_rule.choice === 'complete' ? 'good' : 'warn');
      for (const item of result.jev_models || []) addLog(item.error ? 'JEV 오류' : item.model, item.error || `${item.choice} · ${item.reason}`, item.error ? 'warn' : item.choice === 'complete' ? 'good' : 'warn');
    }
  }

  async function processBenchmarkQueue() {
    if (state.batchBusy) return;
    if (!state.benchmarkQueue.length) {
      $('#liveStatus').textContent = '저장할 벤치마크가 없습니다';
      return;
    }
    state.batchBusy = true;
    updateControls();
    const total = state.benchmarkQueue.length;
    let completed = 0;
    while (state.benchmarkQueue.length) {
      const job = state.benchmarkQueue.shift();
      completed += 1;
      $('#liveStatus').textContent = `전체 모델 조합 측정 ${completed}/${total}`;
      $('#recordHint').textContent = `질문 ${job.questionId + 1} · STT ${job.selection.stt.length}종 × JEV ${job.selection.jev.length}종을 차례로 비교합니다.`;
      addLog('조합 측정 시작', `Q${job.questionId + 1} · STT ${job.selection.stt.join(', ')} · JEV ${job.selection.jev.join(', ')}`);
      const form = new FormData();
      const type = job.audio.type || 'audio/webm';
      const extension = type.includes('mp4') ? 'mp4' : type.includes('ogg') ? 'ogg' : 'webm';
      form.append('audio', job.audio, `answer-${job.questionId + 1}.${extension}`);
      form.append('language', job.language);
      form.append('expected_text', job.expectedText);
      form.append('selected_models', job.selection.stt.join(','));
      form.append('selected_jev_models', job.selection.jev.join(','));
      form.append('session_id', state.sessionId);
      form.append('turn_number', String(job.turnNumber));
      form.append('question_id', String(job.questionId));
      form.append('expected_turn', job.expectedTurn);
      form.append('question', job.question);
      form.append('fast_decision', JSON.stringify(job.fastDecision || {}));
      try {
        const response = await fetch('/api/stt-benchmark', { method: 'POST', body: form });
        const body = await response.json();
        if (!response.ok) throw new Error(body.error || '전체 모델 비교에 실패했습니다.');
        renderResults(body);
        addLog(body.saved ? '수치 저장 완료' : '저장 실패', `Q${job.questionId + 1} · ${body.saved ? '전사/지연/JEV 결과 저장' : '결과 파일을 쓰지 못함'}`, body.saved ? 'good' : 'warn');
      } catch (error) {
        addLog('조합 측정 오류', `Q${job.questionId + 1} · ${error.message}`, 'warn');
      }
    }
    try {
      const response = await fetch(`/api/stt-benchmark/report?session_id=${encodeURIComponent(state.sessionId)}`);
      const report = await response.json();
      renderBenchmarkReport(report);
    } catch (error) {
      addLog('요약 오류', error.message || '세션 요약을 가져오지 못했습니다.', 'warn');
    }
    state.batchBusy = false;
    updateControls();
  }

  function renderBenchmarkReport(report) {
    const stt = report.stt_models || [];
    const jev = report.jev_models || [];
    const combinations = report.stt_jev_combinations || [];
    const bestAccuracy = [...jev].filter((row) => row.turn_accuracy != null).sort((a, b) => b.turn_accuracy - a.turn_accuracy || (a.avg_seconds || 0) - (b.avg_seconds || 0))[0];
    const bestStt = stt.find((row) => row.avg_cer != null);
    const fastestStt = [...stt].filter((row) => row.avg_seconds != null).sort((a, b) => a.avg_seconds - b.avg_seconds)[0];
    const fastTurn = report.fast_turn_path || {};
    const sttCards = stt.map((row) => `<article class="model-result"><div class="result-top">${escapeHtml(modelNames[row.model] || row.model)}<span class="timing">평균 ${row.avg_seconds ?? '—'}초</span></div><div class="result-meta"><span>평균 CER ${row.avg_cer == null ? '대본 없음' : `${(row.avg_cer * 100).toFixed(1)}%`}</span><span>정확 일치 ${row.exact_matches}/${row.avg_cer == null ? 0 : row.samples}</span></div></article>`).join('');
    const jevCards = jev.map((row) => `<article class="model-result"><div class="result-top">${escapeHtml(jevNames[row.model] || row.model)}<span class="timing">평균 ${row.avg_seconds ?? '—'}초</span></div><div class="result-meta"><span>턴 정답률 ${row.turn_accuracy == null ? '미측정' : `${(row.turn_accuracy * 100).toFixed(1)}%`}</span><span>${row.labeled_turns}개 판정</span></div></article>`).join('');
    const topCombos = combinations.slice(0, 8).map((row) => `<article class="model-result"><div class="result-top">${escapeHtml(row.model)}<span class="timing">평균 ${row.avg_seconds ?? '—'}초</span></div><div class="result-meta"><span>턴 정답률 ${row.turn_accuracy == null ? '미측정' : `${(row.turn_accuracy * 100).toFixed(1)}%`}</span><span>${row.labeled_turns}개 판정</span></div></article>`).join('');
    $('#resultCount').textContent = `${report.runs}개 발화 저장`;
    $('#sttResults').innerHTML = `<div class="model-result"><b>세션 요약</b><div class="reason">CER 최저: ${bestStt ? `${escapeHtml(modelNames[bestStt.model] || bestStt.model)} · ${(bestStt.avg_cer * 100).toFixed(1)}%` : '기준 대본 없음'}</div><div class="reason">가장 빠름: ${fastestStt ? `${escapeHtml(modelNames[fastestStt.model] || fastestStt.model)} · ${fastestStt.avg_seconds}초` : '미측정'}</div><div class="reason">결과 파일: ${escapeHtml(report.saved_to || '')}</div></div>${sttCards}`;
    $('#jevResult').innerHTML = `<div class="model-result"><b>턴 종료 모델 요약</b><div class="reason">빠른 판정 계산: 평균 ${fastTurn.avg_seconds ?? '—'}초 · 무음 시작부터 응답: 평균 ${fastTurn.avg_after_silence_seconds ?? '—'}초 · 정답률 ${fastTurn.turn_accuracy == null ? '미측정' : `${(fastTurn.turn_accuracy * 100).toFixed(1)}%`}</div><div class="reason">후보 최고 정확도: ${bestAccuracy ? `${escapeHtml(jevNames[bestAccuracy.model] || bestAccuracy.model)} · ${(bestAccuracy.turn_accuracy * 100).toFixed(1)}%` : '미측정'}</div><div class="reason">이번 스크립트의 정답 라벨은 완결 발화입니다. 계속 발화 오판율은 중간 멈춤 시나리오가 필요합니다.</div></div>${jevCards}${topCombos ? `<div class="reason-title">STT × JEV 조합</div>${topCombos}` : ''}`;
    addLog('세션 요약', `${report.runs}개 발화 · CER 최저 ${bestStt?.model || '미측정'} · 가장 빠른 STT ${fastestStt?.model || '미측정'} · 무음 후 응답 ${fastTurn.avg_after_silence_seconds ?? '—'}s · 수치 파일 ${report.saved_to || ''}`, 'good');
    $('#liveStatus').textContent = '측정 완료';
    $('#recordHint').textContent = `세션 ${state.sessionId} 결과 저장 완료 · 다시 테스트하면 새 세션으로 기록합니다.`;
  }

  async function stopTest(logStop = true) {
    if (state.turnPayload?.audio?.size) {
      enqueuePayload(state.turnPayload);
      state.turnPayload = null;
    }
    state.active = false;
    state.recording = false;
    state.evaluating = false;
    state.waitingForSpeech = false;
    state.calibration = null;
    $('#forceCompleteBtn').hidden = true;
    cancelAnimationFrame(state.animation);
    clearInterval(state.timer);
    if ('speechSynthesis' in window) window.speechSynthesis.cancel();
    if (state.questionAudio) state.questionAudio.pause();
    if (state.questionAudioUrl) URL.revokeObjectURL(state.questionAudioUrl);
    state.questionAudio = null;
    state.questionAudioUrl = null;
    if (state.recorder && state.recorder.state !== 'inactive') {
      state.recorder.stop();
    }
    state.stream?.getTracks().forEach((track) => track.stop());
    state.stream = null;
    if (state.audioContext && state.audioContext.state !== 'closed') await state.audioContext.close();
    state.audioContext = null;
    state.analyser = null;
    updateControls();
    $('#liveStatus').textContent = '테스트 종료';
    $('#micState').textContent = '마이크 대기';
    $('#speechState').textContent = '대기';
    $('#recordHint').textContent = '테스트가 종료되었습니다. 다시 시작하면 첫 질문부터 진행합니다.';
    if (logStop) addLog('테스트 종료', `총 ${state.turns}턴 진행`, 'warn');
    if (state.benchmarkQueue.length) await processBenchmarkQueue();
  }

  async function forceCompleteTurn() {
    if (!state.recording || state.manualCompleting) return;
    state.manualCompleting = true;
    state.evaluating = false;
    state.waitingForSpeech = false;
    $('#forceCompleteBtn').disabled = true;
    $('#liveStatus').textContent = '사용자 완료 처리 중';
    $('#recordHint').textContent = '현재 답변을 닫고 다음 질문을 준비합니다.';
    cancelAnimationFrame(state.animation);
    addLog('완료 강제', '사용자가 버튼을 눌러 현재 답변 턴을 종료하고 다음 질문으로 진행합니다.', 'warn');
    try {
      const recorder = state.recorder;
      const type = recorder?.mimeType || 'audio/webm';
      if (recorder?.state === 'recording') {
        recorder.requestData();
        await new Promise((resolve) => window.setTimeout(resolve, 320));
      }
      if (!state.recording) return;
      const audio = new Blob([...state.chunks], { type });
      const body = {
        results: [],
        turn_decision: {
          choice: 'complete', controller: 'manual-force',
          reason: '사용자가 완료 강제 버튼을 눌러 자동 발화 종료 판정을 건너뛰었습니다.',
        },
      };
      closeTurn(body, audio);
    } catch (error) {
      state.manualCompleting = false;
      $('#forceCompleteBtn').disabled = false;
      addLog('완료 강제 실패', error.message || '현재 답변을 종료하지 못했습니다.', 'warn');
    }
  }

  function enqueuePayload(payload) {
    const body = payload.body;
    const question = state.currentQuestion;
    state.turns += 1;
    state.benchmarkQueue.push({
      audio: payload.audio,
      language: state.language,
      expectedText: $('#expected').value || '',
      expectedTurn: question?.expected_turn || 'complete',
      questionId: question?.index ?? state.questionIndex,
      turnNumber: state.turns,
      question: question ? questionText(question) : '',
      selection: state.selection,
      fastDecision: { ...(body.turn_decision || {}), fast_path_seconds: body.fast_path_seconds,
                      response_seconds: body.response_seconds,
                      results: body.results || [] },
    });
    addLog('답변 대기열 저장', `Q${question?.index + 1} · ${state.turns}턴 · 전체 모델 비교 대기 ${state.benchmarkQueue.length}개`, 'good');
  }

  startButton.onclick = () => state.active ? stopTest() : startTest();
  recordButton.onclick = () => state.active ? stopTest() : startTest();
  $('#selectAllModels').onclick = () => {
    const available = $$('input[type="checkbox"][value]:not(:disabled)');
    available.forEach((input) => { input.checked = true; });
    addLog('모델 선택', `현재 언어에서 실행 가능한 STT/JEV ${available.length}개를 선택했습니다.`, 'good');
  };
  $('#previewTtsBtn').onclick = previewQuestionVoice;
  $('#forceCompleteBtn').onclick = forceCompleteTurn;
  $('#copyLog').onclick = async () => {
    try {
      await navigator.clipboard.writeText(state.logs.map((row) => `[${row.time}] ${row.tag} ${row.detail}`).join('\n'));
      addLog('로그 복사', `${state.logs.length}개 로그를 클립보드에 복사했습니다.`, 'good');
    } catch (error) { addLog('복사 실패', error.message, 'warn'); }
  };
  $('#clearLog').onclick = () => { state.logs = []; $('#logs').innerHTML = ''; addLog('로그 초기화', '새 테스트 판단을 기록합니다.'); };
})();
