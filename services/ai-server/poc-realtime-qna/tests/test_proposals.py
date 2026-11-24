import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import lab_auth, lab_store, proposals
from src.ai_eval.bedrock_gateway import GatewayConfigurationError
from src.ai_eval.local_vector_store import LocalVectorStore


# These tests cover the legacy question pipeline (initial-25 per expected Q&A); the agent pipeline (default since
# sprint 11/23) is covered by test_agent_pipeline.py.
_PIPELINE_BEFORE = None


def setUpModule():
    global _PIPELINE_BEFORE
    import os
    _PIPELINE_BEFORE = os.environ.get('PTSSAM_QUESTION_PIPELINE')
    os.environ['PTSSAM_QUESTION_PIPELINE'] = 'legacy'


def tearDownModule():
    import os
    if _PIPELINE_BEFORE is None:
        os.environ.pop('PTSSAM_QUESTION_PIPELINE', None)
    else:
        os.environ['PTSSAM_QUESTION_PIPELINE'] = _PIPELINE_BEFORE


PASSWORD = 'correct horse battery staple'
RFP = '# 평가\n\n기술 접근법 40점: 차량 설계 조직과 인력, 시스템 통합을 평가한다.\n\n품질보증 계획: 품질 관리 체계를 평가한다.'
PROPOSAL = '# 제안\n\n당사는 창원에서 시제차를 조립하고 스프링필드에서 양산차를 최종 조립한다.\n\n품질 감사를 실시한다.'
QA = 'Q1. 조립 계획은 무엇인가요?\nA: 창원과 스프링필드에서 나누어 조립합니다.\n\nQ2: 품질은 어떻게 관리합니까?\nA: 감사를 합니다.'


class FakeProvider:
    model_id = 'fake-embed'
    dimensions = 4

    def embed(self, texts):
        result = []
        for text in texts:
            digest = hashlib.sha256(text.encode()).digest()
            result.append(SimpleNamespace(vector=tuple(1.0 + digest[i] / 255 for i in range(4))))
        return result


def _short(ref):
    return {**ref, 'quote': ref['quote'][:12]}


