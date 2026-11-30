"""Pipeline B-tool: Realtime API 세션을 유지하면서, RAG 검색을 LLM의 function calling으로
동적으로 호출하게 한다.

`pipeline_realtime.py`(Pipeline B)는 턴마다 새 세션을 열고 "근거를 미리 검색해서
instructions에 박아넣는" 방식이었다. 이건 반대다: 모델에게 `search_proposal` 함수를
주고, 모델이 "지금 근거가 필요하다"고 판단하면 직접 호출하게 한다. 그 호출을 우리 코드가
가로채서 실제 FAISS 검색(rag_index.retrieve, 완전히 동일한 로직)을 수행하고 결과를
돌려준다. 인용도 Pipeline A/B와 똑같이 "실제로 검색에 쓰인 top chunk"에서 코드가 직접
계산한다 — 모델이 지어낼 여지가 없다.

2026-11-02 실제 키로 한 턴 end-to-end 검증 완료 (이벤트 흐름, 필드명 전부 확인됨):
  session.update(tools=[search_proposal]) 보내고 사용자 음성 커밋
  -> response.created
  -> response.function_call_arguments.delta(여러 번) -> response.function_call_arguments.done
     (call_id, name, arguments(JSON 문자열) 들어있음)
  -> conversation.item.create(function_call_output) 전송 + response.create() 재호출
  -> (두 번째 응답 사이클) response.output_audio.delta... -> response.done
  response.done이 와도 그 응답의 output에 function_call이 섞여 있으면 "진짜 끝"이 아니다
  (함수 호출 사이클이 끝났을 뿐, 실제 음성 응답은 다음 사이클에서 온다) — 그래서
  response.done마다 output에 function_call이 있는지 봐서 턴이 진짜 끝났는지 판단한다.

장점: 세션 하나를 계속 유지하므로 대화 맥락(이전 질문·답변)을 모델이 자연히 기억하고,
"근거가 필요 없다"고 판단하면 검색을 안 할 수도 있다(단, instructions로 반드시 검색을
먼저 하도록 강제해뒀다 — 안 그러면 인용을 계산할 chunk 자체가 없어진다).
단점: 함수 호출 왕복이 한 번 더 들어가서, 턴당 지연시간은 Pipeline B(사전 주입)보다 길다.
"""
from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, field

from openai import OpenAI

from .config import Config
from .personas import Juror, get_juror
from .rag_index import RagIndex, retrieve

SEARCH_TOOL_DEF = {
    "type": "function",
    "name": "search_proposal",
    "description": (
        "제안서(공고문) 원문에서 특정 주제에 대한 근거 구절을 검색한다. "
        "꼬리질문을 만들기 전에 반드시 호출해서 근거를 확인해야 한다."
    ),
    "parameters": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "검색하고 싶은 주제나 키워드"}
        },
        "required": ["query"],
    },
}


def _build_instructions(juror: Juror) -> str:
    return (
        f'당신은 정부 지원사업 발표 평가위원 중 "{juror.name}"이다. '
        f"당신이 특히 주목하는 관점: {juror.focus}\n\n"
        "규칙:\n"
        "1. 발표자의 답변을 들으면, 꼬리질문을 하기 전에 반드시 search_proposal 함수를 "
        "호출해서 관련 근거를 확인하라. 근거 확인 없이 질문하지 마라.\n"
        "2. 검색 결과에 꼬리질문으로 쓸 만한 구체적인 지점(숫자, 조건, 기준)이 없으면, "
        "질문하지 말고 짧게 '추가로 궁금한 점은 없습니다'라고만 답하라.\n"
        "3. 질문은 한국어 1~2문장으로, 심사위원이 실제로 구두로 물어볼 법하게 작성하라.\n"
        "4. 근거에 없는 내용은 추측하거나 지어내지 마라."
    )


def _session_audio_config() -> dict:
    return {
        "input": {"format": {"type": "audio/pcm", "rate": 24000}, "turn_detection": None},
        "output": {"format": {"type": "audio/pcm", "rate": 24000}},
    }


@dataclass
class ToolTurnResult:
    response_text: str  # 최종 음성 응답의 transcript (실제로 들리는 꼬리질문)
    citations: list[str]  # 이번 턴에서 모델이 search_proposal로 얻은 인용들(순서대로)
    search_queries: list[str]  # 모델이 실제로 검색에 쓴 쿼리(들) — 모델이 뭘 찾으려 했는지 확인용
    commit_to_first_audio_seconds: float | None
    commit_to_done_seconds: float
    events_seen: list[str] = field(default_factory=list)


