"""Cross-round aggregates for the 11.16 design: '분야별 심사위원' (dashboard card) and the
'누적 보고서 · 발표 준비 현황' A4 summary (#/p/:id/summary, 11.18: 연습 · 실전 모든 회차, RFP 환산 점수) and the
round report's '심사위원별 결과'.

Only what the rounds already store is used:
* round state: mode, judges, practice.judge_keys, persona_settings (attitude/role per judge), turns[].judgment
* stored round report: questions[] (judge_key, avg per indicator, followup_count), indicators, item_table

연습 = server modes 'custom' and 'practice'; 실전 = 'real' (and old rounds without a mode).
"""
from __future__ import annotations

import asyncio
from datetime import date

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse

from . import modes
from . import rfp_score
from . import round_reports as RR
from . import rounds as R

router = APIRouter()

MODE_KINDS = ('practice', 'real')
MODE_LABELS = {'practice': '연습 모드', 'real': '실전 모드'}
STANCES = tuple(modes.ATTITUDES)          # friendly, neutral, hostile
DEFAULT_STANCE = 'neutral'


def mode_kind(state: dict) -> str:
    return 'practice' if (state or {}).get('mode') in ('custom', 'practice') else 'real'


def _r1(value: float | None) -> float | None:
    return None if value is None else round(value + 1e-9, 1)


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def question_score(question: dict) -> float | None:
    """One question's score: mean of its four indicator values (1–10)."""
    values = [question['avg'][ind] for ind in RR.INDICATORS if (question.get('avg') or {}).get(ind) is not None]
    return _mean(values)


def report_average(report: dict) -> float | None:
    values = [RR._avg_of(report, ind) for ind in RR.INDICATORS]
    values = [v for v in values if v is not None]
    return _mean(values)


def participants(state: dict) -> list[str]:
    """Judges seated in the round: 심사위원 설정에서 남긴 위원(seated) · 연습 일부 위원(picked), else all."""
    picked = state.get('seated') or (state.get('practice') or {}).get('judge_keys')
    if picked:
        return list(picked)
    return [judge.get('key') for judge in state.get('judges') or [] if isinstance(judge, dict) and judge.get('key')]


def judge_stats(pairs: list[tuple[dict, dict]], judges: list[dict]) -> list[dict]:
    """Per judge over the given (round row, report) pairs: questions asked, follow-ups, attitude (우호도) and role
    (직책) distribution of the rounds the judge sat in, mean score of the judge's questions and the share of
    answers the live judgment rated complete."""
    order = [judge.get('key') for judge in judges if isinstance(judge, dict) and judge.get('key')]
    names = {judge['key']: judge.get('name') for judge in judges if isinstance(judge, dict) and judge.get('key')}
    stats: dict[str, dict] = {}

    def slot(key: str) -> dict:
        if key not in stats:
            stats[key] = {'judge_key': key, 'name': names.get(key) or key, 'rounds': 0, 'questions': 0, 'followups': 0,
                          'attitudes': {stance: 0 for stance in STANCES}, '_roles': {}, '_scores': [],
                          '_ind': {ind: [] for ind in RR.INDICATORS}, 'judged': 0, 'complete': 0}
            if key not in order:
                order.append(key)
        return stats[key]

    for row, report in pairs:
        state = row['state']
        for judge in state.get('judges') or []:
            if isinstance(judge, dict) and judge.get('key') and not names.get(judge['key']):
                names[judge['key']] = judge.get('name')
        settings = (state.get('persona_settings') or {}) if modes._has_personas(state) else {}
        for key in participants(state):
            item = slot(key)
            item['rounds'] += 1
            persona = settings.get(key) or {}
            stance = persona.get('attitude') if persona.get('attitude') in STANCES else DEFAULT_STANCE
            item['attitudes'][stance] += 1
            if persona.get('role'):
                item['_roles'][persona['role']] = item['_roles'].get(persona['role'], 0) + 1
        for question in report.get('questions') or []:
            key = question.get('judge_key')
            if not key:
                continue
            item = slot(key)
            item['questions'] += 1
            item['followups'] += int(question.get('followup_count') or 0)
            score = question_score(question)
            if score is not None:
                item['_scores'].append(score)
            for ind in RR.INDICATORS:
                value = (question.get('avg') or {}).get(ind)
                if value is not None:
                    item['_ind'][ind].append(value)
        for turn in state.get('turns') or []:
            if turn.get('kind') not in R.ASKED_KINDS or turn.get('judgment_status') != 'done' or not turn.get('judge_key'):
                continue
            item = slot(turn['judge_key'])
            item['judged'] += 1
            item['complete'] += (turn.get('judgment') or {}).get('status') == 'complete'

    result = []
    for key in order:
        item = stats.get(key)
        if item is None or not (item['questions'] or item['rounds']):
            continue
        roles = sorted(item.pop('_roles').items(), key=lambda kv: (-kv[1], kv[0]))
        scores, per_ind = item.pop('_scores'), item.pop('_ind')
        item['name'] = names.get(key) or item['name']
        item['roles'] = [{'role': role, 'count': count} for role, count in roles]
        item['avg_score'] = _r1(_mean(scores))
        item['indicators'] = {ind: _r1(_mean(values)) for ind, values in per_ind.items()}
        item['complete_rate'] = round(item['complete'] / item['judged'], 2) if item['judged'] else None
        result.append(item)
    return result


