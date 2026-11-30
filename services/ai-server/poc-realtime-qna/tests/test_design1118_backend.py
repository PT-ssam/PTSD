"""11.18 design backend: RFP 환산 점수(항목별 예상 득점 · 판정 · 협상적격 기준), 누적 보고서 · 발표 준비 현황
(연습 · 실전 모든 회차), 회차 보고서의 심사위원별 결과, 심사위원 세부 분야 · 위원 빼기(seated).
Temp DB, fake AI only (no network, no paid calls)."""
import uuid
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import (judge_panels, modes, rfp_score, round_aggregates, round_reports, rounds)
from src.ai_eval.lab_auth import auth_middleware, router as auth_router
from tests.test_design1116_backend import _Base, _question, _report, _row
from tests.test_rounds import FakeProvider, make_analysis


def _app() -> TestClient:
    app = FastAPI()
    app.middleware('http')(auth_middleware)
    for router in (auth_router, judge_panels.router, round_aggregates.router, round_reports.router, rounds.router):
        app.include_router(router)
    return TestClient(app)


class RfpScoreTest(_Base):
    def setUp(self):
        super().setUp()
        self.client.close()
        self.client = _app()
        self.client.post('/api/auth/login', json={'email': 'a@example.com', 'password': 'correct horse battery 42'})

    def test_math(self):
        full = [_row('I1', 'A', 30, None, [9, 9, 8, 10], 2), _row('I2', 'B', 20, None, [3, 6, 3, 5]),
                _row('I3', 'C', 20, None, [7, 9, 6, 8]), _row('I4', 'D', 15, None, [6, 6, 6, 7]),
                _row('I5', 'E', 15, None, [9, 9, 7, 8])]
        # 배점 합 100 · 모든 항목에 질문 → 예상 득점의 단순 합과 같다(시안 PDF 예시: 72.3)
        expected = [rfp_score.item_expected(row) for row in full]
        self.assertEqual(expected, [27.0, 8.5, 15.0, 9.4, 12.4])
        self.assertEqual(rfp_score.rfp_score(full), 72.3)
        self.assertEqual([rfp_score.item_ready(row) for row in full], [True, False, True, True, True])
        # 질문이 없던 항목은 분모에서 빠진다(정규화)
        partial = [_row('I1', 'A', 20, None, [6, 6, 7, 6], 2), _row('I2', 'B', 30, None, [5, 4, 6, 6]),
                   _row('I3', 'C', 50, None, [None] * 4, 0)]
        self.assertEqual(rfp_score.rfp_score(partial), 56.5)            # (12.5 + 15.75) / 50 × 100
        self.assertIsNone(rfp_score.item_expected(partial[2]))
        # '항목 외'(item_key 없음) · 배점 없는 항목은 계산에서 제외, 채점된 항목이 없으면 None
        self.assertIsNone(rfp_score.rfp_score([_row(None, '항목 외', None, None, [9, 9, 9, 9]),
                                               _row('I9', 'X', None, None, [9, 9, 9, 9])]))
        self.assertIsNone(rfp_score.rfp_score([]))
        self.assertEqual(rfp_score.item_mean(_row('I1', 'A', 10, None, [None, 8, 6, None])), 7)  # 값 있는 지표만
        self.assertEqual((rfp_score.num_text(85.0), rfp_score.num_text(72.3), rfp_score.num_text(12.70000001)),
                         ('85', '72.3', '12.7'))

    def test_report_dashboard_and_judge_results(self):
        pid = self.proposal(self.owner, '점수 제안')
        judges = make_analysis()['judges']
        rid = str(uuid.uuid4())
        state = {'kind': 'round', 'round_id': rid, 'project_id': pid, 'round_no': 1, 'status': 'REPORTED', 'mode': 'real',
                 'started_at': '2026-11-17T10:00:00+00:00', 'duration_sec': 1790, 'judges': judges,
                 'seated': ['J1', 'J2', 'J3'],
                 'persona_settings': {'J1': {'attitude': 'hostile', 'role': '발주기관 담당자', 'specialty': '사업비 산정'},
                                      'J2': {'attitude': 'friendly'}}, 'turns': []}
        rounds._insert_round(rid, pid, self.owner, state)
        q = [_question('a', 'J1', [6, 6, 6, 7]), _question('b', 'J2', [9, 9, 8, 10]), _question('c', 'J2', [9, 9, 7, 10])]
        q[0]['title'], q[1]['title'], q[2]['title'] = '투입 인력', '레이크하우스', '수집 지연'
        q[1]['no'], q[2]['no'] = 2, 3
        rounds.save_report(rid, _report(1, q, [8, 8, 7, 9], [_row('I1', '정보보호', 20, 'J2 위원', [9, 9, 8, 10], 2),
                                                              _row('I2', '데이터 아키텍처', 30, 'J3 위원', [6, 6, 6, 7])]))
        rep = self.client.get(f'/api/rounds/{rid}/report').json()
        self.assertEqual((rep['rfp_score'], rep['rfp_threshold'], rep['mode']), (73.5, 85, 'real'))  # (18 + 18.75)/50
        self.assertEqual([(r['expected'], r['ready']) for r in rep['item_table']], [(18.0, True), (18.8, True)])
        jr = {j['judge_key']: j for j in rep['judge_results']}
        self.assertEqual(list(jr), ['J1', 'J2', 'J3'])                      # 앉은 위원 순서(J4·J5는 뺀 위원)
        self.assertEqual(jr['J1'], {'judge_key': 'J1', 'name': 'J1 위원', 'attitude': 'hostile', 'role': '발주기관 담당자',
                                    'specialty': '사업비 산정', 'question_count': 1, 'avg': 6.3,
                                    'hardest': {'title': '투입 인력', 'no': 1}})
        self.assertEqual((jr['J2']['question_count'], jr['J2']['avg'], jr['J2']['hardest']['title'], jr['J2']['attitude']),
                         (2, 8.9, '수집 지연', 'friendly'))
        self.assertEqual((jr['J3']['question_count'], jr['J3']['avg'], jr['J3']['hardest'], jr['J3']['attitude']),
                         (0, None, None, None))
        dash = self.client.get(f'/api/proposals/{pid}/dashboard').json()
        self.assertEqual((dash['rounds'][0]['rfp_score'], dash['rfp_threshold'], dash['rounds'][0]['judge_count']),
                         (73.5, 85, 3))
        self.assertEqual(round_reports.proposal_latest_summary(pid, self.owner)['rfp_score'], 73.5)


