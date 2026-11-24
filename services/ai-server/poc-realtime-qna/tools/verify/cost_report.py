"""T11 — cost per round (and per project analysis) from the lab DB's AI call log.

Sums lab_ai_logs.input_tokens/output_tokens per model × unit price, plus TTS characters of the questions that were
actually asked in the round (turn texts) × TTS price. Embeddings run locally (BGE-M3) and cost 0.

    uv run --no-sync python tools/verify/cost_report.py --round <round_id> [--round ...]
    uv run --no-sync python tools/verify/cost_report.py --project <project_id>          # analysis + all its rounds
    uv run --no-sync python tools/verify/cost_report.py --round <id> --prices prices.json --target 15

Prices (USD per 1M tokens, input/output) default to the team's measured table (report_terra+luna.md, 11/07):
terra $1/$5, luna $0.1/$0.5. TTS price has no confirmed source yet — pass it in --prices
({"tts_per_1m_chars": ...}); until then TTS cost is reported as "unknown" and the verdict says so.
Rows with NULL token counts are counted and listed (they make the total a lower bound).
DB = PTSSAM_LAB_DB_PATH (same as the app). Read-only.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from _qa_common import load_app_env, md_table, verdict, write_report  # noqa: E402  (also puts the repo root on sys.path)

DEFAULT_PRICES = {
    'models': {            # substring of the logged model name -> [input, output] USD per 1M tokens
        'terra': [1.0, 5.0],
        'luna': [0.1, 0.5],
    },
    'tts_per_1m_chars': None,
}


def load_prices(path: str | None) -> dict:
    prices = json.loads(json.dumps(DEFAULT_PRICES))
    if path:
        extra = json.loads(Path(path).read_text(encoding='utf-8'))
        prices['models'].update(extra.get('models', {}))
        if 'tts_per_1m_chars' in extra:
            prices['tts_per_1m_chars'] = extra['tts_per_1m_chars']
    return prices


def unit_price(model: str | None, prices: dict) -> list[float] | None:
    name = (model or '').lower()
    for key, value in prices['models'].items():
        if key.lower() in name:
            return value
    return None


def summarize(rows: list[dict], prices: dict, tts_chars: int) -> dict:
    by_purpose: dict[str, dict] = defaultdict(lambda: {'calls': 0, 'input_tokens': 0, 'output_tokens': 0, 'usd': 0.0})
    unknown_models, null_tokens, llm_usd = set(), 0, 0.0
    for row in rows:
        key = (row.get('purpose') or row.get('task') or '?').split(':')[0]
        bucket = by_purpose[key]
        bucket['calls'] += 1
        if row.get('input_tokens') is None and row.get('output_tokens') is None:
            null_tokens += 1
            continue
        tin, tout = row.get('input_tokens') or 0, row.get('output_tokens') or 0
        bucket['input_tokens'] += tin
        bucket['output_tokens'] += tout
        price = unit_price(row.get('model'), prices)
        if price is None:
            unknown_models.add(row.get('model') or '?')
            continue
        usd = tin / 1e6 * price[0] + tout / 1e6 * price[1]
        bucket['usd'] += usd
        llm_usd += usd
    tts_price = prices.get('tts_per_1m_chars')
    tts_usd = None if tts_price is None else tts_chars / 1e6 * tts_price
    return {'calls': len(rows), 'null_token_rows': null_tokens, 'unknown_models': sorted(unknown_models),
            'llm_usd': round(llm_usd, 4), 'tts_chars': tts_chars,
            'tts_usd': None if tts_usd is None else round(tts_usd, 4),
            'total_usd': None if tts_usd is None else round(llm_usd + tts_usd, 4),
            'by_purpose': {k: {**v, 'usd': round(v['usd'], 4)} for k, v in sorted(by_purpose.items())}}


def _log_rows(where: str, value: str) -> list[dict]:
    from src.ai_eval import ai_log
    with ai_log.connect() as db:
        return [dict(r) for r in db.execute(
            f'SELECT model, task, purpose, input_tokens, output_tokens, round_id, project_id FROM lab_ai_logs '
            f'WHERE {where}=?', (value,)).fetchall()]


def _asked_chars(round_id: str) -> int:
    from src.ai_eval import rounds as R
    row = R.get_round(round_id, None)
    if row is None:
        return 0
    return sum(len(t.get('spoken_text') or t.get('text') or '') for t in row['state'].get('turns', []))


def build(round_ids: list[str], project_id: str | None, prices: dict, target: float) -> dict:
    report: dict = {'prices': prices, 'target_usd': target, 'rounds': {}, 'analysis': None}
    if project_id:
        analysis_rows = [r for r in _log_rows('project_id', project_id) if not r.get('round_id')]
        report['analysis'] = summarize(analysis_rows, prices, 0)
        from src.ai_eval import rounds as R
        round_ids = round_ids + [r['id'] for r in R.list_rounds(project_id, None) if r['id'] not in round_ids]
    for rid in round_ids:
        s = summarize(_log_rows('round_id', rid), prices, _asked_chars(rid))
        cost = s['total_usd'] if s['total_usd'] is not None else s['llm_usd']
        s['pass'] = None if s['total_usd'] is None and cost <= target else cost <= target
        report['rounds'][rid] = s
    return report


def markdown(report: dict) -> str:
    lines = [f"# 회당 비용 (목표 ${report['target_usd']})", '']
    rows = []
    for rid, s in report['rounds'].items():
        note = []
        if s['tts_usd'] is None:
            note.append('TTS 단가 미입력: LLM만 합산(하한)')
        if s['null_token_rows']:
            note.append(f"토큰 없는 호출 {s['null_token_rows']}건")
        if s['unknown_models']:
            note.append(f"단가 없는 모델 {s['unknown_models']}")
        rows.append([rid, s['calls'], s['llm_usd'], s['tts_chars'], s['tts_usd'], s['total_usd'],
                     verdict(s['pass']) if s['pass'] is not None else '판정 보류(TTS 단가)', '; '.join(note)])
    lines.append(md_table(['회차', 'LLM 호출', 'LLM $', 'TTS 글자', 'TTS $', '합계 $', '판정', '비고'], rows))
    if report['analysis']:
        a = report['analysis']
        lines += ['', f"## 분석(프로젝트당 1회): 호출 {a['calls']}, LLM ${a['llm_usd']}"]
    for rid, s in report['rounds'].items():
        lines += ['', f'## {rid} 용도별', md_table(['용도', '호출', '입력 토큰', '출력 토큰', '$'],
                  [[k, v['calls'], v['input_tokens'], v['output_tokens'], v['usd']] for k, v in s['by_purpose'].items()])]
    return '\n'.join(lines) + '\n'


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--round', action='append', default=[])
    parser.add_argument('--project')
    parser.add_argument('--prices')
    parser.add_argument('--target', type=float, default=15.0)
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    load_app_env()
    if not args.round and not args.project:
        parser.error('--round 또는 --project 가 필요합니다')
    report = build(args.round, args.project, load_prices(args.prices), args.target)
    md = markdown(report)
    paths = write_report('cost', report, md, args.out)
    print(md)
    print('saved:', *paths)


if __name__ == '__main__':
    main()
