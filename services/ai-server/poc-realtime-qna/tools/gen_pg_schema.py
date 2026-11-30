"""AI 저장소 코드의 DDL로 migrations/postgres/037_ai_schema.sql 을 다시 만든다.

저장소 모듈은 각자 CREATE TABLE IF NOT EXISTS(SQLite 문법)를 갖고 있다. 이 스크립트는
  1) 빈 임시 스키마에서 모든 저장소의 DDL을 dbconn 변환기로 실제 실행하고(ALTER로 더하는 컬럼까지),
  2) 카탈로그를 읽어 테이블마다 CREATE TABLE IF NOT EXISTS ai.<table>(...) 한 문장(컬럼·제약 포함)과 인덱스로 정리하고,
  3) pgvector 테이블(ai.question_vectors, ai.lab_document_vectors)을 덧붙여 037 파일을 쓴다.
저장소의 DDL을 바꾸면 이 스크립트를 다시 돌리고, tests/test_pg_schema.py 가 037과 코드 DDL이 같은지 확인한다.

    PTSSAM_PG_DSN=postgresql://postgres:test@127.0.0.1:55433/postgres uv run --no-sync python tools/gen_pg_schema.py
    (--check: 파일을 쓰지 않고 현재 파일과 다르면 종료 코드 1)
"""
from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUTPUT = ROOT / 'migrations' / 'postgres' / '037_ai_schema.sql'
HEADER = '''-- PT쌤 AI 저장소 스키마 (`ai`) — 마이그레이션 037. 036(public.project_file_chunks) 다음 번호.
-- 생성: poc-realtime-qna/tools/gen_pg_schema.py (손으로 고치지 말고 저장소 DDL을 고친 뒤 다시 생성한다).
-- 멱등: 여러 번 돌려도 된다(CREATE … IF NOT EXISTS). BE는 public, AI는 ai 스키마만 쓴다.
-- AI 서비스는 PTSSAM_DB_BACKEND=postgres + PTSSAM_PG_DSN 으로 이 테이블을 쓴다.
--   PTSSAM_PG_ENSURE_SCHEMA=1(기본)이면 AI가 처음 연결할 때 이 파일을 스스로 적용한다.
-- 시간 컬럼은 SQLite 저장소와 같은 TEXT(UTC 'YYYY-MM-DD HH:MM:SS' 또는 ISO 문자열)다. JSON은 *_json TEXT.
-- rowid 컬럼: SQLite 의 ORDER BY rowid(넣은 순서)를 그대로 쓰려고 둔 숨은 순번(코드의 SELECT * 결과에서는 빠진다).
-- ai.document_chunks 는 만들지 않는다(근거 청크는 BE public.project_file_chunks, PTSSAM_EVIDENCE_SOURCE=be).
--   문서 작업 청크 목록(document_jobs.py)은 ai.document_job_chunks 로 이름을 바꿔 둔다.

CREATE SCHEMA IF NOT EXISTS ai;
'''


def build_temp_schema(dsn: str, schema: str) -> None:
    from src.ai_eval import dbconn
    dbconn.configure(backend='postgres', dsn=dsn, schema=schema, schema_per_path=False, ensure_schema=False)
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        conn.execute(f'CREATE SCHEMA "{schema}"')
    with tempfile.TemporaryDirectory() as tmp:
        os.environ['PTSSAM_LAB_DB_PATH'] = f'{tmp}/lab.sqlite3'
        os.environ['PTSSAM_JOB_DB_PATH'] = f'{tmp}/jobs.sqlite3'
        from src.ai_eval import (account, ai_log, be_initial_drafts, be_jobs, be_registry, doc_store, document_jobs,
                                 evaluation_jobs, jobs, judge_panels, judge_presets, lab_auth, lab_store, practice_quiz,
                                 question_feedback, schedules, term_dictionary)
        from src.ai_eval.session_store import SessionStore
        from src.ai_eval.sqlite_store import LocalEvaluationStore
        openers = [lab_store._connect, lab_auth._db, account._db, ai_log.connect, be_registry._db, be_jobs._db,
                   be_initial_drafts._ddb, evaluation_jobs._db, doc_store._db, jobs.JobStore()._connect, judge_panels._db,
                   judge_presets._db, practice_quiz._db, question_feedback._db, schedules._db, term_dictionary._db]
        for opener in openers:
            result = opener()
            if hasattr(result, '__enter__') and not hasattr(result, 'execute'):
                with result:
                    pass
            else:
                result.commit()
                result.close()
        with document_jobs._db():
            pass
        SessionStore(f'{tmp}/sessions.sqlite3')
        LocalEvaluationStore(f'{tmp}/eval.sqlite3')
    dbconn.close_pool()


