"""Shared helpers for the 11/26 verification scripts (docs/sprint-1123/04-test-plan.md §8).

Scripts live outside src/ on purpose: they only read the lab DB / files / HTTP API and write reports to results/
(git-ignored). Run them from poc-realtime-qna:  uv run --no-sync python tools/verify/<name>.py --help
"""
from __future__ import annotations

import json
import math
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / 'results'
if str(ROOT) not in sys.path:          # so `from src.ai_eval import ...` works when run as a plain script
    sys.path.insert(0, str(ROOT))


def load_app_env() -> None:
    """Same as run_local / ab_agents: load poc-realtime-qna/.env (provider, models, lab DB path) if present.
    The scripts never print or store any value from it."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(ROOT / '.env')


def percentile(values: Iterable[float], q: float) -> float | None:
    """Nearest-rank-free linear percentile (q in 0..100); None for no values."""
    data = sorted(v for v in values if v is not None)
    if not data:
        return None
    if len(data) == 1:
        return float(data[0])
    pos = (len(data) - 1) * q / 100
    low, high = math.floor(pos), math.ceil(pos)
    return float(data[low] + (data[high] - data[low]) * (pos - low))


def normalize_text(text: str) -> str:
    """For quote matching: NFKC, drop whitespace and common punctuation/quotes, lowercase."""
    text = unicodedata.normalize('NFKC', text or '').lower()
    return re.sub(r'[\s\u200b"\'“”‘’`·•\-–—_,.:;!?()\[\]{}<>]+', '', text)


def write_report(name: str, payload: dict, markdown: str, out_dir: str | Path | None = None) -> tuple[Path, Path]:
    out = Path(out_dir) if out_dir else RESULTS
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y%m%d_%H%M%S')
    json_path, md_path = out / f'{name}_{stamp}.json', out / f'{name}_{stamp}.md'
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    md_path.write_text(markdown, encoding='utf-8')
    return json_path, md_path


def md_table(headers: list[str], rows: list[list[Any]]) -> str:
    def cell(value: Any) -> str:
        if value is None:
            return '–'
        if isinstance(value, float):
            return f'{value:.3g}' if abs(value) < 1000 else f'{value:.0f}'
        return str(value).replace('|', '\\|').replace('\n', '<br>')
    lines = ['| ' + ' | '.join(headers) + ' |', '|' + '---|' * len(headers)]
    lines += ['| ' + ' | '.join(cell(v) for v in row) + ' |' for row in rows]
    return '\n'.join(lines)


def verdict(ok: bool | None) -> str:
    return '–' if ok is None else ('통과' if ok else '실패')
