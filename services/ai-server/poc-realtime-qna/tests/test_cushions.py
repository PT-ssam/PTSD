"""질문 쿠션어(cushions.py): 끼어들기 중복 없음 · 상황별 후보 · 어울림 규칙 · 반복 제외 · 미리 합성 문장 일치."""
from __future__ import annotations

import unittest

from src.ai_eval import cushions as C


def make_state(attitudes: dict, *, questions=(), turns=(), mode='real', round_id='r1'):
    return {'mode': mode, 'round_id': round_id, 'turns': list(turns), 'questions': list(questions),
            'persona_settings': {k: {'attitude': v} for k, v in attitudes.items()}}


def pool(event, attitude, **match):
    return {c.text for c in C.CUSHIONS if event in c.events and attitude in c.attitudes
            and all(getattr(c, k) == v or (isinstance(getattr(c, k), tuple) and v in getattr(c, k))
                    for k, v in match.items())}


def turn(kind, qid, judge, text, **extra):
    return {'kind': kind, 'question_id': qid, 'judge_key': judge, 'text': text, 'answer': None, 'judgment': None, **extra}


def answered(t, transcript='답변입니다.', status='incomplete'):
    return {**t, 'answer': {'transcript': transcript}, 'judgment': {'status': status}}


OPENERS = ('잠깐만요', '잠시만요', '잠깐요', '말씀 중에')


class InterruptionTest(unittest.TestCase):
    def test_one_opener_even_when_llm_text_has_its_own(self):
        llm = '잠깐만요, 방금 99.9%라고 하셨는데 어떻게 확인하셨나요?'
        body = '방금 99.9%라고 하셨는데 어떻게 확인하셨나요?'
        for attitude in ('friendly', 'neutral', 'hostile'):
            for misses in (0, 2):
                prior = [answered(turn('QUESTION', f'p{i}', 'J1', '질문?')) for i in range(misses)]
                state = make_state({'J1': attitude}, turns=prior)
                t = turn('INTERRUPTION', 'q1', 'J1', llm)
                C.decorate(state, t)
                with self.subTest(attitude=attitude, misses=misses):
                    self.assertEqual(t['text'], llm)                           # 판정 입력(원문)은 그대로
                    self.assertTrue(t['lead_in'])                              # 끼어들기는 생략하지 않는다
                    self.assertEqual(t['spoken_text'], f"{t['lead_in']} {body}")
                    self.assertLessEqual(t['spoken_text'].count('잠깐만요'), 1, t['spoken_text'])
                    self.assertFalse(any(body.startswith(o) for o in OPENERS))   # 본문에는 첫마디가 남지 않는다

    def test_hostile_heats_up_only_at_level_two(self):
        body = '그 일정이 가능합니까?'
        calm = turn('INTERRUPTION', 'q1', 'J3', body)
        C.decorate(make_state({'J3': 'hostile'}), calm)
        misses = [answered(turn('QUESTION', f'p{i}', 'J3', '질문?')) for i in range(2)]
        heated = turn('INTERRUPTION', 'q1', 'J3', body)
        C.decorate(make_state({'J3': 'hostile'}, turns=misses), heated)
        level2 = {c.text for c in C.CUSHIONS if 'INTERRUPTION' in c.events and c.levels == (2,)}
        self.assertNotIn(calm['lead_in'], level2)
        self.assertIn(heated['lead_in'], level2)

    def test_round_without_personas_still_gets_a_neutral_opener(self):
        t = turn('INTERRUPTION', 'q1', 'J1', '그 수치의 근거가 있습니까?')
        C.decorate({'mode': 'real', 'turns': []}, t)
        self.assertIn(t['lead_in'], pool('INTERRUPTION', 'neutral'))


