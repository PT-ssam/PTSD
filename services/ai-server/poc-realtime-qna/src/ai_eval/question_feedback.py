"""v5 시안(11.23): 회차 결과의 질문별 평가(좋아요/별로예요 + 이유)와 북마크.

- 평가: 질문마다 up/down 하나와 이유 하나. 이유가 다음 회차 동작(act)을 정한다
  (skip=빼기, include=포함, more=관련 질문 더, deeper=더 깊게, easier/harder/reword=바꿔 묻기).
  다음 회차 출제에 반영하는 쪽은 `next_round_actions(project_id)`를 읽는다.
- 북마크: 질문 스냅숏(질문·답변·피드백·위원·항목)을 함께 저장해 대시보드에서 모아 본다. 회차를 지워도 남는다.
모든 조회는 로그인한 소유자 범위다(관리자 우회 없음).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import lab_store
from .lab_auth import current_user

router = APIRouter()

REASONS = {
    'up': [('실전에 나올 법해요.', 'more', '이 질문과 관련된 질문을 더 냅니다.'),
           ('다시 연습하고 싶어요.', 'include', '다음 회차에 이 질문을 포함합니다.'),
           ('더 깊게 물어봐 주세요.', 'deeper', '(꼬리)질문을 더 깊게 합니다.')],
    'down': [('실전에 안 나올 것 같아요.', 'skip', '다음 회차부터 이 질문을 뺍니다.'),
             ('이미 충분히 준비했어요.', 'skip', '다음 회차부터 이 질문을 뺍니다.'),
             ('너무 어려워요.', 'easier', '같은 주제의 쉬운 질문을 냅니다.'),
             ('너무 쉬워요.', 'harder', '같은 주제의 어려운 질문을 냅니다.'),
             ('질문이 이해하기 어려워요.', 'reword', '같은 내용을 다른 표현으로 묻습니다.')],
}
ACTS = ('skip', 'include', 'more', 'deeper', 'easier', 'harder', 'reword')
KEY_MAX, TITLE_MAX = 200, 300


def _db():
    db = lab_store._connect()
    db.execute('''CREATE TABLE IF NOT EXISTS lab_question_feedback (
        owner_id TEXT NOT NULL, project_id TEXT NOT NULL, question_key TEXT NOT NULL,
        rating TEXT NULL CHECK (rating IS NULL OR rating IN ('up','down')), reason TEXT NULL,
        bookmarked INTEGER NOT NULL DEFAULT 0, bookmarked_at TEXT NULL,
        title TEXT NULL, round_id TEXT NULL, question_no INTEGER NULL, snapshot_json TEXT NULL,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (owner_id, project_id, question_key))''')
    return db


def act_of(rating: str | None, reason: str | None) -> tuple[str, str] | None:
    for text, act, say in REASONS.get(rating or '', []):
        if text == reason:
            return act, say
    return None


def _public(row) -> dict:
    item = dict(row)
    found = act_of(item['rating'], item['reason'])
    return {'key': item['question_key'], 'rating': item['rating'], 'reason': item['reason'],
            'act': found[0] if found else None, 'say': found[1] if found else None,
            'bookmarked': bool(item['bookmarked']), 'bookmarked_at': item['bookmarked_at'], 'title': item['title'],
            'round_id': item['round_id'], 'question_no': item['question_no'],
            'snapshot': json.loads(item['snapshot_json']) if item['snapshot_json'] else None,
            'updated_at': item['updated_at']}


def summary_text(counts: dict) -> str:
    """시작 화면 '질문 평가 반영' 줄: 빼기 1개 · 포함 2개 · 관련 질문 더 1개 · 더 깊게 1개 · 바꿔 묻기 2개."""
    reword = sum(counts.get(k, 0) for k in ('easier', 'harder', 'reword'))
    parts = [('빼기', counts.get('skip', 0)), ('포함', counts.get('include', 0)), ('관련 질문 더', counts.get('more', 0)),
             ('더 깊게', counts.get('deeper', 0)), ('바꿔 묻기', reword)]
    return ' · '.join(f'{label} {n}개' for label, n in parts if n)


def list_feedback(owner: str, project_id: str) -> dict:
    with _db() as db:
        rows = db.execute('SELECT * FROM lab_question_feedback WHERE owner_id=? AND project_id=? '
                          'ORDER BY COALESCE(bookmarked_at, updated_at) DESC, question_key',
                          (owner, project_id)).fetchall()
    items = [_public(row) for row in rows]
    counts: dict[str, int] = {}
    for item in items:
        if item['act']:
            counts[item['act']] = counts.get(item['act'], 0) + 1
    return {'ratings': [i for i in items if i['rating']],
            'bookmarks': sorted([i for i in items if i['bookmarked']], key=lambda i: i['bookmarked_at'] or '', reverse=True),
            'counts': counts, 'summary': summary_text(counts), 'reasons': {k: [{'reason': r, 'act': a, 'say': s} for r, a, s in v]
                                                                          for k, v in REASONS.items()}}


def next_round_actions(project_id: str, owner: str | None = None) -> dict[str, list[str]]:
    """{act: [question_key,...]} for the next round's question selection (skip/include/more/deeper/...)."""
    sql = 'SELECT question_key, rating, reason FROM lab_question_feedback WHERE project_id=? AND rating IS NOT NULL'
    params: list = [project_id]
    if owner is not None:
        sql += ' AND owner_id=?'
        params.append(owner)
    with _db() as db:
        rows = db.execute(sql, params).fetchall()
    out: dict[str, list[str]] = {}
    for row in rows:
        found = act_of(row['rating'], row['reason'])
        if found:
            out.setdefault(found[0], []).append(row['question_key'])
    return out


