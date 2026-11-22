"""Pipeline B-tool(Realtime + function calling RAG) 자동 벤치마크.

Pipeline A/B와 동일한 8개 시나리오로 돌린다. 턴마다 새 세션을 열어서(Pipeline B와 똑같은
방식으로) "RAG를 사전 주입하느냐 vs 모델이 함수 호출로 직접 요청하느냐"라는 변수 하나만
갈아끼워 비교할 수 있게 했다 — 세션 연속성(여러 턴을 한 세션에서 잇는 것)은 이 벤치마크의
관심사가 아니다 (그건 live_demo 같은 실제 대화 흐름에서 의미가 있다).

사용법:
    uv run python -m src.benchmark_realtime_tool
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
from .pipeline_realtime_tool import RealtimeRagToolSession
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

            fake_user_audio = synthesize(client, config, scripted_answer, response_format="pcm")

            with RealtimeRagToolSession(client, config, rag, juror_key) as session:
                result = session.ask_turn(fake_user_audio.audio_bytes, debug=debug)

            console.print(
                f"  첫 오디오: {result.commit_to_first_audio_seconds:.2f}s"
                if result.commit_to_first_audio_seconds is not None
                else "  첫 오디오: [red]응답 없음[/red]"
            )
            console.print(f"  전체 완료: {result.commit_to_done_seconds:.2f}s")
            console.print(f"  모델이 요청한 검색어: {result.search_queries}")
            console.print(f"  응답 텍스트: \"{result.response_text[:60]}\"")
            console.print(f"  [dim]근거 인용: {result.citations}[/dim]\n")

            turn_rows.append(
                {
                    "turn": turn_label,
                    "juror": juror_key,
                    "seed_question": seed_question,
                    "first_audio_seconds": result.commit_to_first_audio_seconds,
                    "done_seconds": result.commit_to_done_seconds,
                    "search_queries": result.search_queries,
                    "response_text": result.response_text,
                    "citations": result.citations,
                    "called_tool": len(result.search_queries) > 0,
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
    called_tool = sum(1 for t in turns if t["called_tool"])
    got_response = sum(1 for t in turns if t["got_response"])

    def pstats(xs: list[float]) -> str:
        if not xs:
            return "-"
        return f"mean {stats.mean(xs):.2f}s / median {stats.median(xs):.2f}s / max {max(xs):.2f}s"

    table = Table(title="Pipeline B-tool (Realtime + function calling RAG) 지연시간 요약")
    table.add_column("지표")
    table.add_column("통계")
    table.add_row("첫 오디오까지 (체감 반응 속도)", pstats(first_audio))
    table.add_row("전체 응답 완료까지", pstats(done))
    console.print(table)
    console.print(f"모델이 search_proposal을 실제로 호출한 비율: {called_tool}/{len(turns)}")
    console.print(f"응답 성공률: {got_response}/{len(turns)}")

    config = load_config()
    results_dir = Path(config.results_dir)
    a_files = sorted(
        f for f in results_dir.glob("benchmark_*.json")
        if "realtime" not in f.name
    )
    b_files = sorted(results_dir.glob("benchmark_realtime_[0-9]*.json"))

    if a_files or b_files:
        console.print("\n[bold]3개 파이프라인 비교[/bold]")
        comp = Table()
        comp.add_column("")
        comp.add_column("A: 캐스케이드")
        comp.add_column("B: Realtime(사전주입)")
        comp.add_column("B-tool: Realtime(함수호출)")
        row = ["평균 지연시간"]
        if a_files:
            a_result = json.loads(a_files[-1].read_text(encoding="utf-8"))
            a_latencies = [t["system_latency_seconds"] for t in a_result["turns"]]
            row.append(f"{stats.mean(a_latencies):.2f}s")
        else:
            row.append("-")
        if b_files:
            b_result = json.loads(b_files[-1].read_text(encoding="utf-8"))
            b_first = [t["first_audio_seconds"] for t in b_result["turns"] if t["first_audio_seconds"] is not None]
            row.append(f"{stats.mean(b_first):.2f}s (첫 오디오)" if b_first else "-")
        else:
            row.append("-")
        row.append(f"{stats.mean(first_audio):.2f}s (첫 오디오)" if first_audio else "-")
        comp.add_row(*row)
        console.print(comp)


def main() -> None:
    parser = argparse.ArgumentParser(description="Pipeline B-tool(Realtime+function calling RAG) 지연시간 벤치마크")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--out", type=str, default=None)
    args = parser.parse_args()

    try:
        result = run_benchmark(args.runs, args.debug)
    except RuntimeError as e:
        console.print(f"[red]{e}[/red]")
        sys.exit(1)

    summarize(result)

    config = load_config()
    out_path = (
        Path(args.out) if args.out else Path(config.results_dir) / f"benchmark_realtime_tool_{int(time.time())}.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    console.print(f"\n결과 저장: {out_path}")


if __name__ == "__main__":
    main()
