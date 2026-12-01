"""현장 Q&A(실제 심사·리허설에서 나온 질문)를 위원 질문 생성에 반영한다(PTSD-271, BE PR #148).

BE 계약
  위원 생성 요청 personas[].fieldDataId   사용자가 그 위원에게 연결한 현장 자료(없으면 키가 없다)
  GET  /internal/persona-generation-jobs/{jobId}/field-data?attemptNo=&personaId=
       → data {fieldDataId, items[{fieldQuestionId, fieldCode, question, answer, sourceType, askedAt}]}
       연결한 자료 중 그 위원 분야 Q&A 전부. 연결이 없거나 작업이 끝났으면 404.
  POST /internal/persona-generation-jobs/{jobId}/field-data/search
       {attemptNo, personaId, model, queryEmbedding} → data {items[{fieldQuestionId, text, answer, sameProject, score, …}]}
       사용자의 모든 현장 자료에서 같은 분야 Q&A: 같은 프로젝트 상위 3 + 다른 프로젝트 상위 2(같은 프로젝트 먼저).
  결과 콜백·상태 응답 personas[].fieldDataId  요청 값을 그대로 돌려줘야 BE 가 '자료를 반영한 질문'으로 받는다.
       (다르면 BE 가 409 로 결과 전체를 거부한다.)

반영 방식
  - 연결한 자료(selected)는 모두 참고 질문으로 넣는다. 사용자가 이 위원에게 직접 고른 자료다.
  - 검색(similar)은 유사도 MIN_SIMILARITY 이상만 쓴다. BE 는 하한 없이 늘 최대 5건을 돌려주므로 관련 없는 질문이 섞인다.
    같은 프로젝트 질문은 SAME_PROJECT_BONUS 만큼 더해서 비교한다(같은 사업에서 실제로 나온 질문이 더 그럴듯하다).
  - 위원 에이전트 입력 field_questions 로 넘긴다: 관점·말투·우려를 참고하되 그대로 베끼지 않고, 근거는 이번 문서에서 찾는다.
  - 실패해도 질문 생성은 계속한다(현장 자료 없이). 단 fieldDataId 는 요청 값을 그대로 돌려준다.
PTSSAM_FIELD_DATA=off 이면 조회·검색을 하지 않는다(fieldDataId 반환은 계약이라 계속한다).
"""
from __future__ import annotations

import logging
import os
from typing import Any, Callable
from urllib.parse import urlencode

from .agent_loop import flag_on

logger = logging.getLogger('ptssam.field_data')

MIN_SIMILARITY = 0.6
SAME_PROJECT_BONUS = 0.05
MAX_REFERENCES = 8


def enabled() -> bool:
    return flag_on('PTSSAM_FIELD_DATA', default=True)


def min_similarity() -> float:
    try:
        return float(os.environ.get('PTSSAM_FIELD_MIN_SIMILARITY', '').strip() or MIN_SIMILARITY)
    except ValueError:
        return MIN_SIMILARITY


def field_data_id(persona: dict) -> str | None:
    value = persona.get('fieldDataId')
    return None if value in (None, '') else str(value)


def _item(raw: dict, origin: str, score: float | None = None, same_project: bool | None = None) -> dict | None:
    question = str(raw.get('question') or raw.get('text') or '').strip()
    if not question:
        return None
    out = {'question': question[:500], 'answer': str(raw.get('answer') or raw.get('answerText') or '').strip()[:500],
           'source': raw.get('sourceType'), 'origin': origin}
    if score is not None:
        out['similarity'] = round(score, 3)
    if same_project is not None:
        out['same_project'] = bool(same_project)
    return out


