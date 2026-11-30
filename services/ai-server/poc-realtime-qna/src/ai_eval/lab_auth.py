"""Local account and opaque session cookies for the development lab."""
from __future__ import annotations
import contextvars
import hashlib
import hmac
import secrets
import sqlite3
import time
import uuid
from urllib.parse import urlsplit
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ConfigDict
from . import lab_store

current_user = contextvars.ContextVar('lab_user_id', default=None)
current_role = contextvars.ContextVar('lab_user_role', default=None)
ROLES = ('USER', 'REVIEWER', 'ADMIN')
COOKIE = 'ptssam_session'
TTL = 8 * 60 * 60
router = APIRouter(prefix='/api/auth')

class Credentials(BaseModel):
    model_config = ConfigDict(extra='forbid')
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=12, max_length=256)

def _db():
    db = lab_store._connect()
    db.executescript('''CREATE TABLE IF NOT EXISTS lab_users(id TEXT PRIMARY KEY,email TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS lab_auth_sessions(token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES lab_users(id) ON DELETE CASCADE,expires_at INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS lab_login_attempts(attempt_key TEXT PRIMARY KEY,failures INTEGER NOT NULL,expires_at INTEGER NOT NULL);''')
    _migrate_users(db)
    db.commit()
    return db

_USERS_DDL = '''CREATE TABLE lab_users(id TEXT PRIMARY KEY,email TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    role TEXT NOT NULL DEFAULT 'USER' CHECK(role IN ('USER','REVIEWER','ADMIN')),
    is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1)), last_login_at TEXT)'''

def _migrate_users(db) -> None:
    """Bring lab_users to the 3-role schema (FR-01: 사용자·운영진·서비스 관리자), keeping all rows."""
    if getattr(db, 'dialect', 'sqlite') == 'postgres':
        # PostgreSQL은 CHECK 가 있는 컬럼을 ALTER 로 더할 수 있어 테이블을 다시 만들 필요가 없다(이미 있으면 건너뛴다).
        db.execute("ALTER TABLE lab_users ADD COLUMN role TEXT NOT NULL DEFAULT 'USER' "
                   "CHECK(role IN ('USER','REVIEWER','ADMIN'))")
        db.execute('ALTER TABLE lab_users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1 CHECK(is_active IN (0,1))')
        db.execute('ALTER TABLE lab_users ADD COLUMN last_login_at TEXT')
        return
    ddl =db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='lab_users'").fetchone()['sql']
    if "'REVIEWER'" in ddl and 'last_login_at' in ddl:
        return
    columns = {r['name'] for r in db.execute('PRAGMA table_info(lab_users)')}
    role = 'role' if 'role' in columns else "'USER'"
    db.commit()
    # SQLite cannot alter a CHECK constraint; rebuild the table. Foreign keys must be off, otherwise
    # dropping lab_users would cascade-delete every login session that references it.
    db.execute('PRAGMA foreign_keys=OFF')
    try:
        db.execute('BEGIN IMMEDIATE')
        ddl = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='lab_users'").fetchone()['sql']
        if not ("'REVIEWER'" in ddl and 'last_login_at' in ddl):
            db.execute(_USERS_DDL.replace('CREATE TABLE lab_users', 'CREATE TABLE lab_users_v3'))
            db.execute(f'INSERT INTO lab_users_v3(id,email,password_hash,created_at,role) SELECT id,email,password_hash,created_at,{role} FROM lab_users')
            db.execute('DROP TABLE lab_users')
            db.execute('ALTER TABLE lab_users_v3 RENAME TO lab_users')
        db.execute('COMMIT')
    except Exception:
        db.execute('ROLLBACK')
        raise
    finally:
        db.execute('PRAGMA foreign_keys=ON')

def _password(password: str, salt: bytes) -> str:
    digest = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)
    return salt.hex() + ':' + digest.hex()

def _user(token: str | None) -> dict | None:
    if not token: return None
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    with _db() as db:
        row = db.execute('SELECT u.id,u.email,u.role FROM lab_auth_sessions s JOIN lab_users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>? AND u.is_active=1', (token_hash,int(time.time()))).fetchone()
    return dict(row) if row else None

def _login_response(user: dict, request: Request):
    token = secrets.token_urlsafe(32)
    with _db() as db:
        db.execute('DELETE FROM lab_auth_sessions WHERE expires_at<=?', (int(time.time()),))
        db.execute('INSERT INTO lab_auth_sessions VALUES (?,?,?)', (hashlib.sha256(token.encode()).hexdigest(), user['id'], int(time.time())+TTL))
        db.execute("UPDATE lab_users SET last_login_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?", (user['id'],))
    response = JSONResponse({'user':user})
    response.set_cookie(COOKIE, token, httponly=True, secure=request.url.scheme == 'https', samesite='strict', max_age=TTL, path='/')
    return response

