"""UI 시안(가상질의응답_현업형_시안_v2)에서 확인된 심사위원 3인 고정 페르소나.

시안의 시뮬레이션 화면(04)에 "사업 심사위원 / 기술 심사위원 / 운영 심사위원" 3인이
동시에 배정되고, 질문마다 어느 심사위원이 물었는지 자막에 태깅된다. 꼬리질문은 원 질문을
던진 심사위원이 이어서 묻는다 ("운영 심사위원 · 꼬리 질문").
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Juror:
    key: str
    name: str
    focus: str  # 이 심사위원이 꼬리질문을 만들 때 우선적으로 파고드는 관점


JURORS: dict[str, Juror] = {
    "business": Juror(
        key="business",
        name="사업 심사위원",
        focus="사업성, 예산·지원금 산정 근거, 자부담 비율, 기대효과의 구체성",
    ),
    "technical": Juror(
        key="technical",
        name="기술 심사위원",
        focus="기술적 타당성, 데이터 수집·분석 방식, 솔루션 구성, 공급기업의 구축 역량",
    ),
    "operations": Juror(
        key="operations",
        name="운영 심사위원",
        focus="추진 일정, 인력 투입 계획, 현장 운영 지속가능성, 리스크·예외상황 대응",
    ),
}


def get_juror(key: str) -> Juror:
    try:
        return JURORS[key]
    except KeyError as e:
        raise ValueError(f"알 수 없는 심사위원 키: {key!r} (사용 가능: {list(JURORS)})") from e
