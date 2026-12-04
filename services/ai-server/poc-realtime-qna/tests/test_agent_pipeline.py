"""Agent pipeline (sprint 11/23): image extraction, question-set learning signals, the four agents, the analysis
graph end to end and the in-round question-update agent (fakes only — no model, no network)."""
import json
import os
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from src.ai_eval import agent_loop, agents, doc_store, lab_auth, lab_store, media, proposals, question_set, rounds
from src.ai_eval.agent_prompts import (DOC_SUMMARY_SCHEMA, JUDGE_QUESTION_SET_SCHEMA, PANEL_SCHEMA, PRIORITIZE_SCHEMA,
                                       QUESTION_UPDATE_SCHEMA)
from src.ai_eval.bedrock_gateway import StructuredModelResult, bedrock_schema_subset, validate_bedrock_strict_shape
from src.ai_eval.question_store import POOL_SCORE_BAND, MemoryQuestionStore
from tests import test_proposals as P
from tests import test_rounds as T


def png(width=400, height=300, size=20_000, seed=b'a'):
    header = b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', width, height) + b'\x08\x02\x00\x00\x00'
    return header + seed * (size - len(header))


def result(data, model='fake'):
    return StructuredModelResult(data=data, model_id=model, latency_ms=1, retry_count=0)


# ---------------------------------------------------------------- media

class MediaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_pptx_images_keep_slide_numbers_and_skip_icons_and_duplicates(self):
        path = self.root / 'deck.pptx'
        rels = ('<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/image1.png"/>'
                '<Relationship Id="r2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="../media/icon.png"/>'
                '</Relationships>')
        rels2 = rels.replace('image1.png', 'image2.png').replace('icon.png', 'image1.png')
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('ppt/slides/slide1.xml', '<x/>')
            archive.writestr('ppt/slides/slide2.xml', '<x/>')
            archive.writestr('ppt/slides/_rels/slide1.xml.rels', rels)
            archive.writestr('ppt/slides/_rels/slide2.xml.rels', rels2)
            archive.writestr('ppt/media/image1.png', png(seed=b'a'))
            archive.writestr('ppt/media/image2.png', png(seed=b'b'))
            archive.writestr('ppt/media/icon.png', png(32, 32, seed=b'c'))
        images = media.extract_images(path)
        self.assertEqual([image.locator for image in images], ['slide:1:image:1', 'slide:2:image:1'])
        self.assertEqual([image.page_no for image in images], [1, 2])
        self.assertEqual(images[0].mime, 'image/png')
        self.assertEqual((images[0].width, images[0].height), (400, 300))

    def test_docx_images_and_cap(self):
        path = self.root / 'doc.docx'
        with zipfile.ZipFile(path, 'w') as archive:
            for n in range(5):
                archive.writestr(f'word/media/image{n}.png', png(seed=bytes([65 + n])))
        self.assertEqual(len(media.extract_images(path)), 5)
        self.assertEqual(len(media.extract_images(path, limit=2)), 2)
        with patch.dict(os.environ, {'PTSSAM_IMAGE_MAX_PER_FILE': '0'}):
            self.assertEqual(media.extract_images(path), [])

    def test_unreadable_or_unsupported_file_never_raises(self):
        (self.root / 'a.txt').write_text('x')
        (self.root / 'b.pptx').write_bytes(b'not a zip')
        self.assertEqual(media.extract_images(self.root / 'a.txt'), [])
        self.assertEqual(media.extract_images(self.root / 'b.pptx'), [])


# ---------------------------------------------------------------- question set signals

