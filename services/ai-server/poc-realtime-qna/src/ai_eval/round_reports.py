"""v11 round report (4 indicators × 5 judges, expert-protected trimming, audited coaching) and dashboard."""
from __future__ import annotations

import asyncio
import copy
import logging
import math
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from ..evaluation import (AuditStatus, FeedbackAudit, InsufficientJudges, aggregate_indicator_scores,
                          cap_audit_revisions, plain_indicator_mean, round_half_up,
                          round_half_up_int)
from . import rfp_score
from . import rounds as R
from .ai_log import bind, log_context
from .bedrock_gateway import configured_gateway
from .embeddings import configured_embedding_provider
from .round_prompts import (CLAIM_CHECK_PROMPT, COACHING_AUDIT_PROMPT, EXPERT_COACHING_PROMPT, INDICATOR_LABELS, INDICATOR_RUBRIC,
                            JUDGE_INDICATOR_PROMPT, PARTIAL_ACCURACY_PROMPT, ROUND_PROMPT_VERSION)

logger = logging.getLogger('ptssam.round_reports')
router = APIRouter()

INDICATORS = ('accuracy', 'logic', 'persuasion', 'attitude')
PARTIAL_CLAIM_REASON = '일부 제출 문서를 검색하지 못해 근거 확인을 보류했습니다.'
NA_REASON = '사실 주장이 없어 채점하지 않았습니다.'   # v6 rubric na_text
OFF_TOPIC_REASON = '질문과 관련된 사실 주장이 없어 정확성을 채점하지 않았습니다.'
# 설득력 2점 이하 = 질문의 판단 기준에 쓸 정보가 없음(v6: 1 관련 정보 없음, 2 주제 소개·의지·홍보만).
# 이런 답변에서 정확성을 매기면 '중요 사실이 모두 맞다'가 공짜로 성립해 잡담 한 마디가 7점이 된다(12/1 dev 세션 4).
OFF_TOPIC_PERSUASION = 2
# 세션 요약 정확성은 채점된 문항이 이 비율 이상일 때만 낸다(한두 문항 점수가 세션 대표값이 되지 않게).
ACCURACY_MIN_COVERAGE = 0.5
SCALE = 10
SCORE_MIN, SCORE_MAX = 1, 10
LOW_THRESHOLD = 6          # an indicator value below this (integer, 1–10) is low
GAP_RESOLVED_ACCURACY = 7  # gap question counts as resolved at this accuracy (and no CONTRADICTED claim)
KEEP_THRESHOLD = 7         # insights: kept at/above this for the last 3 rounds
IMPROVE_DELTA = 1          # insights: improved by at least this since the first round
DROP_DELTA = 1             # insights: dropped by at least this since the previous round
MAX_REWRITES = 2

ClaimRetrieval = tuple[list[dict], list[list[int]], set[int]]
ClaimRetriever = Callable[[list[str]], ClaimRetrieval]

# ---------------------------------------------------------------- structured-output contracts (strict shape)

_STR = {'type': 'string'}
_EVIDENCE_REF = {'type': 'object', 'additionalProperties': False, 'required': list(R.EVIDENCE_KEYS),
                 'properties': {key: _STR for key in R.EVIDENCE_KEYS}}
def _indicator_cell(ind: str) -> dict:
    """One judge's score cell. 정확성만 applicable(false = 사실 주장이 없어 해당 없음, v6 채점 기준)을 둔다."""
    props = {'score': {'type': 'integer', 'minimum': SCORE_MIN, 'maximum': SCORE_MAX},
             'reason': {'type': 'string', 'minLength': 1}}
    if ind == 'accuracy':
        props = {'applicable': {'type': 'boolean'}, **props}
    return {'type': 'object', 'additionalProperties': False, 'required': list(props), 'properties': props}


JUDGE_INDICATOR_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['judge_key', 'question_id', 'scores'],
    'properties': {
        'judge_key': _STR, 'question_id': _STR,
        'scores': {'type': 'object', 'additionalProperties': False, 'required': list(INDICATORS),
                   'properties': {ind: _indicator_cell(ind) for ind in INDICATORS}}}}
COACHING_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    # NB: a property literally named "title" would be stripped by bedrock_schema_subset (keyword list).
    'required': ['headline', 'feedback', 'praise_short', 'improve_short', 'model_answer', 'claims', 'evidence_refs'],
    'properties': {'headline': {'type': 'string', 'minLength': 1}, 'feedback': {'type': 'string', 'minLength': 1},
                   'praise_short': _STR, 'improve_short': _STR,
                   'model_answer': {'type': 'string', 'minLength': 1}, 'claims': {'type': 'array', 'items': _STR},
                   'evidence_refs': {'type': 'array', 'items': _EVIDENCE_REF}}}
COACHING_AUDIT_SCHEMA = {
    'type': 'object', 'additionalProperties': False,
    'required': ['status', 'reason', 'checked_claims', 'rewrite_instructions'],
    'properties': {'status': {'type': 'string', 'enum': ['PASS', 'REWRITE']}, 'reason': _STR,
                   'checked_claims': {'type': 'array', 'items': {
                       'type': 'object', 'additionalProperties': False, 'required': ['claim', 'supported', 'note'],
                       'properties': {'claim': _STR, 'supported': {'type': 'boolean'}, 'note': _STR}}},
                   'rewrite_instructions': _STR}}

PARTIAL_ACCURACY_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['accuracy'],
    'properties': {'accuracy': _indicator_cell('accuracy')},
}


# ---------------------------------------------------------------- Korean helpers

def _has_batchim(word: str) -> bool:
    last = word.strip()[-1:] or '가'
    return '가' <= last <= '힣' and (ord(last) - 0xAC00) % 28 != 0


def josa(word: str, with_batchim: str, without: str) -> str:
    return word + (with_batchim if _has_batchim(word) else without)


def _ro(number) -> str:
    """'6으로' / '4로' / '10으로' — the particle follows the reading of the last digit (영·십·삼·육 take 으로)."""
    text = str(number)
    return text + ('으로' if text[-1] in '036' else '로')


def label(indicator: str) -> str:
    return INDICATOR_LABELS[indicator]


def _mean(values: list[float]) -> float | None:
    """Exact mean (internal only: ordering / tie-breaks)."""
    return sum(values) / len(values) if values else None


def _int_mean(values: list[float | None]) -> int | None:
    """User-visible mean: integer 1–10 by round-half-up. None(정확성 N/A)은 빼고 낸다."""
    values = [v for v in values if v is not None]
    return round_half_up_int(sum(values) / len(values)) if values else None


# ---------------------------------------------------------------- thread building

def build_threads(state: dict) -> list[dict]:
    """Group answered turns into question threads (root question + follow-ups + interruptions), asked order.

    Unanswered turns are left out, so an early-ended round reports only what was actually answered."""
    threads: dict[str, dict] = {}
    for turn in state['turns']:
        if not R.turn_answered(turn):
            continue  # asked but never answered (e.g. the question on screen when the user ended early)
        question = R._question(state, turn['question_id'])
        root_id = R.thread_root(question)
        thread = threads.get(root_id)
        if thread is None:
            root = R._question(state, root_id)
            thread = threads[root_id] = {'root': root, 'no': turn['question_no'], 'turns': [], 'questions': {}}
        thread['turns'].append(turn)
        thread['questions'][question['id']] = question
    result = []
    for thread in threads.values():
        events = []
        for turn in thread['turns']:
            entry = {'kind': turn['kind'], 'judge_key': turn['judge_key'], 'text': turn['text'], 'turn_id': turn['id']}
            if turn['kind'] == 'INTERRUPTION':
                entry['reason'] = turn.get('interrupt_reason')
            events.append((turn['seq'], entry))
            for part in (turn.get('answer') or {}).get('parts', []):
                if part['transcript'].strip():
                    answer = {'kind': 'ANSWER', 'text': part['transcript'], 'turn_id': turn['id'],
                              'duration_sec': part['duration_sec']}
                    if part.get('stt_corrections'):   # 용어 사전 교정: 채점은 text(교정본), 원문은 raw_text로 남긴다
                        answer['raw_text'] = part.get('raw_transcript', part['transcript'])
                        answer['stt_corrections'] = part['stt_corrections']
                    events.append((part['seq'], answer))
        events.sort(key=lambda item: item[0])
        thread['entries'] = [entry for _, entry in events]
        if any(entry['kind'] == 'ANSWER' for entry in thread['entries']):
            result.append(thread)
    return sorted(result, key=lambda item: item['no'])


