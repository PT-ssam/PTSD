import tempfile
import unittest
import zipfile
from pathlib import Path

from src.ai_eval.documents import parse_document


class DocumentExtractionTests(unittest.TestCase):
    def test_text_has_stable_locators_and_hash(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'rfp.txt'
            path.write_text('첫 문단입니다.\n\n둘째 문단입니다.', encoding='utf-8')
            parsed = parse_document(path, file_id='rfp-1', source_type='RFP')
            self.assertEqual([e.locator for e in parsed.excerpts], ['paragraph:1', 'paragraph:2'])
            self.assertEqual(parsed.excerpts[1].quote, '둘째 문단입니다.')
            self.assertEqual(len(parsed.sha256), 64)

    def test_docx_reads_table_paragraphs_in_order(self):
        xml = b'''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Heading</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>Cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>'''
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'proposal.docx'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr('word/document.xml', xml)
            parsed = parse_document(path, file_id='p', source_type='PROPOSAL')
            self.assertEqual([e.quote for e in parsed.excerpts], ['Heading', 'Cell'])

    def test_empty_document_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'empty.txt'
            path.write_text('  ', encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'no extractable text'):
                parse_document(path, file_id='x', source_type='RFP')


if __name__ == '__main__':
    unittest.main()