class QuestionSetFormulaTest(unittest.TestCase):
    def test_confidence_rises_with_field_hits(self):
        self.assertEqual(question_set.confidence(0), 0.5)
        self.assertGreater(question_set.confidence(2), question_set.confidence(1))
        self.assertLess(question_set.confidence(50), 1.0001)

    def test_user_index_reflects_previous_failures(self):
        self.assertEqual(question_set.user_index(None), 0.0)
        self.assertEqual(question_set.user_index({'asked': 1, 'complete': 1}), 0.0)
        failing = question_set.user_index({'asked': 3, 'incomplete': 2, 'hold': 1})
        holding = question_set.user_index({'asked': 3, 'hold': 3})
        self.assertGreater(failing, holding)
        self.assertLessEqual(failing, 1.0)

    def test_priority_band_from_score(self):
        self.assertEqual(question_set.score_to_priority(1.0), 1)
        self.assertEqual(question_set.score_to_priority(0.0), 5)
        base_only = question_set.priority_score(3, question_set.confidence(0), 0.0)
        failing = question_set.priority_score(3, question_set.confidence(0), 1.0)
        self.assertGreater(failing, base_only)
        self.assertLess(question_set.score_to_priority(failing), question_set.score_to_priority(base_only) + 1)

    def test_priority_change_moves_bands_from_the_last_judgment(self):
        cases = [(None, 3), ({'asked': 1, 'incomplete': 1, 'last_status': 'incomplete'}, 2),
                 ({'asked': 2, 'incomplete': 2, 'last_status': 'incomplete'}, 1),
                 ({'asked': 1, 'hold': 1, 'last_status': 'unclassified'}, 2),
                 ({'asked': 1, 'complete': 1, 'last_status': 'complete'}, 4),
                 ({'asked': 3, 'complete': 2, 'incomplete': 1, 'last_status': 'complete'}, 5)]
        for stats, expected in cases:
            self.assertEqual(question_set.effective_priority(3, stats), expected, stats)
        self.assertEqual(question_set.effective_priority(1, {'incomplete': 2, 'last_status': 'incomplete'}), 1)

    def test_weights_from_env(self):
        with patch.dict(os.environ, {'PTSSAM_PRIORITY_WEIGHTS': '1,1,2'}):
            self.assertEqual(question_set.weights(), (0.25, 0.25, 0.5))
        with patch.dict(os.environ, {'PTSSAM_PRIORITY_WEIGHTS': 'bad'}):
            self.assertEqual(question_set.weights(), question_set.DEFAULT_WEIGHTS)

    def test_enrich_and_public_row(self):
        questions = [{'id': 'a', 'question_text': 'A?', 'priority': 3, 'asker': 'J2', 'question_type': 'FACT_CHECK',
                      'category': {'key': 'J2', 'name': '기술 위원'}, 'model_answer': '모범', 'rationale': '이유',
                      'evidence_refs': [{'file_id': 'f', 'source_type': 'PROPOSAL', 'locator': 'page:3', 'quote': '원문'}]}]
        stats = {'a': {'asked': 2, 'incomplete': 1, 'hold': 1, 'field_hits': 2, 'last_status': 'unclassified'}}
        enriched = question_set.enrich(questions, stats)[0]
        self.assertEqual(enriched['judgment_status'], '보류')
        self.assertEqual(enriched['base_priority'], 3)
        self.assertGreater(enriched['user_index'], 0)
        self.assertEqual((enriched['priority'], enriched['priority_change']), (1, -2))   # 보류 −1, 현장 출제 −1
        self.assertEqual(enriched['priority_reason'], '지난 회차 보류 · 현장 출제')
        row = question_set.public_row(enriched)
        self.assertEqual(row['question_type_label'], '수치·사실 확인')
        self.assertEqual(row['category'], {'key': 'J2', 'name': '기술 위원'})
        self.assertEqual(row['locations'], ['제안서 · p.3'])

    def test_siblings_move_one_band(self):
        state = {'turns': [], 'question_status': {}, 'questions': [
            {'id': 'cur', 'asker': 'J2', 'item_key': 'I1', 'criterion_key': 'a/b', 'queue_score': 2 * POOL_SCORE_BAND},
            {'id': 's1', 'asker': 'J2', 'item_key': 'I1', 'criterion_key': 'a/c', 'queue_score': 3 * POOL_SCORE_BAND + 4},
            {'id': 'other', 'asker': 'J3', 'item_key': 'I1', 'criterion_key': 'a/d', 'queue_score': 3 * POOL_SCORE_BAND},
            {'id': 'dyn', 'asker': 'J2', 'item_key': 'I1', 'criterion_key': 'a/b', 'origin': 'DYNAMIC', 'queue_score': 1.0}]}
        current = state['questions'][0]
        self.assertEqual(question_set.sibling_ids(state, current), ['s1'])
        self.assertEqual(question_set.shifted_scores(state, ['s1'], -1), {'s1': 2 * POOL_SCORE_BAND + 4})
        self.assertEqual(question_set.shifted_scores(state, ['s1'], +1), {'s1': 4 * POOL_SCORE_BAND + 4})

    def test_memory_store_reprioritize(self):
        store = MemoryQuestionStore()
        store.load('r', [{'id': 'a', 'criterion_key': 'k1', 'queue_score': 2e6},
                         {'id': 'b', 'criterion_key': 'k2', 'queue_score': 3e6}])
        self.assertEqual(store.reprioritize('r', {'b': 1e6, 'missing': 5.0}), 1)
        self.assertEqual(store.peek('r', 1)[0]['id'], 'b')
        self.assertEqual(store.version('r'), 1)


# ---------------------------------------------------------------- agents (unit)

class ScriptedGateway:
    """Answers by schema name from a script; action schemas get the scripted tool calls, then final."""

    def __init__(self, answers: dict, actions: dict | None = None):
        self.answers, self.actions, self.calls = answers, {k: list(v) for k, v in (actions or {}).items()}, []

    def generate_json(self, *, task, schema_name, schema, system_prompt, payload, temperature=0):
        validate_bedrock_strict_shape(bedrock_schema_subset(schema))
        self.calls.append(schema_name)
        if schema_name.endswith('_action'):
            queue = self.actions.get(schema_name) or []
            step = queue.pop(0) if queue else {'action': 'final'}
            data = {'action': step['action'], 'args': {'query': step.get('query', ''), 'ref': step.get('ref', ''),
                                                       'source_type': step.get('source_type', '')}, 'note': ''}
        else:
            answer = self.answers[schema_name]
            data = answer(payload) if callable(answer) else answer
            if isinstance(data, Exception):
                raise data
        Draft202012Validator(schema).validate(data)
        return result(data)


def meta(i, kind='PROPOSAL'):
    return {'file_id': f'f-{kind}', 'source_type': kind, 'locator': f'page:{i}', 'quote': f'{kind} 원문 {i}: 가용률 99.9% 목표'}


def fake_search(query, source_type, limit):
    kind = source_type or 'PROPOSAL'
    return [meta(n, kind) for n in range(1, limit + 1)]


ITEMS = [{'key': 'I1', 'name': '기술', 'points': 40, 'description': '기술 접근'},
         {'key': 'I2', 'name': '품질', 'points': 20, 'description': '품질 관리'}]
CROSSWALK = [{'id': 'R1', 'item_key': 'I1', 'item_name': '기술', 'requirement': '가용률 99.9% 이상', 'mandatory': True,
              'status': 'CONTRADICTED', 'reason': '제안서는 99%', 'severity': 3, 'rfp_ref': meta(1, 'RFP'),
              'proposal_refs': [meta(2)]},
             {'id': 'R2', 'item_key': 'I2', 'item_name': '품질', 'requirement': '품질 감사', 'mandatory': True,
              'status': 'ADDRESSED', 'reason': '있음', 'severity': 1, 'rfp_ref': meta(3, 'RFP'), 'proposal_refs': []}]
PERSONAS = {'personas': [{'role_key': role, 'name': f'{role} 위원', 'domain_scope': [role], 'persona_prompt': f'{role} 기본 페르소나 문장입니다. 근거로 묻습니다.'}
                         for role in ('BIZ', 'TEC', 'OPS', 'QSS', 'PRF')], 'shared_rules': ['근거만']}


def panel_answer(item_keys=None):
    judges = [{'key': f'J{i}', 'base_role': role, 'name': f'{role} 맞춤 위원', 'focus': '중점', 'specialty': '세부',
               'persona_prompt': '이번 사업에서는 가용률을 봅니다.', 'item_keys': [], 'crosswalk_ids': [],
               'focus_topics': ['가용률']} for i, role in enumerate(('BIZ', 'TEC', 'OPS', 'QSS', 'PRF'), 1)]
    for key, keys in (item_keys or {}).items():
        judges[int(key[1]) - 1]['item_keys'] = keys
    return {'judges': judges, 'panel_notes': ''}


