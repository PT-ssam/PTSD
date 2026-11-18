import unittest
from unittest.mock import patch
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
