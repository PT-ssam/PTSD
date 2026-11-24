"""T05 — realtime latency: VAD end → next question's first audio, with a per-stage breakdown (G2: p50 ≤ 2.0s, p95 ≤ 3.0s).

Two inputs, either or both:

1) --events <jsonl>  timestamp events (browser console export and/or server WS log), one JSON object per line:
       {"turn": "t3", "event": "<name>", "t": <epoch ms>}
   events (only the ones you have are used):
       speech_end            user actually stopped talking (browser RMS drops / manual mark)
       vad_end               VAD / turn decision says "finished"            ← G2 starts here
       answer_sent           client sent the answer (HTTP POST or WS message)
       next_question         client received the next question text/id
       tts_first_byte        first audio byte of the next question arrived  ← G2 ends here
       play_start            audio element actually started playing
   Browser snippet (paste in voice.js or DevTools while testing):
       window.__lat = window.__lat || []; const mark = (turn, event) => window.__lat.push({turn, event, t: Date.now()});
       // at the end: copy(window.__lat.map(e => JSON.stringify(e)).join('\\n'))  → save as events.jsonl

2) --round <id>  server-side step latencies from lab_flow_steps (voice + round flows), e.g. turn-decision, answer,
   question-audio, final_stt, judgment nodes — tells which stage to fix when G2 fails.

    uv run --no-sync python tools/verify/latency_report.py --events events.jsonl [--round <id>]
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

from _qa_common import load_app_env, md_table, percentile, verdict, write_report  # noqa: E402

SEGMENTS = [   # name, start event, end event, budget seconds (04-test-plan T05) or None
    ('G2 VAD 끝 → 첫 음성 바이트', 'vad_end', 'tts_first_byte', None),
    ('체감: 말 멈춤 → 재생 시작', 'speech_end', 'play_start', None),
    ('무음 대기 + VAD 판정', 'speech_end', 'vad_end', 0.8),
    ('VAD 끝 → 답변 전송', 'vad_end', 'answer_sent', None),
    ('답변 전송 → 다음 질문 수신', 'answer_sent', 'next_question', 0.1),
    ('다음 질문 → 첫 음성 바이트', 'next_question', 'tts_first_byte', 0.3),
    ('첫 음성 바이트 → 재생 시작', 'tts_first_byte', 'play_start', 0.5),
]
G2_P50, G2_P95 = 2.0, 3.0


def load_events(path: str) -> dict[str, dict[str, float]]:
    turns: dict[str, dict[str, float]] = defaultdict(dict)
    for line in Path(path).read_text(encoding='utf-8').splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        e = json.loads(line)
        turns[str(e['turn'])].setdefault(e['event'], float(e['t']))   # first occurrence wins
    return dict(turns)


def segments(turns: dict[str, dict[str, float]]) -> dict:
    out = {}
    for name, start, end, budget in SEGMENTS:
        values = [(ev[end] - ev[start]) / 1000 for ev in turns.values() if start in ev and end in ev and ev[end] >= ev[start]]
        p50, p95 = percentile(values, 50), percentile(values, 95)
        out[name] = {'n': len(values), 'p50': p50, 'p95': p95, 'max': max(values) if values else None, 'budget': budget,
                     'pass': None if p50 is None or budget is None else p50 <= budget}
    g2 = out[SEGMENTS[0][0]]
    g2['pass'] = None if g2['p50'] is None else (g2['p50'] <= G2_P50 and g2['p95'] <= G2_P95)
    return out


def server_steps(round_ids: list[str]) -> dict:
    from src.ai_eval import ai_log
    by_step: dict[str, list[float]] = defaultdict(list)
    errors: dict[str, int] = defaultdict(int)
    with ai_log.connect() as db:
        for rid in round_ids:
            for row in db.execute('SELECT flow, step, status, latency_ms FROM lab_flow_steps WHERE round_id=?', (rid,)):
                key = f"{row['flow']}:{row['step']}"
                if row['latency_ms'] is not None:
                    by_step[key].append(row['latency_ms'] / 1000)
                if row['status'] == 'ERROR':
                    errors[key] += 1
    return {k: {'n': len(v), 'p50': percentile(v, 50), 'p95': percentile(v, 95), 'errors': errors.get(k, 0)}
            for k, v in sorted(by_step.items())}


def markdown(report: dict) -> str:
    lines = ['# 실시간 지연 (T05)', '']
    if report.get('segments'):
        lines.append(md_table(['구간', 'n', 'p50 s', 'p95 s', '최대 s', '예산(p50)', '판정'],
                              [[k, v['n'], v['p50'], v['p95'], v['max'], v['budget'] if v['budget'] else
                                (f'p50 ≤ {G2_P50}, p95 ≤ {G2_P95}' if k.startswith('G2') else '참고'), verdict(v['pass'])]
                               for k, v in report['segments'].items()]))
        n = report['segments'][SEGMENTS[0][0]]['n']
        if n < 30:
            lines += ['', f'주의: G2 표본 {n}턴 — 04 계획의 최소 30턴 미만이라 참고값이다.']
    if report.get('server'):
        lines += ['', '## 서버 단계별 (lab_flow_steps)',
                  md_table(['단계', 'n', 'p50 s', 'p95 s', '오류'],
                           [[k, v['n'], v['p50'], v['p95'], v['errors']] for k, v in report['server'].items()])]
    return '\n'.join(lines) + '\n'


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--events')
    parser.add_argument('--round', action='append', default=[])
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    if not args.events and not args.round:
        parser.error('--events 또는 --round 가 필요합니다')
    load_app_env()
    report = {}
    if args.events:
        turns = load_events(args.events)
        report['turns'] = turns
        report['segments'] = segments(turns)
    if args.round:
        report['server'] = server_steps(args.round)
    md = markdown(report)
    paths = write_report('latency', report, md, args.out)
    print(md)
    print('saved:', *paths)


if __name__ == '__main__':
    main()