def question_set_answer(payload):
    n = len(payload['source_evidence'])
    return {'questions': [
        {'answer_basis': 'SUPPORTED', 'question_text': '가용률 99.9%를 어떻게 보장합니까?', 'topic': '가용률 99.9% 보장 방안', 'model_answer': '이중화로 보장합니다.', 'rationale': 'RFP 필수',
         'question_type': 'REQUIREMENT_CHECK', 'business_element': 'E05', 'criterion_key': '기술/가용률', 'item_key': 'I1', 'crosswalk_id': 'R1',
         'importance': 1, 'attitude': 'CHALLENGING', 'evidence_ids': [1, 2]},
        {'answer_basis': 'SUPPORTED', 'question_text': '근거 없는 질문?', 'topic': '근거 없음', 'model_answer': '', 'rationale': '', 'question_type': 'RISK', 'business_element': 'E10',
         'criterion_key': '기술/없음', 'item_key': '', 'crosswalk_id': '', 'importance': 3, 'attitude': 'NEUTRAL',
         'evidence_ids': [n + 5]},
        {'answer_basis': 'SUPPORTED', 'question_text': '가용률 99.9%를 어떻게 보장합니까?', 'topic': '가용률 중복', 'model_answer': '중복', 'rationale': '',
         'question_type': 'RISK', 'business_element': 'E10', 'criterion_key': '기술/중복', 'item_key': 'I9', 'crosswalk_id': 'R9', 'importance': 2,
         'attitude': 'NEUTRAL', 'evidence_ids': [1]},
        {'answer_basis': 'SUPPORTED', 'question_text': '품질 감사 주기는?', 'topic': '품질 감사 주기', 'model_answer': '분기별', 'rationale': '품질', 'question_type': 'FACT_CHECK', 'business_element': 'E09',
         'criterion_key': '평문', 'item_key': 'I9', 'crosswalk_id': '', 'importance': 2, 'attitude': 'FRIENDLY',
         'evidence_ids': [1]}]}


class BusinessElementTest(unittest.TestCase):
    """사업 요소 12개(질문의 큰 확인 사유)가 프롬프트·스키마·질문 데이터에 들어간다."""

    def test_prompts_and_schema_carry_the_twelve_elements(self):
        from src.ai_eval import agent_prompts as P
        self.assertEqual(len(P.BUSINESS_ELEMENTS), 12)
        self.assertEqual(sorted(c for codes in P.ROLE_ELEMENTS.values() for c in codes), list(P.ELEMENT_CODES))
        for prompt in (P.PANEL_FINAL_PROMPT, P.JUDGE_QUESTION_SET_PROMPT):
            self.assertIn('E12 인계·활용·사후관리', prompt)
            self.assertIn('억지로 만들지 않습니다', prompt)
        item = JUDGE_QUESTION_SET_SCHEMA['properties']['questions']['items']
        self.assertEqual(item['properties']['business_element']['enum'], list(P.ELEMENT_CODES))

    def test_judge_payload_and_questions(self):
        seen = {}

        def answer(payload):
            seen['elements'] = payload['judge']['business_elements']
            data = question_set_answer(payload)
            data['questions'][3]['business_element'] = 'E07'
            return data

        gateway = ScriptedGateway({'ptssam_judge_question_set': answer})
        judge = {'key': 'J3', 'base_role': 'OPS', 'name': '운영 위원', 'item_keys': ['I1'], 'crosswalk_ids': ['R1'],
                 'focus_topics': []}
        with patch.dict(os.environ, {'PTSSAM_AGENT_JUDGES': '0'}):
            questions, _ = agents.run_judge_agent(gateway, judge=judge, items=ITEMS, crosswalk=CROSSWALK, summaries={},
                                                  search=fake_search)
        self.assertEqual([e['code'] for e in seen['elements']], ['E07', 'E11', 'E12'])
        by_text = {q['question_text']: q for q in questions}
        self.assertEqual(by_text['가용률 99.9%를 어떻게 보장합니까?']['business_element'], 'E05')
        self.assertEqual(by_text['품질 감사 주기는?']['business_element'], 'E07')
        self.assertTrue(by_text['품질 감사 주기는?']['criterion_key'].startswith('일정·수행 절차/'))   # '평문' → 요소 이름으로 보정


