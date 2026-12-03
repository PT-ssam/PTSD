import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai_eval import agents, be_contract, be_registry, evaluation_jobs, lab_store, round_reports, rounds  # noqa: E402


class QuestionTopicFeedbackTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, 'lab.sqlite3')
        self.env_patch = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.db_path})
        self.env_patch.start()
        self.project_id = 'poc-proj-287'
        analysis = {
            'judges': [
                {'key': 'J1', 'name': '기술 위원', 'base_role': 'TECH', 'focus': '기술', 'item_keys': ['I1']},
                {'key': 'J2', 'name': '비용 위원', 'base_role': 'COST', 'focus': '비용', 'item_keys': ['I2']},
            ],
            'evaluation_items': [
                {'key': 'I1', 'name': '기술 아키텍처', 'points': 50, 'judge_key': 'J1'},
                {'key': 'I2', 'name': '비용·인력', 'points': 50, 'judge_key': 'J2'},
            ],
            'questions': [
                {
                    'id': 'q-legacy',
                    'criterion_key': '비용·인력/인력 산정 기준',
                    'question_text': '구버전 질문입니다.',
                    'asker': 'J2',
                    'expert_roles': ['J2'],
                    'item_key': 'I2',
                    'priority': 3,
                    'evidence_refs': [{'file_id': 'f1', 'source_type': 'PROPOSAL', 'locator': 'page:1', 'quote': '근거'}],
                },
            ],
            'pipeline': 'legacy',
        }
        lab_store.seed_project(self.project_id, title='주제·피드백 테스트', owner_id='owner-1', status='READY',
                               analysis=analysis)
        be_registry.link_project('287', self.project_id, {})
        be_registry.link_persona('27', self.project_id, 'J1', 'TECH')
        be_registry.link_persona('28', self.project_id, 'J2', 'COST')

    def tearDown(self):
        self.env_patch.stop()
        self.tmp.cleanup()

    def test_1_generated_question_preserves_topic_separately_from_criterion_key(self):
        pool = agents.EvidencePool()
        pool.add({'file_id': '45', 'source_type': 'PROPOSAL', 'locator': 'page:2', 'section': '인력 계획',
                  'quote': 'AI Agent 개발에 고급 개발자 3명을 6개월 투입한다.'})
        batch = {
            'questions': [
                {
                    'question_text': 'AI Agent 개발에 투입되는 고급 개발자 3명의 산정 근거가 무엇입니까?',
                    'topic': 'AI Agent 투입 인력 산정 근거',
                    'model_answer': '저희는 모듈별 공수 산정 기준에 따라 3명을 배치했습니다.',
                    'rationale': '인력 산정 타당성 확인',
                    'answer_basis': 'SUPPORTED',
                    'question_type': 'EVIDENCE_REQUEST',
                    'business_element': 'E05',
                    'criterion_key': '비용·인력/개발 인력 공수 산정',
                    'item_key': 'I2',
                    'crosswalk_id': '',
                    'importance': 2,
                    'attitude': 'NEUTRAL',
                    'evidence_ids': [1],
                },
                {
                    'question_text': '주제가 비어 있는 질문은 criterionKey나 문장으로 대체하면 안 됩니다.',
                    'topic': '',
                    'model_answer': '답변입니다.',
                    'rationale': '테스트',
                    'answer_basis': 'SUPPORTED',
                    'question_type': 'FACT_CHECK',
                    'business_element': 'E05',
                    'criterion_key': '비용·인력/대체 금지 검증',
                    'item_key': 'I2',
                    'crosswalk_id': '',
                    'importance': 3,
                    'attitude': 'NEUTRAL',
                    'evidence_ids': [1],
                },
            ]
        }
        judge = {'key': 'J2', 'name': '비용 위원'}
        items = [{'key': 'I2', 'name': '비용·인력'}]
        qs = agents._questions_from_batch(batch, pool, judge, [], items)
        self.assertEqual(len(qs), 2)
        self.assertEqual(qs[0]['topic'], 'AI Agent 투입 인력 산정 근거')
        self.assertLessEqual(len(qs[0]['topic']), 25)
        self.assertNotEqual(qs[0]['topic'], qs[0]['criterion_key'])
        # 빈 topic은 criterionKey나 질문 앞 25자로 대체하지 않고 None 유지
        self.assertIsNone(qs[1]['topic'])

        gen0 = be_contract.generated_question(qs[0], 'COST')
        self.assertEqual(gen0['topic'], 'AI Agent 투입 인력 산정 근거')
        self.assertEqual(gen0['meta']['topic'], 'AI Agent 투입 인력 산정 근거')
        gen1 = be_contract.generated_question(qs[1], 'COST')
        self.assertIsNone(gen1['topic'])
        self.assertIsNone(gen1['meta']['topic'])

    def test_2_reused_be_question_preserves_topic_and_short_feedback_variants(self):
        be_questions = [
            {
                'questionId': '801',
                'personaId': '28',
                'judge_key': 'J2',
                'text': 'AI Agent 투입 인력 3명의 산정 근거가 무엇입니까?',
                'priority': 5,
                'metadata': {
                    'questionRef': 'ref-801',
                    'topic': 'AI Agent 투입 인력 산정 근거',
                    'itemKey': 'I2',
                    'criterionKey': '비용·인력/공수 산정',
                    'meta': {'topic': 'AI Agent 투입 인력 산정 근거', 'itemKey': 'I2'},
                },
            },
            {
                'questionId': '802',
                'personaId': '27',
                'judge_key': 'J1',
                'text': '구버전 질문(topic 없음)입니다.',
                'priority': 4,
                'metadata': {
                    'questionRef': 'ref-802',
                    'itemKey': 'I1',
                    'criterionKey': '기술 아키텍처/장애 복구',
                },
            },
        ]
        with patch('src.ai_eval.rounds.prefetch_audio'), \
             patch('src.ai_eval.rounds._prefetch_queue'), \
             patch('src.ai_eval.rounds._schedule_next_select'), \
             patch('src.ai_eval.rounds._run_jobs'):
            started = rounds.start_round(self.project_id, 'owner-1', {'mode': 'real', 'be_questions': be_questions})
            round_id = started['round_id']
            t1 = started['turn']['turn_id']
            res1 = rounds.answer_turn(round_id, 'owner-1', turn_id=t1, transcript='3명 산정 근거 설명', duration_sec=4.0)
            t2 = res1['turn']['turn_id']
            rounds.answer_turn(round_id, 'owner-1', turn_id=t2, transcript='장애 복구 설명', duration_sec=4.0)

        ctx = round_reports.prepare_report(round_id, 'owner-1', settle=False)
        results = {}
        for thread in ctx['threads']:
            root = thread['root']
            if root.get('be_question_id') == '801':
                # 한쪽(improve_short)만 있는 케이스 검증
                coaching = {
                    'title': '인력 산정 근거',
                    'feedback': '장문 피드백 원문은 그대로 유지됩니다.',
                    'praise_short': '',
                    'improve_short': '투입 공수 산출 근거와 역할 분담 명시 필요',
                    'model_answer': '모범 답변 원문은 그대로 유지됩니다.',
                    'evidence_refs': [],
                    'audit': {'status': 'PASSED', 'revisions': 0},
                }
            else:
                # 구버전(한 줄 피드백 둘 다 없음) 케이스 검증
                coaching = {
                    'title': '장애 복구',
                    'feedback': '구버전 장문 피드백입니다.',
                    'praise_short': '',
                    'improve_short': '',
                    'model_answer': '구버전 모범 답변입니다.',
                    'evidence_refs': [],
                    'audit': {'status': 'PASSED', 'revisions': 0},
                }
            results[root['id']] = {
                'scored': {
                    'scores': {ind: {'by_judge': {'J1': 8}, 'excluded': [], 'protected': [], 'avg': 8,
                                     'reason': 'ok', 'reasons': {'J1': 'ok'}} for ind in round_reports.INDICATORS},
                    'avg': {ind: 8 for ind in round_reports.INDICATORS},
                    'exact_avg': {ind: 8.0 for ind in round_reports.INDICATORS},
                },
                'coaching': coaching,
                'claims': [],
            }

        raw_report = round_reports.compose_report(ctx, 'owner-1', results)
        v1 = evaluation_jobs.to_report_v1('s-287', 'REAL', ctx['state'], raw_report, self.project_id)
        by_qid = {q['questionId']: q for q in v1['questions']}

        q801 = by_qid['801']
        self.assertEqual(q801['topic'], 'AI Agent 투입 인력 산정 근거')
        self.assertEqual(q801['feedback'], '장문 피드백 원문은 그대로 유지됩니다.')
        self.assertEqual(q801['improvedAnswer'], '모범 답변 원문은 그대로 유지됩니다.')
        self.assertEqual(q801['answerFeedback']['praiseShort'], '')
        self.assertEqual(q801['answerFeedback']['improveShort'], '투입 공수 산출 근거와 역할 분담 명시 필요')

        # 구버전 질문·보고서: topic은 criterionKey로 대체되지 않고 None, 한 줄 피드백 없으면 answerFeedback=None
        q802 = by_qid['802']
        self.assertIsNone(q802['topic'])
        self.assertIsNone(q802['answerFeedback'])

    def test_3_both_short_feedback_fields_present(self):
        fb = be_contract.feedback_body({
            'summary': '전반적으로 우수',
            'praise_short': '일정과 담당 역할을 수치로 명확히 제시함',
            'improve_short': '권한 연동 지연 시 대체 일정 보완 필요',
        })
        self.assertEqual(fb['praiseShort'], '일정과 담당 역할을 수치로 명확히 제시함')
        self.assertEqual(fb['improveShort'], '권한 연동 지연 시 대체 일정 보완 필요')


if __name__ == '__main__':
    unittest.main()
