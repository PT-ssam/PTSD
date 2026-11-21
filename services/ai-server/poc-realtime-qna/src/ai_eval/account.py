"""계정 정보 (11.16 시안 #/account): the signed-in user's profile and password change.

Reuses the existing account store (lab_auth: lab_users + lab_auth_sessions, scrypt hashes). The profile fields the
design shows but lab_users did not have yet (이름 name, 부서 dept, 직책 title) are added to lab_users as nullable
columns; nothing is kept in a separate user table. 회원 탈퇴 is not offered here (no self-delete exists; an
administrator deactivates accounts in /admin).
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import lab_auth
from .lab_auth import current_user

router = APIRouter(prefix='/api/account')

NAME_MAX = 40
DEPT_MAX = 40
TITLES = ('사원', '대리', '과장', '차장', '부장', 'PM', 'PL', '임원')   # design: 직책 select
PROFILE_COLUMNS = ('name', 'dept', 'title')
PASSWORD_MIN = 12          # login (lab_auth.Credentials) rejects shorter passwords, so the same floor applies
PASSWORD_MAX = 256
MAX_WRONG_CURRENT = 5      # wrong current-password attempts per 15 minutes, like the login limit
WINDOW_SEC = 900


def _db():
    db = lab_auth._db()
    columns = {row['name'] for row in db.execute('PRAGMA table_info(lab_users)')}
    for name in PROFILE_COLUMNS:
        if name not in columns:
            try:
                db.execute(f'ALTER TABLE lab_users ADD COLUMN {name} TEXT NULL')
            except sqlite3.OperationalError as exc:   # another connection added it first
                if 'duplicate column' not in str(exc).lower():
                    raise
    return db


def get_account(user_id: str) -> dict | None:
    with _db() as db:
        row = db.execute('SELECT id,email,role,name,dept,title,created_at,last_login_at FROM lab_users '
                         'WHERE id=? AND is_active=1', (user_id,)).fetchone()
    return dict(row) if row else None


def update_profile(user_id: str, changes: dict) -> dict:
    clean = {}
    if 'name' in changes:
        name = str(changes['name'] or '').strip()
        if not name or len(name) > NAME_MAX:
            raise ValueError(f'이름은 1~{NAME_MAX}자여야 합니다.')
        clean['name'] = name
    if 'dept' in changes:
        dept = str(changes['dept'] or '').strip()
        if len(dept) > DEPT_MAX:
            raise ValueError(f'부서는 {DEPT_MAX}자 이하여야 합니다.')
        clean['dept'] = dept or None
    if 'title' in changes:
        title = str(changes['title'] or '').strip()
        if title and title not in TITLES:
            raise ValueError(f'알 수 없는 직책입니다: {title}')
        clean['title'] = title or None
    if clean:
        assignments = ','.join(f'{name}=?' for name in clean)
        with _db() as db:
            if not db.execute(f'UPDATE lab_users SET {assignments} WHERE id=? AND is_active=1',
                              [*clean.values(), user_id]).rowcount:
                raise KeyError(user_id)
    account = get_account(user_id)
    if account is None:
        raise KeyError(user_id)
    return account


def password_problem(password: str) -> str | None:
    """App rule (same as sign-up): 12+ characters with letters and digits."""
    if not PASSWORD_MIN <= len(password) <= PASSWORD_MAX:
        return f'새 비밀번호는 {PASSWORD_MIN}자 이상이어야 합니다.'
    if not re.search(r'[A-Za-z]', password) or not re.search(r'\d', password):
        return '새 비밀번호에는 영문과 숫자를 모두 넣어 주세요.'
    return None


def change_password(user_id: str, current: str, new: str, keep_token: str | None) -> None:
    """Verify the current password, store the new hash and end every other login session of this user.
    Raises PermissionError (wrong current password), ValueError (new password rule) or LookupError (rate limit)."""
    attempt_key = hashlib.sha256(f'password-change|{user_id}'.encode()).hexdigest()
    now = int(time.time())
    with _db() as db:
        db.execute('DELETE FROM lab_login_attempts WHERE expires_at<=?', (now,))
        attempt = db.execute('SELECT failures FROM lab_login_attempts WHERE attempt_key=?', (attempt_key,)).fetchone()
        row = db.execute('SELECT password_hash FROM lab_users WHERE id=? AND is_active=1', (user_id,)).fetchone()
    if row is None:
        raise KeyError(user_id)
    if attempt and attempt['failures'] >= MAX_WRONG_CURRENT:
        raise LookupError('비밀번호 확인 시도가 너무 많습니다. 잠시 후 다시 시도하세요.')
    stored = row['password_hash']
    salt = bytes.fromhex(stored.split(':')[0])
    if not hmac.compare_digest(lab_auth._password(current, salt), stored):
        with _db() as db:
            db.execute('''INSERT INTO lab_login_attempts(attempt_key,failures,expires_at) VALUES(?,1,?)
                          ON CONFLICT(attempt_key) DO UPDATE SET failures=failures+1''', (attempt_key, now + WINDOW_SEC))
        raise PermissionError('현재 비밀번호가 맞지 않습니다.')
    problem = password_problem(new)
    if problem:
        raise ValueError(problem)
    if current == new:
        raise ValueError('새 비밀번호가 현재 비밀번호와 같습니다.')
    keep_hash = hashlib.sha256(keep_token.encode()).hexdigest() if keep_token else ''
    with _db() as db:
        db.execute('UPDATE lab_users SET password_hash=? WHERE id=?', (lab_auth._password(new, secrets.token_bytes(16)), user_id))
        db.execute('DELETE FROM lab_auth_sessions WHERE user_id=? AND token_hash<>?', (user_id, keep_hash))
        db.execute('DELETE FROM lab_login_attempts WHERE attempt_key=?', (attempt_key,))


# ---------------------------------------------------------------- HTTP

class ProfilePatch(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str | None = Field(None, max_length=200)
    dept: str | None = Field(None, max_length=200)
    title: str | None = Field(None, max_length=20)


class PasswordBody(BaseModel):
    model_config = ConfigDict(extra='forbid')
    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX)
    new_password: str = Field(min_length=1, max_length=PASSWORD_MAX)


def _user_id():
    return current_user.get()


_GONE = {'error': '계정을 찾을 수 없습니다.'}


@router.get('')
def account_endpoint():
    user_id = _user_id()
    if user_id is None:
        return JSONResponse({'error': '로그인이 필요합니다.'}, status_code=401)
    account = get_account(user_id)
    return {'account': account} if account else JSONResponse(_GONE, status_code=404)


@router.patch('')
def profile_endpoint(body: ProfilePatch):
    user_id = _user_id()
    if user_id is None:
        return JSONResponse({'error': '로그인이 필요합니다.'}, status_code=401)
    try:
        return {'account': update_profile(user_id, body.model_dump(exclude_unset=True))}
    except KeyError:
        return JSONResponse(_GONE, status_code=404)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)


@router.post('/password')
def password_endpoint(body: PasswordBody, request: Request):
    user_id = _user_id()
    if user_id is None:
        return JSONResponse({'error': '로그인이 필요합니다.'}, status_code=401)
    try:
        change_password(user_id, body.current_password, body.new_password, request.cookies.get(lab_auth.COOKIE))
    except KeyError:
        return JSONResponse(_GONE, status_code=404)
    except PermissionError as exc:
        return JSONResponse({'error': str(exc)}, status_code=403)
    except LookupError as exc:
        return JSONResponse({'error': str(exc)}, status_code=429)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)
    return {'ok': True}
