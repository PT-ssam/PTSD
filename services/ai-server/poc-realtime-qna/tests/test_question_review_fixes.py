"""11/24 질문 세트 검수(61문항) 피드백 반영: 발췌 부재 문장 제거, 이미 답한 질문 거르기, 포함 관계 중복 제거."""
import unittest
from types import SimpleNamespace

from src.ai_eval import agents
from src.ai_eval.proposals import drop_covered


def _q(qid, text, asker='J1', refs=None):
    return {'id': qid, 'question_text': text, 'asker': asker, 'model_answer': '제안서 발췌에는 명시되지 않았습니다.',
            'answer_basis': 'UNCONFIRMED', 'question_type': 'FEASIBILITY',
            'evidence_refs': refs or [{'file_id': 'r', 'source_type': 'RFP', 'locator': 'page:4', 'quote': 'RFP 조건'}],
            'evidence_sections': ['']}


class Gateway:
    def __init__(self, data=None, error=None):
        self.data, self.error, self.payloads = data, error, []

    def generate_json(self, *, task, schema_name, schema, system_prompt, payload, **kw):
        assert schema_name == 'ptssam_answered_check'
        self.payloads.append(payload)
        if self.error:
            raise self.error
        return SimpleNamespace(data=self.data)


def search(query, source, limit):
    assert source == 'PROPOSAL'
    return [{'file_id': 'p', 'source_type': 'PROPOSAL', 'locator': 'page:602', 'quote': f'{query} 에 대한 제안서 원문',
             'section': '3.1'}]


class CleanAnswerTest(unittest.TestCase):
    def test_removes_excerpt_absence_sentences_only(self):
        text, removed = agents.clean_model_answer(
            '저희는 152량을 기본 발주합니다. 다만 제안서 발췌에는 가격 배분이 명시되지 않았습니다. 세부 내역은 가격표로 제시하겠습니다.')
        self.assertTrue(removed)
        self.assertEqual(text, '저희는 152량을 기본 발주합니다. 세부 내역은 가격표로 제시하겠습니다.')
        self.assertEqual(agents.clean_model_answer('축약본에는 해당 조건이 확인되지 않습니다.'), ('', True))
        self.assertEqual(agents.clean_model_answer('저희는 RFP 요구를 준수합니다.'), ('저희는 RFP 요구를 준수합니다.', False))


class AnsweredCheckTest(unittest.TestCase):
    def test_drops_answered_and_bad_premise_rewrites_partial(self):
        qs = [_q('a', '기본 발주 수량은?'), _q('b', '옵션 발동 기한은?'), _q('c', '36개월 가격 고정 조건은?'),
              _q('d', '운송 지연 만회 계획은?')]
        data = {'results': [
            {'question_id': 'a', 'verdict': 'ANSWERED', 'premise_ok': True, 'reason': '602쪽', 'model_answer': '저희는 152량입니다.', 'hit_ids': [1]},
            {'question_id': 'b', 'verdict': 'PARTIAL', 'premise_ok': True, 'reason': '', 'model_answer': '저희는 옵션 58량을 제시했습니다.', 'hit_ids': [2]},
            {'question_id': 'c', 'verdict': 'OPEN', 'premise_ok': False, 'reason': '전제 미확인', 'model_answer': '', 'hit_ids': []},
            {'question_id': 'd', 'verdict': 'OPEN', 'premise_ok': True, 'reason': '', 'model_answer': '', 'hit_ids': []}]}
        gw = Gateway(data)
        kept, summary = agents.check_answered(gw, qs, search, judge_key='J1', min_keep=1)
        self.assertEqual([q['id'] for q in kept], ['b', 'd'])
        self.assertEqual(summary['dropped'], 2)
        self.assertEqual(summary['ANSWERED'], 1)
        b = kept[0]
        self.assertEqual(b['model_answer'], '저희는 옵션 58량을 제시했습니다.')
        self.assertEqual(b['answer_basis'], 'SUPPORTED')
        self.assertEqual(b['evidence_refs'][-1]['locator'], 'page:602')
        self.assertEqual(kept[1]['answer_basis'], 'UNCONFIRMED')
        self.assertEqual(len(gw.payloads), 1)                 # one call per judge

    def test_keeps_minimum_and_fails_soft(self):
        qs = [_q('a', 'x?'), _q('b', 'y?')]
        data = {'results': [{'question_id': q, 'verdict': 'ANSWERED', 'premise_ok': True, 'reason': '',
                             'model_answer': '', 'hit_ids': []} for q in ('a', 'b')]}
        kept, _ = agents.check_answered(Gateway(data), qs, search, min_keep=1)
        self.assertEqual(len(kept), 1)
        kept, summary = agents.check_answered(Gateway(error=RuntimeError('down')), qs, search)
        self.assertEqual((len(kept), summary['mode']), (2, 'fallback'))


class DropCoveredTest(unittest.TestCase):
    def test_drops_contained_questions_once_and_keeps_one_per_judge(self):
        qs = [_q('q07', '운송·보험 포함?', 'J1'), _q('q08', '보험 포함?', 'J1'), _q('q36', '일정?', 'J2'),
              _q('q61', '일정 동일?', 'J3')]
        covered = [{'question_id': 'q08', 'covered_by': 'q07'}, {'question_id': 'q07', 'covered_by': 'q08'},
                   {'question_id': 'q61', 'covered_by': 'q36'}]
        self.assertEqual(drop_covered(qs, covered), {'q08'})   # q61 is J3's only question


if __name__ == '__main__':
    unittest.main()
