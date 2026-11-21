""""질문 다시 듣기" 사용 시 대응 태도 감점 (UI 시안 04 시뮬레이션 화면에서 확인된 규칙).

시안 문구: `이번 질문 1회 · 사용 시 대응 태도 감점` — 질문당 재생은 1회만 허용되고, 쓰면
고정 감점이 붙는다. 실제 서비스의 전체 배점 체계(4개 지표 합산 → 100점 환산 공식)는 아직
팀에서 확정되지 않았으므로, 여기서는 "/10점 만점 중 재생 1회당 -N점"으로 단순하게 잡아
로직이 끝까지 연결되는지만 검증한다. PENALTY_PER_REPLAY는 참고값이며 실제 배점은
팀 합의가 필요하다.
"""
from __future__ import annotations

from dataclasses import dataclass

MAX_ATTITUDE_SCORE = 10
PENALTY_PER_REPLAY = 3  # 참고값 — 실제 배점은 팀에서 확정 필요
MAX_REPLAYS_PER_QUESTION = 1  # 시안 문구 "이번 질문 1회"


@dataclass
class AttitudeScore:
    replay_count: int
    score: int
    note: str


def score_attitude(replay_count: int) -> AttitudeScore:
    if replay_count <= 0:
        return AttitudeScore(replay_count=0, score=MAX_ATTITUDE_SCORE, note="감점 없음")

    capped = min(replay_count, MAX_REPLAYS_PER_QUESTION)
    score = max(0, MAX_ATTITUDE_SCORE - PENALTY_PER_REPLAY * capped)
    note = f"'질문 다시 듣기' 사용 {replay_count}회 -> -{PENALTY_PER_REPLAY * capped}점"
    if replay_count > MAX_REPLAYS_PER_QUESTION:
        note += f" (질문당 허용 {MAX_REPLAYS_PER_QUESTION}회 초과분은 추가 감점 없이 캡 적용)"
    return AttitudeScore(replay_count=replay_count, score=score, note=note)
