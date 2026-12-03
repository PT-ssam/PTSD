import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai_eval import be_chunk_search, be_registry, evaluation_jobs, lab_store, round_reports, rounds  # noqa: E402


def _make_analysis():
    return {
        'judges': [
            {'key': 'J1', 'name': '기술 위원', 'base_role': 'TECH', 'focus': '기술', 'item_keys': ['I1']},
            {'key': 'J2', 'name': '운영 위원', 'base_role': 'OPS', 'focus': '운영', 'item_keys': ['I2']},
            {'key': 'J3', 'name': '비용 위원', 'base_role': 'COST', 'focus': '비용', 'item_keys': ['I3']},
            {'key': 'J4', 'name': '보안 위원', 'base_role': 'SECURITY', 'focus': '보안', 'item_keys': ['I4']},
            {'key': 'J5', 'name': '사업 위원', 'base_role': 'DOMAIN', 'focus': '사업', 'item_keys': ['I5']},
        ],
        'evaluation_items': [
            {'key': 'I1', 'name': '기술 아키텍처', 'points': 30, 'judge_key': 'J1'},
            {'key': 'I2', 'name': '운영·일정 관리', 'points': 20, 'judge_key': 'J2'},
            {'key': 'I3', 'name': '비용·예산', 'points': 20, 'judge_key': 'J3'},
            {'key': 'I4', 'name': '보안·개인정보', 'points': 15, 'judge_key': 'J4'},
            {'key': 'I5', 'name': '사업 이해도', 'points': 15, 'judge_key': 'J5'},
        ],
        'questions': [
            {
                'id': 'q-init-1',
                'criterion_key': '기술/초기 질문',
                'question_text': '초기 분석 질문',
                'asker': 'J1',
                'expert_roles': ['J1'],
                'item_key': 'I1',
                'priority': 3,
                'evidence_refs': [{'file_id': 'poc-f1', 'source_type': 'PROPOSAL', 'locator': 'page:1', 'quote': '초기 근거'}],
            },
        ],
        'pipeline': 'legacy',
    }


class QuestionRfpEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, 'lab.sqlite3')
        self.env_patch = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.db_path})
        self.env_patch.start()
        self.project_id = 'poc-proj-286'
        lab_store.seed_project(self.project_id, title='RFP 근거 테스트', owner_id='owner-1', status='READY',
                               analysis=_make_analysis())
        be_registry.link_project('200', self.project_id, {'45': 'poc-f45', '46': 'poc-f46'})
        for pid, jkey in [('27', 'J1'), ('28', 'J2'), ('29', 'J3'), ('30', 'J4'), ('31', 'J5')]:
            be_registry.link_persona(pid, self.project_id, jkey, 'TECH')

    def tearDown(self):
        self.env_patch.stop()
        self.tmp.cleanup()

    def test_1_roundtrip_preserves_item_key_and_evidence_page_and_logical_page(self):
        # BE 저장 질문(초기 analysis by_ref에 없는 신규 questionRef):
        # q1: 유효 itemKey=I2 + PDF page=6, logicalPage=4, elementId=e00057
        # q2: 실제 항목 외 itemKey=None + logicalPage 없는 문서(page=2, logicalPage=None)
        be_questions = [
            {
                'questionId': '726',
                'personaId': '28',
                'judge_key': 'J2',
                'text': '운영 인계 시 장애 추적 시연 일정은 어떻게 되나요?',
                'priority': 5,
                'metadata': {
                    'questionRef': 'ref-be-726',
                    'itemKey': 'I2',
                    'criterionKey': '운영·일정/장애 추적 시연',
                    'meta': {
                        'itemKey': 'I2',
                        'evidenceRefs': [{
                            'fileId': '45',
                            'fileType': 'PROPOSAL',
                            'elementId': 'e00057',
                            'locator': 'page:6',
                            'page': 6,
                            'logicalPage': 4,
                            'bbox': [44.0, 297.7, 113.7, 311.7],
                            'section': '인수 산출물',
                            'quote': '운영자가 지연 카드의 요청 ID로 로그를 찾아 설명하는 시연을 인수 일정에 넣는다.',
                        }],
                    },
                },
            },
            {
                'questionId': '727',
                'personaId': '27',
                'judge_key': 'J1',
                'text': '평가 항목 외 일반 기술 질문입니다.',
                'priority': 4,
                'metadata': {
                    'questionRef': 'ref-be-727',
                    'itemKey': None,
                    'criterionKey': '일반/항목 외 질문',
                    'meta': {
                        'itemKey': None,
                        'evidenceRefs': [{
                            'fileId': '46',
                            'fileType': 'RFP',
                            'elementId': 'e00012',
                            'locator': 'e00012',
                            'page': 2,
                            'logicalPage': None,
                            'quote': '시범 운영 대상은 2개 팀이다.',
                        }],
                    },
                },
            },
        ]
        with patch('src.ai_eval.rounds.prefetch_audio'), \
             patch('src.ai_eval.rounds._prefetch_queue'), \
             patch('src.ai_eval.rounds._schedule_next_select'), \
             patch('src.ai_eval.rounds._run_jobs'):
            started = rounds.start_round(self.project_id, 'owner-1', {'mode': 'real', 'be_questions': be_questions})
            round_id = started['round_id']
            # 두 질문 모두 답변 기록
            t1 = started['turn']['turn_id']
            res1 = rounds.answer_turn(round_id, 'owner-1', turn_id=t1, transcript='인수 6주차에 시연합니다.', duration_sec=4.0)
            t2 = res1['turn']['turn_id']
            rounds.answer_turn(round_id, 'owner-1', turn_id=t2, transcript='2개 팀 시범 적용합니다.', duration_sec=4.0)

        ctx = round_reports.prepare_report(round_id, 'owner-1', settle=False)
        results = {}
        for thread in ctx['threads']:
            root = thread['root']
            # 코칭 LLM은 4키(file_id, source_type, locator, quote)만 반환한다고 가정
            ev4 = rounds.evidence4(ctx['evidence'][root['id']])[:1]
            results[root['id']] = {
                'scored': {
                    'scores': {ind: {'by_judge': {'J1': 8}, 'excluded': [], 'protected': [], 'avg': 8,
                                     'reason': 'ok', 'reasons': {'J1': 'ok'}} for ind in round_reports.INDICATORS},
                    'avg': {ind: 8 for ind in round_reports.INDICATORS},
                    'exact_avg': {ind: 8.0 for ind in round_reports.INDICATORS},
                },
                'coaching': {
                    'title': '질문 제목',
                    'feedback': '피드백',
                    'model_answer': '모범답안',
                    'evidence_refs': ev4,
                    'audit': {'status': 'PASSED', 'revisions': 0},
                },
                'claims': [],
            }
        raw_report = round_reports.compose_report(ctx, 'owner-1', results)
        v1 = evaluation_jobs.to_report_v1('s-286', 'REAL', ctx['state'], raw_report, self.project_id,
                                          file_ids={'45': 'poc-f45', '46': 'poc-f46'})

        by_qid = {q['questionId']: q for q in v1['questions']}
        q726 = by_qid['726']
        self.assertEqual(q726['itemKey'], 'I2')
        ev726 = q726['evidence'][0]
        self.assertEqual(ev726['fileId'], '45')
        self.assertEqual(ev726['fileType'], 'PROPOSAL')
        self.assertEqual(ev726['elementId'], 'e00057')
        self.assertEqual(ev726['page'], 6)
        self.assertEqual(ev726['logicalPage'], 4)
        self.assertEqual(ev726['bbox'], [44.0, 297.7, 113.7, 311.7])

        q727 = by_qid['727']
        self.assertIsNone(q727['itemKey'])
        ev727 = q727['evidence'][0]
        self.assertEqual(ev727['fileId'], '46')
        self.assertEqual(ev727['elementId'], 'e00012')
        self.assertEqual(ev727['page'], 2)
        self.assertIsNone(ev727['logicalPage'])

    def test_2_chunk_spanning_two_pages_resolves_exact_element_page(self):
        # 한 청크가 3페이지(e00010, logical_page=1)와 4페이지(e00011, logical_page=None) 요소를 모두 포함
        text1 = '첫째 문단은 세 번째 물리 페이지 내용입니다.'
        text2 = '둘째 문단은 네 번째 물리 페이지의 목표 응답시간 2초입니다.'
        full_text = f'{text1}\n{text2}'
        chunks = [{
            'chunkId': '9001',
            'chunkOrder': 0,
            'fileId': '45',
            'fileType': 'PROPOSAL',
            'sectionPath': ['2. 아키텍처'],
            'text': full_text,
            'sourceRefs': [
                {'elementId': 'e00010', 'textRange': {'start': 0, 'end': len(text1)},
                 'loc': {'page': 3, 'logical_page': 1, 'bbox': [10.0, 20.0, 100.0, 40.0]}},
                {'elementId': 'e00011', 'textRange': {'start': len(text1) + 1, 'end': len(full_text)},
                 'loc': {'page': 4, 'logical_page': None, 'bbox': [10.0, 50.0, 100.0, 70.0]}},
            ],
        }]
        runs = be_chunk_search.citation_runs(chunks)
        refs_p4 = be_chunk_search.find_cited_sources(runs, '목표 응답시간 2초입니다.', 'PROPOSAL')
        self.assertEqual(len(refs_p4), 1)
        self.assertEqual(refs_p4[0]['element_id'], 'e00011')
        self.assertEqual(refs_p4[0]['page'], 4)
        self.assertIsNone(refs_p4[0]['logical_page'])

        refs_p3 = be_chunk_search.find_cited_sources(runs, '세 번째 물리 페이지 내용입니다.', 'PROPOSAL')
        self.assertEqual(len(refs_p3), 1)
        self.assertEqual(refs_p3[0]['element_id'], 'e00010')
        self.assertEqual(refs_p3[0]['page'], 3)
        self.assertEqual(refs_p3[0]['logical_page'], 1)

    def test_3_duplicate_quote_across_multiple_rfps_disambiguated_by_page_context(self):
        # 복수 RFP(file 46, 47)에 동일 문구 존재
        chunks = [
            {
                'chunkId': '9101',
                'chunkOrder': 0,
                'fileId': '46',
                'fileType': 'RFP',
                'sectionPath': ['1장 개요'],
                'text': '보안 적합성 검증을 통과해야 한다.',
                'sourceRefs': [{'elementId': 'e00001', 'textRange': {'start': 0, 'end': 19},
                                'loc': {'page': 1, 'logical_page': 1}}],
            },
            {
                'chunkId': '9102',
                'chunkOrder': 0,
                'fileId': '47',
                'fileType': 'RFP',
                'sectionPath': ['5장 보안'],
                'text': '보안 적합성 검증을 통과해야 한다.',
                'sourceRefs': [{'elementId': 'e00055', 'textRange': {'start': 0, 'end': 19},
                                'loc': {'page': 5, 'logical_page': 5}}],
            },
        ]
        runs = be_chunk_search.citation_runs(chunks)
        # 문맥 없는 중복 문구 → 모호하므로 빈 목록
        self.assertEqual(be_chunk_search.find_cited_sources(runs, '보안 적합성 검증을 통과해야 한다.', 'RFP'), [])
        # 페이지 문맥 포함 시 정확한 파일·요소 특정
        resolved = be_chunk_search.find_cited_sources(runs, '[p.5] 보안 적합성 검증을 통과해야 한다.', 'RFP')
        self.assertEqual(len(resolved), 1)
        self.assertEqual((resolved[0]['file_id'], resolved[0]['element_id'], resolved[0]['page']), ('47', 'e00055', 5))

    def test_4_existing_question_ref_in_pool_prefers_be_verified_evidence_refs(self):
        # 기존 analysis['questions']에 이미 존재하는 questionRef(q-init-1, 예전 PoC 근거 paragraph:1 보유)라도
        # BE metadata.meta.evidenceRefs에 검증된 fileId·elementId·page가 있으면 BE 근거를 우선한다.
        from src.ai_eval import be_contract
        existing_ref = be_contract.question_ref({'id': 'q-init-1'})
        be_questions = [{
            'questionId': '701',
            'personaId': '27',
            'judge_key': 'J1',
            'text': '초기 분석 질문 (BE 검증 근거 포함)',
            'priority': 5,
            'metadata': {
                'questionRef': existing_ref,
                'itemKey': 'I1',
                'meta': {
                    'itemKey': 'I1',
                    'evidenceRefs': [{
                        'fileId': '45',
                        'fileType': 'PROPOSAL',
                        'elementId': 'e00057',
                        'locator': 'page:6',
                        'page': 6,
                        'logicalPage': 4,
                        'bbox': [44.0, 297.7, 113.7, 311.7],
                        'quote': 'BE 청크에서 재검증한 최신 근거 문구입니다.',
                    }],
                },
            },
        }]
        with patch('src.ai_eval.rounds.prefetch_audio'), \
             patch('src.ai_eval.rounds._prefetch_queue'), \
             patch('src.ai_eval.rounds._schedule_next_select'), \
             patch('src.ai_eval.rounds._run_jobs'):
            started = rounds.start_round(self.project_id, 'owner-1', {'mode': 'real', 'be_questions': be_questions})
            round_id = started['round_id']
            rounds.answer_turn(round_id, 'owner-1', turn_id=started['turn']['turn_id'],
                               transcript='답변입니다.', duration_sec=4.0)

        ctx = round_reports.prepare_report(round_id, 'owner-1', settle=False)
        thread = ctx['threads'][0]
        root = thread['root']
        ev4 = rounds.evidence4(ctx['evidence'][root['id']])[:1]
        results = {
            root['id']: {
                'scored': {
                    'scores': {ind: {'by_judge': {'J1': 8}, 'excluded': [], 'protected': [], 'avg': 8,
                                     'reason': 'ok', 'reasons': {'J1': 'ok'}} for ind in round_reports.INDICATORS},
                    'avg': {ind: 8 for ind in round_reports.INDICATORS},
                    'exact_avg': {ind: 8.0 for ind in round_reports.INDICATORS},
                },
                'coaching': {
                    'title': '초기 질문',
                    'feedback': '피드백',
                    'model_answer': '모범답안',
                    'evidence_refs': ev4,
                    'audit': {'status': 'PASSED', 'revisions': 0},
                },
                'claims': [],
            }
        }
        raw_report = round_reports.compose_report(ctx, 'owner-1', results)
        v1 = evaluation_jobs.to_report_v1('s-286-dup', 'REAL', ctx['state'], raw_report, self.project_id,
                                          file_ids={'45': 'poc-f45', '46': 'poc-f46'})
        ev = v1['questions'][0]['evidence'][0]
        self.assertEqual(ev['fileId'], '45')
        self.assertEqual(ev['elementId'], 'e00057')
        self.assertEqual(ev['page'], 6)
        self.assertEqual(ev['logicalPage'], 4)
        self.assertEqual(ev['quote'], 'BE 청크에서 재검증한 최신 근거 문구입니다.')


if __name__ == '__main__':
    unittest.main()
