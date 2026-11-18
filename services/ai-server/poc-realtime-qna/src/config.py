"""POC 공통 설정. .env에서 API 키/모델명을 읽어온다."""
from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Config:
    openai_api_key: str

    # Pipeline A (cascaded) 모델
    stt_model: str
    tts_model: str
    tts_voice: str
    rag_embed_model: str
    rag_llm_model: str

    # Pipeline B (realtime/multimodal) 모델
    realtime_model: str

    # RAG 인덱싱 파라미터
    chunk_size_chars: int
    chunk_overlap_chars: int
    top_k: int

    data_dir: str
    results_dir: str


def load_config() -> Config:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError(
            "OPENAI_API_KEY가 비어 있습니다. poc-realtime-qna/.env 파일에 값을 채운 뒤 다시 실행하세요.\n"
            "(.env.example을 복사해서 .env로 저장하고 키를 입력하면 됩니다.)"
        )
    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return Config(
        openai_api_key=key,
        stt_model=os.environ.get("STT_MODEL", "whisper-1"),
        tts_model=os.environ.get("TTS_MODEL", "tts-1"),
        tts_voice=os.environ.get("TTS_VOICE", "alloy"),
        rag_embed_model=os.environ.get("RAG_EMBED_MODEL", "text-embedding-3-small"),
        rag_llm_model=os.environ.get("RAG_LLM_MODEL", "gpt-4o-mini"),
        realtime_model=os.environ.get("REALTIME_MODEL", "gpt-realtime"),
        chunk_size_chars=int(os.environ.get("CHUNK_SIZE_CHARS", "700")),
        chunk_overlap_chars=int(os.environ.get("CHUNK_OVERLAP_CHARS", "120")),
        top_k=int(os.environ.get("RAG_TOP_K", "4")),
        data_dir=os.path.join(base, "data"),
        results_dir=os.path.join(base, "results"),
    )
