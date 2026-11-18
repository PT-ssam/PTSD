"""자동 벤치마크: 사람 없이 TTS→STT→RAG 루프를 반복 측정한다.

data/expected_qna.md 의 각 (심사위원, 질문, 스크립트 답변) 쌍을 독립된 1턴으로 취급한다:
  1) 질문을 TTS로 음성화
  2) 스크립트 답변을 TTS로 음성화해서 "가짜 사용자 음성"을 만든다 (측정 대상 아님)
  3) 그 음성을 STT로 다시 텍스트화 (왕복 오차도 같이 드러남)
  4) STT 결과를 해당 심사위원 페르소나로 RAG에 넣어 근거 기반 꼬리질문 생성
     (근거 chunk의 섹션·페이지에서 "제안서 §... p.N" 인용을 코드가 직접 계산)
  5) 생성된 꼬리질문을 TTS로 음성화 (다음 턴을 시작할 준비가 끝난 시점)

"시스템 처리 지연시간"(system_latency_seconds) = STT + RAG검색 + RAG생성 + 다음질문TTS.
이게 "사용자가 말을 멈춘 뒤 다음 질문이 나오기까지" 사용자가 실제로 기다리는 시간이다.

"질문 다시 듣기" 감점 로직(src/scoring.py)도 같이 검증하기 위해, 3턴마다 1번씩 "사용자가
재생 버튼을 눌렀다"고 시뮬레이션해서 대응 태도 점수가 끝까지 집계되는지 확인한다
(실제 사용자 행동이 아니라 코드 경로 스모크 테스트임을 각 턴 출력에 명시한다).

사용법:
    uv run python -m src.benchmark
    uv run python -m src.benchmark --runs 2   # 전체 세트를 2회 반복해서 분산 확인
"""
from __future__ import annotations

import argparse
import json
import re
import statistics as stats
import sys
import time
from pathlib import Path

from openai import OpenAI
from rich.console import Console
from rich.table import Table

from .config import load_config
from .pipeline_cascaded import process_answer, speak_question
from .rag_index import build_index, chunks_from_pdf
from .scoring import score_attitude

console = Console()

REALTIME_TARGET_SECONDS = 2.0  # 이 이하면 "실시간처럼 느껴진다"고 판단하는 기준선(참고용, 조정 가능)
ACCEPTABLE_TARGET_SECONDS = 4.0  # 이 이하면 "약간의 텀은 있지만 대화 흐름이 끊기진 않는다"
SIMULATED_REPLAY_EVERY_N = 3  # N턴마다 1번씩 "질문 다시 듣기" 사용을 시뮬레이션

_JUROR_LABEL_TO_KEY = {"사업": "business", "기술": "technical", "운영": "operations"}


def parse_expected_qna(path: Path) -> list[tuple[str, str, str]]:
    """반환: (juror_key, question, scripted_answer) 리스트."""
    text = path.read_text(encoding="utf-8")
    blocks = re.split(r"\n## ", text)
    triples: list[tuple[str, str, str]] = []
    for block in blocks[1:]:
        lines = block.strip().splitlines()
        header = lines[0]
        m = re.match(r"^Q\d+\.\s*\[(\S+)\]\s*(.+)$", header)
        if not m:
            continue
        juror_label, question = m.group(1), m.group(2).strip()
        juror_key = _JUROR_LABEL_TO_KEY.get(juror_label)
        if juror_key is None:
            continue
        answer = "\n".join(lines[1:]).strip()
        answer = re.sub(r"\n{2,}", " ", answer).strip()
        if question and answer:
            triples.append((juror_key, question, answer))
    return triples


