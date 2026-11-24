"""T07 — answer judgment vs golden labels (G4 ≥ 80%) and judgment output-contract error rate (G3 ≤ 5%).

Golden labels: tools/verify/fixtures/golden_1126.csv (one row per answered turn). Columns:
  round_id, answer_seq      which answer (1 = first answered turn of that round, follow-ups included, in order)
  clip_id, set, q_no, quality   bookkeeping (good / partial / bad)
  expected_status           complete | incomplete | unclassified   (labeler A)
  expected_status_b         same, labeler B (optional; enables Cohen's kappa)
  expected_grade            BLUE | YELLOW | RED (optional; derived from status when empty)
  missing_points            ';'-separated (for human review only)
  expected_purpose          사실 확인 | 근거 요구 | 되짚기 | 압박 (optional, reported next to the model's purpose text)

Model grade = D4 mapping on the stored judgment: complete→BLUE, incomplete with satisfied points→YELLOW,
incomplete without→RED, unclassified→YELLOW. Contract error = an answer_judgment log row that is ERROR, needed a
retry (invalid first output), or whose response fails the answerJudgment schema.

    uv run --no-sync python tools/verify/eval_judgment.py --labels tools/verify/fixtures/golden_1126.csv
Read-only (lab DB = PTSSAM_LAB_DB_PATH).
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter, defaultdict

from _qa_common import load_app_env, md_table, verdict, write_report  # noqa: E402

STATUSES = ('complete', 'incomplete', 'unclassified')


def grade_of(judgment: dict | None) -> str | None:
    if not judgment:
        return None
    status = judgment.get('status')
    if status == 'complete':
        return 'BLUE'
    if status == 'incomplete':
        return 'YELLOW' if judgment.get('satisfied_points') else 'RED'
    if status == 'unclassified':
        return 'YELLOW'
    return None


def expected_grade(row: dict) -> str | None:
    if row.get('expected_grade'):
        return row['expected_grade'].strip().upper()
    status = (row.get('expected_status') or '').strip()
    return {'complete': 'BLUE', 'unclassified': 'YELLOW'}.get(status)   # incomplete is ambiguous without a label


def cohen_kappa(a: list[str], b: list[str]) -> float | None:
    pairs = [(x, y) for x, y in zip(a, b) if x and y]
    if not pairs:
        return None
    n = len(pairs)
    observed = sum(x == y for x, y in pairs) / n
    ca, cb = Counter(x for x, _ in pairs), Counter(y for _, y in pairs)
    expected = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    return 1.0 if expected == 1 else round((observed - expected) / (1 - expected), 3)


def answered_turns(state: dict) -> list[dict]:
    return [t for t in state.get('turns', []) if t.get('answer') is not None]


def followup_after(state: dict, turn: dict, window: int = 3) -> dict | None:
    """First FOLLOWUP whose parent is this turn's root question, within the next `window` turns."""
    turns = state.get('turns', [])
    root = turn.get('parent_turn_id') or turn['id']
    idx = next((i for i, t in enumerate(turns) if t['id'] == turn['id']), None)
    if idx is None:
        return None
    for later in turns[idx + 1: idx + 1 + window]:
        if later.get('kind') == 'FOLLOWUP' and later.get('parent_turn_id') in (root, turn['id']):
            return later
    return None


def question_purpose(state: dict, question_id: str | None) -> str | None:
    for q in state.get('questions', []) or []:
        if q.get('id') == question_id:
            return q.get('purpose')
    return None


def contract_errors(round_ids: list[str]) -> dict:
    from jsonschema import Draft202012Validator
    from src.ai_eval import ai_log
    from src.ai_eval.contracts import named_contract
    validator = Draft202012Validator(named_contract('answerJudgment'))
    total, errors, reasons = 0, 0, Counter()
    with ai_log.connect() as db:
        for rid in round_ids:
            for row in db.execute("SELECT status, retry_count, response_json FROM lab_ai_logs "
                                  "WHERE round_id=? AND purpose LIKE 'answer_judgment%'", (rid,)):
                total += 1
                reason = None
                if row['status'] == 'ERROR':
                    reason = 'error'
                elif (row['retry_count'] or 0) > 0:
                    reason = 'retry(invalid first output)'
                else:
                    try:
                        body = json.loads(row['response_json'] or 'null')
                        if body is None or any(True for _ in validator.iter_errors(body)):
                            reason = 'schema'
                    except ValueError:
                        reason = 'unparsable'
                if reason:
                    errors += 1
                    reasons[reason] += 1
    return {'calls': total, 'errors': errors, 'rate': None if not total else round(errors / total, 4),
            'reasons': dict(reasons)}