def _thread_evidence(thread: dict, doc_namespace: str | list[str] | None) -> list[dict]:
    """Full-metadata evidence (question refs + retrieval on the answers), deduplicated by contract key."""
    seen: dict[tuple, dict] = {}
    result = []

    def add(ref):
        key = tuple(str(ref.get(k) or '') for k in R.EVIDENCE_KEYS)
        if not key[3].strip():
            return
        if key in seen:
            # Follow-up refs are canonicalised to the 4 contract keys; keep metadata (section…) from richer copies.
            for name, value in ref.items():
                if value and not seen[key].get(name):
                    seen[key][name] = value
            return
        seen[key] = dict(ref)
        result.append(seen[key])

    for question in thread['questions'].values():
        for ref in question.get('evidence_refs') or []:
            add(ref)
    for ref in _gap_refs(thread['root']):
        add(ref)
    answers = ' '.join(entry['text'] for entry in thread['entries'] if entry['kind'] == 'ANSWER')
    for ref in R.retrieve_evidence(doc_namespace, f"{thread['root']['question_text']}\n{answers[:1500]}", limit=4):
        add(ref)
    return result[:14]


def _dialogue(thread: dict, judges: dict[str, dict]) -> list[dict]:
    names = {'QUESTION': '질문', 'FOLLOWUP': '꼬리질문', 'INTERRUPTION': '끼어들기'}
    lines = []
    for entry in thread['entries']:
        if entry['kind'] == 'ANSWER':
            line = {'speaker': '발표자', 'kind': 'ANSWER', 'text': entry['text']}
            if entry.get('stt_corrections'):
                line['raw_text'] = entry['raw_text']
                line['stt_corrections'] = entry['stt_corrections']
            lines.append(line)
        else:
            judge = judges.get(entry['judge_key'], {})
            lines.append({'speaker': f"{entry['judge_key']} {judge.get('name', '')}".strip(),
                          'kind': names[entry['kind']], 'text': entry['text']})
    return lines


# ---------------------------------------------------------------- model calls

class _CountingGateway:
    def __init__(self, gateway):
        self._gateway = gateway
        self.calls = 0

    def generate_json(self, **kwargs):
        self.calls += 1
        return self._gateway.generate_json(**kwargs)


def _retry(fn: Callable[[], Any], attempts: int = 2):
    for attempt in range(attempts):
        try:
            return fn()
        except Exception:
            if attempt == attempts - 1:
                raise
            logger.warning('model call failed; retrying once', exc_info=True)


# ---------------------------------------------------------------- claim verification (RAG, before scoring)

CLAIM_VERDICTS = ('SUPPORTED', 'CONTRADICTED', 'NOT_FOUND', 'UNCLEAR')
MAX_CLAIMS = 8
MAX_CLAIM_SENTENCES = 12
CLAIM_CHECK_SCHEMA = {
    'type': 'object', 'additionalProperties': False, 'required': ['claims'],
    'properties': {'claims': {'type': 'array', 'items': {
        'type': 'object', 'additionalProperties': False,
        'required': ['sentence_index', 'claim', 'verdict', 'evidence_index', 'reason'],
        'properties': {'sentence_index': {'type': 'integer'}, 'claim': _STR,
                       'verdict': {'type': 'string', 'enum': list(CLAIM_VERDICTS)},
                       'evidence_index': {'type': 'integer'}, 'reason': _STR}}}}}
_SENTENCE_END = re.compile(r'(?<=[.!?。])\s+|(?:(?<=니다)|(?<=[어아해에예]요)|(?<=[죠다]))\s+|\n+')
_FILLER = re.compile(r'^(?:네|예|음+|어+|아+|그+|저기|그러니까|감사합니다|이상입니다)[\s,.!?…]*$')
_NUMBER = re.compile(r'\d+(?:\.\d+)?')


def claim_sentences(answers: list[str]) -> list[str]:
    """Answer text → candidate claim sentences (fillers and very short fragments dropped, ≤12)."""
    result: list[str] = []
    for text in answers:
        for piece in _SENTENCE_END.split(text or ''):
            piece = (piece or '').strip()
            if len(piece) >= 10 and not _FILLER.match(piece) and piece not in result:
                result.append(piece)
    return result[:MAX_CLAIM_SENTENCES]


def claim_evidence(doc_namespace: str | list[str] | None, sentences: list[str]) -> tuple[list[dict], list[list[int]]]:
    """Local retrieval only (BGE-M3): per sentence top-3 PROPOSAL + top-2 RFP passages, deduplicated."""
    if not doc_namespace or not sentences:
        return [], [[] for _ in sentences]
    provider = configured_embedding_provider()
    vectors = provider.embed(sentences)
    store = R.open_document_store(doc_namespace, model_id=provider.model_id, dimensions=provider.dimensions)
    evidence: list[dict] = []
    index: dict[tuple, int] = {}
    per_sentence: list[list[int]] = []
    for vector in vectors:
        picked = []
        for source, limit in (('PROPOSAL', 3), ('RFP', 2)):
            for match in store.query(vector=vector.vector, filters={'source_type': source}, limit=limit):
                meta = dict(match.get('metadata') or {})
                key = tuple(str(meta.get(k) or '') for k in R.EVIDENCE_KEYS)
                if not key[3].strip():
                    continue
                if key not in index:
                    index[key] = len(evidence)
                    evidence.append(meta)
                if index[key] not in picked:
                    picked.append(index[key])
        per_sentence.append(picked)
    return evidence, per_sentence


def _numbers(text: str) -> set[str]:
    return set(_NUMBER.findall((text or '').replace(',', '')))


def verify_claims(claims: list[dict], evidence: list[dict], *,
                  partial_candidates: dict[int, list[int]] | None = None) -> list[dict]:
    """Deterministic guards over the fact-checker output."""
    result = []
    for claim in claims[:MAX_CLAIMS]:
        sentence_index = claim.get('sentence_index')
        verdict = claim['verdict'] if claim['verdict'] in CLAIM_VERDICTS else 'UNCLEAR'
        index = claim.get('evidence_index')
        candidates = (partial_candidates or {}).get(sentence_index)
        # 부분 검색에서는 다른 문장의 후보 인용을 확인 근거로 쓰지 않는다.
        ref = evidence[index] if (type(index) is int and 0 <= index < len(evidence)
                                  and (candidates is None or index in candidates)) else None
        if verdict == 'CONTRADICTED' and ref is None:
            verdict = 'NOT_FOUND'
        if verdict == 'SUPPORTED' and (ref is None or not _numbers(claim['claim']) <= _numbers(str(ref.get('quote')))):
            verdict = 'UNCLEAR'
        result_item = {'sentence_index': sentence_index, 'claim': str(claim['claim'])[:120],
                       'verdict': verdict, 'reason': str(claim.get('reason') or ''),
                       'evidence': ref if verdict != 'NOT_FOUND' else None}
        if candidates is not None and verdict in ('NOT_FOUND', 'UNCLEAR'):
            # 빠진 원문이 있으므로 검색 결과의 부재를 답변 오류로 판정하지 않는다.
            result_item.update(verdict='UNCLEAR', reason=PARTIAL_CLAIM_REASON, evidence=None, partial_unverified=True)
        result.append(result_item)
    return result