def judge_results(state: dict, report: dict) -> list[dict]:
    """회차 보고서 '심사위원별 결과'(11.18 시안): 앉은 위원(+질문한 위원)마다 우호도 · 세부 분야 · 직책 · 질문 수 ·
    받은 평균(그 위원 질문들의 지표 값 전체 평균) · 가장 어려웠던 질문(지표 합이 가장 낮은 질문)."""
    names = {judge.get('key'): judge.get('name') for judge in state.get('judges') or [] if isinstance(judge, dict)}
    settings = (state.get('persona_settings') or {}) if modes._has_personas(state) else {}
    order = list(participants(state))
    questions = [q for q in report.get('questions') or [] if q.get('judge_key')]
    for question in questions:
        if question['judge_key'] not in order:
            order.append(question['judge_key'])
    result = []
    for key in order:
        mine = [q for q in questions if q['judge_key'] == key]
        values = [v for q in mine for v in ((q.get('avg') or {}).get(ind) for ind in RR.INDICATORS) if v is not None]
        scored = [q for q in mine if any((q.get('avg') or {}).get(ind) is not None for ind in RR.INDICATORS)]
        hardest = min(scored, key=lambda q: (sum(v for v in (q.get('avg') or {}).values() if v is not None),
                                             q.get('no') or 0)) if scored else None
        persona = settings.get(key) or {}
        result.append({'judge_key': key, 'name': names.get(key) or key,
                       'attitude': persona.get('attitude') if persona.get('attitude') in STANCES else None,
                       'role': persona.get('role'), 'specialty': persona.get('specialty'),
                       'question_count': len(mine), 'avg': _r1(_mean(values)),
                       'hardest': {'title': hardest.get('title'), 'no': hardest.get('no')} if hardest else None})
    return result


def mode_pairs(rows: list[dict], reports: dict[str, dict | None], kind: str | None) -> list[tuple[dict, dict]]:
    return [(row, reports[row['id']]) for row in rows
            if reports.get(row['id']) and (kind is None or mode_kind(row['state']) == kind)]


def judge_stats_by_mode(rows: list[dict], reports: dict[str, dict | None], judges: list[dict],
                        kind: str | None = None) -> dict[str, list[dict]]:
    kinds = (kind,) if kind in MODE_KINDS else MODE_KINDS
    return {k: judge_stats(mode_pairs(rows, reports, k), judges) for k in kinds}


# ---------------------------------------------------------------- 누적 보고서

