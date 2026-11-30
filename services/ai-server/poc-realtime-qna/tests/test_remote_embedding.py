import os
import unittest
from unittest.mock import patch

import httpx

from src.ai_eval import inference_client
from src.ai_eval import embeddings
from src.ai_eval.embeddings import BGEM3Provider, configured_embedding_provider, remote_embedding_endpoint
from src.ai_eval.inference_client import InferenceClient

TOKEN = 'b' * 40
URL = 'https://embed.example.ts.net'
CLEAR = {'PTSSAM_EMBED_URL': '', 'PTSSAM_EMBED_TOKEN': '', 'PTSSAM_INFERENCE_URL': '', 'PTSSAM_INFERENCE_TOKEN': '',
         'FILE_EMBEDDING_PROVIDER': '', 'FILE_EMBEDDING_URL': '', 'FILE_EMBEDDING_TOKEN': '', 'PTSSAM_LOCAL_EMBEDDING': ''}


def _vector_body(request):
    texts = __import__('json').loads(request.content)['texts']
    return {'data': [{'vector': [1.0] + [0.0] * 1023, 'model_id': 'BAAI/bge-m3', 'dimensions': 1024,
                      'content_sha256': 'h'} for _ in texts]}


class RemoteEmbeddingRoutingTests(unittest.TestCase):
    def test_default_is_in_process(self):
        with patch.dict(os.environ, CLEAR):
            self.assertIsNone(remote_embedding_endpoint())
            self.assertIsInstance(configured_embedding_provider(), BGEM3Provider)

    def test_embed_url_routes_only_embeddings(self):
        from src.ai_eval.bedrock_gateway import configured_gateway
        env = {**CLEAR, 'PTSSAM_EMBED_URL': URL, 'PTSSAM_EMBED_TOKEN': TOKEN, 'PTSSAM_AI_PROVIDER': 'openai', 'OPENAI_API_KEY': 'test-not-a-key'}
        with patch.dict(os.environ, env):
            provider = configured_embedding_provider()
            self.assertIsInstance(provider, InferenceClient)
            self.assertEqual(provider._base_url, URL)
            self.assertNotIsInstance(configured_gateway(), InferenceClient)   # LLM calls stay local

    def test_embed_token_falls_back_to_inference_token(self):
        with patch.dict(os.environ, {**CLEAR, 'PTSSAM_EMBED_URL': URL, 'PTSSAM_INFERENCE_TOKEN': TOKEN}):
            self.assertEqual(remote_embedding_endpoint(), (URL, TOKEN))


class FileWorkerFallbackAndLocalGuardTests(unittest.TestCase):
    """11/30 dev: ai-server 분석이 원격 설정이 없어 BGE-M3 를 파드 안에 올리다 OOMKilled 됐다."""

    FILE = {'FILE_EMBEDDING_PROVIDER': 'remote', 'FILE_EMBEDDING_URL': URL, 'FILE_EMBEDDING_TOKEN': TOKEN}

    def test_analysis_reuses_the_file_worker_remote(self):
        with patch.dict(os.environ, {**CLEAR, **self.FILE}):
            self.assertEqual(remote_embedding_endpoint(), (URL, TOKEN))
            provider = configured_embedding_provider()
            self.assertIsInstance(provider, InferenceClient)
            self.assertEqual(provider._base_url, URL)

    def test_file_worker_url_is_used_only_in_remote_mode(self):
        with patch.dict(os.environ, {**CLEAR, **self.FILE, 'FILE_EMBEDDING_PROVIDER': 'local'}):
            self.assertIsNone(remote_embedding_endpoint())

    def test_explicit_embed_url_wins_over_the_file_worker(self):
        other = 'https://other.example.ts.net'
        with patch.dict(os.environ, {**CLEAR, **self.FILE, 'PTSSAM_EMBED_URL': other, 'PTSSAM_EMBED_TOKEN': TOKEN}):
            self.assertEqual(remote_embedding_endpoint()[0], other)

    def test_trailing_v1_embed_is_stripped(self):
        for url in (URL + '/v1/embed', URL + '/v1/embed/', URL + '/'):
            with self.subTest(url=url), patch.dict(os.environ, {**CLEAR, **self.FILE, 'FILE_EMBEDDING_URL': url}):
                self.assertEqual(remote_embedding_endpoint()[0], URL)
            self.assertEqual(InferenceClient(base_url=url, token=TOKEN)._base_url, URL)

    def test_local_guard_raises_instead_of_loading_the_model(self):
        with patch.dict(os.environ, {**CLEAR, 'PTSSAM_LOCAL_EMBEDDING': 'off'}), \
                patch.object(embeddings, 'BGEM3Provider') as local:
            with self.assertRaisesRegex(embeddings.EmbeddingConfigurationError, 'PTSSAM_LOCAL_EMBEDDING=off'):
                configured_embedding_provider()
            with self.assertRaisesRegex(embeddings.EmbeddingConfigurationError, 'PTSSAM_EMBED_URL'):
                embeddings.query_embedding_provider()
        local.assert_not_called()

    def test_query_embedding_stays_local_by_default_but_uses_remote_when_told(self):
        with patch.dict(os.environ, {**CLEAR, **self.FILE}), patch.object(embeddings, 'BGEM3Provider') as local:
            embeddings.query_embedding_provider()                     # 기본: 로컬(검색용 모델 분리 유지)
            local.assert_called_once()
        with patch.dict(os.environ, {**CLEAR, **self.FILE, 'PTSSAM_LOCAL_EMBEDDING': 'off'}):
            self.assertIsInstance(embeddings.query_embedding_provider(), InferenceClient)   # 로컬 금지 → 원격
        with patch.dict(os.environ, {**CLEAR, 'PTSSAM_EMBED_URL': URL, 'PTSSAM_EMBED_TOKEN': TOKEN}):
            self.assertIsInstance(embeddings.query_embedding_provider(), InferenceClient)   # 명시 → 원격