def check_claims(gateway, thread: dict, doc_namespace: str | list[str] | None, *,
                 claim_retriever: ClaimRetriever | None = None) -> list[dict]:
    """The claim_check node body: the bounded agent when PTSSAM_AGENT_CLAIM_CHECK is on (falls back to
    check_claims_baseline on any failure), otherwise exactly check_claims_baseline. Never raises."""
    from . import agent_loop
    if claim_retriever is not None:
        return check_claims_baseline(gateway, thread, doc_namespace, claim_retriever=claim_retriever)
    if not agent_loop.flag_on('PTSSAM_AGENT_CLAIM_CHECK'):
        return check_claims_baseline(gateway, thread, doc_namespace)
    try:
        from . import agent_nodes
        return agent_nodes.claims_with_agent(gateway, thread, doc_namespace,
                                             agent_nodes.vector_search(doc_namespace))[0]
    except Exception:
        logger.warning('claim check agent wrapper failed for %s', thread['root'].get('id'), exc_info=True)
        return check_claims_baseline(gateway, thread, doc_namespace)


def claim_answers(thread: dict) -> list[str]:
    return [entry['text'] for entry in thread['entries'] if entry['kind'] == 'ANSWER']


def claim_payload(question: str, sentences: list[str], evidence: list[dict], per_sentence: list[list[int]],
                  quote_chars: int | None = None) -> dict:
    return {'question': question,
            'sentences': [{'index': i, 'text': text,
                           'evidence': [{'n': n, 'source_type': evidence[n].get('source_type'),
                                         'locator': evidence[n].get('locator'),
                                         'section': evidence[n].get('section') or '',
                                         'quote': (evidence[n].get('quote') if quote_chars is None
                                                   else str(evidence[n].get('quote') or '')[:quote_chars])}
                                        for n in per_sentence[i]]}
                          for i, text in enumerate(sentences)]}


def check_claims_baseline(gateway, thread: dict, doc_namespace: str | list[str] | None, *,
                          claim_retriever: ClaimRetriever | None = None) -> list[dict]:
    """One neutral fact-check call per question thread. Never raises: a failure means no claim checks."""
    try:
        sentences = claim_sentences(claim_answers(thread))
        if not sentences:
            return []
        partial_sentences = set()
        if claim_retriever is not None:
            evidence, per_sentence, partial_sentences = claim_retriever(sentences)
        else:
            evidence, per_sentence = claim_evidence(doc_namespace, sentences)
        if not evidence and not partial_sentences:
            return []
        payload = claim_payload(thread['root']['question_text'], sentences, evidence, per_sentence)
        with log_context(purpose='report_claim_check'):
            result = _retry(lambda: gateway.generate_json(task='judge_evaluation', schema_name='ptssam_round_claim_check',
                                                          schema=CLAIM_CHECK_SCHEMA, system_prompt=CLAIM_CHECK_PROMPT,
                                                          payload=payload))
        raw_claims = result.data['claims'][:MAX_CLAIMS]
        scoped_claims = raw_claims
        if partial_sentences:
            scoped_claims = [claim for claim in raw_claims if type(claim['sentence_index']) is int
                             and 0 <= claim['sentence_index'] < len(sentences)]
        checked = verify_claims(scoped_claims, evidence,
                                partial_candidates={index: per_sentence[index] for index in partial_sentences})
        if len(scoped_claims) < len(raw_claims):
            # 번호가 잘못된 판정은 버리고, 아직 판정이 없는 부분 검색 문장은 확인 보류한다.
            covered = {claim['sentence_index'] for claim in scoped_claims}
            remaining = MAX_CLAIMS - len(checked)
            checked.extend({'sentence_index': index, 'claim': sentences[index][:120], 'verdict': 'UNCLEAR',
                            'reason': PARTIAL_CLAIM_REASON, 'evidence': None, 'partial_unverified': True}
                           for index in sorted(partial_sentences - covered)[:remaining])
        return checked
    except Exception:
        logger.warning('claim check failed for %s; scoring without claim checks', thread['root'].get('id'), exc_info=True)
        return []


def claims_for_model(claim_checks: list[dict]) -> list[dict]:
    return [{'claim': item['claim'], 'verdict': item['verdict'], 'reason': item['reason'],
             'evidence': ({key: item['evidence'].get(key) for key in ('source_type', 'locator', 'section', 'quote')}
                          if item.get('evidence') else None),
             **({'partial_unverified': True} if item.get('partial_unverified') else {})} for item in claim_checks or []]


def claim_summary(claim_checks: list[dict]) -> dict[str, int]:
    verdicts = [item['verdict'] for item in claim_checks or []]
    return {'supported': verdicts.count('SUPPORTED'), 'contradicted': verdicts.count('CONTRADICTED'),
            'not_found': verdicts.count('NOT_FOUND'), 'unclear': verdicts.count('UNCLEAR')}


def known_gap(root: dict) -> dict | None:
    gap = root.get('gap')
    if not isinstance(gap, dict):
        return None
    return {key: gap.get(key) for key in ('status', 'requirement', 'reason', 'severity', 'rfp_ref', 'proposal_refs')}


def _gap_refs(root: dict) -> list[dict]:
    gap = root.get('gap') if isinstance(root.get('gap'), dict) else {}
    refs = [gap.get('rfp_ref')] + list(gap.get('proposal_refs') or [])
    return [ref for ref in refs if isinstance(ref, dict) and ref.get('quote')]


def judge_perspective(judge: dict, root: dict, items: dict[str, dict]) -> dict:
    """What makes one judge's scoring different from the other four: domain, items, persona, expertise."""
    item_names = [items[key]['name'] for key in judge.get('item_keys') or [] if key in items]
    owned = [item.get('name') for key, item in items.items() if item.get('judge_key') == judge['key'] and item.get('name')]
    return {'judge_key': judge['key'], 'name': judge.get('name') or '', 'focus': judge.get('focus') or '',
            'base_role': judge.get('base_role') or '', 'item_names': list(dict.fromkeys(item_names + owned)),
            'persona': judge.get('persona_prompt') or '',
            'is_domain_expert': judge['key'] in (root.get('expert_roles') or []),
            'asked_by_you': judge['key'] == root.get('asker'),
            'question_item_is_yours': bool(root.get('item_key')) and (
                root.get('item_key') in (judge.get('item_keys') or [])
                or (items.get(root.get('item_key')) or {}).get('judge_key') == judge['key'])}


def judge_scoring_request(judge: dict, root: dict, dialogue: list[dict], evidence: list[dict],
                          items: dict[str, dict], claim_checks: list[dict] | None = None) -> tuple[str, dict]:
    perspective = judge_perspective(judge, root, items)
    role = '이 질문 분야의 전문가 위원' if perspective['is_domain_expert'] else '이 질문에서는 비전문가 위원'
    prompt = (f"{JUDGE_INDICATOR_PROMPT}\n\n당신은 {judge['key']} {perspective['name']}입니다 ({role}).\n"
              f"담당 분야: {perspective['focus']}\n"
              f"담당 RFP 평가 항목: {', '.join(perspective['item_names']) or '없음'}\n"
              f"Persona:\n{perspective['persona']}\n\n"
              f"이 분야 심사위원의 관점으로만 채점하고, 다른 위원과 같은 점수를 주려고 하지 마십시오.\n"
              f"프롬프트 버전: {ROUND_PROMPT_VERSION}")
    payload = {'judge_key': judge['key'], 'question_id': root['id'], 'criterion_key': root['criterion_key'],
               'rfp_item': (items.get(root.get('item_key')) or {}).get('name'), 'asked_by': root['asker'],
               'judge_perspective': perspective, 'dialogue': dialogue, 'source_evidence': evidence,
               'claim_checks': claims_for_model(claim_checks)}
    gap = known_gap(root)
    if gap:
        payload['known_gap'] = gap
    return prompt, payload


