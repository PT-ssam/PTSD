"""BGE-M3 dense embeddings and shared vector utilities."""
from __future__ import annotations

import hashlib
import time
import math
import os
import threading
from dataclasses import dataclass
from typing import Any, Protocol, Sequence

SELECTED_EMBEDDING_MODEL = "BAAI/bge-m3"
BGE_M3_DIMENSIONS = 1024
_MODEL_CACHE: dict[tuple[str, bool], tuple[Any, Any]] = {}
_MODEL_CACHE_LOCK = threading.RLock()


class EmbeddingConfigurationError(RuntimeError):
    pass


class VectorStore(Protocol):
    def upsert(self, *, vector_id: str, vector: Sequence[float], metadata: dict[str, Any]) -> None: ...

    def query(
        self,
        *,
        vector: Sequence[float],
        filters: dict[str, Any],
        limit: int,
    ) -> list[dict[str, Any]]: ...


@dataclass(frozen=True)
class EmbeddedText:
    vector: tuple[float, ...]
    model_id: str
    dimensions: int
    content_sha256: str


def normalize_vector(vector: Sequence[float]) -> tuple[float, ...]:
    magnitude = math.sqrt(sum(value * value for value in vector))
    if magnitude == 0 or not math.isfinite(magnitude):
        raise ValueError("embedding vector must have a finite, non-zero norm")
    normalized = tuple(value / magnitude for value in vector)
    if any(not math.isfinite(value) for value in normalized):
        raise ValueError("embedding vector contains a non-finite value")
    return normalized


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != len(right) or not left:
        raise ValueError("vectors must be non-empty and have the same dimensions")
    left_unit = normalize_vector(left)
    right_unit = normalize_vector(right)
    similarity = sum(a * b for a, b in zip(left_unit, right_unit, strict=True))
    return max(-1.0, min(1.0, similarity))


class BGEM3Provider:
    """Local BGE-M3 dense embeddings; model weights load only on first use.

    Set PTSSAM_BGE_MODEL_PATH to a pre-provisioned model directory for offline
    production. By default the Hugging Face model is downloaded on first use.
    BGE-M3 indexes use 1024 dense dimensions and L2 normalization.
    """

    def __init__(self, *, model: Any | None = None, model_path: str | None = None,
                 local_files_only: bool | None = None) -> None:
        self.model_id = SELECTED_EMBEDDING_MODEL
        self.dimensions = BGE_M3_DIMENSIONS
        self._model = model
        self._encode_lock = threading.Lock()
        path = model_path if model_path is not None else os.environ.get("PTSSAM_BGE_MODEL_PATH", self.model_id)
        self._model_path = path.strip()
        if not self._model_path:
            raise EmbeddingConfigurationError("BGE-M3 model path must not be empty")
        self._local_files_only = local_files_only if local_files_only is not None else os.environ.get(
            "PTSSAM_BGE_LOCAL_FILES_ONLY", "0"
        ) == "1"

    def _load(self) -> Any:
        with _MODEL_CACHE_LOCK:
            if self._model is not None:
                return self._model
            key = (self._model_path, self._local_files_only)
            if key in _MODEL_CACHE:
                self._model, self._encode_lock = _MODEL_CACHE[key]
                return self._model
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as error:
                raise EmbeddingConfigurationError(
                    "BGE-M3 requires sentence-transformers. Install the bge optional dependency."
                ) from error
            device = os.environ.get("PTSSAM_BGE_DEVICE", "").strip() or None   # e.g. cuda, cpu (default: auto)
            self._model = SentenceTransformer(self._model_path, device=device, local_files_only=self._local_files_only)
            if os.environ.get("PTSSAM_BGE_FP16", "0") == "1" and str(self._model.device).startswith("cuda"):
                self._model.half()   # ~half the GPU memory; vectors are re-normalized below
            _MODEL_CACHE[key] = (self._model, self._encode_lock)
        return self._model

    def embed(self, texts: Sequence[str]) -> list[EmbeddedText]:
        if not texts or any(not isinstance(text, str) or not text.strip() for text in texts):
            raise ValueError("texts must contain non-empty strings")
        model = self._load()
        from .tracing import span
        with span("embedding", run_type="embedding", inputs={"count": len(texts), "chars": sum(map(len, texts))},
                  metadata={"model": self.model_id}) as trace_run:
            rows = self._embed_loaded(model, texts)
            trace_run.outputs({"count": len(rows), "dimensions": self.dimensions})
            return rows

    def _embed_loaded(self, model, texts: Sequence[str]) -> list[EmbeddedText]:
        started = time.perf_counter()
        # Serialize encode on the shared model to bound simultaneous device memory
        # use and avoid tokenizer/model mutation races between request threads.
        try:
            with self._encode_lock:
                vectors = model.encode(list(texts), normalize_embeddings=True, show_progress_bar=False)
        except Exception as exc:
            _log_embedding(self.model_id, texts, started, f"{type(exc).__name__}: {exc}")
            raise
        _log_embedding(self.model_id, texts, started, None)
        if len(vectors) != len(texts):
            raise RuntimeError("BGE-M3 returned a different number of vectors than requested")
        embedded = []
        for source_text, vector in zip(texts, vectors, strict=True):
            normalized = normalize_vector([float(value) for value in vector])
            if len(normalized) != self.dimensions:
                raise RuntimeError(f"BGE-M3 must produce {self.dimensions} dense dimensions")
            embedded.append(EmbeddedText(
                vector=normalized,
                model_id=self.model_id,
                dimensions=self.dimensions,
                content_sha256=hashlib.sha256(source_text.encode("utf-8")).hexdigest(),
            ))
        return embedded


