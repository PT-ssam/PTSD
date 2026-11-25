"""v5 시안(11.23) backend: 질문 평가(좋아요/별로예요 + 이유 → 다음 회차 동작) · 북마크, 일정 항목(이름 · 색) · 완료 표시.
Temp DB, no network."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval import question_feedback, schedules
from src.ai_eval.lab_auth import auth_middleware, router as auth_router
from tests.test_design1116_backend import _Base


def _app() -> TestClient:
    app = FastAPI()
    app.middleware('http')(auth_middleware)
    for router in (auth_router, schedules.router, question_feedback.router):
        app.include_router(router)
    return TestClient(app)


class _V5Base(_Base):
    def setUp(self):
        super().setUp()
        for c in (self.client, self.other):
            c.close()
        self.client, self.other = _app(), _app()
        self.owner = self.register(self.client, 'c@example.com')
        self.other_owner = self.register(self.other, 'd@example.com')


class QuestionFeedbackTest(_V5Base):
    def test_rating_reason_and_next_round_actions(self):
        pid = self.proposal(self.owner)
        url = f'/api/proposals/{pid}/question-feedback'
        down = self.client.put(f'{url}/q-1', json={'rating': 'down', 'title': '권한 변경은 누가 승인합니까?', 'question_no': 3})
        self.assertEqual(down.status_code, 200, down.text)
        self.assertEqual((down.json()['rating'], down.json()['reason'], down.json()['act']), ('down', None, None))
        picked = self.client.put(f'{url}/q-1', json={'reason': '실전에 안 나올 것 같아요.'}).json()
        self.assertEqual((picked['act'], picked['say']), ('skip', '다음 회차부터 이 질문을 뺍니다.'))
        # an 'up' reason is not valid for a 'down' rating
        bad = self.client.put(f'{url}/q-1', json={'reason': '더 깊게 물어봐 주세요.'})
        self.assertEqual(bad.status_code, 422)
        self.client.put(f'{url}/q-2', json={'rating': 'up', 'reason': '다시 연습하고 싶어요.'})
        self.client.put(f'{url}/q-3', json={'rating': 'down', 'reason': '너무 쉬워요.'})
        listing = self.client.get(url).json()
        self.assertEqual(listing['counts'], {'skip': 1, 'include': 1, 'harder': 1})
        self.assertEqual(listing['summary'], '빼기 1개 · 포함 1개 · 바꿔 묻기 1개')
        self.assertEqual(question_feedback.next_round_actions(pid), {'skip': ['q-1'], 'include': ['q-2'], 'harder': ['q-3']})
        # switching side clears the reason; un-rating removes the row
        flipped = self.client.put(f'{url}/q-1', json={'rating': 'up'}).json()
        self.assertEqual((flipped['rating'], flipped['reason']), ('up', None))
        cleared = self.client.put(f'{url}/q-1', json={'rating': None}).json()
        self.assertEqual(cleared['rating'], None)
        self.assertNotIn('q-1', [r['key'] for r in self.client.get(url).json()['ratings']])

    def test_bookmarks_and_isolation(self):
        pid = self.proposal(self.owner)
        url = f'/api/proposals/{pid}/question-feedback'
        snap = {'text': '외부로 나가는 데이터는 어떤 절차로 검증합니까?', 'answer': '세 단계를 거칩니다.', 'feedback': '쪽수를 대면 좋습니다.'}
        on = self.client.put(f'{url}/q-9', json={'bookmarked': True, 'title': '반출 데이터 검증 절차', 'round_id': 'r1',
                                                 'question_no': 11, 'snapshot': snap}).json()
        self.assertTrue(on['bookmarked'] and on['bookmarked_at'])
        self.assertEqual(on['snapshot'], snap)
        marks = self.client.get(url).json()['bookmarks']
        self.assertEqual([(m['key'], m['title'], m['question_no']) for m in marks], [('q-9', '반출 데이터 검증 절차', 11)])
        # rating and bookmark live on the same row; removing the bookmark keeps the rating
        self.client.put(f'{url}/q-9', json={'rating': 'up', 'reason': '실전에 나올 법해요.'})
        self.client.put(f'{url}/q-9', json={'bookmarked': False})
        listing = self.client.get(url).json()
        self.assertEqual((listing['bookmarks'], [r['act'] for r in listing['ratings']]), ([], ['more']))
        # another user cannot read or write this proposal's feedback
        self.assertEqual(self.other.get(url).status_code, 404)
        self.assertEqual(self.other.put(f'{url}/q-9', json={'bookmarked': True}).status_code, 404)
        self.assertEqual(_app().get(url).status_code, 401)


class ScheduleCategoryTest(_V5Base):
    def test_categories_color_done_and_cascade(self):
        res = self.client.post('/api/schedules/categories', json={'name': '리허설', 'color': '#7C3AED'})
        self.assertEqual(res.status_code, 201, res.text)
        cat = res.json()
        self.assertEqual((cat['name'], cat['color']), ('리허설', '#7c3aed'))
        self.assertEqual(self.client.post('/api/schedules/categories', json={'name': '리허설'}).status_code, 422)  # 중복
        self.assertEqual(self.client.post('/api/schedules/categories', json={'name': '열한글자가넘는일정항목'}).status_code, 422)
        event = self.client.post('/api/schedules', json={'title': '보안 파트 리허설', 'start_date': '2026-11-24',
                                                         'start_time': '16:00', 'end_time': '17:30',
                                                         'category_id': cat['id']}).json()
        self.assertEqual((event['category_name'], event['color'], event['done']), ('리허설', '#7c3aed', False))
        done = self.client.patch(f"/api/schedules/{event['id']}", json={'done': True}).json()
        self.assertTrue(done['done'])
        renamed = self.client.patch(f"/api/schedules/categories/{cat['id']}", json={'name': '연습', 'color': '#10b981'}).json()
        self.assertEqual((renamed['name'], renamed['event_count']), ('연습', 1))
        listing = self.client.get('/api/schedules').json()
        self.assertEqual(listing['events'][0]['color'], '#10b981')
        self.assertEqual([c['name'] for c in listing['categories']], ['연습'])
        # other users can't see or use the category
        self.assertEqual(self.other.get('/api/schedules/categories').json()['categories'], [])
        self.assertEqual(self.other.post('/api/schedules', json={'title': 'x', 'start_date': '2026-11-24', 'all_day': True,
                                                                 'category_id': cat['id']}).status_code, 422)
        # deleting the category deletes its events
        gone = self.client.delete(f"/api/schedules/categories/{cat['id']}").json()
        self.assertEqual(gone, {'ok': True, 'removed_events': 1})
        self.assertEqual(self.client.get('/api/schedules').json()['events'], [])
        # an event without a category gets the default color
        plain = self.client.post('/api/schedules', json={'title': '착수 회의', 'start_date': '2026-12-06', 'all_day': True}).json()
        self.assertEqual((plain['category_id'], plain['color']), (None, schedules.DEFAULT_COLOR))