def _score_thread(gateway, thread: dict, judges: list[dict], items: dict[str, dict], evidence: list[dict],
                  claim_checks: list[dict] | None = None) -> dict:
    root = thread['root']
    judge_map = {judge['key']: judge for judge in judges}
    dialogue = _dialogue(thread, judge_map)
    model_evidence = R.evidence4(evidence)
    has_deferred = any(claim.get('partial_unverified') for claim in claim_checks or [])
    scoreable_checks = [claim for claim in claim_checks or []
                        if claim['verdict'] in ('SUPPORTED', 'CONTRADICTED', 'NOT_FOUND')]

    def one(judge):
        prompt, payload = judge_scoring_request(judge, root, dialogue, model_evidence, items, claim_checks)
        try:
            with log_context(purpose=f"report_judge_scoring:{judge['key']}"):
                result = _retry(lambda: gateway.generate_json(task='judge_evaluation', schema_name='ptssam_round_judge_scores',
                                                              schema=JUDGE_INDICATOR_SCHEMA, system_prompt=prompt, payload=payload))
            scores = result.data['scores']
        except Exception:
            logger.exception('judge %s scoring failed for %s', judge['key'], root['id'])
            return judge['key'], None

        if has_deferred and scoreable_checks:
            # 혼합 답변의 정확성만 별도로 채점해 보류 주장과 원래 답변이 입력에 섞이지 않게 한다.
            # 판정 모델의 자유문 사유도 보류 주장을 되풀이할 수 있으므로 분리 채점에서 제외한다.
            accuracy_payload = {'judge_perspective': payload['judge_perspective'],
                                'claim_checks': [{key: item[key] for key in ('claim', 'verdict', 'evidence')}
                                                 for item in claims_for_model(scoreable_checks)]}
            try:
                with log_context(purpose=f"report_partial_accuracy:{judge['key']}"):
                    accuracy = _retry(lambda: gateway.generate_json(
                        task='judge_evaluation', schema_name='ptssam_round_partial_accuracy',
                        schema=PARTIAL_ACCURACY_SCHEMA, system_prompt=PARTIAL_ACCURACY_PROMPT,
                        payload=accuracy_payload))
                scores = {**scores, 'accuracy': accuracy.data['accuracy']}
            except Exception:
                logger.exception('judge %s partial accuracy scoring failed for %s', judge['key'], root['id'])
                scores = {**scores, 'accuracy': {'applicable': False, 'reason': PARTIAL_CLAIM_REASON}}
        return judge['key'], scores

    with ThreadPoolExecutor(max_workers=max(1, len(judges)), thread_name_prefix='round-judge') as pool:
        raw = dict(pool.map(bind(one), judges))
    scored = {key: _off_topic_guard(value) for key, value in raw.items() if value is not None}
    if not judges or len(scored) < len(judges):
        raise RuntimeError(f"질문 {thread['no']}번 채점에 실패했습니다(참여 심사위원 {len(judges)}명 중 {len(scored)}명만 응답).")
    scores, avg, exact = {}, {}, {}
    all_deferred = has_deferred and not scoreable_checks
    for ind in INDICATORS:
        voters = {key: value for key, value in sorted(scored.items()) if value[ind].get('applicable', True) is not False}
        if ind == 'accuracy' and (all_deferred or len(voters) * 2 <= len(scored)):
            # 모든 사실 확인이 보류되면 심사위원 점수와 관계없이 정확성을 평균에서 제외한다.
            off_topic = sum(1 for value_ in scored.values() if value_[ind].get('off_topic')) * 2 > len(scored)
            reason = PARTIAL_CLAIM_REASON if all_deferred else OFF_TOPIC_REASON if off_topic else NA_REASON
            reasons = {key: reason if all_deferred else value_[ind]['reason'] for key, value_ in sorted(scored.items())}
            scores[ind] = {'by_judge': {key: None for key in scored}, 'excluded': [], 'protected': [], 'avg': None,
                           'not_applicable': True, 'reason': reason, 'reasons': reasons}
            avg[ind] = None
            exact[ind] = None
            continue
        by_judge = {key: int(value[ind]['score']) for key, value in voters.items()}
        # 인원 수·모드(연습/실전) 구분 없이 참여 위원 전원 단순 평균으로 집계한다.
        agg = plain_indicator_mean(by_judge, decimals=6)
        value = round_half_up_int(agg.avg)   # stored/returned: integer 1–10; exact mean kept only internally
        reasons = {key: value_[ind]['reason'] for key, value_ in sorted(scored.items())}
        # The shown reason: the (first) protected expert's; otherwise the judge closest to the average.
        voice = agg.protected[0] if agg.protected else min(by_judge, key=lambda k: (abs(by_judge[k] - agg.avg), k))
        scores[ind] = {'by_judge': by_judge, 'excluded': list(agg.excluded), 'protected': list(agg.protected),
                       'avg': value, 'reason': reasons[voice], 'reasons': reasons}
        avg[ind] = value
        exact[ind] = agg.avg
    return {'scores': scores, 'avg': avg, 'exact_avg': exact, 'missing_judges': sorted(set(judge_map) - set(scored))}


def _off_topic_guard(scores: dict) -> dict:
    """한 위원의 설득력이 OFF_TOPIC_PERSUASION 이하면 그 위원의 정확성은 해당 없음(질문과 무관한 답변)."""
    persuasion = (scores.get('persuasion') or {}).get('score')
    accuracy = scores.get('accuracy') or {}
    if not isinstance(persuasion, int) or persuasion > OFF_TOPIC_PERSUASION or accuracy.get('applicable') is False:
        return scores
    return {**scores, 'accuracy': {**accuracy, 'applicable': False, 'off_topic': True,
                                   'reason': f"{OFF_TOPIC_REASON} (설득력 {persuasion}점) {accuracy.get('reason') or ''}".strip()}}


def _ground_refs(refs: list[dict], evidence: list[dict]) -> list[dict]:
    """Map model-cited refs back to the provided evidence (full metadata); drop anything not provided."""
    grounded = []
    for ref in refs:
        for item in evidence:
            same_place = (str(item.get('file_id')) == ref.get('file_id') and str(item.get('locator')) == ref.get('locator'))
            quote = (ref.get('quote') or '').strip()
            if same_place and quote and (quote in str(item.get('quote')) or str(item.get('quote')) in quote):
                if item not in grounded:
                    grounded.append(item)
                break
    return grounded


def coaching_context(thread: dict, judges: list[dict], items: dict[str, dict], evidence: list[dict], scored: dict,
                     claim_checks: list[dict] | None = None) -> dict:
    """Prompt + payload shared by the expert coaching draft and its audit for one question thread."""
    root = thread['root']
    judge_map = {judge['key']: judge for judge in judges}
    writers = [key for key in root.get('expert_roles') or [] if key in judge_map] or [root['asker']]
    personas = '\n\n'.join(f"[{key} {judge_map[key].get('name', '')} · {judge_map[key].get('focus', '')}]\n"
                           f"{judge_map[key].get('persona_prompt') or ''}" for key in writers)
    summary = {ind: {'avg': scored['scores'][ind]['avg'], 'reason': scored['scores'][ind]['reason']} for ind in INDICATORS}
    model_evidence = R.evidence4(evidence)
    return {'question_id': root['id'], 'writers': writers, 'summary': summary, 'model_evidence': model_evidence,
            'system': (f"{EXPERT_COACHING_PROMPT}\n\n전문 심사위원 Persona:\n{personas}\n\n{INDICATOR_RUBRIC}"
                       f"\n\n프롬프트 버전: {ROUND_PROMPT_VERSION}"),
            'payload': {'question_id': root['id'], 'criterion_key': root['criterion_key'],
                        'rfp_item': (items.get(root.get('item_key')) or {}).get('name'),
                        'dialogue': _dialogue(thread, judge_map), 'scores_summary': summary,
                        'source_evidence': model_evidence, 'claim_checks': claims_for_model(claim_checks),
                        'known_gap': known_gap(root), 'rewrite_instructions': None}}


def draft_coaching(gateway, ctx: dict, instructions: str | None) -> dict:
    """Expert feedback + model answer ("이렇게 답하면 좋습니다"); rewrite_instructions on a re-draft."""
    with log_context(purpose='report_coaching'):
        result = _retry(lambda: gateway.generate_json(task='judge_evaluation', schema_name='ptssam_round_coaching',
                                                      schema=COACHING_SCHEMA, system_prompt=ctx['system'],
                                                      payload={**ctx['payload'], 'rewrite_instructions': instructions}))
    return result.data


