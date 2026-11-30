import unittest
from types import SimpleNamespace

from src.ai_eval.decision_workflow import SessionDecisionWorkflow
from src.ai_eval.question_generation import (CriterionGranularityError, EvidenceExcerpt, QuestionGenerator,
                                             _validate_criterion_granularity, criterion_parent)

EVIDENCE = EvidenceExcerpt('rfp-0', 'RFP', 'p.1', '오렌지라인 152량, 레드라인 74량을 조달한다.')


def batch(keys):
    return {'expected_qa_item_id': '1', 'generation_stage': 'INITIAL_25', 'questions': [
        {'question_text': f'질문 {i}번은 무엇인가요?', 'criterion_key': key, 'purpose': 'p', 'attitude': 'NEUTRAL',
         'expert_roles': ['BIZ'], 'priority': 2, 'evidence_refs': [EVIDENCE.as_dict()]} for i, key in enumerate(keys)]}


FINE = [f'납품 범위/항목 {i // 2}' for i in range(25)]  # 13 distinct details, at most 2 questions each
COARSE = ['기본·옵션 물량과 납품 범위'] * 25


class FakeGateway:
    def __init__(self, outputs):
        self.outputs, self.calls = list(outputs), []
    def generate_json(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(data=self.outputs.pop(0), model_id='fake', retry_count=0, latency_ms=1)


class CriterionGranularityTest(unittest.TestCase):
    def test_parent(self):
        self.assertEqual(criterion_parent('납품 범위/레드라인 물량'), '납품 범위')
        self.assertEqual(criterion_parent('legacy'), 'legacy')

    def test_fine_keys_pass(self):
        _validate_criterion_granularity(batch(FINE))

    def test_shared_or_flat_keys_fail(self):
        for keys in (COARSE, ['납품 범위/같은 항목'] * 25, [f'납품/{i % 5}' for i in range(25)]):
            with self.assertRaises(CriterionGranularityError):
                _validate_criterion_granularity(batch(keys))

    def test_coarse_batch_is_regenerated_then_fine_batch_accepted(self):
        gateway = FakeGateway([batch(COARSE), batch(FINE)])
        result = QuestionGenerator(gateway).generate_initial_25(
            expected_qa_item_id='1', expected_question='물량은?', expected_answer=None, evidence=[EVIDENCE])
        self.assertEqual(len(gateway.calls), 2)
        self.assertIn('상위 평가기준/세부 확인항목', gateway.calls[1]['system_prompt'])
        self.assertEqual(result.data['questions'][0]['criterion_key'], FINE[0])

    def test_coarse_batch_kept_on_last_attempt(self):
        gateway = FakeGateway([batch(COARSE), batch(COARSE)])
        result = QuestionGenerator(gateway).generate_initial_25(
            expected_qa_item_id='1', expected_question='물량은?', expected_answer=None, evidence=[EVIDENCE])
        self.assertEqual(len(result.data['questions']), 25)


class ParentGuardTest(unittest.TestCase):
    def verify(self, candidate_key, answered_key):
        decision = {'candidate_question_id': 'q2', 'cosine_similarity': 0.9, 'semantic_relation': 'same_criterion',
                    'propagate_status': True, 'reason': '같은 사항'}
        workflow = SessionDecisionWorkflow(FakeGateway([decision]))
        result, _ = workflow.verify_similarity_candidate(
            candidate_question_id='q2', candidate_criterion_key=candidate_key, answered_criterion_key=answered_key,
            answer_transcript='152량, 74량입니다', candidate_question_text='레드라인은?', cosine_similarity=0.9)
        return result['propagate_status']

    def test_same_parent_propagates(self):
        self.assertTrue(self.verify('납품 범위/레드라인 물량', '납품 범위/오렌지라인 물량'))

    def test_different_parent_blocked(self):
        self.assertFalse(self.verify('품질 보증/초도품 검사', '납품 범위/오렌지라인 물량'))


if __name__ == '__main__':
    unittest.main()
