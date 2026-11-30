"""점수 집계 규칙 테스트(06 D1·D27, 02 7.3). 실행: python3 -m unittest -v
aggregate.py의 TODO를 채워 전부 통과시키면 끝. 테스트는 고치지 않는다(규칙이 이상하면 박준형에게 질문)."""
import unittest

from src.ai_eval.score_aggregate import InsufficientJudges, aggregate, round_half_up, session_value


class FiveJudgesTest(unittest.TestCase):
    def test_drop_one_highest_one_lowest(self):
        r = aggregate({'J1': 6, 'J2': 5, 'J3': 7, 'J4': 6, 'J5': 8})
        self.assertEqual(sorted(r.excluded), ['J2', 'J5'])      # 최저 5(J2), 최고 8(J5)
        self.assertAlmostEqual(r.avg, (6 + 7 + 6) / 3)

    def test_ties_drop_exactly_one_each_by_judge_id(self):
        r = aggregate({'J1': 9, 'J2': 4, 'J3': 9, 'J4': 4, 'J5': 6})
        self.assertEqual(len(r.excluded), 2)                     # 동점이어도 1개씩만
        self.assertEqual(sorted(r.excluded), ['J2', 'J3'])      # (점수, judge_id) 정렬의 맨 앞·맨 뒤
        self.assertAlmostEqual(r.avg, (9 + 4 + 6) / 3)

    def test_all_same(self):
        r = aggregate({'J1': 7, 'J2': 7, 'J3': 7, 'J4': 7, 'J5': 7})
        self.assertEqual(len(r.excluded), 2)
        self.assertAlmostEqual(r.avg, 7.0)

    def test_six_judges_still_one_each(self):
        r = aggregate({'J1': 1, 'J2': 2, 'J3': 3, 'J4': 4, 'J5': 5, 'J6': 10})
        self.assertEqual(sorted(r.excluded), ['J1', 'J6'])
        self.assertAlmostEqual(r.avg, (2 + 3 + 4 + 5) / 4)

    def test_expert_not_protected_by_default(self):
        r = aggregate({'J1': 10, 'J2': 5, 'J3': 6, 'J4': 6, 'J5': 7}, expert_keys=['J1'])
        self.assertIn('J1', r.excluded)                          # D1: 기본은 보호 없음
        self.assertEqual(r.protected, [])


class ExpertGuardTest(unittest.TestCase):
    def test_guard_on_keeps_expert(self):
        r = aggregate({'J1': 10, 'J2': 5, 'J3': 6, 'J4': 6, 'J5': 7}, expert_keys=['J1'], expert_guard=True)
        self.assertEqual(r.protected, ['J1'])
        self.assertNotIn('J1', r.excluded)
        self.assertEqual(sorted(r.excluded), ['J2', 'J5'])      # 비전문가 4명 중 최저 J2·최고 J5
        self.assertAlmostEqual(r.avg, (10 + 6 + 6) / 3)

    def test_guard_on_without_expert_is_normal(self):
        r = aggregate({'J1': 6, 'J2': 5, 'J3': 7, 'J4': 6, 'J5': 8}, expert_guard=True)
        self.assertEqual(sorted(r.excluded), ['J2', 'J5'])

    def test_guard_on_one_non_expert_left_keeps_it(self):
        r = aggregate({'J1': 9, 'J2': 2, 'J3': 8, 'J4': 7, 'J5': 3}, expert_keys=['J1', 'J3', 'J4', 'J5'], expert_guard=True)
        self.assertEqual(r.excluded, [])                         # 비전문가 1명이면 제외할 쌍이 없음
        self.assertAlmostEqual(r.avg, (9 + 2 + 8 + 7 + 3) / 5)

    def test_unknown_expert_key_ignored(self):
        r = aggregate({'J1': 6, 'J2': 5, 'J3': 7, 'J4': 6, 'J5': 8}, expert_keys=['J9'], expert_guard=True)
        self.assertEqual(r.protected, [])


class FewJudgesTest(unittest.TestCase):
    def test_four_plain_mean(self):
        r = aggregate({'J1': 4, 'J2': 6, 'J3': 8, 'J4': 10})
        self.assertEqual(r.excluded, [])
        self.assertAlmostEqual(r.avg, 7.0)

    def test_three_plain_mean(self):
        self.assertAlmostEqual(aggregate({'J1': 3, 'J2': 4, 'J3': 8}).avg, 5.0)

    def test_less_than_three_fails(self):
        with self.assertRaises(InsufficientJudges):
            aggregate({'J1': 3, 'J2': 4})


class ValidationTest(unittest.TestCase):
    def test_out_of_range(self):
        for bad in (0, 11, -1):
            with self.assertRaises(ValueError):
                aggregate({'J1': bad, 'J2': 5, 'J3': 5})

    def test_not_integer(self):
        with self.assertRaises(ValueError):
            aggregate({'J1': 5.5, 'J2': 5, 'J3': 5})


class RoundingTest(unittest.TestCase):
    def test_round_half_up(self):
        self.assertEqual(round_half_up(6.5), 7)                  # 파이썬 round(6.5)=6 이 아님에 주의
        self.assertEqual(round_half_up(6.49), 6)
        self.assertEqual(round_half_up(7.5), 8)

    def test_session_value_is_mean_of_questions(self):
        self.assertAlmostEqual(session_value([6.333333, 7.0, 5.5]), (6.333333 + 7.0 + 5.5) / 3)
        with self.assertRaises(ValueError):
            session_value([])


if __name__ == '__main__':
    unittest.main()
