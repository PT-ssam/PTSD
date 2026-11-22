"""Grounded initial and dynamic question generation over the shared Bedrock gateway."""
from __future__ import annotations

import logging
import re
import time
import unicodedata
from dataclasses import dataclass
from typing import Any

from .bedrock_gateway import BedrockStructuredGateway, StructuredModelResult
from .contracts import named_contract
from .prompts import (DYNAMIC_QUESTIONS_PROMPT, EVALUATION_ITEMS_PROMPT, EXPECTED_QA_GENERATION_PROMPT, GAP_QUESTIONS_PROMPT,
                      INITIAL_QUESTIONS_PROMPT, INITIAL_QUESTIONS_V2_PROMPT, JUDGE_COMPOSITION_PROMPT,
                      RFP_ALIGNMENT_PROMPT, RFP_REQUIREMENTS_PROMPT)


logger = logging.getLogger('ptssam.questions')


class QuestionQualityError(ValueError):
    pass


class CriterionGranularityError(QuestionQualityError):
    pass


MAX_QUESTIONS_PER_CRITERION = 2
MIN_DISTINCT_CRITERIA = 12


def criterion_parent(criterion_key: str) -> str:
    """'상위 평가기준/세부 확인항목' -> '상위 평가기준'; legacy flat keys are their own parent."""
    return criterion_key.split('/', 1)[0].strip() if '/' in criterion_key else criterion_key.strip()


def _validate_criterion_granularity(batch: dict[str, Any]) -> None:
    # The two-failure stop rule counts per criterion_key, so one key shared by many questions
    # would block all of them after two misses. Require fine-grained '상위/세부' keys.
    counts: dict[str, int] = {}
    for question in batch["questions"]:
        key = question["criterion_key"].strip()
        parent, _, detail = key.partition('/')
        if not parent.strip() or not detail.strip():
            raise CriterionGranularityError(f"criterion_key '{key}' must use the '상위 평가기준/세부 확인항목' form.")
        counts[key] = counts.get(key, 0) + 1
    crowded = [key for key, count in counts.items() if count > MAX_QUESTIONS_PER_CRITERION]
    if crowded:
        raise CriterionGranularityError(
            f"criterion_key shared by more than {MAX_QUESTIONS_PER_CRITERION} questions: {', '.join(crowded[:3])}")
    if len(counts) < MIN_DISTINCT_CRITERIA:
        raise CriterionGranularityError(
            f"only {len(counts)} distinct criterion_key values; at least {MIN_DISTINCT_CRITERIA} are required.")


@dataclass(frozen=True)
class EvidenceExcerpt:
    file_id: str
    source_type: str
    locator: str
    quote: str

    def as_dict(self) -> dict[str, str]:
        return {
            "file_id": self.file_id,
            "source_type": self.source_type,
            "locator": self.locator,
            "quote": self.quote,
        }

    def key(self) -> tuple[str, str, str, str]:
        return self.file_id, self.source_type, self.locator, self.quote