class SummaryTest(_Base):
    """연습 2회(custom, practice 일부 위원) + 실전 1회 + 진행 중 1회."""

    def setUp(self):
        super().setUp()
        self.pid = self.proposal(self.owner, '집계 제안', '2026-11-30')
        self.judges = make_analysis()['judges']
        self.add(self.pid, 1, 'custom', _report(1, [_question('a', 'J1', [4, 5, 6, 5]), _question('b', 'J2', [8, 8, 8, 8])],
                                                [6, 6, 7, 6], [_row('I1', '정보보호', 20, 'J2 위원', [6, 6, 7, 6], 2),
                                                               _row('I2', '데이터 아키텍처', 30, 'J3 위원', [5, 4, 6, 6])]))
        self.add(self.pid, 2, 'real', _report(2, [_question('c', 'J1', [9, 9, 9, 9])], [9, 9, 9, 9],
                                              [_row('I1', '정보보호', 20, 'J2 위원', [9, 9, 9, 9])]))
        self.add(self.pid, 3, 'practice', _report(3, [_question('a', 'J1', [5, 5, 5, 4])], [7, 8, 7, 8],
                                                  [_row('I1', '정보보호', 20, 'J2 위원', [7, 8, 7, 8]),
                                                   _row('I2', '데이터 아키텍처', 30, 'J3 위원', [6, 5, 7, 7])]))
        self.add(self.pid, 4, 'custom', None, status='IN_PROGRESS')

    def add(self, pid, no, mode, report, status='REPORTED'):
        rid = str(uuid.uuid4())
        state = {'kind': 'round', 'round_id': rid, 'project_id': pid, 'round_no': no, 'status': status, 'mode': mode,
                 'started_at': f'2026-11-1{no}T09:00:00+00:00', 'duration_sec': 600 + no, 'judges': self.judges, 'turns': []}
        rounds._insert_round(rid, pid, self.owner, state)
        if report:
            rounds.save_report(rid, report)
        return rid

    def get(self, pid, **params):
        with patch.object(round_reports, 'configured_embedding_provider', FakeProvider):
            return self.client.get(f'/api/proposals/{pid}/summary', params=params).json()

    def test_all_rounds_with_real_basis(self):
        body = self.get(self.pid, today='2026-11-16')
        self.assertEqual((body['round_count'], body['proposal']['d_day'], body['threshold'], body['basis'], body['basis_label']),
                         (3, 14, 85, 'real', '실전'))
        self.assertEqual([(r['label'], r['kind'], r['no'], r['rfp_score']) for r in body['rounds']],
                         [('연1', 'practice', 1, 56.5), ('실1', 'real', 1, 90.0), ('연2', 'practice', 2, 67.5)])
        self.assertEqual(body['period'], {'start': '2026-11-11T09:00:00+00:00', 'end': '2026-11-13T09:00:00+00:00'})
        self.assertEqual(body['latest'], {'round_id': body['rounds'][1]['round_id'], 'kind': 'real', 'no': 1, 'rfp_score': 90.0,
                                          'first_rfp_score': None, 'delta': None, 'avg': 9.0, 'first_avg': None,
                                          'avg_delta': None})
        self.assertEqual(body['counts'], {'real': 1, 'practice': 2, 'real_best': 90.0, 'real_best_avg': 9.0,
                                          'practice_duration_sec': 1204})
        self.assertEqual([(i['name'], i['expected'], i['ready'], i['delta']) for i in body['items']], [('정보보호', 18.0, True, None)])
        self.assertEqual(body['weak'], {'count': 0, 'total': 1, 'points': 0})
        self.assertEqual(body['headline'], '최근 실전 평균 9점(10점 만점)입니다.')   # v5 시안: 10점 만점 평균
        self.assertEqual([(r['title'], r['count'], r['low_indicators']) for r in body['repeated']],
                         [('a', 2, ['accuracy', 'logic', 'persuasion', 'attitude'])])   # 연습 두 회차 모두 낮음
        self.assertEqual(body['todo'], [{'title': "'a' 답변 다시 정리", 'detail': '2번 막힘 · 정확성 · 논리성 · 설득력 · 대응태도 낮음'}])
        self.assertEqual(body['author']['name'], 'a')
        # 발표 7일 이내 + 실전 기록 있음 → 마지막 점검
        soon = self.get(self.pid, today='2026-11-25')
        self.assertEqual(soon['todo'][-1], {'title': '발표 전 실전 모드로 마지막 점검', 'detail': '발표까지 D-5'})
        # mode는 무시(예전 링크 호환), 남의 제안은 404
        self.assertEqual(self.get(self.pid, mode='practice', today='2026-11-16')['round_count'], 3)
        self.assertEqual(self.other.get(f'/api/proposals/{self.pid}/summary').status_code, 404)

    def test_practice_only_below_threshold(self):
        pid = self.proposal(self.owner, '연습만', '2026-12-30')
        self.add(pid, 1, 'custom', _report(1, [_question('x', 'J1', [7, 7, 7, 7])], [6, 6, 6, 6],
                                           [_row('I1', '정보보호', 20, None, [6, 6, 6, 6]), _row('I2', '데이터 아키텍처', 30, None, [4, 4, 4, 4])]))
        self.add(pid, 2, 'practice', _report(2, [_question('x', 'J1', [7, 7, 7, 7])], [6, 6, 6, 6],
                                             [_row('I1', '정보보호', 20, None, [8, 8, 8, 8]), _row('I2', '데이터 아키텍처', 30, None, [5, 5, 4, 6])]))
        body = self.get(pid, today='2026-11-16')
        self.assertEqual((body['basis'], body['latest']['rfp_score'], body['latest']['first_rfp_score'], body['latest']['delta']),
                         ('practice', 62.0, 48.0, 14.0))
        self.assertEqual(body['headline'], "최근 연습 평균 6점(10점 만점)입니다. 첫 연습보다 ±0점. "
                                           "배점이 가장 큰 보완 항목은 '데이터 아키텍처'(30점, 설득력 4)입니다. 아직 실전 모드 기록이 없습니다.")
        items = {i['name']: i for i in body['items']}
        self.assertEqual([i['name'] for i in body['items']], ['데이터 아키텍처', '정보보호'])     # 배점 순
        self.assertEqual((items['데이터 아키텍처']['expected'], items['데이터 아키텍처']['ready'], items['데이터 아키텍처']['delta'],
                          items['데이터 아키텍처']['lowest']), (15.0, False, 3.0, {'indicator': 'persuasion', 'label': '설득력', 'value': 4}))
        self.assertEqual(items['정보보호']['delta'], 4.0)
        self.assertEqual(body['weak'], {'count': 1, 'total': 2, 'points': 30})
        self.assertEqual(body['counts']['real_best'], None)
        self.assertEqual(body['repeated'], [])
        self.assertEqual(body['todo'], [{'title': '데이터 아키텍처 설득력 보완', 'detail': '배점 30점 · 근거 자료와 숫자 준비'},
                                        {'title': '실전 모드로 한 번 이상 진행', 'detail': None}])

    def test_empty(self):
        pid = self.proposal(self.owner, '빈 제안')
        body = self.get(pid)
        self.assertEqual((body['round_count'], body['rounds'], body['latest'], body['items'], body['headline'], body['todo'],
                          body['period']), (0, [], None, [], None, [], None))