def audit_coaching(gateway, ctx: dict, current: dict, revision: int) -> FeedbackAudit:
    """Auditor check against the evidence; REWRITE past MAX_REWRITES becomes HUMAN_REVIEW (cap_audit_revisions)."""
    with log_context(purpose='report_audit'):
        result = _retry(lambda: gateway.generate_json(
            task='feedback_audit', schema_name='ptssam_round_coaching_audit', schema=COACHING_AUDIT_SCHEMA,
            system_prompt=f'{COACHING_AUDIT_PROMPT}\n\n프롬프트 버전: {ROUND_PROMPT_VERSION}',
            payload={'question_id': ctx['question_id'], 'dialogue': ctx['payload']['dialogue'],
                     'scores_summary': ctx['summary'], 'feedback': current['feedback'],
                     'model_answer': current['model_answer'], 'claims': current['claims'],
                     'feedback_evidence_refs': current['evidence_refs'], 'source_evidence': ctx['model_evidence'],
                     'claim_checks': ctx['payload'].get('claim_checks') or [], 'revision_number': revision}))
    data = result.data
    unsupported = [item['claim'] for item in data['checked_claims'] if not item['supported']]
    status = AuditStatus.PASS if data['status'] == 'PASS' and not unsupported else AuditStatus.REWRITE
    instructions = data['rewrite_instructions']
    if unsupported:
        instructions = (instructions + ' 근거로 확인되지 않은 주장: ' + '; '.join(unsupported)).strip()
    return cap_audit_revisions(FeedbackAudit(status=status, reason=data['reason'],
                                             rewrite_instructions=instructions or None, revision_number=revision),
                               max_revisions=MAX_REWRITES)


def coaching_result(current: dict, status: str, reason: str | None, revision: int, evidence: list[dict]) -> dict:
    audit_out = {'status': 'PASSED' if status == AuditStatus.PASS.value else 'HUMAN_REVIEW', 'revisions': revision}
    if status != AuditStatus.PASS.value:
        audit_out['reason'] = reason
    return {'title': current['headline'].strip(), 'feedback': current['feedback'].strip(),
            'praise_short': str(current.get('praise_short') or '').strip(),
            'improve_short': str(current.get('improve_short') or '').strip(),
            'model_answer': current['model_answer'].strip(),
            'evidence_refs': _ground_refs(current['evidence_refs'], evidence), 'audit': audit_out}


def coaching_failure(question_id: str, exc: Exception) -> dict:
    logger.error('coaching failed for %s: %s: %s', question_id, type(exc).__name__, exc)
    return {'title': None, 'feedback': None, 'praise_short': '', 'improve_short': '',
            'model_answer': None, 'evidence_refs': [],
            'audit': {'status': 'HUMAN_REVIEW', 'revisions': 0, 'reason': f'피드백 생성 실패: {type(exc).__name__}'}}


def _coach_thread(gateway, thread: dict, judges: list[dict], items: dict[str, dict], evidence: list[dict],
                  scored: dict) -> dict:
    """Draft → audit → (rewrite ≤2) loop without LangGraph (same steps as the report graph's question subgraph)."""
    ctx = coaching_context(thread, judges, items, evidence, scored)
    try:
        current = draft_coaching(gateway, ctx, None)
        revision = 0
        while True:
            verdict = audit_coaching(gateway, ctx, current, revision)
            if verdict.status in (AuditStatus.PASS, AuditStatus.HUMAN_REVIEW):
                break
            current = draft_coaching(gateway, ctx, verdict.rewrite_instructions)
            revision += 1
    except Exception as exc:
        return coaching_failure(ctx['question_id'], exc)
    return coaching_result(current, verdict.status.value, verdict.reason, revision, evidence)


_RICH_EVIDENCE_KEYS = (
    'element_id', 'page', 'logical_page', 'bbox', 'char_start', 'char_end',
    'source_type', 'be_chunk_id', 'be_file_id', 'file_name',
)


def _rehydrate_evidence(picked: list[dict], pool: list[dict]) -> list[dict]:
    """코칭 LLM이 4키(file_id, source_type, locator, quote)로 반환한 근거에 원본 pool의 위치 메타를 복원한다."""
    by_exact: dict[tuple, dict] = {}
    by_flq: dict[tuple, dict] = {}
    by_fq: dict[tuple, list[dict]] = {}
    for ref in pool or []:
        if not isinstance(ref, dict):
            continue
        exact = tuple(str(ref.get(k) or '') for k in R.EVIDENCE_KEYS)
        flq = (str(ref.get('file_id') or ''), str(ref.get('locator') or ''), str(ref.get('quote') or ''))
        fq = (str(ref.get('file_id') or ''), str(ref.get('quote') or ''))
        by_exact.setdefault(exact, ref)
        by_flq.setdefault(flq, ref)
        by_fq.setdefault(fq, []).append(ref)

    out = []
    for ref in picked or []:
        if not isinstance(ref, dict):
            continue
        exact = tuple(str(ref.get(k) or '') for k in R.EVIDENCE_KEYS)
        flq = (str(ref.get('file_id') or ''), str(ref.get('locator') or ''), str(ref.get('quote') or ''))
        fq = (str(ref.get('file_id') or ''), str(ref.get('quote') or ''))
        source = by_exact.get(exact) or by_flq.get(flq)
        if source is None:
            candidates = by_fq.get(fq) or []
            if len(candidates) == 1:
                source = candidates[0]
        merged = dict(ref)
        if source is not None:
            for k in (*_RICH_EVIDENCE_KEYS, 'section'):
                if merged.get(k) is None and source.get(k) is not None:
                    merged[k] = source[k]
        out.append(merged)
    return out


def _evidence_out(refs: list[dict], names: dict[str, str], project_id: str | None = None) -> list[dict]:
    def section(ref):
        if ref.get('section') or not project_id or not ref.get('file_id'):
            return ref.get('section') or ''
        from .proposals import evidence_section  # lazy: proposals imports round_reports for list summaries
        return evidence_section(project_id, str(ref['file_id']), str(ref.get('locator') or ''))
    # BE 청크의 fileId와 위치는 이미 원본 ID 기준이다.
    out = []
    for ref in refs:
        if ref.get('be_chunk_id') is not None:
            out.append(dict(ref))
            continue
        item = {'file_id': ref.get('file_id'), 'file_name': names.get(str(ref.get('file_id'))) or ref.get('file_name'),
                'locator': ref.get('locator'), 'section': section(ref), 'quote': ref.get('quote')}
        for k in _RICH_EVIDENCE_KEYS:
            if k == 'source_type' and not ref.get('be_file_id'):
                continue
            if k not in item and ref.get(k) is not None:
                item[k] = ref[k]
        out.append(item)
    return out


# ---------------------------------------------------------------- aggregation

def item_table(questions: list[dict], evaluation_items: list[dict], judges: dict[str, dict]) -> list[dict]:
    rows = []
    known = {item.get('key') for item in evaluation_items}
    groups = [(item, [q for q in questions if q['item_key'] == item.get('key')]) for item in evaluation_items]
    outside = [q for q in questions if q['item_key'] not in known]
    if outside:
        groups.append(({'key': None, 'name': '항목 외', 'points': None, 'judge_key': None}, outside))
    for item, members in groups:
        row = {'item_key': item.get('key'), 'name': item.get('name'), 'points': item.get('points'),
               'judge_name': (judges.get(item.get('judge_key')) or {}).get('name'), 'question_count': len(members)}
        for ind in INDICATORS:
            row[ind] = _int_mean([q['avg'][ind] for q in members])
        rows.append(row)
    return rows


def _row_mean(row: dict) -> float:
    values = [row[ind] for ind in INDICATORS if row.get(ind) is not None]
    return sum(values) / len(values) if values else float('inf')


