"""실제 마이크/스피커로 체험하는 라이브 데모 (Pipeline A: 캐스케이드).

벤치마크는 합성 음성으로 자동 반복하지만, 이건 Jun이 실제 목소리로 체감 지연시간을
직접 느껴보기 위한 스크립트다. Enter로 녹음 시작/종료를 제어한다 (VAD 없이 최대한 단순하게).

UI 시안에서 확인된 것처럼 질문마다 심사위원 페르소나(사업/기술/운영)가 고정되고, 질문을
"다시 듣기"하면 대응 태도가 감점된다 — 이 두 가지를 실제로 체험할 수 있게 넣었다.

사용법:
    uv run python -m src.live_demo
"""
from __future__ import annotations

import io
import sys
import time
from pathlib import Path

import numpy as np
import sounddevice as sd
import soundfile as sf
from openai import OpenAI

from .benchmark import parse_expected_qna
from .config import load_config
from .personas import JURORS
from .pipeline_cascaded import process_answer, speak_question
from .rag_index import build_index, chunks_from_pdf
from .scoring import score_attitude

SAMPLE_RATE = 24000


def play_audio(audio_bytes: bytes) -> None:
    data, sr = sf.read(io.BytesIO(audio_bytes), dtype="float32")
    sd.play(data, sr)
    sd.wait()


def record_or_replay() -> tuple[bytes | None, bool]:
    """반환: (녹음된 오디오 or None, 재생_요청여부). 둘 다 정상 경로."""
    print("  [Enter: 녹음 시작 / r + Enter: 질문 다시 듣기(1회, 대응태도 감점)]")
    choice = input().strip().lower()
    if choice == "r":
        return None, True

    print("  녹음 중... 답변이 끝나면 Enter를 다시 누르세요.")
    frames = []

    def callback(indata, _frame_count, _time_info, _status):
        frames.append(indata.copy())

    stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", callback=callback)
    stream.start()
    input()
    stream.stop()
    stream.close()

    if not frames:
        raise RuntimeError("녹음된 오디오가 없습니다.")
    audio = np.concatenate(frames, axis=0)

    buf = io.BytesIO()
    sf.write(buf, audio, SAMPLE_RATE, format="WAV")
    return buf.getvalue(), False


def pick_juror() -> str:
    print("\n심사위원을 선택하세요:")
    keys = list(JURORS.keys())
    for i, k in enumerate(keys, 1):
        j = JURORS[k]
        print(f"  {i}) {j.name} — {j.focus}")
    while True:
        raw = input("번호 입력> ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(keys):
            return keys[int(raw) - 1]
        print("  올바른 번호를 입력하세요.")


def main() -> None:
    config = load_config()
    client = OpenAI(api_key=config.openai_api_key)

    pdf_path = Path(config.data_dir) / "raw_sources" / "gyeongbuk_smartfactory_2026.pdf"
    print("PDF에서 청크 추출 중...")
    chunks = chunks_from_pdf(str(pdf_path), config.chunk_size_chars, config.chunk_overlap_chars)
    rag = build_index(config, chunks)
    print(f"  청크 {len(chunks)}개, 빌드 {rag.build_seconds:.2f}s")

    juror_key = pick_juror()
    qna_path = Path(config.data_dir) / "expected_qna.md"
    triples = parse_expected_qna(qna_path)
    seed = next((q for jk, q, _ in triples if jk == juror_key), None)
    question = seed or "준비하신 사업계획에 대해 간단히 설명해 주시겠습니까?"

    turn = 0
    while True:
        turn += 1
        print(f"\n=== 턴 {turn} (심사위원: {JURORS[juror_key].name}) ===")
        print(f"질문: {question}")

        q_tts = speak_question(client, config, question)
        print(f"  (질문 TTS 생성 {q_tts.seconds:.2f}s)")
        play_audio(q_tts.audio_bytes)

        replay_count = 0
        user_audio: bytes | None = None
        while user_audio is None:
            try:
                audio, wants_replay = record_or_replay()
            except RuntimeError as e:
                print(f"  {e} 다시 시도하세요.")
                continue
            if wants_replay:
                replay_count += 1
                play_audio(q_tts.audio_bytes)
                continue
            user_audio = audio

        attitude = score_attitude(replay_count)
        if replay_count:
            print(f"  [대응 태도: {attitude.score}/10 — {attitude.note}]")

        t_answer_end = time.perf_counter()
        stt_result, followup = process_answer(client, config, rag, user_audio, juror_key)
        t_system_done = time.perf_counter()

        print(f"  STT ({stt_result.seconds:.2f}s): \"{stt_result.text}\"")
        print(
            f"  RAG 검색 {followup.retrieve_seconds:.2f}s / 생성 {followup.generate_seconds:.2f}s"
        )
        print(f"  [체감 지연시간: 답변 종료 -> 꼬리질문 텍스트 준비 = {t_system_done - t_answer_end:.2f}s]")

        if not followup.question:
            print("  근거 부족으로 꼬리질문을 생략합니다. (NONE)")
            print("  계속하려면 Enter, 종료하려면 q + Enter")
            if input().strip().lower() == "q":
                break
            juror_key = pick_juror()
            seed = next((q for jk, q, _ in triples if jk == juror_key), None)
            question = seed or "준비하신 사업계획에 대해 간단히 설명해 주시겠습니까?"
            continue

        print(f"  [근거 인용: {followup.citation}]")
        question = followup.question
        print("  'q' 입력 후 Enter로 종료, 그냥 Enter로 계속")
        if input().strip().lower() == "q":
            break


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
