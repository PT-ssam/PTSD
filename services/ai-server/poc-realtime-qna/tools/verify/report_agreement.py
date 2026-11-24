"""T09 — report scoring quality: two-model agreement + separation of good/bad answers vs expected ranges.

For each answered question thread of the given rounds, runs the real per-judge scoring (round_reports._score_thread,
same prompt/schema as the report graph) twice: model A = the configured judge_evaluation model, model B = --model-b.
No report is written back; the lab DB is only read. Makes real LLM calls (cost ≈ judges × threads × 2 calls).

Metrics (04-test-plan T09):
  - A/B agreement per judge × indicator: exact and within-1 (target within-1 ≥ 0.80; 11/18 baseline 13–16/16)
  - expected-range hit (±2 tolerance) when --labels is given (target ≥ 0.80)
  - good-minus-bad mean gap (target ≥ 3 points), low-indicator check (e.g. invented number → accuracy lowest)
  - "all judges identical" rate per question × indicator (target ≤ 0.20)

    uv run --no-sync python tools/verify/report_agreement.py --round <id> [--round ...] --model-b gpt-6-luna \
        [--labels tools/verify/fixtures/report_expect_1126.csv]
labels CSV: round_id, question_no, quality(good|partial|bad), expected_min, expected_max, low_indicator(accuracy|logic|persuasion|attitude, optional)
"""
from __future__ import annotations

import argparse
import csv
import os
import statistics

from _qa_common import load_app_env, md_table, verdict, write_report  # noqa: E402

TOLERANCE = 2


def _gateway_with_judge_model(model: str | None):
    """A fresh configured gateway; when `model` is set, the judge_evaluation model is overridden for it only."""
    from src.ai_eval import bedrock_gateway as G
    provider = os.environ.get('PTSSAM_AI_PROVIDER', 'bedrock').strip().lower()
    env_name = G.OPENAI_TASK_MODELS['judge_evaluation'][0] if provider == 'openai' else G.TASK_MODEL_ENV['judge_evaluation']
    previous = os.environ.get(env_name)
    try:
        if model:
            os.environ[env_name] = model
        return G.configured_gateway(force_local=True)
    finally:
        if model:
            if previous is None:
                os.environ.pop(env_name, None)
            else:
                os.environ[env_name] = previous


def compare(a: dict, b: dict, indicators: tuple[str, ...]) -> dict:
    exact = within = total = 0
    for ind in indicators:
        for judge, score in a['scores'][ind]['by_judge'].items():
            other = b['scores'][ind]['by_judge'].get(judge)
            if other is None:
                continue
            total += 1
            exact += score == other
            within += abs(score - other) <= 1
    identical = sum(len(set(a['scores'][ind]['by_judge'].values())) == 1 for ind in indicators)
    return {'pairs': total, 'exact': exact, 'within1': within, 'identical_indicators': identical}


def evaluate_expectations(rows: list[dict], labels: dict[tuple[str, int], dict], indicators: tuple[str, ...]) -> dict:
    hits, checked, low_ok, low_checked, by_quality = 0, 0, 0, 0, {}
    for row in rows:
        label = labels.get((row['round_id'], row['question_no']))
        if not label:
            continue
        avg = statistics.mean(row['a']['avg'][ind] for ind in indicators)
        lo, hi = float(label['expected_min']), float(label['expected_max'])
        checked += 1
        hits += lo - TOLERANCE <= avg <= hi + TOLERANCE
        by_quality.setdefault(label.get('quality') or '?', []).append(avg)
        if label.get('low_indicator'):
            low_checked += 1
            low_ok += row['a']['avg'][label['low_indicator']] == min(row['a']['avg'].values())
    good, bad = by_quality.get('good'), by_quality.get('bad')
    return {'checked': checked, 'range_hit_rate': None if not checked else round(hits / checked, 4),
            'low_indicator_rate': None if not low_checked else round(low_ok / low_checked, 4),
            'mean_by_quality': {k: round(statistics.mean(v), 2) for k, v in by_quality.items()},
            'good_minus_bad': None if not (good and bad) else round(statistics.mean(good) - statistics.mean(bad), 2)}