class FakeGateway:
    """Answers each contract like a well-behaved model, using only the supplied evidence."""

    def __init__(self, fail_items=False, fail_alignment=False):
        self.fail_items = fail_items
        self.fail_alignment = fail_alignment
        self.calls = []

    def generate_json(self, *, task, schema_name, schema, system_prompt, payload, **kwargs):
        self.calls.append(schema_name)
        if schema_name == 'ptssam_evaluation_item_extraction':
            if self.fail_items:
                raise RuntimeError('boom')
            ref = _short(payload['source_evidence'][0])
            data = {'evaluation_items': [
                {'key': 'X', 'name': '기술 접근법', 'points': 40, 'description': '설계', 'evidence_refs': [ref]},
                {'key': 'Y', 'name': '품질보증 계획', 'points': None, 'description': '품질',
                 'evidence_refs': [{**ref, 'quote': '없는 문장'}]}], 'points_found': True, 'notes': ''}
        elif schema_name == 'ptssam_judge_composition':
            judges = [{'key': f'J{i}', 'name': f'위원 {i}', 'focus': '분야', 'base_role': role,
                       'item_keys': [], 'persona_prompt': '자료 근거로 확인한다. ' * 3}
                      for i, role in enumerate(['BIZ', 'TEC', 'OPS', 'QSS', 'PRF'], 1)]
            judges[1]['item_keys'] = ['I1', 'I9']
            judges[3]['item_keys'] = ['I2']
            data = {'judges': judges}
        elif schema_name == 'ptssam_initial_question_batch_v2':
            evidence = payload['source_evidence']
            questions = []
            for i in range(25):
                questions.append({'question_text': f"{payload['expected_question']} 확인 질문 {i}번은?",
                                  'criterion_key': f'상위/세부 {i // 2}', 'purpose': '확인', 'attitude': 'NEUTRAL',
                                  'asker': 'J2', 'expert_roles': ['J4'], 'item_key': 'I1' if i % 2 == 0 else 'I7',
                                  'priority': 2, 'evidence_refs': [_short(evidence[i % len(evidence)])]})
            data = {'expected_qa_item_id': payload['expected_qa_item_id'], 'generation_stage': 'INITIAL_25',
                    'questions': questions}
        elif schema_name == 'ptssam_rfp_requirement_extraction':
            if self.fail_alignment:
                raise RuntimeError('alignment boom')
            rfp = [e for e in payload['source_evidence'] if e['source_type'] == 'RFP']
            data = {'requirements': [
                {'text': '기술 접근법 40점 항목에 차량 설계 조직과 인력을 제시해야 한다.', 'rfp_ref': _short(rfp[1]),
                 'item_key': 'I1', 'mandatory': True},
                {'text': '품질 관리 체계를 제시해야 한다.', 'rfp_ref': _short(rfp[2]), 'item_key': 'I2', 'mandatory': True},
                {'text': '근거 없는 요구사항', 'rfp_ref': {**rfp[0], 'quote': '없는 문장'}, 'item_key': None,
                 'mandatory': False}]}
        elif schema_name == 'ptssam_alignment_judgment_batch':
            judgments = []
            for requirement in payload['requirements']:
                passage = requirement['proposal_passages'][0]
                status = 'CONTRADICTED' if requirement['requirement_id'] == 'R1' else 'ADDRESSED'
                judgments.append({'requirement_id': requirement['requirement_id'], 'status': status,
                                  'item_key': {'R1': 'I1', 'R2': 'I2'}.get(requirement['requirement_id']),
                                  'proposal_refs': [_short(passage)], 'reason': '테스트 판정', 'severity': 3})
            data = {'judgments': judgments}
        elif schema_name == 'ptssam_gap_question_batch':
            data = {'questions': [{'finding_id': f['finding_id'], 'question_text': f"RFP 요구와 다른 점 {f['finding_id']}를 어떻게 맞추시겠습니까?",
                                   'criterion_key': f"RFP 대조/{f['finding_id']}", 'purpose': '불일치 확인',
                                   'attitude': 'CHALLENGING'} for f in payload['findings']]}
        elif schema_name == 'ptssam_expected_qa_generation':
            if getattr(self, 'fail_expected_qa', False):
                raise RuntimeError('expected qa boom')
            proposal = [e for e in payload['source_evidence'] if e['source_type'] == 'PROPOSAL']
            items = [{'question': '조립은 어디에서 어떻게 나누어 진행합니까?', 'answer': '창원과 스프링필드에서 나누어 조립합니다.',
                      'item_key': 'I1', 'evidence_refs': [_short(proposal[0])]},
                     {'question': '품질 감사는 누가 어떤 주기로 수행합니까?', 'answer': '제안서에 해당 내용이 없어 보완이 필요합니다.',
                      'item_key': 'I9', 'evidence_refs': [_short(proposal[-1])]},
                     {'question': '조립은 어디에서 어떻게 나누어 진행합니까?', 'answer': '중복', 'item_key': None,
                      'evidence_refs': [_short(proposal[0])]},
                     {'question': '근거 없는 질문입니까?', 'answer': '없음', 'item_key': None,
                      'evidence_refs': [{**proposal[0], 'quote': '없는 문장'}]}]
            data = {'items': items[:payload['max_items']] if getattr(self, 'empty_expected_qa', False) is False else []}
        else:
            raise AssertionError(schema_name)
        return SimpleNamespace(data=data, model_id='fake-terra', retry_count=0, latency_ms=1)


class ProposalApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': str(root / 'lab.sqlite3'),
                                           'PTSSAM_VECTOR_BACKEND': 'sqlite',
                                           'PTSSAM_VECTOR_DB_PATH': str(root / 'vectors.sqlite3'),
                                           'PTSSAM_DATA_DIR': str(root / 'data')})
        self.env.start()
        self.gateway = FakeGateway()
        self.patches = [patch.object(proposals, 'configured_gateway', lambda: self.gateway),
                        patch.object(proposals, 'configured_embedding_provider', FakeProvider),
                        # Run the background job inline so tests are deterministic.
                        patch.object(proposals, '_start_analysis', proposals.run_analysis)]
        for item in self.patches:
            item.start()
        proposals._recovered = True
        app = FastAPI()
        app.middleware('http')(lab_auth.auth_middleware)
        app.include_router(lab_auth.router)
        app.include_router(proposals.router)
        app.include_router(proposals.admin_router)
        self.app = app
        self.alice, self.bob = TestClient(app), TestClient(app)
        self.alice.post('/api/auth/register', json={'email': 'alice@example.com', 'password': PASSWORD})
        self.bob.post('/api/auth/register', json={'email': 'bob@example.com', 'password': PASSWORD})

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.alice.close(); self.bob.close()
        self.env.stop()
        self.tmp.cleanup()

    def create(self, client=None, qa=QA, **files):
        payload = {'rfp': ('rfp.md', RFP.encode()), 'proposal': ('제안서.md', PROPOSAL.encode()),
                   'expected_qa': ('qa.md', qa.encode())}
        payload.update(files)
        return (client or self.alice).post('/api/proposals', data={'title': 'MBTA 제안', 'presentation_date': '2026-12-01'},
                                           files=payload)

    def analysis(self, project_id):
        return json.loads(lab_store.get_proposal(project_id, None)['analysis_json'])

    def test_create_runs_analysis_and_writes_spec_shape(self):
        response = self.create()
        self.assertEqual(response.status_code, 202, response.text)
        pid = response.json()['proposal']['id']
        detail = self.alice.get(f'/api/proposals/{pid}').json()
        self.assertEqual((detail['status'], detail['progress'], detail['stage'], detail['error']), ('READY', 100, '완료', None))
        self.assertEqual(detail['question_count'], 51)  # 2 expected-QA × 25 + 1 GAP question
        self.assertEqual([f['kind'] for f in detail['files']], ['RFP', 'PROPOSAL', 'EXPECTED_QA'])
        self.assertEqual(detail['files'][1]['filename'], '제안서.md')
        self.assertEqual([j['key'] for j in detail['judges']], ['J1', 'J2', 'J3', 'J4', 'J5'])
        self.assertIsInstance(detail['d_day'], int)

        analysis = self.analysis(pid)
        for key in ('doc_namespace', 'file_ids', 'evaluation_items', 'judges', 'questions', 'expected_qa_count',
                    'evidence_count', 'models'):
            self.assertIn(key, analysis)
        file_ids = {f['id'] for f in detail['files']}
        self.assertEqual(analysis['file_ids']['PRESENTATION'], None)
        self.assertEqual(set(v for v in analysis['file_ids'].values() if v), file_ids)
        items = analysis['evaluation_items']
        self.assertEqual([(i['key'], i['name'], i['points'], i['judge_key']) for i in items],
                         [('I1', '기술 접근법', 40, 'J2'), ('I2', '품질보증 계획', None, 'J4')])
        self.assertEqual(set(items[0]), {'key', 'name', 'points', 'judge_key', 'evidence_refs'})
        self.assertEqual(items[1]['evidence_refs'], [])  # ungrounded ref dropped, item kept
        judges = {j['key']: j for j in analysis['judges']}
        self.assertEqual(set(judges['J1']), {'key', 'name', 'focus', 'base_role', 'item_keys', 'points', 'persona_prompt'})
        self.assertEqual((judges['J2']['item_keys'], judges['J2']['points']), (['I1'], 40))  # unknown I9 dropped
        self.assertEqual((judges['J4']['item_keys'], judges['J4']['points']), (['I2'], None))
        self.assertEqual(analysis['expected_qa_count'], 2)
        self.assertEqual(analysis['models'], {'initial_questions': 'fake-terra'})
        self.assertEqual(sum(1 for q in analysis['questions'] if q.get('origin') != 'GAP'), 50)
        question = analysis['questions'][1]
        self.assertEqual(set(question), {'id', 'expected_qa_index', 'question_text', 'criterion_key', 'purpose',
                                         'attitude', 'asker', 'expert_roles', 'item_key', 'priority', 'evidence_refs'})
        self.assertEqual(question['expert_roles'], ['J2', 'J4'])  # asker is always an expert
        self.assertIsNone(question['item_key'])  # I7 is not an extracted item -> 항목 외
        self.assertEqual(analysis['questions'][0]['item_key'], 'I1')
        ref = question['evidence_refs'][0]
        self.assertIn(ref['file_id'], file_ids)
        # Short (12-char) model quotes are restored to the full source excerpt.
        self.assertTrue(any(len(r['quote']) > 12 for q in analysis['questions'] for r in q['evidence_refs']))
        self.assertEqual({q['expected_qa_index'] for q in analysis['questions']}, {0, 1, 2})
        pool = LocalVectorStore(os.environ['PTSSAM_VECTOR_DB_PATH'], namespace=f'pq:{pid}', model_id='fake-embed',
                                dimensions=4)
        self.assertEqual(pool.count(), 51)
        match = pool.query(vector=FakeProvider().embed(['x'])[0].vector, filters={}, limit=1)[0]['metadata']
        self.assertTrue({'question_id', 'criterion_key', 'question_text'} <= set(match))

        listed = self.alice.get('/api/proposals').json()['proposals']
        self.assertEqual([(p['id'], p['status'], p['round_count'], p['latest']) for p in listed], [(pid, 'READY', 0, None)])

    def test_other_users_and_anonymous_cannot_access(self):
        pid = self.create().json()['proposal']['id']
        file_id = self.alice.get(f'/api/proposals/{pid}').json()['files'][0]['id']
        self.assertEqual(self.bob.get('/api/proposals').json()['proposals'], [])
        for method, path in (('get', ''), ('patch', ''), ('delete', ''), ('post', '/reanalyze'),
                             ('get', f'/evidence?file_id={file_id}&locator=paragraph:1')):
            self.assertEqual(getattr(self.bob, method)(f'/api/proposals/{pid}{path}').status_code, 404, path)
        self.assertEqual(TestClient(self.app).get('/api/proposals').status_code, 401)
        self.assertEqual(self.alice.get(f'/api/proposals/{pid}').status_code, 200)

    def test_upload_validation(self):
        response = self.create(rfp=('rfp.hwp', b'binary'))
        self.assertEqual(response.status_code, 422)
        self.assertIn('HWP 파일은 아직 읽을 수 없습니다', response.json()['files']['rfp'])
        response = self.alice.post('/api/proposals', data={'title': 'x'}, files={'rfp': ('a.md', b'a')})
        self.assertEqual(set(response.json()['files']), {'proposal'})  # expected Q&A is optional
        response = self.alice.post('/api/proposals', data={'title': 'x', 'presentation_date': '12/01'},
                                   files={'rfp': ('a.md', b'a'), 'proposal': ('b.md', b'b'), 'expected_qa': ('c.md', b'c')})
        self.assertEqual(response.status_code, 422)
        self.assertIn('YYYY-MM-DD', response.json()['error'])
        with patch.object(proposals, 'MAX_UPLOAD_BYTES', 10):
            response = self.create()
        self.assertEqual(response.status_code, 422)
        self.assertIn('400MB', response.json()['files']['rfp'])
        self.assertEqual(self.alice.get('/api/proposals').json()['proposals'], [])

    def test_failures_become_failed_with_korean_error(self):
        pid = self.create(qa='질문 형식이 없는 자료').json()['proposal']['id']
        detail = self.alice.get(f'/api/proposals/{pid}').json()
        self.assertEqual(detail['status'], 'FAILED')
        self.assertIn('Q1. 질문 / A: 답변', detail['error'])
        with patch.object(proposals, 'configured_gateway', side_effect=GatewayConfigurationError('no key')):
            pid = self.create().json()['proposal']['id']
        detail = self.alice.get(f'/api/proposals/{pid}').json()
        self.assertEqual((detail['status'], detail['stage']), ('FAILED', '평가 항목 추출'))
        self.assertIn('AI 모델 설정', detail['error'])
        self.assertEqual(self.alice.get(f'/api/proposals/{pid}').json()['judges'], [])

    def test_item_extraction_failure_falls_back_to_base_personas(self):
        self.gateway.fail_items = True
        pid = self.create().json()['proposal']['id']
        analysis = self.analysis(pid)
        self.assertEqual(analysis['evaluation_items'], [])
        self.assertEqual([j['base_role'] for j in analysis['judges']], ['BIZ', 'TEC', 'OPS', 'QSS', 'PRF'])
        self.assertTrue(analysis['warnings'])
        self.assertTrue(all(q['item_key'] is None for q in analysis['questions']))

    def test_restart_recovery_then_reanalyze(self):
        with patch.object(proposals, '_start_analysis', lambda pid, token: None):
            pid = self.create().json()['proposal']['id']
        self.assertEqual(self.alice.get(f'/api/proposals/{pid}').json()['status'], 'ANALYZING')
        proposals._recovered = False
        listed = self.alice.get('/api/proposals').json()['proposals'][0]
        self.assertEqual((listed['status'], listed['error']), ('FAILED', proposals.INTERRUPTED_MESSAGE))
        response = self.alice.post(f'/api/proposals/{pid}/reanalyze')
        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.alice.get(f'/api/proposals/{pid}').json()['status'], 'READY')

    def test_stale_run_does_not_overwrite(self):
        with patch.object(proposals, '_start_analysis', lambda pid, token: None):
            pid = self.create().json()['proposal']['id']
        proposals.run_analysis(pid, 'stale-token')
        row = lab_store.get_proposal(pid, None)
        self.assertEqual((row['status'], row['progress']), ('ANALYZING', 0))
        with patch.object(proposals, '_start_analysis', lambda pid, token: None):
            self.assertEqual(self.alice.post(f'/api/proposals/{pid}/reanalyze').status_code, 409)
            response = self.alice.patch(f'/api/proposals/{pid}', files={'rfp': ('new.md', RFP.encode())})
        self.assertEqual(response.status_code, 409)

    def test_patch_title_and_files(self):
        pid = self.create().json()['proposal']['id']
        before = self.analysis(pid)
        response = self.alice.patch(f'/api/proposals/{pid}', data={'title': '새 이름', 'presentation_date': ''})
        self.assertEqual((response.json()['title'], response.json()['presentation_date']), ('새 이름', None))
        self.assertEqual(self.analysis(pid)['analyzed_at'], before['analyzed_at'])  # no re-analysis
        old_rfp = next(f for f in lab_store.list_project_files(pid) if f['kind'] == 'RFP')
        response = self.alice.patch(f'/api/proposals/{pid}', files={'rfp': ('rfp2.txt', RFP.encode()),
                                                                     'presentation': ('deck.md', b'# Slide\n\nhello')})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['status'], 'READY')
        self.assertFalse(Path(old_rfp['stored_path']).exists())
        kinds = {f['kind']: f for f in response.json()['files']}
        self.assertEqual(kinds['RFP']['filename'], 'rfp2.txt')
        after = self.analysis(pid)
        self.assertEqual(after['file_ids']['RFP'], kinds['RFP']['id'])
        self.assertEqual(after['file_ids']['PRESENTATION'], kinds['PRESENTATION']['id'])
        # Per-file evidence: the replaced RFP's namespace is gone, the unchanged files' namespaces are reused.
        old_rfp_ns = [ns for ns in before['doc_namespace'] if old_rfp['id'] in ns]
        self.assertEqual(len(old_rfp_ns), 1)
        self.assertEqual(set(before['doc_namespace']) - set(after['doc_namespace']), set(old_rfp_ns))
        self.assertEqual(len(after['doc_namespace']), 4)   # RFP, PROPOSAL, EXPECTED_QA, PRESENTATION
        old_docs = LocalVectorStore(os.environ['PTSSAM_VECTOR_DB_PATH'], namespace=old_rfp_ns[0],
                                    model_id='fake-embed', dimensions=4)
        self.assertEqual(old_docs.count(), 0)

    def make_admin(self, email):
        with lab_store._connect() as db:
            db.execute("UPDATE lab_users SET role='ADMIN' WHERE email=?", (email,))

    def _seed_round_audio(self, pid):
        token = lab_auth.current_user.set(self.user_id('alice@example.com'))
        try:
            lab_store.save_session('round-1', {'kind': 'round', 'project_id': pid, 'round_no': 1})
        finally:
            lab_auth.current_user.reset(token)
        audio = lab_store.data_root() / 'audio' / 'round-1'
        audio.mkdir(parents=True)
        (audio / 't1.webm').write_bytes(b'x')
        return audio

    def test_owner_delete_is_soft_and_keeps_files(self):
        from src.ai_eval import rounds
        pid = self.create().json()['proposal']['id']
        audio = self._seed_round_audio(pid)
        files_dir = lab_store.data_root() / 'files' / pid
        self.assertEqual(self.bob.delete(f'/api/proposals/{pid}').status_code, 404)        # 다른 사용자는 못 지움
        with patch.object(rounds, 'purge_project_question_sets') as purge:
            self.assertEqual(self.alice.delete(f'/api/proposals/{pid}').json(), {'deleted': True})
        purge.assert_not_called()                                                          # 되돌릴 수 있게 그대로
        self.assertEqual(self.alice.get(f'/api/proposals/{pid}').status_code, 404)
        self.assertNotIn(pid, [p['id'] for p in self.alice.get('/api/proposals').json()['proposals']])
        self.assertTrue(files_dir.exists())
        self.assertTrue(audio.exists())
        self.assertTrue(lab_store.list_project_files(pid))
        self.assertEqual(self.alice.delete(f'/api/proposals/{pid}').status_code, 404)      # 이미 삭제됨

    def test_admin_trash_restore_and_purge(self):
        from src.ai_eval import rounds
        pid = self.create().json()['proposal']['id']
        live = self.create().json()['proposal']['id']
        analysis = self.analysis(pid)
        audio = self._seed_round_audio(pid)
        files_dir = lab_store.data_root() / 'files' / pid
        self.alice.delete(f'/api/proposals/{pid}')
        # 관리자가 아니면 403
        for method, url in (('get', '/api/admin/proposals/trash'), ('post', f'/api/admin/proposals/{pid}/restore'),
                            ('delete', f'/api/admin/proposals/{pid}')):
            self.assertEqual(getattr(self.alice, method)(url).status_code, 403, url)
        self.make_admin('bob@example.com')
        trash = self.bob.get('/api/admin/proposals/trash').json()['proposals']
        self.assertEqual([(t['id'], t['owner_email'], t['round_count']) for t in trash], [(pid, 'alice@example.com', 1)])
        self.assertTrue(trash[0]['deleted_at'])
        # 되돌리기: 주인에게 다시 보임, 휴지통에서 빠짐
        self.assertEqual(self.bob.post(f'/api/admin/proposals/{pid}/restore').json(), {'proposal': {'id': pid, 'title': 'MBTA 제안'}})
        self.assertEqual(self.alice.get(f'/api/proposals/{pid}').status_code, 200)
        self.assertEqual(self.bob.get('/api/admin/proposals/trash').json()['proposals'], [])
        self.assertEqual(self.bob.post(f'/api/admin/proposals/{pid}/restore').status_code, 404)
        # 살아 있는 제안은 완전 삭제할 수 없음
        self.assertEqual(self.bob.delete(f'/api/admin/proposals/{live}').status_code, 404)
        # 완전 삭제: 파일 · 녹음 · 벡터 · 회차 질문 세트 · 행까지
        self.alice.delete(f'/api/proposals/{pid}')
        with patch.object(rounds, 'purge_project_question_sets') as purge:
            self.assertEqual(self.bob.delete(f'/api/admin/proposals/{pid}').json(), {'purged': True})
        purge.assert_called_once_with(pid)
        self.assertFalse(files_dir.exists())
        self.assertFalse(audio.exists())
        self.assertEqual(lab_store.list_project_files(pid), [])
        self.assertIsNone(lab_store.get_deleted_proposal(pid))
        for namespace in (*analysis['doc_namespace'], f'pq:{pid}'):
            store = LocalVectorStore(os.environ['PTSSAM_VECTOR_DB_PATH'], namespace=namespace, model_id='fake-embed',
                                     dimensions=4)
            self.assertEqual(store.count(), 0, namespace)
        self.assertEqual(self.bob.delete(f'/api/admin/proposals/{pid}').status_code, 404)
        self.assertEqual(self.bob.post(f'/api/admin/proposals/{pid}/restore').status_code, 404)

    def test_restore_of_interrupted_analysis_marks_failed(self):
        pid = self.create().json()['proposal']['id']
        lab_store.update_proposal(pid, status='ANALYZING')
        self.alice.delete(f'/api/proposals/{pid}')
        self.make_admin('bob@example.com')
        self.bob.post(f'/api/admin/proposals/{pid}/restore')
        row = lab_store.get_proposal(pid, None)
        self.assertEqual((row['status'], row['error']), ('FAILED', proposals.RESTORED_ANALYSIS_ERROR))

    def test_purge_survives_question_set_failure(self):
        from src.ai_eval import rounds
        pid = self.create().json()['proposal']['id']
        self.alice.delete(f'/api/proposals/{pid}')
        self.make_admin('bob@example.com')
        with patch.object(rounds, 'purge_project_question_sets', side_effect=RuntimeError('redis down')):
            self.assertEqual(self.bob.delete(f'/api/admin/proposals/{pid}').json(), {'purged': True})

    def user_id(self, email):
        with lab_store._connect() as db:
            return db.execute('SELECT id FROM lab_users WHERE email=?', (email,)).fetchone()['id']

    def test_evidence_source_viewer(self):
        pid = self.create().json()['proposal']['id']
        ref = self.analysis(pid)['questions'][0]['evidence_refs'][0]
        response = self.alice.get(f'/api/proposals/{pid}/evidence',
                                  params={'file_id': ref['file_id'], 'locator': ref['locator'], 'quote': ref['quote'][:15]})
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertTrue(body['locator'].startswith('문단 '))
        self.assertEqual(body['text'][body['highlight']['start']:body['highlight']['end']], ref['quote'][:15].strip())
        self.assertIn(body['file_name'], {'rfp.md', '제안서.md', 'qa.md'})
        self.assertIsNotNone(body['section'])  # markdown heading
        missing = self.alice.get(f'/api/proposals/{pid}/evidence',
                                 params={'file_id': ref['file_id'], 'locator': 'paragraph:999'})
        self.assertEqual(missing.status_code, 404)

    def test_list_latest_round_and_warning(self):
        pid = self.create().json()['proposal']['id']
        token = lab_auth.current_user.set(self.user_id('alice@example.com'))
        try:
            for no in range(1, 5):
                lab_store.save_session(f'r{no}', {'kind': 'round', 'project_id': pid, 'round_no': no,
                                                  'status': 'REPORTED', 'started_at': f'2026-11-0{no}T10:00:00Z'})
                lab_store.set_report(f'r{no}', {
                    'round_no': no, 'scale': 10,
                    'indicators': {'accuracy': {'avg': 4, 'delta': 1 if no > 1 else None},
                                   'logic': {'avg': 7, 'delta': None}, 'persuasion': {'avg': 6, 'delta': None},
                                   'attitude': {'avg': 8, 'delta': None}},
                    'lowest_indicator': 'accuracy',
                    'item_table': [{'item_key': 'I1', 'name': '보안', 'question_count': 2, 'accuracy': 4, 'logic': 6,
                                    'persuasion': 6, 'attitude': 6},
                                   {'item_key': 'I2', 'name': '일정', 'question_count': 2, 'accuracy': 6, 'logic': 6,
                                    'persuasion': 6, 'attitude': 6}]})
            lab_store.save_session('legacy', {'project_id': pid, 'questions': []})
        finally:
            lab_auth.current_user.reset(token)
        item = self.alice.get('/api/proposals').json()['proposals'][0]
        self.assertEqual(item['round_count'], 4)
        self.assertEqual(item['last_practiced_at'], '2026-11-04T10:00:00Z')
        latest = item['latest']
        self.assertEqual((latest['round_id'], latest['round_no']), ('r4', 4))
        self.assertEqual(latest['lowest'], {'key': 'accuracy', 'value': 4, 'delta': 1})
        self.assertEqual(latest['warning'], '보안 항목 질문의 정확성이 4회 내내 가장 낮습니다')


if __name__ == '__main__':
    unittest.main()
