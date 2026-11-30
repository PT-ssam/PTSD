"""Pipeline B: OpenAI Realtime API로 STT/TTS를 분리하지 않고 음성→음성을 한 모델이
직접 처리하는 "멀티모달" 경로.

Pipeline A(캐스케이드)와 비교하기 위한 것으로, RAG로 검색한 근거를 세션 instructions에
주입한 뒤 사용자 음성(PCM16)을 커밋하고 응답 음성의 첫 바이트/완료까지 걸리는 시간을 잰다.

2026-11-02 실제 키로 end-to-end 검증 완료. 그 과정에서 확인된 2가지:
  1) 모델명이 `gpt-4o-realtime-preview`에서 `gpt-realtime`으로 바뀌었다
     (config.py 기본값 반영됨).
  2) 세션의 서버 VAD(turn_detection)가 기본 켜져 있으면, 합성 음성을 빠르게 이어 붙여
     append하는 과정 자체를 "말하는 중"으로 오인해서 내가 호출한 commit()이 빈 버퍼에
     꽂혀 응답이 비는 문제가 있었다. 그래서 session.update에서 turn_detection을 꺼서
     커밋 타이밍을 코드가 직접 통제하게 했다 (아래).
  실제로 뜨는 이벤트 이름은 `response.output_audio.delta` /
  `response.output_audio_transcript.delta` 쪽이었다 (구 네이밍 `response.audio.delta`도
  혹시 몰라 같이 허용해둔다).
"""
from __future__ import annotations

import base64
import time
from dataclasses import dataclass, field

from openai import OpenAI

from .config import Config
from .personas import get_juror
from .rag_index import RagIndex, retrieve


@dataclass
class RealtimeTurnResult:
    commit_to_first_audio_seconds: float | None  # 사용자 발화 종료 -> 응답 음성 첫 조각 도착
    commit_to_done_seconds: float  # 사용자 발화 종료 -> 응답 완료
    response_text: str
    citation: str | None  # 코드가 직접 계산한 "제안서 §섹션 p.N" (Pipeline A와 동일 원칙)
    audio_pcm16_24k: bytes = b""  # 응답 음성(raw PCM16/24kHz) — 벤치마크는 안 쓰지만 웹 데모 재생용
    events_seen: list[str] = field(default_factory=list)


def run_realtime_turn(
    client: OpenAI,
    config: Config,
    rag: RagIndex,
    retrieval_query: str,
    user_audio_pcm16_24k: bytes,
    juror_key: str,
    debug: bool = False,
) -> RealtimeTurnResult:
    """RAG로 근거를 미리 검색해서 instructions에 주입한 뒤, 합성된 사용자 음성(PCM16/24kHz
    mono)을 커밋하고 모델의 음성 응답을 받는다. Pipeline A와 동일하게 심사위원 페르소나별로
    관점을 주고, 인용은 LLM이 아니라 검색된 top chunk에서 코드가 직접 뽑는다."""

    juror = get_juror(juror_key)
    hits, _ = retrieve(client, rag, retrieval_query, config.top_k)
    evidence = "\n\n".join(f"[{c.section} p.{c.page}]\n{c.text}" for c in hits)
    citation = hits[0].citation if hits else None
    instructions = (
        f'당신은 정부 지원사업 발표 평가위원 중 "{juror.name}"이다. '
        f"당신이 특히 주목하는 관점: {juror.focus}\n"
        "아래 근거 문서에 있는 사실에 기반해서만 짧은 한국어 꼬리질문 1개를 음성으로 "
        "질문하라. 근거에 없는 내용은 추측하지 마라.\n\n"
        f"근거 문서:\n{evidence}"
    )

    events_seen: list[str] = []
    first_audio_t: float | None = None
    response_text_parts: list[str] = []
    audio_chunks: list[bytes] = []

    with client.realtime.connect(model=config.realtime_model) as conn:
        conn.session.update(
            session={
                "type": "realtime",
                "instructions": instructions,
                "output_modalities": ["audio"],
                "audio": {
                    "input": {
                        "format": {"type": "audio/pcm", "rate": 24000},
                        "turn_detection": None,  # 커밋 타이밍을 코드가 직접 통제
                    },
                    "output": {"format": {"type": "audio/pcm", "rate": 24000}},
                },
            }
        )

        # 녹음이 이미 끝난 완성된 답변 오디오라 실시간 스트리밍을 흉낼 필요가 없다.
        # 100ms 단위로 쪼개서 보내면 append 호출(왕복) 수십 번이 추가 지연이 되므로,
        # 한 번에 통째로 append해서 그 오버헤드를 없앤다.
        conn.input_audio_buffer.append(audio=base64.b64encode(user_audio_pcm16_24k).decode("ascii"))

        t_commit = time.perf_counter()
        conn.input_audio_buffer.commit()
        conn.response.create()

        done = False
        while not done:
            event = conn.recv()
            etype = getattr(event, "type", "unknown")
            events_seen.append(etype)
            if debug:
                print(f"[realtime event] {etype}")

            if etype in ("response.audio.delta", "response.output_audio.delta"):
                if first_audio_t is None:
                    first_audio_t = time.perf_counter()
                delta = getattr(event, "delta", "")
                if delta:
                    audio_chunks.append(base64.b64decode(delta))
            if etype in (
                "response.audio_transcript.delta",
                "response.output_audio_transcript.delta",
            ):
                delta = getattr(event, "delta", "")
                if delta:
                    response_text_parts.append(delta)
            if etype in ("response.done", "error"):
                done = True

        t_done = time.perf_counter()

    return RealtimeTurnResult(
        commit_to_first_audio_seconds=(first_audio_t - t_commit) if first_audio_t else None,
        commit_to_done_seconds=t_done - t_commit,
        response_text="".join(response_text_parts),
        citation=citation,
        audio_pcm16_24k=b"".join(audio_chunks),
        events_seen=events_seen,
    )