@router.post('/register')
def register(body: Credentials, request: Request):
    email=body.email.strip().lower()
    if '@' not in email or len(email.split('@')) != 2 or any(not p for p in email.split('@')):
        return JSONResponse({'error':'이메일을 확인해 주세요.'},status_code=422)
    user={'id':str(uuid.uuid4()),'email':email,'role':'USER'}
    try:
        with _db() as db: db.execute('INSERT INTO lab_users(id,email,password_hash) VALUES(?,?,?)',(user['id'],email,_password(body.password,secrets.token_bytes(16))))
    except sqlite3.IntegrityError:
        return JSONResponse({'error':'사용할 수 없는 이메일입니다.'},status_code=409)
    return _login_response(user,request)

@router.post('/login')
def login(body: Credentials, request: Request):
    # A per-address and per-account window slows repeated password guesses.
    address=request.client.host if request.client else 'unknown'
    attempt_key=hashlib.sha256((address+'|'+body.email.strip().lower()).encode()).hexdigest()
    with _db() as db:
        db.execute('DELETE FROM lab_login_attempts WHERE expires_at<=?',(int(time.time()),))
        attempt=db.execute('SELECT failures FROM lab_login_attempts WHERE attempt_key=?',(attempt_key,)).fetchone()
        if attempt and attempt['failures'] >= 5:
            return JSONResponse({'error':'로그인 시도가 너무 많습니다. 잠시 후 다시 시도하세요.'},status_code=429)
        row=db.execute('SELECT id,email,role,password_hash,is_active FROM lab_users WHERE email=?',(body.email.strip().lower(),)).fetchone()
    stored=row['password_hash'] if row else _password('dummy-password-value',b'0123456789abcdef')
    salt=bytes.fromhex(stored.split(':')[0])
    if not hmac.compare_digest(_password(body.password,salt),stored) or row is None:
        with _db() as db:
            db.execute('''INSERT INTO lab_login_attempts(attempt_key,failures,expires_at) VALUES(?,1,?)
                ON CONFLICT(attempt_key) DO UPDATE SET failures=failures+1''',(attempt_key,int(time.time())+900))
        return JSONResponse({'error':'이메일 또는 비밀번호가 올바르지 않습니다.'},status_code=401)
    with _db() as db: db.execute('DELETE FROM lab_login_attempts WHERE attempt_key=?',(attempt_key,))
    if not row['is_active']:
        return JSONResponse({'error':'비활성화된 계정입니다. 관리자에게 문의하세요.'},status_code=403)
    return _login_response({'id':row['id'],'email':row['email'],'role':row['role']},request)

@router.get('/me')
def me(request: Request):
    user=_user(request.cookies.get(COOKIE))
    return {'user':user}

@router.post('/logout')
def logout(request: Request):
    token=request.cookies.get(COOKIE)
    if token:
        with _db() as db: db.execute('DELETE FROM lab_auth_sessions WHERE token_hash=?',(hashlib.sha256(token.encode()).hexdigest(),))
    response=JSONResponse({'ok':True}); response.delete_cookie(COOKIE,path='/'); return response

async def auth_middleware(request: Request, call_next):
    path=request.url.path
    if request.method not in ('GET','HEAD','OPTIONS'):
        origin=request.headers.get('origin')
        if origin:
            parsed=urlsplit(origin)
            if parsed.netloc != request.headers.get('host') or parsed.scheme != request.url.scheme:
                return JSONResponse({'error':'요청 출처가 올바르지 않습니다.'},status_code=403)
    protected=path.startswith('/api/') and not path.startswith('/api/auth/') and path != '/api/lab/status'
    # Legacy mutable demo shares process-global state and cannot be isolated by account.
    if path in {'/api/seed','/api/turn','/api/stt-benchmark/report','/api/stt-benchmark'}:
        return JSONResponse({'error':'이전 공용 데모 API는 비활성화되었습니다.'},status_code=404)
    if not protected: return await call_next(request)
    user=_user(request.cookies.get(COOKIE))
    if not user: return JSONResponse({'error':'로그인이 필요합니다.'},status_code=401)
    if path.startswith('/api/admin/') and user['role'] != 'ADMIN':
        return JSONResponse({'error':'서비스 관리자만 사용할 수 있습니다.'},status_code=403)
    marker=current_user.set(user['id']); role_marker=current_role.set(user['role'])
    try: return await call_next(request)
    finally:
        current_role.reset(role_marker); current_user.reset(marker)
