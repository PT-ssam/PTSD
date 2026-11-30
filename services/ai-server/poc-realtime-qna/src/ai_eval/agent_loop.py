"""Bounded tool loop (phase 3) on top of the structured gateway (``generate_json``).

Why JSON actions instead of native tool calling: the three configured gateways do not share a tool API.
``InferenceClient`` (PTSSAM_INFERENCE_URL) only proxies ``generate_json`` (task/schema/prompt/payload), and the
Bedrock OpenAI-compatible endpoint's ``tools`` support depends on the model, while every gateway already does
strict JSON-Schema output with local validation and ai_log/LangSmith recording. So each step is one
``generate_json`` call whose schema is ``{action: <tool name> | "final", args: {query, ref, source_type}, note}``;
the loop runs the read-only tool and feeds its (truncated) result back as an observation. When the model says
``final`` the caller makes its usual structured call (same schema, same validators) with what the tools found.

Hard limits: ≤ PTSSAM_AGENT_MAX_TOOL_CALLS (default and maximum 4) tool calls — asking for one more is a fallback;
one overall deadline (PTSSAM_AGENT_TIMEOUT_SEC, default 30) covering every step including the final call;
a per-tool timeout (PTSSAM_AGENT_TOOL_TIMEOUT_SEC, default 5); tool results clipped to
PTSSAM_AGENT_RESULT_CHARS (default 2000). Any failure raises ``AgentFallback(reason)`` and ``run_with_fallback``
runs the current (non-agent) implementation instead, recording why.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass, field
from typing import Any, Callable

from .ai_log import bind, log_context

logger = logging.getLogger('ptssam.agent')

MAX_TOOL_CALLS = 4
DEFAULT_TIMEOUT_SEC = 30.0
DEFAULT_TOOL_TIMEOUT_SEC = 5.0
DEFAULT_RESULT_CHARS = 2000
ARG_FIELDS = ('query', 'ref', 'source_type')


def flag_on(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, '').strip().lower()
    if not raw:
        return default
    return raw in ('1', 'true', 'on', 'yes')


def _env_float(name: str, default: float, low: float, high: float) -> float:
    try:
        value = float(os.environ.get(name, '').strip() or default)
    except ValueError:
        return default
    return value if low <= value <= high else default


@dataclass(frozen=True)
class Limits:
    max_tool_calls: int = MAX_TOOL_CALLS
    timeout_sec: float = DEFAULT_TIMEOUT_SEC
    tool_timeout_sec: float = DEFAULT_TOOL_TIMEOUT_SEC
    result_chars: int = DEFAULT_RESULT_CHARS

    @classmethod
    def from_env(cls) -> 'Limits':
        return cls(max_tool_calls=int(_env_float('PTSSAM_AGENT_MAX_TOOL_CALLS', MAX_TOOL_CALLS, 0, MAX_TOOL_CALLS)),
                   timeout_sec=_env_float('PTSSAM_AGENT_TIMEOUT_SEC', DEFAULT_TIMEOUT_SEC, 1, 300),
                   tool_timeout_sec=_env_float('PTSSAM_AGENT_TOOL_TIMEOUT_SEC', DEFAULT_TOOL_TIMEOUT_SEC, 0.1, 60),
                   result_chars=int(_env_float('PTSSAM_AGENT_RESULT_CHARS', DEFAULT_RESULT_CHARS, 200, 20000)))

    @classmethod
    def for_agent(cls, prefix: str, *, max_tool_calls: int, timeout_sec: float, tool_timeout_sec: float = 10.0,
                  result_chars: int = 3000) -> 'Limits':
        """Per-agent limits (composer / judge / question-update agents): PTSSAM_<PREFIX>_MAX_TOOL_CALLS (≤ 10),
        PTSSAM_<PREFIX>_TIMEOUT_SEC, PTSSAM_<PREFIX>_TOOL_TIMEOUT_SEC, PTSSAM_<PREFIX>_RESULT_CHARS."""
        return cls(max_tool_calls=int(_env_float(f'PTSSAM_{prefix}_MAX_TOOL_CALLS', max_tool_calls, 0, 10)),
                   timeout_sec=_env_float(f'PTSSAM_{prefix}_TIMEOUT_SEC', timeout_sec, 1, 600),
                   tool_timeout_sec=_env_float(f'PTSSAM_{prefix}_TOOL_TIMEOUT_SEC', tool_timeout_sec, 0.1, 120),
                   result_chars=int(_env_float(f'PTSSAM_{prefix}_RESULT_CHARS', result_chars, 200, 20000)))


class AgentFallback(Exception):
    """The agent gave up; ``reason`` is one of timeout, tool_cap, invalid_output, invalid_args, tool_error,
    model_error, final_invalid, error."""

    def __init__(self, reason: str, detail: str = '') -> None:
        super().__init__(f'{reason}: {detail}' if detail else reason)
        self.reason, self.detail = reason, detail


class ToolArgError(ValueError):
    """A tool rejected the model's arguments (counted as invalid output, not a tool failure)."""


