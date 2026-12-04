"""Agent pipeline (sprint 11/23): composer agent, five judge agents, question-update agent, plus the two plain
API steps (document summary, image summary) they rely on.

    일반 API      summarize_images · summarize_document           (one structured call each, no tools)
    구성 에이전트  compose_panel (tool loop → PANEL)  ·  prioritize (PRIORITIZE + expected Q&A)
    위원 에이전트  run_judge_agent ×5 (tool loop → JUDGE_QUESTION_SET, RAG over RFP / proposal / 조견표)
    업데이트 에이전트 run_question_update (luna; tool loop → QUESTION_UPDATE: 완료/미완료/보류 + 피드백 + 추가 질문)

Every agent is a bounded JSON-action loop (agent_loop.run_tool_loop) followed by one strict structured call, with a
deterministic fallback through agent_loop.run_with_fallback: a timeout / bad output / tool error never fails the
analysis or the round, it only drops the tool-gathering part (or, for the composer, falls back to the base
personas). Tools are read-only. Evidence is passed to the final call as a numbered pool and questions cite
numbers (evidence_ids), so a cited quote is always a real excerpt (no hallucinated quotes to repair).
"""
from __future__ import annotations

import base64
import json
import logging
import re
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable

from . import agent_loop as A
from .agent_prompts import (ANSWERED_CHECK_PROMPT, ANSWERED_CHECK_SCHEMA, BASE_ROLES, BUSINESS_ELEMENTS, ELEMENT_NAMES, ROLE_ELEMENTS, DOC_SUMMARY_PROMPT, DOC_SUMMARY_SCHEMA, IMAGE_SUMMARY_PROMPT,
                            IMAGE_SUMMARY_SCHEMA, JUDGE_AGENT_PROMPT, JUDGE_KEYS, JUDGE_QUESTION_SET_PROMPT,
                            JUDGE_QUESTION_SET_SCHEMA, PANEL_AGENT_PROMPT, PANEL_FINAL_PROMPT, PANEL_SCHEMA,
                            PRIORITIZE_PROMPT, PRIORITIZE_SCHEMA, QUESTION_UPDATE_AGENT_PROMPT, QUESTION_UPDATE_PROMPT,
                            QUESTION_UPDATE_SCHEMA)
from .ai_log import bind, set_log_fields

logger = logging.getLogger('ptssam.agents')

Search = Callable[[str, str, int], list]     # (query, source_type | '', limit) -> evidence metadata dicts
EVIDENCE_KEYS = ('file_id', 'source_type', 'locator', 'quote')
# BE 원문 근거(be_evidence)에만 있는 위치 정보. 근거를 옮길 때 같이 옮긴다(없으면 넣지 않음).
BE_REF_KEYS = ('element_id', 'page', 'logical_page', 'bbox', 'be_chunk_id')
POOL_QUOTE_CHARS = 700
TOOL_QUOTE_CHARS = 260


def agents_enabled(name: str) -> bool:
    """Agent flags default ON in the agent pipeline: PTSSAM_AGENT_COMPOSER / _JUDGES / _QUESTION_UPDATE."""
    return A.flag_on(name, default=True)


# ---------------------------------------------------------------- numbered evidence pool

@dataclass
class EvidencePool:
    cap: int = 40
    items: list[dict] = field(default_factory=list)

    def add(self, meta: dict) -> int | None:
        ref = {key: str(meta.get(key) or '') for key in EVIDENCE_KEYS}
        if not ref['quote'].strip() or not ref['file_id']:
            return None
        for index, item in enumerate(self.items, 1):
            if all(item[key] == ref[key] for key in EVIDENCE_KEYS):
                return index
        if len(self.items) >= self.cap:
            return None
        extra = {key: meta[key] for key in BE_REF_KEYS if meta.get(key) not in (None, '')}
        self.items.append({**ref, 'section': str(meta.get('section') or ''), **extra})
        return len(self.items)

    def brief(self, n: int, chars: int = TOOL_QUOTE_CHARS) -> dict:
        item = self.items[n - 1]
        return {'n': n, 'source_type': item['source_type'], 'locator': item['locator'],
                'section': item.get('section') or '', 'quote': item['quote'][:chars]}

    def payload(self) -> list[dict]:
        return [self.brief(n, POOL_QUOTE_CHARS) for n in range(1, len(self.items) + 1)]

    def ref(self, n: int) -> dict | None:
        if not isinstance(n, int) or not 1 <= n <= len(self.items):
            return None
        item = self.items[n - 1]
        return (ref_fields(item) | ({'section': item['section']} if item.get('section') else {}))


def ref_fields(ref: dict) -> dict:
    """질문 evidence_refs 에 남길 칸: 기본 4개 + BE 원문 위치(있을 때)."""
    return {key: ref[key] for key in EVIDENCE_KEYS} | {key: ref[key] for key in BE_REF_KEYS if key in ref}


def _query(args: dict) -> str:
    value = args.get('query', '').strip()
    if not value:
        raise A.ToolArgError('query is empty')
    return value


def _source(args: dict, allow_empty: bool = True) -> str:
    value = args.get('source_type', '').strip().upper()
    allowed = ('', 'RFP', 'PROPOSAL') if allow_empty else ('RFP', 'PROPOSAL')
    if value not in allowed:
        raise A.ToolArgError(f'source_type must be one of {allowed}, not {value!r}')
    return value


