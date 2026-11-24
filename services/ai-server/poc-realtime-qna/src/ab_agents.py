"""Phase 3 A/B: follow-up generation and report claim check, agent off vs on, over saved inputs.

Each case runs twice with the same gateway: off = the current node (rounds._generate_dynamic /
round_reports.check_claims_baseline), on = the bounded agent with its fallback (agent_nodes). The PTSSAM_AGENT_*
flags are not read here; both paths are called directly. Agent limits come from PTSSAM_AGENT_* env (agent_loop).

Metrics per case and per kind×mode: latency, LLM calls, tool calls, fallback rate (+ reasons), schema validity,
and simple quality signals — follow-ups: duplicate rate (vs asked/queued and within the batch), grounded ratio
(every cited quote is a known passage), new-evidence ratio (cites something beyond the question's own refs);
claims: grounded ratio (SUPPORTED/CONTRADICTED with a cited passage), verdict counts, off/on verdict agreement.
Outputs results/ab_agents_<ts>.json (everything, side by side) and .md (summary + side-by-side table).

    # fixture inputs (tests/fixtures/ab_agents_cases.json, word-overlap search over its corpus)
    uv run --no-sync python -m src.ab_agents
    # real rounds from the lab DB (vector search over the round's proposal namespaces)
    uv run --no-sync python -m src.ab_agents --round <round_id> [--round <round_id> ...]

Real runs load poc-realtime-qna/.env like run_local, use configured_gateway() (your provider and models) and
make real LLM calls; tests call run_ab() with a fake gateway.
"""
from __future__ import annotations

import argparse
import copy
import json
import statistics
import time
from collections import Counter
from contextlib import ExitStack
from pathlib import Path
from typing import Any
from unittest.mock import patch

from jsonschema import Draft202012Validator

from .ai_eval import agent_loop as A, agent_nodes as N, round_reports as RR, rounds as R
from .ai_eval.contracts import named_contract

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURES = ROOT / 'tests' / 'fixtures' / 'ab_agents_cases.json'
DEFAULT_OUT = ROOT / 'results'
DUPLICATE_JACCARD = 0.7
CLAIM_KEYS = {'sentence_index', 'claim', 'verdict', 'reason', 'evidence'}


# ---------------------------------------------------------------- inputs

def load_cases(path: str | Path) -> list[dict]:
    bundle = json.loads(Path(path).read_text(encoding='utf-8'))
    return [{**case, 'backend': 'corpus', 'corpus': bundle.get('corpus') or [], 'analysis': bundle.get('analysis') or {},
             'doc_namespace': case.get('doc_namespace') or 'fixture'} for case in bundle['cases']]


def round_cases(round_id: str) -> list[dict]:
    """Cases from a saved round (read-only): every incomplete judged turn -> follow-up case, every answered
    thread -> claim case. Search is the real vector store of the round's proposal."""
    row = R.get_round(round_id, None)
    if row is None:
        raise SystemExit(f'round {round_id} not found')
    state, cases = row['state'], []
    project = R.get_project(row['project_id'], None)
    analysis = R.project_analysis(project) if project else {}
    for index, turn in enumerate(state.get('turns') or []):
        judgment = turn.get('judgment') or {}
        transcript = ((turn.get('answer') or {}).get('transcript') or '').strip()
        if judgment.get('status') != 'incomplete' or not judgment.get('missing_points') or not transcript:
            continue
        before = state['turns'][:index + 1]
        cases.append({'kind': 'followup', 'id': f"{round_id[:8]}:{turn['id']}", 'current': R._question(state, turn['question_id']),
                      'transcript': transcript, 'missing_points': list(judgment['missing_points']),
                      'asked_texts': [t['text'] for t in before if t['kind'] in R.ASKED_KINDS],
                      'round_state': {**state, 'turns': before}})
    for thread in RR.build_threads(state):
        cases.append({'kind': 'claim', 'id': f"{round_id[:8]}:{thread['root']['id']}", 'thread': thread})
    return [{**case, 'backend': 'vector', 'analysis': analysis, 'doc_namespace': state.get('doc_namespace')} for case in cases]