class SituationTest(unittest.TestCase):
    def test_no_personas_no_cushion_for_questions(self):
        t = turn('QUESTION', 'q1', 'J1', '질문입니다?')
        C.decorate({'mode': 'real', 'turns': []}, t)
        self.assertEqual((t['lead_in'], t.get('spoken_text')), ('', None))

    def test_first_question_cushions_only_on_the_judges_first_question(self):
        firsts = {c.text for c in C.CUSHIONS if c.first is True}
        laters = {c.text for c in C.CUSHIONS if c.first is False}
        for i in range(30):
            state = make_state({'J1': 'friendly'}, round_id=f'r{i}')
            first = turn('QUESTION', 'q1', 'J1', '도입 일정은 어떻게 되나요?')
            C.decorate(state, first)
            state['turns'].append(first)
            later = turn('QUESTION', 'q2', 'J1', '운영 인력은 몇 명인가요?')
            C.decorate(state, later)
            self.assertNotIn(first['lead_in'], laters)
            self.assertNotIn(later['lead_in'], firsts)

    def test_followup_cushion_follows_the_previous_judgment(self):
        root = {'id': 'q1', 'asker': 'J2', 'question_text': '원 질문?'}
        follow = {'id': 'f1', 'asker': 'J2', 'question_text': '보안 인증은 언제 받나요?', 'parent_question_id': 'q1'}
        for after, prev in (('incomplete', answered(turn('QUESTION', 'q1', 'J2', '원 질문?'), status='incomplete')),
                            ('hold', answered(turn('QUESTION', 'q1', 'J2', '원 질문?'), status='hold')),
                            ('no_answer', answered(turn('QUESTION', 'q1', 'J2', '원 질문?'), transcript=''))):
            expected = pool('FOLLOWUP', 'neutral', after=after, adjacent=True) | {''}
            for i in range(20):
                state = make_state({'J2': 'neutral'}, questions=[root, follow], turns=[prev], round_id=f'r{i}')
                self.assertEqual(C.after_status(state, 'f1'), after)
                t = turn('FOLLOWUP', 'f1', 'J2', follow['question_text'])
                C.decorate(state, t)
                with self.subTest(after=after, i=i):
                    self.assertIn(t['lead_in'], expected)

    def test_question_type_filter(self):
        evidence_only = '근거가 충분해 보이지 않는데요,'
        for i in range(40):
            q = {'id': f'q{i}', 'asker': 'J3', 'question_text': '공급 지연 시 대응은요?', 'question_type': 'RISK'}
            t = turn('QUESTION', q['id'], 'J3', q['question_text'])
            C.decorate(make_state({'J3': 'hostile'}, questions=[q], round_id=f'r{i}'), t, q)
            self.assertNotEqual(t['lead_in'], evidence_only)


class ReturnTest(unittest.TestCase):
    """판정이 비동기라 꼬리질문은 대개 다른 질문 하나를 지난 뒤 나온다(질문 1 → 질문 2 → 질문 1의 꼬리질문)."""

    def setUp(self):
        self.q1 = {'id': 'q1', 'asker': 'J3', 'question_text': '원 질문?'}
        self.q2 = {'id': 'q2', 'asker': 'J1', 'question_text': '다른 위원 질문?'}
        self.f1 = {'id': 'f1', 'asker': 'J3', 'question_text': '그 일정의 근거는 무엇입니까?', 'parent_question_id': 'q1'}

    def run_followup(self, turns, attitude='hostile', round_id='r1'):
        state = make_state({'J3': attitude, 'J1': 'neutral'}, questions=[self.q1, self.q2, self.f1],
                           turns=turns, round_id=round_id)
        t = turn('FOLLOWUP', 'f1', 'J3', self.f1['question_text'])
        C.decorate(state, t, self.f1)
        return state, t

    def test_followup_after_another_question_uses_a_return_cushion_and_is_never_skipped(self):
        for attitude in ('friendly', 'neutral', 'hostile'):
            returns = pool('FOLLOWUP', attitude, adjacent=False)
            for i in range(30):
                turns = [answered(turn('QUESTION', 'q1', 'J3', '원 질문?'), status='incomplete'),
                         answered(turn('QUESTION', 'q2', 'J1', '다른 위원 질문?'), status='complete')]
                state, t = self.run_followup(turns, attitude, round_id=f'r{i}')
                with self.subTest(attitude=attitude, i=i):
                    self.assertFalse(C.situation(state, t).adjacent)
                    self.assertIn(t['lead_in'], returns)              # 판정 말("제가 여쭤본 건…")이 아니라 돌아가기 말

    def test_followup_right_after_its_answer_uses_the_judgment_cushion(self):
        turns = [answered(turn('QUESTION', 'q1', 'J3', '원 질문?'), status='incomplete')]
        for i in range(20):
            _, t = self.run_followup(turns, round_id=f'r{i}')
            self.assertIn(t['lead_in'], pool('FOLLOWUP', 'hostile', after='incomplete', adjacent=True) | {''})

    def test_return_cushions_spread_over_a_round(self):
        state = make_state({'J3': 'hostile'})
        leads = []
        for i in range(6):
            q = {'id': f'q{i}', 'asker': 'J3', 'question_text': f'{i}번 질문?'}
            other = {'id': f'o{i}', 'asker': 'J1', 'question_text': '다른 질문?'}
            f = {'id': f'f{i}', 'asker': 'J3', 'question_text': f'{i}번 꼬리질문?', 'parent_question_id': f'q{i}'}
            state['questions'] += [q, other, f]
            state['turns'] += [answered(turn('QUESTION', q['id'], 'J3', '?'), status='hold'),
                               answered(turn('QUESTION', other['id'], 'J1', '?'), status='complete')]
            t = turn('FOLLOWUP', f['id'], 'J3', f['question_text'])
            C.decorate(state, t, f)
            state['turns'].append(answered(t, status='hold'))
            leads.append(t['lead_in'])
        self.assertEqual(len(leads), len(set(leads)), leads)               # 6번 돌아와도 같은 말이 겹치지 않는다


