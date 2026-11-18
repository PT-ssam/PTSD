"""Internal HTTP clients matching existing structured gateway and embedding APIs."""
from __future__ import annotations
import os
from typing import Any, Sequence
from urllib.parse import urlparse
import httpx
from jsonschema import Draft202012Validator
from .bedrock_gateway import GatewayConfigurationError, StructuredModelResult
from .embeddings import EmbeddedText, SELECTED_EMBEDDING_MODEL, BGE_M3_DIMENSIONS, normalize_vector


class InferenceClient:
    def __init__(self, *, base_url: str | None = None, token: str | None = None,
                 transport: httpx.BaseTransport | None = None, timeout: float = 300) -> None:
        url = (base_url or os.environ.get('PTSSAM_INFERENCE_URL', '')).rstrip('/')
        token = token or os.environ.get('PTSSAM_INFERENCE_TOKEN', '')
        parsed = urlparse(url)
        if not parsed.hostname or (parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in {'127.0.0.1', 'localhost', '::1'})):
            raise GatewayConfigurationError('PTSSAM_INFERENCE_URL must be HTTPS or loopback HTTP')
        if len(token) < 32:
            raise GatewayConfigurationError('PTSSAM_INFERENCE_TOKEN must have at least 32 characters')
        self._base_url, self._token, self._timeout, self._transport = url, token, timeout, transport
        self.model_id = SELECTED_EMBEDDING_MODEL
        self.dimensions = BGE_M3_DIMENSIONS

    def close(self) -> None:
        pass

    def _post(self, path: str, body: dict[str, Any]) -> httpx.Response:
        # Avoid retaining connection pools when a workflow creates a gateway per call.
        with httpx.Client(base_url=self._base_url, headers={'Authorization': f'Bearer {self._token}'},
                          timeout=self._timeout, transport=self._transport, trust_env=False) as client:
            return client.post(path, json=body)

    def readiness(self) -> dict[str, Any]:
        with httpx.Client(base_url=self._base_url, headers={'Authorization': f'Bearer {self._token}'},
                          timeout=min(self._timeout, 2), transport=self._transport, trust_env=False) as client:
            response = client.get('/health/ready')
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
        response = self._post('/v1/embed', {'texts': list(texts)})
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
