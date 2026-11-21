"""Pipeline B(멀티모달 실시간) 자동 벤치마크 — Pipeline A(benchmark.py)와 동일한
8개 시나리오로 돌려서 바로 비교할 수 있게 한다.

Pipeline A의 "시스템 처리 지연시간"과 정확히 같은 정의는 아니다. 대신 두 가지를 잰다:
  - first_audio_seconds: 사용자 발화를 커밋한 시점 -> 응답 음성 첫 조각 도착
    (스트리밍 재생이 시작되는 시점 — 사용자가 "반응이 왔다"고 체감하는 시점에 가깝다)
  - done_seconds: 커밋 시점 -> 응답 음성 전체 완료
    (Pipeline A의 "다음 질문 TTS까지 완료" 와 비교하기 가장 가까운 지표)

사용법:
    uv run python -m src.benchmark_realtime
"""
from __future__ import annotations

import argparse
import json
import statistics as stats
import sys
import time
from pathlib import Path

from openai import OpenAI
from rich.console import Console
from rich.table import Table

from .benchmark import parse_expected_qna
from .config import load_config
from .pipeline_realtime import run_realtime_turn
from .rag_index import build_index, chunks_from_pdf
from .tts import synthesize

console = Console()


def run_benchmark(runs: int, debug: bool) -> dict:
    config = load_config()
    client = OpenAI(api_key=config.openai_api_key)

    pdf_path = Path(config.data_dir) / "raw_sources" / "gyeongbuk_smartfactory_2026.pdf"
    qna_path = Path(config.data_dir) / "expected_qna.md"

    console.print(f"[bold]PDF 청크 추출 중...[/bold] ({pdf_path.name})")
    chunks = chunks_from_pdf(str(pdf_path), config.chunk_size_chars, config.chunk_overlap_chars)
    rag = build_index(config, chunks)
    console.print(f"  청크 {len(chunks)}개, 인덱스 빌드 {rag.build_seconds:.2f}s\n")

    qna_triples = parse_expected_qna(qna_path)
    console.print(f"  시나리오 {len(qna_triples)}개 x {runs}회 = 총 {len(qna_triples) * runs}턴\n")

    turn_rows: list[dict] = []
    for run_idx in range(runs):
        for i, (juror_key, seed_question, scripted_answer) in enumerate(qna_triples):
            turn_label = f"run{run_idx+1}-Q{i+1}"
            console.print(f"[dim]--- {turn_label} ({juror_key}) ---[/dim]")

            # Pipeline A와 동일하게, 스크립트 답변을 PCM 음성으로 합성해 "가짜 사용자 음성" 생성
            fake_user_audio = synthesize(client, config, scripted_answer, response_format="pcm")

            result = run_realtime_turn(
                client=client,
                config=config,
                rag=rag,
                retrieval_query=scripted_answer,  # RAG 검색 쿼리는 답변 텍스트 기준 (A와 동일)
                user_audio_pcm16_24k=fake_user_audio.audio_bytes,
                juror_key=juror_key,
                debug=debug,
            )

            console.print(
                f"  첫 오디오: {result.commit_to_first_audio_seconds:.2f}s"
                if result.commit_to_first_audio_seconds is not None
                else "  첫 오디오: [red]응답 없음[/red]"
            )
            console.print(f"  전체 완료: {result.commit_to_done_seconds:.2f}s")
            console.print(f"  응답 텍스트: \"{result.response_text[:60]}\"")
            console.print(f"  [dim]근거 인용: {result.citation}[/dim]\n")

            turn_rows.append(
                {
                    "turn": turn_label,
                    "juror": juror_key,
                    "seed_question": seed_question,
                    "first_audio_seconds": result.commit_to_first_audio_seconds,
                    "done_seconds": result.commit_to_done_seconds,
                    "response_text": result.response_text,
                    "citation": result.citation,
                    "got_response": bool(result.response_text),
                }
            )

    return {
        "rag_build_seconds": rag.build_seconds,
        "rag_chunk_count": len(rag.chunks),
        "config": {"realtime_model": config.realtime_model},
        "turns": turn_rows,
    }


def summarize(result: dict) -> None:
    turns = result["turns"]
    first_audio = [t["first_audio_seconds"] for t in turns if t["first_audio_seconds"] is not None]
    done = [t["done_seconds"] for t in turns]
    got_response = sum(1 for t in turns if t["got_response"])

    def pstats(xs: list[float]) -> str:
        if not xs:
            return "-"
        return f"mean {stats.mean(xs):.2f}s / median {stats.median(xs):.2f}s / max {max(xs):.2f}s"

    table = Table(title="Pipeline B (Realtime) 지연시간 요약")
    table.add_column("지표")
    table.add_column("통계")
    table.add_row("첫 오디오까지 (체감 반응 속도)", pstats(first_audio))
    table.add_row("전체 응답 완료까지", pstats(done))
    console.print(table)
    console.print(f"응답 성공률: {got_response}/{len(turns)}")

    # 가장 최근 Pipeline A 결과가 있으면 같이 비교
    config = load_config()
    a_files = sorted(Path(config.results_dir).glob("benchmark_*.json"))
    a_files = [f for f in a_files if "realtime" not in f.name]
    if a_files:
        a_result = json.loads(a_files[-1].read_text(encoding="utf-8"))
        a_latencies = [t["system_latency_seconds"] for t in a_result["turns"]]
        console.print("\n[bold]Pipeline A vs B 비교[/bold]")
        comp = Table()
        comp.add_column("")
        comp.add_column("Pipeline A (캐스케이드)")
        comp.add_column("Pipeline B (Realtime, 첫 오디오)")
        comp.add_column("Pipeline B (Realtime, 전체 완료)")
        comp.add_row(
            "평균 지연시간",
            f"{stats.mean(a_latencies):.2f}s",
            f"{stats.mean(first_audio):.2f}s" if first_audio else "-",
            f"{stats.mean(done):.2f}s",
        )
        console.print(comp)
        console.print(
            f"[dim]Pipeline A 결과 파일: {a_files[-1].name}[/dim]"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Pipeline B(멀티모달 실시간) 지연시간 벤치마크")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--debug", action="store_true", help="수신 이벤트 전체를 출력")
    parser.add_argument("--out", type=str, default=None)
    args = parser.parse_args()

    try:
        result = run_benchmark(args.runs, args.debug)
    except RuntimeError as e:
        console.print(f"[red]{e}[/red]")
        sys.exit(1)

    summarize(result)

    config = load_config()
    out_path = Path(args.out) if args.out else Path(config.results_dir) / f"benchmark_realtime_{int(time.time())}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    console.print(f"\n결과 저장: {out_path}")


if __name__ == "__main__":
    main()
