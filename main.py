import hashlib
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from typing import Any

import jwt
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

DATABASE_URL = os.getenv('DATABASE_URL', '').strip()
SQLITE_PATH = os.getenv('SQLITE_PATH', '/tmp/stumbleprime.db')
JWT_SECRET = os.getenv('JWT_SECRET', 'change-me-in-production')
DEFAULT_NICK = os.getenv('DEFAULT_NICK', 'player-deep#<sup>1234')
PHOTON_REGION = os.getenv('PHOTON_REGION', 'sa')
MAX_NICK = 32
ALLOWED_COLORS = {'red', 'blue', 'green', 'yellow', 'purple', 'white'}

app = FastAPI(title='StumblePrime Compatibility Backend', version='1.0.0')
origins = [x.strip() for x in os.getenv('CORS_ORIGINS', '*').split(',') if x.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins or ['*'], allow_credentials=False, allow_methods=['*'], allow_headers=['*'])


def now() -> int:
    return int(time.time())


def normalize_nick(value: str) -> str:
    value = value.strip()
    if not value or len(value) > MAX_NICK:
        raise ValueError('nickname must contain between 1 and 32 characters')
    if not re.fullmatch(r'[\w .#<>\-]+', value, re.UNICODE):
        raise ValueError('nickname contains unsupported characters')
    return value


class NickPayload(BaseModel):
    nickname: str | None = Field(default=None, max_length=MAX_NICK)
    nickName: str | None = Field(default=None, max_length=MAX_NICK)
    username: str | None = Field(default=None, max_length=MAX_NICK)
    color: str | None = None

    @field_validator('color')
    @classmethod
    def validate_color(cls, value: str | None):
        if value is not None and value.lower() not in ALLOWED_COLORS:
            raise ValueError('color must be one of: red, blue, green, yellow, purple, white')
        return value.lower() if value else value

    @field_validator('nickname', 'nickName', 'username')
    @classmethod
    def validate_optional_nick(cls, value: str | None):
        return normalize_nick(value) if value is not None else value

    def get_nick(self) -> str:
        return self.nickname or self.nickName or self.username or ''


class LoginPayload(BaseModel):
    userId: str | None = None
    user_id: str | None = None
    deviceId: str | None = None
    device_id: str | None = None
    nickname: str | None = None
    nickName: str | None = None


@contextmanager
def connection():
    if DATABASE_URL:
        import psycopg
        conn = psycopg.connect(DATABASE_URL)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    else:
        conn = sqlite3.connect(SQLITE_PATH)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def execute(conn, sql: str, params=(), *, fetchone=False, fetchall=False):
    if DATABASE_URL:
        sql = sql.replace('?', '%s')
    cur = conn.cursor()
    cur.execute(sql, params)
    if fetchone:
        row = cur.fetchone()
        cur.close()
        return dict(row) if row else None
    if fetchall:
        rows = cur.fetchall()
        cur.close()
        return [dict(row) for row in rows]
    cur.close()
    return None


def init_db():
    with connection() as conn:
        if DATABASE_URL:
            execute(conn, '''
                CREATE TABLE IF NOT EXISTS users (
                    id VARCHAR(128) PRIMARY KEY,
                    nickname VARCHAR(32) NOT NULL,
                    created BIGINT NOT NULL,
                    updated BIGINT NOT NULL,
                    photon_region VARCHAR(16) NOT NULL DEFAULT 'sa',
                    color VARCHAR(16) NOT NULL DEFAULT 'white'
                )
            ''')
            execute(conn, 'CREATE INDEX IF NOT EXISTS idx_users_nickname ON users(nickname)')
            try: execute(conn, "ALTER TABLE users ADD COLUMN color VARCHAR(16) NOT NULL DEFAULT 'white'")
            except Exception: pass
        else:
            execute(conn, '''
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    nickname TEXT NOT NULL,
                    created INTEGER NOT NULL,
                    updated INTEGER NOT NULL,
                    photon_region TEXT NOT NULL DEFAULT 'sa',
                    color TEXT NOT NULL DEFAULT 'white'
                )
            ''')
            try: execute(conn, "ALTER TABLE users ADD COLUMN color TEXT NOT NULL DEFAULT 'white'")
            except Exception: pass


def make_user_id(request: Request, body: LoginPayload | None = None, x_user_id: str | None = None) -> str:
    if x_user_id:
        return x_user_id[:128]
    if body:
        explicit = body.userId or body.user_id or body.deviceId or body.device_id
        if explicit:
            return explicit[:128]
    device = request.headers.get('x-device-id') or request.headers.get('x-installation-id')
    if device:
        return device[:128]
    # Mantém o mesmo ID enquanto o cliente enviar o mesmo endereço de instalação.
    seed = request.headers.get('user-agent', 'unknown') + '|' + (request.client.host if request.client else 'unknown')
    return 'guest-' + hashlib.sha256(seed.encode()).hexdigest()[:24]


def get_or_create_user(user_id: str, requested_nick: str | None = None) -> dict[str, Any]:
    user_id = user_id[:128]
    with connection() as conn:
        row = execute(conn, 'SELECT id,nickname,created,updated,photon_region,color FROM users WHERE id=?', (user_id,), fetchone=True)
        if row:
            return row
        nick = normalize_nick(requested_nick) if requested_nick else DEFAULT_NICK
        ts = now()
        execute(conn, 'INSERT INTO users(id,nickname,created,updated,photon_region) VALUES(?,?,?,?,?)', (user_id, nick, ts, ts, PHOTON_REGION))
        return execute(conn, 'SELECT id,nickname,created,updated,photon_region,color FROM users WHERE id=?', (user_id,), fetchone=True)