def weakest_row(table: list[dict]) -> dict | None:
    rows = [row for row in table if row['question_count'] and row['item_key'] is not None] or \
           [row for row in table if row['question_count']]
    return min(rows, key=lambda row: (_row_mean(row), str(row['item_key']))) if rows else None


def weakest_note(table: list[dict]) -> str | None:
    row = weakest_row(table)
    if row is None:
        return None
    low = sorted([ind for ind in INDICATORS if row.get(ind) is not None],
                 key=lambda ind: (row[ind], INDICATORS.index(ind)))[:2]
    if len(low) < 2:
        return None
    return (f"{row['name']} 항목의 {label(low[0])} {row[low[0]]}, {label(low[1])} {_ro(row[low[1]])} "
            f"이번 회차에서 가장 약합니다.")  # 11.18 시안: 문장 끝 마침표


def _x2(value):
    return round_half_up_int(value * 2) if isinstance(value, (int, float)) and not isinstance(value, bool) else value


_SCORE_PHRASE = re.compile(r'(정확성|논리성|설득력|대응 ?태도)(\s*(?:은|는|이|가|:)?\s*)(\d+(?:\.\d+)?)(?!\d|\.\d)(?!\s*(?:초|%|명|량|대|개|건|년|월|일|시간|분))')


def _x2_score_text(text):
    """'정확성 2.3' → '정확성 5', '논리성 3점' → '논리성 6점' (5-point legacy wording → 1–10 integers)."""
    if not isinstance(text, str):
        return text
    def convert(match):
        value = float(match.group(3))
        if not 0 < value <= 5:          # not a 1–5 score (e.g. a count) → leave as is
            return match.group(0)
        return f"{match.group(1)}{match.group(2)}{_x2(value)}"
    return _SCORE_PHRASE.sub(convert, text)


def upgrade_report_scale(report: dict | None) -> dict | None:
    """Reports stored before the 1–10 switch (no `scale`, 1–5 with decimals) → 1–10 integers, on read.

    Doubles and rounds (half-up) indicator avgs/deltas, item-table cells, per-question avgs and judge scores;
    excluded/protected lists and texts are untouched (weakest_note is rebuilt from the converted table)."""
    if not report or report.get('scale') is not None:
        return report
    upgraded = copy.deepcopy(report)
    for value in (upgraded.get('indicators') or {}).values():
        if isinstance(value, dict):
            value['avg'], value['delta'] = _x2(value.get('avg')), _x2(value.get('delta'))
    for row in upgraded.get('item_table') or []:
        for ind in INDICATORS:
            row[ind] = _x2(row.get(ind))
    for question in upgraded.get('questions') or []:
        question['avg'] = {ind: _x2(v) for ind, v in (question.get('avg') or {}).items()}
        for score in (question.get('scores') or {}).values():
            score['by_judge'] = {judge: _x2(v) for judge, v in (score.get('by_judge') or {}).items()}
            score['avg'] = _x2(score.get('avg'))
    # Score phrases inside texts ("정확성 2.3", "논리성 3점") follow the conversion; other numbers are untouched.
    for key in ('weakest_note',):
        upgraded[key] = _x2_score_text(upgraded.get(key))
    upgraded['gap_findings'] = [_x2_score_text(text) for text in upgraded.get('gap_findings') or []]
    for question in upgraded.get('questions') or []:
        for key in ('feedback', 'model_answer'):
            question[key] = _x2_score_text(question.get(key))
        for score in (question.get('scores') or {}).values():
            score['reason'] = _x2_score_text(score.get('reason'))
            if isinstance(score.get('reasons'), dict):
                score['reasons'] = {judge: _x2_score_text(text) for judge, text in score['reasons'].items()}
    if upgraded.get('item_table'):
        upgraded['weakest_note'] = weakest_note(upgraded['item_table'])
    if upgraded.get('indicators'):
        upgraded['lowest_indicator'] = lowest_indicator(upgraded['indicators'])
    upgraded['scale'] = SCALE
    upgraded['scale_converted_from'] = 5
    return upgraded


def normalize_report(report: dict | None) -> dict | None:
    """Every read: 1–10 integers (legacy converted) and lowest_indicator derived from the displayed integers."""
    report = upgrade_report_scale(report)
    if report and report.get('indicators'):
        report = {**report, 'lowest_indicator': lowest_indicator(report['indicators'])}
    # 11.18 시안: RFP 환산 점수 · 항목별 예상 득점/판정(예전 보고서도 읽을 때 계산)
    return rfp_score.annotate_report(report)


def load_report(round_id: str) -> dict | None:
    """Stored report, always on the current 1–10 integer scale with the integer lowest-indicator rule."""
    return normalize_report(R.get_report(round_id))


def _previous_report(project_id: str, owner: str | None, round_no: int) -> dict | None:
    earlier = [row for row in R.list_rounds(project_id, owner)
               if row['state'].get('status') == 'REPORTED' and (row['state'].get('round_no') or 0) < round_no]
    return load_report(earlier[-1]['id']) if earlier else None


def lowest_indicator(indicators: dict | None) -> str | None:
    """The weakest indicator from the displayed integers; ties → first of accuracy, logic, persuasion, attitude."""
    valued = [ind for ind in INDICATORS if ((indicators or {}).get(ind) or {}).get('avg') is not None]
    return min(valued, key=lambda ind: (indicators[ind]['avg'], INDICATORS.index(ind))) if valued else None


def compose_indicators(questions: list[dict], previous: dict | None) -> tuple[dict, str | None]:
    """Round indicators: integer mean of the question integers; delta = difference of the two rounded integers."""
    indicators = {}
    for ind in INDICATORS:
        values = [q['avg'][ind] for q in questions]
        value = _int_mean(values)
        if ind == 'accuracy' and len([v for v in values if v is not None]) < len(values) * ACCURACY_MIN_COVERAGE:
            value = None   # 채점된 문항이 절반 미만: 판단할 사실 주장이 부족해 세션 정확성을 내지 않는다
        before = ((previous or {}).get('indicators') or {}).get(ind, {}).get('avg')
        indicators[ind] = {'avg': value, 'delta': value - before if value is not None and before is not None else None}
    return indicators, lowest_indicator(indicators)


def settle_round(round_id: str, owner: str | None) -> None:
    """Before a report: wait (bounded) for this process's pending judgments/STT and transcribe what is left, so
    the report scores the accurate local transcript, not the live one. In-process (round futures, section 6 of
    docs/ai-worker-architecture.md) — kept outside the report graph."""
    R.ensure_final_transcripts(round_id, owner)


def _active_judges(state: dict) -> list[dict]:
    """실제 회차에 참여한 위원만 반환한다(연습 practice.judge_keys · 일부 제외 seated 반영)."""
    judges = [j for j in state.get('judges') or [] if isinstance(j, dict) and j.get('key')]
    picked = state.get('seated') or (state.get('practice') or {}).get('judge_keys')
    if picked:
        wanted = set(picked)
        filtered = [j for j in judges if j['key'] in wanted]
        if filtered:
            return filtered
    return judges


def prepare_report(round_id: str, owner: str | None, *, settle: bool = True) -> dict:
    """Stage 1: (optionally settle the round, then) build question threads and their evidence from saved state."""
    if settle:
        settle_round(round_id, owner)
    row = R.get_round(round_id, owner)
    if row is None:
        raise KeyError(round_id)
    state = row['state']
    threads = build_threads(state)
    return {'round_id': round_id, 'project_id': row['project_id'], 'state': state, 'threads': threads,
            'judges': _active_judges(state), 'items': {item.get('key'): item for item in state.get('evaluation_items') or []},
            'evidence': {thread['root']['id']: _thread_evidence(thread, state.get('doc_namespace')) for thread in threads}}


