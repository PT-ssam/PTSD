"""Namo Turn Detector v1 Korean: 실시간 전사 글자로 "말이 끝났나"를 판단한다(텍스트 턴 판정).

모델: videosdk-live/Namo-Turn-Detector-v1-Korean (DistilBERT multilingual, Apache-2.0, ONNX 양자화 ~135MB)
  <PTSSAM_VOICE_MODELS_DIR>/namo-korean/model_quant.onnx   ONNX(양자화). 라벨 1 = 말이 끝남(End of Turn)
  <PTSSAM_VOICE_MODELS_DIR>/namo-korean/tokenizer.json     토크나이저(`tokenizers` 패키지로 읽는다)
클러스터는 EFS ptssam/voice-models/namo-korean/ 에 두 파일을 올린다(HF_HUB_OFFLINE=1 이라 내려받지 않는다).

Smart Turn(음성) 대신 쓰는 이유(12/02 로컬 비교, 녹음 멈춤 205곳):
  문장 중간 멈춤을 "끝"으로 잘못 본 비율 Namo 38% vs Smart Turn(develop) 78%, 진짜 끝은 둘 다 100%.
  판단 시간 Namo 약 11 ms(양자화) vs Smart Turn 2~3 초(판단마다 별도 프로세스).

판단 기준(PTSSAM_TURN_MODEL · PTSSAM_NAMO_THRESHOLD · PTSSAM_TURN_FALLBACK_MS)은 session_audio 가 정한다.
"""
from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable

logger = logging.getLogger('ptssam.namo_turn')

MODEL_DIR = 'namo-korean'
MODEL_FILE = 'model_quant.onnx'
TOKENIZER_FILE = 'tokenizer.json'
MAX_TOKENS = 512

_lock = threading.Lock()
_predict: Callable[[str], float] | None = None


def model_dir() -> Path:
    from .session_audio import voice_models_dir
    return voice_models_dir() / MODEL_DIR


def available() -> bool:
    folder = model_dir()
    return (folder / MODEL_FILE).is_file() and (folder / TOKENIZER_FILE).is_file()


def _load() -> Callable[[str], float]:
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    folder = model_dir()
    started = time.perf_counter()
    tokenizer = Tokenizer.from_file(str(folder / TOKENIZER_FILE))
    # 긴 답변은 앞을 자르고 끝을 남긴다(말이 끝났는지는 끝부분이 정한다)
    tokenizer.enable_truncation(max_length=MAX_TOKENS, direction='left')
    tokenizer.no_padding()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    session = ort.InferenceSession(str(folder / MODEL_FILE), sess_options=options,
                                   providers=['CPUExecutionProvider'])
    names = {item.name for item in session.get_inputs()}

    def predict(text: str) -> float:
        encoding = tokenizer.encode(text or ' ')
        feeds = {'input_ids': encoding.ids, 'attention_mask': encoding.attention_mask,
                 'token_type_ids': encoding.type_ids}
        inputs = {name: np.asarray([value], dtype=np.int64) for name, value in feeds.items() if name in names}
        logits = session.run(None, inputs)[0][0]
        exp = np.exp(logits - logits.max())
        return float((exp / exp.sum())[1])

    predict('준비되었습니다.')                     # 첫 판단이 느려지지 않게 한 번 돌려 둔다
    logger.info('namo turn detector loaded from %s in %d ms', folder, round((time.perf_counter() - started) * 1000))
    return predict


def probability(text: str) -> float:
    """실시간 전사 글자 → p(말이 끝남). 처음 부를 때 모델을 올린다(warm() 으로 미리 올릴 수 있다)."""
    global _predict
    if _predict is None:
        with _lock:
            if _predict is None:
                _predict = _load()
    return _predict(text)


def warm() -> None:
    """세션 시작 때 백그라운드에서 모델을 올린다(첫 질문 TTS 가 나가는 동안). 실패해도 판단 때 다시 시도한다."""
    if _predict is not None:
        return

    def run():
        try:
            probability('준비되었습니다.')
        except Exception:
            logger.warning('namo turn detector warm-up failed', exc_info=True)
    threading.Thread(target=run, name='namo-warm', daemon=True).start()
