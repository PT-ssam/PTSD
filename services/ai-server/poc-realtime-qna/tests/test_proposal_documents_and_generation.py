import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace

from src.ai_eval.documents import (UnsupportedDocumentError, check_supported_extension, extract_units,
                                   parse_document)
from src.ai_eval.question_generation import EvidenceExcerpt, QuestionGenerator, QuestionQualityError

S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
P = 'http://schemas.openxmlformats.org/presentationml/2006/main'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
REL = 'http://schemas.openxmlformats.org/package/2006/relationships'


def _zip(path, parts):
    with zipfile.ZipFile(path, 'w') as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return path


class DocumentFormatTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_extension_check(self):
        self.assertEqual(check_supported_extension('평가표.XLSX'), '.xlsx')
        with self.assertRaisesRegex(UnsupportedDocumentError, 'HWP 파일은 아직 읽을 수 없습니다'):
            check_supported_extension('rfp.hwp')
        with self.assertRaisesRegex(UnsupportedDocumentError, '지원하지 않는'):
            check_supported_extension('image.png')

    def test_xlsx_sheets_with_shared_and_inline_strings(self):
        path = _zip(self.dir / 'eval.xlsx', {
            'xl/workbook.xml': f'<workbook xmlns="{S}" xmlns:r="{R}"><sheets><sheet name="평가표" sheetId="1" r:id="rId1"/></sheets></workbook>',
            'xl/_rels/workbook.xml.rels': f'<Relationships xmlns="{REL}"><Relationship Id="rId1" Target="worksheets/sheet1.xml" Type="x"/></Relationships>',
            'xl/sharedStrings.xml': f'<sst xmlns="{S}"><si><t>평가 항목</t></si><si><t>배점</t></si><si><t>보안</t></si></sst>',
            'xl/worksheets/sheet1.xml': f'<worksheet xmlns="{S}"><sheetData>'
                                        '<row r="1"><c t="s"><v>0</v></c><c t="s"><v>1</v></c></row>'
                                        '<row r="2"><c t="s"><v>2</v></c><c><v>20</v></c><c t="inlineStr"><is><t>망분리</t></is></c></row>'
                                        '</sheetData></worksheet>'})
        parsed = parse_document(path, file_id='f', source_type='RFP')
        self.assertEqual([(e.locator, e.quote) for e in parsed.excerpts], [('sheet:1', '평가 항목 | 배점\n보안 | 20 | 망분리')])
        units, pages = extract_units(path)
        self.assertEqual((units[0].section, pages), ('평가표', None))

    def test_pptx_slides_in_presentation_order_with_titles(self):
        def slide(title, body):
            return (f'<p:sld xmlns:p="{P}" xmlns:a="{A}"><p:cSld><p:spTree>'
                    f'<p:sp><p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr><p:txBody><a:p><a:r><a:t>{title}</a:t></a:r></a:p></p:txBody></p:sp>'
                    f'<p:sp><p:txBody><a:p><a:r><a:t>{body}</a:t></a:r></a:p></p:txBody></p:sp>'
                    '</p:spTree></p:cSld></p:sld>')
        path = _zip(self.dir / 'deck.pptx', {
            'ppt/presentation.xml': f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst><p:sldId id="256" r:id="rId2"/><p:sldId id="257" r:id="rId1"/></p:sldIdLst></p:presentation>',
            'ppt/_rels/presentation.xml.rels': f'<Relationships xmlns="{REL}"><Relationship Id="rId1" Target="slides/slide1.xml" Type="x"/><Relationship Id="rId2" Target="slides/slide2.xml" Type="x"/></Relationships>',
            'ppt/slides/slide1.xml': slide('보안 아키텍처', '망분리 구성'),
            'ppt/slides/slide2.xml': slide('개요', '사업 목표')})
        parsed = parse_document(path, file_id='d', source_type='PRESENTATION')
        self.assertEqual([(e.locator, e.quote) for e in parsed.excerpts],
                         [('slide:1', '개요\n사업 목표'), ('slide:2', '보안 아키텍처\n망분리 구성')])
        self.assertEqual(parsed.page_count, 2)
        units, _ = extract_units(path)
        self.assertEqual([(u.section, u.page_no) for u in units], [('개요', 1), ('보안 아키텍처', 2)])

    def test_hwpx_paragraphs_include_nested_table_text_once(self):
        ns = 'http://www.hancom.co.kr/hwpml/2011/paragraph'
        section = (f'<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="{ns}">'
                   '<hp:p><hp:run><hp:t>제1장 사업 개요</hp:t></hp:run></hp:p>'
                   '<hp:p><hp:run><hp:t>표 앞</hp:t><hp:tbl><hp:tr><hp:tc><hp:subList>'
                   '<hp:p><hp:run><hp:t>셀 내용</hp:t></hp:run></hp:p></hp:subList></hp:tc></hp:tr></hp:tbl></hp:run></hp:p>'
                   '</hs:sec>')
        path = _zip(self.dir / 'rfp.hwpx', {'mimetype': 'application/hwp+zip', 'Contents/section0.xml': section})
        parsed = parse_document(path, file_id='h', source_type='RFP')
        self.assertEqual([(e.locator, e.quote) for e in parsed.excerpts],
                         [('section:1:paragraph:1', '제1장 사업 개요'), ('section:1:paragraph:2', '표 앞'),
                          ('section:1:paragraph:3', '셀 내용')])

    def test_broken_zip_and_hwp_errors_are_korean(self):
        path = self.dir / 'broken.pptx'
        path.write_bytes(b'not a zip')
        with self.assertRaisesRegex(ValueError, 'PPTX 파일 구조를 읽지 못했습니다'):
            parse_document(path, file_id='x', source_type='RFP')
        hwp = self.dir / 'old.hwp'
        hwp.write_bytes(b'\xd0\xcf\x11\xe0')
        with self.assertRaises(UnsupportedDocumentError):
            parse_document(hwp, file_id='x', source_type='RFP')

    def test_upload_limit_is_configurable_and_markdown_sections_tracked(self):
        path = self.dir / 'big.md'
        path.write_text('# 1. 개요\n\n본문\n\n## 2. 보안\n\n망분리', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'exceeds'):
            parse_document(path, file_id='x', source_type='RFP', max_bytes=5)
        units, _ = extract_units(path)
        self.assertEqual([u.section for u in units], ['1. 개요', '1. 개요', '2. 보안', '2. 보안'])


