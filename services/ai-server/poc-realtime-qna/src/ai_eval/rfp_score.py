"""RFP 환산 점수(11.18 시안): 회차 보고서의 RFP 평가 항목 표를 100점 만점 점수로 바꾼다.

* 항목 평균 = 항목 행의 4개 지표(정확성·논리성·설득력·대응 태도) 중 값이 있는 것의 평균(10점 만점).
  지표 값은 이미 '심사위원 채점에서 최고·최저를 뺀 평균'을 질문별로 모은 정수다(round_reports.item_table).
* 예상 득점 = 항목 평균 ÷ 10 × 배점.
* 환산 점수 = Σ(예상 득점) ÷ Σ(질문이 나온 항목의 배점) × 100. 배점 합이 100이고 모든 항목에 질문이 있으면
  예상 득점의 단순 합과 같다. 질문이 없던 항목은 분모에서 빠진다(시안 `js`와 같은 규칙).
* 협상적격 기준 = 기술능력 평가점수가 배점의 85% 이상(공공 협상에 의한 계약 기준, RFP마다 다를 수 있음).
* 항목 판정: 항목 평균이 LOW_THRESHOLD(6) 이상이면 '준비됨', 아니면 '보완 필요'.

순수 함수만 둔다(DB·네트워크 없음).
"""
from __future__ import annotations

INDICATORS = ('accuracy', 'logic', 'persuasion', 'attitude')
NEGOTIATION_RATIO = 0.85
NEGOTIATION_THRESHOLD = 85      # 100점 만점 기준
READY_THRESHOLD = 6             # round_reports.LOW_THRESHOLD 와 같은 값(지표 6 미만 = 낮음)


def r1(value: float | None) -> float | None:
    """소수 첫째 자리 반올림(.5 올림; 부동소수 오차 보정)."""
    if value is None:
        return None
    sign = -1 if value < 0 else 1
    return sign * int(abs(value) * 10 + 0.5 + 1e-9) / 10


def num_text(value: float | int | None) -> str:
    """화면 문구용 숫자: 85.0 → '85', 72.3 → '72.3' (시안의 JS 숫자 표기와 같게)."""
    if value is None:
        return ''
    value = r1(float(value))
    return str(int(value)) if float(value).is_integer() else f'{value}'


def item_mean(row: dict) -> float | None:
    """채점된 이름 있는 항목(질문 1개 이상 · 배점 있음)의 지표 평균. 아니면 None."""
    if not row or not row.get('question_count') or row.get('item_key') is None or row.get('points') is None:
        return None
    values = [row.get(ind) for ind in INDICATORS if row.get(ind) is not None]
    return sum(values) / len(values) if values else None


def item_expected(row: dict) -> float | None:
    mean = item_mean(row)
    return None if mean is None else r1(mean / 10 * float(row['points']))


def item_ready(row: dict) -> bool | None:
    mean = item_mean(row)
    return None if mean is None else mean >= READY_THRESHOLD


def rfp_score(report_or_table) -> float | None:
    """보고서(또는 item_table 목록)의 RFP 환산 점수(100점 만점, 소수 첫째 자리). 채점된 항목이 없으면 None."""
    table = report_or_table.get('item_table') if isinstance(report_or_table, dict) else report_or_table
    got = total = 0.0
    for row in table or []:
        mean = item_mean(row)
        if mean is None:
            continue
        points = float(row['points'])
        got += points * mean / 10
        total += points
    return r1(got / total * 100) if total else None


def annotate_report(report: dict | None) -> dict | None:
    """읽을 때마다 붙이는 파생 필드: rfp_score · rfp_threshold, 항목 행마다 expected(예상 득점) · ready(판정)."""
    if not report:
        return report
    result = {**report, 'rfp_threshold': NEGOTIATION_THRESHOLD}
    if isinstance(report.get('item_table'), list):
        result['item_table'] = [{**row, 'expected': item_expected(row), 'ready': item_ready(row)}
                                for row in report['item_table']]
    result['rfp_score'] = rfp_score(result.get('item_table'))
    return result