@dataclass
class Tool:
    name: str
    description: str
    run: Callable[[dict], Any]   # args {query, ref, source_type} (strings) -> JSON-able, read-only


@dataclass
class AgentTrace:
    limits: Limits = field(default_factory=Limits)
    deadline: float = 0.0
    steps: list = field(default_factory=list)   # [{tool, args, latency_ms, chars, truncated, error?}]
    decisions: int = 0
    mode: str = 'agent'                          # agent | fallback
    fallback_reason: str | None = None
    error: str | None = None
    latency_ms: int = 0

    def remaining(self) -> float:
        return self.deadline - time.perf_counter()

    def summary(self) -> dict:
        return {'mode': self.mode, 'tool_calls': len(self.steps), 'decisions': self.decisions,
                'fallback_reason': self.fallback_reason, 'error': self.error, 'latency_ms': self.latency_ms,
                'steps': self.steps}


def action_schema(tool_names: list[str]) -> dict:
    """Strict-shape action schema (every property required, no extras) accepted by Bedrock and OpenAI."""
    return {'type': 'object', 'additionalProperties': False, 'required': ['action', 'args', 'note'],
            'properties': {
                'action': {'type': 'string', 'enum': [*tool_names, 'final']},
                'args': {'type': 'object', 'additionalProperties': False, 'required': list(ARG_FIELDS),
                         'properties': {name: {'type': 'string'} for name in ARG_FIELDS}},
                'note': {'type': 'string'}}}


