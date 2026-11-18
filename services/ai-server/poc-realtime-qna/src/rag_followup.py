"""검색된 근거 chunk를 바탕으로, 지정된 심사위원 페르소나 입장에서 꼬리질문을 생성한다.

SCRUM-16 규칙("근거 있을 때만 1회")을 그대로 반영: LLM에게 "proposal.md 근거 안에서만
질문하고, 근거가 부족하면 꼬리질문 대신 NONE을 반환하라"고 강제한다.

인용(citation)은 LLM에게 만들라고 시키지 않는다 — 실제로 검색된 top chunk의 section/page
에서 코드가 직접 뽑는다. 모델이 페이지 번호를 지어내는 걸 원천 차단하기 위함
(UI 시안 06 보고서 화면의 "제안서 §4.2 p.29" 인용 형식을 신뢰할 수 있게 재현하는 핵심 포인트).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from openai import OpenAI

from .config import Config
from .personas import Juror, get_juror
from .rag_index import Chunk, RagIndex, retrieve

SYSTEM_PROMPT_TEMPLATE = """\
당신은 정부 지원사업 발표 평가위원 중 "{juror_name}"이다. 당신이 평가에서 특히 주목하는
관점은 다음과 같다: {juror_focus}

아래 "근거 문서"는 실제 공고문에서 검색된 일부 발췌다. 발표자(지원기업 담당자)가 방금
답변을 했다.

규칙:
1. 반드시 "근거 문서"에 있는 사실에 기반해서만 꼬리질문을 만들어라. 근거 문서에 없는
   내용은 추측하거나 지어내지 마라.
2. 당신("{juror_name}")의 관점에서, 근거 문서로 답변을 더 깊게 파고들 만한 구체적인
   지점(숫자, 조건, 기준)이 있으면 꼬리질문 1개를 한국어 1~2문장으로 만들어라.
3. 근거 문서로 답변과 관련된 구체적인 추궁 포인트가 없다면, 억지로 질문을 만들지 말고
   정확히 "NONE"이라고만 답하라.
4. 질문은 심사위원이 실제로 구두로 물어볼 법한 자연스러운 문장으로 작성하라.
"""


@dataclass
class FollowupResult:
    question: str | None  # None이면 "근거 부족으로 꼬리질문 생략"
    juror: Juror
    used_chunks: list[Chunk]
    citation: str | None  # 예: "제안서 4. 평가 및 선정 절차 p.9" — 코드가 직접 계산
    retrieve_seconds: float
    generate_seconds: float
    raw_model_output: str


def generate_followup(
    client: OpenAI,
    config: Config,
    rag: RagIndex,
    last_answer_text: str,
    juror_key: str,
) -> FollowupResult:
    juror = get_juror(juror_key)
    hits, retrieve_s = retrieve(client, rag, last_answer_text, config.top_k)
    evidence = "\n\n---\n\n".join(f"[{c.section} p.{c.page}]\n{c.text}" for c in hits)

    t0 = time.perf_counter()
    resp = client.chat.completions.create(
        model=config.rag_llm_model,
        messages=[
            {
                "role": "system",
                "content": SYSTEM_PROMPT_TEMPLATE.format(juror_name=juror.name, juror_focus=juror.focus),
            },
            {
                "role": "user",
                "content": f"근거 문서:\n{evidence}\n\n발표자 답변:\n{last_answer_text}\n\n꼬리질문:",
            },
        ],
        temperature=0.4,
        max_tokens=150,
    )
    generate_s = time.perf_counter() - t0

    raw = (resp.choices[0].message.content or "").strip()
    question = None if raw.strip().upper().startswith("NONE") else raw
    citation = hits[0].citation if (question and hits) else None

    return FollowupResult(
        question=question,
        juror=juror,
        used_chunks=hits,
        citation=citation,
        retrieve_seconds=retrieve_s,
        generate_seconds=generate_s,
        raw_model_output=raw,
    )
