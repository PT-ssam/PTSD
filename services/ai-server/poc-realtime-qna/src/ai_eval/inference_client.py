"""Internal HTTP clients matching existing structured gateway and embedding APIs."""
from __future__ import annotations
import os
import threading
import time
from typing import Any, Sequence
from urllib.parse import urlparse
import httpx
from jsonschema import Draft202012Validator
from .bedrock_gateway import GatewayConfigurationError, StructuredModelResult
from .embeddings import EmbeddedText, SELECTED_EMBEDDING_MODEL, BGE_M3_DIMENSIONS, normalize_vector


RETRY_STATUS = {502, 503, 504}
RETRY_BACKOFF_SECONDS = 0.5
_CLIENTS: dict[tuple, httpx.Client] = {}
_CLIENTS_LOCK = threading.Lock()


def _shared_client(base_url: str, token: str, timeout: float, proxy: str | None) -> httpx.Client:
    """One pooled keep-alive client per endpoint: call sites create an InferenceClient per call, and a fresh
    TLS handshake per request costs seconds over a relayed tunnel."""
    key = (base_url, token, timeout, proxy)
    with _CLIENTS_LOCK:
        client = _CLIENTS.get(key)
        if client is None:
            client = _CLIENTS[key] = httpx.Client(
                base_url=base_url, headers={'Authorization': f'Bearer {token}'}, timeout=timeout, trust_env=False,
                proxy=proxy, limits=httpx.Limits(max_connections=8, max_keepalive_connections=4, keepalive_expiry=60))
        return client


class InferenceClient:
    def __init__(self, *, base_url: str | None = None, token: str | None = None,
                 transport: httpx.BaseTransport | None = None, timeout: float = 300, proxy: str | None = None,
                 embedding_retries: int | None = None) -> None:
        url = (base_url or os.environ.get('PTSSAM_INFERENCE_URL', '')).rstrip('/')
        if url.endswith('/v1/embed'):   # 주소에 경로까지 넣어도 /v1/embed/v1/embed 가 되지 않게
            url = url[:-len('/v1/embed')].rstrip('/')
        token = token or os.environ.get('PTSSAM_INFERENCE_TOKEN', '')
        parsed = urlparse(url)
        if not parsed.hostname or (parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in {'127.0.0.1', 'localhost', '::1'})):
            raise GatewayConfigurationError('PTSSAM_INFERENCE_URL must be HTTPS or loopback HTTP')
        if len(token) < 32:
            raise GatewayConfigurationError('PTSSAM_INFERENCE_TOKEN must have at least 32 characters')
        self._base_url, self._token, self._timeout, self._transport = url, token, timeout, transport
        self._embedding_retries = embedding_retries
        # e.g. the Tailscale sidecar's HTTP proxy (http://127.0.0.1:1056) to reach a tailnet-only host
        self._proxy = proxy if proxy is not None else (os.environ.get('PTSSAM_EMBED_PROXY', '').strip() or None)
        self.model_id = SELECTED_EMBEDDING_MODEL
        self.dimensions = BGE_M3_DIMENSIONS

    def close(self) -> None:
        pass

    def _client(self) -> httpx.Client:
        if self._transport is not None:   # tests
            return httpx.Client(base_url=self._base_url, headers={'Authorization': f'Bearer {self._token}'},
                                timeout=self._timeout, transport=self._transport, trust_env=False)
        return _shared_client(self._base_url, self._token, self._timeout, self._proxy)

    def _post(self, path: str, body: dict[str, Any], *, retries: int = 0) -> httpx.Response:
        client = self._client()
        for attempt in range(retries + 1):
            try:
                response = client.post(path, json=body)
                if response.status_code not in RETRY_STATUS or attempt == retries:
                    return response
            except httpx.TransportError:
                if attempt == retries:
                    raise
            time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
        raise AssertionError('unreachable')

    def readiness(self) -> dict[str, Any]:
        response = self._client().get('/health/ready', timeout=min(self._timeout, 5))
        response.raise_for_status()
        return response.json()

    def generate_json(self, *, task: str, schema_name: str, schema: dict[str, Any],
                      system_prompt: str, payload: dict[str, Any], temperature: float = 0) -> StructuredModelResult:
        if temperature != 0:
            raise ValueError('Only default temperature is supported')
        response = self._post('/v1/generate', {'task': task, 'schema_name': schema_name,
                                  'system_prompt': system_prompt, 'payload': payload})
        response.raise_for_status()
        result = response.json()
        Draft202012Validator(schema).validate(result['data'])
        return StructuredModelResult(data=result['data'], model_id=result['model_id'],
                                     latency_ms=result['latency_ms'], retry_count=result['retry_count'])

    def embed(self, texts: Sequence[str]) -> list[EmbeddedText]:
        # Embeddings are idempotent and short: retry brief network/tunnel hiccups (PTSSAM_EMBED_RETRIES, default 2).
        retries = self._embedding_retries
        if retries is None:
            retries = int(os.environ.get('PTSSAM_EMBED_RETRIES', '2'))
        response = self._post('/v1/embed', {'texts': list(texts)}, retries=retries)
        response.raise_for_status()
        items = response.json()['data']
        if len(items) != len(texts):
            raise ValueError('Inference service returned wrong embedding count')
        result = []
        for item in items:
            if item['model_id'] != self.model_id or item['dimensions'] != self.dimensions or len(item['vector']) != self.dimensions:
                raise ValueError('Inference service embedding model or dimensions differ')
            result.append(EmbeddedText(vector=normalize_vector(item['vector']), model_id=item['model_id'],
                                       dimensions=item['dimensions'], content_sha256=item['content_sha256']))
        return result
