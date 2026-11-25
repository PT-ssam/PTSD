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
        figure = {"asset": "assets/a.png", "analysis": {"title": "생성 제목", "description": "생성 설명",
                  "data": {"key_values": [{"key": "복구 시간", "value": "30분"}]}}}
        result = self.run_embedding(
            "pdf", element("e01", "그림 1. 복구 흐름", {"page": 2}, kind="figure", figure=figure),
            element("e02", "", {"page": 3}, kind="figure", figure=figure),
        )
        chunk, = result["chunks"]
        self.assertEqual(chunk["text"], "그림 1. 복구 흐름")
        self.assertEqual(chunk["sourceRefs"][0]["asset"], "assets/a.png")
        self.assertEqual(chunk["sourceRefs"][0]["textRange"], {"start": 0, "end": len(chunk["text"])})
        self.assertEqual(self.batches, [["그림 1. 복구 흐름\n생성 제목\n생성 설명\n[그림에서 읽은 값]\n복구 시간: 30분"]])

    def test_table_search_repeats_headers_without_copying_them_into_citations(self):
        """긴 판독 표의 헤더는 검색에 반복되지만 인용 청크에는 한 번만 들어간다."""
        header = "| 항목 | 값 |\n|---|---|"
        rows = [f"| 행 {i} | {'🛠' * 90} |" for i in range(60)]
        text = header + "\n" + "\n".join(rows)
        loc = {"page": 7, "bbox": [10, 20, 30, 40]}
        result = self.run_embedding("pdf", element("e01", text, loc, kind="table"))
        chunks = result["chunks"]

        self.assertGreater(len(chunks), 1)
        self.assertEqual("\n".join(chunk["text"] for chunk in chunks), text)
        for index, (chunk, search) in enumerate(zip(chunks, self.batches[0], strict=True)):
            self.assertLessEqual(len(search), 2000)
            self.assertEqual(chunk["chunkId"], f"10:e01#{index}")
            self.assertTrue(search.startswith(header))
            self.assertEqual(chunk["text"].startswith(header), index == 0)
            self.assertEqual(chunk["sourceRefs"], [
                {"elementId": "e01", "loc": loc, "textRange": {"start": 0, "end": len(chunk["text"])}}
            ])

    def test_long_figure_description_leaves_room_for_structured_values(self):
        """그림 제목과 설명이 길어도 검색 입력에서 구조화 수치를 보존한다."""
        figure = {"analysis": {"title": "제" * 250, "description": "설" * 1800,
                  "data": {"key_values": [{"key": "좌석", "value": "37"}]}}}
        result = self.run_embedding("pdf", element("e01", "배치도", {"page": 3}, kind="figure", figure=figure))
        chunk, = result["chunks"]
        search, = self.batches[0]

        self.assertEqual(chunk["text"], "배치도")
        self.assertEqual(len(search), len("배치도\n") + 1999)
        self.assertTrue(search.endswith("[그림에서 읽은 값]\n좌석: 37"))

    def test_figure_search_omits_whole_oversized_lines_without_changing_numbers(self):
        """길이 경계에서 숫자나 표 행을 자르지 않고 들어갈 수 있는 뒤 항목을 남긴다."""
        marker = "[그림에서 읽은 값]"
        space = 1999 - len(marker) - len("\n앞 항목: ") - len("\n좌석: 3")
        figure = {"analysis": {"data": {
            "key_values": [
                {"key": "앞 항목", "value": "가" * space},
                {"key": "좌석", "value": "37"},
                {"key": "값", "value": "5"},
            ],
            "table": {"rows": [["온도", "1.5"]]},
        }}}
        result = self.run_embedding("pdf", element("e01", "배치도", {"page": 2}, kind="figure", figure=figure))
        search, = self.batches[0]

        self.assertEqual(result["chunks"][0]["text"], "배치도")
        self.assertEqual(search.splitlines(), ["배치도", marker, f"앞 항목: {'가' * space}", "값: 5"])

    def test_slide_with_many_figures_splits_by_total_search_input(self):
        """긴 섹션과 여러 그림 설명이 있어도 임베딩 요청 길이와 요소별 인용 범위를 지킨다."""
        section = "섹" * 31000
        loc = {"slide": 3}
        elements = [
            element(f"e{i}", f"그림 {i}", loc, kind="figure", sections=(section,),
                    figure={"analysis": {"description": "설" * 1900,
                            "data": {"key_values": [{"key": "번호", "value": str(i)}]}}})
            for i in range(16)
        ]
        result = self.run_embedding("pptx", *elements)
        chunks = result["chunks"]

        self.assertEqual(len(chunks), 8)
        self.assertTrue(all(len(text) <= 6000 for text in self.batches[0]))
        for i, (chunk, search) in enumerate(zip(chunks, self.batches[0], strict=True)):
            self.assertEqual(chunk["sectionPath"], [section])
            for j, ref in enumerate(chunk["sourceRefs"], start=2 * i):
                span = ref["textRange"]
                self.assertEqual(ref["loc"], loc)
                self.assertEqual(chunk["text"][span["start"]:span["end"]], f"그림 {j}")
                self.assertIn(f"번호: {j}", search.splitlines())
        self.assertEqual([ref["elementId"] for chunk in chunks for ref in chunk["sourceRefs"]],
                         [f"e{i}" for i in range(16)])

    def test_table_with_oversized_title_uses_bounded_character_slices(self):
        """제목이 청크보다 긴 표도 한 청크의 최대 길이를 넘기지 않는다."""
        text = "가" * 2200 + "\n| 항목 | 값 |\n|---|---|\n| 1 | 2 |"
        result = self.run_embedding("pdf", element("e01", text, {"page": 2}, kind="table"))
        self.assertEqual("".join(chunk["text"] for chunk in result["chunks"]), text)
        self.assertTrue(all(len(search) <= 2000 for search in self.batches[0]))

    def test_batches_at_most_32_search_inputs(self):
        """33개 청크는 모델에 32건과 1건으로 나눠 보낸다."""
        result = self.run_embedding("pdf", *[element(f"e{i}", f"원문 {i}", {"page": 1}) for i in range(33)])
        self.assertEqual(len(result["chunks"]), 33)
        self.assertEqual(list(map(len, self.batches)), [32, 1])


if __name__ == "__main__":
    unittest.main()
