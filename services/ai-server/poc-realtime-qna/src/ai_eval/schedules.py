"""Personal schedule (일정) events per user, stored next to proposals in the lab SQLite DB (11.16 시안 #/calendar).

An event has a title, a date range (start_date..end_date), either all-day or a start/end time, an optional link to
one of the owner's proposals and an optional memo. Proposal presentation dates are not copied here: list/upcoming
read them from lab_projects so both always agree. Every query is scoped to the signed-in owner (no admin bypass).
"""
from __future__ import annotations

import re
import uuid
from datetime import date

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import lab_store
from .lab_auth import current_user

router = APIRouter()

TITLE_MAX = 40          # design: input maxlength 40
MEMO_MAX = 500
_DATE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
_TIME = re.compile(r'^([01]\d|2[0-3]):[0-5]\d$')
_COLUMNS = ('id,owner_id,project_id,title,start_date,end_date,all_day,start_time,end_time,memo,category_id,done,'
            'created_at,updated_at')
_COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')
CATEGORY_MAX = 10      # v5 시안: 일정 항목 이름 maxlength 10
DEFAULT_COLOR = '#9ca3af'


def _db():
    db = lab_store._connect()
    db.execute('''CREATE TABLE IF NOT EXISTS lab_schedules (
        id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, project_id TEXT NULL,
        title TEXT NOT NULL, start_date TEXT NOT NULL, end_date TEXT NOT NULL,
        all_day INTEGER NOT NULL DEFAULT 0 CHECK (all_day IN (0,1)), start_time TEXT NULL, end_time TEXT NULL,
        memo TEXT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    db.execute('CREATE INDEX IF NOT EXISTS lab_schedules_owner ON lab_schedules(owner_id, start_date)')
    columns = {row['name'] for row in db.execute('PRAGMA table_info(lab_schedules)')}
    for name, ddl in (('category_id', 'TEXT NULL'), ('done', 'INTEGER NOT NULL DEFAULT 0')):
        if name not in columns:
            try:
                db.execute(f'ALTER TABLE lab_schedules ADD COLUMN {name} {ddl}')
            except Exception as exc:  # another connection added it first
                if 'duplicate column' not in str(exc).lower(): raise
    # v5 시안: 일정 항목(이름 · 색). 항목을 지우면 그 항목의 일정도 함께 지운다.
    db.execute('''CREATE TABLE IF NOT EXISTS lab_schedule_categories (
        id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, name TEXT NOT NULL, color TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
    return db


def _owner() -> str | None:
    return current_user.get()


def _valid_date(value, field: str) -> str:
    text = str(value or '').strip()
    if not _DATE.match(text):
        raise ValueError(f'{field} 날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).')
    try:
        date.fromisoformat(text)
    except ValueError:
        raise ValueError(f'{field} 날짜가 올바르지 않습니다.') from None
    return text


def _valid_time(value, field: str) -> str:
    text = str(value or '').strip()
    if not _TIME.match(text):
        raise ValueError(f'{field} 시간 형식이 올바르지 않습니다 (HH:MM).')
    return text


def validate(data: dict, owner: str) -> dict:
    """Normalized event fields; raises ValueError (→ 422) with a Korean message."""
    title = str(data.get('title') or '').strip()
    if not title or len(title) > TITLE_MAX:
        raise ValueError(f'일정 이름은 1~{TITLE_MAX}자여야 합니다.')
    start = _valid_date(data.get('start_date'), '시작')
    end = _valid_date(data.get('end_date') or start, '종료')
    if end < start:
        raise ValueError('종료일이 시작일보다 빠를 수 없습니다.')
    all_day = bool(data.get('all_day'))
    start_time = end_time = None
    if not all_day:
        start_time = _valid_time(data.get('start_time'), '시작')
        end_time = _valid_time(data['end_time'], '종료') if data.get('end_time') else None
        if end_time and start == end and end_time <= start_time:
            raise ValueError('종료 시간이 시작 시간보다 늦어야 합니다.')
    memo = str(data.get('memo') or '').strip() or None
    if memo and len(memo) > MEMO_MAX:
        raise ValueError(f'메모는 {MEMO_MAX}자 이하여야 합니다.')
    project_id = str(data.get('project_id') or '').strip() or None
    if project_id and lab_store.get_proposal(project_id, owner) is None:
        raise ValueError('연결할 제안을 찾을 수 없습니다.')
    category_id = str(data.get('category_id') or '').strip() or None
    if category_id and get_category(owner, category_id) is None:
        raise ValueError('일정 항목을 찾을 수 없습니다.')
    return {'title': title, 'start_date': start, 'end_date': end, 'all_day': int(all_day), 'start_time': start_time,
            'end_time': end_time, 'memo': memo, 'project_id': project_id, 'category_id': category_id,
            'done': int(bool(data.get('done')))}


def _public(row, titles: dict[str, str], cats: dict[str, dict] | None = None) -> dict:
    item = dict(row)
    item.pop('owner_id', None)
    item['all_day'] = bool(item['all_day'])
    item['done'] = bool(item.get('done'))
    cat = (cats or {}).get(item.get('category_id') or '')
    item['category_id'] = cat['id'] if cat else None
    item['category_name'] = cat['name'] if cat else None
    item['color'] = cat['color'] if cat else DEFAULT_COLOR
    # a link to a proposal that was deleted (or never owned) is shown as no link
    if item.get('project_id') not in titles:
        item['project_id'] = None
    item['project_title'] = titles.get(item['project_id']) if item['project_id'] else None
    return item


def _titles(owner: str) -> dict[str, str]:
    return {row['id']: row['title'] for row in lab_store.list_proposals(owner)}


def list_events(owner: str, start: str | None = None, end: str | None = None) -> list[dict]:
    """Events overlapping [start, end] (either bound optional), ordered by date then time."""
    sql = f'SELECT {_COLUMNS} FROM lab_schedules WHERE owner_id=?'
    params: list = [owner]
    if start:
        sql += ' AND end_date>=?'
        params.append(_valid_date(start, '조회 시작'))
    if end:
        sql += ' AND start_date<=?'
        params.append(_valid_date(end, '조회 종료'))
    sql += " ORDER BY start_date, all_day DESC, COALESCE(start_time,''), created_at, id"
    with _db() as db:
        rows = db.execute(sql, params).fetchall()
    titles, cats = _titles(owner), {c['id']: c for c in list_categories(owner)}
    return [_public(row, titles, cats) for row in rows]


def get_event(owner: str, event_id: str) -> dict | None:
    with _db() as db:
        row = db.execute(f'SELECT {_COLUMNS} FROM lab_schedules WHERE id=? AND owner_id=?', (event_id, owner)).fetchone()
    return _public(row, _titles(owner), {c['id']: c for c in list_categories(owner)}) if row else None


# ---------------------------------------------------------------- categories (v5 시안: 일정 항목 관리)

def _valid_category(data: dict) -> dict:
    name = str(data.get('name') or '').strip()
    if not name or len(name) > CATEGORY_MAX:
        raise ValueError(f'일정 항목 이름은 1~{CATEGORY_MAX}자여야 합니다.')
    color = str(data.get('color') or DEFAULT_COLOR).strip()
    if not _COLOR.match(color):
        raise ValueError('색은 #RRGGBB 형식이어야 합니다.')
    return {'name': name, 'color': color.lower()}


def list_categories(owner: str) -> list[dict]:
    with _db() as db:
        rows = db.execute('SELECT c.id,c.name,c.color,c.created_at,(SELECT COUNT(*) FROM lab_schedules s '
                          'WHERE s.owner_id=c.owner_id AND s.category_id=c.id) AS event_count '
                          'FROM lab_schedule_categories c WHERE c.owner_id=? ORDER BY c.created_at, c.id',
                          (owner,)).fetchall()
    return [dict(row) for row in rows]


def get_category(owner: str, category_id: str) -> dict | None:
    return next((c for c in list_categories(owner) if c['id'] == category_id), None)


def create_category(owner: str, data: dict) -> dict:
    fields = _valid_category(data)
    if any(c['name'] == fields['name'] for c in list_categories(owner)):
        raise ValueError(f"'{fields['name']}'은(는) 이미 있습니다.")
    category_id = str(uuid.uuid4())
    with _db() as db:
        db.execute('INSERT INTO lab_schedule_categories(id,owner_id,name,color) VALUES (?,?,?,?)',
                   (category_id, owner, fields['name'], fields['color']))
    return get_category(owner, category_id)


def update_category(owner: str, category_id: str, changes: dict) -> dict:
    current = get_category(owner, category_id)
    if current is None:
        raise KeyError(category_id)
    fields = _valid_category({**current, **{k: v for k, v in changes.items() if v is not None}})
    if any(c['name'] == fields['name'] and c['id'] != category_id for c in list_categories(owner)):
        raise ValueError(f"'{fields['name']}'은(는) 이미 있습니다.")
    with _db() as db:
        db.execute('UPDATE lab_schedule_categories SET name=?, color=? WHERE id=? AND owner_id=?',
                   (fields['name'], fields['color'], category_id, owner))
    return get_category(owner, category_id)


def delete_category(owner: str, category_id: str) -> int:
    """Deletes the category and its events; returns how many events were removed."""
    with _db() as db:
        if not db.execute('SELECT 1 FROM lab_schedule_categories WHERE id=? AND owner_id=?', (category_id, owner)).fetchone():
            raise KeyError(category_id)
        removed = db.execute('DELETE FROM lab_schedules WHERE owner_id=? AND category_id=?', (owner, category_id)).rowcount
        db.execute('DELETE FROM lab_schedule_categories WHERE id=? AND owner_id=?', (category_id, owner))
    return removed


def create_event(owner: str, data: dict) -> dict:
    fields = validate(data, owner)
    event_id = str(uuid.uuid4())
    with _db() as db:
        db.execute('INSERT INTO lab_schedules(id,owner_id,project_id,title,start_date,end_date,all_day,start_time,'
                   'end_time,memo,category_id,done) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                   (event_id, owner, fields['project_id'], fields['title'], fields['start_date'], fields['end_date'],
                    fields['all_day'], fields['start_time'], fields['end_time'], fields['memo'], fields['category_id'],
                    fields['done']))
    return get_event(owner, event_id)


def update_event(owner: str, event_id: str, changes: dict) -> dict:
    """Partial update: the given fields are merged into the stored event, then the whole event is re-validated."""
    current = get_event(owner, event_id)
    if current is None:
        raise KeyError(event_id)
    merged = {**current, **changes}   # switching an all-day event to timed needs start_time (validate reports it)
    fields = validate(merged, owner)
    with _db() as db:
        db.execute('UPDATE lab_schedules SET project_id=?,title=?,start_date=?,end_date=?,all_day=?,start_time=?,'
                   'end_time=?,memo=?,category_id=?,done=?,updated_at=CURRENT_TIMESTAMP WHERE id=? AND owner_id=?',
                   (fields['project_id'], fields['title'], fields['start_date'], fields['end_date'], fields['all_day'],
                    fields['start_time'], fields['end_time'], fields['memo'], fields['category_id'], fields['done'],
                    event_id, owner))
    return get_event(owner, event_id)


def delete_event(owner: str, event_id: str) -> None:
    with _db() as db:
        if not db.execute('DELETE FROM lab_schedules WHERE id=? AND owner_id=?', (event_id, owner)).rowcount:
            raise KeyError(event_id)


def presentations(owner: str, start: str | None = None, end: str | None = None) -> list[dict]:
    """The owner's proposal presentation dates (the other kind of calendar entry), optionally within [start, end]."""
    result = []
    for row in lab_store.list_proposals(owner):
        day = str(row.get('presentation_date') or '')[:10]
        if not _DATE.match(day) or (start and day < start) or (end and day > end):
            continue
        result.append({'project_id': row['id'], 'title': row['title'], 'date': day})
    return sorted(result, key=lambda item: (item['date'], item['title']))


def upcoming(owner: str, today: str, limit: int = 5) -> list[dict]:
    """Home '다가오는 일정': presentations and events that are not over yet, soonest first.
    An event already running counts from today (like the design's clamp to the visible range)."""
    items = [{'kind': 'presentation', 'date': item['date'], 'title': f"{item['title']} 발표",
              'project_id': item['project_id'], 'project_title': item['title']}
             for item in presentations(owner, start=today)]
    for event in list_events(owner, start=today):
        items.append({'kind': 'event', 'date': max(event['start_date'], today), 'title': event['title'],
                      'id': event['id'], 'project_id': event['project_id'], 'project_title': event['project_title'],
                      'start_date': event['start_date'], 'end_date': event['end_date'], 'all_day': event['all_day'],
                      'start_time': event['start_time'], 'end_time': event['end_time'],
                      'category_id': event['category_id'], 'category_name': event['category_name'],
                      'color': event['color'], 'done': event['done']})
    items.sort(key=lambda item: (item['date'], item['kind'] != 'presentation', item.get('start_time') or '', item['title']))
    return items[:max(1, min(int(limit), 50))]


# ---------------------------------------------------------------- HTTP

class EventBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str = Field(max_length=200)
    start_date: str = Field(max_length=10)
    end_date: str | None = Field(None, max_length=10)
    all_day: bool = False
    start_time: str | None = Field(None, max_length=5)
    end_time: str | None = Field(None, max_length=5)
    project_id: str | None = Field(None, max_length=64)
    memo: str | None = Field(None, max_length=2000)
    category_id: str | None = Field(None, max_length=64)
    done: bool = False


class EventPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    title: str | None = Field(None, max_length=200)
    start_date: str | None = Field(None, max_length=10)
    end_date: str | None = Field(None, max_length=10)
    all_day: bool | None = None
    start_time: str | None = Field(None, max_length=5)
    end_time: str | None = Field(None, max_length=5)
    project_id: str | None = Field(None, max_length=64)
    memo: str | None = Field(None, max_length=2000)
    category_id: str | None = Field(None, max_length=64)
    done: bool | None = None


class CategoryBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(max_length=100)
    color: str | None = Field(None, max_length=7)


class CategoryPatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str | None = Field(None, max_length=100)
    color: str | None = Field(None, max_length=7)


def _unauthorized():
    return JSONResponse({'error': '로그인이 필요합니다.'}, status_code=401)


def _bad(exc: Exception):
    return JSONResponse({'error': str(exc)}, status_code=422)


_NOT_FOUND = {'error': '일정을 찾을 수 없습니다.'}


@router.get('/api/schedules')
def list_endpoint(start: str | None = Query(None, max_length=10), end: str | None = Query(None, max_length=10)):
    owner = _owner()
    if owner is None:
        return _unauthorized()
    try:
        return {'events': list_events(owner, start, end), 'presentations': presentations(owner, start, end),
                'categories': list_categories(owner)}
    except ValueError as exc:
        return _bad(exc)


@router.get('/api/schedules/upcoming')
def upcoming_endpoint(today: str | None = Query(None, max_length=10), limit: int = Query(5, ge=1, le=50)):
    owner = _owner()
    if owner is None:
        return _unauthorized()
    try:
        day = _valid_date(today, '기준') if today else date.today().isoformat()
    except ValueError as exc:
        return _bad(exc)
    return {'today': day, 'items': upcoming(owner, day, limit)}


@router.get('/api/schedules/categories')
def categories_endpoint():
    owner = _owner()
    if owner is None:
        return _unauthorized()
    return {'categories': list_categories(owner)}


@router.post('/api/schedules/categories', status_code=201)
def create_category_endpoint(body: CategoryBody):
    owner = _owner()
    if owner is None:
        return _unauthorized()
    try:
        return create_category(owner, body.model_dump())
    except ValueError as exc:
        return _bad(exc)


@router.patch('/api/schedules/categories/{category_id}')
def update_category_endpoint(category_id: str, body: CategoryPatch):
    owner = _owner()
    if owner is None:
        return _unauthorized()
    try:
        return update_category(owner, category_id, body.model_dump(exclude_unset=True))
    except KeyError:
        return JSONResponse({'error': '일정 항목을 찾을 수 없습니다.'}, status_code=404)
    except ValueError as exc:
        return _bad(exc)


@router.delete('/api/schedules/categories/{category_id}')
def delete_category_endpoint(category_id: str):
    owner = _owner()
    if owner is None:
        return _unauthorized()
    try:
        return {'ok': True, 'removed_events': delete_category(owner, category_id)}
    except KeyError:
        return JSONResponse({'error': '일정 항목을 찾을 수 없습니다.'}, status_code=404)


@router.post('/api/schedules', status_code=201)
def create_endpoint(body: EventBody):
    owner = _owner()
    if owner is None:
        return _unauthorized()
    try:
        return create_event(owner, body.model_dump())
    except ValueError as exc:
        return _bad(exc)


@router.patch('/api/schedules/{event_id}')
def update_endpoint(event_id: str, body: EventPatch):
    owner = _owner()
    if owner is None:
        return _unauthorized()
    try:
        return update_event(owner, event_id, body.model_dump(exclude_unset=True))
    except KeyError:
        return JSONResponse(_NOT_FOUND, status_code=404)
    except ValueError as exc:
        return _bad(exc)


@router.delete('/api/schedules/{event_id}')
def delete_endpoint(event_id: str):
    owner = _owner()
    if owner is None:
        return _unauthorized()
    try:
        delete_event(owner, event_id)
    except KeyError:
        return JSONResponse(_NOT_FOUND, status_code=404)
    return {'ok': True}
