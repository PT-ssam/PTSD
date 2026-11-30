"""Local durable session state; production ownership and storage remain backend concerns."""
from __future__ import annotations

import json
import sqlite3
from . import dbconn
from pathlib import Path


class SessionStore:
    def __init__(self, path: str | Path):
        self.path = str(path)
        with self.connect() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS session_questions_v1 (
              session_id TEXT NOT NULL, question_id TEXT NOT NULL, criterion_key TEXT NOT NULL,
              question_text TEXT NOT NULL, status TEXT, PRIMARY KEY(session_id, question_id));
            CREATE TABLE IF NOT EXISTS session_attempts_v1 (
              session_id TEXT NOT NULL, attempt_id TEXT NOT NULL, question_id TEXT NOT NULL,
              criterion_key TEXT NOT NULL, input_quality TEXT NOT NULL, status TEXT,
              transcript TEXT, judgment_json TEXT, counted INTEGER NOT NULL,
              PRIMARY KEY(session_id, attempt_id));
            ''')

    def connect(self):
        db = dbconn.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def add_question(self, session_id: str, question_id: str, criterion_key: str, question_text: str):
        if any(not x.strip() for x in (session_id, question_id, criterion_key, question_text)):
            raise ValueError('Question identifiers and text must be nonempty')
        with self.connect() as db:
            db.execute('INSERT INTO session_questions_v1 VALUES (?, ?, ?, ?, NULL)',
                       (session_id, question_id, criterion_key, question_text))

    def record(self, session_id: str, question_id: str, attempt_id: str, input_quality: str,
               transcript: str | None, judgment: dict | None):
        if not attempt_id.strip():
            raise ValueError('attempt_id is required')
        if input_quality not in {'VALID_TRANSCRIPT', 'LOW_CONFIDENCE_STT', 'STT_FAILURE', 'NO_RESPONSE'}:
            raise ValueError('Invalid input quality')
        status = judgment.get('status') if judgment else None
        if input_quality == 'VALID_TRANSCRIPT':
            if not transcript or not transcript.strip() or status not in {'complete','incomplete','unclassified'}:
                raise ValueError('Valid transcript requires text and a judgment')
        elif judgment is not None:
            raise ValueError('Only valid transcripts may have judgments')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            question = db.execute('SELECT * FROM session_questions_v1 WHERE session_id=? AND question_id=?', (session_id, question_id)).fetchone()
            if not question:
                raise KeyError(question_id)
            if judgment and judgment.get('criterion_key') != question['criterion_key']:
                raise ValueError('Judgment criterion does not match question')
            existing = db.execute('SELECT * FROM session_attempts_v1 WHERE session_id=? AND attempt_id=?', (session_id, attempt_id)).fetchone()
            encoded = json.dumps(judgment, ensure_ascii=False, sort_keys=True) if judgment else None
            if existing:
                if (existing['question_id'], existing['input_quality'], existing['transcript'], existing['judgment_json']) != (question_id, input_quality, transcript, encoded):
                    raise ValueError('Attempt ID already used for different data')
            else:
                count = db.execute('SELECT COALESCE(SUM(counted),0) FROM session_attempts_v1 WHERE session_id=? AND criterion_key=?', (session_id, question['criterion_key'])).fetchone()[0]
                if count >= 2 and input_quality not in {'LOW_CONFIDENCE_STT', 'STT_FAILURE'}:
                    raise ValueError('Criterion blocked for this session after two failures')
                counted = input_quality == 'NO_RESPONSE' or (input_quality == 'VALID_TRANSCRIPT' and status in {'incomplete','unclassified'})
                db.execute('INSERT INTO session_attempts_v1 VALUES (?,?,?,?,?,?,?,?,?)', (session_id, attempt_id, question_id, question['criterion_key'], input_quality, status, transcript, encoded, int(counted)))
                if status:
                    db.execute('UPDATE session_questions_v1 SET status=? WHERE session_id=? AND question_id=?', (status, session_id, question_id))
            count = db.execute('SELECT COALESCE(SUM(counted),0) FROM session_attempts_v1 WHERE session_id=? AND criterion_key=?', (session_id, question['criterion_key'])).fetchone()[0]
            return {'session_id': session_id, 'question_id': question_id, 'criterion_key': question['criterion_key'], 'failed_attempt_count': count, 'related_questions_blocked': count >= 2, 'counted': bool(existing['counted']) if existing else bool(counted)}

    def list_questions(self, session_id: str):
        with self.connect() as db:
            rows = db.execute('''SELECT q.*, (SELECT COALESCE(SUM(a.counted),0) FROM session_attempts_v1 a WHERE a.session_id=q.session_id AND a.criterion_key=q.criterion_key) AS failed_attempt_count FROM session_questions_v1 q WHERE q.session_id=? ORDER BY q.question_id''', (session_id,)).fetchall()
            return [dict(row) for row in rows]
