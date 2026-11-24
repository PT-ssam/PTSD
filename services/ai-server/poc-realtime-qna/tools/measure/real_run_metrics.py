"""P-02/P-03 실모델 실측 지표 10개 추출 (docs/sprint-1123/11-agent-work-guide.md 4장).

실측 서버(src.run_local)를 띄운 같은 PC에서, 분석이 READY가 되고 연습 회차를 마친 뒤 실행한다. LLM 호출 없음(로컬 DB만 읽음).

    uv run --no-sync python tools/measure/real_run_metrics.py <project_id> [--round <round_id>] [--out results/] \
        [--price gpt-6.1-terra=IN,OUT --price gpt-6-luna=IN,OUT]      # 1M 토큰당 USD (없으면 비용 칸은 비움)

출력: results/real_run_<project>_<ts>.json(원본) / .csv(지표 1행) / .md(12 문서에 붙일 표 1행 + 판단 규칙 결과).
이성환(12 문서)에게 .json·.csv·.md 세 파일을 그대로 넘긴다.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
import time
from collections import Counter
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CAPS = {'composer': 4, 'judge': 5, 'question_update': 3}     # PTSSAM_<접두어>_MAX_TOOL_CALLS 기본값


def _cap(step: str) -> int:
    return CAPS['judge'] if step.startswith('judge') else CAPS['composer']


def _p50(values: list[float]) -> float | None:
    return round(statistics.median(values), 1) if values else None


def analysis_metrics(analysis: dict) -> dict:
    agents = analysis.get('agents') or {}
    steps = {key: {'mode': run.get('mode'), 'tool_calls': run.get('tool_calls') or 0,
                   'fallback_reason': run.get('fallback_reason'), 'cap_hit': (run.get('tool_calls') or 0) >= _cap(key)}
             for key, run in agents.items()}
    # mode: agent(도구 루프) | llm(원래 도구 없는 단일 호출, 예: composer_prioritize) | fallback(대체) — 대체는 fallback만
    fallback = [key for key, run in steps.items() if run['mode'] == 'fallback']
    questions = analysis.get('questions') or []
    by_judge = Counter(str((q.get('category') or {}).get('key') or q.get('asker')) for q in questions)
    expected = [q for q in questions if q.get('expected_qa')]
    expected_by_judge = Counter(str((q.get('category') or {}).get('key') or q.get('asker')) for q in expected)
    crosswalk = Counter(str(row.get('status')) for row in analysis.get('crosswalk') or [])
    dedupe = analysis.get('dedupe') or {}
    return {
        'pipeline': analysis.get('pipeline'),
        'agent_steps': steps,
        'fallback_rate': round(len(fallback) / len(steps), 3) if steps else None,
        'fallback_steps': fallback,
        'cap_hit_rate': round(sum(s['cap_hit'] for s in steps.values()) / len(steps), 3) if steps else None,
        'questions_total': len(questions),
        'questions_by_judge': dict(sorted(by_judge.items())),
        'judges_under_8': sorted(k for k, v in by_judge.items() if v < 8),
        'dedupe_before': dedupe.get('before'), 'dedupe_removed': dedupe.get('removed'),
        'dedupe_ratio': round(dedupe['removed'] / dedupe['before'], 3) if dedupe.get('before') else None,
        'expected_qa_total': len(expected), 'expected_qa_by_judge': dict(sorted(expected_by_judge.items())),
        'crosswalk_status': dict(crosswalk),
        'crosswalk_missing_ratio': round(crosswalk.get('MISSING', 0) / sum(crosswalk.values()), 3) if crosswalk else None,
        'analysis_sec': (analysis.get('stage_timings_sec') or {}).get('total'),
        'warnings': analysis.get('warnings') or [],
        'image_excerpt_count': analysis.get('image_excerpt_count'),
    }


def call_metrics(db, *, project_id: str | None = None, round_id: str | None = None,
                 prices: dict[str, tuple[float, float]] | None = None) -> dict:
    column, value = ('round_id', round_id) if round_id else ('project_id', project_id)
    rows = db.execute(f"SELECT task, model, status, latency_ms, input_tokens, output_tokens FROM lab_ai_logs "
                      f"WHERE {column}=? AND COALESCE(task,'') != 'embedding'", (value,)).fetchall()
    by_task = Counter(row['task'] for row in rows)
    tokens_in = sum(row['input_tokens'] or 0 for row in rows)
    tokens_out = sum(row['output_tokens'] or 0 for row in rows)
    cost = None
    if prices:
        cost = 0.0
        for row in rows:
            price = prices.get(row['model'] or '')
            if price is None:
                cost = None
                break
            cost += (row['input_tokens'] or 0) / 1e6 * price[0] + (row['output_tokens'] or 0) / 1e6 * price[1]
    return {'calls': len(rows), 'errors': sum(row['status'] != 'OK' for row in rows), 'calls_by_task': dict(by_task),
            'input_tokens': tokens_in, 'output_tokens': tokens_out,
            'cost_usd': round(cost, 4) if cost is not None else None,
            'models': sorted({row['model'] for row in rows if row['model']})}


def round_metrics(state: dict) -> dict:
    turns = [t for t in state.get('turns') or [] if t.get('judgment_status') == 'done']
    updates = [t.get('question_update') or {} for t in turns]
    latencies = [u['latency_ms'] / 1000 for u in updates if u.get('latency_ms') is not None]
    statuses = Counter(str((t.get('judgment') or {}).get('update_status') or (t.get('judgment') or {}).get('status'))
                       for t in turns)
    return {'judged_turns': len(turns), 'question_update_fallbacks': sum(u.get('mode') == 'fallback' for u in updates),
            'question_update_tool_calls': [u.get('tool_calls') for u in updates],
            'judgment_latency_p50_sec': _p50(latencies), 'judgment_status': dict(statuses),
            'followups_added': sum(len(v or []) for v in (state.get('agent_followups') or {}).values()),
            'priority_updates': len(state.get('priority_updates') or [])}


def verdicts(m: dict) -> list[str]:
    """11 4장 판단 규칙(월 17:30)."""
    a, out = m['analysis'], []
    if a['fallback_rate'] is not None and a['fallback_rate'] > 0.2:
        out.append(f"대체율 {a['fallback_rate']:.0%} > 20% → 대체된 단계 {a['fallback_steps']} 프롬프트부터 튜닝")
    if len(a['judges_under_8']) >= 2:
        out.append(f"질문 8개 미만 위원 {a['judges_under_8']} → 근거 풀 검색어·PTSSAM_JUDGE_QUESTIONS 조정")
    if a['cap_hit_rate'] is not None and a['cap_hit_rate'] > 0.3:
        out.append(f"도구 상한 도달 {a['cap_hit_rate']:.0%} > 30% → 상한 +1 또는 검색어 프롬프트 조정(P-03)")
    if (a['analysis_sec'] or 0) > 600:
        out.append(f"분석 {a['analysis_sec']}초 > 10분 → 11 6.2 컷 1·2 검토")
    if a['dedupe_ratio'] is not None and a['dedupe_ratio'] > 0.15:
        out.append(f"중복 제거 {a['dedupe_ratio']:.0%} > 15% → 위원 간 초점 겹침(구성 ① 프롬프트) 확인")
    if a['crosswalk_missing_ratio'] is not None and a['crosswalk_missing_ratio'] >= 0.5:
        out.append(f"조견표 MISSING {a['crosswalk_missing_ratio']:.0%} ≥ 50% → 정합 판정/검색 범위 확인")
    cost = m['analysis_calls'].get('cost_usd')
    if cost is not None and cost > 1.0:
        out.append(f'분석 비용 ${cost} > $1')
    r = m.get('round')
    if r and r['judgment_latency_p50_sec'] is not None and r['judgment_latency_p50_sec'] > 20:
        out.append(f"판정 p50 {r['judgment_latency_p50_sec']}초 > 20초 → D36 도구 0 비교 앞당김")
    if r and r['judged_turns'] and r['question_update_fallbacks'] > r['judged_turns'] / 5:
        out.append(f"질문 업데이트 대체 {r['question_update_fallbacks']}/{r['judged_turns']}턴 > 1/5")
    return out or ['판단 규칙 위반 없음 → 화 오전 튜닝은 지표 개선 1개 목표로 진행']


def collect(project_id: str, round_id: str | None = None, prices: dict | None = None) -> dict:
    from src.ai_eval import ai_log, lab_store, rounds
    project = lab_store.get_proposal(project_id, None)
    if not project:
        raise SystemExit(f'project {project_id} not found in {lab_store.__name__} DB')
    if project.get('status') != 'READY':
        raise SystemExit(f"project status {project.get('status')} — wait for READY")
    analysis = json.loads(project['analysis_json'] or '{}')
    with closing(ai_log.connect()) as db:
        metrics = {'project_id': project_id, 'title': project.get('title'), 'collected_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
                   'analysis': analysis_metrics(analysis),
                   'analysis_calls': call_metrics(db, project_id=project_id, prices=prices)}
        if round_id:
            found = rounds.get_round(round_id, None)
            if not found:
                raise SystemExit(f'round {round_id} not found')
            metrics['round_id'] = round_id
            metrics['round'] = round_metrics(found['state'] if 'state' in found else found)
            metrics['round_calls'] = call_metrics(db, round_id=round_id, prices=prices)
    metrics['verdicts'] = verdicts(metrics)
    return metrics


def csv_row(m: dict) -> dict:
    a, c, r = m['analysis'], m['analysis_calls'], m.get('round') or {}
    return {'project_id': m['project_id'], 'fallback_rate': a['fallback_rate'], 'cap_hit_rate': a['cap_hit_rate'],
            'questions_total': a['questions_total'],
            'questions_by_judge': ' '.join(f'{k}:{v}' for k, v in a['questions_by_judge'].items()),
            'dedupe_removed': a['dedupe_removed'], 'expected_qa_total': a['expected_qa_total'],
            'crosswalk_status': ' '.join(f'{k}:{v}' for k, v in a['crosswalk_status'].items()),
            'analysis_sec': a['analysis_sec'], 'analysis_calls': c['calls'], 'analysis_cost_usd': c['cost_usd'],
            'judgment_p50_sec': r.get('judgment_latency_p50_sec'), 'qu_fallbacks': r.get('question_update_fallbacks'),
            'judged_turns': r.get('judged_turns')}


def markdown(m: dict) -> str:
    row = csv_row(m)
    head = '| ' + ' | '.join(row) + ' |'
    sep = '|' + '---|' * len(row)
    body = '| ' + ' | '.join('' if v is None else str(v) for v in row.values()) + ' |'
    return '\n'.join([f"### 실측 {m['collected_at']} · {m.get('title') or ''}", '', head, sep, body, '',
                      '**판단 규칙 결과**', *[f'- {v}' for v in m['verdicts']], ''])


def _prices(values: list[str]) -> dict[str, tuple[float, float]]:
    out = {}
    for value in values:
        model, _, pair = value.partition('=')
        inp, _, outp = pair.partition(',')
        out[model.strip()] = (float(inp), float(outp))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('project_id')
    parser.add_argument('--round', dest='round_id')
    parser.add_argument('--out', default=str(ROOT / 'results'))
    parser.add_argument('--price', action='append', default=[], help='model=IN,OUT (USD per 1M tokens)')
    args = parser.parse_args(argv)
    metrics = collect(args.project_id, args.round_id, _prices(args.price) or None)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = out / f"real_run_{args.project_id[:8]}_{time.strftime('%Y%m%d_%H%M%S')}"
    stem.with_suffix('.json').write_text(json.dumps(metrics, ensure_ascii=False, indent=1), encoding='utf-8')
    with stem.with_suffix('.csv').open('w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=list(csv_row(metrics)))
        writer.writeheader()
        writer.writerow(csv_row(metrics))
    stem.with_suffix('.md').write_text(markdown(metrics), encoding='utf-8')
    print(markdown(metrics))
    print(f'→ {stem}.json / .csv / .md')
    return 0


if __name__ == '__main__':
    sys.exit(main())