def evaluate(labels: list[dict], get_round) -> dict:
    by_round: dict[str, list[dict]] = defaultdict(list)
    for row in labels:
        by_round[row['round_id']].append(row)
    items, missing = [], []
    for rid, rows in by_round.items():
        found = get_round(rid)
        if found is None:
            missing.append(rid)
            continue
        state = found['state']
        answered = answered_turns(state)
        for row in rows:
            seq = int(row['answer_seq'])
            turn = answered[seq - 1] if 0 < seq <= len(answered) else None
            judgment = (turn or {}).get('judgment')
            fu = followup_after(state, turn) if turn else None
            items.append({
                'round_id': rid, 'answer_seq': seq, 'clip_id': row.get('clip_id'), 'quality': row.get('quality'),
                'expected_status': (row.get('expected_status') or '').strip() or None,
                'expected_status_b': (row.get('expected_status_b') or '').strip() or None,
                'model_status': (judgment or {}).get('status'),
                'expected_grade': expected_grade(row), 'model_grade': grade_of(judgment),
                'model_missing': (judgment or {}).get('missing_points'),
                'followup': (fu or {}).get('text'), 'followup_purpose': question_purpose(state, (fu or {}).get('question_id')),
                'expected_purpose': row.get('expected_purpose') or None,
                'turn_found': turn is not None, 'judged': judgment is not None,
            })
    judged = [i for i in items if i['judged'] and i['expected_status']]
    status_agree = [i['model_status'] == i['expected_status'] for i in judged]
    graded = [i for i in judged if i['expected_grade']]
    incompletes = [i for i in judged if i['model_status'] == 'incomplete']
    summary = {
        'labels': len(labels), 'matched_turns': sum(i['turn_found'] for i in items), 'judged': len(judged),
        'missing_rounds': missing,
        'status_agreement': None if not judged else round(sum(status_agree) / len(judged), 4),
        'grade_agreement': None if not graded else round(sum(i['model_grade'] == i['expected_grade'] for i in graded) / len(graded), 4),
        'unclassified_rate': None if not judged else round(sum(i['model_status'] == 'unclassified' for i in judged) / len(judged), 4),
        'followup_after_incomplete': None if not incompletes else round(sum(bool(i['followup']) for i in incompletes) / len(incompletes), 4),
        'kappa_labelers': cohen_kappa([i['expected_status'] for i in items], [i['expected_status_b'] for i in items]),
        'confusion': {e: {m: sum(1 for i in judged if i['expected_status'] == e and i['model_status'] == m)
                          for m in STATUSES} for e in STATUSES},
        'by_quality': {q: round(sum(i['model_status'] == i['expected_status'] for i in judged if i['quality'] == q)
                                / max(1, sum(1 for i in judged if i['quality'] == q)), 4)
                       for q in sorted({i['quality'] for i in judged if i['quality']})},
    }
    return {'summary': summary, 'items': items}


def markdown(report: dict, contract: dict) -> str:
    s = report['summary']
    g4 = None if s['status_agreement'] is None else s['status_agreement'] >= 0.8
    g3 = None if contract['rate'] is None else contract['rate'] <= 0.05
    lines = ['# 판정 품질 (T07)', '',
             md_table(['지표', '값', '기준', '판정'], [
                 ['G4 판정 상태 일치율', s['status_agreement'], '≥ 0.80', verdict(g4)],
                 ['등급(BLUE/YELLOW/RED) 일치율', s['grade_agreement'], '참고', '–'],
                 ['G3 출력 계약 오류율', contract['rate'], '≤ 0.05 (11/11 기준 0.427)', verdict(g3)],
                 ['확인 불가 비율', s['unclassified_rate'], '≤ 0.10', verdict(None if s['unclassified_rate'] is None else s['unclassified_rate'] <= 0.10)],
                 ['미완료 뒤 꼬리질문 발생률(3턴 이내)', s['followup_after_incomplete'], '참고', '–'],
                 ['라벨러 간 κ', s['kappa_labelers'], '≥ 0.6 권장', '–'],
             ]),
             '', f"라벨 {s['labels']} · 매칭된 턴 {s['matched_turns']} · 판정 있음 {s['judged']} · 찾지 못한 회차 {s['missing_rounds']}",
             f"계약 오류 내역: {contract['reasons']} (판정 호출 {contract['calls']}건)", '',
             '## 혼동 행렬 (행 = 정답, 열 = 모델)',
             md_table(['정답 \\ 모델', *STATUSES], [[e, *[s['confusion'][e][m] for m in STATUSES]] for e in STATUSES]),
             '', '## 품질별 일치율', md_table(['품질', '일치율'], [[k, v] for k, v in s['by_quality'].items()]),
             '', '## 불일치·꼬리질문 상세',
             md_table(['회차', '#', '품질', '정답', '모델', '모델 빠진 점', '꼬리질문', '꼬리 목적(모델)', '기대 목적'],
                      [[i['round_id'][:8], i['answer_seq'], i['quality'], i['expected_status'], i['model_status'],
                        '; '.join(i['model_missing'] or []), i['followup'], i['followup_purpose'], i['expected_purpose']]
                       for i in report['items'] if i['model_status'] != i['expected_status'] or i['followup']])]
    return '\n'.join(lines) + '\n'


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--labels', required=True)
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    load_app_env()
    with open(args.labels, encoding='utf-8-sig', newline='') as handle:
        labels = [r for r in csv.DictReader(handle) if (r.get('round_id') or '').strip() and not r['round_id'].startswith('#')]
    from src.ai_eval import rounds as R
    report = evaluate(labels, lambda rid: R.get_round(rid, None))
    contract = contract_errors(sorted({r['round_id'] for r in labels}))
    report['contract'] = contract
    md = markdown(report, contract)
    paths = write_report('judgment', report, md, args.out)
    print(md)
    print('saved:', *paths)


if __name__ == '__main__':
    main()
