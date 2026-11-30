"""계약 추가분 동결본(v1.1) 테스트 — contracts/be_ai_v1_1.json, src/ai_eval/be_contract.py, src/ai_eval/interfaces.py."""
from __future__ import annotations

import copy
import inspect
import json
import os
import unittest
from unittest import mock

from jsonschema import Draft202012Validator

from src.ai_eval import be_contract as C
from src.ai_eval import doc_store, interfaces

EXAMPLES = json.loads((C.CONTRACT_PATH.parent / 'be_ai_v1_1_examples.json').read_text(encoding='utf-8'))

ITEM = {'id': '6a1f0a3c-92a2-4c1b-8a1d-3f5c2b7e9d01', 'question_text': '절체 판단 기준은 무엇입니까? 수치로 답해 주십시오.',
        'model_answer': '가용률 99.95% 30일 유지', 'rationale': 'RFP 3.2 무중단 전환 요구', 'question_type': 'EVIDENCE_REQUEST',
        'criterion_key': '기술/전환', 'item_key': 'I2', 'crosswalk_id': 'C07', 'priority': 2, 'base_priority': 2,
        'asker': 'J2', 'category': {'key': 'J2', 'name': '기술 위원'}, 'expected_qa': True,
        'evidence_refs': [{'file_id': 'f-prop', 'source_type': 'PRESENTATION', 'locator': 'page:12:image:1',
                           'quote': 'x' * 900}]}


class SchemaTest(unittest.TestCase):
    def test_bundle_is_valid_schema(self):
        Draft202012Validator.check_schema(C.bundle())
        for name in C.bundle()['$defs']:
            Draft202012Validator.check_schema(C.schema_for(name))

    def test_examples(self):
        for ex in EXAMPLES['valid']:
            with self.subTest(schema=ex['schema'], why=ex['why']):
                self.assertEqual(C.validate(ex['schema'], ex['body']), [])
        for ex in EXAMPLES['invalid']:
            with self.subTest(schema=ex['schema'], why=ex['why']):
                self.assertNotEqual(C.validate(ex['schema'], ex['body']), [])

    def test_additions_have_examples(self):
        covered = {ex['schema'] for ex in EXAMPLES['valid']}
        for name in ('personaGenerationJobRequest', 'personaGenerationJobResult', 'personaGenerationJobStatus',
                     'questionMeta', 'sessionStartMessage', 'questionAskEvent', 'judgmentUpdateEvent',
                     'followupAddedEvent', 'evaluationJobRequest', 'evaluationJobResult'):
            self.assertIn(name, covered)


