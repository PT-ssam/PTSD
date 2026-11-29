import unittest
from unittest.mock import Mock, patch
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from src.ai_eval import embeddings

from src.ai_eval.embeddings import BGEM3Provider, cosine_similarity


class FakeBGE:
    def encode(self, texts, **kwargs):
        return [[1.0, 1.0] + [0.0] * 1022 for _ in texts]


class BGEEmbeddingTests(unittest.TestCase):
    def test_concurrent_providers_share_one_loaded_model(self):
        created = []
        def factory(*args, **kwargs):
            model = FakeBGE()
            created.append(model)
            return model
        with patch.dict(embeddings._MODEL_CACHE, {}, clear=True), patch.dict(
            'sys.modules', {'sentence_transformers': SimpleNamespace(SentenceTransformer=factory)}
        ):
            providers = [BGEM3Provider() for _ in range(8)]
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(lambda p: p.embed(['동시 요청']), providers))
            self.assertEqual(len(created), 1)
            self.assertTrue(all(p._model is created[0] for p in providers))
            self.assertTrue(all(p._encode_lock is providers[0]._encode_lock for p in providers))

    def test_query_embedding_uses_its_own_local_model_with_remote_file_worker(self):
        """문서 워커가 원격이어도 검색은 지정된 로컬 모델만 연다."""
        from src.file_jobs import embedding as file_embedding

        factory = Mock(return_value=FakeBGE())
        worker = Mock()
        with patch.dict('os.environ', {
            'FILE_EMBEDDING_PROVIDER': 'remote',
            'FILE_EMBEDDING_URL': 'https://file-worker.invalid',
            'FILE_EMBEDDING_TOKEN': 'test-file-token',
            'PTSSAM_INFERENCE_URL': 'https://legacy-inference.invalid',
            'PTSSAM_QUERY_BGE_MODEL_PATH': '/models/bge-m3',
            'PTSSAM_BGE_MODEL_PATH': '/models/legacy',
            'PTSSAM_BGE_LOCAL_FILES_ONLY': '0',
            'PTSSAM_BGE_DEVICE': 'cpu',
        }, clear=True), patch.dict(embeddings._MODEL_CACHE, {}, clear=True), patch.dict(
            'sys.modules', {'sentence_transformers': SimpleNamespace(SentenceTransformer=factory)}
        ), patch('src.ai_eval.inference_client.InferenceClient', return_value=worker) as remote:
            query = embeddings.query_embedding_provider()
            factory.assert_not_called()
            [result] = query.embed(['질문 검색'])
            self.assertEqual((result.model_id, result.dimensions), ('BAAI/bge-m3', 1024))
            factory.assert_called_once_with('/models/bge-m3', device='cpu', local_files_only=True)
            remote.assert_not_called()
            self.assertIs(file_embedding.embedding_provider(), worker)
            remote.assert_called_once_with(
                base_url='https://file-worker.invalid', token='test-file-token', embedding_retries=0,
            )

    def test_query_embedding_defaults_to_the_cached_model_and_rejects_blank_path(self):
        """전용 경로를 생략하면 기본 BGE-M3 캐시를 사용하고 빈 문자열은 거절한다."""
        factory = Mock(return_value=FakeBGE())
        with patch.dict('os.environ', {'PTSSAM_BGE_MODEL_PATH': '/models/file-worker'}, clear=True), patch.dict(
            embeddings._MODEL_CACHE, {}, clear=True
        ), patch.dict('sys.modules', {'sentence_transformers': SimpleNamespace(SentenceTransformer=factory)}):
            embeddings.query_embedding_provider().embed(['질문 검색'])
        factory.assert_called_once_with('BAAI/bge-m3', device=None, local_files_only=True)
        with patch.dict('os.environ', {'PTSSAM_QUERY_BGE_MODEL_PATH': ' '}):
            with self.assertRaisesRegex(embeddings.EmbeddingConfigurationError, 'PTSSAM_QUERY_BGE_MODEL_PATH'):
                embeddings.query_embedding_provider()

    def test_dense_embeddings_are_normalized_and_identified(self):
        rows = BGEM3Provider(model=FakeBGE()).embed(['운영 계획', 'implementation'])
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].model_id, 'BAAI/bge-m3')
        self.assertEqual(rows[0].dimensions, 1024)
        self.assertAlmostEqual(cosine_similarity(rows[0].vector, rows[1].vector), 1.0)
        self.assertNotEqual(rows[0].content_sha256, rows[1].content_sha256)

    def test_invalid_vectors_and_blank_text_are_rejected(self):
        class Invalid:
            def encode(self, texts, **kwargs):
                return [[1.0] for _ in texts]
        with self.assertRaises(ValueError):
            BGEM3Provider(model=FakeBGE()).embed([' '])
        with self.assertRaises(RuntimeError):
            BGEM3Provider(model=Invalid()).embed(['text'])


if __name__ == '__main__':
    unittest.main()
