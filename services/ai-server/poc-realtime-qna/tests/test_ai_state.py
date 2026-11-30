"""AI 상태 저장소(ai_state) — local(SQLite)과 BE(HTTP) 백엔드가 같은 규칙으로 동작하는지 본다.

BE 쪽은 BE 컨트롤러 응답 모양(ApiResponse{data})과 상태 코드(404·409·400)를 흉내 내는 가짜 HTTP 로 돈다.
PTSSAM_TEST_BE_URL(+PTSSAM_TEST_BE_TOKEN)을 주면 실제 BE 에도 같은 시나리오를 돌린다.
"""
import os
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

from src.ai_eval import ai_state
from src.ai_eval.ai_state import BeStateStore, LocalStateStore, StateConflict, StateUnavailable


class FakeBe:
    """BE /api/internal/ai-states 를 LocalStateStore 위에서 흉내 낸다."""

    def __init__(self, path):
        self.store = LocalStateStore(path)
        self.calls = []
        self.fail_next = 0

    def __call__(self, method, url, headers, body=None, timeout=10.0):
        self.calls.append((method, url))
        if self.fail_next:
            self.fail_next -= 1
            return 503, None
        if headers.get('Authorization') != 'Bearer t':
            return 401, None
        parsed = urllib.parse.urlparse(url)
        parts = parsed.path.split('/api/internal/ai-states/', 1)[1].split('/')
        namespace = parts[0]
        key = urllib.parse.unquote(parts[1]) if len(parts) > 1 else None
        try:
            if method == 'GET' and key is not None:
                doc = self.store.get(namespace, key)
                return (404, None) if doc is None else (200, {'data': self._item(doc)})
            if method == 'GET':
                q = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
                items, nxt = self.store.page(namespace, prefix=q.get('prefix'), tag=q.get('tag'), after=q.get('after'),
                                             limit=int(q.get('limit', 100)))
                return 200, {'data': {'items': [self._item(d) for d in items], 'next': nxt}}
            if method == 'PUT':
                try:
                    version = self.store.put(namespace, key, body['body'], tag=body.get('tag'),
                                             expected_version=body.get('expectedVersion'))
                except StateConflict:
                    return 409, None
                return 200, {'data': {'version': version, 'created': version == 1}}
            if method == 'DELETE':
                self.store.delete(namespace, key)
                return 204, None
        except ValueError:
            return 400, None
        return 405, None

    @staticmethod
    def _item(doc):
        return {'namespace': doc.namespace, 'key': doc.key, 'tag': doc.tag, 'body': doc.body, 'version': doc.version}