def run(round_ids: list[str], model_b: str, labels: dict) -> dict:
    from src.ai_eval import round_reports as RR
    gw_a, gw_b = _gateway_with_judge_model(None), _gateway_with_judge_model(model_b)
    rows, failures = [], []
    for rid in round_ids:
        ctx = RR.prepare_report(rid, None, settle=False)
        for thread in ctx['threads']:
            evidence = ctx['evidence'][thread['root']['id']]
            try:
                a = RR._score_thread(gw_a, thread, ctx['judges'], ctx['items'], evidence)
                b = RR._score_thread(gw_b, thread, ctx['judges'], ctx['items'], evidence)
            except Exception as exc:          # a failed thread is a finding, not a crash of the whole run
                failures.append({'round_id': rid, 'question_no': thread['no'], 'error': str(exc)[:300]})
                continue
            rows.append({'round_id': rid, 'question_no': thread['no'], 'question': thread['root'].get('question_text'),
                         'a': {'avg': a['avg'], 'by_judge': {i: a['scores'][i]['by_judge'] for i in RR.INDICATORS}},
                         'b': {'avg': b['avg']}, 'cmp': compare(a, b, RR.INDICATORS)})
    pairs = sum(r['cmp']['pairs'] for r in rows)
    identical = sum(r['cmp']['identical_indicators'] for r in rows)
    summary = {
        'threads': len(rows), 'failures': failures, 'model_b': model_b,
        'exact_rate': None if not pairs else round(sum(r['cmp']['exact'] for r in rows) / pairs, 4),
        'within1_rate': None if not pairs else round(sum(r['cmp']['within1'] for r in rows) / pairs, 4),
        'identical_rate': None if not rows else round(identical / (len(rows) * len(RR.INDICATORS)), 4),
        'expectations': evaluate_expectations(rows, labels, RR.INDICATORS),
    }
    return {'summary': summary, 'rows': rows}


def markdown(report: dict) -> str:
    s, e = report['summary'], report['summary']['expectations']
    rows = [
        ['AI 2개 1점 이내 일치율', s['within1_rate'], '≥ 0.80', verdict(None if s['within1_rate'] is None else s['within1_rate'] >= 0.8)],
        ['AI 2개 완전 일치율', s['exact_rate'], '참고', '–'],
        ['위원 전원 같은 점수 비율', s['identical_rate'], '≤ 0.20', verdict(None if s['identical_rate'] is None else s['identical_rate'] <= 0.2)],
        ['기대 범위 적중(±2)', e['range_hit_rate'], '≥ 0.80', verdict(None if e['range_hit_rate'] is None else e['range_hit_rate'] >= 0.8)],
        ['좋은 답 − 나쁜 답 평균', e['good_minus_bad'], '≥ 3', verdict(None if e['good_minus_bad'] is None else e['good_minus_bad'] >= 3)],
        ['낮아야 할 지표가 최저', e['low_indicator_rate'], '참고', '–'],
    ]
    detail = [[r['round_id'][:8], r['question_no'], (r['question'] or '')[:40],
               ' / '.join(f"{k[:3]} {v}" for k, v in r['a']['avg'].items()),
               ' / '.join(f"{k[:3]} {v}" for k, v in r['b']['avg'].items()),
               f"{r['cmp']['within1']}/{r['cmp']['pairs']}"] for r in report['rows']]
    return '\n'.join([f"# 보고서 채점 품질 (T09) — 모델 B: {s['model_b']}", '',
                      md_table(['지표', '값', '기준', '판정'], rows), '',
                      f"채점한 질문 {s['threads']} · 실패 {len(s['failures'])} · 품질별 평균 {e['mean_by_quality']}", '',
                      md_table(['회차', '#', '질문', 'A 평균(지표별)', 'B 평균(지표별)', '1점 이내'], detail)]) + '\n'


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--round', action='append', required=True)
    parser.add_argument('--model-b', required=True, help='second judge_evaluation model name')
    parser.add_argument('--labels')
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    load_app_env()
    labels = {}
    if args.labels:
        with open(args.labels, encoding='utf-8-sig', newline='') as handle:
            labels = {(r['round_id'], int(r['question_no'])): r for r in csv.DictReader(handle)
                      if (r.get('round_id') or '').strip() and not r['round_id'].startswith('#')}
    report = run(args.round, args.model_b, labels)
    md = markdown(report)
    paths = write_report('report_agreement', report, md, args.out)
    print(md)
    print('saved:', *paths)


if __name__ == '__main__':
    main()