def _normalize_question(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[^\w가-힣]+", "", normalized, flags=re.UNICODE)


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def _evidence_index(allowed_evidence: list[EvidenceExcerpt]) -> dict[tuple[str, str, str], list[EvidenceExcerpt]]:
    by_location: dict[tuple[str, str, str], list[EvidenceExcerpt]] = {}
    for evidence in allowed_evidence:
        by_location.setdefault((evidence.file_id, evidence.source_type, evidence.locator), []).append(evidence)
    return by_location


def _canonical_ref(reference: dict[str, str], by_location) -> dict[str, str] | None:
    """Full source excerpt for a short model quote, or None when the ref is not in the retrieved set."""
    candidates = by_location.get((reference["file_id"], reference["source_type"], reference["locator"]), [])
    snippet = _compact(reference["quote"])
    match = next((item for item in candidates if snippet and snippet in _compact(item.quote)), None)
    return match.as_dict() if match is not None else None


def _validate_grounding_and_uniqueness(
    batch: dict[str, Any],
    allowed_evidence: list[EvidenceExcerpt],
    *,
    drop_extra_ungrounded: bool = False,
) -> None:
    """Reject duplicates and ungrounded refs; rewrite short model quotes to the full source excerpt.

    The model returns only a short verbatim snippet to keep output small. A ref is grounded when its
    file_id/source_type/locator match a retrieved excerpt whose text contains the snippet (whitespace-
    insensitive). The ref is then replaced with that canonical excerpt so downstream data keeps full quotes.
    With drop_extra_ungrounded (V2 batches), an unverifiable ref is dropped when the question keeps at
    least one verified ref; a question with no verified ref still fails the batch.
    """
    by_location = _evidence_index(allowed_evidence)
    seen: set[str] = set()
    for index, question in enumerate(batch["questions"], start=1):
        normalized = _normalize_question(question["question_text"])
        if normalized in seen:
            raise QuestionQualityError(f"Question {index} duplicates another generated question.")
        seen.add(normalized)
        canonical_refs: list[dict[str, str]] = []
        for reference in question["evidence_refs"]:
            match = _canonical_ref(reference, by_location)
            if match is None:
                if drop_extra_ungrounded:
                    continue
                raise QuestionQualityError(
                    f"Question {index} cites evidence that was not in the retrieved source set."
                )
            if match not in canonical_refs:
                canonical_refs.append(match)
        if not canonical_refs:
            raise QuestionQualityError(f"Question {index} cites evidence that was not in the retrieved source set.")
        question["evidence_refs"] = canonical_refs


JUDGE_KEYS = ("J1", "J2", "J3", "J4", "J5")
BASE_ROLES = ("BIZ", "TEC", "OPS", "QSS", "PRF")


def _normalize_v2_question_roles(batch: dict[str, Any], item_keys: set[str]) -> None:
    """asker must be one of the experts (never trimmed); unknown item keys become '항목 외' (null)."""
    for question in batch["questions"]:
        roles = [question["asker"]] + [role for role in question["expert_roles"] if role != question["asker"]]
        question["expert_roles"] = list(dict.fromkeys(role for role in roles if role in JUDGE_KEYS))
        item_key = question.get("item_key")
        question["item_key"] = item_key.strip() if isinstance(item_key, str) and item_key.strip() in item_keys else None


def _assign_judge_items(judges: list[dict[str, Any]], item_keys: list[str], *, repair: bool) -> None:
    """Each evaluation item belongs to exactly one judge. Unknown/duplicate keys are dropped; missing
    keys raise (to trigger a regeneration) unless repair=True, which gives them to the least-loaded judge."""
    known, taken = set(item_keys), set()
    for judge in judges:
        kept = []
        for key in judge["item_keys"]:
            key = key.strip()
            if key in known and key not in taken:
                kept.append(key)
                taken.add(key)
        judge["item_keys"] = kept
    missing = [key for key in item_keys if key not in taken]
    if missing and not repair:
        raise QuestionQualityError(f"evaluation items not assigned to any judge: {', '.join(missing)}")
    for key in missing:
        min(judges, key=lambda judge: (len(judge["item_keys"]), judge["key"]))["item_keys"].append(key)
    order = {key: index for index, key in enumerate(item_keys)}
    for judge in judges:
        judge["item_keys"].sort(key=order.__getitem__)


class QuestionGenerator:
    def __init__(self, gateway: BedrockStructuredGateway) -> None:
        self._gateway = gateway

    def generate_initial_25(
        self,
        *,
        expected_qa_item_id: str,
        expected_question: str,
        expected_answer: str | None,
        evidence: list[EvidenceExcerpt],
        system_prompt: str = INITIAL_QUESTIONS_PROMPT,
    ) -> StructuredModelResult:
        if not evidence:
            raise QuestionQualityError("Initial question generation requires retrieved source evidence.")
        payload = {
            "expected_qa_item_id": expected_qa_item_id,
            "expected_question": expected_question,
            "expected_answer": expected_answer,
            "requested_question_count": 25,
            "allowed_expert_roles": ["BIZ", "TEC", "OPS", "QSS", "PRF"],
            "source_evidence": [item.as_dict() for item in evidence],
        }
        return self._generate_initial_batch(
            expected_qa_item_id=expected_qa_item_id, payload=payload, evidence=evidence,
            system_prompt=system_prompt, schema_name="ptssam_initial_question_batch",
            contract_name="initialQuestionBatch")

    def generate_initial_25_v2(
        self,
        *,
        expected_qa_item_id: str,
        expected_question: str,
        expected_answer: str | None,
        evidence: list[EvidenceExcerpt],
        judges: list[dict[str, Any]],
        evaluation_items: list[dict[str, Any]],
        system_prompt: str = INITIAL_QUESTIONS_V2_PROMPT,
    ) -> StructuredModelResult:
        """Initial 25 whose questions carry asker/expert_roles (J1~J5) and item_key (I1.. or null)."""
        if not evidence:
            raise QuestionQualityError("Initial question generation requires retrieved source evidence.")
        item_keys = {item["key"] for item in evaluation_items}
        payload = {
            "expected_qa_item_id": expected_qa_item_id,
            "expected_question": expected_question,
            "expected_answer": expected_answer,
            "requested_question_count": 25,
            "judges": [{"key": judge["key"], "name": judge["name"], "focus": judge["focus"],
                        "base_role": judge["base_role"], "item_keys": judge["item_keys"]} for judge in judges],
            "evaluation_items": [{"key": item["key"], "name": item["name"], "points": item.get("points"),
                                  "description": item.get("description", "")} for item in evaluation_items],
            "allowed_expert_roles": list(JUDGE_KEYS),
            "source_evidence": [item.as_dict() for item in evidence],
        }
        return self._generate_initial_batch(
            expected_qa_item_id=expected_qa_item_id, payload=payload, evidence=evidence,
            system_prompt=system_prompt, schema_name="ptssam_initial_question_batch_v2",
            contract_name="initialQuestionBatchV2", drop_extra_ungrounded=True,
            normalize=lambda data: _normalize_v2_question_roles(data, item_keys))

    def _generate_initial_batch(self, *, expected_qa_item_id: str, payload: dict[str, Any],
                                evidence: list[EvidenceExcerpt], system_prompt: str, schema_name: str,
                                contract_name: str, normalize=None,
                                drop_extra_ungrounded: bool = False) -> StructuredModelResult:
        started = time.perf_counter()
        quality_retry = 0
        corrective_instruction = ""
        while quality_retry < 2:
            result = self._gateway.generate_json(
                task="initial_questions",
                schema_name=schema_name,
                schema=named_contract(contract_name),
                system_prompt=system_prompt + corrective_instruction,
                payload=payload,
            )
            try:
                if result.data["expected_qa_item_id"] != expected_qa_item_id:
                    raise QuestionQualityError("Model returned a different expected_qa_item_id.")
                if len(result.data["questions"]) != 25:
                    raise QuestionQualityError("Initial generation must return exactly 25 questions.")
                _validate_grounding_and_uniqueness(result.data, evidence,
                                                   drop_extra_ungrounded=drop_extra_ungrounded)
                try:
                    _validate_criterion_granularity(result.data)
                except CriterionGranularityError as error:
                    if quality_retry + 1 < 2:
                        raise
                    # Grounded questions are still usable; keep them rather than drop the whole QA.
                    logger.warning("accepting initial batch %s with coarse criteria: %s", expected_qa_item_id, error)
                if normalize is not None:
                    normalize(result.data)
                return StructuredModelResult(
                    data=result.data,
                    model_id=result.model_id,
                    latency_ms=round((time.perf_counter() - started) * 1000),
                    retry_count=result.retry_count + quality_retry,
                )
            except QuestionQualityError as error:
                logger.warning("initial batch %s (%s) failed quality check (attempt %d): %s",
                               expected_qa_item_id, contract_name, quality_retry + 1, error)
                quality_retry += 1
                corrective_instruction = (
                    "\n\n품질 재생성 지시: 직전 결과는 통과하지 못했습니다. "
                    f"오류 유형: {error}. 전체 25개를 다시 생성하고 중복·미제공 근거 인용을 제거하세요. "
                    "criterion_key는 '상위 평가기준/세부 확인항목' 형식으로, 세부 확인항목 하나를 최대 2개 질문만 공유하게 하세요."
                )
        raise QuestionQualityError("Initial question batch failed quality checks after one regeneration")

    def extract_evaluation_items(
        self,
        *,
        evidence: list[EvidenceExcerpt],
        system_prompt: str = EVALUATION_ITEMS_PROMPT,
    ) -> StructuredModelResult:
        """RFP evaluation items with the points as written (null when absent; never normalized).

        Keys are re-numbered I1.. in returned order, duplicate names dropped, and ungrounded refs
        dropped (an item stays even without a valid ref: its name/points are what the UI needs).
        """
        started = time.perf_counter()
        if not evidence:
            return StructuredModelResult(data={"evaluation_items": [], "points_found": False,
                                               "notes": "RFP 근거가 없습니다."},
                                         model_id="", latency_ms=0, retry_count=0)
        result = self._gateway.generate_json(
            task="initial_questions",
            schema_name="ptssam_evaluation_item_extraction",
            schema=named_contract("evaluationItemExtraction"),
            system_prompt=system_prompt,
            payload={"source_evidence": [item.as_dict() for item in evidence]},
        )
        by_location = _evidence_index(evidence)
        items, seen = [], set()
        for raw in result.data["evaluation_items"]:
            name = raw["name"].strip()
            if not name or _normalize_question(name) in seen:
                continue
            seen.add(_normalize_question(name))
            points = raw.get("points")
            refs = []
            for reference in raw.get("evidence_refs", []):
                match = _canonical_ref(reference, by_location)
                if match is not None and match not in refs:
                    refs.append(match)
            items.append({"key": f"I{len(items) + 1}", "name": name,
                          "points": points if isinstance(points, int) and points >= 0 else None,
                          "description": raw.get("description", "").strip(), "evidence_refs": refs})
        data = {"evaluation_items": items,
                "points_found": any(item["points"] is not None for item in items),
                "notes": result.data.get("notes", "")}
        return StructuredModelResult(data=data, model_id=result.model_id,
                                     latency_ms=round((time.perf_counter() - started) * 1000),
                                     retry_count=result.retry_count)

    def compose_judges(
        self,
        *,
        personas: list[dict[str, Any]],
        shared_rules: list[str],
        evaluation_items: list[dict[str, Any]],
        rfp_context: list[EvidenceExcerpt] | None = None,
        system_prompt: str = JUDGE_COMPOSITION_PROMPT,
    ) -> StructuredModelResult:
        """Five judges J1~J5 built from the base personas; every item assigned to exactly one judge."""
        item_keys = [item["key"] for item in evaluation_items]
        payload = {
            "base_personas": [{"role_key": p["role_key"], "name": p["name"], "domain_scope": p.get("domain_scope", []),
                               "persona_prompt": p.get("persona_prompt", "")} for p in personas],
            "shared_rules": shared_rules,
            "evaluation_items": [{"key": item["key"], "name": item["name"], "points": item.get("points"),
                                  "description": item.get("description", "")} for item in evaluation_items],
            "rfp_context": [item.as_dict() for item in (rfp_context or [])][:8],
        }
        started = time.perf_counter()
        corrective_instruction = ""
        for attempt in range(2):
            result = self._gateway.generate_json(
                task="initial_questions",
                schema_name="ptssam_judge_composition",
                schema=named_contract("judgeComposition"),
                system_prompt=system_prompt + corrective_instruction,
                payload=payload,
            )
            try:
                judges = result.data["judges"]
                if sorted(judge["key"] for judge in judges) != list(JUDGE_KEYS):
                    raise QuestionQualityError("judge keys must be exactly J1, J2, J3, J4, J5")
                judges = sorted(judges, key=lambda judge: judge["key"])
                _assign_judge_items(judges, item_keys, repair=attempt == 1)
                for judge in judges:
                    judge["name"], judge["focus"] = judge["name"].strip(), judge["focus"].strip()
                return StructuredModelResult(data={"judges": judges}, model_id=result.model_id,
                                             latency_ms=round((time.perf_counter() - started) * 1000),
                                             retry_count=result.retry_count + attempt)
            except QuestionQualityError as error:
                corrective_instruction = (
                    "\n\n품질 재생성 지시: 직전 결과는 통과하지 못했습니다. "
                    f"오류 유형: {error}. key J1~J5를 한 번씩 쓰고, 모든 평가 항목을 정확히 한 위원에게 배정하세요."
                )
        raise QuestionQualityError("Judge composition failed quality checks after one regeneration")

    # ------------------------------------------------------------------ RFP ↔ proposal alignment

    def extract_rfp_requirements(
        self,
        *,
        evidence: list[EvidenceExcerpt],
        evaluation_items: list[dict[str, Any]],
        max_requirements: int = 30,
        system_prompt: str = RFP_REQUIREMENTS_PROMPT,
    ) -> StructuredModelResult:
        """Checkable RFP obligations, each grounded on one RFP excerpt (ungrounded/duplicate ones dropped).

        Returned in model order without ids; the caller ranks, caps and numbers them.
        """
        started = time.perf_counter()
        result = self._gateway.generate_json(
            task="initial_questions",
            schema_name="ptssam_rfp_requirement_extraction",
            schema=named_contract("rfpRequirementExtraction"),
            system_prompt=system_prompt,
            payload={"max_requirements": max_requirements,
                     "evaluation_items": [{"key": item["key"], "name": item["name"]} for item in evaluation_items],
                     "source_evidence": [item.as_dict() for item in evidence]},
        )
        by_location = _evidence_index(evidence)
        item_keys = {item["key"] for item in evaluation_items}
        requirements, seen = [], set()
        for raw in result.data["requirements"]:
            text = raw["text"].strip()
            ref = _canonical_ref(raw["rfp_ref"], by_location)
            if not text or ref is None or ref["source_type"] != "RFP" or _normalize_question(text) in seen:
                continue
            seen.add(_normalize_question(text))
            item_key = raw.get("item_key")
            requirements.append({"text": text, "rfp_ref": ref, "mandatory": bool(raw.get("mandatory")),
                                 "item_key": item_key if item_key in item_keys else None})
        return StructuredModelResult(data={"requirements": requirements}, model_id=result.model_id,
                                     latency_ms=round((time.perf_counter() - started) * 1000),
                                     retry_count=result.retry_count)

    def judge_alignment(
        self,
        *,
        requirements: list[dict[str, Any]],
        evaluation_items: list[dict[str, Any]] | None = None,
        system_prompt: str = RFP_ALIGNMENT_PROMPT,
    ) -> StructuredModelResult:
        """Classify a batch of requirements against their own retrieved PROPOSAL passages.

        requirements: [{"id", "text", "candidates": [EvidenceExcerpt, ...]}]. proposal_refs are restored to
        canonical excerpts and kept only if they come from that requirement's candidates; a positive status
        (ADDRESSED/PARTIAL/CONTRADICTED) left without any valid ref becomes UNVERIFIABLE. Requirements the
        model skipped come back UNVERIFIABLE too, so every id gets exactly one judgment.
        """
        started = time.perf_counter()
        result = self._gateway.generate_json(
            task="initial_questions",
            schema_name="ptssam_alignment_judgment_batch",
            schema=named_contract("alignmentJudgmentBatch"),
            system_prompt=system_prompt,
            payload={"evaluation_items": [{"key": item["key"], "name": item["name"]} for item in evaluation_items or []],
                     "requirements": [{"requirement_id": item["id"], "requirement": item["text"],
                                       "proposal_passages": [c.as_dict() for c in item["candidates"]]}
                                      for item in requirements]},
        )
        by_id = {item["id"]: item for item in requirements}
        item_keys = {item["key"] for item in evaluation_items or []}
        judged: dict[str, dict[str, Any]] = {}
        for raw in result.data["judgments"]:
            requirement = by_id.get(raw["requirement_id"])
            if requirement is None or raw["requirement_id"] in judged:
                continue
            by_location = _evidence_index(requirement["candidates"])
            refs = []
            for reference in raw["proposal_refs"]:
                match = _canonical_ref(reference, by_location)
                if match is not None and match not in refs:
                    refs.append(match)
            status = raw["status"]
            reason = raw["reason"].strip()
            if status == "MISSING":
                refs = []
            elif status in {"ADDRESSED", "PARTIAL", "CONTRADICTED"} and not refs:
                status, reason = "UNVERIFIABLE", f"{reason} (근거 발췌를 확인하지 못해 판정 보류)"
            item_key = raw.get("item_key")
            judged[raw["requirement_id"]] = {"id": raw["requirement_id"], "status": status, "proposal_refs": refs,
                                             "reason": reason, "severity": min(3, max(1, int(raw["severity"]))),
                                             "item_key": item_key if item_key in item_keys else requirement.get("item_key")}
        for item in requirements:
            judged.setdefault(item["id"], {"id": item["id"], "status": "UNVERIFIABLE", "proposal_refs": [],
                                           "reason": "판정 결과가 누락되어 확인이 필요합니다.", "severity": 1,
                                           "item_key": item.get("item_key")})
        return StructuredModelResult(data={"judgments": [judged[item["id"]] for item in requirements]},
                                     model_id=result.model_id,
                                     latency_ms=round((time.perf_counter() - started) * 1000),
                                     retry_count=result.retry_count)

    def generate_gap_questions(
        self,
        *,
        findings: list[dict[str, Any]],
        max_questions: int = 12,
        system_prompt: str = GAP_QUESTIONS_PROMPT,
    ) -> StructuredModelResult:
        """One review question per finding (finding ids validated, duplicates dropped, capped)."""
        started = time.perf_counter()
        result = self._gateway.generate_json(
            task="initial_questions",
            schema_name="ptssam_gap_question_batch",
            schema=named_contract("gapQuestionBatch"),
            system_prompt=system_prompt,
            payload={"max_questions": max_questions, "findings": [
                {"finding_id": f["id"], "status": f["status"], "severity": f["severity"],
                 "requirement": f["requirement"], "reason": f["reason"], "rfp_quote": f["rfp_ref"]["quote"],
                 "proposal_quotes": [ref["quote"] for ref in f["proposal_refs"]]} for f in findings]},
        )
        known = {f["id"] for f in findings}
        questions, used, seen = [], set(), set()
        for raw in result.data["questions"]:
            key = _normalize_question(raw["question_text"])
            if raw["finding_id"] not in known or raw["finding_id"] in used or key in seen:
                continue
            used.add(raw["finding_id"]); seen.add(key)
            questions.append(dict(raw))
            if len(questions) >= max_questions:
                break
        return StructuredModelResult(data={"questions": questions}, model_id=result.model_id,
                                     latency_ms=round((time.perf_counter() - started) * 1000),
                                     retry_count=result.retry_count)

    def generate_expected_qas(
        self,
        *,
        evidence: list[EvidenceExcerpt],
        evaluation_items: list[dict[str, Any]],
        max_items: int = 20,
        system_prompt: str = EXPECTED_QA_GENERATION_PROMPT,
    ) -> StructuredModelResult:
        """Expected Q&A drafted from RFP + PROPOSAL evidence when the presenter uploaded none.

        Items without at least one canonical evidence ref, and repeated questions, are dropped; the rest are
        capped at max_items in model order. Returns {"items": [{"question", "answer", "item_key", "evidence_refs"}]}.
        """
        started = time.perf_counter()
        result = self._gateway.generate_json(
            task="initial_questions",
            schema_name="ptssam_expected_qa_generation",
            schema=named_contract("expectedQaGeneration"),
            system_prompt=system_prompt,
            payload={"max_items": max_items,
                     "evaluation_items": [{"key": item["key"], "name": item["name"], "points": item.get("points")}
                                          for item in evaluation_items],
                     "source_evidence": [item.as_dict() for item in evidence]},
        )
        by_location = _evidence_index(evidence)
        item_keys = {item["key"] for item in evaluation_items}
        items, seen = [], set()
        for raw in result.data["items"]:
            question, answer = raw["question"].strip(), raw["answer"].strip()
            key = _normalize_question(question)
            if not question or key in seen:
                continue
            refs = []
            for reference in raw["evidence_refs"]:
                match = _canonical_ref(reference, by_location)
                if match is not None and match not in refs:
                    refs.append(match)
            if not refs:
                continue
            seen.add(key)
            item_key = raw.get("item_key")
            items.append({"question": question, "answer": answer or None,
                          "item_key": item_key if item_key in item_keys else None, "evidence_refs": refs})
            if len(items) >= max_items:
                break
        return StructuredModelResult(data={"items": items}, model_id=result.model_id,
                                     latency_ms=round((time.perf_counter() - started) * 1000),
                                     retry_count=result.retry_count)

    def generate_dynamic_questions(
        self,
        *,
        criterion_key: str,
        current_question: str,
        answer_transcript: str,
        missing_points: list[str],
        evidence: list[EvidenceExcerpt],
        already_asked: list[str],
        system_prompt: str = DYNAMIC_QUESTIONS_PROMPT,
    ) -> StructuredModelResult:
        if not evidence:
            raise QuestionQualityError("Dynamic question generation requires retrieved source evidence.")
        payload = {
            "criterion_key": criterion_key,
            "current_question": current_question,
            "answer_transcript": answer_transcript,
            "missing_points": missing_points,
            "already_asked_questions": already_asked,
            "source_evidence": [item.as_dict() for item in evidence],
        }
        started = time.perf_counter()
        quality_retry = 0
        corrective_instruction = ""
        while quality_retry < 2:
            result = self._gateway.generate_json(
                task="session_updates",
                schema_name="ptssam_dynamic_question_batch",
                schema=named_contract("dynamicQuestionBatch"),
                system_prompt=system_prompt + corrective_instruction,
                payload=payload,
            )
            try:
                if result.data["criterion_key"] != criterion_key:
                    raise QuestionQualityError("Model returned a different criterion_key.")
                _validate_grounding_and_uniqueness(result.data, evidence)
                asked = {_normalize_question(question) for question in already_asked}
                if any(_normalize_question(item["question_text"]) in asked for item in result.data["questions"]):
                    raise QuestionQualityError("Dynamic generation repeated a question already asked in this session.")
                return StructuredModelResult(
                    data=result.data,
                    model_id=result.model_id,
                    latency_ms=round((time.perf_counter() - started) * 1000),
                    retry_count=result.retry_count + quality_retry,
                )
            except QuestionQualityError as error:
                quality_retry += 1
                corrective_instruction = (
                    "\n\n품질 재생성 지시: 직전 질문을 저장하지 않았습니다. "
                    f"오류 유형: {error}. 입력 근거 안에서 기존 질문과 다른 확인 질문을 다시 생성하세요."
                )
        raise QuestionQualityError("Dynamic question batch failed quality checks after one regeneration")