class EmbedRetryTests(unittest.TestCase):
    def setUp(self):
        self.sleep = patch.object(inference_client.time, 'sleep')
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()

    def _client(self, handler):
        return InferenceClient(base_url=URL, token=TOKEN, transport=httpx.MockTransport(handler))

    def test_retries_tunnel_errors_then_succeeds(self):
        calls = []
        def handler(request):
            calls.append(1)
            if len(calls) == 1:
                raise httpx.ConnectError('tunnel down', request=request)
            if len(calls) == 2:
                return httpx.Response(502)
            return httpx.Response(200, json=_vector_body(request))
        self.assertEqual(len(self._client(handler).embed(['안녕'])), 1)
        self.assertEqual(len(calls), 3)

    def test_gives_up_after_retries(self):
        calls = []
        def handler(request):
            calls.append(1)
            return httpx.Response(503)
        with patch.dict(os.environ, {'PTSSAM_EMBED_RETRIES': '1'}), self.assertRaises(httpx.HTTPStatusError):
            self._client(handler).embed(['안녕'])
        self.assertEqual(len(calls), 2)

    def test_client_errors_are_not_retried(self):
        calls = []
        def handler(request):
            calls.append(1)
            return httpx.Response(401)
        with self.assertRaises(httpx.HTTPStatusError):
            self._client(handler).embed(['안녕'])
        self.assertEqual(len(calls), 1)


class SharedClientTests(unittest.TestCase):
    def test_reuses_one_pooled_client_per_endpoint(self):
        a = InferenceClient(base_url=URL, token=TOKEN)._client()
        b = InferenceClient(base_url=URL, token=TOKEN)._client()
        c = InferenceClient(base_url=URL, token=TOKEN, proxy='http://127.0.0.1:1056')._client()
        self.assertIs(a, b)
        self.assertIsNot(a, c)

    def test_proxy_from_env(self):
        with patch.dict(os.environ, {'PTSSAM_EMBED_PROXY': 'http://127.0.0.1:1056'}):
            self.assertEqual(InferenceClient(base_url=URL, token=TOKEN)._proxy, 'http://127.0.0.1:1056')

    def test_service_hides_api_docs(self):
        from fastapi.testclient import TestClient
        from src.ai_eval.inference_service import create_app
        client = TestClient(create_app(embedding_factory=object))
        for path in ('/docs', '/redoc', '/openapi.json'):
            self.assertEqual(client.get(path).status_code, 404)
        self.assertEqual(client.get('/health/live').status_code, 200)


if __name__ == '__main__':
    unittest.main()
