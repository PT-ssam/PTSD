"""AI 저장소 DB 백엔드(dbconn)와 pgvector 저장소 테스트 — SQLite와 PostgreSQL 양쪽에서 같은 시나리오를 돌린다.

PostgreSQL 쪽은 PTSSAM_TEST_PG_DSN 이 있을 때만 돈다(tests/conftest.py 참고).
"""
import json
import os
import random
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from src.ai_eval import dbconn
from src.ai_eval.local_vector_store import LocalVectorStore
from src.ai_eval.session_store import SessionStore
from src.ai_eval.sqlite_store import LocalEvaluationStore

PG_DSN = os.environ.get('PTSSAM_TEST_PG_DSN', '').strip()
needs_pg = unittest.skipUnless(PG_DSN, 'PTSSAM_TEST_PG_DSN 이 없어 PostgreSQL 테스트를 건너뜀')


class TranslatorTest(unittest.TestCase):
    """DB 없이 SQL 변환만 본다."""

    def plan(self, sql):
        conn = dbconn.PgConnection.__new__(dbconn.PgConnection)
        conn.schema, conn._conn = 'ai', None
        return conn._plan(sql)

    def test_placeholders_and_literals(self):
        kind, statements, *_ = self.plan("SELECT * FROM t WHERE a=? AND b LIKE '50%?' AND c IS ?")
        self.assertEqual(kind, 'sql')
        self.assertEqual(statements[-1],
                         "SELECT * FROM t WHERE a=%s AND b ILIKE '50%%?' AND c IS NOT DISTINCT FROM %s")

    def test_functions(self):
        sql = self.plan("SELECT json_extract(s.state_json,'$.round_no') rn, MAX(a, ?), MAX(b), datetime('now','-7 days') "
                        "FROM s WHERE json_extract(s.state_json,'$.kind')='round'")[1][-1]
        self.assertIn("(s.state_json::jsonb #> '{round_no}') rn", sql)
        self.assertIn("(s.state_json::jsonb #>> '{kind}')='round'", sql)
        self.assertIn('GREATEST(a, %s)', sql)
        self.assertIn('MAX(b)', sql)
        self.assertIn("json_build_object('a', a)", self.plan("UPDATE t SET j=json_object('a', a)")[1][-1])
        self.assertIn("- interval '7 day'", sql)
        self.assertIn("to_char((now() AT TIME ZONE 'UTC') + interval '1 day', 'YYYY-MM-DD')",
                      self.plan("SELECT date('now','+1 day')")[1][-1])
        self.assertIn('\'YYYY"-"MM"-"DD"T"HH24":"MI":"SS"Z"\'',
                      self.plan("SELECT strftime('%Y-%m-%dT%H:%M:%SZ','now')")[1][-1])

    def test_control_statements(self):
        self.assertEqual(self.plan('PRAGMA foreign_keys=ON')[0], 'static')
        self.assertEqual(self.plan('BEGIN')[0], 'begin')
        self.assertIn('pg_advisory_xact_lock', self.plan('BEGIN IMMEDIATE')[1][0])
        self.assertEqual(self.plan('COMMIT')[0], 'commit')
        self.assertEqual(self.plan('ROLLBACK')[0], 'rollback')

    def test_split_script_keeps_semicolons_in_literals(self):
        self.assertEqual(dbconn.split_script("INSERT INTO t VALUES('a;b'); -- x;\nSELECT 1;"),
                         ["INSERT INTO t VALUES('a;b')", 'SELECT 1'])

    def test_default_backend_is_sqlite(self):
        with patch.dict(os.environ, {}, clear=True):
            saved = dict(dbconn._overrides)
            dbconn._overrides.clear()
            try:
                self.assertEqual(dbconn.backend(), 'sqlite')
            finally:
                dbconn._overrides.update(saved)


