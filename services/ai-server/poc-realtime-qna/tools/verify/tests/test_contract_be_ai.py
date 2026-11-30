"""T02/T03 contract tests (docs/sprint-1123/04-test-plan.md).

Schema = contracts/be_ai_v1_1.json (frozen 2026-11-23).
Idempotency of the AI job queue itself is covered by tests/test_jobs.py (dedupe_key reuse);
end-to-end duplicate callbacks against a running BE are tools/verify/dup_callback.sh (T16).
"""
from __future__ import annotations

import copy
import importlib.util
import json
import unittest
from pathlib import Path

VERIFY = Path(__file__).resolve().parents[1]          # tools/verify
_spec = importlib.util.spec_from_file_location('contract_checks', VERIFY / 'contract_checks.py')
C = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(C)
EXAMPLES = json.loads((C.CONTRACT.parent / 'be_ai_v1_1_examples.json').read_text(encoding='utf-8'))


def _example(schema: str, index: int = 0) -> dict:
    return copy.deepcopy([e['body'] for e in EXAMPLES['valid'] if e['schema'] == schema][index])


class SchemaExamplesTest(unittest.TestCase):
    def test_contract_is_a_valid_schema(self):
        from jsonschema import Draft202012Validator
        Draft202012Validator.check_schema(C.bundle())
        for name in C.bundle()['$defs']:
            Draft202012Validator.check_schema(C.schema_for(name))

    def test_valid_examples_pass(self):
        for example in EXAMPLES['valid']:
            with self.subTest(schema=example['schema']):
                self.assertEqual(C.validate(example['schema'], example['body']), [])

    def test_invalid_examples_fail(self):
        for example in EXAMPLES['invalid']:
            with self.subTest(schema=example['schema'], why=example['why']):
                self.assertNotEqual(C.validate(example['schema'], example['body']), [])

    def test_every_schema_has_a_valid_example(self):
        covered = {e['schema'] for e in EXAMPLES['valid']}
        top_level = {'personaGenerationJobRequest', 'personaGenerationJobResult', 'fileParsingJobRequest',
                     'fileEmbeddingJobRequest', 'sessionStartMessage', 'judgmentUpdateEvent'}
        self.assertEqual(top_level - covered, set())


class PersonaPairTest(unittest.TestCase):
    def setUp(self):
        self.request = _example('personaGenerationJobRequest')
        self.result = _example('personaGenerationJobResult')

    def test_matching_pair_ok(self):
        self.assertEqual(C.check_persona_pair(self.request, self.result), [])

    def test_stale_attempt_detected(self):
        self.result['attemptNo'] = 2
        self.assertTrue(any('attemptNo' in e for e in C.check_persona_pair(self.request, self.result)))

    def test_missing_and_extra_persona_detected(self):
        self.result['personas'][1]['personaId'] = 999
        errors = C.check_persona_pair(self.request, self.result)
        self.assertTrue(any('missing personas' in e for e in errors))
        self.assertTrue(any('unknown personas' in e for e in errors))

    def test_duplicate_persona_detected(self):
        self.result['personas'].append(copy.deepcopy(self.result['personas'][0]))
        self.assertTrue(any('duplicate personaId' in e for e in C.check_persona_pair(self.request, self.result)))

    def test_citation_to_unknown_file_detected(self):
        self.result['personas'][0]['questions'][0]['evidence'][0]['fileId'] = 'f-other'
        self.assertTrue(any('not in request' in e for e in C.check_persona_pair(self.request, self.result)))

    def test_duplicate_question_text_detected(self):
        q = self.result['personas'][0]['questions']
        dup = copy.deepcopy(q[0]); dup['questionRef'] = '00000000-0000-4000-8000-000000000001'
        q.append(dup)
        self.assertTrue(any('duplicate question' in e for e in C.check_persona_pair(self.request, self.result)))

    def test_failed_result_skips_coverage(self):
        failed = _example('personaGenerationJobResult', 1)  # FAILED example
        failed['attemptNo'] = self.request['attemptNo']
        self.assertEqual(C.check_persona_pair(self.request, failed), [])


if __name__ == '__main__':
    unittest.main()