class StoreContract:
    """두 백엔드 공통 시나리오. make_store() 를 하위 클래스가 정한다."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = self.make_store()
        self.ns = 'test_' + self.__class__.__name__.lower()[:20]

    def tearDown(self):
        for doc in list(ai_state.iter_docs(self.store, self.ns)):
            self.store.delete(self.ns, doc.key)
        self.tmp.cleanup()

    def test_put_get_overwrite_and_delete(self):
        self.assertIsNone(self.store.get(self.ns, 'project:42'))
        self.assertEqual(self.store.put(self.ns, 'project:42', {'poc': 'abc', 'files': {'7': 'f1'}}, tag='linked'), 1)
        doc = self.store.get(self.ns, 'project:42')
        self.assertEqual((doc.body, doc.tag, doc.version), ({'poc': 'abc', 'files': {'7': 'f1'}}, 'linked', 1))
        self.assertEqual(self.store.put(self.ns, 'project:42', {'poc': '한글'}), 2)
        doc = self.store.get(self.ns, 'project:42')
        self.assertEqual((doc.body, doc.tag, doc.version), ({'poc': '한글'}, None, 2))
        self.store.delete(self.ns, 'project:42')
        self.store.delete(self.ns, 'project:42')
        self.assertIsNone(self.store.get(self.ns, 'project:42'))

    def test_conditional_writes(self):
        self.store.put(self.ns, 'job:1', {'s': 'QUEUED'}, expected_version=0)
        with self.assertRaises(StateConflict):
            self.store.put(self.ns, 'job:1', {'s': 'QUEUED'}, expected_version=0)
        self.assertEqual(self.store.put(self.ns, 'job:1', {'s': 'RUNNING'}, expected_version=1), 2)
        with self.assertRaises(StateConflict):
            self.store.put(self.ns, 'job:1', {'s': 'STALE'}, expected_version=1)
        with self.assertRaises(StateConflict):
            self.store.put(self.ns, 'job:none', {'s': 'X'}, expected_version=4)
        self.assertEqual(self.store.get(self.ns, 'job:1').body, {'s': 'RUNNING'})

    def test_pages_prefix_and_tag(self):
        for key in ('job:a', 'job:b', 'job:c', 'map:x'):
            self.store.put(self.ns, key, {'k': key}, tag='DONE' if key == 'job:b' else 'RUNNING')
        items, nxt = self.store.page(self.ns, prefix='job:', limit=2)
        self.assertEqual(([d.key for d in items], nxt), (['job:a', 'job:b'], 'job:b'))
        items, nxt = self.store.page(self.ns, prefix='job:', after='job:b', limit=2)
        self.assertEqual(([d.key for d in items], nxt), (['job:c'], None))
        self.assertEqual([d.key for d in ai_state.iter_docs(self.store, self.ns, tag='RUNNING')], ['job:a', 'job:c', 'map:x'])
        self.assertEqual(len(list(ai_state.iter_docs(self.store, self.ns))), 4)

    def test_update_retries_concurrent_writers(self):
        self.store.put(self.ns, 'counter', {'n': 0})
        errors = []

        def bump():
            try:
                for _ in range(5):
                    ai_state.update(self.store, self.ns, 'counter', lambda body: {'n': body['n'] + 1}, attempts=50)
            except Exception as exc:  # pragma: no cover - 실패 시 보고
                errors.append(exc)

        threads = [threading.Thread(target=bump) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(self.store.get(self.ns, 'counter').body, {'n': 20})

    def test_update_can_decline(self):
        self.assertIsNone(ai_state.update(self.store, self.ns, 'k', lambda body: None))
        self.assertIsNone(self.store.get(self.ns, 'k'))

    def test_rejects_bad_names(self):
        for bad in (('Bad', 'k'), (self.ns, 'has space'), (self.ns, '')):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.store.get(*bad)


class LocalStoreTest(StoreContract, unittest.TestCase):
    def make_store(self):
        return LocalStateStore(Path(self.tmp.name) / 'state.sqlite3')


class FakeBeStoreTest(StoreContract, unittest.TestCase):
    def make_store(self):
        self.fake = FakeBe(Path(self.tmp.name) / 'be.sqlite3')
        return BeStateStore('http://be:8080', 't', http=self.fake, sleep=lambda s: None)

    def test_retries_transient_errors_then_gives_up(self):
        self.fake.fail_next = 2
        self.assertEqual(self.store.put(self.ns, 'k', {'a': 1}), 1)
        self.fake.fail_next = 10
        with self.assertRaises(StateUnavailable):
            self.store.get(self.ns, 'k')
        self.assertEqual(self.fake.fail_next, 6)  # 1 + 재시도 3번만 보냈다
        self.fake.fail_next = 0

    def test_conditional_put_is_not_retried(self):
        self.fake.fail_next = 1
        with self.assertRaises(StateUnavailable):
            self.store.put(self.ns, 'k', {'a': 1}, expected_version=0)
        self.assertEqual([m for m, _ in self.fake.calls], ['PUT'])

    def test_url_shape(self):
        self.store.put(self.ns, 'q:a@b.c', {'x': 1})
        self.store.page(self.ns, prefix='q:', tag='T')
        method, url = self.fake.calls[0]
        self.assertEqual((method, url), ('PUT', f'http://be:8080/api/internal/ai-states/{self.ns}/q%3Aa%40b.c'))
        self.assertIn('prefix=q%3A', self.fake.calls[1][1])
        self.assertIn('tag=T', self.fake.calls[1][1])

    def test_wrong_token_is_an_error_not_missing(self):
        store = BeStateStore('http://be:8080', 'wrong', http=self.fake, sleep=lambda s: None)
        with self.assertRaises(ai_state.StateError):
            store.get(self.ns, 'k')


@unittest.skipUnless(os.environ.get('PTSSAM_TEST_BE_URL'), 'PTSSAM_TEST_BE_URL 이 없어 실제 BE 테스트를 건너뜀')
class LiveBeStoreTest(StoreContract, unittest.TestCase):
    def make_store(self):
        return BeStateStore(os.environ['PTSSAM_TEST_BE_URL'], os.environ.get('PTSSAM_TEST_BE_TOKEN', ''))


class HelpersTest(unittest.TestCase):
    def test_safe_key(self):
        self.assertEqual(ai_state.safe_key('persona', 311, 'q-1'), 'persona:311:q-1')
        hashed = ai_state.safe_key('q', '질문 1')
        self.assertRegex(hashed, r'^q:h-[0-9a-f]{16}$')
        self.assertEqual(hashed, ai_state.safe_key('q', '질문 1'))
        self.assertTrue(ai_state.KEY_RE.fullmatch(ai_state.safe_key('x' * 300)))

    def test_local_path_follows_lab_db(self):
        with patch.dict(os.environ, {'PTSSAM_STATE_DB_PATH': '', 'PTSSAM_LAB_DB_PATH': '/data/ai-lab.sqlite3'}):
            self.assertEqual(str(ai_state.local_path()), '/data/ai-state.sqlite3')
        with patch.dict(os.environ, {'PTSSAM_STATE_DB_PATH': '/tmp/x/state.sqlite3'}):
            self.assertEqual(str(ai_state.local_path()), '/tmp/x/state.sqlite3')

    @unittest.skipIf(os.environ.get('PTSSAM_TEST_STATE_BACKEND') == 'fake-be', 'conftest 가 configured_store 를 바꿈')
    def test_configured_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            try:
                with patch.dict(os.environ, {'PTSSAM_STATE_BACKEND': '', 'PTSSAM_STATE_DB_PATH': f'{tmp}/s.sqlite3'}):
                    ai_state.reset_store()
                    self.assertIsInstance(ai_state.configured_store(), LocalStateStore)
                with patch.dict(os.environ, {'PTSSAM_STATE_BACKEND': 'be', 'PTSSAM_BE_BASE_URL': 'http://be:8080',
                                             'DOCUMENT_JOB_CALLBACK_TOKEN': 't'}):
                    ai_state.reset_store()
                    self.assertIsInstance(ai_state.configured_store(), BeStateStore)
                with patch.dict(os.environ, {'PTSSAM_STATE_BACKEND': 'be', 'PTSSAM_BE_BASE_URL': ''}):
                    ai_state.reset_store()
                    with self.assertRaises(ai_state.StateError):
                        ai_state.configured_store()
                with patch.dict(os.environ, {'PTSSAM_STATE_BACKEND': 'postgres'}):
                    ai_state.reset_store()
                    with self.assertRaises(ai_state.StateError):
                        ai_state.configured_store()
            finally:
                ai_state.reset_store()


if __name__ == '__main__':
    unittest.main()