class BackendCase:
    """SQLite / PostgreSQL 서브클래스가 같은 테스트를 돈다."""
    backend = 'sqlite'

    def setUp(self):
        self._saved = dict(dbconn._overrides)
        if self.backend == 'postgres':
            dbconn.configure(backend='postgres', dsn=PG_DSN, schema='ptssam_test', schema_per_path=True)
        else:
            dbconn.configure(backend='sqlite')
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'store.sqlite3'

    def tearDown(self):
        dbconn._overrides.clear()
        dbconn._overrides.update(self._saved)
        self.tmp.cleanup()

    def connect(self):
        db = dbconn.connect(self.path)
        db.row_factory = __import__('sqlite3').Row
        return db

    def test_session_store_contract(self):
        store = SessionStore(self.path)
        for session in ('one', 'two'):
            store.add_question(session, 'q1', 'cost', 'How much?')
            store.add_question(session, 'q2', 'cost', 'Explain cost')
        with self.assertRaises(dbconn.IntegrityError):
            store.add_question('one', 'q1', 'cost', 'dup')
        failure = {'status': 'incomplete', 'criterion_key': 'cost'}
        self.assertEqual(store.record('one', 'q1', 'stt', 'STT_FAILURE', None, None)['failed_attempt_count'], 0)
        store.record('one', 'q1', 'a1', 'VALID_TRANSCRIPT', 'answer', failure)
        result = SessionStore(self.path).record('one', 'q2', 'a2', 'NO_RESPONSE', None, None)
        self.assertTrue(result['related_questions_blocked'])
        self.assertEqual(result['failed_attempt_count'], 2)
        self.assertEqual(store.list_questions('two')[0]['failed_attempt_count'], 0)
        self.assertIsInstance(store.list_questions('one')[0]['failed_attempt_count'], int)

    def test_evaluation_store_ping(self):
        self.assertTrue(LocalEvaluationStore(self.path).ping())

    def test_sqlite_dialect_features(self):
        db = self.connect()
        db.executescript('''CREATE TABLE IF NOT EXISTS t_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, n INTEGER DEFAULT 0, score REAL,
            state_json TEXT, owner TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE IF NOT EXISTS t_kv(k TEXT PRIMARY KEY, v TEXT, hits INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS t_items_n ON t_items(n);''')
        for _ in range(2):   # 컬럼 추가 마이그레이션은 두 번 돌아도 된다
            if 'extra' not in {row['name'] for row in db.execute('PRAGMA table_info(t_items)')}:
                db.execute('ALTER TABLE t_items ADD COLUMN extra TEXT')
        with db:
            for name in ('b', 'a', 'c'):
                db.execute('INSERT INTO t_items(name, n, score, state_json, owner) VALUES(?,?,?,?,?)',
                           (name, True, 0.5, json.dumps({'kind': 'round', 'round_no': 3}), None))
            db.execute('INSERT OR IGNORE INTO t_items(name) VALUES(?)', ('a',))
            db.execute('INSERT OR REPLACE INTO t_kv VALUES(?,?,?)', ('k', 'v1', 1))
            db.execute('INSERT OR REPLACE INTO t_kv VALUES(?,?,?)', ('k', 'v2', 1))
            db.execute('INSERT INTO t_kv(k, v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET hits=hits+1, v=excluded.v',
                       ('k', 'v3'))
            db.execute('UPDATE t_items SET n=MAX(n, ?) WHERE owner IS ? AND name=?', (7, None, 'a'))
        rows = db.execute('SELECT * FROM t_items ORDER BY rowid').fetchall()
        self.assertEqual([row['name'] for row in rows], ['b', 'a', 'c'])
        self.assertEqual(set(rows[0].keys()), {'id', 'name', 'n', 'score', 'state_json', 'owner', 'created_at', 'extra'})
        self.assertEqual((rows[0]['n'], rows[1]['n'], rows[1]['score']), (1, 7, 0.5))
        self.assertRegex(rows[0]['created_at'], r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$')
        self.assertEqual(tuple(db.execute('SELECT v, hits FROM t_kv').fetchone()), ('v3', 2))
        row = db.execute("SELECT json_extract(state_json,'$.round_no') rn, COUNT(*) c, SUM(n) s FROM t_items "
                         "WHERE json_extract(state_json,'$.kind')='round' AND name LIKE ? GROUP BY rn", ('A%',)).fetchone()
        self.assertEqual((row['rn'], row['c'], row['s']), (3, 1, 7))
        self.assertIsInstance(row['s'], int)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM t_items WHERE created_at >= datetime('now','-1 days')")
                         .fetchone()[0], 3)
        self.assertEqual(db.execute('SELECT (COUNT(*) > 0) AS has_rows FROM t_items').fetchone()['has_rows'], 1)
        db.close()

    def test_failed_statement_keeps_the_transaction(self):
        db = self.connect()
        db.executescript('CREATE TABLE IF NOT EXISTS t_tx(k TEXT PRIMARY KEY, v TEXT);')
        with db:
            db.execute('INSERT INTO t_tx VALUES(?,?)', ('a', '1'))
            with self.assertRaises(dbconn.IntegrityError):
                db.execute('INSERT INTO t_tx VALUES(?,?)', ('a', '2'))
            with self.assertRaises(dbconn.OperationalError) as caught:
                db.execute('SELECT * FROM t_missing')
            self.assertIn('no such table', str(caught.exception))
            db.execute('INSERT INTO t_tx VALUES(?,?)', ('b', '1'))
        with self.assertRaises(RuntimeError), db:
            db.execute('INSERT INTO t_tx VALUES(?,?)', ('c', '1'))
            raise RuntimeError('rollback')
        self.assertEqual([row[0] for row in db.execute('SELECT k FROM t_tx ORDER BY k')], ['a', 'b'])
        db.close()

    def test_begin_immediate_serializes_writers(self):
        db = self.connect()
        db.executescript('CREATE TABLE IF NOT EXISTS t_counter(id TEXT PRIMARY KEY, n INTEGER NOT NULL);')
        with db:
            db.execute('INSERT INTO t_counter VALUES(?, 0)', ('c',))
        db.close()
        errors = []

        def bump():
            try:
                for _ in range(10):
                    conn = dbconn.connect(self.path, timeout=30)
                    try:
                        with conn:
                            conn.execute('BEGIN IMMEDIATE')
                            value = conn.execute('SELECT n FROM t_counter WHERE id=?', ('c',)).fetchone()[0]
                            conn.execute('UPDATE t_counter SET n=? WHERE id=?', (value + 1, 'c'))
                    finally:
                        conn.close()
            except Exception as exc:   # noqa: BLE001
                errors.append(exc)
        threads = [threading.Thread(target=bump) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        db = self.connect()
        self.assertEqual(db.execute('SELECT n FROM t_counter').fetchone()[0], 40)
        db.close()


class SqliteBackendTest(BackendCase, unittest.TestCase):
    backend = 'sqlite'


@needs_pg
class PostgresBackendTest(BackendCase, unittest.TestCase):
    backend = 'postgres'

    def test_select_reads_do_not_hold_locks(self):
        """sqlite3 처럼 SELECT 만 한 연결은 트랜잭션을 열지 않는다(다른 연결의 ALTER를 막지 않는다)."""
        db = self.connect()
        db.executescript('CREATE TABLE IF NOT EXISTS t_lock(k TEXT PRIMARY KEY);')
        db.execute('SELECT * FROM t_lock').fetchall()
        self.assertFalse(db.in_transaction)
        other = self.connect()
        other.execute('ALTER TABLE t_lock ADD COLUMN v TEXT')
        other.close()
        db.execute('INSERT INTO t_lock VALUES(?, ?)', ('a', 'b'))
        self.assertTrue(db.in_transaction)
        db.rollback()
        db.close()


def _vectors(seed: int, count: int, dims: int = 1024):
    rng = random.Random(seed)
    return [[rng.uniform(-1, 1) for _ in range(dims)] for _ in range(count)]


@needs_pg
class PgVectorStoreTest(unittest.TestCase):
    SCHEMA = 'ptssam_test_vectors'

    def setUp(self):
        self._saved = dict(dbconn._overrides)
        dbconn.configure(dsn=PG_DSN, schema=self.SCHEMA, schema_per_path=False)
        from src.ai_eval import pg_vector_store
        self.pv = pg_vector_store
        self.pv.delete_vectors(like_patterns=['t:%'], schema=self.SCHEMA)

    def tearDown(self):
        self.pv.delete_vectors(like_patterns=['t:%'], schema=self.SCHEMA)
        dbconn._overrides.clear()
        dbconn._overrides.update(self._saved)

    def store(self, namespace, **kwargs):
        return self.pv.PgVectorStore(namespace=namespace, model_id='m', dimensions=1024, **kwargs)

    def test_results_match_local_vector_store(self):
        vectors = _vectors(7, 40)
        rows = [(f'v{i:02d}', vector, {'criterion_key': 'K1' if i % 3 else 'K2', 'n': i % 2, 'flag': i % 4 == 0})
                for i, vector in enumerate(vectors)]
        pg = self.store('t:parity', kind='QUESTION', project_id='42', session_id='r1')
        pg.upsert_many(rows)
        with tempfile.TemporaryDirectory() as tmp:
            local = LocalVectorStore(Path(tmp) / 'v.sqlite3', namespace='t:parity', model_id='m', dimensions=1024)
            local.upsert_many(rows)
            for query, filters in [(vectors[3], {}), (_vectors(9, 1)[0], {'criterion_key': 'K2'}),
                                   (vectors[10], {'n': 1, 'flag': False}), (vectors[0], {'flag': True})]:
                expected = local.query(vector=query, filters=filters, limit=10)
                got = pg.query(vector=query, filters=filters, limit=10)
                self.assertEqual([r['vector_id'] for r in got], [r['vector_id'] for r in expected])
                for a, b in zip(got, expected):
                    self.assertAlmostEqual(a['score'], b['score'], places=5)
                    self.assertEqual(a['metadata'], b['metadata'])
        self.assertEqual(pg.count(), 40)
        self.assertEqual(pg.query(vector=vectors[0], filters={'n': '1'}, limit=5), [])   # JSON 타입까지 같아야 맞음

    def test_upsert_isolation_and_delete(self):
        a, b = _vectors(1, 2)
        q = self.store('t:q:round-1', kind='QUESTION', project_id='12', session_id='round-1')
        q.upsert(vector_id='x', vector=a, metadata={'question_id': 'x', 'origin': 'initial'})
        q.upsert(vector_id='x', vector=b, metadata={'question_id': 'x', 'origin': 'followup'})
        self.assertEqual(q.count(), 1)
        self.assertEqual(q.query(vector=b, filters={}, limit=1)[0]['metadata']['origin'], 'followup')
        self.assertAlmostEqual(q.query(vector=b, filters={}, limit=1)[0]['score'], 1.0, places=5)
        other_model = self.pv.PgVectorStore(namespace='t:q:round-1', model_id='other', dimensions=1024, kind='QUESTION')
        self.assertEqual(other_model.count(), 0)
        doc = self.store('t:doc:p1:f1', kind='DOCUMENT', project_id='p1')
        doc.upsert(vector_id='c1', vector=a, metadata={'text': '근거'})
        with self.pv.connect(self.SCHEMA) as conn:
            row = conn.execute(f'SELECT project_id, session_id FROM "{self.SCHEMA}".question_vectors '
                               "WHERE namespace='t:q:round-1'").fetchone()
            self.assertEqual(row, (12, 'round-1'))
            self.assertIsNone(conn.execute(f'SELECT project_id FROM "{self.SCHEMA}".lab_document_vectors '
                                           "WHERE namespace='t:doc:p1:f1'").fetchone()[0])
        self.assertEqual(self.pv.delete_vectors(session_id='round-1', schema=self.SCHEMA), 1)
        self.assertEqual(q.count(), 0)
        self.assertEqual(self.pv.delete_vectors(like_patterns=['t:doc:p1:%'], schema=self.SCHEMA), 1)
        with self.assertRaises(ValueError):
            self.store('t:bad', kind='QUESTION').upsert(vector_id='z', vector=[1.0] * 3, metadata={})
        with self.assertRaises(ValueError):
            self.pv.PgVectorStore(namespace='t:bad', model_id='m', dimensions=64)

    def test_open_vector_store_and_proposal_cleanup(self):
        from src.ai_eval import proposals
        from src.ai_eval.mariadb_vector_store import open_vector_store
        vector = _vectors(3, 1)[0]
        with patch.dict(os.environ, {'PTSSAM_VECTOR_BACKEND': 'pgvector'}):
            store = open_vector_store(namespace='t:pq:p9', model_id='m', dimensions=1024, kind='QUESTION',
                                      project_id='p9')
            self.assertIsInstance(store, self.pv.PgVectorStore)
            store.upsert(vector_id='q1', vector=vector, metadata={'question_id': 'q1'})
            open_vector_store(namespace='t:doc:p9:f1', model_id='m', dimensions=1024).upsert(
                vector_id='c', vector=vector, metadata={})
            proposals._delete_vectors(namespaces=['t:pq:p9'], prefixes=['t:doc:p9:'], project_id='p9')
            self.assertEqual(store.count(), 0)
            self.assertEqual(open_vector_store(namespace='t:doc:p9:f1', model_id='m', dimensions=1024).count(), 0)


@needs_pg
class MigrationTest(unittest.TestCase):
    def test_037_is_idempotent_and_matches_the_code_ddl(self):
        import psycopg
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from tools import gen_pg_schema
        schema = 'ptssam_test_mig'
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
            for _ in range(2):
                conn.execute(dbconn.migration_sql(schema))
            tables = {row[0] for row in conn.execute(
                'SELECT table_name FROM information_schema.tables WHERE table_schema=%s', (schema,))}
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        self.assertIn('question_vectors', tables)
        self.assertIn('lab_projects', tables)
        self.assertNotIn('document_chunks', tables)
        saved = dict(dbconn._overrides)
        try:
            with patch.dict(os.environ, {}):
                gen_pg_schema.build_temp_schema(PG_DSN, 'ptssam_test_gen')
                generated = gen_pg_schema.render(PG_DSN, 'ptssam_test_gen')
        finally:
            dbconn._overrides.clear()
            dbconn._overrides.update(saved)
            with psycopg.connect(PG_DSN, autocommit=True) as conn:
                conn.execute('DROP SCHEMA IF EXISTS "ptssam_test_gen" CASCADE')
        self.assertEqual(generated, gen_pg_schema.OUTPUT.read_text(encoding='utf-8'),
                         '037_ai_schema.sql 이 코드 DDL과 다릅니다. tools/gen_pg_schema.py 를 다시 돌리세요.')


@needs_pg
class SqliteToPgMigrationTest(unittest.TestCase):
    SCHEMA = 'ptssam_test_copy'

    def setUp(self):
        self._saved = dict(dbconn._overrides)

    def tearDown(self):
        import psycopg
        dbconn._overrides.clear()
        dbconn._overrides.update(self._saved)
        dbconn.forget_schema(self.SCHEMA)
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{self.SCHEMA}" CASCADE')

    def test_dry_run_then_apply_copies_rows_and_vectors_once(self):
        import io
        import sys
        from contextlib import redirect_stdout
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from tools import migrate_sqlite_to_pg as M
        from src.ai_eval import ai_log, lab_store, pg_vector_store
        with tempfile.TemporaryDirectory() as tmp:
            lab, jobs, vecs = f'{tmp}/lab.sqlite3', f'{tmp}/jobs.sqlite3', f'{tmp}/vectors.sqlite3'
            dbconn.configure(backend='sqlite')
            with patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': lab}):
                with lab_store._connect() as db:
                    for i in range(3):
                        db.execute('INSERT INTO lab_projects(id,title) VALUES(?,?)', (f'p{i}', f'제안 {i}'))
                    db.execute('INSERT INTO lab_sessions(id,project_id,state_json) VALUES(?,?,?)',
                               ('s1', 'p0', json.dumps({'kind': 'round', 'round_no': 1})))
                with ai_log.connect() as db:
                    db.execute("INSERT INTO lab_ai_logs(created_at,status,task) VALUES('2026-11-25T00:00:00Z','OK','t')")
            vector = _vectors(5, 1)[0]
            LocalVectorStore(vecs, namespace='q:s1', model_id='m', dimensions=1024).upsert(
                vector_id='v1', vector=vector, metadata={'question_id': 'v1'})
            LocalVectorStore(vecs, namespace='doc:p0:f', model_id='m', dimensions=4).upsert(
                vector_id='d', vector=[1, 0, 0, 0], metadata={})
            argv = ['--dsn', PG_DSN, '--schema', self.SCHEMA, '--lab-db', lab, '--job-db', jobs, '--vector-db', vecs]
            out = io.StringIO()
            with redirect_stdout(out):
                M.main(argv)
            self.assertIn('DRY-RUN', out.getvalue())
            self.assertIn('lab_projects → ai.lab_projects: 3행', out.getvalue())
            for _ in range(2):   # 두 번 돌려도 같은 결과
                out = io.StringIO()
                with redirect_stdout(out):
                    M.main(argv + ['--apply'])
            self.assertIn('새로 넣음 0', out.getvalue())
            self.assertIn('건너뜀 1개', out.getvalue())   # 4차원 벡터
        dbconn.configure(backend='postgres', dsn=PG_DSN, schema=self.SCHEMA, schema_per_path=False)
        db = dbconn.connect('/unused')
        self.assertEqual([r['title'] for r in db.execute('SELECT title FROM lab_projects ORDER BY rowid')],
                         ['제안 0', '제안 1', '제안 2'])
        self.assertEqual(db.execute("SELECT json_extract(state_json,'$.round_no') FROM lab_sessions").fetchone()[0], 1)
        db.execute("INSERT INTO lab_ai_logs(created_at,status,task) VALUES('2026-11-26T00:00:00Z','OK','t2')")
        self.assertEqual([r[0] for r in db.execute('SELECT id FROM lab_ai_logs ORDER BY id')], [1, 2])  # 순번이 이어진다
        db.commit()
        db.close()
        store = pg_vector_store.PgVectorStore(namespace='q:s1', model_id='m', dimensions=1024, kind='QUESTION',
                                              schema=self.SCHEMA)
        self.assertAlmostEqual(store.query(vector=vector, filters={'question_id': 'v1'}, limit=1)[0]['score'], 1.0,
                               places=5)
        with pg_vector_store.connect(self.SCHEMA) as conn:
            self.assertEqual(conn.execute(f'SELECT session_id FROM "{self.SCHEMA}".question_vectors').fetchone()[0], 's1')



class PrepareOnStartTest(unittest.TestCase):
    """서버 시작 때 스키마 준비(PTSSAM_PG_PREPARE_ON_START). 백엔드가 sqlite여도 돌고, 실패해도 예외를 올리지 않는다."""

    def setUp(self):
        self._saved = dict(dbconn._overrides)
        dbconn._overrides.clear()

    def tearDown(self):
        dbconn._overrides.clear()
        dbconn._overrides.update(self._saved)

    def test_off_by_default(self):
        with patch.dict(os.environ, {'PTSSAM_PG_PREPARE_ON_START': ''}):
            self.assertIsNone(dbconn.prepare_schema_on_start())

    def test_failure_does_not_raise(self):
        env = {'PTSSAM_PG_PREPARE_ON_START': '1', 'PTSSAM_DB_BACKEND': 'sqlite', 'PTSSAM_PG_DSN': ''}
        with patch.dict(os.environ, env):
            message = dbconn.prepare_schema_on_start()
        self.assertTrue(message.startswith('PostgreSQL schema prepare skipped: DbConfigurationError'), message)

    @needs_pg
    def test_creates_schema_while_backend_is_sqlite(self):
        import psycopg
        schema = 'ptssam_test_prepare'
        with psycopg.connect(PG_DSN, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        env = {'PTSSAM_PG_PREPARE_ON_START': '1', 'PTSSAM_DB_BACKEND': 'sqlite',
               'PTSSAM_PG_DSN': PG_DSN, 'PTSSAM_PG_SCHEMA': schema, 'PTSSAM_PG_ENSURE_SCHEMA': '1'}
        try:
            with patch.dict(os.environ, env):
                self.assertFalse(dbconn.is_postgres())
                first = dbconn.prepare_schema_on_start()
                second = dbconn.prepare_schema_on_start()
            self.assertRegex(first, rf"schema '{schema}' ready: [1-9][0-9]* tables")
            self.assertEqual(first, second)
        finally:
            dbconn.forget_schema(schema)
            with psycopg.connect(PG_DSN, autocommit=True) as conn:
                conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')


if __name__ == '__main__':
    unittest.main()
