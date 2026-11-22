"""Process-isolated Laya multilingual end-of-turn runner (text on stdin)."""
from __future__ import annotations

import json
import sys

from laya import load


def main() -> None:
    model_path, language = sys.argv[1:3]
    text = sys.stdin.buffer.read().decode("utf-8")
    agent = load(model_path, device="cpu")
    questions = {"turn": {"type": "choice",
        "instructions": "Classify whether the presenter has finished the answer, will continue speaking, or asks for clarification.",
        "criteria": {
            "complete": "The presenter has finished the answer.",
            "continuing": "The presenter is thinking or has an unfinished phrase and will continue.",
            "clarification": "The presenter asks to repeat or explain the question.",
        }}}
    result = agent.predict({"answer": text}, questions, lang=language)
    answer = result["answers"]["turn"]
    print(json.dumps(answer, ensure_ascii=False))


if __name__ == "__main__":
    main()
