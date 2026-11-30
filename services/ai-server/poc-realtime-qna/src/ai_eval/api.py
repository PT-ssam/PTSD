"""Loopback-only local report scoring API for the PT쌤 AI evaluation slice.

Run with:
    uv run uvicorn src.ai_eval.api:app --host 127.0.0.1 --port 8010

This has no authentication and uses a disposable SQLite adapter. It is not a
production product API and must only be bound to loopback with synthetic/public data.
"""
from __future__ import annotations

import os
import ipaddress
import json
from typing import Annotated, Any, Literal

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..evaluation import AuditStatus, FeedbackAudit, cap_audit_revisions
from .reporting import (
    JUDGE_ROLES,
    ExpertFeedbackInput,
    FeedbackStatus,
    JudgeEvaluationInput,
    compose_item_report,
)
from .sqlite_store import IdempotencyConflict, LocalEvaluationStore

Role = Literal["BIZ", "TEC", "OPS", "QSS", "PRF"]
SourceType = Literal["RFP", "PROPOSAL", "EXPECTED_QA", "PRESENTATION"]


class EvidenceRefBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(min_length=1, max_length=128)
    source_type: SourceType
    locator: str = Field(min_length=1, max_length=256)
    quote: str = Field(min_length=1, max_length=8000)


class JudgeScoreBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    judge_id: str = Field(min_length=1, max_length=64)
    role: Role
    score: int = Field(strict=True, ge=0, le=100)
    rationale: str = Field(min_length=1, max_length=12000)
    evidence_refs: list[EvidenceRefBody] = Field(default_factory=list, max_length=50)


class ExpertFeedbackBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    judge_id: str = Field(min_length=1, max_length=64)
    role: Role
    feedback: str = Field(min_length=1, max_length=16000)
    claims: list[str] = Field(default_factory=list, max_length=50)
    evidence_refs: list[EvidenceRefBody] = Field(default_factory=list, max_length=50)
    audit_status: FeedbackStatus
    audit_reason: str | None = None
    revision_count: int = Field(default=0, ge=0, le=2)


class ItemReportBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: str = Field(min_length=1, max_length=128)
    criterion_key: str = Field(min_length=1, max_length=150)
    expert_roles: list[Role] = Field(max_length=5)
    judge_scores: list[JudgeScoreBody] = Field(min_length=5, max_length=5)
    expert_feedback: list[ExpertFeedbackBody] = Field(max_length=5)

    @model_validator(mode="after")
    def validate_judges_and_feedback(self) -> "ItemReportBody":
        if not self.question_id.strip() or not self.criterion_key.strip():
            raise ValueError("question_id and criterion_key must not be whitespace-only")
        roles = [judge.role for judge in self.judge_scores]
        judge_ids = [judge.judge_id for judge in self.judge_scores]
        if len(set(roles)) != 5 or set(roles) != set(JUDGE_ROLES):
            raise ValueError("judge_scores must contain one score for each of BIZ, TEC, OPS, QSS, PRF")
        if len(set(judge_ids)) != 5:
            raise ValueError("judge_id values must be unique")
        if any(not judge.rationale.strip() for judge in self.judge_scores):
            raise ValueError("judge rationale must not be whitespace-only")
        if len(set(self.expert_roles)) != len(self.expert_roles):
            raise ValueError("expert_roles must not contain duplicates")
        feedback_roles = [item.role for item in self.expert_feedback]
        if set(feedback_roles) != set(self.expert_roles) or len(feedback_roles) != len(self.expert_roles):
            raise ValueError("expert_feedback must contain exactly one row for every expert role")
        judge_for_role = {judge.role: judge.judge_id for judge in self.judge_scores}
        for item in self.expert_feedback:
            if not item.feedback.strip():
                raise ValueError("expert feedback must not be whitespace-only")
            if item.judge_id != judge_for_role[item.role]:
                raise ValueError("expert feedback must match the session judge assigned to its role")
            audit = FeedbackAudit(
                status=AuditStatus(item.audit_status.value),
                reason=item.audit_reason or "",
                revision_number=item.revision_count,
            )
            capped = cap_audit_revisions(audit)
            if capped.status == AuditStatus.HUMAN_REVIEW:
                item.audit_status = FeedbackStatus.HUMAN_REVIEW
                item.audit_reason = capped.reason
            if item.audit_status in (FeedbackStatus.REWRITE, FeedbackStatus.HUMAN_REVIEW) and not item.audit_reason:
                raise ValueError("audit_reason is required for REWRITE or HUMAN_REVIEW")
        return self


class SessionJudgeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    judge_id: str = Field(min_length=1, max_length=64)
    role: Role


class EvaluateItemBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: str = Field(min_length=1, max_length=128)
    question_text: str = Field(min_length=1, max_length=8000)
    criterion_key: str = Field(min_length=1, max_length=150)
    answer_transcript: str = Field(min_length=1, max_length=30000)
    expert_roles: list[Role] = Field(max_length=5)
    session_judges: list[SessionJudgeBody] = Field(min_length=5, max_length=5)
    common_rubric: dict[str, Any]
    source_evidence: list[EvidenceRefBody] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_evaluation_input(self) -> "EvaluateItemBody":
        if not self.question_id.strip() or not self.question_text.strip() or not self.criterion_key.strip():
            raise ValueError("question, criterion, and identifiers must not be whitespace-only")
        if not self.answer_transcript.strip():
            raise ValueError("answer_transcript must not be whitespace-only")
        if not self.common_rubric:
            raise ValueError("common_rubric must not be empty")
        if len(json.dumps(self.common_rubric, ensure_ascii=False).encode("utf-8")) > 100_000:
            raise ValueError("common_rubric must be at most 100 KB")
        judge_roles = [judge.role for judge in self.session_judges]
        if len(set(judge_roles)) != 5 or set(judge_roles) != set(JUDGE_ROLES):
            raise ValueError("session_judges must contain one judge for each of the five roles")
        if len({judge.judge_id for judge in self.session_judges}) != 5:
            raise ValueError("session judge IDs must be unique")
        if len(set(self.expert_roles)) != len(self.expert_roles):
            raise ValueError("expert_roles must not contain duplicates")
        if any(not evidence.quote.strip() for evidence in self.source_evidence):
            raise ValueError("source evidence quote must not be whitespace-only")
        return self


class InitialQuestionGenerationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_question: str = Field(min_length=1, max_length=8000)
    expected_answer: str | None = Field(default=None, max_length=30000)
    source_evidence: list[EvidenceRefBody] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_text(self) -> "InitialQuestionGenerationBody":
        if not self.expected_question.strip():
            raise ValueError("expected_question must not be whitespace-only")
        if self.expected_answer is not None and not self.expected_answer.strip():
            raise ValueError("expected_answer must be omitted or contain non-whitespace text")
        return self


class DynamicQuestionGenerationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criterion_key: str = Field(min_length=1, max_length=150)
    current_question: str = Field(min_length=1, max_length=8000)
    answer_transcript: str = Field(min_length=1, max_length=30000)
    missing_points: list[str] = Field(min_length=1, max_length=50)
    already_asked_questions: list[str] = Field(default_factory=list, max_length=2000)
    source_evidence: list[EvidenceRefBody] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def validate_text(self) -> "DynamicQuestionGenerationBody":
        if not self.criterion_key.strip() or not self.current_question.strip() or not self.answer_transcript.strip():
            raise ValueError("criterion, current question, and transcript must not be whitespace-only")
        if any(not point.strip() for point in self.missing_points):
            raise ValueError("missing_points must not contain whitespace-only values")
        if any(not question.strip() for question in self.already_asked_questions):
            raise ValueError("already_asked_questions must not contain whitespace-only values")
        return self


class AnswerJudgmentBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    criterion_key: str = Field(min_length=1, max_length=150)
    question_text: str = Field(min_length=1, max_length=8000)
    answer_transcript: str = Field(min_length=1, max_length=30000)
    source_evidence: list[EvidenceRefBody] = Field(min_length=1, max_length=50)
    attempt_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_text(self) -> "AnswerJudgmentBody":
        if not self.criterion_key.strip() or not self.question_text.strip() or not self.answer_transcript.strip():
            raise ValueError("criterion, question, and transcript must not be whitespace-only")
        return self


class SimilarityCandidateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidate_question_id: str = Field(min_length=1, max_length=128)
    candidate_criterion_key: str = Field(min_length=1, max_length=150)
    candidate_question_text: str = Field(min_length=1, max_length=8000)
    cosine_similarity: float = Field(ge=-1, le=1)


class SimilarityVerificationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answered_criterion_key: str = Field(min_length=1, max_length=150)
    answer_transcript: str = Field(min_length=1, max_length=30000)
    candidates: list[SimilarityCandidateBody] = Field(default_factory=list, max_length=100)


class QuestionCandidateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: str = Field(min_length=1, max_length=128)
    criterion_key: str = Field(min_length=1, max_length=150)
    status: Literal["complete", "incomplete", "unclassified"] | None = None
    priority: int = Field(ge=1, le=5)
    failed_attempt_count: int = Field(ge=0, le=2)
    has_grounded_evidence: bool
    clarification_possible: bool = True
    semantic_duplicate: bool = False
    asked: bool = False
    gap_tags: list[str] = Field(default_factory=list, max_length=30)


class NextQuestionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    candidates: list[QuestionCandidateBody] = Field(max_length=2000)
    recent_role_counts: dict[str, int] = Field(default_factory=dict, max_length=5)


class StoredQuestionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    criterion_key: str = Field(min_length=1, max_length=150)
    question_text: str = Field(min_length=1, max_length=8000)


class StoredAttemptBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    attempt_id: str = Field(min_length=1, max_length=128)
    input_quality: Literal["VALID_TRANSCRIPT", "LOW_CONFIDENCE_STT", "STT_FAILURE", "NO_RESPONSE"]
    transcript: str | None = Field(default=None, max_length=30000)
    judgment: dict[str, Any] | None = None