class BuilderTest(unittest.TestCase):
    def test_meta_static_columns_only(self):
        meta = C.question_meta(ITEM)
        self.assertEqual(C.validate('questionMeta', meta), [])
        self.assertEqual((meta['confidence'], meta['userIndex'], meta['basePriority']), (0.5, 0.0, 2))
        self.assertNotIn('priority', meta)
        ref = meta['evidenceRefs'][0]
        self.assertEqual(ref['fileType'], 'ADDITIONAL')          # PRESENTATION never crosses the boundary
        self.assertEqual(ref['page'], 12)
        self.assertEqual(len(ref['quote']), C.QUOTE_MAX)

    def test_generated_question_and_file_id_map(self):
        q = C.generated_question(ITEM, 'TECHNOLOGY', file_ids={'f-prop': '103'})
        self.assertEqual(C.validate('generatedQuestion', q), [])
        self.assertEqual(q['evidence'][0]['fileId'], '103')
        self.assertEqual(q['questionRef'], ITEM['id'])
        self.assertEqual(q['origin'], 'EXPECTED_QA')
        gap = C.generated_question({**ITEM, 'gap': {'id': 'C07', 'status': 'MISSING'}}, 'TECHNOLOGY')
        self.assertEqual(gap['origin'], 'GAP')

    def test_non_uuid_id_gets_stable_ref(self):
        a = C.question_ref({'id': 'q-17'})
        self.assertEqual(a, C.question_ref({'id': 'q-17'}))
        self.assertNotEqual(a, C.question_ref({'id': 'q-18'}))

    def test_judgment_mapping_d34(self):
        cases = {'complete': ('BLUE', 'RESOLVED', 'complete'), 'incomplete': ('RED', 'UNRESOLVED', 'incomplete'),
                 'unclassified': ('YELLOW', 'UNVERIFIABLE', 'hold')}
        for internal, (grade, resolution, status) in cases.items():
            with self.subTest(internal=internal):
                data = C.judgment_update_data('t1', ITEM['id'], {'status': internal, 'satisfied_points': ['a'],
                                                                 'missing_points': ['b']})
                self.assertEqual((data['grade'], data['resolution'], data['updateStatus']), (grade, resolution, status))
                self.assertEqual(C.validate('judgmentUpdateEvent', C.envelope('judgment.update', data, 1)), [])
        # incomplete with satisfied points is still RED (D34 replaces D4's YELLOW)
        partial = C.judgment_update_data('t1', 'r', {'status': 'incomplete', 'satisfied_points': ['a', 'b']})
        self.assertEqual(partial['grade'], 'RED')
        self.assertIn('feedback', partial)

    def test_agent_feedback_converted(self):
        data = C.judgment_update_data('t1', 'r', {'status': 'incomplete', 'update_status': 'incomplete', 'feedback': {
            'summary': 's', 'numeric_issues': [{'claim': '99.9', 'correct': '99.95', 'locator': 'page:3'}],
            'weak_logic': ['w'], 'suggestions': ['g']}})
        self.assertEqual(data['feedback']['numericIssues'][0]['correct'], '99.95')
        self.assertEqual(data['feedback']['weakLogic'], ['w'])

    def test_followup_purpose_type(self):
        data = C.followup_added_data({'id': 'x', 'question_text': '롤백 조건은 무엇입니까?', 'purpose_type': 'PRESSURE'},
                                     ITEM['id'], 312)
        self.assertEqual(data['purposeType'], 'PRESSURE')
        self.assertEqual(C.validate('followupAddedEvent', C.envelope('followup.added', data, 2)), [])
        legacy = C.followup_added_data({'id': 'y', 'question_text': '범위를 명확히 해 주십시오.', 'purpose_type': 'CLARIFY'},
                                       ITEM['id'], 312)
        self.assertEqual(legacy['purposeType'], 'REVISIT')       # D21: CLARIFY → REVISIT


class InterfaceTest(unittest.TestCase):
    def test_doc_store_module_matches_protocol(self):
        for name in interfaces.DOC_STORE_METHODS:
            with self.subTest(method=name):
                proto = inspect.signature(getattr(interfaces.DocStore, name))
                impl = inspect.signature(getattr(doc_store, name))
                self.assertEqual(list(proto.parameters)[1:], list(impl.parameters))
        public = {n for n, f in vars(doc_store).items() if inspect.isfunction(f) and not n.startswith('_')
                  and f.__module__ == doc_store.__name__}
        self.assertEqual(public, set(interfaces.DOC_STORE_METHODS))

    def test_open_doc_store(self):
        with mock.patch.dict(os.environ, {'PTSSAM_DOC_STORE': ''}):
            self.assertIsInstance(interfaces.open_doc_store(), interfaces.DocStore)
        with mock.patch.dict(os.environ, {'PTSSAM_DOC_STORE': 'mysql'}):
            with self.assertRaises(ValueError):
                interfaces.doc_store_backend()

    def test_session_context_and_question(self):
        start = next(ex['body'] for ex in EXAMPLES['valid'] if ex['schema'] == 'sessionStartMessage')
        ctx = interfaces.SessionContext.from_message(start['data'])
        self.assertEqual((ctx.mode, ctx.round_no, ctx.no_speech_timeout_sec), ('REAL', 3, 15))
        self.assertEqual(len(ctx.participant_persona_ids), 5)
        q = interfaces.OutgoingQuestion(turn_id='t1', question_ref=ITEM['id'], persona_id=312, kind='MAIN',
                                        question_no=1, text=ITEM['question_text'])
        self.assertEqual(C.validate('questionAskEvent', C.envelope('question.ask', q.data(None), 1)), [])

    def test_protocols_are_async(self):
        for cls, names in ((interfaces.SessionTransport, ('send_question', 'send_event')),
                           (interfaces.TurnHandler, ('on_session_start', 'on_turn_end', 'on_answer_finish'))):
            for name in names:
                self.assertTrue(inspect.iscoroutinefunction(getattr(cls, name)), name)


if __name__ == '__main__':
    unittest.main()