class AgentUnitTest(unittest.TestCase):
    def test_panel_agent_customises_and_repairs_assignments(self):
        gateway = ScriptedGateway({'ptssam_panel_composition': panel_answer({'J2': ['I1', 'I1', 'I7']})},
                                  {'ptssam_panel_action': [{'action': 'read_crosswalk'},
                                                           {'action': 'search_documents', 'query': '가용률', 'source_type': 'RFP'}]})
        judges, summary = agents.compose_panel(gateway, persona_doc=PERSONAS, items=ITEMS, crosswalk=CROSSWALK,
                                               summaries={}, search=fake_search, fallback=lambda: self.fail('no fallback'))
        self.assertEqual(summary['mode'], 'agent')
        self.assertEqual(summary['tool_calls'], 2)
        self.assertEqual(judges[1]['item_keys'], ['I1'])                     # duplicate + unknown key dropped
        self.assertEqual(sum(len(j['item_keys']) for j in judges), 2)          # I2 assigned to someone
        self.assertIn('R1', judges[1]['crosswalk_ids'])                        # the CONTRADICTED row reaches its item owner
        self.assertTrue(judges[1]['persona_prompt'].startswith('TEC 기본 페르소나'))   # base persona kept, custom appended

    def test_panel_agent_falls_back_to_current_composition(self):
        gateway = ScriptedGateway({'ptssam_panel_composition': {'judges': [], 'panel_notes': ''}})
        judges, summary = agents.compose_panel(gateway, persona_doc=PERSONAS, items=ITEMS, crosswalk=CROSSWALK,
                                               summaries={}, search=fake_search, fallback=lambda: ['legacy'])
        self.assertEqual(judges, ['legacy'])
        self.assertEqual(summary['mode'], 'fallback')

    def test_judge_agent_grounds_questions_by_evidence_number(self):
        judge = {'key': 'J2', 'name': '기술 위원', 'item_keys': ['I1'], 'crosswalk_ids': ['R1'], 'focus_topics': ['가용률'],
                 'persona_prompt': 'p'}
        gateway = ScriptedGateway({'ptssam_judge_question_set': question_set_answer},
                                  {'ptssam_judge_action': [{'action': 'search_documents', 'query': '이중화', 'source_type': 'PROPOSAL'}]})
        questions, summary = agents.run_judge_agent(gateway, judge=judge, items=ITEMS, crosswalk=CROSSWALK, summaries={},
                                                    search=fake_search, target_count=4)
        self.assertEqual(summary['mode'], 'agent')
        texts = [q['question_text'] for q in questions]
        self.assertEqual(texts, ['가용률 99.9%를 어떻게 보장합니까?', '품질 감사 주기는?'])   # ungrounded + duplicate dropped
        first, second = questions
        self.assertEqual(first['evidence_refs'][0], {k: CROSSWALK[0]['rfp_ref'][k] for k in agents.EVIDENCE_KEYS})
        self.assertEqual(first['gap']['status'], 'CONTRADICTED')
        self.assertEqual((first['asker'], first['expected_qa_index'], first['category']['key']), ('J2', 2, 'J2'))
        self.assertEqual(first['model_answer'], '이중화로 보장합니다.')
        self.assertIsNone(second['item_key'])                               # I9 is not an evaluation item
        self.assertEqual(second['criterion_key'], '품질·검증/품질 감사 주기는?')     # repaired '사업 요소/세부' form (E09)
        self.assertEqual(second['business_element'], 'E09')

    def test_judge_agent_without_tools_when_flag_off(self):
        judge = {'key': 'J1', 'name': 'n', 'item_keys': ['I1'], 'crosswalk_ids': [], 'focus_topics': []}
        gateway = ScriptedGateway({'ptssam_judge_question_set': question_set_answer})
        with patch.dict(os.environ, {'PTSSAM_AGENT_JUDGES': '0'}):
            questions, summary = agents.run_judge_agent(gateway, judge=judge, items=ITEMS, crosswalk=CROSSWALK,
                                                        summaries={}, search=fake_search)
        self.assertEqual(summary['mode'], 'no_tools')
        self.assertNotIn('ptssam_judge_action', gateway.calls)
        self.assertTrue(questions)

    def test_prioritize_llm_and_fallback(self):
        questions = [{'id': f'q{i}', 'asker': f'J{1 + i % 5}', 'question_text': f'질문 {i}', 'importance': 1 + i % 5,
                      'expected_qa_index': 1 + i % 5} for i in range(12)]
        answer = {'priorities': [{'question_id': 'q0', 'priority': 5, 'reason': ''},
                                 {'question_id': 'zzz', 'priority': 1, 'reason': ''}],
                  'expected_qa': [{'question_id': 'q3', 'reason': ''}, {'question_id': 'q3', 'reason': ''}],
                  'covered': [{'question_id': 'q4', 'covered_by': 'q9'}, {'question_id': 'q5', 'covered_by': 'zzz'}]}
        priorities, expected, summary = agents.prioritize(ScriptedGateway({'ptssam_question_priorities': answer}),
                                                          questions=questions, judges=[], crosswalk=[], items=[], target=10)
        self.assertEqual(summary['mode'], 'llm')
        self.assertEqual(summary['covered'], [{'question_id': 'q4', 'covered_by': 'q9'}])
        self.assertEqual(priorities['q0'], 5)
        self.assertEqual(set(priorities), {q['id'] for q in questions})
        self.assertEqual(expected[0], 'q3')
        self.assertEqual(len(expected), 10)
        failing = ScriptedGateway({'ptssam_question_priorities': RuntimeError('down')})
        priorities, expected, summary = agents.prioritize(failing, questions=questions, judges=[], crosswalk=[], items=[],
                                                          target=10)
        self.assertEqual(summary['mode'], 'fallback')
        per_judge = {}
        for qid in expected:
            per_judge[qid and questions[int(qid[1:])]['asker']] = per_judge.get(questions[int(qid[1:])]['asker'], 0) + 1
        self.assertTrue(all(count >= 2 for count in per_judge.values()))
        self.assertEqual(len(per_judge), 5)

    def test_expected_qa_target(self):
        self.assertEqual(agents.expected_qa_target(60, 100), 10)
        self.assertEqual(agents.expected_qa_target(60, 400), 15)
        self.assertEqual(agents.expected_qa_target(4, 400), 4)
        with patch.dict(os.environ, {'PTSSAM_EXPECTED_QA_TARGET': '20'}):
            self.assertEqual(agents.expected_qa_target(60, 100), 20)

    def test_question_update_hold_makes_followups_and_feedback(self):
        update = {'status': 'hold', 'satisfied_points': ['이중화'], 'missing_points': ['99.9% 근거'], 'rationale': '일부',
                  'confidence': 0.6,
                  'feedback': {'summary': '수치가 다릅니다.', 'numeric_issues': [{'claim': '99%', 'correct': '99.9%', 'locator': 'page:1'}],
                               'weak_logic': ['근거 없이 단정'], 'suggestions': ['수치 근거 제시']},
                  'followups': [{'question_text': '99.9%의 산정 근거는?', 'purpose_type': 'FACT_CHECK', 'purpose': '수치 확인',
                                 'model_answer': '이중화 구성으로 산정', 'evidence_ids': [1]},
                                {'question_text': '이미 물은 질문', 'purpose_type': 'REVISIT', 'purpose': '', 'model_answer': '',
                                 'evidence_ids': [1]},
                                {'question_text': '근거 없는 추가 질문', 'purpose_type': 'PRESSURE', 'purpose': '',
                                 'model_answer': '', 'evidence_ids': [99]}]}
        gateway = ScriptedGateway({'ptssam_question_update': update},
                                  {'ptssam_update_action': [{'action': 'check_asked_questions', 'query': '99.9%'}]})
        current = {'id': 'q1', 'criterion_key': '기술/가용률', 'model_answer': '이중화', 'crosswalk_id': 'R1'}
        judgment, drafts, summary = agents.run_question_update(
            gateway, current=current, question_text='가용률?', transcript='99%로 운영합니다', evidence=[meta(1)],
            search=fake_search, crosswalk=CROSSWALK, asked=lambda: ['이미 물은 질문'], followup_budget=3)
        self.assertEqual(summary['mode'], 'agent')
        self.assertEqual((judgment['status'], judgment['update_status']), ('unclassified', 'hold'))
        self.assertEqual(judgment['feedback']['numeric_issues'][0]['correct'], '99.9%')
        self.assertEqual([d['question_text'] for d in drafts], ['99.9%의 산정 근거는?'])
        self.assertEqual(drafts[0]['evidence_refs'], [{k: meta(1)[k] for k in agents.EVIDENCE_KEYS}])

    def test_question_update_complete_drops_followups_and_none_on_total_failure(self):
        update = {'status': 'complete', 'satisfied_points': ['다'], 'missing_points': [], 'rationale': '충족',
                  'confidence': 0.9, 'feedback': {'summary': '좋음', 'numeric_issues': [], 'weak_logic': [], 'suggestions': []},
                  'followups': [{'question_text': 'x?', 'purpose_type': 'REVISIT', 'purpose': '', 'model_answer': '',
                                 'evidence_ids': [1]}]}
        args = dict(current={'id': 'q', 'criterion_key': 'a/b'}, question_text='q', transcript='t', evidence=[meta(1)],
                    search=fake_search, crosswalk=[], asked=lambda: [], followup_budget=2)
        judgment, drafts, _ = agents.run_question_update(ScriptedGateway({'ptssam_question_update': update}), **args)
        self.assertEqual((judgment['status'], drafts), ('complete', []))
        broken = ScriptedGateway({'ptssam_question_update': RuntimeError('down')})
        self.assertIsNone(agents.run_question_update(broken, **args))

    def test_document_summary_evidence_keeps_images(self):
        from src.ai_eval.question_generation import EvidenceExcerpt
        excerpts = [EvidenceExcerpt('f', 'RFP', f'page:{i}', f'본문 {i}') for i in range(200)] + \
                   [EvidenceExcerpt('f', 'RFP', 'page:3:image:1', '[그림 요약] 구성도')]
        chosen = agents.summary_evidence(excerpts)
        self.assertLessEqual(len(chosen), agents.DOC_SUMMARY_EVIDENCE)
        self.assertEqual({item['file_id'] for item in chosen}, {'f'})
        self.assertEqual(chosen[-1]['locator'], 'page:3:image:1')
        self.assertEqual(chosen[0]['locator'], 'page:0')

    def test_image_summary_without_vision_support(self):
        image = media.ExtractedImage('page:1:image:1', 1, 'image/png', png())
        self.assertEqual(agents.summarize_images(T.FakeGateway(), [image], kind='RFP', nearby=lambda i: '')[0][3],
                         'NO_VISION')

        class Vision:
            def generate_json(self, **kwargs):
                assert kwargs['images'][0]['mime'] == 'image/png'
                return result({'kind': 'DIAGRAM', 'title': '구성도', 'summary': '이중화 구성', 'numbers': [{'label': '서버', 'value': '4대'}],
                               'text_in_image': 'WEB WAS', 'useful': True})
        (_, summary, _, status), = agents.summarize_images(Vision(), [image], kind='RFP', nearby=lambda i: '')
        self.assertEqual(status, 'OK')
        self.assertIn('수치: 서버 4대', agents.image_excerpt_text(summary))


