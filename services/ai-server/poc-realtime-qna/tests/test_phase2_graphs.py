"""Phase 2 graph split: per-file ingest reuse, per-file vector cleanup, composite retrieval, judge job without STT."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.ai_eval import flow_trace, lab_store, proposals, round_graphs as G, rounds as R
from src.ai_eval.local_vector_store import LocalVectorStore
from src.ai_eval.mariadb_vector_store import CompositeVectorStore, document_namespaces, open_document_store
from tests import test_proposals as tp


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



class RecordingProvider(tp.FakeProvider):
    texts: list = []

    def embed(self, texts):
        RecordingProvider.texts.extend(texts)
        return super().embed(texts)


def store(namespace):
    return LocalVectorStore(os.environ['PTSSAM_VECTOR_DB_PATH'], namespace=namespace, model_id='fake-embed', dimensions=4)


class FileIngestTest(tp.ProposalApiTest):
    def setUp(self):
        super().setUp()
        RecordingProvider.texts = []
        self.provider_patch = patch.object(proposals, 'configured_embedding_provider', RecordingProvider)
        self.provider_patch.start()
        self.addCleanup(self.provider_patch.stop)
        self.parsed = []
        real = proposals.parse_document

        def spy(path, **kwargs):
            self.parsed.append(kwargs['source_type'])
            return real(path, **kwargs)
        self.parse_patch = patch.object(proposals, 'parse_document', spy)
        self.parse_patch.start()
        self.addCleanup(self.parse_patch.stop)

    def files(self, pid):
        return {item['kind']: item for item in lab_store.list_project_files(pid)}

    def quotes(self, pid, *kinds):
        """Excerpt texts of the given files (from their ingest manifests)."""
        return {excerpt.quote for kind in kinds for excerpt in proposals.parse_file(self.files(pid)[kind])[0].excerpts}

    def embedded_excerpts(self, pid, *kinds):
        return self.quotes(pid, *kinds) & set(RecordingProvider.texts)

    def test_fresh_analysis_ingests_every_file_per_file_namespaces(self):
        pid = self.create().json()['proposal']['id']
        analysis = self.analysis(pid)
        self.assertEqual(self.parsed, ['RFP', 'PROPOSAL', 'EXPECTED_QA'])
        files = self.files(pid)
        self.assertEqual([entry['kind'] for entry in analysis['ingest']], ['RFP', 'PROPOSAL', 'EXPECTED_QA'])
        self.assertFalse(any(entry['parse_reused'] or entry['index_reused'] for entry in analysis['ingest']))
        self.assertEqual(len(analysis['doc_namespace']), 3)
        for entry, namespace in zip(analysis['ingest'], analysis['doc_namespace']):
            self.assertEqual(entry['namespace'], namespace)
            self.assertTrue(namespace.startswith(f"doc:{pid}:{files[entry['kind']]['id']}:"))
            self.assertEqual(store(namespace).count(), entry['evidence_count'])
            self.assertTrue(Path(files[entry['kind']]['stored_path']).with_suffix('.ingest.json').is_file())
        self.assertEqual(sum(e['evidence_count'] for e in analysis['ingest']), analysis['evidence_count'])

    def test_reanalyze_unchanged_reuses_every_file(self):
        pid = self.create().json()['proposal']['id']
        before = self.analysis(pid)
        self.parsed.clear()
        RecordingProvider.texts = []
        self.assertEqual(self.alice.post(f'/api/proposals/{pid}/reanalyze').status_code, 202)
        after = self.analysis(pid)
        self.assertEqual(self.parsed, [])                     # parse results came from the manifests
        self.assertEqual(self.embedded_excerpts(pid, 'RFP', 'PROPOSAL', 'EXPECTED_QA'), set())   # nothing re-embedded
        self.assertTrue(all(e['parse_reused'] and e['index_reused'] for e in after['ingest']))
        self.assertEqual(after['doc_namespace'], before['doc_namespace'])
        self.assertEqual(len(after['questions']), len(before['questions']))
        self.assertEqual(after['evidence_count'], before['evidence_count'])

    def test_replacing_one_file_reingests_only_that_file_and_drops_its_vectors_after_analysis(self):
        pid = self.create().json()['proposal']['id']
        before, old = self.analysis(pid), self.files(pid)
        old_rfp_ns = next(e['namespace'] for e in before['ingest'] if e['kind'] == 'RFP')
        self.parsed.clear()
        RecordingProvider.texts = []
        new_rfp = '새 RFP\n\n' + tp.RFP
        response = self.alice.patch(f'/api/proposals/{pid}', files={'rfp': ('rfp2.md', new_rfp.encode())})
        self.assertEqual(response.json()['status'], 'READY', response.text)
        after = {e['kind']: e for e in self.analysis(pid)['ingest']}
        self.assertEqual(self.parsed, ['RFP'])
        self.assertFalse(after['RFP']['parse_reused'] or after['RFP']['index_reused'])
        for kind in ('PROPOSAL', 'EXPECTED_QA'):
            self.assertTrue(after[kind]['parse_reused'] and after[kind]['index_reused'], kind)
        self.assertEqual(self.embedded_excerpts(pid, 'RFP'), self.quotes(pid, 'RFP'))          # new file embedded
        self.assertEqual(self.embedded_excerpts(pid, 'PROPOSAL', 'EXPECTED_QA'), set())        # others reused
        # After the re-analysis finalized, the replaced file's blob, manifest and vectors are gone; others untouched.
        self.assertFalse(Path(old['RFP']['stored_path']).exists())
        self.assertFalse(Path(old['RFP']['stored_path']).with_suffix('.ingest.json').exists())
        self.assertEqual(store(old_rfp_ns).count(), 0)
        for kind in ('PROPOSAL', 'EXPECTED_QA'):
            self.assertEqual(after[kind]['namespace'], next(e['namespace'] for e in before['ingest'] if e['kind'] == kind))
            self.assertGreater(store(after[kind]['namespace']).count(), 0)

    def patch_without_analysis(self, pid, name, text):
        """Replace the RFP while the re-analysis never runs, then mark it failed (as a crashed analysis would)."""
        with patch.object(proposals, '_start_analysis', lambda pid, token: None):
            self.assertEqual(self.alice.patch(f'/api/proposals/{pid}', files={'rfp': (name, text.encode())}).status_code, 200)
        lab_store.update_proposal(pid, status='FAILED', error='test')

    def test_replaced_file_evidence_stays_until_the_next_analysis_finalizes(self):
        pid = self.create().json()['proposal']['id']
        old = self.files(pid)['RFP']
        old_rfp_ns = next(e['namespace'] for e in self.analysis(pid)['ingest'] if e['kind'] == 'RFP')
        count = store(old_rfp_ns).count()
        manifest = Path(old['stored_path']).with_suffix('.ingest.json')
        self.patch_without_analysis(pid, 'rfp2.md', tp.RFP)
        # Blob gone at once; manifest + vectors kept so reports of earlier rounds still find this evidence.
        self.assertFalse(Path(old['stored_path']).exists())
        self.assertTrue(manifest.exists())
        self.assertEqual(store(old_rfp_ns).count(), count)
        self.assertTrue(any(ns == old_rfp_ns for ns in self.analysis(pid)['doc_namespace']))
        # The next successful analysis no longer uses it and removes both.
        self.assertEqual(self.alice.post(f'/api/proposals/{pid}/reanalyze').status_code, 202)
        self.assertNotIn(old_rfp_ns, self.analysis(pid)['doc_namespace'])
        self.assertEqual(store(old_rfp_ns).count(), 0)
        self.assertFalse(manifest.exists())

    def test_file_replaced_twice_before_analysing_is_cleaned_up(self):
        pid = self.create().json()['proposal']['id']
        self.patch_without_analysis(pid, 'rfp2.md', tp.RFP)
        middle = self.files(pid)['RFP']
        middle_ns = proposals.ingest_file(pid, middle, RecordingProvider())['namespace']   # e.g. failed after ingest
        self.assertGreater(store(middle_ns).count(), 0)
        self.patch_without_analysis(pid, 'rfp3.md', '세 번째\n\n' + tp.RFP)
        self.assertTrue(Path(middle['stored_path']).with_suffix('.ingest.json').exists())
        self.assertEqual(self.alice.post(f'/api/proposals/{pid}/reanalyze').status_code, 202)
        self.assertFalse(Path(middle['stored_path']).with_suffix('.ingest.json').exists())
        self.assertEqual(store(middle_ns).count(), 0)      # never in an analysis, still removed by its prefix

    def test_changed_content_or_broken_manifest_is_reparsed(self):
        pid = self.create().json()['proposal']['id']
        files = self.files(pid)
        Path(files['PROPOSAL']['stored_path']).with_suffix('.ingest.json').write_text('{broken', encoding='utf-8')
        Path(files['RFP']['stored_path']).write_text(tp.RFP + '\n\n추가 문단입니다.', encoding='utf-8')
        self.parsed.clear()
        self.alice.post(f'/api/proposals/{pid}/reanalyze')
        self.assertEqual(sorted(self.parsed), ['PROPOSAL', 'RFP'])
        ingest = {e['kind']: e for e in self.analysis(pid)['ingest']}
        self.assertFalse(ingest['RFP']['index_reused'])          # new content hash -> new namespace
        self.assertTrue(ingest['PROPOSAL']['index_reused'])      # same content: vectors reused after re-parse
        self.assertEqual(self.analysis(pid)['ingest'][0]['evidence_count'], len(tp.RFP.split('\n\n')) + 1)

    def test_ingest_file_unit(self):
        pid = self.create().json()['proposal']['id']
        result = proposals.ingest_file(pid, self.files(pid)['RFP'], tp.FakeProvider())
        self.assertEqual((result['kind'], result['parse_reused'], result['index_reused']), ('RFP', True, True))

    def test_legacy_single_namespace_is_removed_after_reanalysis(self):
        pid = self.create().json()['proposal']['id']
        legacy = f'doc:{pid}:0123456789abcdef'
        store(legacy).upsert(vector_id='0', vector=(1, 0, 0, 0), metadata={'quote': 'old'})
        analysis = self.analysis(pid)
        analysis['doc_namespace'] = legacy
        lab_store.update_proposal(pid, analysis_json=json.dumps(analysis))
        self.alice.post(f'/api/proposals/{pid}/reanalyze')
        self.assertEqual(store(legacy).count(), 0)
        self.assertEqual(len(self.analysis(pid)['doc_namespace']), 3)


class CompositeStoreTest(unittest.TestCase):
    def test_composite_query_equals_one_combined_namespace(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'PTSSAM_VECTOR_BACKEND': 'sqlite',
                                                                           'PTSSAM_VECTOR_DB_PATH': tmp + '/v.sqlite3'}):
            provider = tp.FakeProvider()
            files = {'f1': ['조립 계획', '품질 감사', '시험 일정'], 'f2': ['차량 설계', '보증 기간'], 'f3': ['예상 질문']}
            combined = store('combined')
            index = 0
            for file_id, texts in files.items():
                part = store(f'doc:p:{file_id}:k')
                for local, (text, vector) in enumerate(zip(texts, provider.embed(texts))):
                    meta = {'file_id': file_id, 'source_type': 'RFP' if file_id != 'f2' else 'PROPOSAL', 'quote': text}
                    part.upsert(vector_id=str(local), vector=vector.vector, metadata=meta)
                    combined.upsert(vector_id=f'{index:03d}', vector=vector.vector, metadata=meta)
                    index += 1
            composite = open_document_store([f'doc:p:{f}:k' for f in files], model_id='fake-embed', dimensions=4)
            self.assertIsInstance(composite, CompositeVectorStore)
            self.assertEqual(composite.count(), combined.count())
            for query in ('조립', '보증', '질문', '설계 품질'):
                vector = provider.embed([query])[0].vector
                for filters, limit in (({}, 3), ({}, 10), ({'source_type': 'PROPOSAL'}, 1), ({'source_type': 'RFP'}, 4)):
                    self.assertEqual([m['metadata'] for m in composite.query(vector=vector, filters=filters, limit=limit)],
                                     [m['metadata'] for m in combined.query(vector=vector, filters=filters, limit=limit)])
            single = open_document_store('doc:p:f1:k', model_id='fake-embed', dimensions=4)   # legacy string
            self.assertIsInstance(single, LocalVectorStore)
        self.assertEqual(document_namespaces(None), [])
        self.assertEqual(document_namespaces(['a', '', None, 'b']), ['a', 'b'])


class JudgeJobTest(unittest.TestCase):
    def test_job_runs_final_stt_first_and_hands_the_transcript_to_the_graph(self):
        order = []

        class Store:
            def change_jobs(self, *a):
                order.append('counter')
        with patch.object(R, '_store', Store), \
                patch.object(R, 'judge_step_final_stt', lambda *a: order.append(('stt', a[3], a[4])) or '정정된 전사'), \
                patch.object(G, 'run_judge_graph', lambda *a: order.append(('graph', a[3], a[4])) or {'status': 'complete'}):
            R._judge_job_body('r1', None, 't1', 2, b'audio', True)
        self.assertEqual(order, [('stt', 2, b'audio'), ('graph', '정정된 전사', True), 'counter'])

    def test_stt_step_failure_marks_the_judgment_failed_like_before(self):
        states = {'turns': [{'id': 't1', 'judgment_status': 'pending'}]}

        class Store:
            def change_jobs(self, *a):
                pass

        def update(round_id, owner, mutate):
            return mutate(states)
        with patch.object(R, '_store', Store), patch.object(R, 'update_state', update), \
                patch.object(R, 'judge_step_final_stt', side_effect=RuntimeError('whisper crashed')), \
                patch.object(G, 'run_judge_graph', side_effect=AssertionError('graph must not run')):
            R._judge_job_body('r1', None, 't1', 2, b'audio', True)
        self.assertEqual(states['turns'][0]['judgment_status'], 'failed')

    def test_refreshed_candidates_respect_the_live_state(self):
        state = {'questions': [{'id': 'q1'}, {'id': 'q2'}, {'id': 'q3'}, {'id': 'q4'}],
                 'turns': [{'kind': 'QUESTION', 'question_id': 'q2'}], 'question_status': {'q3': 'complete'}}
        nominated = [{'id': q, 'score': 0.9} for q in ('q1', 'q2', 'q3', 'q4', 'gone')]
        refreshed = R._refresh_candidates(state, {'id': 'q1'}, nominated)
        self.assertEqual([(question['id'], score) for question, score in refreshed], [('q4', 0.9)])


class FlowSpecTest(unittest.TestCase):
    def test_flow_spec_names_every_graph_node(self):
        keys = {flow['key']: {step['key'] for step in flow['steps']} for flow in flow_trace.FLOW_SPEC}
        self.assertLessEqual({'ingest', *(f'ingest:{n}' for n in proposals.INGEST_NODES), *proposals.PROJECT_NODES},
                             keys['analysis'])
        judge_nodes = set(G.judge_graph.get_graph().nodes) - {'__start__', '__end__'}
        self.assertLessEqual(judge_nodes | {'final_stt'}, keys['round'])


def load_tests(loader, tests, pattern):
    # FileIngestTest reuses ProposalApiTest's fixtures only; the inherited API tests already run in test_proposals.
    suite = unittest.TestSuite()
    for case in (CompositeStoreTest, JudgeJobTest, FlowSpecTest):
        suite.addTests(loader.loadTestsFromTestCase(case))
    for name in loader.getTestCaseNames(FileIngestTest):
        if name in FileIngestTest.__dict__:
            suite.addTest(FileIngestTest(name))
    return suite


if __name__ == '__main__':
    unittest.main()
