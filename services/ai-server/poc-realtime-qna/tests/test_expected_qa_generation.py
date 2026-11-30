"""Expected Q&A is optional: without the file the analysis drafts it from the RFP and proposal."""
import unittest
import unittest.mock

from src.ai_eval import proposals
import test_proposals as tp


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



class ExpectedQaGenerationTest(tp.ProposalApiTest):
    def create_without_qa(self):
        return self.alice.post('/api/proposals', data={'title': 'MBTA 제안', 'presentation_date': '2026-12-01'},
                               files={'rfp': ('rfp.md', tp.RFP.encode()), 'proposal': ('제안서.md', tp.PROPOSAL.encode())})

    def test_create_without_expected_qa_generates_items(self):
        response = self.create_without_qa()
        self.assertEqual(response.status_code, 202, response.text)
        pid = response.json()['proposal']['id']
        detail = self.alice.get(f'/api/proposals/{pid}').json()
        self.assertEqual((detail['status'], detail['error']), ('READY', None))
        self.assertEqual([f['kind'] for f in detail['files']], ['RFP', 'PROPOSAL'])
        analysis = self.analysis(pid)
        self.assertEqual(analysis['expected_qa_source'], 'GENERATED')
        generated = analysis['generated_expected_qa']
        # duplicate question and the ungrounded item are dropped; unknown item key I9 -> None
        self.assertEqual([(g['index'], g['item_key']) for g in generated], [(1, 'I1'), (2, None)])
        self.assertTrue(any(len(g['evidence_refs'][0]['quote']) > 12 for g in generated))  # short quotes restored to full excerpts
        self.assertEqual(analysis['expected_qa_count'], 2)
        self.assertEqual(sum(1 for q in analysis['questions'] if q.get('origin') != 'GAP'), 50)
        self.assertTrue(any('예상 질문 2개를 만들었습니다' in w for w in analysis['warnings']))
        self.assertIn('expected_qa_generation', analysis['stage_timings_sec'])
        self.assertEqual(self.gateway.calls.count('ptssam_expected_qa_generation'), 1)

    def test_detail_exposes_generated_items_for_the_screen(self):
        pid = self.create_without_qa().json()['proposal']['id']
        detail = self.alice.get(f'/api/proposals/{pid}').json()
        self.assertEqual((detail['expected_qa_source'], detail['has_expected_qa_file']), ('GENERATED', False))
        self.assertEqual([q['index'] for q in detail['expected_qa']], [1, 2])
        ref = detail['expected_qa'][0]['evidence_refs'][0]
        self.assertEqual(ref['file_name'], '제안서.md')                      # public ref with file name and label
        self.assertIn('label', ref)
        listed = self.alice.get('/api/proposals').json()['proposals'][0]
        self.assertFalse(listed['has_expected_qa'])
        uploaded = self.alice.get(f"/api/proposals/{self.create().json()['proposal']['id']}").json()
        self.assertEqual((uploaded['expected_qa_source'], uploaded['expected_qa']), ('UPLOAD', []))

    def test_uploaded_expected_qa_skips_generation(self):
        pid = self.create().json()['proposal']['id']
        analysis = self.analysis(pid)
        self.assertEqual((analysis['expected_qa_source'], analysis['generated_expected_qa']), ('UPLOAD', []))
        self.assertNotIn('ptssam_expected_qa_generation', self.gateway.calls)

    def test_generation_failure_fails_analysis_with_guidance(self):
        self.gateway.fail_expected_qa = True
        pid = self.create_without_qa().json()['proposal']['id']
        detail = self.alice.get(f'/api/proposals/{pid}').json()
        self.assertEqual(detail['status'], 'FAILED')
        self.assertIn('예상 Q&A 자동 생성에 실패했습니다', detail['error'])

    def test_no_grounded_items_fails_analysis(self):
        self.gateway.empty_expected_qa = True
        pid = self.create_without_qa().json()['proposal']['id']
        detail = self.alice.get(f'/api/proposals/{pid}').json()
        self.assertEqual(detail['status'], 'FAILED')
        self.assertIn('예상 Q&A 파일을 올려 주세요', detail['error'])

    def test_reanalyze_allowed_without_expected_qa(self):
        pid = self.create_without_qa().json()['proposal']['id']
        response = self.alice.post(f'/api/proposals/{pid}/reanalyze')
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(self.analysis(pid)['expected_qa_source'], 'GENERATED')

    def test_generated_count_env(self):
        with unittest.mock.patch.dict('os.environ', {'PTSSAM_GENERATED_EXPECTED_QA': '7'}):
            self.assertEqual(proposals.generated_expected_qa_count(), 7)
        for bad in ('2', '41', 'x'):
            with unittest.mock.patch.dict('os.environ', {'PTSSAM_GENERATED_EXPECTED_QA': bad}):
                self.assertEqual(proposals.generated_expected_qa_count(), proposals.DEFAULT_GENERATED_EXPECTED_QA)


if __name__ == '__main__':
    unittest.main()