# ---------------------------------------------------------------- analysis graph end to end (agent pipeline)

class AgentFakeGateway(P.FakeGateway):
    """test_proposals' contract fakes + the agent pipeline's schemas."""

    def generate_json(self, *, task, schema_name, schema, system_prompt, payload, **kwargs):
        if schema_name in ('ptssam_document_summary', 'ptssam_panel_composition', 'ptssam_judge_question_set',
                           'ptssam_question_priorities') or schema_name.endswith('_action'):
            self.calls.append(schema_name)
            validate_bedrock_strict_shape(bedrock_schema_subset(schema))
            data = getattr(self, '_' + schema_name.replace('ptssam_', ''), None)
            data = data(payload) if data else {'action': 'final', 'args': {'query': '', 'ref': '', 'source_type': ''},
                                               'note': ''}
            Draft202012Validator(schema).validate(data)
            return result(data, 'fake-terra')
        return super().generate_json(task=task, schema_name=schema_name, schema=schema, system_prompt=system_prompt,
                                     payload=payload, **kwargs)

    def _document_summary(self, payload):
        return {'title': f"{payload['document_kind']} 사업", 'overview': '개요', 'key_points': [], 'numbers': [],
                'evaluation_criteria': [], 'risks': []}

    def _panel_composition(self, payload):
        return panel_answer({'J2': ['I1'], 'J4': ['I2']})

    def _judge_action(self, payload):
        if not any(o for o in payload['observations']):
            return {'action': 'search_documents', 'args': {'query': '조립 계획', 'ref': '', 'source_type': 'PROPOSAL'},
                    'note': '근거 찾기'}
        return {'action': 'final', 'args': {'query': '', 'ref': '', 'source_type': ''}, 'note': ''}

    def _judge_question_set(self, payload):
        key = payload['judge']['key']
        return {'questions': [
            {'answer_basis': 'SUPPORTED', 'question_text': f'{key} 위원 질문 {n}: 조립 계획의 근거는 무엇입니까?', 'topic': f'{key} 조립 계획 근거 {n}', 'model_answer': '창원과 스프링필드에서 조립합니다.',
             'rationale': '수행 계획 검증', 'question_type': 'EVIDENCE_REQUEST', 'business_element': ('E05', 'E07', 'E09')[n - 1],
             'criterion_key': f'{key} 관점/세부 {n}',
             'item_key': 'I1', 'crosswalk_id': 'R1' if n == 1 else '', 'importance': n, 'attitude': 'NEUTRAL',
             'evidence_ids': [1]} for n in (1, 2, 3)]}

    def _question_priorities(self, payload):
        ids = [q['question_id'] for q in payload['questions']]
        return {'priorities': [{'question_id': qid, 'priority': 1 + n % 5, 'reason': ''} for n, qid in enumerate(ids)],
                'expected_qa': [{'question_id': qid, 'reason': ''} for qid in ids[:payload['expected_qa_target']]]}


class AgentAnalysisTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': str(root / 'lab.sqlite3'),
                                           'PTSSAM_VECTOR_BACKEND': 'sqlite',
                                           'PTSSAM_VECTOR_DB_PATH': str(root / 'vectors.sqlite3'),
                                           'PTSSAM_DATA_DIR': str(root / 'data'),
                                           'PTSSAM_QUESTION_PIPELINE': 'agents',
                                           # the 4-dim fake embeddings are all close; dedupe is tested separately
                                           'PTSSAM_QUESTION_DEDUPE_THRESHOLD': 'off'})
        self.env.start()
        self.gateway = AgentFakeGateway()
        self.patches = [patch.object(proposals, 'configured_gateway', lambda: self.gateway),
                        patch.object(proposals, 'configured_embedding_provider', P.FakeProvider),
                        patch.object(proposals, '_start_analysis', proposals.run_analysis)]
        for item in self.patches:
            item.start()
        proposals._recovered = True
        app = FastAPI()
        app.middleware('http')(lab_auth.auth_middleware)
        app.include_router(lab_auth.router)
        app.include_router(proposals.router)
        self.client = TestClient(app)
        self.client.post('/api/auth/register', json={'email': 'alice@example.com', 'password': P.PASSWORD})

    def tearDown(self):
        for item in self.patches:
            item.stop()
        self.client.close()
        self.env.stop()
        self.tmp.cleanup()

    def create(self):
        files = {'rfp': ('rfp.md', P.RFP.encode()), 'proposal': ('제안서.md', P.PROPOSAL.encode()),
                 'expected_qa': ('qa.md', P.QA.encode())}
        response = self.client.post('/api/proposals', data={'title': '에이전트 제안'}, files=files)
        self.assertEqual(response.status_code, 202, response.text)
        return response.json()['proposal']['id']

    def test_agent_pipeline_builds_the_question_set(self):
        pid = self.create()
        detail = self.client.get(f'/api/proposals/{pid}').json()
        self.assertEqual((detail['status'], detail['error']), ('READY', None))
        analysis = json.loads(lab_store.get_proposal(pid, None)['analysis_json'])
        self.assertEqual(analysis['pipeline'], 'agents')
        # call order: summaries + crosswalk (plain calls) -> composer -> 5 judge agents -> prioritise
        calls = self.gateway.calls
        self.assertEqual(calls.count('ptssam_document_summary'), 2)
        self.assertEqual(calls.count('ptssam_judge_question_set'), 5)
        self.assertLess(calls.index('ptssam_panel_composition'), calls.index('ptssam_judge_question_set'))
        self.assertLess(max(i for i, c in enumerate(calls) if c == 'ptssam_judge_question_set'),
                        calls.index('ptssam_question_priorities'))
        self.assertNotIn('ptssam_initial_question_batch_v2', calls)
        # 원문 · 요약 in the DB
        self.assertTrue(doc_store.list_units(pid, 'RFP'))
        self.assertEqual(set(doc_store.get_summaries(pid)), {'RFP', 'PROPOSAL'})
        # 조견표 + customised panel
        self.assertEqual([row['status'] for row in analysis['crosswalk']][:2], ['CONTRADICTED', 'ADDRESSED'])
        self.assertEqual(analysis['judges'][1]['name'], 'TEC 맞춤 위원')
        self.assertIn('R1', analysis['judges'][1]['crosswalk_ids'])
        # question set columns
        questions = analysis['questions']
        self.assertEqual(len(questions), 15)
        first = questions[0]
        for key in ('question_text', 'model_answer', 'rationale', 'evidence_refs', 'priority', 'category',
                    'question_type', 'expected_qa', 'asker', 'criterion_key'):
            self.assertIn(key, first)
        self.assertEqual(sorted(q['priority'] for q in questions), [q['priority'] for q in questions])
        self.assertEqual(analysis['expected_qa_source'], 'UPLOAD+COMPOSER')
        self.assertEqual(len(analysis['generated_expected_qa']), 10)
        self.assertEqual(sum(q['expected_qa'] for q in questions), 10)
        self.assertEqual(set(analysis['agents']), {'composer_panel', 'composer_prioritize',
                                                   *(f'judge_agent:J{i}' for i in range(1, 6))})
        self.assertTrue(all(run['mode'] == 'agent' for key, run in analysis['agents'].items() if key.startswith('judge')))
        gap = next(q for q in questions if q.get('crosswalk_id') == 'R1')
        self.assertEqual(gap['gap']['status'], 'CONTRADICTED')
        # question-set API view
        view = question_set.question_set(pid, analysis)
        self.assertEqual(view['count'], 15)
        self.assertEqual(view['questions'][0]['judgment_status'], '미판정')
        self.assertEqual(len(view['expected_qa']), 10)

    def test_question_set_documents_and_field_feedback_routes(self):
        pid = self.create()
        view = self.client.get(f'/api/proposals/{pid}/question-set').json()
        self.assertEqual(view['count'], 15)
        row = view['questions'][0]
        for key in ('question', 'model_answer', 'rationale', 'source_quotes', 'locations', 'priority', 'category',
                    'question_type', 'judgment_status', 'confidence', 'user_index'):
            self.assertIn(key, row)
        self.assertTrue(row['locations'][0].startswith(('rfp.md', '제안서.md', 'qa.md')))
        docs = self.client.get(f'/api/proposals/{pid}/documents').json()
        self.assertEqual(docs['pipeline'], 'agents')
        self.assertEqual(set(docs['summaries']), {'RFP', 'PROPOSAL'})
        self.assertTrue(docs['unit_counts']['RFP'] >= 1)
        self.assertTrue(docs['crosswalk'])
        with patch('src.ai_eval.embeddings.configured_embedding_provider', P.FakeProvider):
            body = self.client.post(f'/api/proposals/{pid}/field-feedback',
                                    json={'questions': [row['question']], 'source': '11/27 오픈베타'}).json()
        self.assertEqual(body['matched'], 1)
        self.assertEqual(self.client.post(f'/api/proposals/{pid}/field-feedback', json={'questions': []}).status_code, 422)
        self.assertEqual(self.client.get('/api/proposals/nope/question-set').status_code, 404)

    def test_parse_file_appends_image_summaries_and_caches_them(self):
        class Vision(AgentFakeGateway):
            def generate_json(self, **kwargs):
                if kwargs['schema_name'] == 'ptssam_image_summary':
                    self.calls.append('ptssam_image_summary')
                    return result({'kind': 'CHART', 'title': '가용률 추이', 'summary': '99.9% 목표', 'numbers': [],
                                   'text_in_image': '', 'useful': kwargs['payload']['locator'].endswith(':1')})
                return super().generate_json(**kwargs)
        self.gateway = Vision()
        images = [media.ExtractedImage('page:1:image:1', 1, 'image/png', png(seed=b'x')),
                  media.ExtractedImage('page:1:image:2', 1, 'image/png', png(seed=b'y'))]
        with patch.object(media, 'extract_images', lambda path, limit=None: images):
            pid = self.create()
        analysis = json.loads(lab_store.get_proposal(pid, None)['analysis_json'])
        self.assertEqual(analysis['image_excerpt_count'], 2)          # one useful image each in RFP and proposal
        stored = doc_store.list_images(pid)
        self.assertEqual(sorted(row['status'] for row in stored), ['OK', 'OK', 'SKIPPED', 'SKIPPED'])
        self.assertTrue(all(Path(row['stored_path']).exists() for row in stored))
        calls = self.gateway.calls.count('ptssam_image_summary')
        self.assertEqual(calls, 4)
        with patch.object(media, 'extract_images', lambda path, limit=None: images):
            self.client.post(f'/api/proposals/{pid}/reanalyze')
        self.assertEqual(self.gateway.calls.count('ptssam_image_summary'), calls)   # manifest cache: no new vision calls
        rfp_file = next(f for f in lab_store.list_project_files(pid) if f['kind'] == 'RFP')
        shown = self.client.get(f'/api/proposals/{pid}/evidence',
                                params={'file_id': rfp_file['id'], 'locator': 'page:1:image:1'}).json()
        self.assertIn('[그림 요약 · CHART] 가용률 추이', shown['text'])
        self.assertEqual(shown['label'], 'p.1 그림 1')

    def test_image_locator_label(self):
        self.assertEqual(proposals._locator_label('page:3:image:2', None), 'p.3 그림 2')
        self.assertEqual(proposals._locator_label('slide:4:image:1', None), '슬라이드 4 그림 1')
        self.assertEqual(proposals._locator_label('image:5', None), '그림 5')

    def test_field_feedback_raises_confidence(self):
        pid = self.create()
        analysis = json.loads(lab_store.get_proposal(pid, None)['analysis_json'])
        target = analysis['questions'][3]
        with patch('src.ai_eval.embeddings.configured_embedding_provider', P.FakeProvider):
            matches = question_set.record_field_feedback(pid, analysis, [target['question_text'], '전혀 다른 질문'])
        self.assertEqual(matches[0]['matched_question_id'], target['id'])
        row = next(r for r in question_set.question_set(pid, analysis)['questions'] if r['id'] == target['id'])
        self.assertEqual(row['field_hits'], 1)
        self.assertGreater(row['confidence'], 0.5)
        self.assertEqual(len(doc_store.list_field_questions(pid)), 2)

    def test_all_judges_failing_fails_the_analysis_and_one_failing_is_a_warning(self):
        original = AgentFakeGateway._judge_question_set

        def flaky(gateway, payload):
            if payload['judge']['key'] == 'J3':
                raise RuntimeError('judge down')
            return original(gateway, payload)
        with patch.object(AgentFakeGateway, '_judge_question_set', flaky):
            pid = self.create()
        analysis = json.loads(lab_store.get_proposal(pid, None)['analysis_json'])
        self.assertEqual(len(analysis['questions']), 12)
        self.assertTrue(any('J3' in warning for warning in analysis['warnings']))
        with patch.object(AgentFakeGateway, '_judge_question_set', lambda g, p: (_ for _ in ()).throw(RuntimeError('x'))):
            pid = self.create()
        self.assertEqual(lab_store.get_proposal(pid, None)['status'], 'FAILED')


