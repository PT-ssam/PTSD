import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from src.ai_eval import be_chunk_search

JOB_ID = "36ca663d-3b8e-4eeb-8e6e-43a06edf9195"


@pytest.fixture
def provider(monkeypatch):
    model = Mock(model_id='BAAI/bge-m3')
    model.embed.return_value = [SimpleNamespace(vector=[1.0, *([0.0] * 1023)])]
    monkeypatch.setattr(be_chunk_search, 'embedding_provider', lambda: model)
    monkeypatch.setenv('PTSSAM_BE_BASE_URL', 'http://backend:8080/')
    monkeypatch.setenv('DOCUMENT_JOB_CALLBACK_TOKEN', 'worker-test-token')
    return model


def test_search_preserves_original_source_ranges(provider):
    """같은 BGE-M3 모델과 토큰으로 검색하고 원문·좌표를 그대로 전달한다."""
    evidence = {'chunkId': '8', 'fileId': '3', 'text': '근거',
                'sourceRefs': [{'elementId': 'e1', 'loc': {'page': 12, 'bbox': [0, 0, 10, 5]},
                                'textRange': {'start': 0, 'end': 2}}]}

    def respond(request):
        assert request.method == 'POST'
        assert str(request.url) == 'http://backend:8080/api/internal/project/7/chunks/search'
        assert request.headers['authorization'] == 'Bearer worker-test-token'
        payload = json.loads(request.content)
        assert payload['jobId'] == JOB_ID
        assert 'sessionId' not in payload
        assert payload['fileIds'] == ['3']
        assert payload['topK'] == 2
        assert payload['model'] == 'BAAI/bge-m3'
        assert payload['queryEmbedding'] == provider.embed.return_value[0].vector
        return httpx.Response(200, json={'data': {'indexStatus': 'READY', 'chunks': [evidence]}})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert be_chunk_search.search_project_chunks('7', ' 질의 ', job_id=JOB_ID, file_ids=['3'], top_k=2, client=client) == {
            'indexStatus': 'READY', 'chunks': [evidence]}
    provider.embed.assert_called_once_with(['질의'])


@pytest.mark.parametrize('state', ['READY', 'PENDING', 'FAILED', 'MODEL_MISMATCH'])
def test_index_state_is_not_lost(provider, state):
    """검색 결과가 비어도 준비 대기·실패·모델 불일치를 구분한다."""
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
            200, json={'data': {'indexStatus': state, 'chunks': []}}))) as client:
        assert be_chunk_search.search_project_chunks('7', '질의', session_id='9', client=client)['indexStatus'] == state


def test_without_service_token_does_not_embed_or_call(provider, monkeypatch):
    """서비스 토큰이 없으면 임베딩이나 조회를 실행하지 않는다."""
    monkeypatch.delenv('DOCUMENT_JOB_CALLBACK_TOKEN')
    monkeypatch.delenv('PTSSAM_BE_CALLBACK_TOKEN', raising=False)
    with pytest.raises(ValueError, match='서비스 토큰'):
        be_chunk_search.search_project_chunks('7', '질의', job_id=JOB_ID)
    provider.embed.assert_not_called()


def test_requires_exactly_one_scope(provider):
    """작업·세션 식별자 없이 공용 토큰만으로 검색하지 않는다."""
    for scope in ({}, {'job_id': JOB_ID, 'session_id': '9'}):
        with pytest.raises(ValueError, match='중 하나'):
            be_chunk_search.search_project_chunks('7', '질의', **scope)
    provider.embed.assert_not_called()
