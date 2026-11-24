import hashlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.file_jobs.embedding import embed_document


def element(element_id, text, loc, *, kind="paragraph", sections=(), figure=None):
    return {"id": element_id, "type": kind, "text": text, "loc": loc,
            "section_path": list(sections), "figure": figure}


class FileJobEmbeddingTests(unittest.TestCase):
    def setUp(self):
        self.batches = []
        provider = SimpleNamespace(model_id="BAAI/bge-m3", dimensions=1024, embed=self.embed)
        patcher = patch("src.file_jobs.embedding.embedding_provider", return_value=provider)
        patcher.start()
        self.addCleanup(patcher.stop)

    def embed(self, texts):
        self.batches.append(texts)
        return [
            SimpleNamespace(content_sha256=hashlib.sha256(text.encode()).hexdigest(), vector=[0.5] * 1024)
            for text in texts
        ]

    def run_embedding(self, file_format, *elements):
        document = {"source": {"format": file_format, "sha256": "a" * 64}, "elements": elements}
        return embed_document(document, project_id="7", file_id="10")

    def test_pdf_keeps_quote_separate_from_section_title(self):
        """PDF 원문·페이지·좌표는 그대로 저장하고 섹션 제목은 검색 입력에만 붙인다."""
        loc = {"page": 12, "bbox": [72.5, 180.0, 460.0, 198.0]}
        quote = "복구 목표는 30분이다."
        result = self.run_embedding("pdf", element("e01", quote, loc, sections=("운영 계획", "복구")))
        chunk = result["chunks"][0]
        search_text = "운영 계획 > 복구\n" + quote

        self.assertEqual(result["schema"], "ptssam.embedding/v2")
        self.assertEqual(chunk["chunkId"], "10:e01#0")
        self.assertEqual(chunk["text"], quote)
        self.assertEqual(chunk["sectionPath"], ["운영 계획", "복구"])
        self.assertEqual(chunk["sourceRefs"], [
            {"elementId": "e01", "loc": loc, "textRange": {"start": 0, "end": len(quote)}},
        ])
        self.assertEqual(self.batches, [[search_text]])
        self.assertEqual(chunk["contentSha256"], hashlib.sha256(search_text.encode()).hexdigest())
        self.assertEqual(len(chunk["vector"]), 1024)

    def test_pptx_combines_same_slide_and_keeps_element_ranges(self):
        """PPTX 같은 슬라이드의 요소를 묶고 한글·이모지의 원문 구간을 정확히 표시한다."""
        first = "  🛠 장애 대응"
        second = "목표 복구 시간 30분  "
        result = self.run_embedding(
            "pptx",
            element("e01", first, {"slide": 3}, sections=("운영",)),
            element("e02", second, {"slide": 3}, sections=("운영",)),
            element("e03", "예산 검토", {"slide": 4}, sections=("운영",)),
        )
        slide3, slide4 = result["chunks"]
        self.assertEqual(slide3["text"], first.strip() + "\n" + second.strip())
        self.assertEqual(slide4["text"], "예산 검토")
        for source, expected in zip(slide3["sourceRefs"], (first.strip(), second.strip()), strict=True):
            span = source["textRange"]
            self.assertEqual(slide3["text"][span["start"]:span["end"]], expected)
            self.assertEqual(source["loc"], {"slide": 3})
        self.assertEqual(slide3["sourceRefs"][1]["textRange"]["start"], len(first.strip()) + 1)
        self.assertEqual([ref["elementId"] for ref in slide3["sourceRefs"]], ["e01", "e02"])
        self.assertEqual(slide4["sourceRefs"][0]["loc"], {"slide": 4})

    def test_long_slide_keeps_chunk_ids_and_ranges_distinct(self):
        """슬라이드의 긴 요소 분할과 인접 요소 묶음에서 길이·ID·원문 범위를 보존한다."""
        first = "가" * 2000 + "나"
        result = self.run_embedding(
            "ppt",
            element("e01", first, {"slide": 2}),
            element("e02", "마지막 항목", {"slide": 2}),
        )
        full, remainder = result["chunks"]
        self.assertEqual([full["chunkId"], remainder["chunkId"]], ["10:e01#0", "10:e01#1"])
        self.assertEqual(full["text"], first[:2000])
        self.assertEqual(remainder["text"], "나\n마지막 항목")
        self.assertEqual(remainder["sourceRefs"][0]["textRange"], {"start": 0, "end": 1})
        self.assertEqual(remainder["sourceRefs"][1]["textRange"], {"start": 2, "end": len(remainder["text"])})

    def test_xlsx_preserves_a1_cell_ranges(self):
        """XLSX 청크마다 시트 이름과 값이 추출된 셀 범위를 유지한다."""
        sheets = [
            {"sheet": "배점 기준", "row": 4, "cellRange": "B4:D4"},
            {"sheet": "배점 기준", "row": 5, "cellRange": "C5"},
        ]
        result = self.run_embedding(
            "xlsx", element("e01", "사업 수행 계획 / 25점", sheets[0]),
            element("e02", "제출 필수", sheets[1]),
        )
        self.assertEqual(len(result["chunks"]), 2)
        self.assertEqual([chunk["sourceRefs"][0]["loc"] for chunk in result["chunks"]], sheets)

    def test_figure_asset_retains_caption_without_generated_description(self):
        """그림 출처에 이미지 키를 연결하고 AI가 만든 그림 설명은 원문에서 제외한다."""
        figure = {"asset": "assets/a.png", "analysis": {"title": "생성 제목", "description": "생성 설명"}}
        result = self.run_embedding(
            "pdf", element("e01", "그림 1. 복구 흐름", {"page": 2}, kind="figure", figure=figure),
            element("e02", "", {"page": 3}, kind="figure", figure=figure),
        )
        chunk, = result["chunks"]
        self.assertEqual(chunk["text"], "그림 1. 복구 흐름")
        self.assertEqual(chunk["sourceRefs"][0]["asset"], "assets/a.png")
        self.assertEqual(self.batches, [["그림 1. 복구 흐름"]])

    def test_batches_at_most_32_search_inputs(self):
        """33개 청크는 모델에 32건과 1건으로 나눠 보낸다."""
        result = self.run_embedding("pdf", *[element(f"e{i}", f"원문 {i}", {"page": 1}) for i in range(33)])
        self.assertEqual(len(result["chunks"]), 33)
        self.assertEqual(list(map(len, self.batches)), [32, 1])


if __name__ == "__main__":
    unittest.main()
