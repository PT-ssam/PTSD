"""BE 원문 근거(PTSD-269): 근거 후보·검색을 BE 청크에서 가져오고, 그 위치를 그대로 BE 에 넘긴다."""
import os
import unittest
from unittest.mock import patch

from src.ai_eval import agents, be_contract, be_evidence, be_jobs

CHUNK = {'chunkId': '12:e00049#0', 'fileId': '12', 'fileType': 'RFP', 'chunkOrder': 36,
         'text': 'ㅇ (강사 확보) 주관기관은 프로그램 운영에 필요한 역량을 갖춘 강사를 확보',
         'sectionPath': ['Ⅱ. 공모 내용', '2. 강사 확보 및 연수 실시'],
         'sourceRefs': [{'loc': {'bbox': [63.1, 690.6, 511.3, 724.2], 'page': 4, 'logical_page': 2},
                         'elementId': 'e00049', 'textRange': {'start': 0, 'end': 40}}]}
PROPOSAL_CHUNK = {**CHUNK, 'chunkId': '18:e00002#0', 'fileId': '18', 'fileType': 'PROPOSAL', 'text': '강사 30명을 확보한다'}
BODY = {'projectId': 9, 'jobId': '824af932-5b20-44c2-9b36-fc13351a9760', 'attemptNo': 1,
        'files': [{'fileId': '12', 'fileType': 'RFP'}, {'fileId': '18', 'fileType': 'PROPOSAL'},
                  {'fileId': '20', 'fileType': 'EXPECTED_QA'}]}


class ScopeAndRefTest(unittest.TestCase):
    def test_scope_keeps_only_evidence_files(self):
        scope = be_evidence.scope_from_request(BODY, attempt_no=1)
        self.assertEqual(scope, {'project_id': '9', 'job_id': BODY['jobId'], 'attempt_no': 1,
                                 'files': {'RFP': ['12'], 'PROPOSAL': ['18']}})
        self.assertIsNone(be_evidence.scope_from_request({**BODY, 'files': [{'fileId': '20', 'fileType': 'EXPECTED_QA'}]}))

    def test_chunk_becomes_be_native_ref(self):
        ref = be_evidence.chunk_ref(CHUNK)
        self.assertEqual((ref['file_id'], ref['source_type'], ref['element_id'], ref['locator'], ref['page'],
                          ref['be_chunk_id']), ('12', 'RFP', 'e00049', 'page:4', 4, '12:e00049#0'))
        self.assertEqual(ref['section'], 'Ⅱ. 공모 내용 > 2. 강사 확보 및 연수 실시')
        self.assertEqual(ref['quote'], CHUNK['text'])
        self.assertTrue(be_evidence.is_native(ref))
        self.assertIsNone(be_evidence.chunk_ref({**CHUNK, 'sourceRefs': []}))


class SearchTest(unittest.TestCase):
    def setUp(self):
        self.scope = be_evidence.scope_from_request(BODY, attempt_no=1)
        self.calls = []

    def fake(self, status='READY', chunks=(CHUNK, PROPOSAL_CHUNK)):
        def search(project_id, query, **kwargs):
            self.calls.append((project_id, query, kwargs))
            return {'indexStatus': status, 'chunks': list(chunks)}
        return search

    def test_searches_only_files_of_the_type_in_job_scope(self):
        with patch.object(be_evidence.be_chunk_search, 'search_project_chunks', self.fake()):
            search = be_evidence.make_search(self.scope, client=object())
            refs = search('강사 확보', 'RFP', 2)
        self.assertTrue(search.be_native)
        self.assertEqual([r['file_id'] for r in refs], ['12'])          # 다른 종류 청크는 거른다
        project, _, kwargs = self.calls[0]
        self.assertEqual((project, kwargs['job_id'], kwargs['attempt_no'], kwargs['file_ids'], kwargs['top_k']),
                         ('9', BODY['jobId'], 1, ['12'], 2 * be_evidence.OVERSAMPLE))

    def test_short_heading_chunks_go_last(self):
        heading = {**CHUNK, 'chunkId': '12:e00001#0', 'text': '2. 강사 확보'}
        with patch.object(be_evidence.be_chunk_search, 'search_project_chunks', self.fake(chunks=(heading, CHUNK))):
            refs = be_evidence.make_search(self.scope, client=object())('강사', 'RFP', 1)
            self.assertEqual(refs[0]['be_chunk_id'], CHUNK['chunkId'])
        with patch.object(be_evidence.be_chunk_search, 'search_project_chunks', self.fake(chunks=(heading,))):
            self.assertEqual(be_evidence.make_search(self.scope, client=object())('강사', 'RFP', 1)[0]['quote'],
                             '2. 강사 확보')

    def test_falls_back_to_local_when_index_not_ready_or_search_fails(self):
        local = lambda q, t, n: [{'file_id': 'poc', 'source_type': t, 'locator': 'paragraph:1', 'quote': q}]
        with patch.object(be_evidence.be_chunk_search, 'search_project_chunks', self.fake(status='PENDING')):
            refs = be_evidence.make_search(self.scope, fallback=local, client=object())('강사', 'RFP', 2)
        self.assertEqual(refs[0]['file_id'], 'poc')
        with patch.object(be_evidence.be_chunk_search, 'search_project_chunks', side_effect=RuntimeError('down')):
            refs = be_evidence.make_search(self.scope, fallback=local, client=object())('강사', 'PROPOSAL', 1)
        self.assertEqual(refs[0]['source_type'], 'PROPOSAL')

    def test_no_files_of_type_means_no_call(self):
        scope = {**self.scope, 'files': {'RFP': ['12']}}
        with patch.object(be_evidence.be_chunk_search, 'search_project_chunks', self.fake()):
            self.assertEqual(be_evidence.make_search(scope, client=object())('x', 'PROPOSAL', 3), [])
        self.assertEqual(self.calls, [])


