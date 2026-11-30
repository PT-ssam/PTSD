"""Disposable local persistence for the loopback evaluation vertical slice.

Production PostgreSQL uses migrations/001_ai_evaluation_v1.sql. This SQLite store
is an offline local adapter and never becomes the production schema of record.
"""
from __future__ import annotations

import os
import hashlib
import json
import sqlite3
from . import dbconn
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(tempfile.gettempdir()) / "ptssam-ai-evaluation-poc-v1.sqlite3"


class IdempotencyConflict(ValueError):
    pass


class LocalEvaluationStore:
    def __init__(self, path: str | Path | None = None) -> None:
        configured = path or os.environ.get("PTSSAM_EVAL_SQLITE_PATH") or DEFAULT_DB_PATH
        if str(configured) == ":memory:":
            raise ValueError("The local API opens a connection per request; use a file-backed SQLite path")
        self.path = str(Path(configured).expanduser())
        if self.path != ":memory:":
            Path(self.path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def ping(self) -> bool:
        with self._connect() as connection:
            return connection.execute("SELECT 1").fetchone()[0] == 1

    def _connect(self) -> sqlite3.Connection:
        connection = dbconn.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS item_reports (
                    report_id TEXT NOT NULL,
                    question_id TEXT NOT NULL,
                    criterion_key TEXT NOT NULL,
                    item_score REAL NOT NULL CHECK (item_score BETWEEN 0 AND 100),
                    report_ready INTEGER NOT NULL CHECK (report_ready IN (0, 1)),
                    requires_human_review INTEGER NOT NULL CHECK (requires_human_review IN (0, 1)),
                    model_runs_json TEXT NOT NULL DEFAULT '[]',
                    idempotency_key TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (report_id, question_id)
                );
                CREATE TABLE IF NOT EXISTS item_scores (
                    report_id TEXT NOT NULL,
                    question_id TEXT NOT NULL,
                    judge_id TEXT NOT NULL,
                    score INTEGER NOT NULL CHECK (score BETWEEN 0 AND 100),
                    role TEXT NOT NULL,
                    is_domain_expert INTEGER NOT NULL CHECK (is_domain_expert IN (0, 1)),
                    excluded_from_mean INTEGER NOT NULL CHECK (excluded_from_mean IN (0, 1)),
                    exclusion_reason TEXT,
                    rationale TEXT NOT NULL,
                    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
                    PRIMARY KEY (report_id, question_id, judge_id),
                    FOREIGN KEY (report_id, question_id) REFERENCES item_reports(report_id, question_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS item_feedback (
                    report_id TEXT NOT NULL,
                    question_id TEXT NOT NULL,
                    judge_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    feedback TEXT NOT NULL,
                    claims_json TEXT NOT NULL DEFAULT '[]',
                    evidence_refs_json TEXT NOT NULL DEFAULT '[]',
                    audit_status TEXT NOT NULL CHECK (audit_status IN ('PENDING', 'PASS', 'REWRITE', 'HUMAN_REVIEW')),
                    audit_reason TEXT,
                    revision_count INTEGER NOT NULL CHECK (revision_count BETWEEN 0 AND 2),
                    PRIMARY KEY (report_id, question_id, judge_id),
                    FOREIGN KEY (report_id, question_id) REFERENCES item_reports(report_id, question_id) ON DELETE CASCADE,
                    CHECK (audit_status <> 'REWRITE' OR revision_count < 2)
                );
                CREATE TABLE IF NOT EXISTS idempotency_requests (
                    idempotency_key TEXT PRIMARY KEY,
                    report_id TEXT NOT NULL,
                    question_id TEXT NOT NULL,
                    request_sha256 TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                """
            )

    @staticmethod
    def _request_hash(request_payload: dict[str, Any]) -> str:
        canonical_request = json.dumps(request_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical_request.encode("utf-8")).hexdigest()

    def lookup_idempotency(
        self,
        *,
        report_id: str,
        question_id: str,
        idempotency_key: str,
        request_payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        request_sha256 = self._request_hash(request_payload)
        with self._connect() as connection:
            existing = connection.execute(
                "SELECT report_id, question_id, request_sha256, response_json "
                "FROM idempotency_requests WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        if existing is None:
            return None
        if (
            existing["report_id"] != report_id
            or existing["question_id"] != question_id
            or existing["request_sha256"] != request_sha256
        ):
            raise IdempotencyConflict("Idempotency-Key was already used for a different request")
        return json.loads(existing["response_json"])

    def save_item_report(
        self,
        *,
        report_id: str,
        criterion_key: str,
        composed: Any,
        judges: list[Any],
        idempotency_key: str,
        request_payload: dict[str, Any],
        model_runs: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if not idempotency_key.strip():
            raise ValueError("Idempotency-Key is required")
        if composed.question_id == "" or report_id == "":
            raise ValueError("report_id and question_id must not be empty")

        role_by_id = {judge.judge_id: judge.role for judge in judges}
        request_sha256 = self._request_hash(request_payload)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT report_id, question_id, request_sha256, response_json FROM idempotency_requests WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing:
                if (
                    existing["report_id"] != report_id
                    or existing["question_id"] != composed.question_id
                    or existing["request_sha256"] != request_sha256
                ):
                    raise IdempotencyConflict("Idempotency-Key was already used for a different request")
                return json.loads(existing["response_json"])

            existing_item = connection.execute(
                "SELECT 1 FROM item_reports WHERE report_id = ? AND question_id = ?",
                (report_id, composed.question_id),
            ).fetchone()
            if existing_item:
                raise IdempotencyConflict(
                    "A report item is immutable after finalization; create a new report version to replace it"
                )
            connection.execute(
                """INSERT INTO item_reports
                (report_id, question_id, criterion_key, item_score, report_ready,
                 requires_human_review, model_runs_json, idempotency_key)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    report_id,
                    composed.question_id,
                    criterion_key,
                    composed.score_result.item_score,
                    int(composed.report_ready),
                    int(composed.requires_human_review),
                    json.dumps(model_runs or [], ensure_ascii=False, separators=(",", ":")),
                    idempotency_key,
                ),
            )
            connection.executemany(
                """INSERT INTO item_scores
                (report_id, question_id, judge_id, score, role, is_domain_expert,
                 excluded_from_mean, exclusion_reason, rationale, evidence_refs_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        report_id,
                        composed.question_id,
                        row.judge_id,
                        row.score,
                        role_by_id[row.judge_id],
                        int(row.is_domain_expert),
                        int(row.excluded_from_mean),
                        row.exclusion_reason,
                        next(judge.rationale for judge in judges if judge.judge_id == row.judge_id),
                        json.dumps(
                            next(judge.evidence_refs for judge in judges if judge.judge_id == row.judge_id),
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                    )
                    for row in composed.score_result.dispositions
                ],
            )
            connection.executemany(
                """INSERT INTO item_feedback
                (report_id, question_id, judge_id, role, feedback, claims_json, evidence_refs_json,
                 audit_status, audit_reason, revision_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [
                    (
                        report_id,
                        composed.question_id,
                        item.judge_id,
                        item.role,
                        item.feedback,
                        json.dumps(item.claims, ensure_ascii=False, separators=(",", ":")),
                        json.dumps(item.evidence_refs, ensure_ascii=False, separators=(",", ":")),
                        item.audit_status.value,
                        item.audit_reason,
                        item.revision_count,
                    )
                    for item in composed.expert_feedback
                ],
            )
            saved = self.get_item_report(report_id, composed.question_id, connection=connection)
            connection.execute(
                """INSERT INTO idempotency_requests
                (idempotency_key, report_id, question_id, request_sha256, response_json)
                VALUES (?, ?, ?, ?, ?)""",
                (idempotency_key, report_id, composed.question_id, request_sha256,
                 json.dumps(saved, ensure_ascii=False, separators=(",", ":"))),
            )
        return saved

    def get_item_report(
        self,
        report_id: str,
        question_id: str,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> dict[str, Any]:
        own_connection = connection is None
        connection = connection or self._connect()
        try:
            parent = connection.execute(
                "SELECT * FROM item_reports WHERE report_id = ? AND question_id = ?",
                (report_id, question_id),
            ).fetchone()
            if not parent:
                raise KeyError((report_id, question_id))
            scores = connection.execute(
                "SELECT * FROM item_scores WHERE report_id = ? AND question_id = ? ORDER BY role",
                (report_id, question_id),
            ).fetchall()
            feedback = connection.execute(
                "SELECT * FROM item_feedback WHERE report_id = ? AND question_id = ? ORDER BY role",
                (report_id, question_id),
            ).fetchall()
            return {
                "report_id": parent["report_id"],
                "question_id": parent["question_id"],
                "criterion_key": parent["criterion_key"],
                "item_score": parent["item_score"],
                "report_ready": bool(parent["report_ready"]),
                "requires_human_review": bool(parent["requires_human_review"]),
                "model_runs": json.loads(parent["model_runs_json"]),
                "scores": [dict(row) for row in scores],
                "expert_feedback": [dict(row) for row in feedback],
            }
        finally:
            if own_connection:
                connection.close()

    def list_report_items(self, report_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT question_id FROM item_reports WHERE report_id = ? ORDER BY question_id",
                (report_id,),
            ).fetchall()
            return [self.get_item_report(report_id, row["question_id"], connection=connection) for row in rows]
