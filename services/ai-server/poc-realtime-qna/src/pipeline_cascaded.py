"""Pipeline A: 캐스케이드 방식 (TTS → [사용자 응답] → STT → RAG 꼬리질문 생성 → TTS).

이 모듈은 한 턴(질문 1개)의 오케스트레이션만 담당한다. 오디오를 어디서 가져오는지
(벤치마크의 합성 음성 vs 라이브 데모의 실제 마이크)는 호출부(benchmark.py / live_demo.py)
책임이다. 그래야 "시스템 처리 지연시간"(사용자가 말을 멈춘 시점 ~ 시스템이 다음 질문을
말하기 시작하는 시점)을 사람 개입 없이 정확히 측정할 수 있다.
"""
from __future__ import annotations

from openai import OpenAI

from .config import Config
from .rag_followup import FollowupResult, generate_followup
from .rag_index import RagIndex
from .stt import SttResult, transcribe
from .tts import TtsResult, synthesize


def speak_question(client: OpenAI, config: Config, question_text: str) -> TtsResult:
    return synthesize(client, config, question_text)


def process_answer(
    client: OpenAI,
    config: Config,
    rag: RagIndex,
    answer_audio_bytes: bytes,
    juror_key: str,
) -> tuple[SttResult, FollowupResult]:
    stt_result = transcribe(client, config, answer_audio_bytes)
    followup = generate_followup(client, config, rag, stt_result.text, juror_key)
    return stt_result, followup
