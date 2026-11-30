"""Bedrock Luna decisions with deterministic eligibility and propagation guards."""
from __future__ import annotations

from typing import Any

from .bedrock_gateway import BedrockStructuredGateway, StructuredModelResult
from .contracts import named_contract
from .question_generation import criterion_parent
from .prompts import ANSWER_JUDGMENT_PROMPT, NEXT_QUESTION_PROMPT, SIMILARITY_DECISION_PROMPT
from .session_policy import (
    AnswerStatus,
    QuestionCandidate,
    QuestionSelection,
    select_next_question,
)


class DecisionWorkflowError(ValueError):
    pass


def _metadata(result: StructuredModelResult, task: str) -> dict[str, Any]:
    return {
        "agent_role": task,
        "model_id": result.model_id,
        "prompt_version": "ptssam-ai-v1.0",
        "latency_ms": result.latency_ms,
        "retry_count": result.retry_count,
        "outcome": "COMPLETED",
    }


class SessionDecisionWorkflow:
    def __init__(self, gateway: BedrockStructuredGateway) -> None:
        self._gateway = gateway

    def judge_answer(
        self,
        *,
        question_id: str,
        criterion_key: str,
        question_text: str,
        answer_transcript: str,
        evidence: list[dict[str, str]],
        term_dictionary: list[str] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if not evidence:
            raise DecisionWorkflowError("Answer judgment requires source evidence")
        payload = {
            "question_id": question_id,
            "criterion_key": criterion_key,
            "question_text": question_text,
            "answer_transcript": answer_transcript,
            "source_evidence": evidence,
        }
        if term_dictionary:
            # 제안 용어 사전(호출한 쪽에서 개수 · 길이 제한). 프롬프트 규칙 5가 이 필드를 쓴다.
            payload["term_dictionary"] = list(term_dictionary)
        result = self._gateway.generate_json(
            task="session_updates",
            schema_name="ptssam_answer_judgment",
            schema=named_contract("answerJudgment"),
            system_prompt=ANSWER_JUDGMENT_PROMPT,
            payload=payload,
        )
        if result.data["criterion_key"] != criterion_key:
            raise DecisionWorkflowError("Answer judgment returned a different criterion_key")
        return result.data, _metadata(result, "ANSWER_JUDGMENT")

    def verify_similarity_candidate(
        self,
        *,
        candidate_question_id: str,
        candidate_criterion_key: str,
        answered_criterion_key: str,
        answer_transcript: str,
        candidate_question_text: str,
        cosine_similarity: float,
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        if cosine_similarity < 0.85:
            return None, None
        result = self._gateway.generate_json(
            task="session_updates",
            schema_name="ptssam_similarity_propagation_decision",
            schema=named_contract("similarityPropagationDecision"),
            system_prompt=SIMILARITY_DECISION_PROMPT,
            payload={
                "candidate_question_id": candidate_question_id,
                "candidate_criterion_key": candidate_criterion_key,
                "answered_criterion_key": answered_criterion_key,
                "candidate_question_text": candidate_question_text,
                "answer_transcript": answer_transcript,
                "cosine_similarity": cosine_similarity,
            },
        )
        decision = result.data
        if decision["candidate_question_id"] != candidate_question_id:
            raise DecisionWorkflowError("Similarity decision returned a different question ID")
        decision["cosine_similarity"] = cosine_similarity
        # Server policy is final: model output cannot waive the retrieval cutoff or
        # propagate an uncertain/different evaluation criterion.
        should_propagate = (
            cosine_similarity >= 0.85
            and decision["semantic_relation"] == "same_criterion"
            # Fine-grained keys differ per question ('상위/세부'); require the same parent criterion,
            # and let the verifier confirm the answer actually covers the candidate's detail.
            and criterion_parent(candidate_criterion_key) == criterion_parent(answered_criterion_key)
        )
        decision["propagate_status"] = bool(should_propagate)
        if not should_propagate and decision["semantic_relation"] == "same_criterion":
            decision["reason"] += " 서버의 기준 키/유사도 조건을 충족하지 않아 상태를 전파하지 않습니다."
        return decision, _metadata(result, "SIMILARITY_VERIFIER")

    def choose_next_question(
        self,
        *,
        candidates: list[QuestionCandidate],
        recent_role_counts: dict[str, int] | None = None,
    ) -> tuple[QuestionSelection, dict[str, Any] | None]:
        deterministic = select_next_question(candidates)
        if deterministic.selected_question_id is None:
            return deterministic, None
        eligible_ids = {
            row.question_id
            for row in candidates
            if row.status != AnswerStatus.COMPLETE
            and not row.asked
            and not row.semantic_duplicate
            and row.has_grounded_evidence
            and row.failed_attempt_count < 2
            and not (row.status == AnswerStatus.UNCLASSIFIED and not row.clarification_possible)
        }
        try:
            result = self._gateway.generate_json(
                task="session_updates",
                schema_name="ptssam_next_question_decision",
                schema=named_contract("nextQuestionDecision"),
                system_prompt=NEXT_QUESTION_PROMPT,
                payload={
                    "candidates": [
                        {
                            "question_id": row.question_id,
                            "criterion_key": row.criterion_key,
                            "status": row.status.value if row.status else "unclassified",
                            "priority": row.priority,
                            "failed_attempt_count": row.failed_attempt_count,
                            "has_grounded_evidence": row.has_grounded_evidence,
                            "clarification_possible": row.clarification_possible,
                            "semantic_duplicate": row.semantic_duplicate,
                            "gap_tags": list(row.gap_tags),
                        }
                        for row in candidates
                    ],
                    "recent_role_counts": recent_role_counts or {},
                    "eligible_question_ids": sorted(eligible_ids),
                },
            )
            proposed_id = result.data["selected_question_id"]
            if proposed_id not in eligible_ids:
                reason = deterministic.why_selected + " Luna 후보가 정책 검증을 통과하지 못해 결정론적 기본 선택을 적용했습니다."
                return QuestionSelection(
                    deterministic.selected_question_id,
                    reason,
                    deterministic.deferred_question_ids,
                ), _metadata(result, "NEXT_QUESTION_SELECTOR")
            return QuestionSelection(
                proposed_id,
                result.data["why_selected"],
                tuple(sorted(set(deterministic.deferred_question_ids) | set(result.data["deferred_question_ids"]))),
            ), _metadata(result, "NEXT_QUESTION_SELECTOR")
        except (ValueError, RuntimeError):
            # A malformed model choice cannot stop a session. Keep the deterministic
            # eligible selection and surface a reason for the decision log.
            return QuestionSelection(
                deterministic.selected_question_id,
                deterministic.why_selected + " Luna 선택을 사용할 수 없어 규칙 기반 선택으로 진행했습니다.",
                deterministic.deferred_question_ids,
            ), None
