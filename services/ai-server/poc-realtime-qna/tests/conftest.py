"""PostgreSQL로 테스트를 돌리는 스위치.

- 기본: 아무것도 하지 않는다(SQLite).
- PTSSAM_TEST_PG_DSN 만 주면: 저장소 단위 PG 테스트(tests/test_pg_*.py)가 켜진다.
- PTSSAM_TEST_PG_DSN + PTSSAM_TEST_DB_BACKEND=postgres: 전체 테스트의 AI 저장소가 PostgreSQL로 간다.
  SQLite 파일 경로마다 스키마(ptssam_test_t_<hash>)를 따로 써서 테스트끼리 섞이지 않게 하고, 끝나면 지운다.
  (테스트 중 os.environ 을 비우는 것이 있어서 환경 변수 대신 dbconn.configure 로 고정한다.)

예) docker run -d --name ptssam-pg-test -p 55433:5432 -e POSTGRES_PASSWORD=test pgvector/pgvector:pg17
    PTSSAM_TEST_PG_DSN=postgresql://postgres:test@127.0.0.1:55433/postgres PTSSAM_TEST_DB_BACKEND=postgres \
      uv run --no-sync python -m pytest -q
"""
from __future__ import annotations

import os

TEST_SCHEMA = 'ptssam_test'


def pytest_configure(config):
    dsn = os.environ.get('PTSSAM_TEST_PG_DSN', '').strip()
    if dsn and os.environ.get('PTSSAM_TEST_DB_BACKEND', '').strip().lower() == 'postgres':
        from src.ai_eval import dbconn
        dbconn.configure(backend='postgres', dsn=dsn, schema=TEST_SCHEMA, schema_per_path=True)


def pytest_unconfigure(config):
    dsn = os.environ.get('PTSSAM_TEST_PG_DSN', '').strip()
    if not dsn:
        return
    try:
        from src.ai_eval import dbconn
        dbconn.close_pool()
        drop_test_schemas(dsn)
    except Exception as exc:   # 정리 실패가 테스트 결과를 바꾸지 않게
        print(f'[conftest] PostgreSQL test schema cleanup failed: {exc}')


def drop_test_schemas(dsn: str, prefix: str = TEST_SCHEMA) -> int:
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        names = [row[0] for row in conn.execute(
            "SELECT nspname FROM pg_namespace WHERE nspname LIKE %s", (prefix.replace('_', r'\_') + r'%',)).fetchall()]
        for name in names:
            conn.execute(f'DROP SCHEMA IF EXISTS "{name}" CASCADE')
    return len(names)
