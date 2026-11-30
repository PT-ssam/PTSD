"""v6 채점 기준: 화면(rubric.js)과 서버 채점 프롬프트가 같은 문구를 쓰는지."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from src.ai_eval import round_prompts, round_reports

ROOT = Path(__file__).resolve().parents[1]


class RubricV6Test(unittest.TestCase):
    def setUp(self):
        self.rubric = json.loads((ROOT / 'contracts' / 'indicator_rubric_v6.json').read_text(encoding='utf-8'))

    def test_frontend_rubric_matches_contract(self):
        js = (ROOT / 'src' / 'web_static' / 'app' / 'components' / 'rubric.js').read_text(encoding='utf-8')
        levels = json.loads(re.search(r'export const RUBRIC = (\[.*?\n\]);', js, re.S).group(1))
        rules = json.loads(re.search(r'export const RUBRIC_RULES = (\[.*?\n\]);', js, re.S).group(1))
        self.assertEqual(levels, [indicator['levels'] for indicator in self.rubric['indicators']])
        self.assertEqual(rules, self.rubric['rules'])
        self.assertIn(f"NA_TEXT = '{self.rubric['na_text']}'", js)
        self.assertEqual(round_reports.NA_REASON, self.rubric['na_text'])

    def test_judge_prompt_carries_every_level_and_rule(self):
        prompt = round_prompts.JUDGE_INDICATOR_PROMPT
        for indicator in self.rubric['indicators']:
            for n, text in enumerate(indicator['levels'], 1):
                self.assertIn(f'{n}점: {text}', prompt)
        for rule in self.rubric['rules']:
            self.assertIn(rule, prompt)
        self.assertIn('applicable=false', prompt)
        self.assertEqual([i['label'] for i in self.rubric['indicators']],
                         [round_prompts.INDICATOR_LABELS[k] for k in ('accuracy', 'logic', 'persuasion', 'attitude')])

    def test_schema_accuracy_has_applicable_only(self):
        cells = round_reports.JUDGE_INDICATOR_SCHEMA['properties']['scores']['properties']
        self.assertEqual(cells['accuracy']['required'], ['applicable', 'score', 'reason'])
        for ind in ('logic', 'persuasion', 'attitude'):
            self.assertEqual(cells[ind]['required'], ['score', 'reason'])


if __name__ == '__main__':
    unittest.main()