def call_with_timeout(fn: Callable[[], Any], timeout: float, what: str) -> Any:
    """Run fn in a daemon thread (same log/trace context) and wait at most `timeout` seconds. A late call is
    abandoned (its result ignored); blocking gateway calls cannot be interrupted from outside."""
    if timeout <= 0:
        raise AgentFallback('timeout', what)
    box: dict[str, Any] = {}
    run = bind(fn)

    def target():
        try:
            box['value'] = run()
        except BaseException as exc:   # re-raised in the caller's thread
            box['error'] = exc
    thread = threading.Thread(target=target, name=f'agent-{what}'[:30], daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise AgentFallback('timeout', what)
    if 'error' in box:
        raise box['error']
    return box['value']


def clip(value: Any, budget: int) -> tuple[str, bool]:
    text = json.dumps(value, ensure_ascii=False, default=str)
    return (text, False) if len(text) <= budget else (text[:budget] + '…', True)


def run_tool_loop(gateway, trace: AgentTrace, *, task: str, schema_name: str, system_prompt: str, payload: dict,
                  tools: list[Tool]) -> list[dict]:
    """Ask for actions until ``final``; returns the observations. Raises AgentFallback on any limit/failure."""
    by_name = {tool.name: tool for tool in tools}
    schema = action_schema(list(by_name))
    catalog = [{'name': tool.name, 'description': tool.description} for tool in tools]
    observations: list[dict] = []
    limits = trace.limits
    while True:
        request = {**payload, 'tools': catalog, 'observations': observations,
                   'remaining_tool_calls': max(0, limits.max_tool_calls - len(trace.steps))}
        try:
            result = call_with_timeout(lambda: gateway.generate_json(
                task=task, schema_name=schema_name, schema=schema, system_prompt=system_prompt, payload=request),
                trace.remaining(), 'decide')
        except AgentFallback:
            raise
        except Exception as exc:
            reason = 'invalid_output' if type(exc).__name__ in ('StructuredOutputError', 'ValidationError') else 'model_error'
            raise AgentFallback(reason, f'{type(exc).__name__}: {exc}') from exc
        trace.decisions += 1
        data = result.data if isinstance(result.data, dict) else {}
        action, args = data.get('action'), data.get('args')
        if action == 'final':
            return observations
        if action not in by_name or not isinstance(args, dict):
            raise AgentFallback('invalid_output', f'unknown action {action!r}')
        if len(trace.steps) >= limits.max_tool_calls:
            raise AgentFallback('tool_cap', f'asked for tool call {len(trace.steps) + 1} of {limits.max_tool_calls}')
        args = {name: str(args.get(name) or '')[:500] for name in ARG_FIELDS}
        step = {'tool': action, 'args': args}
        started = time.perf_counter()
        try:
            output = call_with_timeout(lambda: by_name[action].run(args),
                                       min(limits.tool_timeout_sec, trace.remaining()), f'tool {action}')
        except Exception as exc:
            step.update(latency_ms=round((time.perf_counter() - started) * 1000), error=f'{type(exc).__name__}: {exc}')
            trace.steps.append(step)
            if isinstance(exc, AgentFallback):
                raise
            raise AgentFallback('invalid_args' if isinstance(exc, ToolArgError) else 'tool_error',
                                f'{action}: {type(exc).__name__}: {exc}') from exc
        text, truncated = clip(output, limits.result_chars)
        step.update(latency_ms=round((time.perf_counter() - started) * 1000), chars=len(text), truncated=truncated)
        trace.steps.append(step)
        observations.append({'tool': action, 'args': args, 'result': text, 'truncated': truncated})


def run_with_fallback(*, flow: str, step: str, purpose: str, agent: Callable[[AgentTrace], Any],
                      fallback: Callable[[], Any], trace_input: dict | None = None,
                      limits: Limits | None = None) -> tuple[Any, dict]:
    """(result, summary). Runs `agent(trace)`; on AgentFallback or any error runs `fallback()` (the current
    implementation, whose own errors propagate exactly as before). One flow-trace sub-step row
    (`<node>:agent`) records the tool calls and the fallback reason; LLM calls carry purpose `<purpose>`."""
    trace = AgentTrace(limits=limits or Limits.from_env())
    started = time.perf_counter()
    trace.deadline = started + trace.limits.timeout_sec
    result = None
    from .tracing import span
    try:
        with log_context(purpose=purpose), span(step, run_type='chain', tags=['agent', step],
                                                inputs=trace_input or {}) as run:
            try:
                result = agent(trace)
            finally:
                run.metadata(tool_calls=len(trace.steps), decisions=trace.decisions)
    except AgentFallback as exc:
        trace.mode, trace.fallback_reason, trace.error = 'fallback', exc.reason, exc.detail or None
    except Exception as exc:
        trace.mode, trace.fallback_reason, trace.error = 'fallback', 'error', f'{type(exc).__name__}: {exc}'
    trace.latency_ms = round((time.perf_counter() - started) * 1000)
    summary = trace.summary()
    _record(flow, step, trace, summary, trace_input, started)
    if trace.mode == 'fallback':
        logger.info('%s fell back to the current implementation: %s %s', step, trace.fallback_reason, trace.error or '')
        result = fallback()
    return result, summary


def _record(flow: str, step: str, trace: AgentTrace, summary: dict, trace_input: dict | None, started: float) -> None:
    try:
        from . import flow_trace
        began = datetime.now(timezone.utc) - timedelta(seconds=time.perf_counter() - started)
        flow_trace.record_step(
            flow=flow, kind='graph_node', step=step, status='OK' if trace.mode == 'agent' else 'ERROR',
            latency_ms=trace.latency_ms, input=trace_input, output=summary,
            error=None if trace.mode == 'agent' else f'에이전트 폴백({trace.fallback_reason}): 현재 구현으로 처리 — {trace.error or ""}',
            started_at=began.strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z')
    except Exception:
        pass