def corpus_search(corpus: list[dict]) -> N.Search:
    def search(query: str, source_type: str, limit: int) -> list[dict]:
        scored = [(N.overlap(query, item.get('quote') or ''), n) for n, item in enumerate(corpus)
                  if not source_type or item.get('source_type') == source_type]
        return [dict(corpus[n]) for score, n in sorted(scored, key=lambda pair: (-pair[0], pair[1])) if score > 0][:limit]
    return search


def _corpus_claim_evidence(search: N.Search):
    """round_reports.claim_evidence over the corpus: per sentence top-3 PROPOSAL + top-2 RFP, deduplicated."""
    def claim_evidence(doc_namespace, sentences):
        evidence, index, per_sentence = [], {}, []
        for sentence in sentences:
            picked = []
            for source, limit in (('PROPOSAL', 3), ('RFP', 2)):
                for meta in search(sentence, source, limit):
                    key = tuple(str(meta.get(k) or '') for k in R.EVIDENCE_KEYS)
                    if key not in index:
                        index[key] = len(evidence)
                        evidence.append(meta)
                    if index[key] not in picked:
                        picked.append(index[key])
            per_sentence.append(picked)
        return evidence, per_sentence
    return claim_evidence


# ---------------------------------------------------------------- one case

class _Counting:
    def __init__(self, gateway):
        self._gateway, self.calls = gateway, 0

    def generate_json(self, **kwargs):
        self.calls += 1
        return self._gateway.generate_json(**kwargs)


def _jaccard(a: str, b: str) -> float:
    left, right = N._tokens(a), N._tokens(b)
    return len(left & right) / len(left | right) if left and right else 0.0


def _followup_quality(case: dict, questions: list[dict]) -> dict:
    state = case.get('round_state') or {}
    known = list(case['asked_texts']) + [q['question_text'] for q in state.get('questions') or []
                                         if q.get('id') != case['current'].get('id')]
    passages = {str(item.get('quote') or '') for item in case.get('corpus') or []}
    own = {json.dumps(ref, sort_keys=True) for ref in R.evidence4(case['current'].get('evidence_refs'))}
    passages |= {str(ref.get('quote') or '') for ref in case['current'].get('evidence_refs') or []}
    duplicates = grounded = new = 0
    for i, question in enumerate(questions):
        text = question['question_text']
        if any(_jaccard(text, other) >= DUPLICATE_JACCARD for other in known + [q['question_text'] for q in questions[:i]]):
            duplicates += 1
        refs = question.get('evidence_refs') or []
        if refs and (case['backend'] != 'corpus' or all(str(ref.get('quote') or '') in passages for ref in refs)):
            grounded += 1
        if any(json.dumps({k: str(ref.get(k) or '') for k in R.EVIDENCE_KEYS}, sort_keys=True) not in own for ref in refs):
            new += 1
    n = len(questions)
    return {'questions': n, 'duplicates': duplicates, 'grounded': grounded, 'new_evidence': new,
            'texts': [q['question_text'] for q in questions]}


def _followup_valid(case: dict, questions: list[dict]) -> bool:
    keys = ('question_text', 'criterion_key', 'purpose', 'attitude', 'expert_roles', 'priority', 'evidence_refs')
    batch = {'criterion_key': case['current']['criterion_key'], 'generation_stage': 'DYNAMIC',
             'questions': [{k: q[k] for k in keys if k in q} for q in questions]}
    return not list(Draft202012Validator(named_contract('dynamicQuestionBatch')).iter_errors(batch))


def _claims_valid(claims: list[dict]) -> bool:
    return all(set(c) == CLAIM_KEYS and c['verdict'] in RR.CLAIM_VERDICTS for c in claims)


def _claim_quality(claims: list[dict]) -> dict:
    grounded = sum(1 for c in claims if c['verdict'] in ('SUPPORTED', 'CONTRADICTED') and c.get('evidence'))
    return {'claims': len(claims), 'grounded': grounded, 'verdicts': dict(Counter(c['verdict'] for c in claims)),
            'by_sentence': {str(c['sentence_index']): c['verdict'] for c in claims},
            'items': [{'claim': c['claim'], 'verdict': c['verdict'], 'reason': c['reason'],
                       'evidence': (c.get('evidence') or {}).get('locator')} for c in claims]}


