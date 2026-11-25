"""파싱 직후 그림 분석 + 표 다시 읽기 (doc.json 제자리 수정). 실패해도 파서 결과는 그대로 올라간다.

순서: 그림 분석(figures.py) → 표 다시 읽기(tables.py) → doc.json 저장 → table_crops/ 삭제
기록: doc.json "enrichment" = {model, figures: {...}, tables: {...}, sec}
"""
from __future__ import annotations

import json
import logging
import shutil
import time
from pathlib import Path

from .figures import PROMPT_VERSION as FIGURE_PROMPT, analyze_figures
from .tables import PROMPT_VERSION as TABLE_PROMPT, refine_tables
from .vision import Deadline, VisionClient, VisionUnavailable, deadline_seconds, flag, int_env

log = logging.getLogger(__name__)


def count_targets(doc: dict, doc_dir: Path, want_fig: bool, want_tbl: bool) -> int:
    n = 0
    if want_fig:
        n += min(len((doc.get("pending") or {}).get("figures_for_ai") or []), int_env("FILE_FIGURE_MAX", 200, 0, 5000))
    idx = doc_dir / "table_crops" / "index.json"
    if want_tbl and idx.exists():
        n += min(len(json.loads(idx.read_text(encoding="utf-8"))), int_env("FILE_TABLE_MAX", 300, 0, 5000))
    return n


def enrich_document(doc_path: Path, *, client=None) -> dict:
    doc_path = Path(doc_path)
    doc_dir = doc_path.parent
    try:
        want_fig, want_tbl = flag("FILE_FIGURE_ANALYSIS"), flag("FILE_TABLE_VISION")
        if not (want_fig or want_tbl):
            return {"skipped": "disabled"}
        try:
            client = client or VisionClient()
        except VisionUnavailable as exc:
            log.warning("Figure/table enrichment skipped: %s", exc)
            return {"skipped": "no_api_key"}
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        started = time.perf_counter()
        deadline = Deadline(deadline_seconds(count_targets(doc, doc_dir, want_fig, want_tbl)))
        summary = {"model": client.model}
        for name, enabled, fn, version in (("figures", want_fig, analyze_figures, FIGURE_PROMPT),
                                           ("tables", want_tbl, refine_tables, TABLE_PROMPT)):
            if not enabled:
                continue
            try:
                summary[name] = dict(fn(doc, doc_dir, client, deadline), prompt_version=version)
            except Exception as exc:          # 한 단계가 실패해도 다른 단계·파서 결과는 유지
                log.warning("Enrichment step %s failed: %s", name, type(exc).__name__)
                summary[name] = {"error": type(exc).__name__}
        summary["sec"] = round(time.perf_counter() - started, 1)
        doc["enrichment"] = summary
        tmp = doc_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
        json.loads(tmp.read_text(encoding="utf-8"))
        tmp.replace(doc_path)
        log.info("Enrichment done: %s", {k: v for k, v in summary.items() if k != "model"})
        return summary
    finally:
        shutil.rmtree(doc_dir / "table_crops", ignore_errors=True)
