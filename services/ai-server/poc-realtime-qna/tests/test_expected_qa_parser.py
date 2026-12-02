import unittest

from src.ai_eval.expected_qa import parse_qas


class ExpectedQAParserTest(unittest.TestCase):
    def test_numbered_headings_and_unlabeled_paragraphs(self):
        text = '# 문서 제목\n## 질의 1. 첫 질문?\n첫 답변.\n\n# ## 질의 2. 다음 질문?\n다음 답변.'
        self.assertEqual(parse_qas(text), [('첫 질문?', '첫 답변.'), ('다음 질문?', '다음 답변.')])

    def test_labels_lists_and_multiline_answers(self):
        text = ('- **Question 1:** [Topic] First?\n- Answer 1: Yes.\nMore.\n'
                '2) Second?\n응답： 둘째.\n## 예상 질문 3: 셋째?\n모범 답변: 셋.\n'
                '질문:\n마지막?\n답: 마지막.')
        self.assertEqual(parse_qas(text), [('First?', 'Yes.\nMore.'), ('Second?', '둘째.'),
                                            ('셋째?', '셋.'), ('마지막?', '마지막.')])

    def test_bracketed_labels_and_inline_answer(self):
        text = '1) [질문] 방법은?\n[답변 1] 첫째.\nQ: Why? Answer: Reason.'
        self.assertEqual(parse_qas(text), [('방법은?', '첫째.'), ('Why?', 'Reason.')])

    def test_boundaries(self):
        text = ('A: orphan\nQ1. First\nQ2. Second\nA1: misplaced\ncontinuation\n'
                '2) Answer: orphan?\nQ3. Third\nAnswer: correct\nA: duplicate\nQ4. Fourth\n---\nA: another file\n'
                'Q:\nA: no question\nmore prose\n## Appendix\n1. declaration')
        self.assertEqual(parse_qas(text), [('First', None), ('Second', None),
                                            ('Third', 'correct'), ('Fourth', None)])
