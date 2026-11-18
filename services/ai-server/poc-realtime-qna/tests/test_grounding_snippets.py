import unittest

from src.ai_eval.question_generation import EvidenceExcerpt, QuestionQualityError, _validate_grounding_and_uniqueness

EVIDENCE = [EvidenceExcerpt('rfp-0', 'RFP', 'p.12', '차량은 납품 후  30일 이내에 성능 시험을 완료해야 한다.')]


def batch(quote, locator='p.12'):
    return {'questions': [{'question_text': '성능 시험 일정은 어떻게 맞추나요?',
                           'evidence_refs': [{'file_id': 'rfp-0', 'source_type': 'RFP', 'locator': locator, 'quote': quote}]}]}


class GroundingSnippetTest(unittest.TestCase):
    def test_short_snippet_is_expanded_to_full_excerpt(self):
        data = batch('납품 후 30일 이내에')  # whitespace differs from source
        _validate_grounding_and_uniqueness(data, EVIDENCE)
        self.assertEqual(data['questions'][0]['evidence_refs'], [EVIDENCE[0].as_dict()])

    def test_snippet_not_in_source_is_rejected(self):
        with self.assertRaises(QuestionQualityError):
            _validate_grounding_and_uniqueness(batch('60일 이내'), EVIDENCE)

    def test_wrong_locator_is_rejected(self):
        with self.assertRaises(QuestionQualityError):
            _validate_grounding_and_uniqueness(batch('납품 후', locator='p.13'), EVIDENCE)


if __name__ == '__main__':
    unittest.main()
