import json
import os
import unittest
from types import SimpleNamespace

from src.ai_eval import alignment, lab_store
from src.ai_eval.local_vector_store import LocalVectorStore
from src.ai_eval.question_generation import EvidenceExcerpt, QuestionGenerator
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


RFP1 = EvidenceExcerpt('rfp', 'RFP', 'page:7', '기본 물량은 오렌지라인 152량, 레드라인 74량이며 각각 2량 1조이다.')
RFP2 = EvidenceExcerpt('rfp', 'RFP', 'page:9', '양산 차량의 최종 조립은 매사추세츠주에서 수행해야 한다.')
PROP1 = EvidenceExcerpt('prop', 'PROPOSAL', 'page:3', '당사는 오렌지라인 150량과 레드라인 74량을 공급한다.')
PROP2 = EvidenceExcerpt('prop', 'PROPOSAL', 'page:5', '양산차는 스프링필드 공장에서 최종 조립한다.')


class Scripted:
    def __init__(self, data):
        self.data, self.calls = data, []

    def generate_json(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(data=self.data, model_id='fake', retry_count=0, latency_ms=1)


def ref(excerpt, quote=None):
    return {**excerpt.as_dict(), 'quote': quote or excerpt.quote[:10]}


class RuleTest(unittest.TestCase):
    def test_rank_caps_and_prefers_checkable_requirements(self):
        reqs = [{'text': f'일반 서술 {i}', 'mandatory': False, 'item_key': None} for i in range(30)]
        reqs += [{'text': f'{i}량을 납품해야 한다', 'mandatory': True, 'item_key': 'I1'} for i in range(10)]
        ranked = alignment.rank_requirements(reqs)
        self.assertEqual(len(ranked), alignment.MAX_REQUIREMENTS)
        self.assertEqual(sum(1 for r in ranked if r['mandatory']), 10)
        self.assertEqual([r['id'] for r in ranked[:2]], ['R1', 'R2'])
        self.assertEqual(ranked[0]['text'], '일반 서술 0')   # numbered in original order
        self.assertEqual(ranked[-1]['text'], '9량을 납품해야 한다')

    def test_numeric_guard_is_conservative(self):
        addressed = lambda quote: {'status': 'ADDRESSED', 'reason': '충족', 'severity': 1,
                                   'proposal_refs': [{**PROP1.as_dict(), 'quote': quote}]}
        text = '오렌지라인 152량을 납품해야 한다.'
        downgraded = alignment.numeric_guard(text, addressed('오렌지라인 150량을 공급한다'))
        self.assertEqual((downgraded['status'], downgraded['guard'], downgraded['severity']),
                         ('PARTIAL', 'numeric_mismatch', 2))
        self.assertIn('RFP 152량 / 제안서 150량', downgraded['reason'])
        for quote in ('오렌지라인 152량을 공급한다', '레드라인 옵션 58량', '2013년 제안', '창원에서 조립'):
            self.assertEqual(alignment.numeric_guard(text, addressed(quote))['status'], 'ADDRESSED', quote)
        self.assertEqual(alignment.numeric_guard('2013년까지 제출해야 한다', addressed('2014년 제출'))['status'], 'ADDRESSED')
        partial = {**addressed('150량'), 'status': 'PARTIAL'}
        self.assertIs(alignment.numeric_guard(text, partial), partial)
        two_values = '오렌지라인 152량, 레드라인 74량을 납품해야 한다.'
        self.assertEqual(alignment.numeric_guard(two_values, addressed('150량'))['status'], 'ADDRESSED')

    def test_summary_and_asker(self):
        findings = [{'status': s} for s in ('ADDRESSED', 'ADDRESSED', 'MISSING', 'CONTRADICTED')]
        self.assertEqual(alignment.summarize(findings), {'addressed': 2, 'partial': 0, 'contradicted': 1,
                                                         'missing': 1, 'unverifiable': 0})
        judges = [{'key': 'J1', 'base_role': 'BIZ', 'focus': '사업 범위'}, {'key': 'J3', 'base_role': 'OPS', 'focus': '최종 조립 · 인력'},
                  {'key': 'J4', 'base_role': 'QSS', 'focus': '품질'}]
        self.assertEqual(alignment.choose_asker({'item_key': 'I2', 'text': 'x'}, judges, {'I2': 'J4'}), 'J4')
        self.assertEqual(alignment.choose_asker({'item_key': None, 'text': '양산 차량 최종 조립 장소'}, judges, {}), 'J3')


class GeneratorTest(unittest.TestCase):
    def test_requirement_extraction_keeps_grounded_rfp_refs(self):
        gateway = Scripted({'requirements': [
            {'text': '오렌지라인 152량을 납품해야 한다.', 'rfp_ref': ref(RFP1, '오렌지라인 152량'), 'item_key': 'I1', 'mandatory': True},
            {'text': '오렌지라인 152량을 납품해야 한다.', 'rfp_ref': ref(RFP1), 'item_key': 'I1', 'mandatory': True},
            {'text': '제안서 근거를 RFP로 위장', 'rfp_ref': ref(PROP1), 'item_key': None, 'mandatory': True},
            {'text': '없는 근거 요구사항', 'rfp_ref': ref(RFP2, '자료에 없는 말'), 'item_key': None, 'mandatory': False},
            {'text': '최종 조립은 매사추세츠주에서 한다.', 'rfp_ref': ref(RFP2), 'item_key': 'I9', 'mandatory': True}]})
        data = QuestionGenerator(gateway).extract_rfp_requirements(
            evidence=[RFP1, RFP2, PROP1], evaluation_items=[{'key': 'I1', 'name': '납품'}]).data
        self.assertEqual([(r['text'][:6], r['item_key'], r['rfp_ref']['quote']) for r in data['requirements']],
                         [('오렌지라인 ', 'I1', RFP1.quote), ('최종 조립은', None, RFP2.quote)])
        self.assertEqual(gateway.calls[0]['schema_name'], 'ptssam_rfp_requirement_extraction')

    def test_alignment_classification_mapping(self):
        gateway = Scripted({'judgments': [
            {'requirement_id': 'R1', 'status': 'CONTRADICTED', 'item_key': 'I1', 'proposal_refs': [ref(PROP1, '오렌지라인 150량')],
             'reason': '수량이 다르다', 'severity': 3},
            {'requirement_id': 'R2', 'status': 'ADDRESSED', 'item_key': 'I7', 'proposal_refs': [ref(PROP1)], 'reason': '다른 요구의 근거',
             'severity': 9},
            {'requirement_id': 'R3', 'status': 'MISSING', 'proposal_refs': [ref(PROP2)], 'reason': '언급 없음', 'severity': 2},
            {'requirement_id': 'R9', 'status': 'ADDRESSED', 'proposal_refs': [], 'reason': '모르는 id', 'severity': 1}]})
        batch = [{'id': 'R1', 'text': '152량', 'candidates': [PROP1]}, {'id': 'R2', 'text': '조립', 'candidates': [PROP2]},
                 {'id': 'R3', 'text': '보증', 'candidates': [PROP2]}, {'id': 'R4', 'text': '교육', 'candidates': [PROP2]}]
        judged = {j['id']: j for j in QuestionGenerator(gateway).judge_alignment(
            requirements=batch, evaluation_items=[{'key': 'I1', 'name': '납품'}]).data['judgments']}
        self.assertEqual((judged['R1']['status'], judged['R1']['proposal_refs']), ('CONTRADICTED', [PROP1.as_dict()]))
        self.assertEqual(judged['R2']['status'], 'UNVERIFIABLE')   # cited a passage not retrieved for R2
        self.assertEqual(judged['R2']['severity'], 3)
        self.assertEqual((judged['R3']['status'], judged['R3']['proposal_refs']), ('MISSING', []))
        self.assertEqual(judged['R4']['status'], 'UNVERIFIABLE')   # skipped by the model
        self.assertEqual(list(judged), ['R1', 'R2', 'R3', 'R4'])
        self.assertEqual(len(gateway.calls[0]['payload']['requirements'][0]['proposal_passages']), 1)
        self.assertEqual((judged['R1']['item_key'], judged['R2']['item_key'], judged['R3']['item_key']), ('I1', None, None))

    def test_gap_questions_validated_and_capped(self):
        finding = {'id': 'R1', 'status': 'CONTRADICTED', 'severity': 3, 'requirement': '152량', 'reason': '다름',
                   'rfp_ref': RFP1.as_dict(), 'proposal_refs': [PROP1.as_dict()]}
        q = lambda fid, text: {'finding_id': fid, 'question_text': text, 'criterion_key': '물량/오렌지라인',
                               'purpose': 'p', 'attitude': 'CHALLENGING'}
        gateway = Scripted({'questions': [q('R1', 'RFP는 152량인데 150량입니다. 어떻게 맞추시겠습니까?'),
                                          q('R1', '중복 finding 질문입니다'), q('R7', '없는 finding 질문입니다')]})
        data = QuestionGenerator(gateway).generate_gap_questions(findings=[finding]).data
        self.assertEqual([x['finding_id'] for x in data['questions']], ['R1'])


class AlignmentPipelineTest(tp.ProposalApiTest):
    def analysis(self, pid):
        return json.loads(lab_store.get_proposal(pid, None)['analysis_json'])

    def test_alignment_findings_gap_question_and_detail_api(self):
        pid = self.create().json()['proposal']['id']
        analysis = self.analysis(pid)
        self.assertEqual(analysis['alignment_status'], 'OK')
        self.assertEqual(analysis['alignment_summary'], {'addressed': 1, 'partial': 0, 'contradicted': 1,
                                                         'missing': 0, 'unverifiable': 0})
        r1 = analysis['alignment'][0]
        self.assertEqual((r1['id'], r1['status'], r1['item_key'], r1['severity']), ('R1', 'CONTRADICTED', 'I1', 3))
        self.assertEqual(set(r1), {'id', 'requirement', 'rfp_ref', 'item_key', 'mandatory', 'status', 'proposal_refs',
                                   'reason', 'severity', 'guard'})
        self.assertEqual(r1['rfp_ref']['section'], '평가')         # markdown heading of the RFP excerpt
        self.assertIn(r1['proposal_refs'][0]['quote'], tp.PROPOSAL)  # canonical excerpt text from the proposal

        [gap] = [q for q in analysis['questions'] if q.get('origin') == 'GAP']
        self.assertEqual((gap['expected_qa_index'], gap['priority'], gap['asker'], gap['expert_roles'], gap['item_key']),
                         (0, 1, 'J2', ['J2'], 'I1'))          # J2 owns I1 in the fake composition
        self.assertEqual(gap['criterion_key'], 'RFP 대조/R1')
        self.assertEqual(set(gap['gap']), {'id', 'status', 'requirement', 'rfp_ref', 'proposal_refs', 'reason', 'severity'})
        self.assertEqual(gap['gap']['status'], 'CONTRADICTED')
        self.assertEqual(gap['evidence_refs'][0], {k: r1['rfp_ref'][k] for k in ('file_id', 'source_type', 'locator', 'quote')})
        self.assertEqual(gap['evidence_refs'][1]['source_type'], 'PROPOSAL')
        self.assertEqual(sum(1 for q in analysis['questions'] if q['expected_qa_index'] == 1), 25)
        pool = LocalVectorStore(os.environ['PTSSAM_VECTOR_DB_PATH'], namespace=f'pq:{pid}', model_id='fake-embed', dimensions=4)
        origins = [m['metadata']['origin'] for m in pool.query(vector=(1, 1, 1, 1), filters={}, limit=100)]
        self.assertEqual(origins.count('GAP'), 1)

        detail = self.alice.get(f'/api/proposals/{pid}').json()
        self.assertEqual(detail['alignment_summary']['contradicted'], 1)
        self.assertEqual(detail['gap_question_count'], 1)
        finding = detail['alignment'][0]
        self.assertEqual(finding['rfp_ref']['file_name'], 'rfp.md')
        self.assertTrue(finding['rfp_ref']['label'].startswith('문단 '))
        self.assertEqual(finding['proposal_refs'][0]['file_name'], '제안서.md')
        evidence = self.alice.get(f'/api/proposals/{pid}/evidence', params={
            'file_id': finding['proposal_refs'][0]['file_id'], 'locator': finding['proposal_refs'][0]['locator']})
        self.assertEqual(evidence.status_code, 200)
        item = self.alice.get('/api/proposals').json()['proposals'][0]
        self.assertEqual(item['alignment_summary']['addressed'], 1)
        self.assertNotIn('alignment', item)

    def test_alignment_failure_is_not_fatal(self):
        self.gateway.fail_alignment = True
        pid = self.create().json()['proposal']['id']
        analysis = self.analysis(pid)
        self.assertEqual(lab_store.get_proposal(pid, None)['status'], 'READY')
        self.assertEqual((analysis['alignment_status'], analysis['alignment']), ('FAILED', []))
        self.assertEqual(len(analysis['questions']), 50)
        self.assertTrue(any('RFP 요구사항 대조' in w for w in analysis['warnings']))

    def test_old_analysis_has_no_alignment_until_reanalyzed(self):
        pid = self.create().json()['proposal']['id']
        old = {k: v for k, v in self.analysis(pid).items() if not k.startswith('alignment')}
        lab_store.update_proposal(pid, analysis_json=json.dumps(old, ensure_ascii=False))
        self.assertIsNone(self.alice.get(f'/api/proposals/{pid}').json()['alignment_summary'])
        self.assertEqual(self.alice.post(f'/api/proposals/{pid}/reanalyze').status_code, 202)
        self.assertEqual(self.alice.get(f'/api/proposals/{pid}').json()['alignment_summary']['contradicted'], 1)


if __name__ == '__main__':
    unittest.main()


class TopKAndCapTest(unittest.TestCase):
    def test_env_parsing_and_batch_size(self):
        from unittest.mock import patch
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('PTSSAM_ALIGN_TOP_K', None); os.environ.pop('PTSSAM_ALIGN_MIN_SCORE', None)
            self.assertEqual((alignment.top_k(), alignment.min_score()), (6, 0.30))
        for raw, expected in (('3', 3), ('20', 20), ('0', 6), ('abc', 6), ('99', 6)):
            with patch.dict(os.environ, {'PTSSAM_ALIGN_TOP_K': raw}):
                self.assertEqual(alignment.top_k(), expected, raw)
        with patch.dict(os.environ, {'PTSSAM_ALIGN_MIN_SCORE': '1.5'}):
            self.assertEqual(alignment.min_score(), 0.30)
        self.assertEqual([alignment.batch_size(k) for k in (1, 4, 6, 10, 20)], [5, 5, 3, 2, 1])

    def test_select_passages_top_k_with_floor(self):
        matches = [{'score': s, 'id': i} for i, s in enumerate([0.8, 0.25, 0.5, 0.2, 0.1, 0.05, 0.9])]
        self.assertEqual([m['id'] for m in alignment.select_passages(matches, 6, 0.3)], [0, 1, 2])   # first 2 always kept
        self.assertEqual([m['id'] for m in alignment.select_passages(matches, 2, 0.3)], [0, 1])
        self.assertEqual(len(alignment.select_passages(matches, 6, 0.0)), 6)
        self.assertEqual(alignment.select_passages([], 6, 0.3), [])

    def test_expected_qa_cap_drops_duplicates_then_later_items(self):
        from src.ai_eval import proposals
        qas = [('계획은?', 'a'), ('계획은 ?', 'dup'), ('일정은?', None), ('예산은?', None), ('인력은?', None)]
        self.assertEqual(proposals.limit_expected_qas(qas, 2), ([('계획은?', 'a'), ('일정은?', None)], 1, 2))
        self.assertEqual(proposals.limit_expected_qas(qas, 10)[1:], (1, 0))
        from unittest.mock import patch
        for raw, expected in (('', 120), ('3', 3), ('0', 120), ('x', 120)):
            with patch.dict(os.environ, {'PTSSAM_MAX_EXPECTED_QA': raw}):
                self.assertEqual(proposals.max_expected_qa(), expected, raw)


class TopKPipelineTest(tp.ProposalApiTest):
    LONG_PROPOSAL = '\n\n'.join(f'# 절 {i}\n\n제안 내용 문단 {i}: 차량 설계와 품질 관리 방안을 설명한다.' for i in range(12))

    def passages_seen(self):
        return [len(r['proposal_passages']) for call in self.gateway.payloads
                for r in call['requirements']]

    def run_with(self, env):
        from unittest.mock import patch
        self.gateway.payloads = []
        original = tp.FakeGateway.generate_json

        def spy(gateway, **kwargs):
            if kwargs['schema_name'] == 'ptssam_alignment_judgment_batch':
                gateway.payloads.append(kwargs['payload'])
            return original(gateway, **kwargs)

        with patch.dict(os.environ, env), patch.object(tp.FakeGateway, 'generate_json', spy):
            pid = self.create(proposal=('제안서.md', self.LONG_PROPOSAL.encode())).json()['proposal']['id']
        return pid

    def test_top_k_controls_passages_per_requirement(self):
        self.run_with({'PTSSAM_ALIGN_TOP_K': '1', 'PTSSAM_ALIGN_MIN_SCORE': '0'})
        self.assertEqual(set(self.passages_seen()), {1})
        self.run_with({'PTSSAM_ALIGN_TOP_K': '8', 'PTSSAM_ALIGN_MIN_SCORE': '0'})
        self.assertEqual(set(self.passages_seen()), {8})
        self.run_with({'PTSSAM_ALIGN_TOP_K': '8', 'PTSSAM_ALIGN_MIN_SCORE': '1.0'})
        self.assertEqual(set(self.passages_seen()), {2})    # floor drops all but the guaranteed top 2

    def test_expected_qa_cap_in_pipeline(self):
        from unittest.mock import patch
        qa = '\n\n'.join(f'Q{i}. 질문 {i}번은 무엇인가요?\nA: 답변 {i}' for i in range(1, 5)) + '\n\nQ5. 질문 1번은 무엇인가요?\nA: 중복'
        with patch.dict(os.environ, {'PTSSAM_MAX_EXPECTED_QA': '2'}):
            pid = self.create(qa=qa).json()['proposal']['id']
        analysis = json.loads(lab_store.get_proposal(pid, None)['analysis_json'])
        self.assertEqual(analysis['expected_qa_count'], 2)
        self.assertEqual({q['expected_qa_index'] for q in analysis['questions'] if q.get('origin') != 'GAP'}, {1, 2})
        self.assertTrue(any('중복 문항 1개' in w and '뒤쪽 문항 2개' in w for w in analysis['warnings']), analysis['warnings'])
