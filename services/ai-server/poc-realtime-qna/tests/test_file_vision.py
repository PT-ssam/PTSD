"""그림 분석·표 다시 읽기(file_jobs/figures.py, tables.py, enrich.py)와 그림 수치 임베딩 테스트. 실제 모델은 부르지 않는다."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.file_jobs import enrich, tables
from src.file_jobs.embedding import figure_values, table_pieces
from src.file_jobs.vision import Deadline, deadline_seconds


def png_bytes():
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(b, "PNG")
    return b.getvalue()


class FakeClient:
    model = "fake-vision"

    def __init__(self, results):
        self.results = list(results)
        self.calls = 0

    def call(self, **kw):
        self.calls += 1
        r = self.results.pop(0)
        if isinstance(r, Exception):
            return None, {"error": type(r).__name__, "status": getattr(r, "status", None)}
        return r, {"cost_usd": 0.001}


FIGURE = {"category": "equipment", "title": "배치도", "description": "좌석 배치를 보여준다.", "keywords": ["좌석"],
          "requirement_ids": ["SFR-001", "drawing 12"], "confidence": "high",
          "data": {"components": None, "connections": None, "steps": None, "schedule": None, "org": None,
                   "chart": None, "table": None, "screens": None,
                   "key_values": [{"key": "Cab Car 최소 고정 좌석", "value": "37"}], "visible_text": None}}
TABLE_OK = {"title": None, "fields": [], "header_levels": 1, "columns": ["Physical Property", "Requirement"],
            "rows": [["Weight", "12.5 oz/sq. yard"], ["Crocking", "4.0 Dry"]], "notes": [], "uncertain": []}
TABLE_FAKE = dict(TABLE_OK, rows=[["Weight", "99.9 oz/sq. yard"], ["Crocking", "4.0 Dry"]])


def make_doc(root: Path):
    d = root / "source.pdf"
    (d / "assets").mkdir(parents=True)
    (d / "assets" / "f1.png").write_bytes(png_bytes())
    (d / "table_crops").mkdir()
    (d / "table_crops" / "t1.png").write_bytes(png_bytes())
    (d / "table_crops" / "t2.png").write_bytes(png_bytes())
    pdf_text = "Physical Property\nRequirement\nWeight\n12.5 oz/sq. yard\nCrocking\n4.0 Dry"
    (d / "table_crops" / "index.json").write_text(json.dumps({
        "t1": {"image": "table_crops/t1.png", "pdf_text": pdf_text},
        "t2": {"image": "table_crops/t2.png", "pdf_text": pdf_text}}), encoding="utf-8")
    doc = {"schema": "ptssam.parse/v1", "source": {"sha256": "x"}, "pending": {"figures_for_ai": ["f1"]},
           "elements": [
               {"id": "f1", "type": "figure", "text": "", "loc": {"page": 1}, "section_path": ["1. 개요"],
                "figure": {"asset": "assets/f1.png"}},
               {"id": "t1", "type": "table", "text": "| Weight | 125oz/sq yard . . |", "loc": {"page": 2},
                "table": {"markdown": "| Weight | 125oz/sq yard . . |"}},
               {"id": "t2", "type": "table", "text": "| Weight | 125oz/sq yard . . |", "loc": {"page": 3},
                "table": {"markdown": "| Weight | 125oz/sq yard . . |"}}]}
    (d / "doc.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return d / "doc.json"


class EnrichTests(unittest.TestCase):
    def test_figures_and_tables_are_applied_with_guardrails(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = make_doc(Path(tmp))
            client = FakeClient([FIGURE, TABLE_OK, TABLE_FAKE])
            with patch.dict("os.environ", {"FILE_VISION_CONCURRENCY": "1"}):
                summary = enrich.enrich_document(path, client=client)
            doc = json.loads(path.read_text(encoding="utf-8"))
            E = {e["id"]: e for e in doc["elements"]}
            a = E["f1"]["figure"]["analysis"]
            self.assertEqual(a["category"], "equipment")
            self.assertEqual(a["requirement_ids"], ["SFR-001"])          # 요구사항 ID 형식만 남김
            self.assertFalse(a["rag_exclude"])
            self.assertEqual(doc["pending"]["figures_for_ai"], [])
            self.assertIn("12.5 oz/sq. yard", E["t1"]["text"])            # 비전 채택
            self.assertEqual(E["t1"]["table"]["parser_markdown"], "| Weight | 125oz/sq yard . . |")
            self.assertEqual(E["t2"]["table"]["vision"]["decision"], "keep_parser")   # PDF에 없는 99.9
            self.assertIn("125oz", E["t2"]["text"])
            self.assertEqual(summary["tables"]["use_vision"], 1)
            self.assertFalse((path.parent / "table_crops").exists())    # 임시 이미지는 지움
            self.assertIn("enrichment", doc)

    def test_missing_api_key_keeps_parser_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = make_doc(Path(tmp))
            before = path.read_text(encoding="utf-8")
            with patch.dict("os.environ", {"OPENAI_API_KEY": ""}):
                summary = enrich.enrich_document(path)
            self.assertEqual(summary, {"skipped": "no_api_key"})
            self.assertEqual(path.read_text(encoding="utf-8"), before)

    def test_auth_error_stops_remaining_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = make_doc(Path(tmp))
            err = RuntimeError("401")
            err.status = 401
            client = FakeClient([err, err, err])
            with patch.dict("os.environ", {"FILE_VISION_CONCURRENCY": "1", "FILE_FIGURE_ANALYSIS": "off"}):
                summary = enrich.enrich_document(path, client=client)
            self.assertEqual(client.calls, 1)
            self.assertEqual(summary["tables"]["failed"], 1)
            doc = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("125oz", doc["elements"][1]["text"])

    def test_dropped_numbers_keep_parser(self):
        v = dict(TABLE_OK, rows=[["Weight", "12.5 oz/sq. yard"]])
        parser_text = "| Weight | 12.5 | Crocking | 4.0 | Light | 40 hrs |"
        decision, reason = tables.decide(parser_text, v, "Weight 12.5 Crocking 4.0 Light 40 hrs")
        self.assertEqual(decision, "keep_parser")
        self.assertTrue(reason.startswith("dropped_numbers"))

    def test_deadline_skips_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = make_doc(Path(tmp))
            doc = json.loads(path.read_text(encoding="utf-8"))
            client = FakeClient([])
            d = Deadline(0)
            stats = tables.refine_tables(doc, path.parent, client, d)
            self.assertEqual(client.calls, 0)
            self.assertEqual(stats["skipped_deadline"], 2)


class FigureValueEmbeddingTests(unittest.TestCase):
    def test_key_values_and_table_rows_are_marked(self):
        text = figure_values({"data": {"key_values": [{"key": "좌석", "value": "37"}],
                                       "table": {"header": ["항목", "값"], "rows": [["길이", "130'-8\""]]}}})
        self.assertTrue(text.startswith("[그림에서 읽은 값]"))
        self.assertIn("좌석: 37", text)
        self.assertIn("길이 | 130'-8\"", text)
        self.assertEqual(figure_values({"data": {}}), "")


class TableChunkTests(unittest.TestCase):
    def test_long_table_repeats_header_on_each_piece(self):
        text = "표 제목\n| 항목 | 값 |\n|---|---|\n" + "\n".join(f"| 행{i} | {'가' * 90} |" for i in range(60))
        pieces = table_pieces(text)
        self.assertGreater(len(pieces), 1)
        for piece in pieces:
            self.assertLessEqual(len(piece), 2000)
            self.assertIn("| 항목 | 값 |\n|---|---|", piece)
        joined = "\n".join(pieces)
        for i in range(60):
            self.assertIn(f"| 행{i} |", joined)                     # 행이 빠지거나 잘리지 않음

    def test_short_or_non_table_text_keeps_char_split(self):
        self.assertIsNone(table_pieces("| a | b |\n|---|---|\n| 1 | 2 |"))
        self.assertIsNone(table_pieces("글" * 3000))


class NumberTokenTests(unittest.TestCase):
    def test_date_with_comma_is_not_a_thousands_number(self):
        self.assertEqual(tables.nums("Dec. 08,1999"), tables.nums("Dec. 08, 1999"))
        self.assertEqual(tables.nums("4,200,000 원, 12.5"), ["4200000", "12.5"])


class DeadlineTests(unittest.TestCase):
    def test_auto_deadline_grows_with_targets(self):
        with patch.dict("os.environ", {"FILE_VISION_DEADLINE_SECONDS": "", "FILE_VISION_CONCURRENCY": "8"}):
            self.assertEqual(deadline_seconds(0), 120)
            self.assertEqual(deadline_seconds(80), 270)
            self.assertEqual(deadline_seconds(10_000), 3600)
        with patch.dict("os.environ", {"FILE_VISION_DEADLINE_SECONDS": "600"}):
            self.assertEqual(deadline_seconds(10_000), 600)


if __name__ == "__main__":
    unittest.main()
