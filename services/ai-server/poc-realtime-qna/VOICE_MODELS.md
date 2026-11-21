# Local voice model setup

Local voice benchmark dependencies are grouped under the optional `voice-lab` extra.

```bash
uv sync --extra voice-lab
```

Model weights are stored under `models/voice/` and are excluded from Git. Current machine setup
(Apple Silicon, macOS):

| Candidate | Local files / runtime | Status |
|---|---|---|
| Whisper Large v3 Turbo Q4 | Existing MLX CLI and Hugging Face cache | Installed |
| faster-whisper small INT8 | `faster-whisper` + existing Hugging Face cache | Installed |
| SenseVoiceSmall INT8 | `sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/` | Installed |
| Korean Zipformer streaming | `sherpa-onnx-streaming-zipformer-korean-2024-06-16/` | Installed |
| Namo Korean FP32 | `namo-korean/` | Installed; quantized checkpoint omitted because handover evaluation found unstable output |
| Namo English FP32 | `namo-english/` | Installed |
| Namo multilingual FP32 | `namo-multilingual/` | Installed |
| Pipecat Smart Turn v3.2 CPU | `smart-turn/` | Installed |
| LiveKit multilingual turn detector INT8 | `livekit-turn/` | Installed |
| Laya multilingual | `laya-multilingual/` | Installed; `laya==0.4.22` |

The `/stt-benchmark` endpoint can run GPT Transcribe, MLX Whisper, faster-whisper, SenseVoice, and
Korean Zipformer on the same recording. Its optional JEV comparison can run Namo Korean/English/
Multilingual, Pipecat Smart Turn, LiveKit Turn Detector, and Laya alongside the rule baseline.
All listed local STT/JEV candidates are wired to inference adapters. Smart Turn and Laya run in
isolated worker processes because their native audio/ML dependencies can crash the web process on
macOS. Selected STT models run sequentially to limit memory pressure. First-run timings include
model startup/loading where applicable, so compare warm runs separately from cold starts.

API smoke checks with bundled sample audio: MLX Whisper, faster-whisper, SenseVoice, and Korean
Zipformer returned transcripts; all six learned JEV candidates returned decisions in their
language-compatible configurations. This confirms execution wiring only, not relative quality or
turn-end accuracy. Use the benchmark's expected-transcript field and representative Korean/English
recordings before ranking them.
Cloud providers such as Google, Deepgram, Naver CLOVA and Azure remain API integrations and are not
local model downloads.

The weights are several gigabytes and are intentionally not committed. Re-downloads are needed on
another computer. Check each upstream model's license and terms before redistribution or commercial
deployment.

## Continuous Q&A test

Open `/stt-benchmark`, select **전체 설치 STT · JEV 후보 선택**, then press **테스트 시작**.
The page first listens to 5 seconds of room sound, then gives the user up to 5 seconds to read a short
calibration sentence (it can continue early after the sentence and a pause). It estimates the ambient RMS/pitch and the speaker's pitch range before it reads the eight
questions in `data/expected_qna.md` with OpenAI-generated TTS. The calibrated RMS threshold and
speaker-pitch match help detect speech in a noisy room; pitch is supporting evidence and does not
reject speech by itself. Calibration audio is not recorded, transcribed, or sent to a service.
**질문 음성 미리듣기** plays the first question before a run. Only question text is sent to TTS;
recorded answers go to the STT models selected for comparison. The generated speech is an AI voice.
If background noise prevents automatic turn completion, **완료 강제** closes the current answer and
advances to the next question while keeping the captured answer in the comparison queue.
While the user speaks, the page sends local audio prefixes to
Zipformer (Korean) or SenseVoice (English) roughly every 2.2 seconds and replaces the live transcript
preview with the newest result.

After 0.9 seconds of detected silence, the interactive path runs one local STT and every selected
local JEV candidate. Text JEVs receive the local transcript; Smart Turn receives the audio. If
Smart Turn is selected, its audio decision controls the turn; otherwise the selected text JEVs vote
with the Korean rule baseline. Each model's decision/reason and total latency are shown in the live
log. If the controller says `continuing`, listening resumes; if no speech resumes, the flow advances
at 3.5 seconds of total silence. The full selected STT × JEV comparison still runs after the scripted
answers, so the live decision and the cross-model batch results can both be reviewed.

Each completed answer is queued so the full selected STT × JEV comparison can run sequentially
after the eight scripted answers, limiting memory contention and preventing comparison work from
delaying the next question. Every run appends a JSON line to
`results/stt_jev_benchmark_runs.jsonl`; the page then shows per-model CER, inference time, turn
accuracy, and the fastest/most accurate candidates for that session. Results are local to this
machine and are excluded from Git. Korean answers have reference text for CER. English currently
reports timing and JEV results unless an English reference transcript is entered. The scripted
answers are all labeled `complete`, so measuring false completion during a mid-answer pause requires
an additional set of explicitly labeled pause scenarios.

Benchmark prompt TTS uses `BENCHMARK_TTS_MODEL` and `BENCHMARK_TTS_VOICE` from `.env` (defaults:
`gpt-4o-mini-tts` and `marin`). OpenAI documents Korean as supported but says built-in voices are
optimized for English. The current Speech API models are scheduled for deprecation on 2027-01-06;
revisit this POC prompt-speech route before that date.
