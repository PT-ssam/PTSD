"""Deterministic session rules around answer failures and next-question choice.

These rules are guardrails around the Luna decision agent. They do not call a model.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Iterable


class AnswerStatus(StrEnum):
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"
    UNCLASSIFIED = "unclassified"


class InputQuality(StrEnum):
    VALID_TRANSCRIPT = "VALID_TRANSCRIPT"
    LOW_CONFIDENCE_STT = "LOW_CONFIDENCE_STT"
    STT_FAILURE = "STT_FAILURE"
    NO_RESPONSE = "NO_RESPONSE"


@dataclass(frozen=True)
class FailureUpdate:
    criterion_key: str
    failed_attempt_count: int
    counted: bool
    related_questions_blocked: bool
    retry_transcription: bool
    reason: str


@dataclass
class SessionFailureBudget:
    """Tracks failed answers for one session only; instantiate anew per session."""

    max_failures: int = 2
    _counts: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.max_failures != 2:
            raise ValueError("v1 policy fixes the per-criterion session limit at two failures")

    def count_for(self, criterion_key: str) -> int:
        return self._counts.get(criterion_key, 0)

    def record(
        self,
        *,
        criterion_key: str,
        input_quality: InputQuality,
        answer_status: AnswerStatus | None = None,
    ) -> FailureUpdate:
        if not criterion_key.strip():
            raise ValueError("criterion_key must not be empty")
        current = self.count_for(criterion_key)
        if input_quality in (InputQuality.STT_FAILURE, InputQuality.LOW_CONFIDENCE_STT):
            return FailureUpdate(
                criterion_key, current, False, current >= self.max_failures, True,
                "STT 재전사가 필요하며 발화 실패 횟수에는 포함하지 않습니다.",
            )
        if input_quality == InputQuality.VALID_TRANSCRIPT and answer_status is None:
            raise ValueError("answer_status is required for a valid transcript")
        if current >= self.max_failures:
            return FailureUpdate(
                criterion_key, current, False, True, False,
                "같은 기준의 두 번 실패 한도에 이미 도달해 이 회차에서는 더 묻지 않습니다.",
            )
        if input_quality == InputQuality.NO_RESPONSE:
            counted = True
            reason = "실제 무응답을 실패 1회로 기록합니다."
        elif answer_status in (AnswerStatus.INCOMPLETE, AnswerStatus.UNCLASSIFIED):
            counted = True
            reason = "유효한 전사에서 incomplete/unclassified 판정을 받아 실패 1회로 기록합니다."
        else:
            return FailureUpdate(
                criterion_key, current, False, current >= self.max_failures, False,
                "complete 답변은 실패 횟수에 포함하지 않습니다.",
            )
        updated = min(self.max_failures, current + 1)
        self._counts[criterion_key] = updated
        blocked = updated >= self.max_failures
        if blocked:
            reason += " 두 번째 실패이므로 이 회차의 같은 기준 질문을 중단합니다."
        return FailureUpdate(criterion_key, updated, counted, blocked, False, reason)

    def snapshot(self) -> dict[str, int]:
        return dict(self._counts)


@dataclass(frozen=True)
class QuestionCandidate:
    question_id: str
    criterion_key: str
    status: AnswerStatus | None
    priority: int
    failed_attempt_count: int
    has_grounded_evidence: bool
    clarification_possible: bool = True
    semantic_duplicate: bool = False
    asked: bool = False
    gap_tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class QuestionSelection:
    selected_question_id: str | None
    why_selected: str
    deferred_question_ids: tuple[str, ...]


def select_next_question(candidates: Iterable[QuestionCandidate]) -> QuestionSelection:
    """Choose a reproducible v1 next question; Luna can propose, this policy guards it."""
    rows = tuple(candidates)
    if any(not row.question_id or not row.criterion_key for row in rows):
        raise ValueError("each candidate needs a question_id and criterion_key")
    ids = [row.question_id for row in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("question_id values must be unique")

    eligible: list[QuestionCandidate] = []
    deferred: list[str] = []
    for row in rows:
        if row.status == AnswerStatus.COMPLETE or row.asked or row.semantic_duplicate:
            deferred.append(row.question_id)
            continue
        if not row.has_grounded_evidence or row.failed_attempt_count >= 2:
            deferred.append(row.question_id)
            continue
        if row.status == AnswerStatus.UNCLASSIFIED and not row.clarification_possible:
            deferred.append(row.question_id)
            continue
        if not 1 <= row.priority <= 5 or not 0 <= row.failed_attempt_count <= 2:
            raise ValueError("priority must be 1..5 and failed_attempt_count must be 0..2")
        eligible.append(row)

    if not eligible:
        return QuestionSelection(None, "질문할 수 있는 근거 기반 미해결 문항이 없습니다.", tuple(sorted(deferred)))

    def rank(row: QuestionCandidate) -> tuple[int, int, int, int, str]:
        # incomplete before unclassified; last permitted clarifying attempt first;
        # then importance (1 is highest), evidence-gap type, stable ID tie break.
        status_rank = 0 if row.status == AnswerStatus.INCOMPLETE else 1
        final_attempt_rank = 0 if row.failed_attempt_count == 1 else 1
        gap_rank = 0 if any(tag in {"UNSUPPORTED_CLAIM", "EXECUTION_GAP", "RISK_GAP"} for tag in row.gap_tags) else 1
        return status_rank, final_attempt_rank, row.priority, gap_rank, row.question_id

    chosen = min(eligible, key=rank)
    reason = (
        f"기준 {chosen.criterion_key}: {chosen.status or '미응답'} 미해결 항목이며, "
        f"근거가 확인됐고 우선순위 {chosen.priority}/5입니다."
    )
    if chosen.failed_attempt_count == 1:
        reason += " 같은 기준의 마지막 허용 확인 기회이므로 먼저 묻습니다."
    if chosen.gap_tags:
        reason += f" 확인할 공백: {', '.join(chosen.gap_tags)}."
    return QuestionSelection(chosen.question_id, reason, tuple(sorted(deferred)))