def render(dsn: str, schema: str) -> str:
    import psycopg
    from src.ai_eval import pg_vector_store
    with psycopg.connect(dsn) as conn:
        tables = [row[0] for row in conn.execute(
            "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
            "WHERE n.nspname=%s AND c.relkind='r' ORDER BY c.relname", (schema,))]
        deps = {table: set() for table in tables}
        for table, ref in conn.execute(
                "SELECT c.relname, r.relname FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid "
                "JOIN pg_class r ON r.oid=k.confrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname=%s AND k.contype='f'", (schema,)):
            if ref != table:
                deps[table].add(ref)
        ordered, seen = [], set()

        def visit(table):
            if table in seen:
                return
            seen.add(table)
            for ref in sorted(deps[table]):
                visit(ref)
            ordered.append(table)
        for table in tables:
            visit(table)

        out = [HEADER]
        for table in ordered:
            columns = conn.execute(
                '''SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
                          pg_get_expr(d.adbin, d.adrelid), a.attidentity
                   FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace
                   LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
                   WHERE n.nspname=%s AND c.relname=%s AND a.attnum>0 AND NOT a.attisdropped ORDER BY a.attnum''',
                (schema, table)).fetchall()
            # rowid(숨은 순번)는 맨 끝으로 보낸다(ALTER로 더한 컬럼 뒤). 위치는 코드 동작과 무관하다.
            columns.sort(key=lambda col: col[0] == 'rowid')
            lines = []
            for name, typ, notnull, default, identity in columns:
                line = f'    {name} {typ}'
                if identity == 'a':
                    line += ' GENERATED ALWAYS AS IDENTITY'
                elif identity == 'd':
                    line += ' GENERATED BY DEFAULT AS IDENTITY'
                elif default is not None:
                    line += f' DEFAULT {default}'
                if notnull and not identity:
                    line += ' NOT NULL'
                lines.append(line)
            for name, definition in conn.execute(
                    '''SELECT k.conname, pg_get_constraintdef(k.oid) FROM pg_constraint k
                       JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
                       WHERE n.nspname=%s AND c.relname=%s AND k.contype IN ('p','u','f','c')
                       ORDER BY CASE k.contype WHEN 'p' THEN 0 WHEN 'u' THEN 1 WHEN 'f' THEN 2 ELSE 3 END, k.conname''',
                    (schema, table)):
                lines.append(f'    CONSTRAINT {name} {definition}')
            body = ',\n'.join(lines)
            out.append(f'CREATE TABLE IF NOT EXISTS ai.{table} (\n{body}\n);')
            for (indexdef,) in conn.execute(
                    '''SELECT pg_get_indexdef(i.indexrelid) FROM pg_index i JOIN pg_class c ON c.oid=i.indrelid
                       JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_class ic ON ic.oid=i.indexrelid
                       WHERE n.nspname=%s AND c.relname=%s AND NOT i.indisprimary
                       AND NOT EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid=i.indexrelid)
                       ORDER BY ic.relname''', (schema, table)):
                indexdef = indexdef.replace('CREATE INDEX ', 'CREATE INDEX IF NOT EXISTS ', 1)
                indexdef = indexdef.replace('CREATE UNIQUE INDEX ', 'CREATE UNIQUE INDEX IF NOT EXISTS ', 1)
                out.append(indexdef + ';')
            out.append('')
    text = '\n'.join(out).replace(f'{schema}.', 'ai.').replace(f'"{schema}".', 'ai.')
    vectors = pg_vector_store.table_ddl('ai').replace('"ai".', 'ai.').replace('CREATE SCHEMA IF NOT EXISTS "ai";\n', '')
    text += ('-- 벡터(pgvector, 1024차원, 코사인). 팀 DDL 리뷰 합의: ai.question_vectors. 회차 동적 질문 namespace = q:{roundId}.\n'
             '-- metadata 키: question_id, question_text, criterion_key, item_key, asker, origin.\n'
             '-- ai.lab_document_vectors 는 AI Lab 단독 실행(제안서 업로드 근거)만 쓴다. BE 연동 경로는 비어 있다.\n'
             '-- 인덱스: 정확 검색(D2-1). 프로젝트당 2만 행이 넘으면\n'
             '--   CREATE INDEX ON ai.question_vectors USING hnsw (embedding vector_cosine_ops);\n')
    text += vectors + '\n'
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dsn', default=os.environ.get('PTSSAM_PG_DSN', ''))
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if not args.dsn:
        parser.error('--dsn 또는 PTSSAM_PG_DSN 이 필요합니다(테스트용 빈 DB를 쓰세요).')
    schema = 'ptssam_gen_schema'
    try:
        build_temp_schema(args.dsn, schema)
        text = render(args.dsn, schema)
    finally:
        import psycopg
        with psycopg.connect(args.dsn, autocommit=True) as conn:
            conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    if args.check:
        current = OUTPUT.read_text(encoding='utf-8') if OUTPUT.exists() else ''
        if current != text:
            print(f'{OUTPUT} is out of date; run tools/gen_pg_schema.py')
            return 1
        print('037 is up to date')
        return 0
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(text, encoding='utf-8')
    print(f'wrote {OUTPUT}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
