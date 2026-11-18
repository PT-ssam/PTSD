"""Vector cleanup on proposal/round deletion (PTSD-96).

SQLite tests always run. The MariaDB test runs against the real local container only when
PTSSAM_MARIADB_TESTS=1 (credentials from poc-realtime-qna/.env); it writes rows under a throw-away
test project/namespace and removes them, never touching other rows.
"""
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from src.ai_eval import proposals
from src.ai_eval.local_vector_store import LocalVectorStore

UNIT = tuple([1.0] + [0.0] * 3)


class SqliteCleanupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = self.tmp.name + '/vectors.sqlite3'
        self.env = patch.dict(os.environ, {'PTSSAM_VECTOR_BACKEND': 'sqlite', 'PTSSAM_VECTOR_DB_PATH': self.path})
        self.env.start()

    def tearDown(self):
        self.env.stop(); self.tmp.cleanup()

    def store(self, namespace):
        return LocalVectorStore(self.path, namespace=namespace, model_id='m', dimensions=4)

    def test_proposal_cleanup_removes_doc_pool_and_round_namespaces_only(self):
        pid, other = 'p_1', 'pX1'   # '_' must not act as a LIKE wildcard ('doc:p_1:' must not match 'doc:pX1:')
        names = [f'doc:{pid}:abc', f'doc:{pid}:old', f'pq:{pid}', 'q:r1', f'doc:{other}:abc', f'pq:{other}', 'q:r2']
        for name in names:
            self.store(name).upsert(vector_id='v', vector=UNIT, metadata={})
        proposals._cleanup_deleted_vectors(pid, ['r1'])
        counts = {name: self.store(name).count() for name in names}
        self.assertEqual(counts, {f'doc:{pid}:abc': 0, f'doc:{pid}:old': 0, f'pq:{pid}': 0, 'q:r1': 0,
                                  f'doc:{other}:abc': 1, f'pq:{other}': 1, 'q:r2': 1})

    def test_round_vectors_helper(self):
        for name in ('q:r1', 'q:r2'):
            self.store(name).upsert(vector_id='v', vector=UNIT, metadata={})
        proposals.delete_round_vectors('r1')
        self.assertEqual((self.store('q:r1').count(), self.store('q:r2').count()), (0, 1))
        with patch.object(proposals, '_delete_vectors', side_effect=OSError('db down')):
            proposals.delete_round_vectors('r2')   # never raises


@unittest.skipUnless(os.environ.get('PTSSAM_MARIADB_TESTS') == '1', 'set PTSSAM_MARIADB_TESTS=1 to use the local MariaDB')
class MariaDBCleanupTest(unittest.TestCase):
    """Real ai_vectors_1024 rows: insert under a test project, delete through the app paths, expect 0 left."""

    def setUp(self):
        from dotenv import dotenv_values
        values = dotenv_values(Path(__file__).resolve().parents[1] / '.env')
        settings = {k: v for k, v in values.items() if k.startswith('PTSSAM_MARIADB_') and v}
        self.env = patch.dict(os.environ, {**settings, 'PTSSAM_VECTOR_BACKEND': 'mariadb'})
        self.env.start()
        from src.ai_eval.mariadb_vector_store import MariaDBVectorStore
        self.Store = MariaDBVectorStore
        self.pid = f'zz-test-vecdel-{uuid.uuid4().hex[:8]}'
        self.r1, self.r2 = f'zz-test-r1-{uuid.uuid4().hex[:8]}', f'zz-test-r2-{uuid.uuid4().hex[:8]}'
        self.vector = [1.0] + [0.0] * 1023

    def tearDown(self):
        try:   # belt and braces: nothing from this test may survive
            proposals._delete_vectors(namespaces=[f'pq:{self.pid}', f'q:{self.r1}', f'q:{self.r2}'],
                                      prefixes=[f'doc:{self.pid}:'], project_id=self.pid)
        finally:
            self.env.stop()

    def put(self, namespace, kind, session_id=None, project_id='same'):
        self.Store(namespace=namespace, model_id='zz-test-model', dimensions=1024, kind=kind,
                   project_id=self.pid if project_id == 'same' else project_id,
                   session_id=session_id).upsert_many([('v1', self.vector, {'t': 1}), ('v2', self.vector, {'t': 2})])

    def remaining(self):
        store = self.Store(namespace='zz-unused', model_id='zz-test-model', dimensions=1024)
        with store._connect() as db, db.cursor() as cur:
            cur.execute(f'''SELECT COUNT(*) FROM {store._table} WHERE project_id=%s OR namespace IN (%s,%s,%s)
                            OR namespace LIKE %s OR session_id IN (%s,%s)''',
                        (self.pid, f'pq:{self.pid}', f'q:{self.r1}', f'q:{self.r2}', f'doc:{self.pid}:%', self.r1, self.r2))
            return cur.fetchone()[0]

    def test_proposal_and_round_deletion_leave_no_rows(self):
        self.put(f'doc:{self.pid}:abc', 'DOCUMENT')
        self.put(f'pq:{self.pid}', 'QUESTION')
        self.put(f'q:{self.r1}', 'QUESTION', session_id=self.r1)
        self.put(f'doc:{self.pid}:orphan', 'DOCUMENT', project_id=None)   # namespace-only match
        self.assertEqual(self.remaining(), 8)
        proposals._cleanup_deleted_vectors(self.pid, [self.r1])
        self.assertEqual(self.remaining(), 0)

        self.put(f'q:{self.r2}', 'QUESTION', session_id=self.r2, project_id=None)
        self.assertEqual(self.remaining(), 2)
        proposals.delete_round_vectors(self.r2)
        self.assertEqual(self.remaining(), 0)


if __name__ == '__main__':
    unittest.main()