def run_case(case: dict, gateway, mode: str, limits: A.Limits | None = None) -> dict:
    counting = _Counting(gateway)
    search = corpus_search(case['corpus']) if case['backend'] == 'corpus' else N.vector_search(case['doc_namespace'])
    started = time.perf_counter()
    summary: dict = {'mode': 'baseline', 'tool_calls': 0, 'fallback_reason': None}
    out: dict[str, Any] = {}
    try:
        if case['kind'] == 'followup':
            request = {'current': copy.deepcopy(case['current']), 'transcript': case['transcript'],
                       'missing_points': list(case['missing_points']), 'asked_texts': list(case['asked_texts']),
                       'doc_namespace': case['doc_namespace']}
            if mode == 'off':
                questions = R._generate_dynamic(request, counting)
            else:
                state, analysis = case.get('round_state') or {}, case.get('analysis') or {}
                questions, summary = N.followups_with_agent(request, counting, N.FollowupSources(
                    search=search, round_state=lambda: copy.deepcopy(state), analysis=lambda: analysis), limits)
            out = {'valid': _followup_valid(case, questions), **_followup_quality(case, questions)}
        else:
            if mode == 'off':
                claims = RR.check_claims_baseline(counting, case['thread'], case['doc_namespace'])
            else:
                claims, summary = N.claims_with_agent(counting, case['thread'], case['doc_namespace'], search, limits)
            out = {'valid': _claims_valid(claims), **_claim_quality(claims)}
        error = None
    except Exception as exc:   # the current node raised (e.g. quality checks failed twice)
        out, error = {'valid': False}, f'{type(exc).__name__}: {exc}'
    return {'latency_ms': round((time.perf_counter() - started) * 1000), 'llm_calls': counting.calls,
            'tool_calls': summary.get('tool_calls', 0), 'agent_mode': summary.get('mode'),
            'fallback': summary.get('mode') == 'fallback', 'fallback_reason': summary.get('fallback_reason'),
            'tools': [step['tool'] for step in summary.get('steps') or []], 'error': error, **out}


# ---------------------------------------------------------------- whole run

def _rate(values) -> float | None:
    values = list(values)
    return round(sum(values) / len(values), 3) if values else None


def _summarize(rows: list[dict], kind: str) -> dict:
    if not rows:
        return {}
    latencies = [r['latency_ms'] for r in rows]
    summary = {'n': len(rows), 'latency_ms_p50': statistics.median(latencies), 'latency_ms_mean': round(statistics.mean(latencies)),
               'llm_calls_mean': _rate(r['llm_calls'] for r in rows), 'tool_calls_mean': _rate(r['tool_calls'] for r in rows),
               'fallback_rate': _rate(r['fallback'] for r in rows),
               'fallback_reasons': dict(Counter(r['fallback_reason'] for r in rows if r['fallback_reason'])),
               'schema_valid_rate': _rate(r['valid'] for r in rows), 'errors': sum(1 for r in rows if r['error'])}
    ok = [r for r in rows if not r['error']]
    if kind == 'followup':
        total = sum(r.get('questions', 0) for r in ok)
        summary.update(questions_mean=_rate(r.get('questions', 0) for r in ok),
                       duplicate_rate=round(sum(r['duplicates'] for r in ok) / total, 3) if total else None,
                       grounded_ratio=round(sum(r['grounded'] for r in ok) / total, 3) if total else None,
                       new_evidence_ratio=round(sum(r['new_evidence'] for r in ok) / total, 3) if total else None)
    else:
        total = sum(r.get('claims', 0) for r in ok)
        verdicts = Counter()
        for r in ok:
            verdicts.update(r.get('verdicts') or {})
        summary.update(claims_mean=_rate(r.get('claims', 0) for r in ok),
                       grounded_ratio=round(sum(r['grounded'] for r in ok) / total, 3) if total else None,
                       verdicts=dict(verdicts))
    return summary