# ---------------------------------------------------------------- in-round question-update agent

class UpdateGateway(T.FakeGateway):
    update_status = 'hold'

    def _ptssam_update_action(self, payload, schema):
        return {'action': 'final', 'args': {'query': '', 'ref': '', 'source_type': ''}, 'note': '충분'}

    def _ptssam_question_update(self, payload, schema):
        status = UpdateGateway.update_status
        return {'status': status, 'satisfied_points': ['일부'], 'missing_points': [] if status == 'complete' else ['수치'],
                'rationale': '판정', 'confidence': 0.7,
                'feedback': {'summary': '수치 근거가 약합니다.', 'numeric_issues': [], 'weak_logic': ['근거 없이 단정'],
                             'suggestions': ['수치 제시']},
                'followups': [] if status == 'complete' else [
                    {'question_text': f"추가 질문: {payload['question'][:20]} 수치 근거는?", 'purpose_type': 'EVIDENCE_REQUEST',
                     'purpose': '근거 요구', 'model_answer': '근거', 'evidence_ids': [1]}]}


def agent_analysis():
    analysis = T.make_analysis()
    analysis['pipeline'] = 'agents'
    analysis['crosswalk'] = []
    for question in analysis['questions']:
        question['model_answer'] = '모범답안'
        question['category'] = {'key': question['asker'], 'name': ''}
    # q2 and q3 share the asker/item of nothing by default; make q1's siblings explicit (same judge, same item)
    analysis['questions'][1]['asker'] = analysis['questions'][2]['asker'] = analysis['questions'][0]['asker']
    analysis['questions'][1]['expert_roles'] = analysis['questions'][2]['expert_roles'] = [analysis['questions'][0]['asker']]
    return analysis


