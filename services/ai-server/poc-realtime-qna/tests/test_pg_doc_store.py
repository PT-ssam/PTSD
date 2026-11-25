"""J-01 PgDocStore 테스트.

- 시그니처·id 대응 테스트는 DB 없이 돈다.
- DB 테스트는 PTSSAM_PG_TEST_DSN(버려도 되는 테스트 DB)이 있을 때만 돈다. 운영 DSN(PTSSAM_PG_DSN)은 쓰지 않는다.
  BE 테이블이 없는 빈 DB면 FK 대상(projects · project_files · sessions · personas · questions)을 최소 형태로 만들고
  contracts/ai_schema_v1_1.sql 을 적용한다. 예:
    docker run -d --name pg-ai-test -e POSTGRES_PASSWORD=test -p 55432:5432 postgres:16
    PTSSAM_PG_TEST_DSN=postgresql://postgres:test@127.0.0.1:55432/postgres uv run --no-sync --with pytest \
      --with 'psycopg[binary]' python -m pytest -q tests/test_pg_doc_store.py
"""
import inspect
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from src.ai_eval import interfaces
from src.ai_eval.pg_doc_store import PgDocStore, RegistryIdMap

ROOT = Path(__file__).resolve().parents[1]
TEST_DSN = os.environ.get('PTSSAM_PG_TEST_DSN', '').strip()
P1, P2 = 'poc-proj-a', 'poc-proj-b'                 # PoC 쪽 키(문자열)
BE = {P1: 9101, P2: 9102}
FILES = {(P1, 'f-rfp'): 9201, (P1, 'f-prop'): 9202, (P2, 'f-rfp'): 9203}
Q1, Q2 = 'q-001', 'q-002'
REFS = {Q1: str(uuid.uuid4()), Q2: str(uuid.uuid4())}
ROUND, SESSION = 'round-1', 9301

STUB_DDL = '''
DO $$ BEGIN
  CREATE TYPE project_file_type AS ENUM ('RFP', 'PROPOSAL', 'EXPECTED_QA', 'ADDITIONAL');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;
CREATE TABLE IF NOT EXISTS projects (id BIGINT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS project_files (id BIGINT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS sessions (id BIGINT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS personas (persona_id BIGINT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS questions (id BIGINT PRIMARY KEY);
'''


class FakeIds:
    """dict 기반 IdMap(be_registry 없이 테스트)."""

    def project(self, project_id):
        return BE[project_id]

    def file(self, project_id, file_id):
        return FILES[(project_id, file_id)]

    def file_back(self, project_id, be_file_id):
        return next(f for (p, f), b in FILES.items() if p == project_id and b == be_file_id)

    def question_ref(self, project_id, question_id):
        if question_id not in REFS:
            raise LookupError(question_id)
        return REFS[question_id]

    def question_back(self, project_id, question_ref):
        return next((q for q, r in REFS.items() if r == question_ref), question_ref)

    def session(self, round_id):
        return SESSION if round_id == ROUND else None

    def round_back(self, be_session_id):
        return ROUND if be_session_id == SESSION else None


class _TestStore(PgDocStore):
    """PGlite 같은 단일 연결 테스트 서버용: 연결 간 prepared statement 이름이 겹치므로 자동 prepare를 끄고,
    앞 연결이 닫히기 전에 새 연결을 거절하는 경우가 있어 연결만 잠깐 재시도한다. 일반 PostgreSQL에서는 영향 없다."""

    def _connect(self):
        import time
        import psycopg
        for attempt in range(5):
            try:
                db = super()._connect()
                break
            except psycopg.OperationalError:
                if attempt == 4:
                    raise
                time.sleep(0.05 * (attempt + 1))
        db.prepare_threshold = None
        return db


def unit(text, locator='page:1', section=None, page_no=1):
    return SimpleNamespace(text=text, locator=locator, section=section, page_no=page_no)


class SignatureTest(unittest.TestCase):
    def test_methods_match_protocol(self):
        for name in interfaces.DOC_STORE_METHODS:
            with self.subTest(method=name):
                proto = list(inspect.signature(getattr(interfaces.DocStore, name)).parameters)
                impl = list(inspect.signature(getattr(PgDocStore, name)).parameters)
                self.assertEqual(proto, impl)

    def test_open_doc_store_postgres(self):
        with mock.patch.dict(os.environ, {'PTSSAM_DOC_STORE': 'postgres', 'PTSSAM_PG_DSN': 'postgresql://x@127.0.0.1/x'}):
            store = interfaces.open_doc_store()
        self.assertIsInstance(store, PgDocStore)
        self.assertIsInstance(store, interfaces.DocStore)

    def test_requires_dsn(self):
        with mock.patch.dict(os.environ, {'PTSSAM_PG_DSN': ''}):
            with self.assertRaises(RuntimeError):
                PgDocStore()


