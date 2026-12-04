import os
import unittest
import uuid

from dotenv import dotenv_values

# .env 전체를 불러오면 다른 테스트의 환경변수(토큰·저장소 경로 등)가 바뀐다. MariaDB 접속값만 가져온다.
for _key, _value in dotenv_values('.env').items():
    if _key.startswith('PTSSAM_MARIADB_') and _value and _key not in os.environ:
        os.environ[_key] = _value

from src.ai_eval.mariadb_vector_store import MariaDBVectorStore, VectorStoreConfigurationError


def _store(namespace):
    return MariaDBVectorStore(namespace=namespace, model_id='test-model', dimensions=1024, kind='QUESTION',
                              session_id='test')


@unittest.skipUnless(os.environ.get('PTSSAM_MARIADB_PASSWORD'), 'local MariaDB is not configured')
class MariaDBVectorStoreTest(unittest.TestCase):
    def setUp(self):
        try:
            self.store = _store(f'test:{uuid.uuid4()}')
        except VectorStoreConfigurationError as exc:
            self.skipTest(str(exc))

    def tearDown(self):
        with self.store._connect() as db, db.cursor() as cur:
            cur.execute(f'DELETE FROM {self.store._table} WHERE namespace=%s', (self.store.namespace,))

    def test_upsert_query_and_filters(self):
        a, b, c = [0.0] * 1024, [0.0] * 1024, [0.0] * 1024
        a[0] = 1.0
        b[0], b[1] = 0.9, 0.1
        c[2] = 1.0
        self.store.upsert_many([('a', a, {'criterion_key': 'K1'}), ('b', b, {'criterion_key': 'K2'}),
                                ('c', c, {'criterion_key': 'K1'})])
        self.assertEqual(self.store.count(), 3)
        results = self.store.query(vector=a, filters={}, limit=3)
        self.assertEqual([r['vector_id'] for r in results], ['a', 'b', 'c'])
        self.assertAlmostEqual(results[0]['score'], 1.0, places=5)
        self.assertGreater(results[1]['score'], 0.85)
        self.assertLess(results[2]['score'], 0.1)
        filtered = self.store.query(vector=a, filters={'criterion_key': 'K1'}, limit=3)
        self.assertEqual([r['vector_id'] for r in filtered], ['a', 'c'])
        # Upsert replaces instead of duplicating.
        self.store.upsert(vector_id='a', vector=c, metadata={'criterion_key': 'K3'})
        self.assertEqual(self.store.count(), 3)
        self.assertEqual(self.store.query(vector=c, filters={}, limit=1)[0]['metadata'], {'criterion_key': 'K3'})

    def test_namespaces_are_isolated(self):
        other = _store(f'test:{uuid.uuid4()}')
        vector = [1.0] + [0.0] * 1023
        other.upsert(vector_id='x', vector=vector, metadata={})
        try:
            self.assertEqual(self.store.query(vector=vector, filters={}, limit=5), [])
        finally:
            with other._connect() as db, db.cursor() as cur:
                cur.execute(f'DELETE FROM {other._table} WHERE namespace=%s', (other.namespace,))

    def test_rejects_unsafe_filter_key(self):
        with self.assertRaises(ValueError):
            self.store.query(vector=[1.0] + [0.0] * 1023, filters={"x') OR 1=1 --": 'y'}, limit=1)


if __name__ == '__main__':
    unittest.main()
