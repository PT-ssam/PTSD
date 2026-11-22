"""LangSmith tracing for PT쌤 AI calls and LangGraph runs. A no-op unless explicitly enabled.

Enabled only when LANGSMITH_TRACING is true AND LANGSMITH_API_KEY is non-empty, and never inside a
unittest/pytest run unless PTSSAM_TRACING_IN_TESTS=1 (or a test injects a client via set_client()).
Tracing failures never affect the traced call. The API key is never printed or logged.

Usage::

    from .tracing import span
    with span('answer_judgment', run_type='llm', inputs={...}, metadata={...}) as run:
        result = call()
        run.outputs(result)          # optional; exceptions are recorded automatically

``graph_context()`` wraps a LangGraph invoke so graph/node runs (LangChain callbacks) go to the same
project with the same on/off decision; ai_log tags (project_id/round_id/turn_id/purpose/user_id) are
added to every run's metadata.
"""
from __future__ import annotations

import logging
import os
import sys
from contextlib import contextmanager
from typing import Any, Iterator

logger = logging.getLogger('ptssam.tracing')
_client_override = None
_client = None
_warned = False


def _truthy(value: str | None) -> bool:
    return (value or '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _under_tests() -> bool:
    runner = ' '.join(sys.argv[:1]).lower()
    return 'unittest' in runner or 'pytest' in runner or 'pytest' in sys.modules


def enabled() -> bool:
    if _client_override is not None:
        return True
    if not (_truthy(os.environ.get('LANGSMITH_TRACING')) and os.environ.get('LANGSMITH_API_KEY', '').strip()):
        return False
    return not _under_tests() or _truthy(os.environ.get('PTSSAM_TRACING_IN_TESTS'))


def status() -> dict:
    """Safe-to-display status (never the key)."""
    return {'enabled': enabled(), 'tracing_flag': _truthy(os.environ.get('LANGSMITH_TRACING')),
            'api_key_present': bool(os.environ.get('LANGSMITH_API_KEY', '').strip()),
            'project': project_name(), 'endpoint': os.environ.get('LANGSMITH_ENDPOINT') or None}


def project_name() -> str:
    return os.environ.get('LANGSMITH_PROJECT', '').strip() or 'ptssam-ai'


def set_client(client) -> None:
    """Tests: route runs to a fake client (enables tracing regardless of env). None restores env behaviour."""
    global _client_override
    _client_override = client


def _get_client():
    global _client
    if _client_override is not None:
        return _client_override
    if _client is None:
        from langsmith import Client
        _client = Client()  # reads LANGSMITH_API_KEY / LANGSMITH_ENDPOINT from the environment
    return _client


def _context_metadata() -> dict:
    try:
        from .ai_log import current_log_context
        return {key: str(value) for key, value in current_log_context().items() if value is not None}
    except Exception:
        return {}


class _NoopRun:
    def outputs(self, outputs: Any) -> None:
        pass

    def metadata(self, **metadata: Any) -> None:
        pass


class _Run:
    def __init__(self, run_tree):
        self._run = run_tree

    def outputs(self, outputs: Any) -> None:
        try:
            self._run.add_outputs(outputs if isinstance(outputs, dict) else {'output': outputs})
        except Exception:
            _warn_once()

    def metadata(self, **metadata: Any) -> None:
        try:
            self._run.add_metadata({k: v for k, v in metadata.items() if v is not None})
        except Exception:
            _warn_once()


def _warn_once() -> None:
    global _warned
    if not _warned:
        _warned = True
        logger.warning('LangSmith tracing failed; continuing without it', exc_info=True)


@contextmanager
def span(name: str, *, run_type: str = 'chain', inputs: dict | None = None, metadata: dict | None = None,
         tags: list[str] | None = None) -> Iterator[_Run | _NoopRun]:
    """A LangSmith run around the block (nested under the current run/graph node). No-op when disabled."""
    if not enabled():
        yield _NoopRun()
        return
    try:
        from langsmith import run_helpers
        manager = run_helpers.trace(
            name, run_type, inputs=inputs or {}, tags=tags,
            metadata={**_context_metadata(), **{k: v for k, v in (metadata or {}).items() if v is not None}},
            client=_get_client(), project_name=project_name())
        context = run_helpers.tracing_context(enabled=True, client=_get_client(), project_name=project_name())
        context.__enter__()
        try:
            run_tree = manager.__enter__()
        except Exception:
            context.__exit__(None, None, None)
            raise
    except Exception:
        _warn_once()
        yield _NoopRun()
        return
    exc_info = (None, None, None)
    try:
        yield _Run(run_tree)
    except BaseException:
        exc_info = sys.exc_info()
        raise
    finally:
        try:
            manager.__exit__(*exc_info)
        except Exception:
            _warn_once()
        try:
            context.__exit__(None, None, None)
        except Exception:
            pass


@contextmanager
def graph_context(*, metadata: dict | None = None, tags: list[str] | None = None) -> Iterator[None]:
    """LangSmith tracing plus the local per-step flow trace (admin page) for one graph run."""
    from . import flow_trace
    with flow_trace.activate(tags=tags, metadata=metadata), _graph_context_langsmith(metadata=metadata, tags=tags):
        yield


@contextmanager
def _graph_context_langsmith(*, metadata: dict | None = None, tags: list[str] | None = None) -> Iterator[None]:
    """Wrap graph.invoke: on → LangGraph/LangChain runs go to our project; off → LangChain tracing forced off
    (so an empty key never makes LangGraph try to upload)."""
    try:
        from langsmith import run_helpers
        if enabled():
            context = run_helpers.tracing_context(
                enabled=True, client=_get_client(), project_name=project_name(), tags=tags,
                metadata={**_context_metadata(), **(metadata or {})})
        else:
            context = run_helpers.tracing_context(enabled=False)
        context.__enter__()
    except Exception:
        _warn_once()
        yield
        return
    try:
        yield
    finally:
        try:
            context.__exit__(None, None, None)
        except Exception:
            pass


def flush() -> None:
    """Wait for queued runs (scripts/tests). Never raises."""
    try:
        if enabled():
            client = _get_client()
            if hasattr(client, 'flush'):
                client.flush()
    except Exception:
        pass
