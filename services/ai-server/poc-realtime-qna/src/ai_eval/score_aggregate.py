# 출처: 이성환 독립 업무 ③(11/25 제출, 3_점수집계/aggregate.py) 그대로. 06 D1·D27 기준 구현.
# 레포의 실제 집계는 src/evaluation.aggregate_indicator_scores 가 같은 규칙으로 한다(이 모듈은 기준 구현·회귀 테스트용).
"""질문별 4항목 점수 집계 (06 D1·D27, 02 7.3) — 이성환 구현.

규칙
1. 점수는 정수 1~10. 아니면 ValueError.
2. 응답한 위원이 3명 미만이면 InsufficientJudges(그 질문은 채점 실패).
3. 3~4명이면 단순 평균(제외 없음).
4. 5명 이상이면 최고 1개·최저 1개를 제외한 평균. 동점이어도 정확히 1개씩만 뺀다.
   (점수, judge_id) 오름차순으로 정렬해 맨 앞(최저)과 맨 뒤(최고)를 제외한다.
5. expert_guard=True(환경변수 PTSSAM_SCORE_EXPERT_GUARD=on에 대응)이면 expert_keys에 있는 위원은 제외 대상에서
   빼고(protected), 나머지 위원 중에서 최고·최저를 1개씩 제외한다. 나머지가 2명 미만이면 아무도 빼지 않는다.
   scores에 없는 expert 키는 무시한다. expert_guard=False(기본)이면 expert_keys를 무시한다(D1).
6. 화면 표시는 반올림(0.5는 올림) 정수 → round_half_up. 파이썬 round()는 6.5→6이라 쓰면 안 된다.
7. 회차 값 = 질문별 값(소수)의 평균 → session_value. 빈 목록이면 ValueError.

완성 기준: python3 -m unittest -v 전부 통과. 이 파일만 고치고 test_aggregate.py는 고치지 않는다.
완성본은 박준형이 조직 저장소 evaluation.aggregate_indicator_scores 에 옮긴다(AI-33).
"""
# dataclass는 평균과 위원 목록을 담는 결과 객체를 간단히 정의하게 해 준다.
# Decimal과 ROUND_HALF_UP은 화면 표시용 '0.5 올림' 반올림에 사용한다.
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP


class InsufficientJudges(ValueError):
    """응답 위원이 3명 미만."""


# 함수의 반환값 묶음. 예: Result(avg=6.333..., excluded=['J2', 'J5'], protected=[])
# default_factory=list는 결과 객체마다 별도의 빈 목록을 만들어 목록 공유를 방지한다.
@dataclass
class Result:
    avg: float                                     # 제외 후 평균(소수 유지)
    excluded: list = field(default_factory=list)   # 제외한 judge_id (최저, 최고 순서 무관)
    protected: list = field(default_factory=list)  # 보호한 전문가 judge_id (정렬)


def aggregate(scores: dict, expert_keys=(), expert_guard: bool = False, score_min: int = 1,
              score_max: int = 10) -> Result:
    # 입력: 한 질문의 한 평가 항목에 대한 {위원 ID: 정수 점수}.
    # 정확성·논리성·설득력·대응태도는 각각 이 함수를 호출하여 집계한다.
    # expert_keys: 전문가 ID 목록, expert_guard: 전문가 보호를 켜는 옵션(기본 OFF).
    # score_min/max: 허용 점수 범위(기본 1~10, 양 끝 포함).

    # 1. items()로 위원 ID와 점수를 한 쌍씩 꺼내 모든 점수를 먼저 검사한다.
    # bool은 Python에서 int의 하위 타입이므로 True/False를 별도로 거부한다.
    # 잘못된 점수는 조용히 버리거나 보정하지 않고 ValueError로 호출부에 알린다.
    for judge_id, score in scores.items():
        if isinstance(score, bool) or not isinstance(score, int) or not score_min <= score <= score_max:
            raise ValueError(f"Invalid score for {judge_id}: {score!r}")
    # 2. len(scores)는 응답 위원 수다. 최소 3명이 있어야 집계할 수 있다.
    # InsufficientJudges로 일반 입력 오류와 위원 부족을 구분할 수 있다.
    if len(scores) < 3:
        raise InsufficientJudges("At least three judges are required")

    # 3. 보호 옵션이 켜져 있을 때만 실제 응답한 전문가를 보호한다.
    # set은 중복 ID를 제거하고, intersection은 scores의 키와 겹치는 ID만 남긴다.
    # sorted는 보호 목록을 ID 순으로 정렬한다. 옵션이 꺼져 있으면 빈 목록이다.
    protected = sorted(set(expert_keys).intersection(scores)) if expert_guard else []
    # 포함 여부를 반복 확인하기 위해 보호 목록을 집합(set)으로도 보관한다.
    protected_keys = set(protected)
    # 4. 기본은 제외 없음. 3~4명일 때는 이 빈 목록을 그대로 사용한다.
    excluded = []
    if len(scores) >= 5:
        # 전체 위원이 5명 이상일 때만 최고·최저 제외를 시도한다.
        # 보호된 전문가는 후보에서 빠지지만, 뒤의 평균 계산에는 포함된다.
        # (점수, ID) 튜플은 점수 우선, 동점이면 문자열 ID 순서로 정렬된다.
        # 예: (4, 'J2'), (4, 'J4'), (6, 'J5'), (9, 'J1'), (9, 'J3').
        candidates = sorted(
            (score, judge_id) for judge_id, score in scores.items()
            if judge_id not in protected_keys
        )
        # 서로 다른 후보가 최소 2명이어야 최저·최고를 각각 제외할 수 있다.
        # 후보가 0~1명이면 전문가를 포함한 모든 응답 점수를 유지한다.
        if len(candidates) >= 2:
            # [0]은 첫 후보, [-1]은 마지막 후보, [1]은 튜플 안의 위원 ID다.
            # 위 예에서는 J2와 J3만 제외한다. 동점자를 전부 제외하지 않는다.
            excluded = [candidates[0][1], candidates[-1][1]]

    # 5. 제외 위원 이외의 점수만 새 목록에 모은다. 원본 scores는 변경하지 않는다.
    excluded_keys = set(excluded)
    retained = [score for judge_id, score in scores.items() if judge_id not in excluded_keys]
    # 합계 / 개수로 평균을 내고, 제외·보호 위원 목록과 함께 반환한다.
    # avg는 소수를 유지한다. 표시용 반올림은 round_half_up에서 별도로 수행한다.
    return Result(avg=sum(retained) / len(retained), excluded=excluded, protected=protected)


def round_half_up(x: float) -> int:
    # 화면 표시 전용: 6.5 -> 7, 6.49 -> 6. Python 기본 round(6.5)는 6이다.
    # str(x)를 거쳐 Decimal을 만들면 float의 이진 표현 오차가 그대로 유입되는 것을 줄인다.
    # quantize(Decimal('1'))로 정수 자리까지 반올림한 뒤 int로 변환한다.
    return int(Decimal(str(x)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def session_value(values: list) -> float:
    # 입력은 동일 평가 항목의 질문별 소수 평균 목록이다. 예: [6.0, 7.0, 8.0].
    # 반올림한 표시값을 넣지 않아야 중간 반올림으로 회차 평균이 달라지지 않는다.
    # 빈 목록은 평균을 구할 수 없으므로 나누기 전에 명시적인 오류를 낸다.
    if not values:
        raise ValueError("At least one question value is required")
    # 질문마다 같은 가중치를 적용한 회차 평균을 반환한다(예: 위 목록은 7.0).
    return sum(values) / len(values)