class RegistryIdMapTest(unittest.TestCase):
    """be_registry(SQLite) 매핑을 거꾸로 찾는지. DB 없이 돈다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': str(Path(self.tmp.name) / 'lab.sqlite3')})
        self.env.start()
        from src.ai_eval import be_registry
        be_registry.link_project('42', 'poc-x', {'103': 'file-a'})
        be_registry.link_questions('poc-x', [(REFS[Q1], Q1, '7')])
        be_registry.link_session('55', 'round-x', 'poc-x')
        self.ids = RegistryIdMap()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_numeric_ids_pass_through(self):
        self.assertEqual((self.ids.project('42'), self.ids.file('poc-x', '103')), (42, 103))

    def test_reverse_lookup(self):
        self.assertEqual(self.ids.project('poc-x'), 42)
        self.assertEqual(self.ids.file('poc-x', 'file-a'), 103)
        self.assertEqual(self.ids.file_back('poc-x', 103), 'file-a')
        self.assertEqual(self.ids.question_ref('poc-x', Q1), REFS[Q1])
        self.assertEqual(self.ids.question_back('poc-x', REFS[Q1]), Q1)
        self.assertEqual((self.ids.session('round-x'), self.ids.round_back(55)), (55, 'round-x'))
        self.assertIsNone(self.ids.session(None))

    def test_unknown_ids_raise(self):
        for call in (lambda: self.ids.project('nope'), lambda: self.ids.file('poc-x', 'nope'),
                     lambda: self.ids.question_ref('poc-x', 'nope')):
            with self.assertRaises(LookupError):
                call()


@unittest.skipUnless(TEST_DSN, 'PTSSAM_PG_TEST_DSN not set')
class PgDocStoreDbTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import psycopg
        with psycopg.connect(TEST_DSN, autocommit=True) as db:
            db.execute(STUB_DDL)
            db.execute((ROOT / 'contracts' / 'ai_schema_v1_1.sql').read_text())
            for pid in BE.values():
                db.execute('INSERT INTO projects (id) VALUES (%s) ON CONFLICT DO NOTHING', (pid,))
            for fid in FILES.values():
                db.execute('INSERT INTO project_files (id) VALUES (%s) ON CONFLICT DO NOTHING', (fid,))
            db.execute('INSERT INTO sessions (id) VALUES (%s) ON CONFLICT DO NOTHING', (SESSION,))

    def setUp(self):
        self.store = _TestStore(TEST_DSN, ids=FakeIds())
        self.store.purge_project(P1)
        self.store.purge_project(P2)

    def _count(self, table, project_id):
        with self.store._connect() as db:
            return db.execute(f'SELECT count(*) AS n FROM {table} WHERE project_id=%s', (BE[project_id],)).fetchone()['n']

    def _image(self, project_id, file_id, locator, **extra):
        args = dict(locator=locator, page_no=1, sha256='a' * 64, mime='image/png', width=10, height=10, size=100,
                    stored_path=f'projects/x/{locator}.png', summary={'title': locator}, model='m', status='OK')
        args.update(extra)
        self.store.upsert_image(project_id, file_id, 'RFP', **args)

    def test_replace_units_replaces_only_that_file(self):
        self.assertEqual(self.store.replace_units(P1, 'f-rfp', 'RFP', [unit('a'), unit('  '), unit('b', 'page:2')]), 2)
        self.store.replace_units(P1, 'f-prop', 'PROPOSAL', [unit('p')])
        self.store.replace_units(P1, 'f-rfp', 'RFP', [unit('new')])
        rows = self.store.list_units(P1)
        self.assertEqual([(r['file_id'], r['kind'], r['seq'], r['text']) for r in rows],
                         [('f-prop', 'PROPOSAL', 1, 'p'), ('f-rfp', 'RFP', 1, 'new')])
        self.assertEqual(set(rows[0]), {'project_id', 'file_id', 'kind', 'seq', 'locator', 'section', 'page_no', 'text'})
        self.assertEqual([r['text'] for r in self.store.list_units(P1, 'RFP')], ['new'])
        self.assertEqual(self.store.list_units(P1, 'UNKNOWN'), [])

    def test_presentation_maps_to_additional(self):
        self.store.replace_units(P1, 'f-prop', 'PRESENTATION', [unit('slide')])
        self.assertEqual([(r['kind'], r['text']) for r in self.store.list_units(P1, 'PRESENTATION')],
                         [('ADDITIONAL', 'slide')])
        with self.assertRaises(ValueError):
            self.store.replace_units(P1, 'f-rfp', 'UNKNOWN', [unit('x')])

    def test_images_upsert_and_file_delete(self):
        self._image(P1, 'f-rfp', 'page:1:image:1')
        self._image(P1, 'f-rfp', 'page:1:image:1', status='SKIPPED', summary=None)    # same locator → update
        self._image(P1, 'f-prop', 'page:2:image:1')
        images = self.store.list_images(P1)
        self.assertEqual(len(images), 2)
        first = next(i for i in images if i['file_id'] == 'f-rfp')
        self.assertEqual((first['status'], first['summary'], first['bytes']), ('SKIPPED', None, 100))
        self.assertNotIn('summary_json', first)
        self.store.replace_units(P1, 'f-rfp', 'RFP', [unit('a')])
        self.store.delete_file_rows(P1, 'f-rfp')                 # 그 파일의 units · images 만
        self.assertEqual([i['file_id'] for i in self.store.list_images(P1)], ['f-prop'])
        self.assertEqual(self.store.list_units(P1), [])

    def test_summaries(self):
        self.store.save_summary(P1, 'RFP', 'f-rfp', {'title': 'v1'}, 'm1')
        self.store.save_summary(P1, 'RFP', 'f-rfp', {'title': 'v2'}, 'm2')
        self.store.save_summary(P1, 'PROPOSAL', None, {'title': 'p'}, None)
        got = self.store.get_summaries(P1)
        self.assertEqual(got['RFP']['title'], 'v2')
        self.assertEqual((got['RFP']['_meta']['file_id'], got['RFP']['_meta']['model']), ('f-rfp', 'm2'))
        self.assertRegex(got['RFP']['_meta']['updated_at'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
        self.assertIsNone(got['PROPOSAL']['_meta']['file_id'])

    def test_question_stats(self):
        row = self.store.record_judgment(P1, Q1, '질문1', 'complete', ROUND)
        self.assertEqual((row['question_id'], row['asked'], row['complete'], row['last_round_id']), (Q1, 1, 1, ROUND))
        self.store.record_judgment(P1, Q1, '질문1', 'unclassified', None)       # hold 로 센다
        self.store.add_field_hit(P1, Q1, '질문1')
        self.store.add_field_hit(P1, Q2, '질문2')
        stats = self.store.question_stats(P1)
        self.assertEqual(set(stats), {Q1, Q2})
        self.assertEqual({k: stats[Q1][k] for k in ('asked', 'complete', 'hold', 'field_hits', 'last_status')},
                         {'asked': 2, 'complete': 1, 'hold': 1, 'field_hits': 1, 'last_status': 'unclassified'})
        self.assertEqual((stats[Q2]['asked'], stats[Q2]['field_hits']), (0, 1))
        with self.assertRaises(LookupError):
            self.store.record_judgment(P1, 'unknown-question', 'x', 'complete', None)

    def test_field_questions(self):
        self.store.add_field_question(P1, '현장 질문', Q1, 0.91, 'mentor')
        self.store.add_field_question(P1, '매칭 없음', None, None, None)
        self.store.add_field_question(P1, '매핑 없는 질문', 'unknown-question', 0.85, 's')   # 경고 후 매칭 없이 저장
        rows = self.store.list_field_questions(P1)
        self.assertEqual([(r['text'], r['matched_question_id']) for r in rows],
                         [('현장 질문', Q1), ('매칭 없음', None), ('매핑 없는 질문', None)])
        self.assertAlmostEqual(rows[0]['score'], 0.91, places=5)

    def test_purge_project_clears_five_tables_for_that_project_only(self):
        for pid, fid in ((P1, 'f-rfp'), (P2, 'f-rfp')):
            self.store.replace_units(pid, fid, 'RFP', [unit('a')])
            self._image(pid, fid, 'page:1:image:1')
            self.store.save_summary(pid, 'RFP', fid, {'t': 1}, None)
            self.store.record_judgment(pid, Q1, 'q', 'complete', None)
            self.store.add_field_question(pid, 'f', None, None, None)
        self.store.purge_project(P1)
        for table in ('ai.document_units', 'ai.document_images', 'ai.document_summaries', 'ai.question_stats',
                      'ai.field_questions'):
            with self.subTest(table=table):
                self.assertEqual(self._count(table, P1), 0)
                self.assertEqual(self._count(table, P2), 1)


if __name__ == '__main__':
    unittest.main()