def search_tool(search: Search, pool: EvidencePool, limit: int = 5) -> A.Tool:
    def run(args: dict):
        found = search(_query(args), _source(args), limit)
        return [pool.brief(n) for n in (pool.add(meta) for meta in found) if n]
    return A.Tool('search_documents', 'RFP·제안서 원문 검색(번호 붙은 발췌 반환)', run)


def summary_tool(summaries: dict) -> A.Tool:
    def run(args: dict):
        kind = _source(args, allow_empty=False)
        summary = summaries.get(kind) or {}
        return {key: value for key, value in summary.items() if key != '_meta'} or {'note': '요약 없음'}
    return A.Tool('read_summary', 'RFP 또는 제안서 요약(JSON)', run)


def _crosswalk_brief(row: dict, pool: EvidencePool | None) -> dict:
    refs = []
    for ref in [row.get('rfp_ref'), *(row.get('proposal_refs') or [])]:
        if isinstance(ref, dict):
            n = pool.add(ref) if pool is not None else None
            refs.append({'n': n, 'source_type': ref.get('source_type'), 'locator': ref.get('locator'),
                         'quote': str(ref.get('quote') or '')[:180]})
    return {'id': row.get('id'), 'item_key': row.get('item_key'), 'item_name': row.get('item_name'),
            'requirement': row.get('requirement'), 'mandatory': row.get('mandatory'), 'status': row.get('status'),
            'severity': row.get('severity'), 'reason': row.get('reason'), 'refs': refs}


def crosswalk_tool(crosswalk: list[dict], pool: EvidencePool | None, default_ids: list[str] | None = None) -> A.Tool:
    by_id = {row.get('id'): row for row in crosswalk}

    def run(args: dict):
        ref, query = args.get('ref', '').strip(), args.get('query', '').strip()
        if ref:
            if ref not in by_id:
                raise A.ToolArgError(f'unknown crosswalk id {ref!r}')
            return _crosswalk_brief(by_id[ref], pool)
        rows = [by_id[i] for i in (default_ids or []) if i in by_id] or crosswalk
        if query:
            words = set(re.findall(r'[\w가-힣]{2,}', query))
            rows = [row for row in crosswalk if words & set(re.findall(r'[\w가-힣]{2,}', str(row.get('requirement'))))] or rows
        if not ref and not query and not default_ids:
            counts: dict[str, int] = {}
            for row in crosswalk:
                counts[row.get('status')] = counts.get(row.get('status'), 0) + 1
            return {'status_counts': counts, 'rows': [_crosswalk_brief(row, None) for row in crosswalk[:12]]}
        return [_crosswalk_brief(row, pool) for row in rows[:8]]
    return A.Tool('read_crosswalk', '조견표(RFP 요구사항 ↔ 제안서 대응 현황) 조회', run)


def _final(trace: A.AgentTrace, fn: Callable[[], Any]) -> Any:
    try:
        return A.call_with_timeout(fn, trace.remaining(), 'final')
    except A.AgentFallback:
        raise
    except Exception as exc:
        raise A.AgentFallback('final_invalid', f'{type(exc).__name__}: {exc}') from exc


# ---------------------------------------------------------------- 일반 API: image summary (vision)

def summarize_image(gateway, image, *, kind: str, nearby_text: str = '') -> tuple[dict | None, str | None]:
    """(summary, model_id) for one ExtractedImage; (None, None) when the gateway has no vision input."""
    set_log_fields(purpose='image_summary')
    try:
        result = gateway.generate_json(
            task='initial_questions', schema_name='ptssam_image_summary', schema=IMAGE_SUMMARY_SCHEMA,
            system_prompt=IMAGE_SUMMARY_PROMPT,
            payload={'document_kind': kind, 'locator': image.locator, 'nearby_text': nearby_text[:600]},
            images=[{'mime': image.mime, 'data': base64.b64encode(image.data).decode('ascii')}])
    except TypeError:            # gateway without vision support (InferenceClient, test fakes)
        return None, None
    return result.data, result.model_id


def image_excerpt_text(summary: dict) -> str:
    numbers = ', '.join(f"{item['label']} {item['value']}" for item in summary.get('numbers') or [])
    parts = [f"[그림 요약 · {summary.get('kind', 'OTHER')}] {summary.get('title', '')}".strip(),
             summary.get('summary', '')]
    if numbers:
        parts.append(f'수치: {numbers}')
    if summary.get('text_in_image'):
        parts.append(f"그림 속 글자: {summary['text_in_image']}")
    return '\n'.join(part for part in parts if part)


def summarize_images(gateway, images: list, *, kind: str, nearby: Callable[[Any], str],
                     workers: int = 4) -> list[tuple[Any, dict | None, str | None, str]]:
    """[(image, summary, model, status)] — status OK | SKIPPED (not useful) | NO_VISION | ERROR. Never raises."""
    def one(image):
        try:
            summary, model = summarize_image(gateway, image, kind=kind, nearby_text=nearby(image))
        except Exception as exc:
            logger.warning('image summary failed for %s: %s', image.locator, exc)
            return image, None, None, 'ERROR'
        if summary is None:
            return image, None, None, 'NO_VISION'
        return image, summary, model, 'OK' if summary.get('useful') else 'SKIPPED'
    if not images:
        return []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, len(images))), thread_name_prefix='img') as pool:
        return list(pool.map(bind(one), images))