def compose_report(ctx: dict, owner: str | None, results: dict[str, dict]) -> dict:
    """Fan-in: per-question scores/coaching → question list, indicators + deltas, item table, weakest note."""
    state, items = ctx['state'], ctx['items']
    judge_map = {judge['key']: judge for judge in ctx['judges']}
    previous = _previous_report(ctx['project_id'], owner, state['round_no'])
    names = R.file_names(ctx['project_id'])
    questions = []
    for thread in ctx['threads']:
        root = thread['root']
        result, coaching = results[root['id']]['scored'], results[root['id']]['coaching']
        kinds = [turn['kind'] for turn in thread['turns']]
        detail = root['criterion_key'].split('/', 1)[-1].strip()
        evidence_refs = (_rehydrate_evidence(coaching['evidence_refs'], ctx['evidence'][root['id']])
                         if coaching['evidence_refs']
                         else [ref for ref in ctx['evidence'][root['id']]
                               if ref in (root.get('evidence_refs') or [])][:3])
        questions.append({
            'question_id': root['id'], 'no': thread['no'], 'title': coaching['title'] or detail,
            'topic': root.get('topic') or None,
            'judge_key': root['asker'], 'item_key': root.get('item_key') if root.get('item_key') in items else None,
            'followup_count': kinds.count('FOLLOWUP'), 'interruption_count': kinds.count('INTERRUPTION'),
            'thread': thread['entries'], 'scores': result['scores'], 'avg': result['avg'],
            'evidence': _evidence_out(evidence_refs, names, ctx['project_id']),
            'feedback': coaching['feedback'],
            'praise_short': str(coaching.get('praise_short') or '').strip(),
            'improve_short': str(coaching.get('improve_short') or '').strip(),
            'model_answer': coaching['model_answer'], 'audit': coaching['audit']})
        claims = results[root['id']].get('claims') or []
        questions[-1]['claim_checks'] = [
            {'claim': item['claim'], 'verdict': item['verdict'], 'reason': item['reason'],
             'evidence': _evidence_out([item['evidence']], names, ctx['project_id'])[0] if item.get('evidence') else None}
            for item in claims]
        questions[-1]['claim_summary'] = claim_summary(claims)
        if isinstance(root.get('gap'), dict):
            gap = root['gap']
            rfp = gap.get('rfp_ref') if isinstance(gap.get('rfp_ref'), dict) else None
            questions[-1]['gap'] = {'requirement': gap.get('requirement'), 'status': gap.get('status'),
                                    'reason': gap.get('reason'),
                                    'rfp': _evidence_out([rfp], names, ctx['project_id'])[0] if rfp else None,
                                    'proposal': _evidence_out([ref for ref in gap.get('proposal_refs') or []
                                                               if isinstance(ref, dict)], names, ctx['project_id'])}
    exact = {thread['root']['id']: results[thread['root']['id']]['scored'].get('exact_avg') or {} for thread in ctx['threads']}
    def _mean_of(values):   # 정확성 N/A(None)는 빼고 평균 — 지표 수가 달라도 같은 기준으로 정렬
        values = [v for v in values if v is not None]
        return sum(values) / len(values) if values else float('inf')
    questions.sort(key=lambda q: (_mean_of(q['avg'].values()), _mean_of((exact.get(q['question_id']) or q['avg']).values()),
                                  q['no']))
    indicators, lowest = compose_indicators(questions, previous)
    table = item_table(questions, list(items.values()), judge_map)
    reported_turns = [turn for thread in ctx['threads'] for turn in thread['turns']]
    kinds = [turn['kind'] for turn in reported_turns]
    return {'scale': SCALE, 'round_no': state['round_no'], 'date': state['started_at'], 'duration_sec': state['duration_sec'],
            # counts cover the answered turns that the report evaluates (an unanswered last question is excluded)
            'counts': {'questions': kinds.count('QUESTION'), 'followups': kinds.count('FOLLOWUP'),
                       'interruptions': kinds.count('INTERRUPTION')},
            'end_reason': state.get('end_reason'), 'answered_count': R.answered_count(state),
            'claim_summary': {key: sum(q['claim_summary'][key] for q in questions)
                              for key in ('supported', 'contradicted', 'not_found', 'unclear')},
            **gap_overview(questions),
            'indicators': indicators, 'lowest_indicator': lowest,
            'item_table': table, 'weakest_note': weakest_note(table), 'questions': questions}


def gap_overview(questions: list[dict]) -> dict:
    """Round-level RFP-vs-proposal gap results: resolved = accuracy ≥ 7 (1–10) and no CONTRADICTED claim."""
    asked, findings, resolved = 0, [], 0
    for question in sorted(questions, key=lambda q: q['no']):
        if 'gap' not in question:
            continue
        asked += 1
        accuracy = question['avg']['accuracy']
        contradicted = question['claim_summary']['contradicted']
        ok = accuracy is not None and accuracy >= GAP_RESOLVED_ACCURACY and not contradicted
        resolved += ok
        requirement = str(question['gap'].get('requirement') or question['title'] or '')[:60]
        findings.append(f"{requirement} — {'해명됨' if ok else '해명 부족'} (정확성 {'해당 없음' if accuracy is None else accuracy}"
                        + (f", 원문과 다른 주장 {contradicted}건" if contradicted else '') + ')')
    return {'gap_summary': {'asked': asked, 'resolved': resolved, 'unresolved': asked - resolved},
            'gap_findings': findings}


def generate_report(round_id: str, owner: str | None, progress: Callable[[int, str], None] = lambda p, s: None,
                    *, claim_retriever: ClaimRetriever | None = None) -> tuple[dict, dict]:
    """Run the report LangGraph (round_graphs.report_graph) without saving; returns (report, timings)."""
    from .round_graphs import run_report_graph
    return run_report_graph(round_id, owner, progress=progress, persist=False, claim_retriever=claim_retriever)


def run_report_job(round_id: str, owner: str | None, *, claim_retriever: ClaimRetriever | None = None) -> None:
    with log_context(round_id=round_id, purpose='report'):
        _run_report_job(round_id, owner, claim_retriever=claim_retriever)


def finish_report(round_id: str, owner: str | None, report: dict, timings: dict) -> None:
    """Graph `save` node: store the report and mark the round REPORTED."""
    R.save_report(round_id, report)

    def finish(state):
        state.update({'status': 'REPORTED', 'report_progress': 100, 'report_stage': R.REPORT_STAGES[-1],
                      'report_error': None, 'report_finished_at': R._now(), 'report_timing': timings})
    R.update_state(round_id, owner, finish)


def _run_report_job(round_id: str, owner: str | None, *, claim_retriever: ClaimRetriever | None = None) -> None:
    def progress(value: int, stage: str):
        def apply(state):
            state['report_progress'] = max(state.get('report_progress') or 0, min(99, value))
            state['report_stage'] = stage
        R.update_state(round_id, owner, apply)

    try:
        from .round_graphs import run_report_graph
        run_report_graph(round_id, owner, progress=progress, persist=True, claim_retriever=claim_retriever)
    except KeyError:
        logger.info('round %s disappeared while its report was generated', round_id)
    except Exception as exc:
        logger.exception('round report failed for %s', round_id)

        def fail(state):
            state.update({'status': 'REPORT_FAILED', 'report_error': f'{type(exc).__name__}: {str(exc)[:300]}'})
        try:
            R.update_state(round_id, owner, fail)
        except KeyError:
            pass


# ---------------------------------------------------------------- dashboard

def _reported(project_id: str, owner: str | None) -> list[tuple[dict, dict]]:
    pairs = []
    for row in R.list_rounds(project_id, owner):
        if row['state'].get('status') == 'REPORTED':
            report = load_report(row['id'])
            if report:
                pairs.append((row, report))
    return pairs


def _avg_of(report: dict, ind: str) -> float | None:
    return ((report.get('indicators') or {}).get(ind) or {}).get('avg')


def _cosine_groups(texts: list[str]) -> list[list[float]] | None:
    try:
        vectors = [list(item.vector) for item in configured_embedding_provider().embed(texts)]
    except Exception:
        logger.exception('embedding for frequent-low grouping failed; grouping by question id only')
        return None
    result = []
    for vector in vectors:
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        result.append([v / norm for v in vector])
    return result


