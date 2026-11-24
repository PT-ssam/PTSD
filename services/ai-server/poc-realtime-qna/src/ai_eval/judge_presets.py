"""Saved judge compositions ("구성 저장" / "심사위원 구성 불러오기", 11.24 v6 시안).

A preset is a named panel a user saves from 심사위원 설정. Presets are a shared library: the owner sees them under
"내 구성", every other user sees them under "공유 구성" (with the owner's display name, never their email), and only the
owner can delete one. Seats use the same shape as judge_panels (key, role, stance, face, sub), so a preset saved on one
proposal loads on another: the browser drops seats whose judge key the target proposal does not have.
"""
from __future__ import annotations

import json
import time
import uuid

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import account, lab_store
from .judge_panels import MAX_SEATS, clean_panel
from .lab_auth import current_user

router = APIRouter()

NAME_MAX = 30          # mockup input maxlength
PROJECT_NAME_MAX = 120
LIBRARY_LIMIT = 200    # newest first; older shared presets are not listed


def _db():
    db = lab_store._connect()
    db.execute('''CREATE TABLE IF NOT EXISTS lab_judge_presets (
        id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, owner_name TEXT NOT NULL, name TEXT NOT NULL,
        project_name TEXT NOT NULL DEFAULT '', panel_json TEXT NOT NULL, at_ms INTEGER NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS lab_judge_presets_at ON lab_judge_presets(at_ms DESC)')
    return db


def _owner_name(owner: str) -> str:
    """Display name for 공유 구성: profile name, else the e-mail's local part (the full address is not shared)."""
    try:
        acct = account.get_account(owner) or {}
    except Exception:
        acct = {}
    name = str(acct.get('name') or '').strip()
    if name:
        return name[:40]
    email = str(acct.get('email') or '')
    return (email.split('@', 1)[0] or '사용자')[:40]


def _canon(seats: list[dict]) -> str:
    return json.dumps(sorted(seats, key=lambda s: s['key']), ensure_ascii=False, sort_keys=True)


def _entry(row, owner: str) -> dict:
    return {'id': row['id'], 'name': row['name'], 'projectName': row['project_name'], 'ownerName': row['owner_name'],
            'mine': row['owner_id'] == owner, 'at': row['at_ms'], 'panel': json.loads(row['panel_json'])}


def library(owner: str) -> dict:
    with _db() as db:
        rows = db.execute('SELECT * FROM lab_judge_presets ORDER BY at_ms DESC, id LIMIT ?', (LIBRARY_LIMIT,)).fetchall()
    items = [_entry(r, owner) for r in rows]
    return {'mine': [x for x in items if x['mine']], 'shared': [x for x in items if not x['mine']]}


class DuplicatePreset(Exception):
    def __init__(self, name: str):
        super().__init__(name)
        self.name = name


def save(owner: str, name: str, panel, project_name: str = '') -> dict:
    name = str(name or '').strip()
    if not name or len(name) > NAME_MAX:
        raise ValueError(f'구성 이름은 1~{NAME_MAX}자여야 합니다.')
    seats = clean_panel(panel)
    canon = _canon(seats)
    with _db() as db:
        for row in db.execute('SELECT name, panel_json FROM lab_judge_presets WHERE owner_id=?', (owner,)):
            if _canon(json.loads(row['panel_json'])) == canon:
                raise DuplicatePreset(row['name'])
        entry_id, at = str(uuid.uuid4()), int(time.time() * 1000)
        db.execute('INSERT INTO lab_judge_presets(id,owner_id,owner_name,name,project_name,panel_json,at_ms) '
                   'VALUES (?,?,?,?,?,?,?)',
                   (entry_id, owner, _owner_name(owner), name, str(project_name or '').strip()[:PROJECT_NAME_MAX],
                    json.dumps(seats, ensure_ascii=False), at))
        row = db.execute('SELECT * FROM lab_judge_presets WHERE id=?', (entry_id,)).fetchone()
    return _entry(row, owner)


def delete(owner: str, preset_id: str) -> None:
    with _db() as db:
        if not db.execute('DELETE FROM lab_judge_presets WHERE id=? AND owner_id=?', (preset_id, owner)).rowcount:
            raise KeyError(preset_id)


# ---------------------------------------------------------------- HTTP

class PresetBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(max_length=100)
    projectName: str | None = Field(None, max_length=300)
    panel: list[dict] = Field(max_length=MAX_SEATS)


def _run(fn, *args):
    owner = current_user.get()
    if owner is None:
        return JSONResponse({'error': '로그인이 필요합니다.'}, status_code=401)
    try:
        return fn(owner, *args)
    except DuplicatePreset as exc:
        return JSONResponse({'error': f"이미 내 구성에 '{exc.name}'(으)로 저장되어 있습니다.", 'name': exc.name},
                            status_code=409)
    except KeyError:
        return JSONResponse({'error': '구성을 찾을 수 없습니다.'}, status_code=404)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)


@router.get('/api/judge-panels/presets')
def list_endpoint():
    return _run(library)


@router.post('/api/judge-panels/presets')
def save_endpoint(body: PresetBody):
    return _run(lambda owner: save(owner, body.name, body.panel, body.projectName or ''))


@router.delete('/api/judge-panels/presets/{preset_id}')
def delete_endpoint(preset_id: str):
    return _run(lambda owner: (delete(owner, preset_id), {'ok': True})[1])