EVIDENCE = [EvidenceExcerpt('rfp', 'RFP', 'page:3', '기술 접근법, 제조 계획, 과거 수행 실적이 최상위 평가 요소이다.'),
            EvidenceExcerpt('rfp', 'RFP', 'page:4', '품질보증 계획은 두 번째로 중요하다.')]


class ScriptedGateway:
    def __init__(self, outputs):
        self.outputs, self.calls = list(outputs), []

    def generate_json(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(data=self.outputs.pop(0), model_id='fake', retry_count=0, latency_ms=1)


def judges(assignments):
    return {'judges': [{'key': key, 'name': f' 위원 {key} ', 'focus': '분야', 'base_role': 'TEC',
                        'item_keys': assignments.get(key, []), 'persona_prompt': '근거 중심으로 확인한다.' * 2}
                       for key in ('J5', 'J1', 'J2', 'J3', 'J4')]}


ITEMS = [{'key': 'I1', 'name': '기술 접근법', 'points': 30}, {'key': 'I2', 'name': '품질보증 계획', 'points': None}]
PERSONAS = [{'role_key': 'TEC', 'name': '기술 심사위원', 'domain_scope': ['기술'], 'persona_prompt': 'p'}]


class NewGeneratorContractTest(unittest.TestCase):
    def test_evaluation_items_rekeyed_grounded_and_points_kept_raw(self):
        gateway = ScriptedGateway([{'evaluation_items': [
            {'key': 'A', 'name': '기술 접근법', 'points': 35, 'description': 'd',
             'evidence_refs': [{'file_id': 'rfp', 'source_type': 'RFP', 'locator': 'page:3', 'quote': '제조 계획'}]},
            {'key': 'B', 'name': '기술 접근법', 'points': 35, 'description': 'dup', 'evidence_refs': []},
            {'key': 'C', 'name': '품질보증 계획', 'points': -1, 'description': 'd',
             'evidence_refs': [{'file_id': 'rfp', 'source_type': 'RFP', 'locator': 'page:9', 'quote': '품질'}]}],
            'points_found': True, 'notes': ''}])
        data = QuestionGenerator(gateway).extract_evaluation_items(evidence=EVIDENCE).data
        self.assertEqual([(i['key'], i['name'], i['points']) for i in data['evaluation_items']],
                         [('I1', '기술 접근법', 35), ('I2', '품질보증 계획', None)])
        self.assertEqual(data['evaluation_items'][0]['evidence_refs'], [EVIDENCE[0].as_dict()])
        self.assertEqual(data['evaluation_items'][1]['evidence_refs'], [])
        self.assertEqual(gateway.calls[0]['schema_name'], 'ptssam_evaluation_item_extraction')
        empty = QuestionGenerator(ScriptedGateway([])).extract_evaluation_items(evidence=[])
        self.assertEqual(empty.data['evaluation_items'], [])

    def test_judges_regenerated_when_item_unassigned_then_repaired(self):
        gateway = ScriptedGateway([judges({'J2': ['I1']}), judges({'J2': ['I1', 'I1'], 'J3': ['I1']})])
        result = QuestionGenerator(gateway).compose_judges(personas=PERSONAS, shared_rules=[], evaluation_items=ITEMS)
        self.assertEqual(len(gateway.calls), 2)
        self.assertIn('모든 평가 항목을 정확히 한 위원에게', gateway.calls[1]['system_prompt'])
        by_key = {j['key']: j for j in result.data['judges']}
        self.assertEqual([j['key'] for j in result.data['judges']], ['J1', 'J2', 'J3', 'J4', 'J5'])
        self.assertEqual(by_key['J2']['item_keys'], ['I1'])
        self.assertEqual(by_key['J3']['item_keys'], [])
        self.assertEqual(by_key['J1']['item_keys'], ['I2'])  # repaired onto the least-loaded judge
        self.assertEqual(by_key['J1']['name'], '위원 J1')

    def test_judge_keys_must_be_j1_to_j5(self):
        bad = judges({})
        bad['judges'][0]['key'] = 'J1'
        with self.assertRaises(QuestionQualityError):
            QuestionGenerator(ScriptedGateway([bad, bad])).compose_judges(
                personas=PERSONAS, shared_rules=[], evaluation_items=ITEMS)

    def test_v2_batch_keeps_quality_rules_and_normalizes_roles(self):
        ref = {'file_id': 'rfp', 'source_type': 'RFP', 'locator': 'page:4', 'quote': '품질보증 계획은'}

        def batch(keys):
            return {'expected_qa_item_id': '1', 'generation_stage': 'INITIAL_25', 'questions': [
                {'question_text': f'품질 질문 {i}번은?', 'criterion_key': key, 'purpose': 'p', 'attitude': 'NEUTRAL',
                 'asker': 'J3', 'expert_roles': ['J1', 'J3'], 'item_key': 'I2' if i else 'I8', 'priority': 2,
                 'evidence_refs': [ref]} for i, key in enumerate(keys)]}

        gateway = ScriptedGateway([batch(['품질'] * 25), batch([f'품질/항목 {i // 2}' for i in range(25)])])
        result = QuestionGenerator(gateway).generate_initial_25_v2(
            expected_qa_item_id='1', expected_question='품질은?', expected_answer=None, evidence=EVIDENCE,
            judges=[{'key': 'J3', 'name': '품질 위원', 'focus': '품질', 'base_role': 'QSS', 'item_keys': ['I2']}],
            evaluation_items=ITEMS)
        self.assertEqual(len(gateway.calls), 2)  # coarse criteria regenerated once
        self.assertEqual(gateway.calls[0]['schema_name'], 'ptssam_initial_question_batch_v2')
        self.assertEqual(gateway.calls[0]['payload']['allowed_expert_roles'], ['J1', 'J2', 'J3', 'J4', 'J5'])
        questions = result.data['questions']
        self.assertEqual(questions[1]['expert_roles'], ['J3', 'J1'])
        self.assertEqual((questions[0]['item_key'], questions[1]['item_key']), (None, 'I2'))
        self.assertEqual(questions[0]['evidence_refs'], [EVIDENCE[1].as_dict()])

    def test_v2_drops_extra_ungrounded_ref_but_rejects_question_without_any(self):
        good = {'file_id': 'rfp', 'source_type': 'RFP', 'locator': 'page:4', 'quote': '품질보증 계획은'}
        bad = {'file_id': 'rfp', 'source_type': 'RFP', 'locator': 'page:4', 'quote': '자료에 없는 문장'}

        def batch(refs_for_first):
            return {'expected_qa_item_id': '1', 'generation_stage': 'INITIAL_25', 'questions': [
                {'question_text': f'질문 {i}번은?', 'criterion_key': f'품질/항목 {i // 2}', 'purpose': 'p',
                 'attitude': 'NEUTRAL', 'asker': 'J1', 'expert_roles': ['J1'], 'item_key': None, 'priority': 2,
                 'evidence_refs': refs_for_first if i == 0 else [good]} for i in range(25)]}

        args = dict(expected_qa_item_id='1', expected_question='품질은?', expected_answer=None, evidence=EVIDENCE,
                    judges=[], evaluation_items=[])
        gateway = ScriptedGateway([batch([good, bad])])
        result = QuestionGenerator(gateway).generate_initial_25_v2(**args)
        self.assertEqual((len(gateway.calls), result.data['questions'][0]['evidence_refs']), (1, [EVIDENCE[1].as_dict()]))
        gateway = ScriptedGateway([batch([bad]), batch([bad])])
        with self.assertRaises(QuestionQualityError):
            QuestionGenerator(gateway).generate_initial_25_v2(**args)


if __name__ == '__main__':
    unittest.main()