def run_benchmark(runs: int) -> dict:
    config = load_config()
    client = OpenAI(api_key=config.openai_api_key)

    pdf_path = Path(config.data_dir) / "raw_sources" / "gyeongbuk_smartfactory_2026.pdf"
    qna_path = Path(config.data_dir) / "expected_qna.md"

    console.print(f"[bold]PDF에서 페이지 정보 보존하며 청크 추출 중...[/bold] ({pdf_path.name})")
    t_extract0 = time.perf_counter()
    chunks = chunks_from_pdf(str(pdf_path), config.chunk_size_chars, config.chunk_overlap_chars)
    extract_seconds = time.perf_counter() - t_extract0
    console.print(f"  청크 {len(chunks)}개 추출 ({extract_seconds:.2f}s), 예: [dim]{chunks[0].citation}[/dim]")

    rag = build_index(config, chunks)
    console.print(
        f"  임베딩 모델 [cyan]{rag.embed_model}[/cyan], 인덱스 빌드 {rag.build_seconds:.2f}s\n"
    )

    qna_triples = parse_expected_qna(qna_path)
    console.print(f"  시나리오 {len(qna_triples)}개 x {runs}회 = 총 {len(qna_triples) * runs}턴\n")

    turn_rows: list[dict] = []
    turn_counter = 0
    for run_idx in range(runs):
        for i, (juror_key, seed_question, scripted_answer) in enumerate(qna_triples):
            turn_counter += 1
            turn_label = f"run{run_idx+1}-Q{i+1}"
            console.print(f"[dim]--- {turn_label} ---[/dim]")

            # 1) 질문 TTS
            q_tts = speak_question(client, config, seed_question)
            console.print(f"  질문 TTS: {q_tts.seconds:.2f}s")

            # 1-1) "질문 다시 듣기" 사용 시뮬레이션 (코드 경로 검증용, 실제 사용자 행동 아님)
            simulate_replay = turn_counter % SIMULATED_REPLAY_EVERY_N == 0
            replay_count = 1 if simulate_replay else 0
            if simulate_replay:
                _ = speak_question(client, config, seed_question)  # 재생 = 동일 질문 TTS 1회 더
            attitude = score_attitude(replay_count)
            console.print(f"  [질문 다시 듣기 시뮬레이션: {'사용' if simulate_replay else '미사용'}] 대응태도 {attitude.score}/10 ({attitude.note})")

            # 2) 스크립트 답변을 TTS로 "가짜 사용자 음성"으로 변환 (측정 제외, 입력 생성용)
            fake_user_audio = speak_question(client, config, scripted_answer)

            # 3~4) STT + 심사위원 페르소나 RAG 꼬리질문 생성 (여기부터가 실제 "시스템 처리 지연")
            stt_result, followup = process_answer(
                client, config, rag, fake_user_audio.audio_bytes, juror_key
            )
            console.print(f"  STT: {stt_result.seconds:.2f}s -> \"{stt_result.text[:40]}...\"")
            console.print(
                f"  RAG 검색: {followup.retrieve_seconds:.2f}s / 생성: {followup.generate_seconds:.2f}s "
                f"(심사위원: [magenta]{followup.juror.name}[/magenta])"
            )

            # 5) 다음 질문(꼬리질문) TTS — 근거 부족으로 NONE이면 스킵
            next_tts_seconds = 0.0
            if followup.question:
                next_tts = speak_question(client, config, followup.question)
                next_tts_seconds = next_tts.seconds
                console.print(f"  꼬리질문: \"{followup.question[:50]}...\" (TTS {next_tts.seconds:.2f}s)")
                console.print(f"  [dim]근거 인용: {followup.citation}[/dim]")
            else:
                console.print("  [yellow]꼬리질문 생략 (근거 부족 -> NONE)[/yellow]")

            system_latency = (
                stt_result.seconds + followup.retrieve_seconds + followup.generate_seconds + next_tts_seconds
            )
            console.print(f"  [bold]시스템 처리 지연시간: {system_latency:.2f}s[/bold]\n")

            turn_rows.append(
                {
                    "turn": turn_label,
                    "juror": followup.juror.name,
                    "seed_question": seed_question,
                    "scripted_answer_chars": len(scripted_answer),
                    "stt_text": stt_result.text,
                    "stt_seconds": stt_result.seconds,
                    "rag_retrieve_seconds": followup.retrieve_seconds,
                    "rag_generate_seconds": followup.generate_seconds,
                    "followup_question": followup.question,
                    "followup_citation": followup.citation,
                    "followup_tts_seconds": next_tts_seconds,
                    "question_tts_seconds": q_tts.seconds,
                    "system_latency_seconds": system_latency,
                    "grounded": followup.question is not None,
                    "replay_simulated": simulate_replay,
                    "attitude_score": attitude.score,
                }
            )

    return {
        "rag_extract_seconds": extract_seconds,
        "rag_build_seconds": rag.build_seconds,
        "rag_chunk_count": len(rag.chunks),
        "config": {
            "stt_model": config.stt_model,
            "tts_model": config.tts_model,
            "rag_embed_model": config.rag_embed_model,
            "rag_llm_model": config.rag_llm_model,
        },
        "turns": turn_rows,
    }