def selected(job_id: str, attempt_no: int, persona_id, *, get=None) -> list[dict]:
    """이 위원에게 연결한 자료의 같은 분야 Q&A. 없거나 실패하면 []."""
    from . import be_jobs
    get = get or be_jobs.get_from_be
    query = urlencode({'attemptNo': attempt_no, 'personaId': persona_id})
    got = get(f'/internal/persona-generation-jobs/{job_id}/field-data?{query}')
    if got is None:
        return []
    status, body = got
    if status != 200 or not isinstance(body, dict) or not isinstance(body.get('data'), dict):
        if status != 404:
            logger.warning('field data for persona %s → HTTP %s', persona_id, status)
        return []
    return [item for item in (_item(raw, 'SELECTED') for raw in body['data'].get('items') or []
                              if isinstance(raw, dict)) if item]


def similar(job_id: str, attempt_no: int, persona_id, query: str, *,
            post: Callable[[str, dict], tuple[int, Any]] | None = None, embed=None) -> list[dict]:
    """같은 분야 현장 질문 중 query 와 비슷한 것(하한 이상, 같은 프로젝트 가산). 실패하면 []."""
    if not query.strip():
        return []
    try:
        if embed is None:
            from .embeddings import query_embedding_provider
            provider = query_embedding_provider()
            model, vector = provider.model_id, list(provider.embed([query.strip()[:2000]])[0].vector)
        else:
            model, vector = embed(query)
        status, body = (post or _post)(f'/internal/persona-generation-jobs/{job_id}/field-data/search',
                                       {'attemptNo': attempt_no, 'personaId': str(persona_id),
                                        'model': model, 'queryEmbedding': vector})
    except Exception as exc:
        logger.warning('field data search failed for persona %s (%s: %s)', persona_id, type(exc).__name__, exc)
        return []
    if status != 200 or not isinstance(body, dict) or not isinstance(body.get('data'), dict):
        if status != 404:
            logger.warning('field data search for persona %s → HTTP %s', persona_id, status)
        return []
    floor, out = min_similarity(), []
    for raw in body['data'].get('items') or []:
        if not isinstance(raw, dict) or not isinstance(raw.get('score'), (int, float)):
            continue
        same = bool(raw.get('sameProject'))
        if raw['score'] + (SAME_PROJECT_BONUS if same else 0.0) < floor:
            continue
        item = _item(raw, 'SIMILAR', float(raw['score']), same)
        if item:
            out.append(item)
    return sorted(out, key=lambda x: -(x['similarity'] + (SAME_PROJECT_BONUS if x['same_project'] else 0.0)))


def _post(path: str, body: dict) -> tuple[int, Any]:
    import httpx
    base = os.environ.get('PTSSAM_BE_BASE_URL', '').strip().rstrip('/')
    token = (os.environ.get('DOCUMENT_JOB_CALLBACK_TOKEN', '').strip()
             or os.environ.get('PTSSAM_BE_CALLBACK_TOKEN', '').strip())
    if not base:
        return 0, None
    response = httpx.post(base + '/api' + path, json=body, timeout=8.0, trust_env=False,
                          headers={'Authorization': f'Bearer {token}', 'Accept': 'application/json'})
    try:
        return response.status_code, response.json()
    except ValueError:
        return response.status_code, None


def references(job_id: str, attempt_no: int, persona: dict, judge: dict, *, get=None, post=None, embed=None) -> list[dict]:
    """위원 에이전트에 넘길 현장 질문(연결 자료 전부 → 비슷한 질문, 같은 문장은 한 번, 최대 MAX_REFERENCES)."""
    if not enabled():
        return []
    pid = persona.get('personaId')
    picked = selected(job_id, attempt_no, pid, get=get) if field_data_id(persona) else []
    query = ' '.join(str(x) for x in (persona.get('specialty'), judge.get('focus'),
                                      *(judge.get('focus_topics') or [])[:4]) if x)
    picked += similar(job_id, attempt_no, pid, query, post=post, embed=embed)
    seen, out = set(), []
    for item in picked:
        key = ''.join(item['question'].split())
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out[:MAX_REFERENCES]