def _log_embedding(model_id: str, texts: Sequence[str], started: float, error: str | None) -> None:
    """Count + latency only (no text, no vectors) for the admin AI log."""
    try:
        from .ai_log import record_ai_call
        record_ai_call(task="embedding", model=model_id, status="ERROR" if error else "OK", error=error,
                       latency_ms=round((time.perf_counter() - started) * 1000), prompt_version="",
                       request={"count": len(texts), "chars": sum(len(text) for text in texts)})
    except Exception:
        pass


def embedding_base_url(url: str) -> str:
    """원격 BGE-M3 서비스 주소에서 끝의 '/' 와 '/v1/embed' 를 뗀다(클라이언트가 /v1/embed 를 붙인다).

    11/30 dev: FILE_EMBEDDING_URL 에 '/v1/embed' 까지 넣어 요청이 '/v1/embed/v1/embed' → 404 가 됐다."""
    url = url.strip().rstrip("/")
    return url[: -len("/v1/embed")].rstrip("/") if url.endswith("/v1/embed") else url


def remote_embedding_endpoint(*, include_file_worker: bool = True) -> tuple[str, str] | None:
    """(url, token) of the remote BGE-M3 service, or None for the in-process model.

    순서:
      PTSSAM_EMBED_URL        임베딩만 원격으로(LLM 호출은 그대로)
      PTSSAM_INFERENCE_URL    LLM·임베딩 모두 추론 서비스로
      FILE_EMBEDDING_URL      파일 워커와 같은 원격 BGE-M3 (FILE_EMBEDDING_PROVIDER=remote 일 때, 토큰 FILE_EMBEDDING_TOKEN)
    """
    url = os.environ.get("PTSSAM_EMBED_URL", "").strip()
    if url:
        token = os.environ.get("PTSSAM_EMBED_TOKEN", "").strip() or os.environ.get("PTSSAM_INFERENCE_TOKEN", "")
        return embedding_base_url(url), token
    url = os.environ.get("PTSSAM_INFERENCE_URL", "").strip()
    if url:
        return embedding_base_url(url), os.environ.get("PTSSAM_INFERENCE_TOKEN", "")
    if include_file_worker and os.environ.get("FILE_EMBEDDING_PROVIDER", "").strip().lower() == "remote":
        url = os.environ.get("FILE_EMBEDDING_URL", "").strip()
        if url:
            return embedding_base_url(url), os.environ.get("FILE_EMBEDDING_TOKEN", "").strip()
    return None


def local_embedding_allowed() -> bool:
    """PTSSAM_LOCAL_EMBEDDING=off 이면 파드 안에서 BGE-M3(약 2~3GiB)를 올리지 않는다.

    메모리 한도가 작은 ai-server 에서 원격 설정이 빠졌을 때 OOMKilled 대신 원인을 말하는 오류로 멈춘다."""
    return os.environ.get("PTSSAM_LOCAL_EMBEDDING", "on").strip().lower() not in ("off", "0", "false", "no")


def _local_provider(**kwargs) -> BGEM3Provider:
    if not local_embedding_allowed():
        raise EmbeddingConfigurationError(
            "로컬 BGE-M3 로드가 꺼져 있습니다(PTSSAM_LOCAL_EMBEDDING=off). 원격 임베딩 주소 "
            "PTSSAM_EMBED_URL(+PTSSAM_EMBED_TOKEN) 또는 FILE_EMBEDDING_PROVIDER=remote + FILE_EMBEDDING_URL 을 설정하세요.")
    return BGEM3Provider(**kwargs)


def _remote(endpoint: tuple[str, str]):
    from .inference_client import InferenceClient
    return InferenceClient(base_url=endpoint[0], token=endpoint[1])


def query_embedding_provider():
    """BE 청크 검색 질의 전용 임베딩.

    기본은 파드에 준비한 로컬 모델(PTSSAM_QUERY_BGE_MODEL_PATH)이다(검색용 임베딩을 파일 워커와 분리, 11/25).
    PTSSAM_EMBED_URL 을 명시하면 원격을 쓴다. 로컬 로드가 꺼져 있으면(PTSSAM_LOCAL_EMBEDDING=off) 설정된 원격을 쓴다."""
    explicit = os.environ.get("PTSSAM_EMBED_URL", "").strip()
    if explicit:
        return _remote(remote_embedding_endpoint())
    path = os.environ.get("PTSSAM_QUERY_BGE_MODEL_PATH", SELECTED_EMBEDDING_MODEL)
    if not path.strip():
        raise EmbeddingConfigurationError("PTSSAM_QUERY_BGE_MODEL_PATH must not be empty")
    if not local_embedding_allowed():
        endpoint = remote_embedding_endpoint()
        if endpoint:
            return _remote(endpoint)
    return _local_provider(model_path=path, local_files_only=True)


def configured_embedding_provider():
    """Use the remote BGE-M3 service when one is configured (see remote_embedding_endpoint), else load BGE-M3 in-process."""
    endpoint = remote_embedding_endpoint()
    if endpoint:
        return _remote(endpoint)
    return _local_provider()