def run_ab(cases: list[dict], gateway, *, out_dir: str | Path = DEFAULT_OUT, repeat: int = 1,
           limits: A.Limits | None = None) -> dict:
    results = []
    for case in cases:
        for attempt in range(repeat):
            with ExitStack() as stack:
                if case['backend'] == 'corpus':   # both paths search the fixture corpus, never the vector DB
                    search = corpus_search(case['corpus'])
                    stack.enter_context(patch.object(R, 'retrieve_evidence', lambda ns, text, limit=6: search(text, '', limit)))
                    stack.enter_context(patch.object(RR, 'claim_evidence', _corpus_claim_evidence(search)))
                off, on = run_case(case, gateway, 'off', limits), run_case(case, gateway, 'on', limits)
            row = {'id': case['id'], 'kind': case['kind'], 'attempt': attempt, 'off': off, 'on': on}
            if case['kind'] == 'claim' and not (off['error'] or on['error']):
                shared = set(off['by_sentence']) & set(on['by_sentence'])
                row['verdict_agreement'] = _rate(off['by_sentence'][k] == on['by_sentence'][k] for k in shared)
            results.append(row)
    summary = {kind: {mode: _summarize([r[mode] for r in results if r['kind'] == kind], kind) for mode in ('off', 'on')}
               for kind in ('followup', 'claim')}
    agreement = [r['verdict_agreement'] for r in results if r.get('verdict_agreement') is not None]
    summary['claim']['verdict_agreement_mean'] = _rate(agreement)
    report = {'created_at': time.strftime('%Y-%m-%dT%H:%M:%S'), 'limits': (limits or A.Limits.from_env()).__dict__,
              'summary': summary, 'cases': results}
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f'ab_agents_{int(time.time())}'
    stem.with_suffix('.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    stem.with_suffix('.md').write_text(markdown(report), encoding='utf-8')
    report['paths'] = [str(stem.with_suffix('.json')), str(stem.with_suffix('.md'))]
    return report


def markdown(report: dict) -> str:
    lines = [f"# 에이전트 A/B ({report['created_at']})", '', f"limits: `{json.dumps(report['limits'])}`", '']
    for kind in ('followup', 'claim'):
        off, on = report['summary'][kind]['off'], report['summary'][kind]['on']
        if not off:
            continue
        lines += [f'## {kind}', '', '| 지표 | off | on |', '|---|---|---|']
        for key in off:
            lines.append(f"| {key} | {json.dumps(off.get(key), ensure_ascii=False)} | {json.dumps(on.get(key), ensure_ascii=False)} |")
        if kind == 'claim':
            lines.append(f"| verdict_agreement_mean | – | {report['summary']['claim'].get('verdict_agreement_mean')} |")
        lines.append('')
    lines += ['## 케이스별 (side by side)', '', '| case | kind | off | on (tools / fallback) |', '|---|---|---|---|']
    for row in report['cases']:
        def cell(result):
            if result['error']:
                return f"ERROR {result['error'][:80]}"
            body = '<br>'.join(result.get('texts') or [f"{i['verdict']}: {i['claim']}" for i in result.get('items') or []])
            return f"{result['latency_ms']}ms · {body}".replace('|', '/')
        on = row['on']
        tools = f"tools={','.join(on['tools']) or '-'} fallback={on['fallback_reason'] or '-'}"
        lines.append(f"| {row['id']} | {row['kind']} | {cell(row['off'])} | {tools}<br>{cell(on)} |")
    return '\n'.join(lines) + '\n'


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--fixtures', default=str(DEFAULT_FIXTURES))
    parser.add_argument('--round', action='append', default=[], help='saved round id (repeatable); replaces --fixtures')
    parser.add_argument('--only', choices=('followup', 'claim'))
    parser.add_argument('--repeat', type=int, default=1)
    parser.add_argument('--out', default=str(DEFAULT_OUT))
    args = parser.parse_args(argv)
    from dotenv import load_dotenv   # same as run_local / run_worker: provider, models, lab DB path
    load_dotenv(ROOT / '.env')
    cases = [case for rid in args.round for case in round_cases(rid)] if args.round else load_cases(args.fixtures)
    if args.only:
        cases = [case for case in cases if case['kind'] == args.only]
    from .ai_eval.bedrock_gateway import configured_gateway
    report = run_ab(cases, configured_gateway(), out_dir=args.out, repeat=max(1, args.repeat))
    print(json.dumps(report['summary'], ensure_ascii=False, indent=2))
    print('\n'.join(report['paths']))


if __name__ == '__main__':
    main()