def summarize(result: dict) -> None:
    turns = result["turns"]
    latencies = [t["system_latency_seconds"] for t in turns]
    stt_times = [t["stt_seconds"] for t in turns]
    retrieve_times = [t["rag_retrieve_seconds"] for t in turns]
    generate_times = [t["rag_generate_seconds"] for t in turns]
    grounded_count = sum(1 for t in turns if t["grounded"])
    cited_count = sum(1 for t in turns if t["followup_citation"])
    replayed_count = sum(1 for t in turns if t["replay_simulated"])

    def pstats(xs: list[float]) -> str:
        if not xs:
            return "-"
        xs_sorted = sorted(xs)
        p95_idx = max(0, int(len(xs_sorted) * 0.95) - 1)
        return (
            f"mean {stats.mean(xs):.2f}s / median {stats.median(xs):.2f}s / "
            f"p95 {xs_sorted[p95_idx]:.2f}s / max {max(xs):.2f}s"
        )

    table = Table(title="단계별 지연시간 요약")
    table.add_column("단계")
    table.add_column("통계")
    table.add_row("STT (답변 전사)", pstats(stt_times))
    table.add_row("RAG 검색", pstats(retrieve_times))
    table.add_row("RAG 생성(꼬리질문)", pstats(generate_times))
    table.add_row("[bold]시스템 처리 지연시간 (체감 지표)[/bold]", f"[bold]{pstats(latencies)}[/bold]")
    console.print(table)

    by_juror: dict[str, list[float]] = {}
    for t in turns:
        by_juror.setdefault(t["juror"], []).append(t["system_latency_seconds"])
    jtable = Table(title="심사위원별 지연시간 (페르소나 프롬프트가 생성 시간에 영향 주는지 확인용)")
    jtable.add_column("심사위원")
    jtable.add_column("턴 수")
    jtable.add_column("지연시간")
    for juror, xs in by_juror.items():
        jtable.add_row(juror, str(len(xs)), pstats(xs))
    console.print(jtable)

    mean_latency = stats.mean(latencies) if latencies else 0.0
    if mean_latency <= REALTIME_TARGET_SECONDS:
        verdict = f"[green]실시간처럼 느껴질 가능성 높음[/green] (평균 {mean_latency:.2f}s ≤ {REALTIME_TARGET_SECONDS}s 기준선)"
    elif mean_latency <= ACCEPTABLE_TARGET_SECONDS:
        verdict = (
            f"[yellow]약간의 텀은 있지만 대화 흐름은 유지됨[/yellow] "
            f"(평균 {mean_latency:.2f}s, {REALTIME_TARGET_SECONDS}~{ACCEPTABLE_TARGET_SECONDS}s 구간)"
        )
    else:
        verdict = f"[red]체감상 느림, 최적화 필요[/red] (평균 {mean_latency:.2f}s > {ACCEPTABLE_TARGET_SECONDS}s)"
    console.print(f"\n판정: {verdict}")
    console.print(
        f"RAG 근거 기반 꼬리질문 생성률: {grounded_count}/{len(turns)} "
        f"({grounded_count / len(turns) * 100:.0f}%) — 나머지는 '근거 부족으로 생략(NONE)'"
    )
    console.print(
        f"페이지 인용 성공률: {cited_count}/{grounded_count or 1} "
        "(꼬리질문이 생성된 턴 중 '제안서 §섹션 p.N' 인용을 달 수 있었던 비율)"
    )
    console.print(
        f"'질문 다시 듣기' 감점 로직 스모크 테스트: {replayed_count}/{len(turns)}턴에서 시뮬레이션, "
        "모두 대응태도 점수 집계 확인"
    )
    console.print(
        "\n[dim]주의: 지연시간 기준선(2s/4s)과 대응태도 감점 배점(PENALTY_PER_REPLAY)은 "
        "POC 설계 시 임의로 잡은 참고값입니다. 실제 서비스 목표치는 팀에서 따로 정해야 합니다.[/dim]"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="실시간 QnA 루프 지연시간 벤치마크 (Pipeline A: 캐스케이드)")
    parser.add_argument("--runs", type=int, default=1, help="전체 시나리오 반복 횟수 (기본 1)")
    parser.add_argument("--out", type=str, default=None, help="결과 JSON 저장 경로 (기본: results/ 아래 자동 생성)")
    args = parser.parse_args()

    try:
        result = run_benchmark(args.runs)
    except RuntimeError as e:
        console.print(f"[red]{e}[/red]")
        sys.exit(1)

    summarize(result)

    config = load_config()
    out_path = Path(args.out) if args.out else Path(config.results_dir) / f"benchmark_{int(time.time())}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    console.print(f"\n결과 저장: {out_path}")


if __name__ == "__main__":
    main()
