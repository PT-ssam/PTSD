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


# ---------------------------------------------------------------- 스캔 쪽 글자 옮기기(scan_ocr.py) · 그림 임베딩 · 태그 PDF
OCR_OK = {"text": "# TEAM\n- 구도은 생산 기술팀(배양)\n- 배양공정설계 및 운영 경력 16년", "unreadable_count": 0, "has_table": False}


class Status401(Exception):
    status = 401


def make_scan_doc(root: Path, pages=2):
    from PIL import Image
    d = root / "slides.pdf"
    (d / "assets").mkdir(parents=True)
    elements = []
    for i in range(1, pages + 1):
        b = io.BytesIO()
        Image.new("RGB", (64, 36), (i * 40, 10, 10)).save(b, "PNG")      # 쪽마다 다른 그림(캐시에 안 걸리게)
        (d / "assets" / f"s{i}.png").write_bytes(b.getvalue())
        elements.append({"id": f"s{i}", "type": "figure", "text": "", "loc": {"page": i}, "section_path": [],
                         "figure": {"kind": "scan", "asset": f"assets/s{i}.png"}})
    doc = {"schema": "ptssam.parse/v1", "source": {"sha256": "x", "format": "pdf"},
           "pending": {"figures_for_ai": [e["id"] for e in elements]}, "elements": elements}
    (d / "doc.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return d / "doc.json"


ONLY_SCAN = {"FILE_VISION_CONCURRENCY": "1", "FILE_FIGURE_ANALYSIS": "off", "FILE_TABLE_VISION": "off"}


class ScanOcrTests(unittest.TestCase):
    def test_scan_pages_get_text_and_ocr_mark(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = make_scan_doc(Path(tmp))
            client = FakeClient([OCR_OK, dict(OCR_OK, text="")])        # 둘째 쪽: 글자 없는 슬라이드
            with patch.dict("os.environ", ONLY_SCAN):
                summary = enrich.enrich_document(path, client=client)
            doc = json.loads(path.read_text(encoding="utf-8"))
            s1, s2 = doc["elements"]
            self.assertTrue(s1["text"].startswith("# TEAM"))
            self.assertEqual(s1["figure"]["ocr"]["method"], "vision")
            self.assertEqual(s2["text"], "")
            self.assertNotIn("ocr", s2["figure"])
            self.assertEqual(summary["scans"]["ocr"], 1)
            self.assertEqual(summary["scans"]["empty"], 1)
            self.assertEqual(summary["scans"]["prompt_version"], "ocr-v3")

    def test_scan_ocr_can_be_turned_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = make_scan_doc(Path(tmp))
            client = FakeClient([])
            with patch.dict("os.environ", dict(ONLY_SCAN, FILE_SCAN_OCR="off")):
                summary = enrich.enrich_document(path, client=client)
            self.assertEqual(summary, {"skipped": "disabled"})
            self.assertEqual(client.calls, 0)

    def test_scan_ocr_stops_on_auth_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = make_scan_doc(Path(tmp), pages=3)
            client = FakeClient([Status401(), OCR_OK, OCR_OK])
            with patch.dict("os.environ", ONLY_SCAN):
                summary = enrich.enrich_document(path, client=client)
            self.assertEqual(client.calls, 1)
            self.assertEqual(summary["scans"]["failed"], 1)
            self.assertEqual(summary["scans"]["skipped_deadline"], 2)

    def test_scan_text_reaches_embedding(self):
        from src.file_jobs.embedding import element_parts
        scan = {"id": "s1", "type": "figure", "text": OCR_OK["text"], "figure": {"kind": "scan", "ocr": {}}}
        self.assertEqual(element_parts(scan)[0][0], OCR_OK["text"])     # 옮긴 글이 인용 원문·검색 입력이 됨
        self.assertEqual(element_parts(dict(scan, text="")), [])          # 옮기기 전에는 빠짐(기존 실패 원인)


class TaggedPdfTests(unittest.TestCase):
    def test_structure_tree_is_dropped_in_memory_only(self):
        import sys
        import pymupdf
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "ptssam_parser"))
        from pdf_parser import _open_pdf
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "tagged.pdf"
            doc = pymupdf.open()
            doc.new_page().insert_text((72, 72), "hello")
            tree = doc.get_new_xref()
            doc.update_object(tree, "<< /Type /StructTreeRoot >>")
            doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{tree} 0 R")
            doc.save(src)
            doc.close()
            opened = _open_pdf(src)
            self.assertEqual(opened.xref_get_key(opened.pdf_catalog(), "StructTreeRoot")[0], "null")
            self.assertEqual(opened[0].get_text().strip(), "hello")
            opened.close()
            original = pymupdf.open(src)                                # 원본 파일은 그대로
            self.assertNotEqual(original.xref_get_key(original.pdf_catalog(), "StructTreeRoot")[0], "null")


GOOD_TABLE = "# 재무\n| 항목 | 2031 | 2032 | 2033 |\n|---|---|---|---|\n| 영업이익 | [?] | 2,469,250,664 | 2,469,127,352 |"
SHIFTED_TABLE = "# 재무\n| 항목 | 2031 | 2032 | 2033 |\n|---|---|---|---|\n| 영업이익 | [?] | 2,469,127,352 |"