class PoolTest(unittest.TestCase):
    def test_followup_pools_are_not_tiny(self):
        for attitude in ('friendly', 'neutral', 'hostile'):
            self.assertGreaterEqual(len(pool('FOLLOWUP', attitude, adjacent=False)), 5, attitude)
            for after in ('hold', 'incomplete'):
                self.assertGreaterEqual(len(pool('FOLLOWUP', attitude, after=after, adjacent=True)), 4, (attitude, after))

    def test_presentation_cushions_only_early_in_the_round(self):
        early = {c.text for c in C.CUSHIONS if c.early}
        self.assertIn('발표 잘 들었습니다.', early)
        for i in range(40):
            prior = [answered(turn('QUESTION', f'p{k}', 'J2', '?')) for k in range(C.EARLY_TURNS)]
            t = turn('QUESTION', 'q1', 'J1', '도입 일정은 어떻게 되나요?')
            C.decorate(make_state({'J1': 'friendly'}, turns=prior, round_id=f'r{i}'), t)
            self.assertNotIn(t['lead_in'], early)                      # 그 위원의 첫 질문이어도 회차 중반이면 쓰지 않음


class ReportTextTest(unittest.TestCase):
    def test_report_gets_the_original_question_without_cushion(self):
        from src.ai_eval import evaluation_jobs
        state = {'questions': [{'id': 'q1', 'asker': 'J1', 'question_text': '원 질문?'}],
                 'turns': [{'id': 't1', 'kind': 'QUESTION', 'question_id': 'q1', 'text': '원 질문?', 'seq': 1,
                            'spoken_text': '먼저 짚고 넘어갈 부분이 있습니다. 원 질문?', 'answer': {'transcript': '답', 'parts': [{'transcript': '답'}]}}]}
        rows = evaluation_jobs._thread_turns(state, 'q1')
        self.assertEqual(rows[0]['question'], '원 질문?')


class JointTest(unittest.TestCase):
    def test_connective_cushion_not_before_discourse_marker_or_second_nde(self):
        connective = C.Cushion('말씀은 알겠는데요,', ('FOLLOWUP',), ('hostile',))
        sentence = C.Cushion('추가로 확인하겠습니다.', ('FOLLOWUP',), ('hostile',))
        self.assertTrue(connective.connective)
        self.assertFalse(sentence.connective)
        self.assertFalse(C.Cushion('잠깐만요,', ('INTERRUPTION',), ('neutral',)).connective)
        self.assertFalse(C.fits(connective, '그렇다면 예산은 얼마입니까?'))
        self.assertFalse(C.fits(connective, '혹시 다른 방법도 있나요?'))
        self.assertFalse(C.fits(connective, '앞에서 3개월이라고 하셨는데, 근거가 있습니까?'))
        self.assertTrue(C.fits(connective, '예산 산정 근거는 무엇입니까?'))
        self.assertTrue(C.fits(sentence, '그렇다면 예산은 얼마입니까?'))

    def test_question_already_starting_with_the_cushion(self):
        self.assertFalse(C.fits(C.Cushion('다음 질문입니다.', ('QUESTION',), ('neutral',)), '다음 질문입니다. 예산은요?'))


class RepetitionTest(unittest.TestCase):
    def test_same_judge_never_repeats_back_to_back_and_spreads_over_the_pool(self):
        state = make_state({'J3': 'hostile', 'J1': 'friendly'})
        for i in range(12):
            judge = 'J3' if i % 3 else 'J1'
            t = turn('QUESTION', f'q{i}', judge, f'{i}번째 질문 내용은 무엇입니까?')
            C.decorate(state, t)
            state['turns'].append(t)
        leads = [t['lead_in'] for t in state['turns'] if t['judge_key'] == 'J3' and t['lead_in']]
        self.assertTrue(all(a != b for a, b in zip(leads, leads[1:])), leads)
        self.assertGreaterEqual(len(set(leads)), min(len(leads), 5), leads)

    def test_deterministic(self):
        def run():
            state = make_state({'J3': 'hostile'})
            out = []
            for i in range(5):
                t = turn('QUESTION', f'q{i}', 'J3', '질문입니다?')
                C.decorate(state, t)
                state['turns'].append(t)
                out.append(t['lead_in'])
            return out
        self.assertEqual(run(), run())


class PreviewTest(unittest.TestCase):
    def test_preview_matches_the_turns_actually_created(self):
        questions = [{'id': f'q{i}', 'asker': 'J3' if i % 2 else 'J1', 'question_text': f'{i}번 질문입니까?'}
                     for i in range(4)]
        state = make_state({'J1': 'friendly', 'J3': 'hostile'}, questions=questions)
        previewed = C.preview(state, questions)
        self.assertEqual(state['turns'], [])                    # preview 는 상태를 바꾸지 않는다
        spoken = []
        for q in questions:
            t = turn('QUESTION', q['id'], q['asker'], q['question_text'])
            C.decorate(state, t, q)
            state['turns'].append(t)
            spoken.append(t.get('spoken_text') or t['text'])
        self.assertEqual(previewed, spoken)

    def test_preview_without_state_is_plain_text(self):
        self.assertEqual(C.preview(None, [{'id': 'q', 'question_text': '질문?'}]), ['질문?'])


if __name__ == '__main__':
    unittest.main()
