"""LangGraph views of the two round multi-agent flows (LangGraph Studio / LangSmith).

* ``judge_graph`` — the background judgment of one answered turn (never on the /answer request path). Its input
  is the transcript: the final STT runs just before it in the same job (``rounds.judge_step_final_stt``).
  (answer_judgment ∥ similarity_candidates) → similarity_propagation (complete) | followup_generation (incomplete,
  not blocked) | – → next_question_select (only when the queue changed) → tts_prefetch.
  Propagation and follow-ups are mutually exclusive by judgment status, so they stay one conditional branch; what
  runs in parallel is the candidate nomination (embedding search over the question pool, which depends only on
  the answered question) alongside the Luna judgment.
* ``next_question_graph`` — Luna pre-selects the next question in the background (never awaited by a request):
  collect_candidates → luna_select → store_next (Redis `next`; the rule order is the fallback).
* ``report_graph`` — the 4-indicator report: prepare → fan-out per question (Send) into
  ``question_graph`` [claim_check (RAG fact-check of the answer) → judge_scoring (J1–J5 in parallel) → coaching → audit ⟲ rewrite (≤2) | human_review
  → finalize] → aggregate (item table, deltas, weakest note) → save.

Phase 3 (flags PTSSAM_AGENT_FOLLOWUP / PTSSAM_AGENT_CLAIM_CHECK, default off): followup_generation and claim_check
may gather evidence with a bounded tool loop inside the same node (``agent_nodes``); node names stay the same and
the agent shows up as a ``<node>:agent`` sub-step in the flow trace.

Nodes only call the existing step functions in ``rounds`` / ``round_reports``; behaviour, ai_log tags
(log_context / bind) and timings are the same as before. Runtime-only objects (the counting gateway,
the progress callback) travel in ``config["configurable"]``, never in graph state.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Annotated, Any, Callable, TypedDict

from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from . import round_reports as RR
from .ai_log import bind
from . import rounds as R
from ..evaluation import AuditStatus

logger = logging.getLogger('ptssam.round_graphs')


# ---------------------------------------------------------------- tracing (LangSmith; no-op without a key)

def _trace_config(name: str, metadata: dict, configurable: dict | None = None, **extra) -> dict:
    """One LangSmith trace per job: the graph run is the root, tagged with round/turn metadata."""
    config: dict[str, Any] = {'run_name': name, 'metadata': {k: v for k, v in metadata.items() if v is not None},
                              'tags': ['ptssam', name], **extra}
    if configurable:
        config['configurable'] = configurable
    return config


def _traced(fn: Callable, name: str, metadata: dict) -> Callable:
    """Run fn inside tracing.graph_context (one LangSmith trace per job; forced off without a key)."""
    def run():
        try:
            from .tracing import graph_context
        except ImportError:
            return fn()
        with graph_context(metadata=metadata, tags=['ptssam', name]):
            return fn()
    return run


# ---------------------------------------------------------------- judge graph

class JudgeState(TypedDict, total=False):
    round_id: str
    owner: str | None
    turn_id: str
    transcript: str                 # input: the answer transcript after the final STT
    allow_followups: bool
    status: str
    judgment: dict
    has_transcript: bool
    blocked: bool
    similar_candidates: list | None  # [{id, score}] nominated in parallel with the judgment (None = not computed)
    propagation_candidates: int
    followups_added: int
    next_select: dict
    agent_followups: int            # follow-up drafts the question-update agent produced with the judgment


def _answer_judgment(state: JudgeState) -> dict:
    return R.judge_step_judgment(state['round_id'], state.get('owner'), state['turn_id'], state.get('transcript'))


def _similarity_candidates(state: JudgeState) -> dict:
    # Only a transcribed answer can be complete (route_after_judgment), so skip the search without one.
    if not (state.get('transcript') or '').strip():
        return {'similar_candidates': None}
    return {'similar_candidates': R.judge_step_similar_candidates(state['round_id'], state.get('owner'),
                                                                  state['turn_id'])}


def route_after_judgment(state: JudgeState) -> str:
    if state.get('status') == 'complete' and state.get('has_transcript'):
        return 'similarity_propagation'
    if (state.get('status') == 'incomplete' and state.get('allow_followups') and state.get('has_transcript')
            and not state.get('blocked') and ((state.get('judgment') or {}).get('missing_points')
                                              or state.get('agent_followups'))):
        return 'followup_generation'
    # 보류(hold = unclassified): 질문 업데이트 에이전트가 추가 질문을 만들었을 때만 이어서 묻는다.
    if (state.get('status') == 'unclassified' and state.get('agent_followups') and state.get('allow_followups')
            and state.get('has_transcript') and not state.get('blocked')):
        return 'followup_generation'
    return 'tts_prefetch'


def _similarity_propagation(state: JudgeState) -> dict:
    return {'propagation_candidates': R.judge_step_propagation(state['round_id'], state.get('owner'), state['turn_id'],
                                                               state.get('transcript'), state.get('similar_candidates'))}


def _followup_generation(state: JudgeState) -> dict:
    return {'followups_added': R.judge_step_followups(state['round_id'], state.get('owner'), state['turn_id'],
                                                      state['judgment'], state.get('transcript'))}


def route_after_side_work(state: JudgeState) -> str:
    # Re-select the next question only when this judgment changed the queue (follow-ups or completions).
    if state.get('followups_added') or state.get('propagation_candidates'):
        return 'next_question_select'
    return 'tts_prefetch'


def _next_question_select(state: JudgeState) -> dict:
    if not R._next_select_enabled():
        return {'next_select': {'status': 'disabled'}}
    try:
        return {'next_select': run_next_question_graph(state['round_id'], state.get('owner'), 'judgment')}
    except Exception as exc:   # selection is optional: the rule order is used
        logger.warning('next-question re-selection failed: %s', exc)
        return {'next_select': {'status': 'failed'}}


def _tts_prefetch(state: JudgeState) -> dict:
    R.judge_step_prefetch(state['round_id'])
    return {}


def build_judge_graph():
    graph = StateGraph(JudgeState)
    graph.add_node('answer_judgment', _answer_judgment)
    graph.add_node('similarity_candidates', _similarity_candidates)
    graph.add_node('similarity_propagation', _similarity_propagation)
    graph.add_node('followup_generation', _followup_generation)
    graph.add_node('next_question_select', _next_question_select)
    graph.add_node('tts_prefetch', _tts_prefetch)
    graph.add_edge(START, 'answer_judgment')
    graph.add_edge(START, 'similarity_candidates')     # parallel; both finish before routing (same superstep)
    graph.add_edge('similarity_candidates', END)       # contributes state only; the branch ends here
    graph.add_conditional_edges('answer_judgment', route_after_judgment,
                                ['similarity_propagation', 'followup_generation', 'tts_prefetch'])
    graph.add_conditional_edges('similarity_propagation', route_after_side_work, ['next_question_select', 'tts_prefetch'])
    graph.add_conditional_edges('followup_generation', route_after_side_work, ['next_question_select', 'tts_prefetch'])
    graph.add_edge('next_question_select', 'tts_prefetch')
    graph.add_edge('tts_prefetch', END)
    return graph.compile()


judge_graph = build_judge_graph()


def run_judge_graph(round_id: str, owner: str | None, turn_id: str, transcript: str, allow_followups: bool) -> dict:
    """Judge one answered turn from its (final) transcript. No STT and no audio here."""
    metadata = {'round_id': round_id, 'turn_id': turn_id}
    run = _traced(lambda: judge_graph.invoke(
        {'round_id': round_id, 'owner': owner, 'turn_id': turn_id, 'transcript': transcript or '',
         'allow_followups': allow_followups},
        config=_trace_config('round_judge', metadata)), 'round_judge', metadata)
    return run()


# ---------------------------------------------------------------- next-question pre-selection graph

class NextSelectState(TypedDict, total=False):
    round_id: str
    owner: str | None
    trigger: str
    candidates: list
    version: int
    payload: dict
    choice: dict
    stored: bool


def _collect_candidates(state: NextSelectState) -> dict:
    return R.next_select_collect(state['round_id'], state.get('owner'))


def route_after_collect(state: NextSelectState) -> str:
    # With fewer than two candidates there is nothing to choose: the rule order hands out the only one.
    return 'luna_select' if len(state.get('candidates') or []) >= 2 else END


def _luna_select(state: NextSelectState) -> dict:
    try:
        return {'choice': R.next_select_call(state['payload'], state['candidates'])}
    except Exception as exc:
        logger.warning('next-question selector call failed: %s: %s', type(exc).__name__, exc)
        return {'choice': {'status': 'failed', 'error': type(exc).__name__}}


def _store_next(state: NextSelectState) -> dict:
    return {'stored': R.next_select_store(state['round_id'], state['choice'], state['version'], state['candidates'])}


def build_next_question_graph():
    graph = StateGraph(NextSelectState)
    graph.add_node('collect_candidates', _collect_candidates)
    graph.add_node('luna_select', _luna_select)
    graph.add_node('store_next', _store_next)
    graph.add_edge(START, 'collect_candidates')
    graph.add_conditional_edges('collect_candidates', route_after_collect, ['luna_select', END])
    graph.add_edge('luna_select', 'store_next')
    graph.add_edge('store_next', END)
    return graph.compile()


next_question_graph = build_next_question_graph()


def run_next_question_graph(round_id: str, owner: str | None, trigger: str) -> dict:
    metadata = {'round_id': round_id, 'trigger': trigger}
    run = _traced(lambda: next_question_graph.invoke(
        {'round_id': round_id, 'owner': owner, 'trigger': trigger},
        config=_trace_config('round_next_question', metadata)), 'round_next_question', metadata)
    result = run()
    return {'status': (result.get('choice') or {}).get('status', 'skipped'), 'stored': bool(result.get('stored')),
            'question_id': (result.get('choice') or {}).get('question_id')}


# ---------------------------------------------------------------- report graph

def _merge(left: dict | None, right: dict | None) -> dict:
    return {**(left or {}), **(right or {})}


class _Tracker:
    """Monotonic progress + stage timings across the parallel question branches."""

    def __init__(self, callback: Callable[[int, str], None], claim_retriever: RR.ClaimRetriever | None = None):
        self.callback = callback
        # 병렬 질문 중 하나라도 BE 조회에 실패하면 보고서를 BE 검증 캐시로 재사용하지 않는다.
        self.claim_retrieval_failed = threading.Event()
        self.claim_options = {}
        if claim_retriever is not None:
            def retrieve(sentences: list[str]) -> tuple[list[dict], list[list[int]]]:
                try:
                    return claim_retriever(sentences)
                except Exception:
                    self.claim_retrieval_failed.set()
                    raise

            self.claim_options['claim_retriever'] = retrieve
        self.lock = threading.Lock()
        self.total = 0
        self.scored = self.coached = 0
        self.value = 0
        self.stage = 0
        self.started = time.perf_counter()
        self.marks: dict[str, float] = {}
        self.claim_futures: dict[str, Any] = {}   # question_id -> Future (fact checks started early in prepare)

    def report(self, value: int, stage: int) -> None:
        with self.lock:
            self.value, self.stage = max(self.value, value), max(self.stage, stage)
            value, stage = self.value, self.stage
        self.callback(value, R.REPORT_STAGES[stage])

    def mark(self, name: str) -> None:
        self.marks[name] = time.perf_counter()

    def scored_one(self) -> None:
        with self.lock:
            self.scored += 1
            done = self.scored == self.total
        self.report(10 + round(50 * self.scored / max(1, self.total)), 1)
        if done:
            self.mark('scored')
            self.report(62, 2)

    def coached_one(self) -> None:
        with self.lock:
            self.coached += 1
        self.report(70 + round(28 * self.coached / max(1, self.total)), 3)


class ReportState(TypedDict, total=False):
    round_id: str
    owner: str | None
    persist: bool
    ctx: dict
    results: Annotated[dict, _merge]    # question_id -> {'scored': ..., 'coaching': ...}
    report: dict
    timings: dict


class QuestionState(TypedDict, total=False):
    question_id: str
    thread: dict
    judges: list
    items: dict
    evidence: list
    doc_namespace: str | list[str] | None   # per-file namespaces (phase 2) or one legacy namespace
    claim_checks: list
    scored: dict
    current: dict
    revision: int
    audit_status: str
    audit_reason: str | None
    rewrite_instructions: str | None
    error: dict
    results: Annotated[dict, _merge]


def _runtime(config: RunnableConfig) -> tuple[Any, _Tracker]:
    configurable = (config or {}).get('configurable') or {}
    gateway = configurable.get('gateway') or RR._CountingGateway(RR.configured_gateway())
    tracker = configurable.get('tracker') or _Tracker(lambda value, stage: None)
    return gateway, tracker


def _coaching_ctx(state: QuestionState) -> dict:
    return RR.coaching_context(state['thread'], state['judges'], state['items'], state['evidence'], state['scored'],
                               state.get('claim_checks'))


def _claim_check(state: QuestionState, config: RunnableConfig) -> dict:
    gateway, tracker = _runtime(config)
    future = tracker.claim_futures.get(state['question_id'])
    if future is not None:   # started for every question in prepare, so they overlap instead of queueing
        return {'claim_checks': future.result()}
    return {'claim_checks': RR.check_claims(gateway, state['thread'], state.get('doc_namespace'), **tracker.claim_options)}


def _judge_scoring(state: QuestionState, config: RunnableConfig) -> dict:
    gateway, tracker = _runtime(config)
    scored = RR._score_thread(gateway, state['thread'], state['judges'], state['items'], state['evidence'],
                              state.get('claim_checks'))
    tracker.scored_one()
    return {'scored': scored, 'revision': 0}


def _coaching(state: QuestionState, config: RunnableConfig) -> dict:
    gateway, _ = _runtime(config)
    try:
        return {'current': RR.draft_coaching(gateway, _coaching_ctx(state), state.get('rewrite_instructions'))}
    except Exception as exc:
        return {'error': RR.coaching_failure(state['question_id'], exc)}


def _audit(state: QuestionState, config: RunnableConfig) -> dict:
    gateway, _ = _runtime(config)
    try:
        verdict = RR.audit_coaching(gateway, _coaching_ctx(state), state['current'], state.get('revision', 0))
    except Exception as exc:
        return {'error': RR.coaching_failure(state['question_id'], exc)}
    return {'audit_status': verdict.status.value, 'audit_reason': verdict.reason,
            'rewrite_instructions': verdict.rewrite_instructions}


def route_after_coaching(state: QuestionState) -> str:
    return 'finalize' if state.get('error') else 'audit'


def route_after_audit(state: QuestionState) -> str:
    if state.get('error') or state.get('audit_status') == AuditStatus.PASS.value:
        return 'finalize'
    if state.get('audit_status') == AuditStatus.HUMAN_REVIEW.value:
        return 'human_review'
    return 'rewrite'   # REWRITE below the cap (cap_audit_revisions turns the 3rd REWRITE into HUMAN_REVIEW)


def _rewrite(state: QuestionState) -> dict:
    return {'revision': state.get('revision', 0) + 1}


def _human_review(state: QuestionState) -> dict:
    logger.info('question %s needs human review after %s rewrites', state['question_id'], state.get('revision', 0))
    return {}


def _finalize(state: QuestionState, config: RunnableConfig) -> dict:
    _, tracker = _runtime(config)
    coaching = state.get('error') or RR.coaching_result(state['current'], state['audit_status'], state.get('audit_reason'),
                                                        state.get('revision', 0), state['evidence'])
    tracker.coached_one()
    return {'results': {state['question_id']: {'scored': state['scored'], 'coaching': coaching,
                                               'claims': state.get('claim_checks') or []}}}


def build_question_graph():
    graph = StateGraph(QuestionState)
    graph.add_node('claim_check', _claim_check)
    graph.add_node('judge_scoring', _judge_scoring)
    graph.add_node('coaching', _coaching)
    graph.add_node('audit', _audit)
    graph.add_node('rewrite', _rewrite)
    graph.add_node('human_review', _human_review)
    graph.add_node('finalize', _finalize)
    graph.add_edge(START, 'claim_check')
    graph.add_edge('claim_check', 'judge_scoring')
    graph.add_edge('judge_scoring', 'coaching')
    graph.add_conditional_edges('coaching', route_after_coaching, ['audit', 'finalize'])
    graph.add_conditional_edges('audit', route_after_audit, ['finalize', 'human_review', 'rewrite'])
    graph.add_edge('rewrite', 'coaching')
    graph.add_edge('human_review', 'finalize')
    graph.add_edge('finalize', END)
    return graph.compile()


question_graph = build_question_graph()


def _prepare(state: ReportState, config: RunnableConfig) -> dict:
    _, tracker = _runtime(config)
    tracker.report(2, 0)
    ctx = RR.prepare_report(state['round_id'], state.get('owner'), settle=False)   # settled by run_report_graph
    tracker.total = len(ctx['threads'])
    # One fact-check call per question, all at once (≤ PTSSAM_CLAIM_CHECK_CONCURRENCY): branch concurrency
    # (max_concurrency) would otherwise serialize them in waves ahead of judge scoring.
    gateway, _ = _runtime(config)
    if ctx['threads']:
        pool = ThreadPoolExecutor(max_workers=min(len(ctx['threads']), int(os.environ.get('PTSSAM_CLAIM_CHECK_CONCURRENCY', '10'))),
                                  thread_name_prefix='claim-check')
        check = bind(RR.check_claims)
        for thread in ctx['threads']:
            tracker.claim_futures[thread['root']['id']] = pool.submit(check, gateway, thread,
                                                                       ctx['state'].get('doc_namespace'),
                                                                       **tracker.claim_options)
        pool.shutdown(wait=False)
    tracker.mark('prepared')
    tracker.report(10, 1)
    return {'ctx': ctx}


def fan_out(state: ReportState):
    ctx = state['ctx']
    if not ctx['threads']:
        return 'aggregate'
    return [Send('question', {'question_id': thread['root']['id'], 'thread': thread, 'judges': ctx['judges'],
                              'items': ctx['items'], 'evidence': ctx['evidence'][thread['root']['id']],
                              'doc_namespace': ctx['state'].get('doc_namespace')})
            for thread in ctx['threads']]


def _aggregate(state: ReportState, config: RunnableConfig) -> dict:
    gateway, tracker = _runtime(config)
    report = RR.compose_report(state['ctx'], state.get('owner'), state.get('results') or {})
    if tracker.claim_options and not tracker.claim_retrieval_failed.is_set():
        report['claim_evidence_source'] = 'BE'
    now = time.perf_counter()
    prepared = tracker.marks.get('prepared', tracker.started)
    scored = tracker.marks.get('scored', prepared)
    timings = {'prepare_sec': round(prepared - tracker.started, 2), 'scoring_sec': round(scored - prepared, 2),
               'feedback_sec': round(max(0.0, now - scored), 2), 'total_sec': round(now - tracker.started, 2),
               'llm_calls': getattr(gateway, 'calls', None)}
    return {'report': report, 'timings': timings}


def _save(state: ReportState) -> dict:
    if state.get('persist'):
        RR.finish_report(state['round_id'], state.get('owner'), state['report'], state['timings'])
    return {}


def build_report_graph():
    graph = StateGraph(ReportState)
    graph.add_node('prepare', _prepare)
    graph.add_node('question', question_graph)
    graph.add_node('aggregate', _aggregate)
    graph.add_node('save', _save)
    graph.add_edge(START, 'prepare')
    graph.add_conditional_edges('prepare', fan_out, ['question', 'aggregate'])
    graph.add_edge('question', 'aggregate')
    graph.add_edge('aggregate', 'save')
    graph.add_edge('save', END)
    return graph.compile()


report_graph = build_report_graph()


def run_report_graph(round_id: str, owner: str | None, *, progress: Callable[[int, str], None] = lambda p, s: None,
                     persist: bool = True, claim_retriever: RR.ClaimRetriever | None = None) -> tuple[dict, dict]:
    """Report job boundary: inputs are ids only (round_id, owner, persist); the output is (report, timings),
    saved by the graph's `save` node when persist. Waiting for this process's pending judgments/STT happens
    here, before the graph, so the graph itself reads only saved round state (no in-process futures)."""
    gateway = RR._CountingGateway(RR.configured_gateway())
    tracker = _Tracker(progress, claim_retriever)
    tracker.report(2, 0)
    RR.settle_round(round_id, owner)
    workers = max(1, int(os.environ.get('PTSSAM_REPORT_CONCURRENCY', '4')))
    metadata = {'round_id': round_id}
    run = _traced(lambda: report_graph.invoke(
        {'round_id': round_id, 'owner': owner, 'persist': persist},
        config=_trace_config('round_report', metadata, {'gateway': gateway, 'tracker': tracker},
                             max_concurrency=workers)), 'round_report', metadata)
    result = run()
    return result['report'], result['timings']


# ---------------------------------------------------------------- diagrams

DEFAULT_DIAGRAM_DIR = Path(__file__).resolve().parents[3] / 'docs' / 'langgraph'   # repo-root docs/langgraph


def write_mermaid(directory: str | Path | None = None) -> dict[str, Path]:
    """Write docs/langgraph/judge.mmd, next_question.mmd and report.mmd (report expanded with its subgraph)."""
    target = Path(directory) if directory else DEFAULT_DIAGRAM_DIR
    target.mkdir(parents=True, exist_ok=True)
    paths = {'judge': target / 'judge.mmd', 'report': target / 'report.mmd', 'next_question': target / 'next_question.mmd'}
    paths['judge'].write_text(judge_graph.get_graph().draw_mermaid(), encoding='utf-8')
    paths['next_question'].write_text(next_question_graph.get_graph().draw_mermaid(), encoding='utf-8')
    paths['report'].write_text(report_graph.get_graph(xray=True).draw_mermaid(), encoding='utf-8')
    return paths


if __name__ == '__main__':
    for name, path in write_mermaid().items():
        print(name, path)