class JudgeSetupTest(_Base):
    def test_specialty_validation_and_label(self):
        keys = ['J1', 'J2']
        self.assertEqual(modes.normalize_persona_settings({'J1': {'specialty': '네트워크 보안', 'attitude': 'hostile'}}, keys),
                         {'J1': {'specialty': '네트워크 보안', 'attitude': 'hostile'}})
        with self.assertRaises(ValueError):
            modes.normalize_persona_settings({'J1': {'specialty': '우주 항공'}}, keys)
        self.assertEqual(modes.persona_label({'specialty': '클라우드', 'role': '업계 전문가'}), '클라우드 · 업계 전문가')
        self.assertIn('인증 · 접근통제', modes.SPECIALTIES)
        self.assertIn('일반', modes.SPECIALTIES)

    def test_panel_sub_round_trip(self):
        pid = self.proposal(self.owner)
        panel = [{'key': 'J1', 'role': '대학 교수', 'stance': 'neutral', 'face': 'm1', 'sub': '원가 · 예산'},
                 {'key': 'J2', 'role': '', 'stance': 'hostile', 'face': 'f3'}]
        res = self.client.put(f'/api/proposals/{pid}/judge-panels/prep', json={'panel': panel})
        self.assertEqual(res.status_code, 200, res.text)
        self.assertEqual(res.json()['panel'], panel)
        bad = [{'key': 'J1', 'sub': '없는 분야'}]
        self.assertEqual(self.client.put(f'/api/proposals/{pid}/judge-panels/prep', json={'panel': bad}).status_code, 422)

    def test_seated_subset(self):
        analysis = make_analysis()
        state = modes.prepare_round(analysis, {'mode': 'real', 'judge_keys': ['J3', 'J2']})
        self.assertEqual(state, {'mode': 'real', 'seated': ['J2', 'J3']})
        pool = [{'asker': k} for k in ('J1', 'J2', 'J3', 'J4')]
        self.assertEqual(modes.filter_questions(pool, state), [{'asker': 'J2'}, {'asker': 'J3'}])
        # 모든 위원을 남기면 seated 없음(예전 실전 그대로)
        self.assertEqual(modes.prepare_round(analysis, {'mode': 'real', 'judge_keys': ['J1', 'J2', 'J3', 'J4', 'J5']}), {'mode': 'real'})
        custom = modes.prepare_round(analysis, {'mode': 'custom', 'judge_keys': ['J2'], 'personas': {'J2': {'attitude': 'hostile'}}})
        self.assertEqual((custom['seated'], custom['persona_settings']), (['J2'], {'J2': {'attitude': 'hostile'}}))
        with self.assertRaises(ValueError):
            modes.prepare_round(analysis, {'mode': 'real', 'judge_keys': ['J9']})
        self.assertEqual(round_aggregates.participants({'seated': ['J2'], 'judges': [{'key': 'J1'}, {'key': 'J2'}]}), ['J2'])
        self.assertEqual(modes.public_mode({'mode': 'real', 'seated': ['J2']})['seated'], ['J2'])
