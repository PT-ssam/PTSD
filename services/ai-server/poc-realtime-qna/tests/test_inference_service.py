import os
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from src.ai_eval.inference_service import create_app
from src.ai_eval.bedrock_gateway import StructuredModelResult
from src.ai_eval.embeddings import EmbeddedText

TOKEN = 'a' * 40

class Gateway:
    def generate_json(self, **kwargs):
        return StructuredModelResult(data={'status': 'complete'}, model_id='fake', latency_ms=1, retry_count=0)

class Embedder:
    def embed(self, texts):
        return [EmbeddedText((1.0,) + (0.0,) * 1023, 'BAAI/bge-m3', 1024, 'hash') for _ in texts]

class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.patch = patch.dict(os.environ, {'PTSSAM_INFERENCE_TOKEN': TOKEN}, clear=False)
        self.patch.start()
        self.client = TestClient(create_app(gateway_factory=Gateway, embedding_factory=Embedder))

    def tearDown(self):
        self.client.close()
        self.patch.stop()

    def test_credentials_and_contract_allowlist(self):
        self.assertEqual(self.client.get('/health/live').status_code, 200)
        self.assertEqual(self.client.get('/health/ready').status_code, 401)
        headers = {'Authorization': 'Bearer ' + TOKEN}
        bad = self.client.post('/v1/generate', headers=headers, json={
            'task': 'judge_evaluation', 'schema_name': 'ptssam_initial_question_batch',
            'system_prompt': 'prompt', 'payload': {}})
        self.assertEqual(bad.status_code, 422)
        good = self.client.post('/v1/generate', headers=headers, json={
            'task': 'initial_questions', 'schema_name': 'ptssam_initial_question_batch',
            'system_prompt': 'prompt', 'payload': {}})
        self.assertEqual(good.status_code, 200)
        self.assertEqual(good.json()['model_id'], 'fake')

    def test_embedding_is_lazy_and_cached(self):
        headers = {'Authorization': 'Bearer ' + TOKEN}
        self.assertFalse(self.client.get('/health/ready', headers=headers).json()['embedding_loaded'])
        response = self.client.post('/v1/embed', headers=headers, json={'texts': ['hello']})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['data'][0]['dimensions'], 1024)
        self.assertTrue(self.client.get('/health/ready', headers=headers).json()['embedding_loaded'])

    def test_unconfigured_service_token_fails_closed(self):
        with patch.dict(os.environ, {'PTSSAM_INFERENCE_TOKEN': ''}):
            self.assertEqual(self.client.get('/health/ready').status_code, 503)

class InferenceClientTests(unittest.TestCase):
    def test_remote_requires_https_and_uses_service_token(self):
        import httpx
        from src.ai_eval.inference_client import InferenceClient
        from src.ai_eval.bedrock_gateway import GatewayConfigurationError
        with self.assertRaises(GatewayConfigurationError):
            InferenceClient(base_url='http://example.com', token=TOKEN)
        def handle(request):
            self.assertEqual(request.headers['Authorization'], 'Bearer ' + TOKEN)
            return httpx.Response(200, json={'status': 'configuration_present'})
        client = InferenceClient(base_url='http://127.0.0.1:8011', token=TOKEN,
                                 transport=httpx.MockTransport(handle))
        self.assertEqual(client.readiness()['status'], 'configuration_present')