def frequent_low(pairs: list[tuple[dict, dict]], judges: dict[str, dict], items: dict[str, dict]) -> list[dict]:
    occurrences = []
    for row, report in pairs:
        for question in report.get('questions') or []:
            low = [ind for ind in INDICATORS if (question.get('avg') or {}).get(ind) is not None
                   and question['avg'][ind] < LOW_THRESHOLD]
            if low:
                text = next((e['text'] for e in question.get('thread') or [] if e['kind'] == 'QUESTION'), question.get('title'))
                occurrences.append({'round_no': report['round_no'], 'question_id': question['question_id'],
                                    'text': text or '', 'title': question.get('title'), 'judge_key': question.get('judge_key'),
                                    'item_key': question.get('item_key'), 'low': low})
    if not occurrences:
        return []
    parent = list(range(len(occurrences)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        parent[find(i)] = find(j)

    for i, a in enumerate(occurrences):
        for j in range(i):
            if a['question_id'] == occurrences[j]['question_id']:
                union(i, j)
    if len({o['question_id'] for o in occurrences}) > 1:
        vectors = _cosine_groups([o['text'] for o in occurrences])
        if vectors:
            for i in range(len(occurrences)):
                for j in range(i):
                    if sum(x * y for x, y in zip(vectors[i], vectors[j])) >= R.SIMILARITY_THRESHOLD:
                        union(i, j)
    groups: dict[int, list[dict]] = {}
    for index, occurrence in enumerate(occurrences):
        groups.setdefault(find(index), []).append(occurrence)
    result = []
    for members in groups.values():
        rounds_seen = {m['round_no'] for m in members}
        if len(rounds_seen) < 2:
            continue
        latest = max(members, key=lambda m: m['round_no'])
        low = [ind for ind in INDICATORS if any(ind in m['low'] for m in members)]
        result.append({'question_text': latest['text'], 'title': latest.get('title') or latest['text'], 'judge_name': (judges.get(latest['judge_key']) or {}).get('name'),
                       'item_name': (items.get(latest['item_key']) or {}).get('name') or '항목 외',
                       'count': len(rounds_seen), 'low_indicators': low, '_latest': latest['round_no']})
    result.sort(key=lambda item: (-item['count'], -item['_latest'], item['question_text']))
    for item in result:
        item.pop('_latest')
    return result


def _streak(values: list[Any]) -> int:
    if not values or values[-1] is None:
        return 0
    count = 0
    for value in reversed(values):
        if value != values[-1]:
            break
        count += 1
    return count


def insights(pairs: list[tuple[dict, dict]]) -> dict[str, list[str]]:
    caution: list[str] = []
    improve: list[str] = []
    keep: list[str] = []
    reports = [report for _, report in pairs]
    if len(reports) >= 2:
        # 같은 항목이 연속으로 가장 낮음 → 주의
        weakest = [weakest_row(report.get('item_table') or []) for report in reports]
        keys = [(row or {}).get('item_key') if row else None for row in weakest]
        streak = _streak(keys)
        if streak >= 2 and weakest[-1]:
            when = f'{streak}회 내내' if streak == len(reports) and streak >= 3 else f'최근 {streak}회 연속'
            low = min(INDICATORS, key=lambda ind: (weakest[-1][ind], INDICATORS.index(ind)))
            caution.append(f"{weakest[-1]['name']} 항목 질문이 {when} 가장 낮은 점수를 받았습니다. "
                           f"특히 {josa(label(low), '이', '가')} {weakest[-1][low]}점으로 낮습니다.")
        lowest = [lowest_indicator(report.get('indicators')) for report in reports]
        streak = _streak(lowest)
        if streak >= 2:
            when = f'{streak}회 내내' if streak == len(reports) and streak >= 3 else f'{streak}회 연속'
            caution.append(f"{josa(label(lowest[-1]), '이', '가')} {when} 네 지표 중 가장 낮습니다.")
        for ind in INDICATORS:
            before, now = _avg_of(reports[-2], ind), _avg_of(reports[-1], ind)
            if before is not None and now is not None and before - now >= DROP_DELTA:
                caution.append(f"{josa(label(ind), '이', '가')} 직전 회차보다 {before - now}점 떨어졌습니다 "
                               f"({before} → {now}).")
        for ind in INDICATORS:
            first, now = _avg_of(reports[0], ind), _avg_of(reports[-1], ind)
            if first is not None and now is not None and now - first >= IMPROVE_DELTA:
                improve.append(f"{josa(label(ind), '이', '가')} 첫 회 {first}에서 {_ro(now)} {now - first}점 올랐습니다.")
    if len(reports) >= 3:
        for ind in INDICATORS:
            recent = [_avg_of(report, ind) for report in reports[-3:]]
            if all(value is not None and value >= KEEP_THRESHOLD for value in recent):
                keep.append(f"{josa(label(ind), '은', '는')} 최근 3회 연속 {KEEP_THRESHOLD}점 이상을 유지하고 있습니다.")
    return {'caution': caution, 'improve': improve, 'keep': keep}


def dashboard(project_id: str, owner: str | None) -> dict:
    project = R.get_project(project_id, owner)
    if project is None:
        raise KeyError('제안서를 찾을 수 없습니다.')
    analysis = R.project_analysis(project)
    judges = {judge.get('key'): judge for judge in analysis.get('judges') or []}
    items = {item.get('key'): item for item in analysis.get('evaluation_items') or []}
    rows = R.list_rounds(project_id, owner)
    reports = {row['id']: load_report(row['id']) for row in rows if row['state'].get('status') == 'REPORTED'}
    pairs = [(row, reports[row['id']]) for row in rows if reports.get(row['id'])]
    return {'rounds': [{'round_id': row['id'], 'round_no': row['state']['round_no'], 'started_at': row['state']['started_at'],
                        'duration_sec': row['state'].get('duration_sec'),
                        'indicators': ({ind: _avg_of(reports[row['id']], ind) for ind in INDICATORS}
                                       if reports.get(row['id']) else None),
                        'lowest': lowest_indicator(reports[row['id']].get('indicators')) if reports.get(row['id']) else None,
                        'status': row['state']['status'],
                        # 11.18 시안: RFP 환산 점수(100점 만점)
                        'rfp_score': reports[row['id']].get('rfp_score') if reports.get(row['id']) else None,
                        # 연습/실전 탭(11.16 시안): 회차 모드와 연습 범위('custom'은 연습 모드)
                        'mode': row['state'].get('mode') or 'real',
                        'practice': (row['state'].get('practice') or {}).get('section_name'),
                        'judge_count': len(row['state'].get('seated')
                                           or (row['state'].get('practice') or {}).get('judge_keys')
                                           or row['state'].get('judges') or [])} for row in rows],
            'rfp_threshold': rfp_score.NEGOTIATION_THRESHOLD,
            'trend': {ind: [_avg_of(report, ind) for _, report in pairs] for ind in INDICATORS},
            'frequent_low': frequent_low(pairs, judges, items),
            'insights': insights(pairs)}


def proposal_latest_summary(project_id: str, owner: str | None) -> dict | None:
    """`latest` block for GET /api/proposals (helper for the proposals module); None without a report."""
    pairs = _reported(project_id, owner)
    if not pairs:
        return None
    row, report = pairs[-1]
    lowest = lowest_indicator(report.get('indicators'))
    cautions = insights(pairs)['caution']
    return {'round_id': row['id'], 'round_no': report['round_no'],
            'indicators': {ind: _avg_of(report, ind) for ind in INDICATORS},
            'lowest': ({'key': lowest, 'value': _avg_of(report, lowest),
                        'delta': report['indicators'][lowest].get('delta')} if lowest else None),
            'rfp_score': report.get('rfp_score'),
            'warning': cautions[0] if cautions else None}


@router.get('/api/proposals/{project_id}/dashboard')
async def dashboard_endpoint(project_id: str):
    owner = R._owner()
    try:
        return await asyncio.to_thread(dashboard, project_id, owner)
    except KeyError:
        return JSONResponse({'error': '제안서를 찾을 수 없습니다.'}, status_code=404)
