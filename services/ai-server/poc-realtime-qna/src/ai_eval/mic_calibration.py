"""마이크 보정(음성 회차 시작 때): 주변 소음 → 발화 순서로 재서 발화 턴 판단 기준을 사람·환경마다 맞춘다.

왜: Silero VAD는 "사람 목소리 같은가"만 본다. 카페·사무실처럼 주변 말소리·TV 소리가 있으면 그것도 말로 잡혀서
무음이 이어지지 않고(턴이 안 끝남), 반대로 작게 말하는 사람은 말 끝부분이 무음으로 잘린다. 그래서 회차를 시작할 때
  1) ambient  조용히 있는 2초 동안 소음 크기(dBFS)를 재고
  2) speech   "말해 보세요" 동안 목소리 크기와 높이(피치, Hz)를 잰 뒤
그 사이에 문턱(gate)을 둔다. 회차 동안은 "VAD가 말이라고 하고, 크기가 문턱 이상"일 때만 말로 센다.
주변이 시끄러우면(SNR 낮음) 말 시작을 "이 사람 목소리 높이 범위"인지까지 확인한다(배경 말소리로 턴이 시작되지 않게).

계산(모두 20 ms 프레임 단위)
  noise_db   = 소음 구간 프레임 크기의 90번째 백분위(가끔 나는 큰 소리까지 소음으로 본다)
  speech_db  = 발화 구간에서 소음보다 6 dB 이상 큰 프레임 크기의 중앙값
  snr_db     = speech_db − noise_db
  gate_db    = noise_db + max(6, 0.35 × snr_db), 단 speech_db − 6 을 넘지 않게
               (말을 못 재면 noise_db + 6)
  pitch      = 유성음 프레임 기본 주파수(자기상관, 70~400 Hz)의 중앙값·10~90번째 백분위
  quality    good(SNR ≥ 15) · noisy(8~15) · too_noisy(< 8) · quiet(목소리가 −45 dBFS 미만) · no_speech
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

RATE = 16000
FRAME_MS = 20
AMBIENT_MS = 2000
SPEECH_TARGET_MS = 1500        # 이만큼 말을 들으면 끝낸다
SPEECH_TIMEOUT_MS = 8000       # 말이 없어도 이 시간이 지나면 소음 기준으로만 끝낸다
MIN_GATE_MARGIN_DB = 6.0
GATE_RATIO = 0.35
PITCH_MIN_HZ, PITCH_MAX_HZ = 70.0, 400.0
PITCH_CHECK_SNR_DB = 12.0      # SNR 이 이보다 낮으면 말 시작 때 피치 범위를 확인한다
SILENCE_DB = -90.0

PROMPTS = {
    'ambient': '주변 소음을 확인합니다. 2초 동안 말하지 말고 조용히 기다려 주세요.',
    'speech': '이제 평소 발표하듯 말해 보세요. 예: "안녕하세요, 발표를 시작하겠습니다."',
}


def frame_db(frame: bytes) -> float:
    """16-bit PCM 프레임의 RMS 크기(dBFS). 무음은 −90."""
    import numpy as np
    samples = np.frombuffer(frame, dtype=np.int16).astype(np.float64)
    if samples.size == 0:
        return SILENCE_DB
    rms = math.sqrt(float(np.mean(samples * samples))) / 32768.0
    return max(SILENCE_DB, 20 * math.log10(rms)) if rms > 0 else SILENCE_DB


def frame_pitch(window: bytes) -> float | None:
    """기본 주파수(Hz). 정규화 자기상관이 0.5 미만(무성음·소음)이면 None. 40 ms 창(프레임 2개)을 넣는다."""
    import numpy as np
    x = np.frombuffer(window, dtype=np.int16).astype(np.float64)
    if x.size < int(RATE / PITCH_MIN_HZ) * 2:
        return None
    x = x - x.mean()
    energy = float(np.dot(x, x))
    if energy <= 0:
        return None
    lo, hi = int(RATE / PITCH_MAX_HZ), int(RATE / PITCH_MIN_HZ)
    corr = np.correlate(x, x, mode='full')[x.size - 1:]
    lag = lo + int(np.argmax(corr[lo:hi + 1]))
    if corr[lag] / energy < 0.5:
        return None
    return RATE / lag


def _percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return SILENCE_DB
    index = min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))
    return ordered[index]


@dataclass
class CalibrationResult:
    noise_db: float
    speech_db: float | None
    gate_db: float
    pitch_hz: float | None = None
    pitch_low_hz: float | None = None
    pitch_high_hz: float | None = None
    speech_ms: int = 0

    @property
    def snr_db(self) -> float | None:
        return None if self.speech_db is None else self.speech_db - self.noise_db

    @property
    def quality(self) -> str:
        if self.speech_db is None:
            return 'no_speech'
        if self.speech_db < -45:
            return 'quiet'
        snr = self.snr_db or 0.0
        return 'good' if snr >= 15 else 'noisy' if snr >= 8 else 'too_noisy'

    @property
    def check_pitch(self) -> bool:
        return self.pitch_low_hz is not None and (self.snr_db is None or self.snr_db < PITCH_CHECK_SNR_DB)

    def message(self) -> str:
        return {
            'good': '마이크 상태가 좋습니다.',
            'noisy': '주변 소음이 조금 있습니다. 평소보다 또렷하게 말해 주세요.',
            'too_noisy': '주변이 시끄러워 답변 끝을 잘못 판단할 수 있습니다. 조용한 곳이나 헤드셋을 권합니다.',
            'quiet': '목소리가 작게 들어옵니다. 마이크를 가까이 하거나 조금 크게 말해 주세요.',
            'no_speech': '목소리를 확인하지 못해 주변 소음 기준으로만 맞췄습니다.',
        }[self.quality]

    def data(self) -> dict:
        def r(v):
            return None if v is None else round(v, 1)
        return {'noiseDb': r(self.noise_db), 'speechDb': r(self.speech_db), 'snrDb': r(self.snr_db),
                'gateDb': r(self.gate_db), 'pitchHz': r(self.pitch_hz),
                'pitchRangeHz': None if self.pitch_low_hz is None else [r(self.pitch_low_hz), r(self.pitch_high_hz)],
                'speechMs': self.speech_ms, 'quality': self.quality, 'message': self.message()}


def compute(noise: list[float], speech: list[float], pitches: list[float]) -> CalibrationResult:
    noise_db = _percentile(noise, 0.9) if noise else SILENCE_DB
    voiced = [db for db in speech if db >= noise_db + MIN_GATE_MARGIN_DB]
    if not voiced:
        return CalibrationResult(noise_db=noise_db, speech_db=None, gate_db=noise_db + MIN_GATE_MARGIN_DB)
    speech_db = _percentile(voiced, 0.5)
    snr = speech_db - noise_db
    gate = min(noise_db + max(MIN_GATE_MARGIN_DB, GATE_RATIO * snr), speech_db - MIN_GATE_MARGIN_DB)
    gate = max(gate, noise_db + 3.0)
    result = CalibrationResult(noise_db=noise_db, speech_db=speech_db, gate_db=gate, speech_ms=len(voiced) * FRAME_MS)
    if len(pitches) >= 5:
        result.pitch_hz = _percentile(pitches, 0.5)
        result.pitch_low_hz = _percentile(pitches, 0.1)
        result.pitch_high_hz = _percentile(pitches, 0.9)
    return result


@dataclass
class Calibrator:
    """프레임을 받아 소음 → 발화 순서로 잰다. feed()가 다음 단계 이름('speech' · 'done')을 돌려주면 단계가 바뀐 것."""
    ambient_ms: int = AMBIENT_MS
    speech_target_ms: int = SPEECH_TARGET_MS
    speech_timeout_ms: int = SPEECH_TIMEOUT_MS
    stage: str = 'ambient'
    noise: list[float] = field(default_factory=list)
    speech: list[float] = field(default_factory=list)
    pitches: list[float] = field(default_factory=list)
    _elapsed_ms: int = 0
    _prev: bytes = b''

    def feed(self, frame: bytes, vad_speech: bool) -> str | None:
        if self.stage == 'done':
            return None
        db = frame_db(frame)
        self._elapsed_ms += FRAME_MS
        if self.stage == 'ambient':
            self.noise.append(db)
            if self._elapsed_ms >= self.ambient_ms:
                self.stage, self._elapsed_ms = 'speech', 0
                return 'speech'
            return None
        noise_db = _percentile(self.noise, 0.9) if self.noise else SILENCE_DB
        if vad_speech or db >= noise_db + MIN_GATE_MARGIN_DB:
            self.speech.append(db)
            if self._prev and db >= noise_db + MIN_GATE_MARGIN_DB:
                pitch = frame_pitch(self._prev + frame)
                if pitch is not None:
                    self.pitches.append(pitch)
        self._prev = frame
        voiced_ms = sum(FRAME_MS for value in self.speech if value >= noise_db + MIN_GATE_MARGIN_DB)
        if voiced_ms >= self.speech_target_ms or self._elapsed_ms >= self.speech_timeout_ms:
            self.stage = 'done'
            return 'done'
        return None

    def finish(self) -> CalibrationResult:
        self.stage = 'done'
        return compute(self.noise, self.speech, self.pitches)


class SpeechGate:
    """회차 동안 VAD 판정에 보정 결과를 덧씌운다.

    - 크기가 gate_db 미만이면 말이 아니다(배경 소리로 턴이 이어지지 않게).
    - 말이 아닌 상태에서 말로 바뀔 때, SNR 이 낮으면 피치가 이 사람 범위(10~90번째 백분위의 0.7~1.4배)에 들어야 한다.
      말하는 도중에는 피치를 보지 않는다(무성 자음에서 끊기지 않게).
    - 짧게 작아지는 구간(HANGOVER_FRAMES 프레임 이하)은 말로 이어 본다."""

    HANGOVER_FRAMES = 3

    def __init__(self, result: CalibrationResult, pitch: Callable[[bytes], float | None] = frame_pitch):
        self.result = result
        self._pitch = pitch
        self._speaking = False
        self._quiet_run = 0
        self._prev = b''

    def __call__(self, frame: bytes, vad_speech: bool) -> bool:
        loud = frame_db(frame) >= self.result.gate_db
        candidate = vad_speech and loud
        if candidate and not self._speaking and self.result.check_pitch:
            value = self._pitch(self._prev + frame) if self._prev else None
            low, high = self.result.pitch_low_hz * 0.7, self.result.pitch_high_hz * 1.4
            candidate = value is not None and low <= value <= high
        self._prev = frame
        if candidate:
            self._speaking, self._quiet_run = True, 0
            return True
        if self._speaking and self._quiet_run < self.HANGOVER_FRAMES:
            self._quiet_run += 1
            return True
        self._speaking = False
        return False