def token_for(user_id: str) -> str:
    return jwt.encode({'sub': user_id, 'iat': now(), 'jti': secrets.token_hex(8)}, JWT_SECRET, algorithm='HS256')


def header_user_id(x_user_id: str | None, authorization: str | None) -> str | None:
    if x_user_id:
        return x_user_id[:128]
    if authorization and authorization.lower().startswith('bearer '):
        raw = authorization[7:].strip()
        try:
            data = jwt.decode(raw, JWT_SECRET, algorithms=['HS256'])
            return str(data.get('sub'))[:128] if data.get('sub') else None
        except Exception:
            # Compatibilidade com clientes que usam o token como identificador.
            return raw.split('.')[0][:128] or None
    return None


def public_user(u: dict[str, Any]) -> dict[str, Any]:
    return {
        'id': u['id'], 'userId': u['id'], 'user_id': u['id'],
        'nickname': u['nickname'], 'nickName': u['nickname'], 'username': u['nickname'],
        'created': u['created'], 'updated': u['updated'], 'photonRegion': u['photon_region'], 'color': u.get('color') or 'white',
    }


@app.on_event('startup')
def startup():
    init_db()


@app.get('/')
def root():
    return {'ok': True, 'service': app.title, 'version': app.version, 'persistentDatabase': bool(DATABASE_URL)}


@app.get('/health')
def health():
    try:
        init_db()
        return {'status': 'ok', 'database': 'postgres' if DATABASE_URL else 'sqlite'}
    except Exception as exc:
        return JSONResponse({'status': 'error', 'detail': str(exc)}, status_code=503)


@app.get('/v1/health')
def health_v1():
    return health()


@app.post('/user/login')
@app.post('/v1/user/login')
async def login(request: Request, payload: LoginPayload | None = None, x_user_id: str | None = Header(default=None), authorization: str | None = Header(default=None)):
    body = payload or LoginPayload()
    uid = header_user_id(x_user_id, authorization) or make_user_id(request, body)
    u = get_or_create_user(uid, body.nickname or body.nickName)
    token = token_for(u['id'])
    return {
        'success': True, 'ok': True, 'user': public_user(u), **public_user(u),
        'accessToken': token, 'access_token': token, 'refreshToken': token,
    }


@app.post('/user/setnick')
@app.post('/v1/user/setnick')
@app.post('/user/updateusername')
@app.post('/v1/user/updateusername')
async def setnick(payload: NickPayload, request: Request, x_user_id: str | None = Header(default=None), authorization: str | None = Header(default=None)):
    nick = payload.get_nick()
    if not nick:
        raise HTTPException(400, 'nickname is required')
    uid = header_user_id(x_user_id, authorization) or make_user_id(request)
    u = get_or_create_user(uid)
    ts = now()
    color = payload.color or u.get('color') or 'white'
    with connection() as conn:
        execute(conn, 'UPDATE users SET nickname=?,color=?,updated=? WHERE id=?', (nick, color, ts, u['id']))
        updated = execute(conn, 'SELECT id,nickname,created,updated,photon_region,color FROM users WHERE id=?', (u['id'],), fetchone=True)
    return {'success': True, 'ok': True, 'user': public_user(updated), **public_user(updated)}


@app.get('/user/profile')
@app.get('/v1/user/profile')
async def profile(request: Request, x_user_id: str | None = Header(default=None), authorization: str | None = Header(default=None)):
    uid = header_user_id(x_user_id, authorization) or make_user_id(request)
    u = get_or_create_user(uid)
    return {'success': True, 'ok': True, 'user': public_user(u), **public_user(u)}


@app.get('/user/usersettings')
@app.get('/v1/user/usersettings')
async def usersettings(request: Request, x_user_id: str | None = Header(default=None), authorization: str | None = Header(default=None)):
    uid = header_user_id(x_user_id, authorization) or make_user_id(request)
    u = get_or_create_user(uid)
    return {'success': True, 'ok': True, 'userId': u['id'], 'nickname': u['nickname'], 'nickName': u['nickname'], 'photonRegion': u['photon_region'], 'color': u.get('color') or 'white', 'settings': {}}


@app.post('/user/refresheconomy')
@app.post('/v1/user/refresheconomy')
async def refresh_economy(request: Request, x_user_id: str | None = Header(default=None), authorization: str | None = Header(default=None)):
    uid = header_user_id(x_user_id, authorization) or make_user_id(request)
    u = get_or_create_user(uid)
    return {'success': True, 'ok': True, 'userId': u['id'], 'nickname': u['nickname'], 'currencies': [], 'inventory': []}


@app.get('/v1/config')
def config():
    return {'success': True, 'photonRegion': PHOTON_REGION, 'photonCloudRegion': PHOTON_REGION, 'maintenance': False, 'minClientVersion': '0.0.0'}


@app.api_route('/{path:path}', methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])
async def compatibility_fallback(path: str):
    if path.startswith(('user/', 'users/', 'v1/', 'pusher/')):
        return {'success': True, 'ok': True, 'path': '/' + path, 'data': {}, 'message': 'compatibility stub'}
    return {'ok': True, 'path': '/' + path}