class AgentPoolTest(unittest.TestCase):
    def test_pool_and_question_refs_keep_be_location(self):
        pool = agents.EvidencePool()
        n = pool.add(be_evidence.chunk_ref(CHUNK))
        ref = pool.ref(n)
        self.assertEqual((ref['be_chunk_id'], ref['element_id'], ref['page']), ('12:e00049#0', 'e00049', 4))
        self.assertEqual(agents.ref_fields(ref)['bbox'], CHUNK['sourceRefs'][0]['loc']['bbox'])
        local = pool.ref(pool.add({'file_id': 'poc', 'source_type': 'RFP', 'locator': 'p:1', 'quote': '로컬'}))
        self.assertNotIn('be_chunk_id', agents.ref_fields(local))

    def test_seed_pool_looks_up_crosswalk_quotes_in_be_originals(self):
        crosswalk = [{'id': 'R1', 'rfp_ref': {'file_id': 'poc-rfp', 'source_type': 'RFP', 'locator': 'paragraph:3',
                                              'quote': '[p.4] 강사를 확보'}, 'proposal_refs': []}]
        asked = []

        def search(query, source_type, limit):
            asked.append((query, source_type, limit))
            return [be_evidence.chunk_ref(CHUNK)] if source_type == 'RFP' else []
        search.be_native = True
        pool = agents._seed_pool({'key': 'J1', 'crosswalk_ids': ['R1']}, [], crosswalk, search)
        self.assertEqual(asked[0], ('[p.4] 강사를 확보', 'RFP', 1))
        self.assertTrue(all(item.get('be_chunk_id') for item in pool.items))   # 로컬 대조표 근거는 넣지 않는다

    def test_seed_pool_without_be_keeps_crosswalk_refs(self):
        crosswalk = [{'id': 'R1', 'rfp_ref': {'file_id': 'poc-rfp', 'source_type': 'RFP', 'locator': 'p:3',
                                              'quote': '강사를 확보'}, 'proposal_refs': []}]
        pool = agents._seed_pool({'key': 'J1', 'crosswalk_ids': ['R1']}, [], crosswalk, lambda q, t, n: [])
        self.assertEqual(pool.items[0]['file_id'], 'poc-rfp')


class ContractAndScopeThreadingTest(unittest.TestCase):
    def test_native_ref_keeps_be_file_id_even_with_poc_map(self):
        ref = be_contract.evidence_ref(be_evidence.chunk_ref(CHUNK), {'12': 'poc-mapped-elsewhere'})
        self.assertEqual((ref['fileId'], ref['elementId'], ref['page'], ref['logicalPage']), ('12', 'e00049', 4, 2))
        self.assertEqual(be_contract.evidence_ref({'file_id': 'poc', 'source_type': 'RFP', 'locator': 'page:2',
                                                   'quote': 'q'}, {'poc': '12'})['fileId'], '12')

    def test_persona_search_uses_job_scope_when_enabled(self):
        calls = []

        def fake(project_id, query, **kwargs):
            calls.append(kwargs)
            return {'indexStatus': 'READY', 'chunks': [CHUNK]}
        token = be_jobs._PERSONA_REQUEST.set(BODY)
        try:
            with patch.dict(os.environ, {'PTSSAM_BE_CHUNK_SEARCH_ENABLED': 'true'}), \
                    patch.object(be_evidence.be_chunk_search, 'search_project_chunks', fake):
                search = be_jobs._project_search('poc', {'doc_namespace': 'unused'})
                refs = search('강사', 'RFP', 3)
        finally:
            be_jobs._PERSONA_REQUEST.reset(token)
        self.assertTrue(getattr(search, 'be_native', False))
        self.assertEqual((calls[0]['job_id'], calls[0]['attempt_no']), (BODY['jobId'], 1))
        self.assertEqual(refs[0]['be_chunk_id'], '12:e00049#0')
        with patch.dict(os.environ, {'PTSSAM_BE_CHUNK_SEARCH_ENABLED': ''}):
            self.assertFalse(getattr(be_jobs._project_search('poc', {}), 'be_native', False))

    def test_analysis_search_uses_draft_scope(self):
        from src.ai_eval import proposals
        run = type('Run', (), {})()
        run.be_scope = be_evidence.scope_from_request(BODY)          # 초안 작업: attempt 없음
        with patch.dict(os.environ, {'PTSSAM_BE_CHUNK_SEARCH_ENABLED': 'on'}):
            self.assertTrue(getattr(proposals._search_fn(run), 'be_native', False))
        with patch.dict(os.environ, {'PTSSAM_BE_CHUNK_SEARCH_ENABLED': ''}):
            self.assertFalse(getattr(proposals._search_fn(run), 'be_native', False))
        run.be_scope = None
        with patch.dict(os.environ, {'PTSSAM_BE_CHUNK_SEARCH_ENABLED': 'on'}):
            self.assertFalse(getattr(proposals._search_fn(run), 'be_native', False))

    def test_draft_materialize_records_be_scope_on_the_proposal(self):
        from src.ai_eval import be_initial_drafts as D
        doc = {'elements': [{'type': 'paragraph', 'text': '본문'}]}
        captured = {}
        with patch('src.ai_eval.proposals.create_proposal',
                   side_effect=lambda *a, **kw: captured.update(kw) or 'poc-1'):
            D.materialize_project({**BODY, 'files': BODY['files'][:2]}, fetch=lambda p, f: doc)
        self.assertEqual(captured['be_scope']['files'], {'RFP': ['12'], 'PROPOSAL': ['18']})
        self.assertIsNone(captured['be_scope']['attempt_no'])


if __name__ == '__main__':
    unittest.main()