def ordinals(rows: list[dict]) -> dict[str, int]:
    """Per-mode round number (연습 1·2…, 실전 1·2…) by round_no, counting every round of that mode."""
    seen = {kind: 0 for kind in MODE_KINDS}
    result = {}
    for row in sorted(rows, key=lambda r: (r['state'].get('round_no') or 0, r['id'])):
        kind = mode_kind(row['state'])
        seen[kind] += 1
        result[row['id']] = seen[kind]
    return result


KIND_SHORT = {'practice': '연습', 'real': '실전'}


def _d_day(presentation: str | None, today: str) -> int | None:
    if not presentation:
        return None
    try:
        return (date.fromisoformat(presentation) - date.fromisoformat(today)).days
    except ValueError:
        return None


def _item_rows(report: dict) -> dict:
    return {row.get('item_key'): row for row in report.get('item_table') or [] if row.get('item_key') is not None}


def summary(project_id: str, owner: str | None, author: dict | None = None, today: str | None = None) -> dict:
    """누적 보고서 · 발표 준비 현황(11.18 시안): 연습 · 실전 모든 회차를 한 장에.

    점수의 기준(basis)은 실전 기록이 있으면 실전, 없으면 연습. '준비 현황' · '항목별 준비도'는 기준 모드의 최근 회차,
    '환산 점수 추이' · '여러 번 막힌 질문'은 모든 완료 회차를 쓴다.
    """
    project = R.get_project(project_id, owner)
    if project is None:
        raise KeyError(project_id)
    analysis = R.project_analysis(project)
    judges = [judge for judge in analysis.get('judges') or [] if isinstance(judge, dict) and judge.get('key')]
    items = {item.get('key'): item for item in analysis.get('evaluation_items') or [] if isinstance(item, dict)}
    judge_names = {judge['key']: judge.get('name') for judge in judges}
    rows = R.list_rounds(project_id, owner)
    numbers = ordinals(rows)
    reports = {row['id']: RR.load_report(row['id']) for row in rows if row['state'].get('status') == 'REPORTED'}
    pairs = mode_pairs(rows, reports, None)
    pairs.sort(key=lambda pair: (pair[0]['state'].get('round_no') or 0, pair[0]['id']))
    today = today or date.today().isoformat()
    presentation = str(project.get('presentation_date') or '')[:10] or None
    d_day = _d_day(presentation, today)
    threshold = rfp_score.NEGOTIATION_THRESHOLD
    base = {'proposal': {'id': project_id, 'title': project.get('title'), 'presentation_date': presentation, 'd_day': d_day},
            'generated_on': today, 'author': author or None, 'threshold': threshold,
            'low_threshold': RR.LOW_THRESHOLD, 'scale': RR.SCALE, 'round_count': len(pairs), 'total_rounds': len(pairs)}

    round_rows = []
    for row, report in pairs:
        state, kind = row['state'], mode_kind(row['state'])
        round_rows.append({'round_id': row['id'], 'round_no': state.get('round_no'), 'kind': kind,
                           'no': numbers[row['id']], 'label': f"{KIND_SHORT[kind][0]}{numbers[row['id']]}",
                           'started_at': state.get('started_at'), 'duration_sec': state.get('duration_sec'),
                           'rfp_score': report.get('rfp_score'),
                           'indicators': {ind: RR._avg_of(report, ind) for ind in RR.INDICATORS}})
        # v5 시안: 회차 점수 = 4개 지표 평균(10점 만점)
        values = [v for v in round_rows[-1]['indicators'].values() if v is not None]
        round_rows[-1]['avg'] = rfp_score.r1(sum(values) / len(values)) if values else None
    real = [r for r in round_rows if r['kind'] == 'real']
    practice = [r for r in round_rows if r['kind'] == 'practice']
    basis = 'real' if real else 'practice'
    counts = {'real': len(real), 'practice': len(practice),
              'real_best': max((r['rfp_score'] for r in real if r['rfp_score'] is not None), default=None),
              'real_best_avg': max((r['avg'] for r in real if r['avg'] is not None), default=None),
              'practice_duration_sec': sum(int(r['duration_sec'] or 0) for r in practice)}
    if not pairs:
        return {**base, 'period': None, 'rounds': [], 'basis': basis, 'basis_label': KIND_SHORT[basis], 'latest': None,
                'counts': counts, 'items': [], 'weak': {'count': 0, 'total': 0, 'points': 0}, 'headline': None,
                'repeated': [], 'todo': []}

    basis_pairs = [(row, report) for row, report in pairs if mode_kind(row['state']) == basis]
    basis_rows = [r for r in round_rows if r['kind'] == basis]
    last_row, last = basis_pairs[-1]
    first = basis_pairs[0][1] if len(basis_pairs) > 1 else None
    score = last.get('rfp_score')
    first_score = first.get('rfp_score') if first else None
    avg_now = basis_rows[-1]['avg']
    avg_first = basis_rows[0]['avg'] if len(basis_rows) > 1 else None
    latest = {'round_id': last_row['id'], 'kind': basis, 'no': numbers[last_row['id']], 'rfp_score': score,
              'first_rfp_score': first_score,
              'delta': rfp_score.r1(score - first_score) if score is not None and first_score is not None else None,
              'avg': avg_now, 'first_avg': avg_first,
              'avg_delta': rfp_score.r1(avg_now - avg_first) if avg_now is not None and avg_first is not None else None}

    first_rows = _item_rows(first) if first else {}
    table = []
    for row in last.get('item_table') or []:
        if row.get('item_key') is None:
            continue
        mean = rfp_score.item_mean(row)
        lowest = None
        if mean is not None:
            valued = [ind for ind in RR.INDICATORS if row.get(ind) is not None]
            low = min(valued, key=lambda ind: (row[ind], RR.INDICATORS.index(ind)))
            lowest = {'indicator': low, 'label': RR.label(low), 'value': row[low]}
        before = rfp_score.item_mean(first_rows.get(row['item_key']) or {})
        table.append({'item_key': row['item_key'], 'name': row.get('name'), 'points': row.get('points'),
                      'judge_name': row.get('judge_name'), 'question_count': row.get('question_count'),
                      **{ind: row.get(ind) if mean is not None else None for ind in RR.INDICATORS},
                      'avg': rfp_score.r1(mean), 'expected': rfp_score.item_expected(row), 'lowest': lowest,
                      'delta': (rfp_score.r1((mean - before) / 10 * float(row['points']))
                                if mean is not None and before is not None else None),
                      'ready': rfp_score.item_ready(row)})
    table.sort(key=lambda r: (r['points'] is None, -(r['points'] or 0), str(r['name'])))
    weak_items = [r for r in table if r['ready'] is False]
    weak = {'count': len(weak_items), 'total': len(table), 'points': sum(r['points'] or 0 for r in weak_items)}
    biggest = max(weak_items, key=lambda r: r['points'] or 0) if weak_items else None

    label = KIND_SHORT[basis]
    headline = None
    if avg_now is not None:   # v5 시안: 협상적격(환산 100점) 대신 10점 만점 평균
        num = rfp_score.num_text
        headline = f'최근 {label} 평균 {num(avg_now)}점(10점 만점)입니다.'
        if latest['avg_delta'] is not None:
            d = latest['avg_delta']
            headline += f" 첫 {label}보다 {'±0' if d == 0 else ('+' if d > 0 else '') + num(d)}점."
        if biggest:
            headline += (f" 배점이 가장 큰 보완 항목은 '{biggest['name']}'({num(biggest['points'])}점, "
                         f"{biggest['lowest']['label']} {num(biggest['lowest']['value'])})입니다.")
        if not real:
            headline += ' 아직 실전 모드 기록이 없습니다.'

    low = RR.frequent_low(pairs, {k: {'name': v} for k, v in judge_names.items()}, items) if len(pairs) > 1 else []
    repeated = [{'question_text': t['question_text'], 'title': t.get('title') or t['question_text'],
                 'judge_name': t.get('judge_name'), 'item_name': t.get('item_name'), 'count': t['count'],
                 'low_indicators': t['low_indicators']} for t in low if t['count'] >= 2][:4]

    todo = []
    for item in sorted(weak_items, key=lambda r: -(r['points'] or 0))[:2]:
        todo.append({'title': f"{item['name']} {item['lowest']['label']} 보완",
                     'detail': f"배점 {rfp_score.num_text(item['points'])}점 · 근거 자료와 숫자 준비"})
    for topic in repeated[:2]:
        todo.append({'title': f"'{topic['title']}' 답변 다시 정리",
                     'detail': f"{topic['count']}번 막힘 · {' · '.join(RR.label(i) for i in topic['low_indicators'])} 낮음"})
    if real:
        if d_day is not None and 0 <= d_day <= 7:
            todo.append({'title': '발표 전 실전 모드로 마지막 점검', 'detail': f"발표까지 {'D-DAY' if d_day == 0 else f'D-{d_day}'}"})
    else:
        todo.append({'title': '실전 모드로 한 번 이상 진행', 'detail': None})
    if not todo:
        todo.append({'title': '실전 모드로 한 번 더 진행해 점수 유지 확인', 'detail': None})

    return {**base, 'period': {'start': round_rows[0]['started_at'], 'end': round_rows[-1]['started_at']},
            'rounds': round_rows, 'basis': basis, 'basis_label': label, 'latest': latest, 'counts': counts,
            'items': table, 'weak': weak, 'headline': headline, 'repeated': repeated, 'todo': todo}