class RealtimeRagToolSession:
    """하나의 연속된 Realtime 세션을 여러 턴에 걸쳐 재사용한다. with 블록으로 쓴다:

        with RealtimeRagToolSession(client, config, rag, "business") as session:
            result1 = session.ask_turn(audio1)
            result2 = session.ask_turn(audio2)  # 같은 세션 -> 이전 대화 맥락 기억
    """

    def __init__(self, client: OpenAI, config: Config, rag: RagIndex, juror_key: str):
        self.client = client
        self.config = config
        self.rag = rag
        self.juror = get_juror(juror_key)
        self._ctx = client.realtime.connect(model=config.realtime_model)

    def __enter__(self) -> "RealtimeRagToolSession":
        self.conn = self._ctx.__enter__()
        self.conn.session.update(
            session={
                "type": "realtime",
                "instructions": _build_instructions(self.juror),
                "output_modalities": ["audio"],
                "audio": _session_audio_config(),
                "tools": [SEARCH_TOOL_DEF],
                "tool_choice": "auto",
            }
        )
        # session.created, session.updated 소비
        self.conn.recv()
        self.conn.recv()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self._ctx.__exit__(exc_type, exc, tb)

    def ask_turn(self, user_audio_pcm16_24k: bytes, debug: bool = False) -> ToolTurnResult:
        chunk_size = 24000 * 2 // 10  # 100ms 분량 (16-bit mono 24kHz 기준)
        for i in range(0, len(user_audio_pcm16_24k), chunk_size):
            chunk = user_audio_pcm16_24k[i : i + chunk_size]
            self.conn.input_audio_buffer.append(audio=base64.b64encode(chunk).decode("ascii"))

        t_commit = time.perf_counter()
        self.conn.input_audio_buffer.commit()
        self.conn.response.create()

        first_audio_t: float | None = None
        text_parts: list[str] = []
        citations: list[str] = []
        search_queries: list[str] = []
        events_seen: list[str] = []

        done = False
        while not done:
            event = self.conn.recv()
            etype = getattr(event, "type", "unknown")
            events_seen.append(etype)
            if debug:
                print(f"[rt-tool event] {etype}")

            if etype == "response.function_call_arguments.done":
                call_id = getattr(event, "call_id", "")
                raw_args = getattr(event, "arguments", "{}")
                try:
                    query = json.loads(raw_args).get("query", "")
                except (json.JSONDecodeError, AttributeError):
                    query = raw_args
                search_queries.append(query)

                hits, _ = retrieve(self.client, self.rag, query, self.config.top_k)
                if hits:
                    citations.append(hits[0].citation)
                    payload = {"results": [{"citation": c.citation, "text": c.text} for c in hits]}
                else:
                    payload = {"results": [], "note": "관련 근거를 찾지 못했습니다."}

                self.conn.conversation.item.create(
                    item={
                        "type": "function_call_output",
                        "call_id": call_id,
                        "output": json.dumps(payload, ensure_ascii=False),
                    }
                )
                self.conn.response.create()  # 함수 결과를 넣고 다음(실제 음성) 응답 재요청

            if etype in ("response.output_audio.delta", "response.audio.delta") and first_audio_t is None:
                first_audio_t = time.perf_counter()
            if etype in (
                "response.output_audio_transcript.delta",
                "response.audio_transcript.delta",
            ):
                delta = getattr(event, "delta", "")
                if delta:
                    text_parts.append(delta)

            if etype == "response.done":
                resp = getattr(event, "response", None)
                output = getattr(resp, "output", None) or []
                has_function_call = any(getattr(it, "type", None) == "function_call" for it in output)
                # function_call만 있던 응답 사이클이면 아직 안 끝난 것 — 다음 사이클을 기다린다.
                if not has_function_call:
                    done = True
            if etype == "error":
                done = True

        t_done = time.perf_counter()
        return ToolTurnResult(
            response_text="".join(text_parts),
            citations=citations,
            search_queries=search_queries,
            commit_to_first_audio_seconds=(first_audio_t - t_commit) if first_audio_t else None,
            commit_to_done_seconds=t_done - t_commit,
            events_seen=events_seen,
        )
