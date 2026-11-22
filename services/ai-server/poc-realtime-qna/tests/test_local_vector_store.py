import tempfile
import unittest
from pathlib import Path

from src.ai_eval.local_vector_store import LocalVectorStore


class LocalVectorStoreTest(unittest.TestCase):
    def test_persistence_isolation_and_filtering(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'vectors.sqlite3'
            store = LocalVectorStore(path, namespace='v1', model_id='model-a', dimensions=2)
            store.upsert(vector_id='one', vector=[3, 0], metadata={'project_id': 'p1'})
            store.upsert(vector_id='two', vector=[0, 1], metadata={'project_id': 'p2'})
            reopened = LocalVectorStore(path, namespace='v1', model_id='model-a', dimensions=2)
            self.assertEqual(reopened.query(vector=[1, 0], filters={'project_id': 'p1'}, limit=2)[0]['score'], 1.0)
            self.assertEqual(len(reopened.query(vector=[1, 0], filters={'project_id': 'missing'}, limit=2)), 0)
            other = LocalVectorStore(path, namespace='v2', model_id='model-b', dimensions=2)
            self.assertEqual(other.query(vector=[1, 0], filters={}, limit=2), [])
            with self.assertRaises(ValueError):
                LocalVectorStore(path, namespace='v1', model_id='model-b', dimensions=2)
            with self.assertRaises(ValueError):
                reopened.upsert(vector_id='bad', vector=[1, 2, 3], metadata={})

    def test_upsert_and_tie_order(self):
        with tempfile.TemporaryDirectory() as directory:
            store = LocalVectorStore(Path(directory) / 'index.db', namespace='x', model_id='m', dimensions=2)
            store.upsert(vector_id='b', vector=[1, 0], metadata={'v': 1})
            store.upsert(vector_id='a', vector=[1, 0], metadata={'v': 1})
            self.assertEqual([row['vector_id'] for row in store.query(vector=[1, 0], filters={}, limit=2)], ['a', 'b'])
            store.upsert(vector_id='a', vector=[0, 1], metadata={'v': 2})
            self.assertEqual(store.query(vector=[1, 0], filters={'v': 2}, limit=1)[0]['score'], 0.0)


if __name__ == '__main__':
    unittest.main()
