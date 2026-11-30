"""문항별 5인 채점 집계와 검수 결과 계약.

이 모듈은 모델 호출이나 DB 저장을 하지 않는 결정론적 도메인 로직이다.
심사위원 다섯 명의 원점수는 그대로 보존하고, 전문가 점수는 절사 대상에서
보호한다. 점수 척도는 상위 설정에서 전달한다.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from enum import StrEnum
from math import isfinite
import os
from typing import Iterable


class AuditStatus(StrEnum):
    PENDING = "PENDING"
    PASS = "PASS"
    REWRITE = "REWRITE"
    HUMAN_REVIEW = "HUMAN_REVIEW"


@dataclass(frozen=True)
class JudgeScore:
    judge_id: str
    score: float
    is_domain_expert: bool


@dataclass(frozen=True)
class ScoreDisposition:
    judge_id: str
    score: float
    is_domain_expert: bool
    excluded_from_mean: bool
    exclusion_reason: str | None = None


@dataclass(frozen=True)
class ItemScoreResult:
    item_score: float
    dispositions: tuple[ScoreDisposition, ...]
    included_count: int


@dataclass(frozen=True)
class FeedbackAudit:
    """검수관의 피드백 검토 결과. 검수관은 점수를 변경하지 않는다."""

    status: AuditStatus
    reason: str
    evidence_refs: tuple[str, ...] = ()
    rewrite_instructions: str | None = None
    revision_number: int = 0


def cap_audit_revisions(
    audit: FeedbackAudit,
    *,
    max_revisions: int = 2,
) -> FeedbackAudit:
    """재작성 요청이 한도를 넘으면 사람 검토 대기로 전환한다."""
    if max_revisions < 0:
        raise ValueError("max_revisions must be >= 0")
    if audit.status == AuditStatus.REWRITE and audit.revision_number >= max_revisions:
        return FeedbackAudit(
            status=AuditStatus.HUMAN_REVIEW,
            reason=f"재작성 {audit.revision_number}회 후에도 검수 통과가 필요합니다. {audit.reason}",
            evidence_refs=audit.evidence_refs,
            rewrite_instructions=None,
            revision_number=audit.revision_number,
        )
    return audit


def aggregate_item_scores(
    scores: Iterable[JudgeScore],
    *,
    score_min: float = 0,
    score_max: float = 100,
) -> ItemScoreResult:
    """전문가 점수를 보호하고 비전문가 중 최고·최저를 제외해 평균을 낸다.

    동점 극값이 여러 개면 judge_id 사전순으로 한 명씩 제외해 계산 결과를
    재현 가능하게 한다. 이 규칙은 v1 기본값이며, 평가셋 결과에 따라 버전을 올려 조정한다.
    전문가가 없는 문항은 일반 절사 평균이 된다. 비전문가 점수가 한 개뿐이면
    제거할 최고·최저 쌍이 없어 그 점수를 보존한다.
    """
    rows = tuple(scores)
    if len(rows) != 5:
        raise ValueError(f"expected 5 judge scores, got {len(rows)}")
    ids = [row.judge_id for row in rows]
    if any(not judge_id for judge_id in ids) or len(set(ids)) != len(ids):
        raise ValueError("judge_id values must be non-empty and unique")
    if score_min > score_max:
        raise ValueError("score_min must be <= score_max")
    for row in rows:
        if not isfinite(row.score) or not score_min <= row.score <= score_max:
            raise ValueError(f"score for {row.judge_id} is outside configured range")

    protected = {row.judge_id for row in rows if row.is_domain_expert}
    non_experts = sorted(
        (row for row in rows if not row.is_domain_expert),
        key=lambda row: (row.score, row.judge_id),
    )
    excluded: dict[str, str] = {}
    if not protected:
        # 일반 5인 절사 평균. 정렬상 첫/마지막 행을 제외한다.
        excluded[non_experts[0].judge_id] = "LOWEST_NON_EXPERT"
        excluded[non_experts[-1].judge_id] = "HIGHEST_NON_EXPERT"
    elif len(non_experts) >= 2:
        excluded[non_experts[0].judge_id] = "LOWEST_NON_EXPERT"
        excluded[non_experts[-1].judge_id] = "HIGHEST_NON_EXPERT"

    dispositions = tuple(
        ScoreDisposition(
            judge_id=row.judge_id,
            score=row.score,
            is_domain_expert=row.is_domain_expert,
            excluded_from_mean=row.judge_id in excluded,
            exclusion_reason=excluded.get(row.judge_id),
        )
        for row in sorted(rows, key=lambda item: item.judge_id)
    )
    included = [row.score for row in rows if row.judge_id not in excluded]
    return ItemScoreResult(
        item_score=float(
            (sum(Decimal(str(value)) for value in included) / Decimal(len(included))).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
        ),
        dispositions=dispositions,
        included_count=len(included),
    )


@dataclass(frozen=True)
class IndicatorAggregate:
    """한 지표(정확성·논리성·설득력·대응 태도)의 심사위원별 점수 집계 결과."""

    avg: float
    excluded: tuple[str, ...]
    protected: tuple[str, ...]
    included_count: int


class InsufficientJudges(ValueError):
    """응답 위원이 3명 미만이라 집계할 수 없다(D1)."""


def expert_guard_enabled() -> bool:
    """`PTSSAM_SCORE_EXPERT_GUARD=on`이면 전문가 점수를 절사 대상에서 뺀다. 기본 off(06 D1)."""
    return os.environ.get('PTSSAM_SCORE_EXPERT_GUARD', '').strip().lower() in {'1', 'on', 'true', 'yes'}


def aggregate_indicator_scores(
    scores: dict[str, float],
    *,
    expert_keys: Iterable[str] = (),
    expert_guard: bool | None = None,
    score_min: float = 1,
    score_max: float = 10,
    decimals: int = 2,
) -> IndicatorAggregate:
    """4개 지표 집계 — 06 D1·D27(이성환 구현 `src/ai_eval/score_aggregate.py`와 같은 규칙).

    1. 응답 위원 3명 미만이면 `InsufficientJudges`.
    2. 3~4명이면 단순 평균(제외 없음).
    3. 5명 이상이면 (점수, 위원 키) 오름차순의 맨 앞·맨 뒤를 1개씩만 제외(동점이어도 1개씩).
    4. `expert_guard`(None이면 `PTSSAM_SCORE_EXPERT_GUARD`, 기본 off)가 켜졌을 때만 `expert_keys` 위원을
       제외 후보에서 뺀다. 남은 후보가 2명 미만이면 아무도 빼지 않는다. 꺼져 있으면 expert_keys는 무시한다.
    평균은 내부 소수 `decimals`자리, 화면 표시는 `round_half_up_int`.
    """
    for judge, value in scores.items():
        if not judge or not isfinite(value) or not score_min <= value <= score_max:
            raise ValueError(f"score for {judge!r} is outside configured range")
    if len(scores) < 3:
        raise InsufficientJudges(f"at least three judge scores are required, got {len(scores)}")
    guard = expert_guard_enabled() if expert_guard is None else expert_guard
    protected = tuple(sorted(set(expert_keys) & set(scores))) if guard else ()
    excluded: list[str] = []
    if len(scores) >= 5:
        candidates = sorted((value, judge) for judge, value in scores.items() if judge not in protected)
        if len(candidates) >= 2:
            excluded = [candidates[0][1], candidates[-1][1]]
    kept = [Decimal(str(value)) for judge, value in scores.items() if judge not in excluded]
    quantum = Decimal(1).scaleb(-decimals)
    avg = (sum(kept) / Decimal(len(kept))).quantize(quantum, rounding=ROUND_HALF_UP)
    return IndicatorAggregate(float(avg), tuple(sorted(excluded)), protected, len(kept))



def plain_indicator_mean(scores: dict[str, float], *, decimals: int = 2) -> IndicatorAggregate:
    """제외 없는 단순 평균. 응답 위원이 3명 미만이라 D1 집계를 적용할 수 없을 때 보고서가 쓴다."""
    if not scores:
        raise ValueError("at least one judge score is required")
    quantum = Decimal(1).scaleb(-decimals)
    avg = (sum(Decimal(str(v)) for v in scores.values()) / Decimal(len(scores))).quantize(quantum, rounding=ROUND_HALF_UP)
    return IndicatorAggregate(float(avg), (), (), len(scores))

def round_half_up(value: float, decimals: int = 2) -> float:
    return float(Decimal(str(value)).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP))


def round_half_up_int(value: float) -> int:
    """Integer by round-half-up (5.5 → 6, 5.4 → 5); used for every user-visible 1–10 score."""
    return int(Decimal(str(value)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
