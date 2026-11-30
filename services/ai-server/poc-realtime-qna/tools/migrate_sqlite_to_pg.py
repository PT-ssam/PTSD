"""기존 SQLite(lab·작업·세션·평가) 데이터와 벡터(SQLite 또는 MariaDB)를 PostgreSQL `ai` 스키마로 옮긴다.

기본은 dry-run(읽기만 하고 몇 행을 옮길지 보여 준다). 실제로 쓰려면 --apply.
다시 돌려도 된다: 행은 INSERT … ON CONFLICT DO NOTHING 으로 넣어 이미 있는 PK는 건너뛴다.

  # 1) 무엇이 옮겨질지 본다
  uv run --no-sync python tools/migrate_sqlite_to_pg.py --dsn "$PTSSAM_PG_DSN"
  # 2) 옮긴다(037 스키마를 먼저 멱등 적용한다)
  uv run --no-sync python tools/migrate_sqlite_to_pg.py --dsn "$PTSSAM_PG_DSN" --apply
  # 3) 클라우드 MariaDB(ptssam-mariadb) 벡터도 옮긴다: kubectl port-forward svc/ptssam-mariadb 53307:3306 후
  PTSSAM_MARIADB_PASSWORD=... uv run --no-sync python tools/migrate_sqlite_to_pg.py --dsn "$PTSSAM_PG_DSN" \
      --skip-sqlite --mariadb --apply

원본 경로(기본값은 서비스와 같은 환경 변수):
  --lab-db     PTSSAM_LAB_DB_PATH     (~/.local/share/ptssam/ai-lab.sqlite3)   lab_*, ai_be_*, 로그, 작업 큐 …
  --job-db     PTSSAM_JOB_DB_PATH     (~/.local/share/ptssam/document-jobs.sqlite3)  document_jobs(+청크)
  --eval-db    PTSSAM_EVAL_SQLITE_PATH                                         item_reports 등(있을 때만)
  --session-db (옵션)                                                           session_*_v1
  --vector-db  PTSSAM_VECTOR_DB_PATH  (~/.local/share/ptssam/vectors.sqlite3)  local_vectors → pgvector
  --mariadb    PTSSAM_MARIADB_HOST/PORT/USER/PASSWORD/DATABASE 의 ai_vectors_1024 → pgvector

벡터 규칙: 1024차원만 옮긴다(ai.*_vectors 는 vector(1024)). namespace 가 q:·pq: 로 시작하거나 kind=QUESTION 이면
ai.question_vectors, 그 밖은 ai.lab_document_vectors. project_id 는 숫자(BE id)일 때만 넣고 아니면 NULL,
q:{roundId} 의 roundId 는 session_id 로 채운다(SQLite 원본일 때).
비밀값은 출력하지 않는다(DSN의 비밀번호는 가린다).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

RENAMES = {'document_chunks': 'document_job_chunks'}
SKIP_TABLES = {'sqlite_sequence', 'local_vectors', 'vector_namespaces'}
VECTOR_DIMS = 1024


def _masked(dsn: str) -> str:
    return re.sub(r'(://[^:/@]+:)[^@]*@', r'\1***@', dsn)


def _table_order() -> list[str]:
    from src.ai_eval import dbconn
    return re.findall(r'CREATE TABLE IF NOT EXISTS ai\.(\w+)', dbconn.MIGRATION_FILE.read_text(encoding='utf-8'))


def _sqlite_tables(path: Path) -> dict[str, list[str]]:
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        names = [row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {name: [row[1] for row in db.execute(f'PRAGMA table_info("{name}")')] for name in names}
    finally:
        db.close()


def _pg_columns(conn, schema: str, table: str) -> list[str]:
    return [row[0] for row in conn.execute(
        'SELECT column_name FROM information_schema.columns WHERE table_schema=%s AND table_name=%s '
        "AND column_name <> 'rowid' ORDER BY ordinal_position", (schema, table))]


def _insert_rows(conn, schema: str, table: str, columns: list[str], rows: list[tuple]) -> tuple[int, int]:
    """(넣은 행, 실패한 행). 묶음으로 넣다가 실패하면 한 행씩 SAVEPOINT로 다시 넣어 나쁜 행만 건너뛴다."""
    import psycopg
    if not rows:
        return 0, 0
    collist = ', '.join(columns)
    sql = (f'INSERT INTO "{schema}".{table} ({collist}) VALUES ({", ".join(["%s"] * len(columns))}) '
           'ON CONFLICT DO NOTHING')
    try:
        with conn.transaction(), conn.cursor() as cur:
            before = conn.execute(f'SELECT COUNT(*) FROM "{schema}".{table}').fetchone()[0]
            cur.executemany(sql, rows)
            after = conn.execute(f'SELECT COUNT(*) FROM "{schema}".{table}').fetchone()[0]
        return after - before, 0
    except psycopg.Error as exc:
        print(f'    묶음 삽입 실패({type(exc).__name__}: {str(exc).splitlines()[0]}), 한 행씩 다시 시도')
    inserted = failed = 0
    with conn.transaction():
        for row in rows:
            try:
                with conn.transaction(), conn.cursor() as cur:
                    cur.execute(sql, row)
                    inserted += cur.rowcount
            except psycopg.Error as exc:
                failed += 1
                if failed <= 3:
                    print(f'    건너뜀: {type(exc).__name__}: {str(exc).splitlines()[0]}')
    return inserted, failed


def _bump_identity(conn, schema: str, table: str) -> None:
    for (column,) in conn.execute(
            "SELECT a.attname FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid "
            "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s AND c.relname=%s "
            "AND a.attidentity='d'", (schema, table)).fetchall():
        conn.execute(f"SELECT setval(pg_get_serial_sequence('\"{schema}\".{table}', %s), "
                     f'GREATEST((SELECT COALESCE(MAX({column}), 0) FROM "{schema}".{table}), 1))', (column,))


def copy_sqlite(path: Path, conn, schema: str, apply: bool, order: list[str]) -> dict[str, int]:
    tables = _sqlite_tables(path)
    copied: dict[str, int] = {}
    rank = {name: i for i, name in enumerate(order)}
    source = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        for name in sorted(tables, key=lambda t: rank.get(RENAMES.get(t, t), len(rank))):
            if name in SKIP_TABLES:
                continue
            target = RENAMES.get(name, name)
            count = source.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0]
            if target not in rank:
                print(f'  - {name}: {count}행 — ai 스키마에 같은 테이블이 없어 건너뜀')
                continue
            if conn is None:
                print(f'  - {name} → ai.{target}: {count}행')
                copied[target] = count
                continue
            pg_cols = set(_pg_columns(conn, schema, target))
            columns = [c for c in tables[name] if c in pg_cols]
            missing = [c for c in tables[name] if c not in pg_cols]
            note = f' (PG에 없는 컬럼 무시: {", ".join(missing)})' if missing else ''
            if not apply:
                present = conn.execute(f'SELECT COUNT(*) FROM "{schema}".{target}').fetchone()[0]
                print(f'  - {name} → ai.{target}: 원본 {count}행, PG에 이미 {present}행{note}')
                copied[target] = count
                continue
            rows = source.execute(f'SELECT {", ".join(chr(34) + c + chr(34) for c in columns)} FROM "{name}" '
                                  'ORDER BY rowid').fetchall() if columns else []
            inserted, failed = _insert_rows(conn, schema, target, columns, [tuple(row) for row in rows])
            _bump_identity(conn, schema, target)
            print(f'  - {name} → ai.{target}: 원본 {count}행, 새로 넣음 {inserted}, 실패 {failed}{note}')
            copied[target] = inserted
    finally:
        source.close()
    return copied


def _vector_target(namespace: str, kind: str | None) -> str:
    if (kind or '').upper() == 'QUESTION' or namespace.startswith(('q:', 'pq:')):
        return 'question_vectors'
    return 'lab_document_vectors'


def _vector_row(namespace, vector_id, project_id, session_id, model_id, vector, metadata):
    if isinstance(metadata, str):
        metadata = json.loads(metadata)
    if not isinstance(metadata, dict):
        metadata = {'value': metadata}
    project = str(project_id).strip() if project_id is not None else ''
    if not project and namespace.startswith('pq:'):
        project = namespace[3:]
    if session_id is None and namespace.startswith('q:'):
        session_id = namespace[2:]
    return (namespace, vector_id, int(project) if project.isdigit() else None, session_id, model_id,
            json.dumps([float(x) for x in vector]), json.dumps(metadata, ensure_ascii=False))


def _write_vectors(conn, schema: str, apply: bool, rows_by_table: dict[str, list[tuple]], skipped: int, label: str):
    for table, rows in rows_by_table.items():
        if not apply or conn is None:
            print(f'  - {label} → ai.{table}: {len(rows)}개')
            continue
        sql = (f'INSERT INTO "{schema}".{table} (namespace, vector_id, project_id, session_id, model_id, embedding, metadata) '
               'VALUES (%s,%s,%s,%s,%s,%s::vector,%s::jsonb) ON CONFLICT (namespace, vector_id) DO NOTHING')
        with conn.transaction(), conn.cursor() as cur:
            before = conn.execute(f'SELECT COUNT(*) FROM "{schema}".{table}').fetchone()[0]
            cur.executemany(sql, rows)
            after = conn.execute(f'SELECT COUNT(*) FROM "{schema}".{table}').fetchone()[0]
        print(f'  - {label} → ai.{table}: {len(rows)}개 중 새로 넣음 {after - before}')
    if skipped:
        print(f'  - {label}: {VECTOR_DIMS}차원이 아니라 건너뜀 {skipped}개')


def copy_sqlite_vectors(path: Path, conn, schema: str, apply: bool) -> None:
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='local_vectors'").fetchone():
            print('  - local_vectors 테이블 없음')
            return
        rows_by_table: dict[str, list[tuple]] = {}
        skipped = 0
        for namespace, vector_id, raw_vector, raw_meta, model_id, dims in db.execute(
                'SELECT v.namespace, v.vector_id, v.vector_json, v.metadata_json, n.model_id, n.dimensions '
                'FROM local_vectors v JOIN vector_namespaces n ON n.namespace=v.namespace ORDER BY v.namespace, v.vector_id'):
            if dims != VECTOR_DIMS:
                skipped += 1
                continue
            rows_by_table.setdefault(_vector_target(namespace, None), []).append(
                _vector_row(namespace, vector_id, None, None, model_id, json.loads(raw_vector), raw_meta))
    finally:
        db.close()
    _write_vectors(conn, schema, apply, rows_by_table, skipped, 'SQLite local_vectors')


def copy_mariadb_vectors(conn, schema: str, apply: bool) -> None:
    import pymysql
    from src.ai_eval.mariadb_vector_store import _connection_settings
    settings = _connection_settings()
    print(f"  MariaDB {settings['host']}:{settings['port']}/{settings['database']}")
    rows_by_table: dict[str, list[tuple]] = {}
    with pymysql.connect(**settings, charset='utf8mb4', connect_timeout=5) as db, db.cursor() as cur:
        cur.execute("SHOW TABLES LIKE 'ai\\_vectors\\_%'")
        tables = [name for (name,) in cur.fetchall() if re.fullmatch(r'ai_vectors_\d+', name)]
        skipped = 0
        for table in tables:
            if table != f'ai_vectors_{VECTOR_DIMS}':
                cur.execute(f'SELECT COUNT(*) FROM {table}')
                skipped += cur.fetchone()[0]
                continue
            cur.execute(f'SELECT namespace, vector_id, kind, project_id, session_id, model_id, VEC_ToText(embedding), '
                        f'metadata FROM {table} ORDER BY id')
            for namespace, vector_id, kind, project_id, session_id, model_id, vector_text, metadata in cur.fetchall():
                rows_by_table.setdefault(_vector_target(namespace, kind), []).append(
                    _vector_row(namespace, vector_id, project_id, session_id, model_id, json.loads(vector_text), metadata))
    _write_vectors(conn, schema, apply, rows_by_table, skipped, 'MariaDB ai_vectors')


def main(argv: list[str] | None = None) -> int:
    env = os.environ.get
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dsn', default=env('PTSSAM_PG_DSN', ''))
    parser.add_argument('--schema', default=env('PTSSAM_PG_SCHEMA', '') or 'ai')
    parser.add_argument('--lab-db', default=env('PTSSAM_LAB_DB_PATH', '~/.local/share/ptssam/ai-lab.sqlite3'))
    parser.add_argument('--job-db', default=env('PTSSAM_JOB_DB_PATH', '~/.local/share/ptssam/document-jobs.sqlite3'))
    parser.add_argument('--eval-db', default=env('PTSSAM_EVAL_SQLITE_PATH', ''))
    parser.add_argument('--session-db', default='')
    parser.add_argument('--vector-db', default=env('PTSSAM_VECTOR_DB_PATH', '~/.local/share/ptssam/vectors.sqlite3'))
    parser.add_argument('--skip-sqlite', action='store_true', help='SQLite 원본(lab/job/eval/session/vector)을 건너뛴다')
    parser.add_argument('--mariadb', action='store_true', help='MariaDB ai_vectors_1024 도 옮긴다')
    parser.add_argument('--apply', action='store_true', help='실제로 쓴다(없으면 dry-run)')
    args = parser.parse_args(argv)
    if args.apply and not args.dsn:
        parser.error('--apply 에는 --dsn 또는 PTSSAM_PG_DSN 이 필요합니다.')
    if not re.fullmatch(r'[a-z_][a-z0-9_]{0,62}', args.schema):
        parser.error('--schema 는 소문자 식별자여야 합니다.')

    from src.ai_eval import dbconn
    conn = None
    print(f"{'APPLY' if args.apply else 'DRY-RUN'} → {_masked(args.dsn) if args.dsn else '(PG 연결 없음: 원본 행 수만)'} "
          f'schema={args.schema}')
    if args.dsn:
        import psycopg
        conn = psycopg.connect(args.dsn, autocommit=True, connect_timeout=5)
        if args.apply:
            conn.execute(dbconn.migration_sql(args.schema))
            print('037 스키마 적용(멱등) 완료')
        elif not conn.execute('SELECT 1 FROM pg_namespace WHERE nspname=%s', (args.schema,)).fetchone():
            print(f'스키마 {args.schema} 가 아직 없습니다(--apply 때 만든다). 원본 행 수만 보여 준다.')
            conn.close()
            conn = None
    order = _table_order()
    try:
        if not args.skip_sqlite:
            for label, raw in (('lab', args.lab_db), ('job', args.job_db), ('eval', args.eval_db),
                               ('session', args.session_db)):
                if not raw:
                    continue
                path = Path(raw).expanduser()
                print(f'[{label}] {path}')
                if not path.exists():
                    print('  - 파일 없음, 건너뜀')
                    continue
                copy_sqlite(path, conn, args.schema, args.apply, order)
            vector_path = Path(args.vector_db).expanduser()
            print(f'[vectors] {vector_path}')
            if vector_path.exists():
                copy_sqlite_vectors(vector_path, conn, args.schema, args.apply)
            else:
                print('  - 파일 없음, 건너뜀')
        if args.mariadb:
            print('[mariadb vectors]')
            copy_mariadb_vectors(conn, args.schema, args.apply)
    finally:
        if conn is not None:
            conn.close()
    if not args.apply:
        print('dry-run 이었습니다. 실제로 옮기려면 --apply 를 붙이세요.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
