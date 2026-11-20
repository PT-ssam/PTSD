"""SQLite queue and callback outbox on the existing persistent job volume."""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS file_jobs (
    kind TEXT NOT NULL, job_id TEXT NOT NULL, request TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'QUEUED', error_code TEXT, artifact_key TEXT,
    callback TEXT, attempts INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL DEFAULT 0,
    PRIMARY KEY(kind, job_id)
);
CREATE INDEX IF NOT EXISTS file_jobs_queue ON file_jobs(kind, status);
CREATE INDEX IF NOT EXISTS file_jobs_outbox ON file_jobs(callback, due);
"""


def path():
    return Path(os.getenv('PTSSAM_JOB_DB_PATH', '~/.local/share/ptssam/document-jobs.sqlite3')).expanduser()


@contextmanager
def connection():
    db = sqlite3.connect(path(), timeout=2)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize():
    path().parent.mkdir(parents=True, exist_ok=True)
    with connection() as db:
        db.executescript(SCHEMA)


def enqueue(kind, request):
    payload = json.dumps(request, sort_keys=True)
    key = (kind, request['jobId'])
    with connection() as db:
        cursor = db.execute('INSERT INTO file_jobs(kind,job_id,request) VALUES(?,?,?) '
                            'ON CONFLICT(kind,job_id) DO NOTHING', (*key, payload))
        row = db.execute('SELECT * FROM file_jobs WHERE kind=? AND job_id=?', key).fetchone()
        return row, cursor.rowcount == 0, row['request'] != payload


def read(kind, job_id):
    with connection() as db:
        return db.execute('SELECT * FROM file_jobs WHERE kind=? AND job_id=?', (kind, job_id)).fetchone()


def view(row):
    request = json.loads(row['request'])
    return {'jobId': row['job_id'], 'fileId': request['fileId'], 'projectId': request['projectId'],
            'status': row['status'], 'errorCode': row['error_code'], 'artifactKey': row['artifact_key'],
            'callback': {'status': row['callback'], 'attempts': row['attempts']}}
