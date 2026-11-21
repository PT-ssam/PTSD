"""Server-side composition of item scores and required domain feedback."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Iterable

from ..evaluation import JudgeScore, ItemScoreResult, aggregate_item_scores

JUDGE_ROLES = ("BIZ", "TEC", "OPS", "QSS", "PRF")


class FeedbackStatus(StrEnum):
    PENDING = "PENDING"
    PASS = "PASS"
    REWRITE = "REWRITE"
    HUMAN_REVIEW = "HUMAN_REVIEW"


@dataclass(frozen=True)
class JudgeEvaluationInput:
    judge_id: str
    role: str
    score: int
    rationale: str
    evidence_refs: tuple[dict[str, str], ...] = ()


@dataclass(frozen=True)
class ExpertFeedbackInput:
    judge_id: str
    role: str
    feedback: str
    audit_status: FeedbackStatus
    claims: tuple[str, ...] = ()
    evidence_refs: tuple[dict[str, str], ...] = ()
    audit_reason: str | None = None
    revision_count: int = 0


@dataclass(frozen=True)
class ItemReport:
    question_id: str
    score_result: ItemScoreResult
    expert_feedback: tuple[ExpertFeedbackInput, ...]
    report_ready: bool
    requires_human_review: bool


def compose_item_report(
    *,
    question_id: str,
    expert_roles: Iterable[str],
    judges: Iterable[JudgeEvaluationInput],
    feedback: Iterable[ExpertFeedbackInput],
) -> ItemReport:
    """Derive expertise from trusted role metadata; never let a model flag experts."""
    roles = tuple(sorted(set(expert_roles)))
    unknown_roles = set(roles) - set(JUDGE_ROLES)
    if unknown_roles:
        raise ValueError(f"Unknown expert roles: {sorted(unknown_roles)}")
    judge_rows = tuple(judges)
    if len(judge_rows) != 5 or {row.role for row in judge_rows} != set(JUDGE_ROLES):
        raise ValueError("Each item requires exactly one score from all five judge roles.")
    if len({row.judge_id for row in judge_rows}) != 5:
        raise ValueError("judge_id values must be unique per item.")
    scores = [
        JudgeScore(
            judge_id=row.judge_id,
            score=row.score,
            is_domain_expert=row.role in roles,
        )
        for row in judge_rows
    ]
    result = aggregate_item_scores(scores)

    feedback_rows = tuple(feedback)
    if {row.role for row in feedback_rows} != set(roles) or len(feedback_rows) != len(roles):
        raise ValueError("Provide exactly one expert feedback row for each expert role on the item.")
    role_to_judge = {row.role: row.judge_id for row in judge_rows}
    for row in feedback_rows:
        if row.judge_id != role_to_judge.get(row.role):
            raise ValueError("Expert feedback must be authored by the session judge assigned to that role.")
        if not 0 <= row.revision_count <= 2:
            raise ValueError("feedback revision_count must be between 0 and 2")
        if row.audit_status == FeedbackStatus.REWRITE and row.revision_count >= 2:
            raise ValueError("REWRITE cannot remain after the two-revision limit; use HUMAN_REVIEW")

    ready = all(row.audit_status == FeedbackStatus.PASS for row in feedback_rows)
    human_review = any(row.audit_status == FeedbackStatus.HUMAN_REVIEW for row in feedback_rows)
    return ItemReport(
        question_id=question_id,
        score_result=result,
        expert_feedback=feedback_rows,
        report_ready=ready,
        requires_human_review=human_review,
    )
