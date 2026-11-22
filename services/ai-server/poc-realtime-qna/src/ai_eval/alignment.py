"""Deterministic parts of the RFP ↔ proposal alignment step (the model calls live in QuestionGenerator).

- ``requirement_candidates``: cheap pattern + embedding pre-filter of RFP excerpts for extraction.
- ``rank_requirements``: cap the extracted obligations (~30), preferring mandatory / item-linked / numeric ones.
- ``numeric_guard``: if the model says ADDRESSED but the requirement and the cited proposal passage state
  the same unit with *close but different* numbers (152량 vs 150량), downgrade to PARTIAL for review.
  Deliberately conservative: unrelated numbers of the same unit (152량 vs 58량 option) do not trigger.
- ``summarize`` / ``choose_asker``.
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

from .question_generation import BASE_ROLES, EvidenceExcerpt

STATUSES = ('ADDRESSED', 'PARTIAL', 'CONTRADICTED', 'MISSING', 'UNVERIFIABLE')
GAP_STATUSES = ('CONTRADICTED', 'MISSING', 'PARTIAL')
MAX_REQUIREMENTS = 30
MAX_EXTRACTION_EVIDENCE = 40
PROPOSAL_PASSAGES_PER_REQUIREMENT = 6       # default of PTSSAM_ALIGN_TOP_K (was a fixed 4)
DEFAULT_MIN_SCORE = 0.30                     # default of PTSSAM_ALIGN_MIN_SCORE (BGE-M3 cosine)
MIN_KEPT_PASSAGES = 2                        # always show the model at least this many (when retrieved)
MAX_PASSAGES_PER_CALL = 20                   # batch size shrinks as K grows, keeping each call's input bounded
logger = logging.getLogger('ptssam.alignment')

REQUIREMENT_PATTERN = re.compile(
    r'해야\s*한다|하여야|해야|필수|반드시|제출|납품|수량|물량|량\b|\d+\s*(?:량|대|명|개|일|개월|년|%)|기한|이내|까지|'
    r'장소|현지|자격|인력|배치|시험|검사|보증|조립|금지|준수|shall|must|required', re.I)

_UNIT = (r'량|대|명|개|%|퍼센트|일|개월|년|km|킬로미터|미터|톤|kg|원|달러|시간|분|회|건|편성|쪽|페이지|부')
_NUMBER_UNIT = re.compile(rf'(\d[\d,]*(?:\.\d+)?)\s*({_UNIT})')


def _env_number(name: str, default, cast, low, high):
    raw = os.environ.get(name, '').strip()
    if not raw:
        return default
    try:
        value = cast(raw)
    except ValueError:
        logger.warning('%s=%r is not a number; using %s', name, raw, default)
        return default
    if not low <= value <= high:
        logger.warning('%s=%s is outside %s..%s; using %s', name, value, low, high, default)
        return default
    return value


def top_k() -> int:
    """Proposal passages retrieved per requirement (PTSSAM_ALIGN_TOP_K, 1..20, default 6)."""
    return _env_number('PTSSAM_ALIGN_TOP_K', PROPOSAL_PASSAGES_PER_REQUIREMENT, int, 1, 20)


def min_score() -> float:
    """Similarity floor for extra passages (PTSSAM_ALIGN_MIN_SCORE, 0..1, default 0.30)."""
    return _env_number('PTSSAM_ALIGN_MIN_SCORE', DEFAULT_MIN_SCORE, float, 0.0, 1.0)


def batch_size(k: int) -> int:
    """Requirements per classification call: 5 at K≤4 (as before), fewer as K grows (K=6 → 3)."""
    return max(1, min(5, MAX_PASSAGES_PER_CALL // max(1, k)))


def select_passages(matches: list[dict[str, Any]], k: int, floor: float) -> list[dict[str, Any]]:
    """Top-k matches (already sorted by score), dropping those under `floor` beyond the first
    MIN_KEPT_PASSAGES. A wider k lets a large proposal surface the passage that actually answers the
    requirement (fewer false MISSING); the floor keeps unrelated filler out of the prompt."""
    top = matches[:k]
    return [match for index, match in enumerate(top) if index < MIN_KEPT_PASSAGES or match['score'] >= floor]


def requirement_candidates(rfp: list[EvidenceExcerpt], store, provider) -> list[EvidenceExcerpt]:
    """RFP excerpts likely to hold obligations, in document order (all of them when the RFP is short)."""
    if len(rfp) <= MAX_EXTRACTION_EVIDENCE:
        return list(rfp)
    order = {item: index for index, item in enumerate(rfp)}
    hits = sorted((item for item in rfp if REQUIREMENT_PATTERN.search(item.quote)),
                  key=lambda item: (-len(REQUIREMENT_PATTERN.findall(item.quote)), order[item]))
    chosen = list(dict.fromkeys(hits[:28]))
    query = provider.embed(['제안사가 반드시 이행해야 하는 의무 요구사항, 수량, 장소, 기한, 제출물, 자격 조건'])[0]
    for match in store.query(vector=query.vector, filters={'source_type': 'RFP'}, limit=30):
        item = EvidenceExcerpt(**match['metadata'])
        if len(chosen) >= MAX_EXTRACTION_EVIDENCE:
            break
        if item not in chosen:
            chosen.append(item)
    return sorted(chosen, key=lambda item: order.get(item, len(order)))


def rank_requirements(requirements: list[dict[str, Any]], cap: int = MAX_REQUIREMENTS) -> list[dict[str, Any]]:
    """Keep the `cap` most checkable ones (mandatory, linked to an item, with numbers), then number them
    R1.. in their original (model/RFP) order."""
    indexed = list(enumerate(requirements))
    kept = sorted(indexed, key=lambda pair: (not pair[1].get('mandatory'), pair[1].get('item_key') is None,
                                             not re.search(r'\d', pair[1]['text']), pair[0]))[:cap]
    kept.sort(key=lambda pair: pair[0])
    return [{**item, 'id': f'R{number}'} for number, (_, item) in enumerate(kept, 1)]


def _numbers_by_unit(text: str) -> dict[str, set[float]]:
    found: dict[str, set[float]] = {}
    for raw, unit in _NUMBER_UNIT.findall(text or ''):
        try:
            value = float(raw.replace(',', ''))
        except ValueError:
            continue
        if unit == '년' and value >= 1900:   # a calendar year, not a duration
            continue
        found.setdefault('%' if unit == '퍼센트' else unit, set()).add(value)
    return found


def numeric_guard(requirement_text: str, finding: dict[str, Any]) -> dict[str, Any]:
    """Downgrade an ADDRESSED finding whose cited passage states a close-but-different number for the same
    unit as the requirement (single requirement value, no exact match, within ±20%)."""
    if finding.get('status') != 'ADDRESSED' or not finding.get('proposal_refs'):
        return finding
    required = _numbers_by_unit(requirement_text)
    stated = _numbers_by_unit(' '.join(ref['quote'] for ref in finding['proposal_refs']))
    for unit, values in required.items():
        if len(values) != 1 or unit not in stated:
            continue
        expected = next(iter(values))
        if expected in stated[unit] or expected == 0:
            continue
        close = sorted(v for v in stated[unit] if abs(v - expected) / expected <= 0.2)
        if close:
            fmt = lambda v: f'{v:g}{unit}'
            return {**finding, 'status': 'PARTIAL', 'severity': max(2, finding.get('severity', 1)),
                    'guard': 'numeric_mismatch',
                    'reason': f"{finding['reason']} (수치 확인 필요: RFP {fmt(expected)} / 제안서 {', '.join(map(fmt, close))})"}
    return finding


def summarize(findings: list[dict[str, Any]]) -> dict[str, int]:
    summary = {status.lower(): 0 for status in STATUSES}
    for finding in findings:
        summary[finding['status'].lower()] += 1
    return summary


_ROLE_HINTS = {
    'TEC': r'기술|설계|시스템|아키텍처|통합|데이터|소프트웨어|인터페이스|성능|신뢰성|차량|장비',
    'OPS': r'일정|운영|제조|생산|인력|수행|조립|납기|납품|교육|현지|사무소|배치',
    'QSS': r'품질|안전|보안|위험|리스크|시험|검사|보증|감사',
    'PRF': r'실적|경험|조직|역량|참여|기업|협력사|자격',
    'BIZ': r'사업|비용|예산|가격|효과|성과|옵션|계약|물량|수량',
}


def choose_asker(requirement: dict[str, Any], judges: list[dict[str, Any]], judge_of: dict[str, str]) -> str:
    """The judge owning the requirement's evaluation item; else the best keyword match on role/focus."""
    if requirement.get('item_key') in judge_of:
        return judge_of[requirement['item_key']]
    text = requirement.get('text') or requirement.get('requirement') or ''

    def score(judge):
        hints = len(re.findall(_ROLE_HINTS.get(judge.get('base_role'), r'$^'), text))
        focus = sum(1 for word in re.split(r'[\s·,/]+', judge.get('focus', '')) if len(word) >= 2 and word in text)
        return (hints + 2 * focus, -BASE_ROLES.index(judge['base_role']) if judge.get('base_role') in BASE_ROLES else -9)

    return max(judges, key=score)['key'] if judges else 'J1'
