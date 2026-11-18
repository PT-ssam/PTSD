"""Model orchestration for one reported question, answer, and expert review set."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from ..evaluation import AuditStatus, FeedbackAudit, cap_audit_revisions
from .bedrock_gateway import BedrockStructuredGateway, StructuredModelResult
from .contracts import named_contract
from .persona_registry import PersonaSeed, load_persona_seeds
from .prompts import (
    AUDITOR_PROMPT,
    EXPERT_FEEDBACK_PROMPT,
    PROMPT_VERSION,
    judge_system_prompt,
)
from .reporting import (
    ExpertFeedbackInput,
    FeedbackStatus,
    ItemReport,
    JudgeEvaluationInput,
    compose_item_report,
)


class EvaluationWorkflowError(RuntimeError):
    pass


@dataclass(frozen=True)
class SessionJudge:
    judge_id: str
    role: str


@dataclass(frozen=True)
class EvaluationWorkflowResult:
    item_report: ItemReport
    model_runs: tuple[dict[str, Any], ...]
    judge_evaluations: tuple[JudgeEvaluationInput, ...]


def _allowed_evidence_keys(evidence: list[dict[str, str]]) -> set[tuple[str, str, str, str]]:
    return {
        (item["file_id"], item["source_type"], item["locator"], item["quote"])
        for item in evidence
    }


def _require_grounded_refs(
    references: list[dict[str, str]],
    *,
    allowed_keys: set[tuple[str, str, str, str]],
    context: str,
) -> None:
    for reference in references:
        key = (
            reference["file_id"],
            reference["source_type"],
            reference["locator"],
            reference["quote"],
        )
        if key not in allowed_keys:
            raise EvaluationWorkflowError(f"{context} referenced evidence outside the provided source set")


def _run_summary(result: StructuredModelResult, *, role: str, task: str) -> dict[str, Any]:
    return {
        "agent_role": role,
        "task": task,
        "model_id": result.model_id,
        "prompt_version": PROMPT_VERSION,
        "latency_ms": result.latency_ms,
        "retry_count": result.retry_count,
        "outcome": "COMPLETED",
    }


class EvaluationWorkflow:
    """Scores all five judges, gathers domain comments, and audits/revises them."""

    def __init__(
        self,
        gateway: BedrockStructuredGateway,
        personas: dict[str, PersonaSeed] | None = None,
        *,
        max_workers: int = 5,
    ) -> None:
        self._gateway = gateway
        self._personas = personas or load_persona_seeds()
        self._max_workers = max(1, min(max_workers, 5))

    def _score_one(
        self,
        *,
        judge: SessionJudge,
        question_id: str,
        question_text: str,
        criterion_key: str,
        answer_transcript: str,
        rubric: dict[str, Any],
        evidence: list[dict[str, str]],
    ) -> tuple[JudgeEvaluationInput, dict[str, Any]]:
        persona = self._personas[judge.role]
        response = self._gateway.generate_json(
            task="judge_evaluation",
            schema_name="ptssam_judge_evaluation",
            schema=named_contract("judgeEvaluation"),
            system_prompt=judge_system_prompt(base_prompt=persona.persona_prompt, rubric=rubric),
            payload={
                "judge_id": judge.judge_id,
                "question_id": question_id,
                "judge_role": judge.role,
                "question_text": question_text,
                "criterion_key": criterion_key,
                "answer_transcript": answer_transcript,
                "common_rubric": rubric,
                "source_evidence": evidence,
            },
        )
        result = response.data
        if result["judge_id"] != judge.judge_id or result["question_id"] != question_id:
            raise EvaluationWorkflowError("Judge response IDs do not match the requested session judge and question")
        if not result["evidence_refs"]:
            raise EvaluationWorkflowError(f"Judge {judge.role} returned a score without source evidence")
        _require_grounded_refs(
            result["evidence_refs"],
            allowed_keys=_allowed_evidence_keys(evidence),
            context=f"judge {judge.role}",
        )
        evaluation = JudgeEvaluationInput(
            judge_id=judge.judge_id,
            role=judge.role,
            score=result["score"],
            rationale=result["rationale"],
            evidence_refs=tuple(result["evidence_refs"]),
        )
        return evaluation, _run_summary(response, role=judge.role, task="judge_evaluation")

    def _draft_feedback(
        self,
        *,
        judge: SessionJudge,
        persona: PersonaSeed,
        question_id: str,
        question_text: str,
        criterion_key: str,
        answer_transcript: str,
        rubric: dict[str, Any],
        evidence: list[dict[str, str]],
        rewrite_instructions: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        response = self._gateway.generate_json(
            task="judge_evaluation",
            schema_name="ptssam_expert_feedback",
            schema=named_contract("expertFeedback"),
            system_prompt=(
                f"{EXPERT_FEEDBACK_PROMPT}\n\n전문 심사위원 Persona:\n{persona.persona_prompt}\n"
                f"\n전문 피드백 범위: {persona.expert_feedback_scope}\n"
                f"\n프롬프트 버전: {PROMPT_VERSION}"
            ),
            payload={
                "judge_id": judge.judge_id,
                "question_id": question_id,
                "judge_role": judge.role,
                "question_text": question_text,
                "criterion_key": criterion_key,
                "answer_transcript": answer_transcript,
                "common_rubric": rubric,
                "source_evidence": evidence,
                "rewrite_instructions": rewrite_instructions,
            },
        )
        result = response.data
        if result["judge_id"] != judge.judge_id or result["question_id"] != question_id:
            raise EvaluationWorkflowError("Expert feedback IDs do not match the requested judge and question")
        if not result["evidence_refs"]:
            raise EvaluationWorkflowError(f"Expert feedback {judge.role} has no source evidence")
        _require_grounded_refs(
            result["evidence_refs"],
            allowed_keys=_allowed_evidence_keys(evidence),
            context=f"expert feedback {judge.role}",
        )
        return result, _run_summary(response, role=judge.role, task="expert_feedback")

    def _audit_feedback(
        self,
        *,
        judge: SessionJudge,
        question_id: str,
        feedback: dict[str, Any],
        answer_transcript: str,
        evidence: list[dict[str, str]],
        rubric: dict[str, Any],
        revision_count: int,
        judge_evaluation: JudgeEvaluationInput,
    ) -> tuple[FeedbackAudit, dict[str, Any]]:
        response = self._gateway.generate_json(
            task="feedback_audit",
            schema_name="ptssam_feedback_audit",
            schema=named_contract("feedbackAudit"),
            system_prompt=f"{AUDITOR_PROMPT}\n\n프롬프트 버전: {PROMPT_VERSION}",
            payload={
                "question_id": question_id,
                "question_text": feedback["question_text"],
                "criterion_key": feedback["criterion_key"],
                "answer_transcript": answer_transcript,
                "common_rubric": rubric,
                "judge_score": judge_evaluation.score,
                "judge_score_rationale": judge_evaluation.rationale,
                "feedback_author": {"judge_id": judge.judge_id, "role": judge.role},
                "feedback": feedback["feedback"],
                "claims": feedback["claims"],
                "feedback_evidence_refs": feedback["evidence_refs"],
                "source_evidence": evidence,
                "revision_number": revision_count,
            },
        )
        result = response.data
        if result["revision_number"] != revision_count:
            raise EvaluationWorkflowError("Auditor revision number does not match the requested review round")
        allowed = _allowed_evidence_keys(evidence)
        unsupported = [claim for claim in result["checked_claims"] if not claim["supported"]]
        for claim in result["checked_claims"]:
            _require_grounded_refs(
                claim["evidence_refs"],
                allowed_keys=allowed,
                context="auditor",
            )
        checked_texts = {claim["claim"] for claim in result["checked_claims"]}
        unchecked = [claim for claim in feedback["claims"] if claim not in checked_texts]
        status = AuditStatus(result["status"])
        rewrite_instructions = result.get("rewrite_instructions")
        reason = result["reason"]
        if unsupported or unchecked:
            status = AuditStatus.REWRITE
            issues = []
            if unsupported:
                issues.append("근거가 확인되지 않은 주장: " + ", ".join(item["claim"] for item in unsupported))
            if unchecked:
                issues.append("검수되지 않은 주장: " + ", ".join(unchecked))
            rewrite_instructions = " ".join(issues)
            reason = reason + " " + rewrite_instructions
        audit = cap_audit_revisions(
            FeedbackAudit(
                status=status,
                reason=reason,
                evidence_refs=tuple(
                    ref
                    for claim in result["checked_claims"]
                    for ref in claim["evidence_refs"]
                ),
                rewrite_instructions=rewrite_instructions,
                revision_number=revision_count,
            )
        )
        return audit, _run_summary(response, role="AUDITOR", task="feedback_audit")

    def evaluate_item(
        self,
        *,
        question_id: str,
        question_text: str,
        criterion_key: str,
        answer_transcript: str,
        expert_roles: list[str],
        judges: list[SessionJudge],
        rubric: dict[str, Any],
        evidence: list[dict[str, str]],
    ) -> EvaluationWorkflowResult:
        if not evidence:
            raise EvaluationWorkflowError("Evaluation requires source evidence")
        expected_roles = {"BIZ", "TEC", "OPS", "QSS", "PRF"}
        if len(judges) != 5 or {judge.role for judge in judges} != expected_roles:
            raise EvaluationWorkflowError("Exactly one session judge for each of five roles is required")
        if len({judge.judge_id for judge in judges}) != 5:
            raise EvaluationWorkflowError("Session judge IDs must be unique")
        if not set(expert_roles) <= expected_roles:
            raise EvaluationWorkflowError("Question contains an unknown expert role")
        if len(set(expert_roles)) != len(expert_roles):
            raise EvaluationWorkflowError("Question expert roles must be unique")
        if not answer_transcript.strip():
            raise EvaluationWorkflowError("A non-empty final transcript is required for report evaluation")

        runs: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=self._max_workers, thread_name_prefix="judge-score") as executor:
            futures = [
                executor.submit(
                    self._score_one,
                    judge=judge,
                    question_id=question_id,
                    question_text=question_text,
                    criterion_key=criterion_key,
                    answer_transcript=answer_transcript,
                    rubric=rubric,
                    evidence=evidence,
                )
                for judge in judges
            ]
            scored_pairs = [future.result() for future in futures]
        score_rows = [item[0] for item in scored_pairs]
        runs.extend(item[1] for item in scored_pairs)

        feedback_rows: list[ExpertFeedbackInput] = []
        by_role = {judge.role: judge for judge in judges}
        score_by_judge = {row.judge_id: row for row in score_rows}
        for role in sorted(expert_roles):
            judge = by_role[role]
            persona = self._personas[role]
            draft, draft_run = self._draft_feedback(
                judge=judge,
                persona=persona,
                question_id=question_id,
                question_text=question_text,
                criterion_key=criterion_key,
                answer_transcript=answer_transcript,
                rubric=rubric,
                evidence=evidence,
            )
            runs.append(draft_run)
            current = draft
            revision_count = 0
            final_audit: FeedbackAudit | None = None
            for _ in range(3):
                audit_result, audit_run = self._audit_feedback(
                    judge=judge,
                    question_id=question_id,
                    feedback={
                        **current,
                        "question_text": question_text,
                        "criterion_key": criterion_key,
                    },
                    answer_transcript=answer_transcript,
                    evidence=evidence,
                    rubric=rubric,
                    revision_count=revision_count,
                    judge_evaluation=score_by_judge[judge.judge_id],
                )
                runs.append(audit_run)
                final_audit = audit_result
                if final_audit.status == AuditStatus.PASS:
                    break
                if final_audit.status == AuditStatus.HUMAN_REVIEW:
                    break
                rewrite_result, rewrite_run = self._draft_feedback(
                    judge=judge,
                    persona=persona,
                    question_id=question_id,
                    question_text=question_text,
                    criterion_key=criterion_key,
                    answer_transcript=answer_transcript,
                    rubric=rubric,
                    evidence=evidence,
                    rewrite_instructions=final_audit.rewrite_instructions,
                )
                current = rewrite_result
                runs.append(rewrite_run)
                revision_count += 1

            assert final_audit is not None
            feedback_rows.append(
                ExpertFeedbackInput(
                    judge_id=judge.judge_id,
                    role=role,
                    feedback=current["feedback"],
                    claims=tuple(current["claims"]),
                    evidence_refs=tuple(current["evidence_refs"]),
                    audit_status=FeedbackStatus(final_audit.status.value),
                    audit_reason=final_audit.reason,
                    revision_count=revision_count,
                )
            )

        item_report = compose_item_report(
            question_id=question_id,
            expert_roles=expert_roles,
            judges=score_rows,
            feedback=feedback_rows,
        )
        return EvaluationWorkflowResult(item_report, tuple(runs), tuple(score_rows))
