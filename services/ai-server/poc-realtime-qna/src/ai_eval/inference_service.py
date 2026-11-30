"""Internal AI inference process; run independently from the web application.

The service forwards LLM inference to the explicitly selected provider and serves
BGE-M3 locally. It is not a public or user-facing API. Require a strong internal
bearer token, network isolation and transport encryption in deployed environments.
"""
from __future__ import annotations

import hmac
import json
import os
import threading
from dataclasses import asdict
from typing import Any, Callable, Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .bedrock_gateway import GatewayConfigurationError, configured_gateway
from .contracts import named_contract
from .embeddings import BGEM3Provider

CONTRACTS = {
    'ptssam_initial_question_batch': ('initial_questions', 'initialQuestionBatch'),
    'ptssam_dynamic_question_batch': ('session_updates', 'dynamicQuestionBatch'),
    'ptssam_answer_judgment': ('session_updates', 'answerJudgment'),
    'ptssam_similarity_propagation_decision': ('session_updates', 'similarityPropagationDecision'),
    'ptssam_next_question_decision': ('session_updates', 'nextQuestionDecision'),
    'ptssam_judge_evaluation': ('judge_evaluation', 'judgeEvaluation'),
    'ptssam_expert_feedback': ('judge_evaluation', 'expertFeedback'),
    'ptssam_feedback_audit': ('feedback_audit', 'feedbackAudit'),
}


class GenerateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    task: Literal['initial_questions', 'session_updates', 'judge_evaluation', 'feedback_audit']
    schema_name: str = Field(min_length=1, max_length=100)
    system_prompt: str = Field(min_length=1, max_length=30000)
    payload: dict[str, Any]


class EmbedRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    texts: list[str] = Field(min_length=1, max_length=64)


def create_app(*, gateway_factory: Callable = lambda: configured_gateway(force_local=True), embedding_factory: Callable = BGEM3Provider) -> FastAPI:
    # No /docs, /redoc, /openapi.json: only /health/live answers without the token.
    app = FastAPI(title='PT쌤 internal inference', version='1.0', docs_url=None, redoc_url=None, openapi_url=None)
    embedder = None
    embedding_ready = False
    embed_lock = threading.Lock()

    def authorize(authorization: str = Header(default='')) -> None:
        token = os.environ.get('PTSSAM_INFERENCE_TOKEN', '')
        if len(token) < 32:
            raise HTTPException(503, 'Inference service token is not configured')
        supplied = authorization.removeprefix('Bearer ') if authorization.startswith('Bearer ') else ''
        if not hmac.compare_digest(supplied, token):
            raise HTTPException(401, 'Invalid service credentials', headers={'WWW-Authenticate': 'Bearer'})

    @app.get('/health/live')
    def live() -> dict[str, str]:
        return {'status': 'ok'}

    @app.get('/health/ready', dependencies=[Depends(authorize)])
    def ready() -> dict[str, Any]:
        provider = os.environ.get('PTSSAM_AI_PROVIDER', 'bedrock').strip().lower()
        if provider == 'openai':
            configured = bool(os.environ.get('OPENAI_API_KEY', '').strip())
        elif provider == 'bedrock':
            configured = all(os.environ.get(name, '').strip() for name in
                             ('BEDROCK_OPENAI_BASE_URL', 'BEDROCK_API_KEY'))
        else:
            configured = False
        return {'status': 'configuration_present' if configured else 'misconfigured',
                'provider': provider, 'embedding_model': 'BAAI/bge-m3',
                'embedding_loaded': embedding_ready,
                'note': 'Configuration only; does not verify model weights or provider connectivity'}

    @app.post('/v1/generate', dependencies=[Depends(authorize)])
    def generate(body: GenerateRequest) -> dict[str, Any]:
        if len(json.dumps(body.payload, ensure_ascii=False).encode('utf-8')) > 2_000_000:
            raise HTTPException(413, 'Payload exceeds 2 MB')
        contract = CONTRACTS.get(body.schema_name)
        if not contract or contract[0] != body.task:
            raise HTTPException(422, 'Unknown task/schema combination')
        try:
            result = gateway_factory().generate_json(task=body.task, schema_name=body.schema_name,
                schema=named_contract(contract[1]), system_prompt=body.system_prompt, payload=body.payload)
            return asdict(result)
        except GatewayConfigurationError as exc:
            raise HTTPException(503, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(502, 'AI generation failed') from exc

    @app.post('/v1/embed', dependencies=[Depends(authorize)])
    def embed(body: EmbedRequest) -> dict[str, Any]:
        nonlocal embedder, embedding_ready
        if any(not value.strip() or len(value) > 30000 for value in body.texts):
            raise HTTPException(422, 'Texts must be non-empty and at most 30000 characters')
        try:
            with embed_lock:
                if embedder is None:
                    embedder = embedding_factory()
                items = embedder.embed(body.texts)
                embedding_ready = True
            return {'data': [asdict(item) for item in items]}
        except Exception as exc:
            raise HTTPException(503, 'Embedding model unavailable') from exc

    @app.on_event('startup')
    def warm_embedding() -> None:
        # PTSSAM_BGE_WARM=1 loads BGE-M3 at startup so the first request and /health/ready reflect the model.
        if os.environ.get('PTSSAM_BGE_WARM', '0') != '1':
            return
        def load() -> None:
            nonlocal embedder, embedding_ready
            try:
                with embed_lock:
                    if embedder is None:
                        embedder = embedding_factory()
                    embedder.embed(['발표 연습을 준비합니다.'])
                    embedding_ready = True
            except Exception as exc:
                print(f'BGE-M3 warm-up failed: {type(exc).__name__}: {exc}', flush=True)
        threading.Thread(target=load, daemon=True, name='bge-warm').start()

    return app


app = create_app()
