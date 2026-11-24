"""v6 시안(11.24) backend: 구성 저장 · 심사위원 구성 불러오기(내 구성 · 공유 구성). Temp DB, no network."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import judge_presets
from src.ai_eval.lab_auth import auth_middleware, router as auth_router
from tests.test_design1116_backend import _Base

PANEL = [{'key': 'J2', 'role': '팀장', 'stance': 'hostile', 'face': 'm3'},
         {'key': 'J4', 'role': '실무진', 'stance': 'neutral', 'face': 'f1'}]


def _app() -> TestClient:
    app = FastAPI()
    app.middleware('http')(auth_middleware)
    for router in (auth_router, judge_presets.router):
        app.include_router(router)
    return TestClient(app)


class JudgePresetTest(_Base):
    def setUp(self):
        super().setUp()
        for c in (self.client, self.other):
            c.close()
        self.client, self.other = _app(), _app()
        self.register(self.client, 'mine@example.com')
        self.register(self.other, 'colleague@example.com')

    def test_save_list_shared_and_owner_only_delete(self):
        saved = self.client.post('/api/judge-panels/presets', json={'name': ' 공공 SI 기술 중심 ', 'projectName': '○○공단', 'panel': PANEL})
        self.assertEqual(saved.status_code, 200, saved.text)
        body = saved.json()
        self.assertEqual((body['name'], body['projectName'], body['mine'], len(body['panel'])), ('공공 SI 기술 중심', '○○공단', True, 2))
        self.assertEqual(body['ownerName'], 'mine')                   # e-mail local part, never the address
        mine = self.client.get('/api/judge-panels/presets').json()
        self.assertEqual(([x['name'] for x in mine['mine']], mine['shared']), (['공공 SI 기술 중심'], []))
        theirs = self.other.get('/api/judge-panels/presets').json()
        self.assertEqual((theirs['mine'], [x['name'] for x in theirs['shared']]), ([], ['공공 SI 기술 중심']))
        self.assertNotIn('ownerEmail', theirs['shared'][0])
        # only the owner can delete
        self.assertEqual(self.other.delete(f"/api/judge-panels/presets/{body['id']}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/judge-panels/presets/{body['id']}").json(), {'ok': True})
        self.assertEqual(self.other.get('/api/judge-panels/presets').json()['shared'], [])

    def test_duplicate_panel_and_validation(self):
        self.client.post('/api/judge-panels/presets', json={'name': '첫 구성', 'panel': PANEL})
        dup = self.client.post('/api/judge-panels/presets', json={'name': '다른 이름', 'panel': list(reversed(PANEL))})
        self.assertEqual((dup.status_code, dup.json()['name']), (409, '첫 구성'))
        # the same panel saved by someone else is fine
        self.assertEqual(self.other.post('/api/judge-panels/presets', json={'name': '내 것', 'panel': PANEL}).status_code, 200)
        for bad in ({'name': '', 'panel': PANEL}, {'name': 'x' * 31, 'panel': PANEL}, {'name': 'ok', 'panel': []},
                    {'name': 'ok', 'panel': [{'key': 'J1', 'role': '사장', 'stance': 'neutral'}]}):
            with self.subTest(bad=bad):
                self.assertEqual(self.client.post('/api/judge-panels/presets', json=bad).status_code, 422)
        anon = _app()
        self.assertEqual(anon.get('/api/judge-panels/presets').status_code, 401)
        anon.close()