class QuestionUpdateRoundTest(unittest.TestCase):
    setUp_base = T.RoundApiTest.setUp
    tearDown = T.RoundApiTest.tearDown
    fake_tts = T.RoundApiTest.fake_tts
    settle = T.RoundApiTest.settle
    make_project = T.RoundApiTest.make_project
    start = T.RoundApiTest.start
    answer = T.RoundApiTest.answer

    def setUp(self):
        self.setUp_base()
        UpdateGateway.update_status = 'hold'
        extra = patch.object(rounds, 'configured_gateway', UpdateGateway)
        extra.start()
        self.patches.append(extra)
        self.project_id = self.make_project(agent_analysis())

    def round_state(self, rid):
        return rounds.get_round(rid, self.owner)['state']

    def test_hold_judgment_adds_followups_moves_siblings_and_records_stats(self):
        started = self.start()
        rid, turn = started['round_id'], started['turn']
        first_qid = self.round_state(rid)['turns'][0]['question_id']
        self.answer(rid, turn['turn_id'])
        self.settle()
        state = self.round_state(rid)
        judged = state['turns'][0]
        self.assertEqual(judged['judgment']['status'], 'unclassified')
        self.assertEqual(judged['judgment']['update_status'], 'hold')
        self.assertEqual(judged['judgment']['feedback']['weak_logic'], ['근거 없이 단정'])
        self.assertEqual(judged['question_update']['mode'], 'agent')
        self.assertIn('ptssam_question_update', T.FakeGateway.calls)
        self.assertNotIn('ptssam_answer_judgment', T.FakeGateway.calls)
        followups = [q for q in state['questions'] if q.get('origin') == 'DYNAMIC']
        self.assertEqual(len(followups), 1)
        self.assertEqual(followups[0]['purpose_type'], 'EVIDENCE_REQUEST')
        self.assertEqual(followups[0]['parent_question_id'], first_qid)
        self.assertNotIn('ptssam_dynamic_question_batch', T.FakeGateway.calls)   # drafts came with the judgment
        self.assertTrue(state.get('priority_updates'))
        self.assertEqual(state['priority_updates'][0]['direction'], 'sooner')
        stats = doc_store.question_stats(self.project_id)[first_qid]
        self.assertEqual((stats['asked'], stats['hold'], stats['last_status']), (1, 1, 'unclassified'))

    def test_previous_failures_raise_user_index_in_the_next_round(self):
        analysis = agent_analysis()
        weakest = analysis['questions'][5]['id']             # priority 2 at the bottom of the pool
        for _ in range(3):
            doc_store.record_judgment(self.project_id, weakest, 'q', 'incomplete', 'old-round')
        started = self.start()
        state = self.round_state(started['round_id'])
        item = next(q for q in state['questions'] if q['id'] == weakest)
        self.assertGreater(item['user_index'], 0.7)
        self.assertEqual(item['judgment_status'], '미완료')
        self.assertLessEqual(item['priority'], 2)

    def test_next_round_moves_failed_questions_sooner_and_completed_ones_later(self):
        """다음 회차: 지난 회차 미완료는 앞으로, 완료는 아직 안 물은 질문 뒤로(빼지는 않음)."""
        analysis = agent_analysis()
        by_band = {}
        for q in analysis['questions']:
            by_band.setdefault(int(q.get('priority') or 3), []).append(q['id'])
        band = next(b for b, ids in sorted(by_band.items()) if len(ids) >= 3 and 2 <= b <= 4)
        failed, done, untouched = by_band[band][:3]
        doc_store.record_judgment(self.project_id, failed, 'q', 'incomplete', 'round-1')
        doc_store.record_judgment(self.project_id, done, 'q', 'complete', 'round-1')
        state = self.round_state(self.start()['round_id'])
        item = {q['id']: q for q in state['questions']}
        self.assertEqual(item[failed]['priority'], band - 1)
        self.assertEqual(item[untouched]['priority'], band)
        self.assertEqual(item[done]['priority'], band + 1)
        self.assertIn('미완료', item[failed]['priority_reason'])
        self.assertIn('완료', item[done]['priority_reason'])
        score = {qid: item[qid]['queue_score'] for qid in (failed, untouched, done)}
        self.assertLess(score[failed], score[untouched])
        self.assertLess(score[untouched], score[done])

    def test_complete_moves_siblings_later_and_legacy_rounds_do_not_use_the_agent(self):
        UpdateGateway.update_status = 'complete'
        started = self.start()
        rid = started['round_id']
        self.answer(rid, started['turn']['turn_id'])
        self.settle()
        state = self.round_state(rid)
        self.assertEqual(state['turns'][0]['judgment']['status'], 'complete')
        if state.get('priority_updates'):
            self.assertEqual(state['priority_updates'][0]['direction'], 'later')
        legacy = self.make_project(T.make_analysis('L'))
        T.FakeGateway.calls = []
        response = self.a.post(f'/api/proposals/{legacy}/rounds')
        body = response.json()
        self.answer(body['round_id'], body['turn']['turn_id'])
        self.settle()
        self.assertNotIn('ptssam_question_update', T.FakeGateway.calls)
        self.assertIn('ptssam_answer_judgment', T.FakeGateway.calls)


class DedupeTest(unittest.TestCase):
    def test_near_duplicates_keep_the_more_important(self):
        class Provider:
            def embed(self, texts):
                table = {'a': (1.0, 0.0), 'a2': (0.99, 0.05), 'b': (0.0, 1.0)}
                return [SimpleNamespace(vector=table[t]) for t in texts]
        questions = [{'question_text': 'a', 'importance': 3}, {'question_text': 'a2', 'importance': 1},
                     {'question_text': 'b', 'importance': 2}]
        kept = agents.dedupe_questions(questions, Provider(), threshold=0.95)
        self.assertEqual([q['question_text'] for q in kept], ['a2', 'b'])
        self.assertEqual(len(agents.dedupe_questions(questions, Provider(), threshold=None)), 3)


class AgentLoopLimitsTest(unittest.TestCase):
    def test_for_agent_reads_prefixed_env(self):
        with patch.dict(os.environ, {'PTSSAM_JUDGE_MAX_TOOL_CALLS': '7', 'PTSSAM_JUDGE_TIMEOUT_SEC': '99'}):
            limits = agent_loop.Limits.for_agent('JUDGE', max_tool_calls=5, timeout_sec=150)
        self.assertEqual((limits.max_tool_calls, limits.timeout_sec), (7, 99))
        self.assertEqual(agent_loop.Limits.for_agent('X', max_tool_calls=3, timeout_sec=10).max_tool_calls, 3)

    def test_flag_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('PTSSAM_AGENT_JUDGES', None)
            self.assertTrue(agents.agents_enabled('PTSSAM_AGENT_JUDGES'))
            os.environ['PTSSAM_AGENT_JUDGES'] = 'off'
            self.assertFalse(agents.agents_enabled('PTSSAM_AGENT_JUDGES'))
            os.environ.pop('PTSSAM_AGENT_JUDGES')


if __name__ == '__main__':
    unittest.main()