def save_feedback(owner: str, project_id: str, key: str, changes: dict) -> dict:
    key = str(key or '').strip()
    if not key or len(key) > KEY_MAX:
        raise ValueError('질문을 찾을 수 없습니다.')
    if lab_store.get_proposal(project_id, owner) is None:
        raise KeyError(project_id)
    with _db() as db:
        row = db.execute('SELECT * FROM lab_question_feedback WHERE owner_id=? AND project_id=? AND question_key=?',
                         (owner, project_id, key)).fetchone()
        cur = dict(row) if row else {'rating': None, 'reason': None, 'bookmarked': 0, 'bookmarked_at': None,
                                     'title': None, 'round_id': None, 'question_no': None, 'snapshot_json': None}
        if 'rating' in changes:
            rating = changes['rating']
            if rating not in (None, 'up', 'down'):
                raise ValueError('평가는 좋아요 또는 별로예요만 고를 수 있습니다.')
            if rating != cur['rating']:
                cur['reason'] = None          # 다른 쪽으로 바꾸면 이유를 다시 고른다
            cur['rating'] = rating
        if 'reason' in changes:
            reason = changes['reason']
            if reason is not None and act_of(cur['rating'], reason) is None:
                raise ValueError('고를 수 없는 이유입니다.')
            cur['reason'] = reason
        if 'bookmarked' in changes:
            on = bool(changes['bookmarked'])
            if on and not cur['bookmarked']:
                cur['bookmarked_at'] = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
            cur['bookmarked'] = int(on)
            if not on:
                cur['bookmarked_at'] = None
        for field in ('title', 'round_id', 'question_no'):
            if changes.get(field) is not None:
                cur[field] = str(changes[field])[:TITLE_MAX] if field != 'question_no' else int(changes[field])
        if changes.get('snapshot') is not None:
            cur['snapshot_json'] = json.dumps(changes['snapshot'], ensure_ascii=False)[:20000]
        if cur['rating'] is None and not cur['bookmarked']:
            db.execute('DELETE FROM lab_question_feedback WHERE owner_id=? AND project_id=? AND question_key=?',
                       (owner, project_id, key))
            return {'key': key, 'rating': None, 'reason': None, 'act': None, 'say': None, 'bookmarked': False}
        db.execute('''INSERT INTO lab_question_feedback(owner_id,project_id,question_key,rating,reason,bookmarked,
                      bookmarked_at,title,round_id,question_no,snapshot_json,updated_at)
                      VALUES (?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
                      ON CONFLICT(owner_id,project_id,question_key) DO UPDATE SET rating=excluded.rating,
                      reason=excluded.reason, bookmarked=excluded.bookmarked, bookmarked_at=excluded.bookmarked_at,
                      title=excluded.title, round_id=excluded.round_id, question_no=excluded.question_no,
                      snapshot_json=excluded.snapshot_json, updated_at=CURRENT_TIMESTAMP''',
                   (owner, project_id, key, cur['rating'], cur['reason'], cur['bookmarked'], cur['bookmarked_at'],
                    cur['title'], cur['round_id'], cur['question_no'], cur['snapshot_json']))
        row = db.execute('SELECT * FROM lab_question_feedback WHERE owner_id=? AND project_id=? AND question_key=?',
                         (owner, project_id, key)).fetchone()
    return _public(row)


# ---------------------------------------------------------------- HTTP

class FeedbackBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    rating: str | None = Field(None, max_length=8)
    reason: str | None = Field(None, max_length=100)
    bookmarked: bool | None = None
    title: str | None = Field(None, max_length=2000)
    round_id: str | None = Field(None, max_length=64)
    question_no: int | None = None
    snapshot: dict | None = None


def _unauthorized():
    return JSONResponse({'error': '로그인이 필요합니다.'}, status_code=401)


_NOT_FOUND = {'error': '제안을 찾을 수 없습니다.'}


@router.get('/api/proposals/{project_id}/question-feedback')
def list_endpoint(project_id: str):
    owner = current_user.get()
    if owner is None:
        return _unauthorized()
    if lab_store.get_proposal(project_id, owner) is None:
        return JSONResponse(_NOT_FOUND, status_code=404)
    return list_feedback(owner, project_id)


@router.put('/api/proposals/{project_id}/question-feedback/{question_key}')
def save_endpoint(project_id: str, question_key: str, body: FeedbackBody):
    owner = current_user.get()
    if owner is None:
        return _unauthorized()
    try:
        return save_feedback(owner, project_id, question_key, body.model_dump(exclude_unset=True))
    except KeyError:
        return JSONResponse(_NOT_FOUND, status_code=404)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)
