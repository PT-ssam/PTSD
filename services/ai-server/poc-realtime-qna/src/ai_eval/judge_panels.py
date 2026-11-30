"""Judge composition (심사위원 구성) per user and proposal: the current setup ("prep") and the saved history.

The 11.16 design flow: ① 심사위원 설정 saves the current composition for the next round, ② starting a round moves
it into the history ("구성 기록": rename, load, delete) and the next round is set up again. These used to live in the
browser's localStorage; they are now rows in the lab SQLite DB, scoped to the owner and one of their proposals.
`import_local` migrates a browser's old localStorage blob once.

A panel is a list of seats: {key: analysis judge key (J1…), role: 직책, stance: friendly|neutral|hostile, face,
sub: 세부 분야 (11.18 시안, 비어 있을 수 있음)}.
"""
from __future__ import annotations

import json
import re
import time
import uuid

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import lab_store
from .lab_auth import current_user
from .modes import ALL_ROLES, ATTITUDES, SPECIALTIES

router = APIRouter()

HISTORY_LIMIT = 20          # same cap the browser version used
MAX_SEATS = 20
NAME_MAX = 20
MODES = ('practice', 'real')
_KEY = re.compile(r'^[A-Za-z0-9_-]{1,16}$')


def _db():
    db = lab_store._connect()
    db.execute('''CREATE TABLE IF NOT EXISTS lab_judge_panels (
        id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, project_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK (kind IN ('prep','history')), mode TEXT NULL, name TEXT NULL, source TEXT NULL,
        panel_json TEXT NOT NULL, at_ms INTEGER NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS lab_judge_panels_owner ON lab_judge_panels(owner_id, project_id, kind, at_ms)')
    # one current composition per owner and proposal
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS lab_judge_panels_prep ON lab_judge_panels(owner_id, project_id) "
               "WHERE kind='prep'")
    return db


def _owner() -> str | None:
    return current_user.get()


def _now_ms() -> int:
    return int(time.time() * 1000)


def clean_panel(raw) -> list[dict]:
    """Validated seats; raises ValueError (→ 422)."""
    if not isinstance(raw, list) or not raw or len(raw) > MAX_SEATS:
        raise ValueError(f'심사위원 구성은 1~{MAX_SEATS}명이어야 합니다.')
    seats, seen = [], set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError('심사위원 구성 형식이 올바르지 않습니다.')
        key = str(item.get('key') or '').strip()
        if not _KEY.match(key) or key in seen:
            raise ValueError('심사위원 키가 올바르지 않습니다.')
        seen.add(key)
        role = str(item.get('role') or '').strip()
        if role and role not in ALL_ROLES:
            raise ValueError(f'알 수 없는 직책입니다: {role}')
        stance = str(item.get('stance') or 'neutral').strip()
        if stance not in ATTITUDES:
            raise ValueError(f'알 수 없는 우호도입니다: {stance}')
        face = str(item.get('face') or '').strip()
        if len(face) > 16:
            raise ValueError('얼굴 값이 올바르지 않습니다.')
        sub = str(item.get('sub') or '').strip()
        if sub and sub not in SPECIALTIES:
            raise ValueError(f'알 수 없는 세부 분야입니다: {sub}')
        seat = {'key': key, 'role': role, 'stance': stance, 'face': face}
        if sub:
            seat['sub'] = sub
        seats.append(seat)
    return seats


def _require_project(owner: str, project_id: str) -> None:
    if lab_store.get_proposal(project_id, owner) is None:
        raise KeyError(project_id)


def _entry(row) -> dict:
    return {'id': row['id'], 'at': row['at_ms'], 'mode': row['mode'], 'from': row['source'] or '',
            'name': row['name'] or '', 'panel': json.loads(row['panel_json'])}


def panels_for(owner: str, project_id: str | None = None) -> dict[str, dict]:
    """{project_id: {prep: {at, panel} | None, history: [newest first]}} for the owner's live proposals."""
    live = {row['id'] for row in lab_store.list_proposals(owner)}
    sql = 'SELECT * FROM lab_judge_panels WHERE owner_id=?'
    params: list = [owner]
    if project_id:
        sql += ' AND project_id=?'
        params.append(project_id)
    with _db() as db:
        rows = db.execute(sql + ' ORDER BY at_ms DESC, id', params).fetchall()
    result: dict[str, dict] = {}
    for row in rows:
        if row['project_id'] not in live:
            continue
        slot = result.setdefault(row['project_id'], {'prep': None, 'history': []})
        if row['kind'] == 'prep':
            slot['prep'] = {'at': row['at_ms'], 'panel': json.loads(row['panel_json'])}
        else:
            slot['history'].append(_entry(row))
    if project_id and project_id in live:
        result.setdefault(project_id, {'prep': None, 'history': []})
    return result


def save_prep(owner: str, project_id: str, panel, at_ms: int | None = None) -> dict:
    _require_project(owner, project_id)
    seats = clean_panel(panel)
    at = int(at_ms or _now_ms())
    with _db() as db:
        db.execute('''INSERT INTO lab_judge_panels(id,owner_id,project_id,kind,panel_json,at_ms) VALUES (?,?,?,'prep',?,?)
                      ON CONFLICT(owner_id,project_id) WHERE kind='prep'
                      DO UPDATE SET panel_json=excluded.panel_json, at_ms=excluded.at_ms''',
                   (str(uuid.uuid4()), owner, project_id, json.dumps(seats, ensure_ascii=False), at))
    return {'at': at, 'panel': seats}


def clear_prep(owner: str, project_id: str) -> None:
    _require_project(owner, project_id)
    with _db() as db:
        db.execute("DELETE FROM lab_judge_panels WHERE owner_id=? AND project_id=? AND kind='prep'", (owner, project_id))


def _trim_history(db, owner: str, project_id: str) -> None:
    db.execute('''DELETE FROM lab_judge_panels WHERE owner_id=? AND project_id=? AND kind='history' AND id NOT IN (
                    SELECT id FROM lab_judge_panels WHERE owner_id=? AND project_id=? AND kind='history'
                    ORDER BY at_ms DESC, id LIMIT ?)''', (owner, project_id, owner, project_id, HISTORY_LIMIT))


def _insert_history(db, owner: str, project_id: str, *, mode: str, source: str, name: str, seats: list[dict],
                    at: int, entry_id: str | None = None) -> str:
    entry_id = entry_id or str(uuid.uuid4())
    db.execute("INSERT INTO lab_judge_panels(id,owner_id,project_id,kind,mode,name,source,panel_json,at_ms) "
               "VALUES (?,?,?,'history',?,?,?,?,?)",
               (entry_id, owner, project_id, mode, name, source, json.dumps(seats, ensure_ascii=False), at))
    return entry_id


def _clean_meta(mode, source, name) -> tuple[str, str, str]:
    mode = str(mode or '').strip()
    if mode not in MODES:
        raise ValueError('모드는 practice 또는 real 이어야 합니다.')
    source = str(source or '').strip()[:40]
    name = str(name or '').strip()
    if len(name) > NAME_MAX:
        raise ValueError(f'구성 이름은 {NAME_MAX}자 이하여야 합니다.')
    return mode, source, name


def consume_prep(owner: str, project_id: str, *, mode: str, source: str = '', panel=None) -> dict:
    """A round started: the composition used (given, else the current one) becomes the newest history entry and
    the current composition is cleared, so the next round is set up again (design flow)."""
    _require_project(owner, project_id)
    mode, source, _ = _clean_meta(mode, source, '')
    with _db() as db:
        row = db.execute("SELECT panel_json FROM lab_judge_panels WHERE owner_id=? AND project_id=? AND kind='prep'",
                         (owner, project_id)).fetchone()
        seats = clean_panel(panel) if panel is not None else (json.loads(row['panel_json']) if row else None)
        entry_id = None
        if seats:
            entry_id = _insert_history(db, owner, project_id, mode=mode, source=source, name='', seats=seats,
                                       at=_now_ms())
            _trim_history(db, owner, project_id)
        db.execute("DELETE FROM lab_judge_panels WHERE owner_id=? AND project_id=? AND kind='prep'", (owner, project_id))
    return {'history_id': entry_id}


def rename_history(owner: str, entry_id: str, name: str) -> dict:
    _, _, name = _clean_meta('practice', '', name)
    with _db() as db:
        if not db.execute("UPDATE lab_judge_panels SET name=? WHERE id=? AND owner_id=? AND kind='history'",
                          (name, entry_id, owner)).rowcount:
            raise KeyError(entry_id)
        row = db.execute('SELECT * FROM lab_judge_panels WHERE id=?', (entry_id,)).fetchone()
    return _entry(row)


def delete_history(owner: str, entry_id: str) -> None:
    with _db() as db:
        if not db.execute("DELETE FROM lab_judge_panels WHERE id=? AND owner_id=? AND kind='history'",
                          (entry_id, owner)).rowcount:
            raise KeyError(entry_id)


def import_local(owner: str, data) -> dict:
    """One-time migration of the browser blob {project_id: {prep: {at, panel}|null, history: [...]}}.
    Proposals the owner does not have are skipped, invalid entries are dropped, and a proposal that already has
    server data is left alone (so a second browser, or a retried import, never duplicates or overwrites)."""
    if not isinstance(data, dict):
        raise ValueError('가져올 구성 형식이 올바르지 않습니다.')
    live = {row['id'] for row in lab_store.list_proposals(owner)}
    imported = skipped = 0
    for project_id, slot in list(data.items())[:500]:
        if project_id not in live or not isinstance(slot, dict):
            skipped += 1
            continue
        with _db() as db:
            if db.execute('SELECT 1 FROM lab_judge_panels WHERE owner_id=? AND project_id=? LIMIT 1',
                          (owner, project_id)).fetchone():
                skipped += 1
                continue
            prep = slot.get('prep')
            if isinstance(prep, dict):
                try:
                    seats = clean_panel(prep.get('panel'))
                    db.execute("INSERT INTO lab_judge_panels(id,owner_id,project_id,kind,panel_json,at_ms) "
                               "VALUES (?,?,?,'prep',?,?)", (str(uuid.uuid4()), owner, project_id,
                                                             json.dumps(seats, ensure_ascii=False),
                                                             _as_ms(prep.get('at'))))
                    imported += 1
                except ValueError:
                    pass
            for entry in (slot.get('history') or [])[:HISTORY_LIMIT] if isinstance(slot.get('history'), list) else []:
                if not isinstance(entry, dict):
                    continue
                try:
                    mode, source, name = _clean_meta(entry.get('mode'), entry.get('from'), str(entry.get('name') or '')[:NAME_MAX])
                    seats = clean_panel(entry.get('panel'))
                except ValueError:
                    continue
                _insert_history(db, owner, project_id, mode=mode, source=source, name=name, seats=seats,
                                at=_as_ms(entry.get('at')))
                imported += 1
            _trim_history(db, owner, project_id)
    return {'imported': imported, 'skipped': skipped}


def _as_ms(value) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return _now_ms()
    return number if 0 < number < 10 ** 14 else _now_ms()


# ---------------------------------------------------------------- HTTP

class PanelBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    panel: list[dict] = Field(max_length=MAX_SEATS)


class ConsumeBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: str = Field(max_length=16)
    source: str | None = Field(None, max_length=80)
    panel: list[dict] | None = Field(None, max_length=MAX_SEATS)


class RenameBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(max_length=100)


class ImportBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    data: dict


_NO_PROJECT = {'error': '제안서를 찾을 수 없습니다.'}
_NO_ENTRY = {'error': '구성 기록을 찾을 수 없습니다.'}


def _run(fn, *args, missing=_NO_PROJECT, **kwargs):
    owner = _owner()
    if owner is None:
        return JSONResponse({'error': '로그인이 필요합니다.'}, status_code=401)
    try:
        return fn(owner, *args, **kwargs)
    except KeyError:
        return JSONResponse(missing, status_code=404)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)


@router.get('/api/judge-panels')
def list_endpoint():
    return _run(lambda owner: {'panels': panels_for(owner)})


@router.get('/api/proposals/{project_id}/judge-panels')
def project_endpoint(project_id: str):
    def one(owner):
        _require_project(owner, project_id)
        return panels_for(owner, project_id)[project_id]
    return _run(one)


@router.put('/api/proposals/{project_id}/judge-panels/prep')
def save_prep_endpoint(project_id: str, body: PanelBody):
    return _run(save_prep, project_id, body.panel)


@router.delete('/api/proposals/{project_id}/judge-panels/prep')
def clear_prep_endpoint(project_id: str):
    return _run(lambda owner: (clear_prep(owner, project_id), {'ok': True})[1])


@router.post('/api/proposals/{project_id}/judge-panels/consume')
def consume_endpoint(project_id: str, body: ConsumeBody):
    return _run(consume_prep, project_id, mode=body.mode, source=body.source or '', panel=body.panel)


@router.patch('/api/judge-panels/history/{entry_id}')
def rename_endpoint(entry_id: str, body: RenameBody):
    return _run(rename_history, entry_id, body.name, missing=_NO_ENTRY)


@router.delete('/api/judge-panels/history/{entry_id}')
def delete_endpoint(entry_id: str):
    return _run(lambda owner: (delete_history(owner, entry_id), {'ok': True})[1], missing=_NO_ENTRY)


@router.post('/api/judge-panels/import')
def import_endpoint(body: ImportBody):
    return _run(import_local, body.data)