def create_app(store: LocalEvaluationStore | None = None) -> FastAPI:
    app = FastAPI(
        title="PT쌤 AI Evaluation Local MVP",
        version="0.1.0",
        description="Loopback-only AI evaluation development slice; no authentication or production data integration.",
    )
    evaluation_store = store or LocalEvaluationStore()
    from .session_store import SessionStore
    session_store = SessionStore(evaluation_store.path)

    @app.middleware("http")
    async def require_loopback_client(request, call_next):
        client_host = request.client.host if request.client else ""
        try:
            is_loopback = ipaddress.ip_address(client_host).is_loopback
        except ValueError:
            is_loopback = client_host == "testclient"
        if not is_loopback:
            return JSONResponse({"detail": "This development API accepts loopback connections only."}, status_code=403)
        return await call_next(request)

    @app.get("/health")
    def health() -> dict[str, str]:
        try:
            storage_status = "ok" if evaluation_store.ping() else "error"
        except Exception:
            storage_status = "error"
        return {
            "status": "ok" if storage_status == "ok" else "degraded",
            "storage": f"local-sqlite-{storage_status}",
            "scope": "development-only",
        }

    def configured_gateway():
        from .bedrock_gateway import configured_gateway as create_gateway

        return create_gateway()

    @app.put("/api/v1/sessions/{session_id}/state/questions/{question_id}")
    def add_session_question(session_id: str, question_id: str, body: StoredQuestionBody) -> dict:
        import sqlite3
        try:
            session_store.add_question(session_id, question_id, body.criterion_key, body.question_text)
            return {"session_id": session_id, "question_id": question_id}
        except sqlite3.IntegrityError as error:
            raise HTTPException(status_code=409, detail="Question already exists in session") from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.get("/api/v1/sessions/{session_id}/state/questions")
    def list_session_questions(session_id: str) -> dict:
        return {"session_id": session_id, "questions": session_store.list_questions(session_id)}

    @app.post("/api/v1/sessions/{session_id}/state/questions/{question_id}/attempts")
    def record_session_attempt(session_id: str, question_id: str, body: StoredAttemptBody) -> dict:
        try:
            return session_store.record(session_id, question_id, body.attempt_id, body.input_quality, body.transcript, body.judgment)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Question not found") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @app.post("/api/v1/question-pools/{expected_qa_item_id}/generate-initial")
    def generate_initial_questions(expected_qa_item_id: str, body: InitialQuestionGenerationBody) -> dict:
        try:
            from .question_generation import EvidenceExcerpt, QuestionGenerator

            gateway = configured_gateway()
            result = QuestionGenerator(gateway).generate_initial_25(
                expected_qa_item_id=expected_qa_item_id,
                expected_question=body.expected_question,
                expected_answer=body.expected_answer,
                evidence=[
                    EvidenceExcerpt(**item.model_dump(mode="json"))
                    for item in body.source_evidence
                ],
            )
            return {
                "data": result.data,
                "model_run": {
                    "model_id": result.model_id,
                    "prompt_version": "ptssam-ai-v1.0",
                    "latency_ms": result.latency_ms,
                    "retry_count": result.retry_count,
                },
                "persistence": "caller_must_store_and_mark_completed_only_after_exactly_25_are_saved",
            }
        except Exception as error:
            from .bedrock_gateway import GatewayConfigurationError
            from .question_generation import QuestionQualityError

            if isinstance(error, GatewayConfigurationError):
                raise HTTPException(status_code=503, detail=str(error)) from error
            if isinstance(error, (QuestionQualityError, ValueError)):
                raise HTTPException(status_code=422, detail=str(error)) from error
            raise HTTPException(status_code=502, detail="Initial question generation failed") from error

    @app.post("/api/v1/sessions/{session_id}/questions/{question_id}/generate-followups")
    def generate_followups(session_id: str, question_id: str, body: DynamicQuestionGenerationBody) -> dict:
        try:
            from .question_generation import EvidenceExcerpt, QuestionGenerator

            gateway = configured_gateway()
            result = QuestionGenerator(gateway).generate_dynamic_questions(
                criterion_key=body.criterion_key,
                current_question=body.current_question,
                answer_transcript=body.answer_transcript,
                missing_points=body.missing_points,
                evidence=[
                    EvidenceExcerpt(**item.model_dump(mode="json"))
                    for item in body.source_evidence
                ],
                already_asked=body.already_asked_questions,
            )
            if any(not item["question_text"] for item in result.data["questions"]):
                raise ValueError("Generated follow-up contains an empty question")
            return {
                "session_id": session_id,
                "parent_question_id": question_id,
                "data": result.data,
                "model_run": {
                    "model_id": result.model_id,
                    "prompt_version": "ptssam-ai-v1.0",
                    "latency_ms": result.latency_ms,
                    "retry_count": result.retry_count,
                },
                "persistence": "caller_must_store_dynamic_questions;_no_generation_count_cap",
            }
        except Exception as error:
            from .bedrock_gateway import GatewayConfigurationError
            from .question_generation import QuestionQualityError

            if isinstance(error, GatewayConfigurationError):
                raise HTTPException(status_code=503, detail=str(error)) from error
            if isinstance(error, (QuestionQualityError, ValueError)):
                raise HTTPException(status_code=422, detail=str(error)) from error
            raise HTTPException(status_code=502, detail="Dynamic question generation failed") from error

    @app.post("/api/v1/sessions/{session_id}/questions/{question_id}/answers/judge")
    def judge_session_answer(session_id: str, question_id: str, body: AnswerJudgmentBody) -> dict:
        try:
            from .decision_workflow import SessionDecisionWorkflow

            workflow = SessionDecisionWorkflow(configured_gateway())
            judgment, model_run = workflow.judge_answer(
                question_id=question_id,
                criterion_key=body.criterion_key,
                question_text=body.question_text,
                answer_transcript=body.answer_transcript,
                evidence=[item.model_dump(mode="json") for item in body.source_evidence],
            )
            saved_state = None
            if body.attempt_id is not None:
                saved_state = session_store.record(session_id, question_id, body.attempt_id, "VALID_TRANSCRIPT", body.answer_transcript, judgment)
            return {
                "session_id": session_id,
                "judgment": judgment,
                "model_run": model_run,
                "saved_state": saved_state,
                "counter_policy": "the session persistence layer increments only valid incomplete/unclassified answers and real no-response events",
            }
        except Exception as error:
            from .bedrock_gateway import GatewayConfigurationError
            from .decision_workflow import DecisionWorkflowError

            if isinstance(error, GatewayConfigurationError):
                raise HTTPException(status_code=503, detail=str(error)) from error
            if isinstance(error, KeyError):
                raise HTTPException(status_code=404, detail="Question not found") from error
            if isinstance(error, (DecisionWorkflowError, ValueError)):
                raise HTTPException(status_code=422, detail=str(error)) from error
            raise HTTPException(status_code=502, detail="Answer judgment failed") from error

    @app.post("/api/v1/sessions/{session_id}/similarity/verify")
    def verify_similar_questions(session_id: str, body: SimilarityVerificationBody) -> dict:
        from .decision_workflow import SessionDecisionWorkflow

        try:
            eligible = [item for item in body.candidates if item.cosine_similarity >= 0.85]
            if not eligible:
                return {
                    "session_id": session_id,
                    "candidates": [
                        {
                            "candidate_question_id": item.candidate_question_id,
                            "cosine_similarity": item.cosine_similarity,
                            "decision": {
                                "semantic_relation": "below_threshold",
                                "propagate_status": False,
                                "reason": "Cosine similarity is below the 0.85 candidate threshold.",
                            },
                            "model_run": None,
                        }
                        for item in body.candidates
                    ],
                }
            workflow = SessionDecisionWorkflow(configured_gateway())
            decisions = []
            for candidate in body.candidates:
                decision, model_run = workflow.verify_similarity_candidate(
                    candidate_question_id=candidate.candidate_question_id,
                    candidate_criterion_key=candidate.candidate_criterion_key,
                    answered_criterion_key=body.answered_criterion_key,
                    answer_transcript=body.answer_transcript,
                    candidate_question_text=candidate.candidate_question_text,
                    cosine_similarity=candidate.cosine_similarity,
                )
                decisions.append({
                    "candidate_question_id": candidate.candidate_question_id,
                    "cosine_similarity": candidate.cosine_similarity,
                    "decision": decision or {
                        "semantic_relation": "below_threshold",
                        "propagate_status": False,
                        "reason": "Cosine similarity is below the 0.85 candidate threshold.",
                    },
                    "model_run": model_run,
                })
            return {"session_id": session_id, "candidates": decisions}
        except Exception as error:
            from .bedrock_gateway import GatewayConfigurationError
            from .decision_workflow import DecisionWorkflowError

            if isinstance(error, GatewayConfigurationError):
                raise HTTPException(status_code=503, detail=str(error)) from error
            if isinstance(error, (DecisionWorkflowError, ValueError)):
                raise HTTPException(status_code=422, detail=str(error)) from error
            raise HTTPException(status_code=502, detail="Similarity verification failed") from error

    @app.post("/api/v1/sessions/{session_id}/next-question")
    def choose_session_question(
        session_id: str,
        body: NextQuestionBody,
    ) -> dict:
        try:
            from .decision_workflow import SessionDecisionWorkflow
            from .session_policy import AnswerStatus, QuestionCandidate

            saved_questions = {row["question_id"]: row for row in session_store.list_questions(session_id)}
            if saved_questions and any(item.question_id not in saved_questions or item.criterion_key != saved_questions[item.question_id]["criterion_key"] for item in body.candidates):
                raise ValueError("Candidates must match the saved questions and criteria for this session")
            domain_rows = [
                QuestionCandidate(
                    question_id=item.question_id,
                    criterion_key=item.criterion_key,
                    status=AnswerStatus(saved_questions[item.question_id]["status"]) if saved_questions and saved_questions[item.question_id]["status"] else (None if saved_questions else (AnswerStatus(item.status) if item.status else None)),
                    priority=item.priority,
                    failed_attempt_count=saved_questions[item.question_id]["failed_attempt_count"] if saved_questions else item.failed_attempt_count,
                    has_grounded_evidence=item.has_grounded_evidence,
                    clarification_possible=item.clarification_possible,
                    semantic_duplicate=item.semantic_duplicate,
                    asked=item.asked,
                    gap_tags=tuple(item.gap_tags),
                )
                for item in body.candidates
            ]
            try:
                gateway = configured_gateway()
                selection, model_run = SessionDecisionWorkflow(gateway).choose_next_question(
                    candidates=domain_rows,
                    recent_role_counts=body.recent_role_counts,
                )
            except Exception as config_error:
                from .bedrock_gateway import GatewayConfigurationError
                from .session_policy import select_next_question

                if not isinstance(config_error, GatewayConfigurationError):
                    raise
                selection = select_next_question(domain_rows)
                selection = type(selection)(
                    selection.selected_question_id,
                    selection.why_selected + " Bedrock 미설정이라 규칙 기반 선택으로 진행했습니다.",
                    selection.deferred_question_ids,
                )
                model_run = None
            return {
                "session_id": session_id,
                "selected_question_id": selection.selected_question_id,
                "why_selected": selection.why_selected,
                "deferred_question_ids": selection.deferred_question_ids,
                "model_run": model_run,
            }
        except Exception as error:
            if isinstance(error, ValueError):
                raise HTTPException(status_code=422, detail=str(error)) from error
            raise HTTPException(status_code=502, detail="Next question selection failed") from error

    @app.post("/api/v1/reports/{report_id}/items")
    def save_report_item(
        report_id: str,
        body: ItemReportBody,
        idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
    ) -> dict:
        judges = [
            JudgeEvaluationInput(
                judge_id=item.judge_id,
                role=item.role,
                score=item.score,
                rationale=item.rationale,
                evidence_refs=tuple(ref.model_dump(mode="json") for ref in item.evidence_refs),
            )
            for item in body.judge_scores
        ]
        feedback = [
            ExpertFeedbackInput(
                judge_id=item.judge_id,
                role=item.role,
                feedback=item.feedback,
                audit_status=item.audit_status,
                claims=tuple(item.claims),
                evidence_refs=tuple(ref.model_dump(mode="json") for ref in item.evidence_refs),
                audit_reason=item.audit_reason,
                revision_count=item.revision_count,
            )
            for item in body.expert_feedback
        ]
        try:
            composed = compose_item_report(
                question_id=body.question_id,
                expert_roles=body.expert_roles,
                judges=judges,
                feedback=feedback,
            )
            return evaluation_store.save_item_report(
                report_id=report_id,
                criterion_key=body.criterion_key,
                composed=composed,
                judges=judges,
                idempotency_key=idempotency_key,
                request_payload=body.model_dump(mode="json"),
            )
        except IdempotencyConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @app.post("/api/v1/reports/{report_id}/evaluate-item")
    def evaluate_report_item(
        report_id: str,
        body: EvaluateItemBody,
        idempotency_key: Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)],
    ) -> dict:
        if not report_id.strip():
            raise HTTPException(status_code=422, detail="report_id must not be whitespace-only")
        if not idempotency_key.strip():
            raise HTTPException(status_code=422, detail="Idempotency-Key must not be whitespace-only")
        payload = body.model_dump(mode="json")
        try:
            cached = evaluation_store.lookup_idempotency(
                report_id=report_id,
                question_id=body.question_id,
                idempotency_key=idempotency_key,
                request_payload=payload,
            )
        except IdempotencyConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        if cached is not None:
            return cached

        try:
            from .bedrock_gateway import GatewayConfigurationError
            from .evaluation_workflow import EvaluationWorkflow, SessionJudge

            gateway = configured_gateway()
            workflow = EvaluationWorkflow(gateway)
            result = workflow.evaluate_item(
                question_id=body.question_id,
                question_text=body.question_text,
                criterion_key=body.criterion_key,
                answer_transcript=body.answer_transcript,
                expert_roles=list(body.expert_roles),
                judges=[SessionJudge(judge_id=item.judge_id, role=item.role) for item in body.session_judges],
                rubric=body.common_rubric,
                evidence=[item.model_dump(mode="json") for item in body.source_evidence],
            )
            return evaluation_store.save_item_report(
                report_id=report_id,
                criterion_key=body.criterion_key,
                composed=result.item_report,
                judges=list(result.judge_evaluations),
                idempotency_key=idempotency_key,
                request_payload=payload,
                model_runs=list(result.model_runs),
            )
        except GatewayConfigurationError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        except IdempotencyConflict as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        except RuntimeError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error

    @app.get("/api/v1/reports/{report_id}/items")
    def get_report_items(report_id: str) -> dict:
        return {"report_id": report_id, "items": evaluation_store.list_report_items(report_id)}

    @app.get("/api/v1/reports/{report_id}/items/{question_id}")
    def get_report_item(report_id: str, question_id: str) -> dict:
        try:
            return evaluation_store.get_item_report(report_id, question_id)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="report item not found") from error

    return app


if os.environ.get("PTSSAM_EVAL_ENABLE_LOCAL_API", "0") == "1":
    app = create_app()
else:
    app = FastAPI(title="PT쌤 AI Evaluation Local MVP (disabled)")