# ---------------------------------------------------------------- 일반 API: document summary

DOC_SUMMARY_EVIDENCE = 60
DOC_SUMMARY_QUOTE_CHARS = 1200


def summary_evidence(excerpts: list) -> list[dict]:
    """Evenly spaced excerpts (front-loaded) plus every image summary, capped for one call."""
    images = [item for item in excerpts if ':image:' in item.locator or item.locator.startswith('image:')]
    text = [item for item in excerpts if item not in images]
    budget = max(10, DOC_SUMMARY_EVIDENCE - min(len(images), 15))
    if len(text) > budget:
        head = text[:budget // 2]
        rest = text[budget // 2:]
        step = len(rest) / (budget - len(head))
        text = head + [rest[int(i * step)] for i in range(budget - len(head))]
    chosen = text + images[:15]
    return [{'n': n, 'file_id': item.file_id, 'locator': item.locator, 'quote': item.quote[:DOC_SUMMARY_QUOTE_CHARS]}
            for n, item in enumerate(chosen, 1)]


def summarize_document(gateway, kind: str, excerpts: list) -> tuple[dict, str]:
    set_log_fields(purpose=f'{kind.lower()}_summary')
    result = gateway.generate_json(task='initial_questions', schema_name='ptssam_document_summary',
                                   schema=DOC_SUMMARY_SCHEMA, system_prompt=DOC_SUMMARY_PROMPT,
                                   payload={'document_kind': kind, 'source_evidence': summary_evidence(excerpts)})
    return result.data, result.model_id


# ---------------------------------------------------------------- 심사위원 구성 에이전트: panel

def _validate_panel(judges: list[dict], items: list[dict], crosswalk: list[dict], personas: dict) -> list[dict]:
    if [judge.get('key') for judge in judges] != list(JUDGE_KEYS) or \
            [judge.get('base_role') for judge in judges] != list(BASE_ROLES):
        raise ValueError('judges must be J1..J5 = BIZ, TEC, OPS, QSS, PRF in order')
    item_keys = [item['key'] for item in items]
    seen: set[str] = set()
    for judge in judges:
        judge['item_keys'] = [key for key in dict.fromkeys(judge.get('item_keys') or []) if key in item_keys and
                              not (key in seen or seen.add(key))]
    for key in item_keys:                               # unassigned items -> the judge with the fewest
        if key not in seen:
            min(judges, key=lambda judge: len(judge['item_keys']))['item_keys'].append(key)
    ids = {row['id'] for row in crosswalk}
    for judge in judges:
        judge['crosswalk_ids'] = [i for i in dict.fromkeys(judge.get('crosswalk_ids') or []) if i in ids]
        base = personas.get(judge['base_role'], {}).get('persona_prompt', '')
        prompt = str(judge.get('persona_prompt') or '').strip()
        judge['persona_prompt'] = (prompt if base[:40] and base[:40] in prompt else f'{base}\n{prompt}'.strip())[:2500]
        judge['focus_topics'] = [str(t)[:80] for t in judge.get('focus_topics') or []][:6]
    from .alignment import GAP_STATUSES
    assigned = {i for judge in judges for i in judge['crosswalk_ids']}
    item_owner = {key: judge for judge in judges for key in judge['item_keys']}
    for row in crosswalk:                               # every gap row reaches some judge
        if row.get('status') in GAP_STATUSES and row['id'] not in assigned:
            owner = item_owner.get(row.get('item_key')) or min(judges, key=lambda j: len(j['crosswalk_ids']))
            owner['crosswalk_ids'].append(row['id'])
    return judges


def compose_panel(gateway, *, persona_doc: dict, items: list[dict], crosswalk: list[dict], summaries: dict,
                  search: Search, fallback: Callable[[], list[dict]], flow: str = 'analysis') -> tuple[list[dict], dict]:
    """(judges, agent summary). Judges: [{key, base_role, name, focus, specialty, persona_prompt, item_keys,
    crosswalk_ids, focus_topics}]. Falls back to `fallback()` (the current composition) on any failure."""
    personas = {persona['role_key']: persona for persona in persona_doc.get('personas', [])}
    base_personas = [{'role_key': role, 'name': personas.get(role, {}).get('name', role),
                      'domain_scope': personas.get(role, {}).get('domain_scope', []),
                      'persona_prompt': personas.get(role, {}).get('persona_prompt', '')} for role in BASE_ROLES]
    compact_items = [{'key': item['key'], 'name': item['name'], 'points': item.get('points'),
                      'description': item.get('description', '')} for item in items]
    pool = EvidencePool(cap=20)
    payload = {'base_personas': base_personas, 'shared_rules': persona_doc.get('shared_rules', []),
               'evaluation_items': compact_items,
               'crosswalk': [_crosswalk_brief(row, None) for row in crosswalk[:30]],
               'summaries': {kind: {k: v for k, v in summary.items() if k in ('title', 'overview', 'risks')}
                             for kind, summary in summaries.items()}}
    tools = [summary_tool(summaries), crosswalk_tool(crosswalk, pool), search_tool(search, pool, 4)]

    def final(observations: list[dict]) -> list[dict]:
        result = gateway.generate_json(task='initial_questions', schema_name='ptssam_panel_composition',
                                       schema=PANEL_SCHEMA, system_prompt=PANEL_FINAL_PROMPT,
                                       payload={**payload, 'observations': observations})
        return _validate_panel(result.data['judges'], items, crosswalk, personas)

    def agent(trace: A.AgentTrace):
        set_log_fields(purpose='composer_panel')
        observations = A.run_tool_loop(gateway, trace, task='initial_questions', schema_name='ptssam_panel_action',
                                       system_prompt=PANEL_AGENT_PROMPT, payload=payload, tools=tools)
        return _final(trace, lambda: final(observations))

    if not agents_enabled('PTSSAM_AGENT_COMPOSER'):
        try:
            set_log_fields(purpose='composer_panel')
            return final([]), {'mode': 'no_tools'}
        except Exception:
            logger.exception('panel composition failed; using the base personas')
            return fallback(), {'mode': 'fallback', 'fallback_reason': 'error'}
    return A.run_with_fallback(flow=flow, step='composer_panel', purpose='composer_panel', agent=agent,
                               fallback=fallback, trace_input={'items': len(items), 'crosswalk': len(crosswalk)},
                               limits=A.Limits.for_agent('COMPOSER', max_tool_calls=4, timeout_sec=120))


# ---------------------------------------------------------------- 심사위원 에이전트 ×5

def judge_target_count() -> int:
    import os
    try:
        value = int(os.environ.get('PTSSAM_JUDGE_QUESTIONS', '').strip() or 12)
    except ValueError:
        return 12
    return value if 3 <= value <= 30 else 12


def _seed_pool(judge: dict, items: list[dict], crosswalk: list[dict], search: Search) -> EvidencePool:
    pool = EvidencePool(cap=40)
    by_id = {row['id']: row for row in crosswalk}
    be_native = getattr(search, 'be_native', False)
    for cid in judge.get('crosswalk_ids') or []:
        row = by_id.get(cid)
        if row:
            for ref in [row.get('rfp_ref'), *(row.get('proposal_refs') or [])[:2]]:
                if not isinstance(ref, dict):
                    continue
                if not be_native:
                    pool.add(ref)
                    continue
                # 대조표 근거는 분석 때 AI 가 자른 조각이다. BE 원문 근거를 쓰는 중이면 같은 문장으로 BE 원문을 찾아 넣는다.
                try:
                    for meta in search(str(ref.get('quote') or '')[:300], str(ref.get('source_type') or ''), 1):
                        pool.add(meta)
                except Exception:
                    logger.warning('seed crosswalk search failed for %s', judge.get('key'), exc_info=True)
    names = {item['key']: f"{item['name']} {item.get('description', '')}" for item in items}
    queries = [names[key] for key in judge.get('item_keys') or [] if key in names] + list(judge.get('focus_topics') or [])
    for query in queries[:8]:
        for source in ('RFP', 'PROPOSAL'):
            try:
                for meta in search(query, source, 2):
                    pool.add(meta)
            except Exception:
                logger.warning('seed search failed for %s', judge.get('key'), exc_info=True)
    return pool


# 검수(11/24, 61문항): 모범답안 52개가 "제안서 발췌에는 명시되지 않았습니다"였고 그중 41개가 오답이었다.
# 검색 조각은 제안서 전체가 아니므로 '조각에 없음'을 '제안서에 없음'으로 말하는 문장을 지운다.
_EXCERPT_CLAIM = re.compile(r'[^.!?。\n]*(?:발췌|축약본|주어진\s*자료|제시된\s*(?:자료|내용|근거)|제공된\s*(?:자료|문서|근거))'
                            r'[^.!?。\n]*(?:명시|기재|언급|확인|나와|포함)[^.!?。\n]*(?:않|없)[^.!?。\n]*[.!?。]?\s*')


def clean_model_answer(text: str) -> tuple[str, bool]:
    """(answer without excerpt-absence sentences, whether something was removed)."""
    cleaned = re.sub(r'[ \t]{2,}', ' ', _EXCERPT_CLAIM.sub(' ', text or '')).strip()
    return cleaned, cleaned != (text or '').strip()


def _questions_from_batch(batch: dict, pool: EvidencePool, judge: dict, crosswalk: list[dict],
                          items: list[dict]) -> list[dict]:
    rows = {row['id']: row for row in crosswalk}
    item_keys = {item['key'] for item in items}
    seen: set[str] = set()
    questions = []
    for raw in batch.get('questions') or []:
        text = str(raw.get('question_text') or '').strip()
        key = re.sub(r'\W+', '', text).casefold()
        refs = [ref for ref in (pool.ref(n) for n in raw.get('evidence_ids') or []) if ref]
        if not text or not refs or key in seen:
            continue
        seen.add(key)
        element = raw.get('business_element') if raw.get('business_element') in ELEMENT_NAMES else None
        criterion = str(raw.get('criterion_key') or '').strip()
        if '/' not in criterion or not criterion.split('/', 1)[1].strip():
            criterion = f"{ELEMENT_NAMES.get(element) or judge.get('name') or judge['key']}/{text[:24]}"
        row = rows.get(str(raw.get('crosswalk_id') or '').strip())
        item_key = str(raw.get('item_key') or '').strip()
        item_key = item_key if item_key in item_keys else (row.get('item_key') if row else None)
        answer, stripped = clean_model_answer(str(raw.get('model_answer') or ''))
        basis = 'UNCONFIRMED' if stripped or not answer else (raw.get('answer_basis') or 'SUPPORTED')
        topic = str(raw.get('topic') or '').strip()[:25] or None
        question = {
            'id': str(uuid.uuid4()), 'question_text': text, 'topic': topic, 'model_answer': answer, 'answer_basis': basis,
            'rationale': str(raw.get('rationale') or '').strip(), 'purpose': str(raw.get('rationale') or '').strip()[:200],
            'question_type': raw.get('question_type'), 'criterion_key': criterion, 'item_key': item_key or None,
            'crosswalk_id': row['id'] if row else None, 'business_element': element, 'importance': int(raw.get('importance') or 3),
            'priority': int(raw.get('importance') or 3), 'base_priority': int(raw.get('importance') or 3),
            'attitude': raw.get('attitude') or 'NEUTRAL', 'asker': judge['key'], 'expert_roles': [judge['key']],
            'category': {'key': judge['key'], 'name': judge.get('name') or ''},
            'evidence_refs': [ref_fields(ref) for ref in refs],
            'evidence_sections': [ref.get('section') or '' for ref in refs],
            'expected_qa_index': JUDGE_KEYS.index(judge['key']) + 1, 'origin': 'AGENT'}
        from .alignment import GAP_STATUSES
        if row and row.get('status') in GAP_STATUSES:
            question['gap'] = {key: row.get(key) for key in ('id', 'status', 'requirement', 'rfp_ref', 'proposal_refs',
                                                            'reason', 'severity')}
        questions.append(question)
    return questions


def judge_elements(judge: dict) -> list[dict]:
    """위원의 대표 담당 사업 요소(agent_prompts.ROLE_ELEMENTS). 기본 역할을 모르면 빈 목록."""
    codes = ROLE_ELEMENTS.get(str(judge.get('base_role') or ''), ())
    return [{'code': code, 'name': name, 'question': question}
            for code, name, question in BUSINESS_ELEMENTS if code in codes]


def run_judge_agent(gateway, *, judge: dict, items: list[dict], crosswalk: list[dict], summaries: dict,
                    search: Search, presenter_qas: list[dict] | None = None, target_count: int | None = None,
                    field_questions: list[dict] | None = None, flow: str = 'analysis',
                    progress: Callable[[int], None] | None = None) -> tuple[list[dict], dict]:
    """(questions, agent summary) for one judge. The agent gathers evidence (RAG tools); the fallback makes the
    same structured call with the seed evidence only. Raises only if that call also fails."""
    target = target_count or judge_target_count()
    pool = _seed_pool(judge, items, crosswalk, search)
    if progress:
        progress(20)
    mine = [row for row in crosswalk if row['id'] in set(judge.get('crosswalk_ids') or [])]
    payload = {'judge': {key: judge.get(key) for key in ('key', 'name', 'focus', 'specialty', 'persona_prompt',
                                                          'item_keys', 'crosswalk_ids', 'focus_topics')}
               | {'business_elements': judge_elements(judge)},
               'evaluation_items': [{'key': item['key'], 'name': item['name'], 'points': item.get('points')}
                                    for item in items if item['key'] in (judge.get('item_keys') or [])],
               'crosswalk': [_crosswalk_brief(row, None) for row in mine[:12]],
               'summaries': {kind: {k: v for k, v in summary.items() if k in ('title', 'overview', 'numbers')}
                             for kind, summary in summaries.items()},
               'presenter_expected_qa': (presenter_qas or [])[:20], 'target_count': target}
    if field_questions:   # 현장 Q&A(field_data.references): 실제 심사에서 나온 이 분야 질문
        payload['field_questions'] = field_questions[:8]
    tools = [search_tool(search, pool, 5), crosswalk_tool(crosswalk, pool, judge.get('crosswalk_ids')),
             summary_tool(summaries)]

    def final(observations: list[dict]) -> list[dict]:
        if not pool.items:
            raise ValueError('no evidence for this judge')
        result = gateway.generate_json(task='initial_questions', schema_name='ptssam_judge_question_set',
                                       schema=JUDGE_QUESTION_SET_SCHEMA, system_prompt=JUDGE_QUESTION_SET_PROMPT,
                                       payload={**payload, 'source_evidence': pool.payload(),
                                                'research_notes': [o.get('tool') for o in observations]})
        questions = _questions_from_batch(result.data, pool, judge, crosswalk, items)
        if not questions:
            raise ValueError('no grounded questions')
        return questions

    def agent(trace: A.AgentTrace):
        set_log_fields(purpose=f'judge_agent:{judge["key"]}')
        observations = A.run_tool_loop(gateway, trace, task='initial_questions', schema_name='ptssam_judge_action',
                                       system_prompt=JUDGE_AGENT_PROMPT, payload=payload, tools=tools)
        return _final(trace, lambda: final(observations))

    def fallback():
        set_log_fields(purpose=f'judge_agent:{judge["key"]}')
        return final([])

    if not agents_enabled('PTSSAM_AGENT_JUDGES'):
        questions, summary = fallback(), {'mode': 'no_tools'}
    else:
        questions, summary = A.run_with_fallback(
            flow=flow, step=f'judge_agent:{judge["key"]}', purpose=f'judge_agent:{judge["key"]}',
            agent=agent, fallback=fallback, trace_input={'judge': judge['key']},
            limits=A.Limits.for_agent('JUDGE', max_tool_calls=5, timeout_sec=150))
    if progress:
        progress(60)
    questions, check = check_answered(gateway, questions, search, judge_key=judge['key'], progress=progress)
    return questions, {**summary, 'answered_check': check}


# ---------------------------------------------------------------- 답변 여부 검사 (질문 생성 직후, 위원별 1회 호출)

def answered_check_enabled() -> bool:
    """PTSSAM_ANSWERED_CHECK (default on): 제안서 전체를 다시 검색해 이미 답이 있는 질문을 거른다."""
    return A.flag_on('PTSSAM_ANSWERED_CHECK', default=True)


def check_answered(gateway, questions: list[dict], search: Search, *, judge_key: str = '',
                   hits_per_question: int = 4, min_keep: int = 3,
                   progress: Callable[[int], None] | None = None) -> tuple[list[dict], dict]:
    """질문마다 제안서 전체 검색(PROPOSAL, top-k) → 한 번의 구조화 호출로 ANSWERED / PARTIAL / OPEN 판정.

    ANSWERED 이거나 질문의 사실 전제가 확인되지 않은 질문(premise_ok=false)은 뺀다(최소 min_keep개는 남김).
    ANSWERED·PARTIAL 은 새 조각으로 모범답안과 근거를 다시 쓴다. 실패하면 질문을 그대로 둔다(fail-soft)."""
    if not questions or not answered_check_enabled():
        return questions, {'mode': 'off'}
    pool = EvidencePool(cap=10 * hits_per_question + 10)
    items = []
    for q in questions:
        ids = []
        try:
            for meta in search(q['question_text'], 'PROPOSAL', hits_per_question):
                n = pool.add(meta)
                if n and n not in ids:
                    ids.append(n)
        except Exception:
            logger.warning('answered-check search failed for %s', judge_key, exc_info=True)
        items.append({'question_id': q['id'], 'question': q['question_text'], 'question_type': q.get('question_type'),
                      'model_answer': q.get('model_answer', '')[:600],
                      'rfp_evidence': [ref['quote'][:300] for ref in q.get('evidence_refs', [])
                                       if ref.get('source_type') == 'RFP'][:2],
                      'proposal_hits': [pool.brief(n, 500) for n in ids]})
        if progress:
            progress(60 + 15 * len(items) // len(questions))
    if not pool.items:
        return questions, {'mode': 'skipped', 'reason': 'no proposal hits'}
    try:
        set_log_fields(purpose=f'answered_check:{judge_key}')
        result = gateway.generate_json(task='initial_questions', schema_name='ptssam_answered_check',
                                       schema=ANSWERED_CHECK_SCHEMA, system_prompt=ANSWERED_CHECK_PROMPT,
                                       payload={'questions': items})
    except Exception as exc:
        logger.warning('answered check failed for %s (%s); keeping questions', judge_key, exc)
        return questions, {'mode': 'fallback', 'error': f'{type(exc).__name__}: {exc}'}
    by_id = {row['question_id']: row for row in result.data.get('results') or []}
    counts = {'ANSWERED': 0, 'PARTIAL': 0, 'OPEN': 0, 'premise_failed': 0}
    drop: list[str] = []
    for q in questions:
        row = by_id.get(q['id'])
        if not row:
            continue
        verdict = row['verdict']
        counts[verdict] += 1
        q['answer_check'] = {'verdict': verdict, 'premise_ok': bool(row.get('premise_ok', True)),
                             'reason': str(row.get('reason') or '')[:300]}
        if not row.get('premise_ok', True):
            counts['premise_failed'] += 1
        if verdict in ('ANSWERED', 'PARTIAL'):
            answer, _ = clean_model_answer(str(row.get('model_answer') or ''))
            refs = [ref for ref in (pool.ref(n) for n in row.get('hit_ids') or []) if ref]
            if answer and refs:
                q['model_answer'], q['answer_basis'] = answer, 'SUPPORTED'
                known = {tuple(r[k] for k in EVIDENCE_KEYS) for r in q['evidence_refs']}
                for ref in refs:
                    if tuple(ref[k] for k in EVIDENCE_KEYS) not in known and len(q['evidence_refs']) < 4:
                        q['evidence_refs'].append(ref_fields(ref))
                        q.setdefault('evidence_sections', []).append(ref.get('section') or '')
        if verdict == 'ANSWERED' or not row.get('premise_ok', True):
            drop.append(q['id'])
    ranked = sorted(drop, key=lambda qid: by_id[qid]['verdict'] != 'ANSWERED')   # premise-only drops go last
    keep_back = max(0, min_keep - (len(questions) - len(drop)))
    dropped = set(ranked[:len(ranked) - keep_back] if keep_back else ranked)
    kept = [q for q in questions if q['id'] not in dropped]
    return kept, {'mode': 'llm', **counts, 'dropped': len(dropped)}


# ---------------------------------------------------------------- 심사위원 구성 에이전트: priority + expected Q&A

def expected_qa_target(question_count: int, evidence_count: int) -> int:
    import os
    raw = os.environ.get('PTSSAM_EXPECTED_QA_TARGET', '').strip()
    if raw.isdigit() and 5 <= int(raw) <= 40:
        return int(raw)
    base = 10 if evidence_count < 150 else 12 if evidence_count < 300 else 15
    return max(1, min(base, question_count))


def _fallback_priorities(questions: list[dict], target: int) -> tuple[dict[str, int], list[str]]:
    priorities = {}
    for q in questions:
        bump = 1 if q.get('gap') and q['gap'].get('status') in ('CONTRADICTED', 'MISSING') else 0
        priorities[q['id']] = max(1, int(q.get('importance') or 3) - bump)
    ordered = sorted(questions, key=lambda q: (priorities[q['id']], q.get('expected_qa_index') or 0))
    chosen, per_judge = [], {}
    for q in ordered:                        # round-robin minimum two per judge, then by priority
        if per_judge.get(q['asker'], 0) < 2:
            chosen.append(q['id'])
            per_judge[q['asker']] = per_judge.get(q['asker'], 0) + 1
    minimum = len(chosen)                    # the two-per-judge floor may exceed the target
    for q in ordered:
        if len(chosen) >= target:
            break
        if q['id'] not in chosen:
            chosen.append(q['id'])
    return priorities, chosen[:max(target, minimum)]


def prioritize(gateway, *, questions: list[dict], judges: list[dict], crosswalk: list[dict], items: list[dict],
               target: int) -> tuple[dict[str, int], list[str], dict]:
    """(priority by question id, expected-Q&A question ids, summary). LLM ranking with a deterministic fallback."""
    compact = [{'question_id': q['id'], 'judge': q['asker'], 'question': q['question_text'][:200],
                'type': q.get('question_type'), 'element': q.get('business_element'), 'item_key': q.get('item_key'),
                'importance': q.get('importance'),
                'crosswalk_status': (q.get('gap') or {}).get('status')} for q in questions]
    payload = {'questions': compact, 'expected_qa_target': target,
               'judges': [{'key': j['key'], 'name': j.get('name'), 'focus': j.get('focus')} for j in judges],
               'evaluation_items': [{'key': i['key'], 'name': i['name'], 'points': i.get('points')} for i in items],
               'crosswalk_status': {row['id']: row.get('status') for row in crosswalk}}
    ids = {q['id'] for q in questions}
    try:
        set_log_fields(purpose='composer_prioritize')
        result = gateway.generate_json(task='initial_questions', schema_name='ptssam_question_priorities',
                                       schema=PRIORITIZE_SCHEMA, system_prompt=PRIORITIZE_PROMPT, payload=payload)
        priorities = {row['question_id']: int(row['priority']) for row in result.data['priorities']
                      if row['question_id'] in ids}
        fallback_p, fallback_e = _fallback_priorities(questions, target)
        for qid in ids - set(priorities):
            priorities[qid] = fallback_p[qid]
        covered = [{'question_id': row['question_id'], 'covered_by': row['covered_by']}
                   for row in result.data.get('covered') or []
                   if row['question_id'] in ids and row.get('covered_by') in ids
                   and row['covered_by'] != row['question_id']]
        expected = [row['question_id'] for row in result.data['expected_qa'] if row['question_id'] in ids]
        expected = list(dict.fromkeys(expected))
        if len(expected) < min(target, len(ids)):
            expected += [qid for qid in fallback_e if qid not in expected][:min(target, len(ids)) - len(expected)]
        return priorities, expected, {'mode': 'llm', 'covered': covered}
    except Exception as exc:
        logger.warning('question prioritisation failed (%s); using importance', exc)
        priorities, expected = _fallback_priorities(questions, target)
        return priorities, expected, {'mode': 'fallback', 'error': f'{type(exc).__name__}: {exc}'}


def dedupe_threshold() -> float | None:
    """PTSSAM_QUESTION_DEDUPE_THRESHOLD (cosine, default 0.92); 'off' or a value > 1 disables the dedupe."""
    import os
    raw = os.environ.get('PTSSAM_QUESTION_DEDUPE_THRESHOLD', '').strip().lower()
    if raw in ('off', '0', 'none'):
        return None
    try:
        value = float(raw) if raw else 0.92
    except ValueError:
        return 0.92
    return value if 0.5 <= value <= 1.0 else None


def dedupe_questions(questions: list[dict], provider, threshold: float | None = -1.0) -> list[dict]:
    """Drop near-duplicate questions across judges (cosine ≥ threshold keeps the more important one).
    Embedding failure keeps everything."""
    threshold = dedupe_threshold() if threshold == -1.0 else threshold
    if threshold is None or len(questions) < 2:
        return questions
    try:
        raw = [item.vector for item in provider.embed([q['question_text'] for q in questions])]
    except Exception:
        logger.warning('question dedupe skipped (embedding failed)', exc_info=True)
        return questions
    vectors = []
    for vector in raw:
        norm = sum(v * v for v in vector) ** 0.5 or 1.0
        vectors.append([v / norm for v in vector])
    order = sorted(range(len(questions)), key=lambda i: (questions[i].get('importance') or 3, i))
    kept: list[int] = []
    for i in order:
        if all(sum(a * b for a, b in zip(vectors[i], vectors[j])) < threshold for j in kept):
            kept.append(i)
    return [questions[i] for i in sorted(kept)]


# ---------------------------------------------------------------- 질문 업데이트 에이전트 (luna, in-round)

def _asked_tool(asked: Callable[[], list[str]]) -> A.Tool:
    def run(args: dict):
        query = _query(args)
        words = set(re.findall(r'[\w가-힣]{2,}', query))
        scored = [(len(words & set(re.findall(r'[\w가-힣]{2,}', text))), text) for text in asked()]
        return [text for score, text in sorted(scored, reverse=True) if score][:6]
    return A.Tool('check_asked_questions', '이번 회차에 이미 물었거나 대기 중인 비슷한 질문', run)


def to_judgment(data: dict, criterion_key: str) -> dict:
    """QUESTION_UPDATE output -> the legacy answerJudgment dict (hold -> unclassified) + feedback."""
    status = {'complete': 'complete', 'incomplete': 'incomplete', 'hold': 'unclassified'}[data['status']]
    return {'status': status, 'criterion_key': criterion_key, 'satisfied_points': list(data.get('satisfied_points') or []),
            'missing_points': list(data.get('missing_points') or []), 'rationale': data.get('rationale', ''),
            'confidence': float(data.get('confidence') or 0), 'update_status': data['status'],
            'feedback': data.get('feedback') or {}}


def run_question_update(gateway, *, current: dict, question_text: str, transcript: str, evidence: list[dict],
                        search: Search, crosswalk: list[dict], asked: Callable[[], list[str]],
                        followup_budget: int, term_dictionary: list | None = None,
                        flow: str = 'round') -> tuple[dict, list[dict], dict] | None:
    """(judgment, follow-up drafts, summary) or None when the agent and its no-tool call both failed (the caller
    then runs the legacy judgment). Follow-up drafts: [{question_text, purpose_type, purpose, model_answer,
    evidence_refs}]."""
    pool = EvidencePool(cap=16)
    for ref in evidence:
        pool.add(ref)
    row_id = current.get('crosswalk_id') or (current.get('gap') or {}).get('id')
    payload = {'question': question_text, 'model_answer': current.get('model_answer') or '',
               'criterion_key': current.get('criterion_key'), 'question_type': current.get('question_type'),
               'answer_transcript': transcript, 'gap': current.get('gap'),
               'followup_budget': max(0, followup_budget), 'asked_texts': asked()[-20:],
               **({'term_dictionary': term_dictionary} if term_dictionary else {})}
    tools = [search_tool(search, pool, 4), crosswalk_tool(crosswalk, pool, [row_id] if row_id else None),
             _asked_tool(asked)]

    def final(observations: list[dict]):
        result = gateway.generate_json(task='session_updates', schema_name='ptssam_question_update',
                                       schema=QUESTION_UPDATE_SCHEMA, system_prompt=QUESTION_UPDATE_PROMPT,
                                       payload={**payload, 'evidence': pool.payload()})
        data = result.data
        judgment = to_judgment(data, current['criterion_key'])
        drafts = []
        if data['status'] != 'complete':
            known = {re.sub(r'\W+', '', t).casefold() for t in payload['asked_texts']}
            for item in data.get('followups') or []:
                refs = [ref for ref in (pool.ref(n) for n in item.get('evidence_ids') or []) if ref]
                key = re.sub(r'\W+', '', item.get('question_text', '')).casefold()
                if refs and key and key not in known:
                    known.add(key)
                    drafts.append({'question_text': item['question_text'].strip(), 'purpose_type': item['purpose_type'],
                                   'purpose': item.get('purpose', ''), 'model_answer': item.get('model_answer', ''),
                                   'evidence_refs': [ref_fields(ref) for ref in refs]})
        return judgment, drafts[:max(0, followup_budget)]

    def agent(trace: A.AgentTrace):
        set_log_fields(purpose='question_update')
        observations = A.run_tool_loop(gateway, trace, task='session_updates', schema_name='ptssam_update_action',
                                       system_prompt=QUESTION_UPDATE_AGENT_PROMPT, payload=payload, tools=tools)
        return _final(trace, lambda: final(observations))

    def fallback():
        try:
            set_log_fields(purpose='question_update')
            return final([])
        except Exception:
            logger.warning('question-update call failed; the legacy judgment runs instead', exc_info=True)
            return None

    result, summary = A.run_with_fallback(
        flow=flow, step='question_update', purpose='question_update', agent=agent, fallback=fallback,
        trace_input={'question_id': current.get('id')},
        limits=A.Limits.for_agent('QUESTION_UPDATE', max_tool_calls=3, timeout_sec=25, tool_timeout_sec=6))
    if result is None:
        return None
    judgment, drafts = result
    return judgment, drafts, summary


def json_brief(value: Any, limit: int = 400) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + '…'
