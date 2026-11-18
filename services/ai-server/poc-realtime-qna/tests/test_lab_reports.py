import os
import tempfile
import unittest
from unittest.mock import patch

from src.ai_eval import lab_reports, lab_store
from src.ai_eval.evaluation_workflow import EvaluationWorkflowResult
from src.ai_eval.reporting import JudgeEvaluationInput, ExpertFeedbackInput, FeedbackStatus, compose_item_report


class LabReportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.temp.name + '/test.sqlite3'})
        self.env.start()
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(self.env.stop)
        self.question = {'id': 'q1', 'question_text': '어떻게 하나요?', 'criterion_key': 'c1',
                         'expert_roles': ['TEC'], 'evidence_refs': [{'file_id': 'f', 'source_type': 'RFP', 'locator': 'p1', 'quote': '원문'}]}
        lab_store.save_session('s1', {'ended': True, 'questions': [self.question],
            'history': [{'question': {'id': 'q1'}, 'transcript': '답변합니다'}]})

    def test_generate_persists_five_scores_and_reuses_report(self):
        calls = []
        class FakeWorkflow:
            def __init__(self, gateway): pass
            def evaluate_item(self, **kwargs):
                calls.append(kwargs)
                judges = tuple(JudgeEvaluationInput(role, role, score, '근거', tuple(kwargs['evidence']))
                    for role, score in zip(lab_reports.JUDGE_ROLES, [10, 20, 30, 40, 90]))
                feedback = (ExpertFeedbackInput('TEC', 'TEC', '개선 의견', FeedbackStatus.PASS),)
                composed = compose_item_report(question_id='q1', expert_roles=['TEC'], judges=judges, feedback=feedback)
                return EvaluationWorkflowResult(composed, (), judges)
        with patch.object(lab_reports, 'configured_gateway', return_value=object()), patch.object(lab_reports, 'EvaluationWorkflow', FakeWorkflow):
            result = lab_reports._generate_report('s1')
            again = lab_reports._generate_report('s1')
        self.assertEqual(result, again)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(result['items'][0]['scores']), 5)
        self.assertTrue(next(score for score in result['items'][0]['scores'] if score['role'] == 'TEC')['is_domain_expert'])
        self.assertFalse(next(score for score in result['items'][0]['scores'] if score['role'] == 'TEC')['excluded_from_mean'])
        self.assertNotIn('total_score', result)
        self.assertEqual(lab_store.get_report('s1'), result)

    def test_failed_generation_does_not_store_partial_report(self):
        with patch.object(lab_reports, 'configured_gateway', side_effect=RuntimeError('failure')):
            with self.assertRaises(RuntimeError):
                lab_reports._generate_report('s1')
        self.assertIsNone(lab_store.get_report('s1'))

    def test_active_session_cannot_be_reported(self):
        state = lab_store.get_session('s1')
        state['ended'] = False
        lab_store.save_session('s1', state)
        with self.assertRaises(RuntimeError):
            lab_reports._generate_report('s1')

if __name__ == '__main__':
    unittest.main()