def dashboard_judges(project_id: str, owner: str | None, kind: str | None = None) -> dict:
    """Dashboard '분야별 심사위원' card: {mode: [judge stats]} for one mode tab (or both)."""
    if kind is not None and kind not in MODE_KINDS:
        raise ValueError('mode는 practice 또는 real 이어야 합니다.')
    project = R.get_project(project_id, owner)
    if project is None:
        raise KeyError(project_id)
    judges = R.project_analysis(project).get('judges') or []
    rows = R.list_rounds(project_id, owner)
    reports = {row['id']: RR.load_report(row['id']) for row in rows if row['state'].get('status') == 'REPORTED'}
    return {'judge_stats': judge_stats_by_mode(rows, reports, judges, kind)}


@router.get('/api/proposals/{project_id}/dashboard/judges')
async def dashboard_judges_endpoint(project_id: str, mode: str | None = Query(None, max_length=16)):
    owner = R._owner()
    try:
        return await asyncio.to_thread(dashboard_judges, project_id, owner, mode)
    except KeyError:
        return JSONResponse({'error': '제안서를 찾을 수 없습니다.'}, status_code=404)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)


def _author(owner: str | None) -> dict | None:
    if not owner:
        return None
    try:
        from .account import get_account
        account = get_account(owner)
    except Exception:   # the profile is decoration; the summary must not fail on it
        return None
    if not account:
        return None
    return {'name': account.get('name') or str(account.get('email') or '').split('@')[0],
            'dept': account.get('dept'), 'title': account.get('title'), 'email': account.get('email')}


@router.get('/api/proposals/{project_id}/summary')
async def summary_endpoint(project_id: str, mode: str | None = Query(None, max_length=16),
                           today: str | None = Query(None, max_length=10)):
    # 11.18 시안: 연습 · 실전 모든 회차를 한 보고서로 묶으므로 mode는 받기만 하고 쓰지 않는다(예전 링크 호환).
    del mode
    owner = R._owner()
    try:
        if today:
            try:
                date.fromisoformat(today)
            except ValueError:
                raise ValueError('기준 날짜 형식이 올바르지 않습니다 (YYYY-MM-DD).') from None
        return await asyncio.to_thread(summary, project_id, owner, _author(owner), today)
    except KeyError:
        return JSONResponse({'error': '제안서를 찾을 수 없습니다.'}, status_code=404)
    except ValueError as exc:
        return JSONResponse({'error': str(exc)}, status_code=422)