class ScanRunMixin:
    def run_scan(self, results, pages=1, env=None):
        with tempfile.TemporaryDirectory() as tmp:
            path = make_scan_doc(Path(tmp), pages=pages)
            client = FakeClient(results)
            with patch.dict("os.environ", dict(ONLY_SCAN, **(env or {}))):
                summary = enrich.enrich_document(path, client=client)
            return client, summary, json.loads(path.read_text(encoding="utf-8"))["elements"]

    def ocr(self, text):
        return dict(OCR_OK, text=text, has_table=True)


class ScanOcrTableRetryTests(ScanRunMixin, unittest.TestCase):
    def test_table_mismatch_counts_only_short_or_long_rows(self):
        from src.file_jobs.scan_ocr import table_mismatches
        self.assertEqual(table_mismatches(GOOD_TABLE), 0)
        self.assertEqual(table_mismatches(SHIFTED_TABLE), 1)
        self.assertEqual(table_mismatches("| a | b |\n|---|---|\n| 1 | 2 |\n\n| c |\n|---|\n| 3 |"), 0)   # 표 두 개
        self.assertEqual(table_mismatches("표 없음"), 0)

    def test_shifted_table_is_read_again_once_and_replaced(self):
        client, summary, (s1,) = self.run_scan([self.ocr(SHIFTED_TABLE), self.ocr(GOOD_TABLE)])
        self.assertEqual(client.calls, 2)
        self.assertEqual(s1["text"], GOOD_TABLE)
        self.assertTrue(s1["figure"]["ocr"]["retried"])
        self.assertNotIn("table_mismatch", s1["figure"]["ocr"])
        self.assertEqual(summary["scans"]["retried"], 1)
        self.assertAlmostEqual(summary["scans"]["cost_usd"], 0.002)            # 다시 부른 비용까지 기록

    def test_still_shifted_after_retry_is_marked_not_called_again(self):
        client, summary, (s1,) = self.run_scan([self.ocr(SHIFTED_TABLE), self.ocr(SHIFTED_TABLE)])
        self.assertEqual(client.calls, 2)                                          # 한 번만 더 부름
        self.assertEqual(s1["figure"]["ocr"]["table_mismatch"], 1)
        self.assertEqual(summary["scans"]["table_mismatch"], 1)

    def test_retry_budget_caps_extra_calls(self):
        client, summary, els = self.run_scan([self.ocr(SHIFTED_TABLE)] * 3, pages=3,
                                             env={"FILE_SCAN_OCR_RETRY_MAX": "0"})
        self.assertEqual(client.calls, 3)                                          # 0이면 다시 부르지 않음
        self.assertEqual(summary["scans"]["table_mismatch"], 3)
        client, summary, els = self.run_scan([self.ocr(SHIFTED_TABLE), self.ocr(GOOD_TABLE),
                                              self.ocr(SHIFTED_TABLE)], pages=2,
                                             env={"FILE_SCAN_OCR_RETRY_MAX": "1"})
        self.assertEqual(client.calls, 3)                                          # 2쪽 + 다시 부르기 1번
        self.assertEqual(summary["scans"]["retried"], 1)
        self.assertEqual(summary["scans"]["table_mismatch"], 1)

    def test_good_tables_are_not_called_again(self):
        client, summary, (s1,) = self.run_scan([self.ocr(GOOD_TABLE)])
        self.assertEqual(client.calls, 1)
        self.assertNotIn("retried", s1["figure"]["ocr"])


class ScanOcrConfidenceTests(ScanRunMixin, unittest.TestCase):
    """[?]가 많거나 표 칸 수가 안 맞는 쪽은 low_confidence 표시(숫자를 그대로 인용하지 않도록)."""

    def test_many_unreadable_marks_low_confidence(self):
        text = "| 항목 | 2028 | 2029 |\n|---|---|---|\n" + "\n".join(f"| 행{i} | [?] | [?] |" for i in range(3))
        _, summary, (s1,) = self.run_scan([dict(OCR_OK, text=text, unreadable_count=0)])   # 모델이 0이라 해도 [?] 6개
        ocr = s1["figure"]["ocr"]
        self.assertEqual(ocr["unreadable"], 6)
        self.assertTrue(ocr["low_confidence"])
        self.assertEqual(ocr["low_confidence_reasons"], ["unreadable"])
        self.assertEqual(summary["scans"]["low_confidence"], 1)

    def test_few_unreadable_is_normal(self):
        _, summary, (s1,) = self.run_scan([dict(OCR_OK, text="# 제목\n본문 [?] 한 곳", unreadable_count=1)])
        self.assertNotIn("low_confidence", s1["figure"]["ocr"])
        self.assertNotIn("low_confidence", summary["scans"])

    def test_threshold_is_configurable_and_mismatch_also_counts(self):
        _, _, (s1,) = self.run_scan([dict(OCR_OK, text="본문 [?] [?]")], env={"FILE_SCAN_OCR_LOW_CONF_UNREADABLE": "2"})
        self.assertTrue(s1["figure"]["ocr"]["low_confidence"])
        _, _, (s2,) = self.run_scan([self.ocr(SHIFTED_TABLE), self.ocr(SHIFTED_TABLE)])
        self.assertEqual(s2["figure"]["ocr"]["low_confidence_reasons"], ["table_mismatch"])

    def test_prompt_keeps_company_logos_inside_tables(self):
        from src.file_jobs.scan_ocr import SYSTEM
        self.assertIn("표 칸 안에 들어 있는 로고는 그 회사·기관 이름", SYSTEM)
