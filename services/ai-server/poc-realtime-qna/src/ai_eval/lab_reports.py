"""Report orchestration for the local voice lab.

Scores are actual model responses; no synthetic scores are substituted on failure.
The rubric and personas are explicitly provisional development defaults.
"""
from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from .bedrock_gateway import GatewayConfigurationError, configured_gateway
from .evaluation_workflow import EvaluationWorkflow, SessionJudge
from .reporting import JUDGE_ROLES

router = APIRouter(prefix='/api/lab')
_report_lock = threading.Lock()

DRAFT_RUBRIC = {
    'version': 'lab-draft-v1',
    'scale': '0–100 정수. 자료에 없는 사실을 단정하지 말 것.',
    'criteria': [
        '질문의 핵심을 직접 답했는가',
        '제공된 RFP와 제안서 근거에 부합하는가',
        '답변의 논리와 설명이 일관되고 구체적인가',
        '실행 가능성과 불확실성을 적절히 설명했는가',
    ],
    'note': '공식 배점과 점수 앵커가 확정되지 않은 테스트용 공통 기준',
}


def _build_report(session_id: str, session: dict[str, Any], gateway: Any) -> dict[str, Any]:
    if not session.get('ended'):
        raise ValueError('연습을 종료한 뒤 보고서를 생성할 수 있습니다.')
    history = session.get('history', [])
    if not history:
        raise ValueError('답변 기록이 없어 보고서를 생성할 수 없습니다.')
    questions = {item['id']: item for item in session['questions']}
    judges = [SessionJudge(judge_id=role, role=role) for role in JUDGE_ROLES]
    workflow = EvaluationWorkflow(gateway)
    items = []
    for record in history:
        public = record.get('question') or {}
        question = questions.get(public.get('id'))
        if not question:
            raise ValueError('답변에 연결된 원본 질문을 찾지 못했습니다.')
        transcript = record.get('transcript', '').strip()
        evidence = question.get('evidence_refs') or []
        if not transcript or not evidence:
            raise ValueError('답변 전사와 원문 근거가 있어야 평가할 수 있습니다.')
        result = workflow.evaluate_item(
            question_id=question['id'], question_text=question['question_text'],
            criterion_key=question['criterion_key'], answer_transcript=transcript,
            expert_roles=question.get('expert_roles', []), judges=judges,
            rubric=DRAFT_RUBRIC, evidence=evidence,
        )
        report = result.item_report
        by_id = {row.judge_id: row for row in result.judge_evaluations}
        scores = []
        for row in report.score_result.dispositions:
            scored = by_id[row.judge_id]
            scores.append({**asdict(row), 'role': scored.role, 'rationale': scored.rationale,
                           'evidence_refs': list(scored.evidence_refs)})
        items.append({
            'question_id': question['id'], 'question_text': question['question_text'],
            'transcript': transcript, 'criterion_key': question['criterion_key'],
            'item_score': report.score_result.item_score, 'report_ready': report.report_ready,
            'requires_human_review': report.requires_human_review, 'scores': scores,
            'expert_feedback': [asdict(row) for row in report.expert_feedback],
            'model_runs': list(result.model_runs),
        })
    return {'session_id': session_id, 'status': 'HUMAN_REVIEW' if any(item['requires_human_review'] for item in items) else 'READY',
            'rubric_version': DRAFT_RUBRIC['version'], 'rubric_note': DRAFT_RUBRIC['note'], 'items': items}


def _generate_report(session_id: str) -> dict[str, Any]:
    from . import lab_store

    # Serialize generation in this local process and reuse persisted results on retry.
    with _report_lock:
        session = lab_store.get_session(session_id)
        if session is None:
            raise KeyError('세션을 찾지 못했습니다.')
        if not session.get('ended'):
            raise RuntimeError('연습을 종료한 뒤 보고서를 생성할 수 있습니다.')
        existing = lab_store.get_report(session_id)
        if existing is not None:
            return existing
        if not session.get('history'):
            raise ValueError('답변 기록이 없어 보고서를 생성할 수 없습니다.')
        report = json.loads(json.dumps(_build_report(session_id, session, configured_gateway()), ensure_ascii=False, allow_nan=False))
        # Only publish a fully generated report. A failed item leaves no partial report.
        lab_store.set_report(session_id, report)
        return report


@router.post('/session/{session_id}/report')
async def generate_report(session_id: str):
    try:
        return await asyncio.to_thread(_generate_report, session_id)
    except KeyError:
        return JSONResponse({'error': '세션을 찾지 못했습니다.'}, status_code=404)
    except GatewayConfigurationError as exc:
        return JSONResponse({'error': str(exc)}, status_code=503)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)
    except RuntimeError as exc:
        if str(exc) == '연습을 종료한 뒤 보고서를 생성할 수 있습니다.':
            return JSONResponse({'error': str(exc)}, status_code=409)
        return JSONResponse({'error': 'AI 평가에 실패했습니다. 잠시 후 다시 시도하세요.'}, status_code=502)
    except Exception:
        return JSONResponse({'error': 'AI 평가에 실패했습니다. 잠시 후 다시 시도하세요.'}, status_code=502)


@router.get('/session/{session_id}/report')
async def get_report(session_id: str):
    from . import lab_store

    report = await asyncio.to_thread(lab_store.get_report, session_id)
    if report is None:
        return JSONResponse({'error': '생성된 보고서가 없습니다.'}, status_code=404)
    return report
