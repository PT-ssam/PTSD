# 음성 회차 모델

음성 질의응답(`/internal/ws/sessions`)이 로컬에서 돌리는 모델입니다. 실시간 전사(STT)는 Deepgram Nova-3, 질문 음성(TTS)은 ElevenLabs가 맡습니다. 둘 다 외부 API라 따로 내려받을 것이 없습니다. 아래 모델은 **말이 끝났는지 판단**하는 데 씁니다.

| 모델 | 폴더(`PTSSAM_VOICE_MODELS_DIR` 아래) | 용도 | 필요 |
|---|---|---|---|
| Silero VAD | `silero_vad.onnx` | 무음 감지(턴 끝 후보) | 필수(없으면 세션이 `FileNotFoundError`) |
| Smart Turn v3.2 | `smart-turn/smart-turn-v3.2-cpu.onnx` | 음성으로 턴 종료 판단(별도 프로세스 `src/smart_turn_worker.py`) | 필수(Namo를 못 쓰는 턴의 판정) |
| Namo Turn Detector v1 Korean | `namo-korean/model_quant.onnx`, `tokenizer.json` | 실시간 전사 글자로 턴 종료 판단(Deepgram 사용 시 우선) | 선택(없으면 Smart Turn) |
| SenseVoice (선택) | `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/` | Deepgram 키가 없을 때 대체 STT(`PTSSAM_SESSION_STT=sensevoice`) | 선택 |

- 기본 폴더는 `poc-realtime-qna/models/voice`입니다. Git에는 넣지 않습니다(`.gitignore`). 클러스터에서는 EFS를 `/models/voice`로 붙입니다.
- 런타임 패키지(`sherpa-onnx`, `onnxruntime`, `tokenizers`)는 `uv sync --extra voice-lab`으로 설치합니다.

## 내려받기

`tools/local/up.sh` 또는 `tools/local/run.sh prepare`를 실행하면 `tools/local/voice/`에 자동으로 받습니다. AI 서버만 따로 띄울 때는 아래처럼 받거나, `PTSSAM_VOICE_MODELS_DIR`를 그 폴더로 지정하세요.

```bash
cd services/ai-server/poc-realtime-qna
mkdir -p models/voice/smart-turn models/voice/namo-korean
curl -fL https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx -o models/voice/silero_vad.onnx
curl -fL https://huggingface.co/pipecat-ai/smart-turn-v3/resolve/main/smart-turn-v3.2-cpu.onnx -o models/voice/smart-turn/smart-turn-v3.2-cpu.onnx
curl -fL https://huggingface.co/videosdk-live/Namo-Turn-Detector-v1-Korean/resolve/main/model_quant.onnx -o models/voice/namo-korean/model_quant.onnx
curl -fL https://huggingface.co/videosdk-live/Namo-Turn-Detector-v1-Korean/resolve/main/tokenizer.json -o models/voice/namo-korean/tokenizer.json
```

## 선정 근거

모델 비교 실험(STT 후보 Whisper · SenseVoice · Zipformer · Nova-3, 턴 판정 후보 Namo · Smart Turn · LiveKit · Laya)의 결과는 최종평가 부록 「STT 보고서」와 Drive `9. AI` 폴더에 있습니다. 실험용 벤치마크 화면은 12/04 코드 정리 때 삭제했습니다.
