import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('manage', ROOT / 'tools/feature_registry/manage.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
SHA = 'a' * 40


class RegistryTests(unittest.TestCase):
    """기존 번호 보존·실패 시 무변경·Git 변경 감지를 검증한다. 제품 서버는 실행하지 않는다."""
    def setUp(self):
        self.rules = m.read_json(ROOT / 'requirements/classification_rules.json')
        self.reg = {'schema_version': 1, 'repository': 'PT-ssam/PTSD', 'reviewed_commit': SHA,
                    'next_numbers': {'FR': {'01': 2, '05': 22}, 'NFR': {}},
                    'requirements': []}
        for ident, group in [('FR-0101', '01'), ('FR-0521', '05')]:
            self.reg['requirements'].append({'key': 'fixture.' + ident, 'id': ident,
                'kind': 'FR', 'group': group, 'name': '기존 기능', 'description': '기존 설명',
                'implementation': '운영 경로 코드', 'status': 'active',
                'evidence': [{'path': 'services/existing.py', 'symbol': 'existing'}],
                'notes': '', 'source_commit': SHA, 'history': []})

    def test_actual_registry_is_valid(self):
        m.validate(m.read_json(ROOT / 'requirements/registry.json'), self.rules)

    def new(self, key='new.example', group='05'):
        return {'action': 'add', 'key': key, 'kind': 'FR', 'group': group,
                'name': '추가 기능', 'description': '검토한 기능 설명', 'implementation': 'PoC 코드',
                'evidence': [{'path': 'services/example.py', 'symbol': 'POST /example'}]}

    def test_existing_ids_and_counter_preserved(self):
        m.validate(self.reg, self.rules)
        updated = m.apply_decisions(self.reg, self.rules, [self.new()], SHA)
        self.assertEqual([r['id'] for r in self.reg['requirements']], [r['id'] for r in updated['requirements'][:-1]])
        self.assertEqual(updated['requirements'][-1]['id'], 'FR-0522')

    def test_retired_ids_never_reused(self):
        r = m.apply_decisions(self.reg, self.rules, [{'action': 'retire', 'id': 'FR-0521', 'notes': '중복 정리'}], SHA)
        r = m.apply_decisions(r, self.rules, [self.new()], SHA)
        self.assertEqual(r['requirements'][-1]['id'], 'FR-0522')

    def test_duplicate_and_changed_ids_rejected(self):
        r = copy.deepcopy(self.reg)
        r['requirements'][1]['id'] = r['requirements'][0]['id']
        with self.assertRaises(ValueError):
            m.validate(r, self.rules)
        with self.assertRaises(ValueError):
            m.apply_decisions(self.reg, self.rules, [{'action': 'update', 'id': 'FR-0101', 'group': '02'}], SHA)

    def test_failure_is_atomic_and_retry_does_not_duplicate(self):
        original = copy.deepcopy(self.reg)
        with self.assertRaises(ValueError):
            m.apply_decisions(self.reg, self.rules, [self.new(), self.new()], SHA)
        self.assertEqual(original, self.reg)
        applied = m.apply_decisions(self.reg, self.rules, [self.new()], SHA)
        with self.assertRaises(ValueError):
            m.apply_decisions(applied, self.rules, [self.new()], SHA)

    def test_group_99_limit(self):
        self.reg['next_numbers']['FR']['05'] = 99
        r = m.apply_decisions(self.reg, self.rules, [self.new()], SHA)
        self.assertEqual(r['requirements'][-1]['id'], 'FR-0599')
        with self.assertRaises(ValueError):
            m.apply_decisions(r, self.rules, [self.new('next')], SHA)

    def test_direct_registry_removal_and_counter_rollback_rejected(self):
        changed = copy.deepcopy(self.reg)
        changed['requirements'].pop()
        with self.assertRaises(ValueError):
            m.validate_transition(self.reg, changed)
        changed = copy.deepcopy(self.reg)
        changed['next_numbers']['FR']['05'] -= 1
        with self.assertRaises(ValueError):
            m.validate_transition(self.reg, changed)

    def test_review_without_new_function_can_advance_checkpoint(self):
        r = m.apply_decisions(self.reg, self.rules, [{'action': 'acknowledge', 'reason': '기존 기능 내부 수정만 확인'}], SHA)
        self.assertEqual(r['requirements'], self.reg['requirements'])
        self.assertEqual(r['review_history'][-1]['commit'], SHA)

    def test_bad_group_path_and_nonexistent_evidence(self):
        for group in ('00', '99'):
            with self.assertRaises(ValueError):
                m.apply_decisions(self.reg, self.rules, [self.new(group=group)], SHA)
        for path in ('../secret', '/tmp/secret', '.git/config', 'services/../secret'):
            d = self.new()
            d['evidence'][0]['path'] = path
            with self.assertRaises(ValueError):
                m.apply_decisions(self.reg, self.rules, [d], SHA)
        with self.assertRaises(ValueError):
            m.apply_decisions(self.reg, self.rules, [self.new()], SHA, set())

    def test_rules_distinguish_mixed_project_file_and_field_feedback(self):
        self.assertEqual(m.classify('services/backend-api/domain/projects/controller/ProjectController.java', 'GET /project/1/files', self.rules)['group'], '03')
        self.assertEqual(m.classify('services/ai-server/src/ai_eval/proposals.py', 'POST /api/proposals/1/field-feedback', self.rules)['group'], '07')
        self.assertIsNone(m.classify('services/frontend/src/lib/store.js', 'EXPORT unknown', self.rules)['group'])

    def test_static_entrypoints_and_dynamic_warning(self):
        code = 'router = APIRouter(prefix="/api")\n@router.post("/field-feedback")\ndef add(): pass\n@router.get(PATH)\ndef dynamic(): pass\n'
        found, warnings = m.entries('x.py', code)
        self.assertEqual(found, {'POST /api/field-feedback'})
        self.assertTrue(warnings)
        java = '@RequestMapping("/user") public class A { @GetMapping("/me") public void get() {} }'
        self.assertEqual(m.entries('A.java', java)[0], {'GET /user/me'})

    def test_export_formula_injection_and_markdown_escape(self):
        self.reg['requirements'][0]['name'] = '=HYPERLINK("bad")|test\nline'
        with tempfile.TemporaryDirectory() as temp:
            m.export(self.reg, self.rules, temp)
            text = (Path(temp) / 'FR.csv').read_text(encoding='utf-8-sig')
            self.assertIn("'=HYPERLINK", text)
            self.assertIn('\\|test line', (Path(temp) / 'INVENTORY.md').read_text())

    def test_git_added_removed_renamed_and_modified(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def git(*args):
                return subprocess.check_output(['git', '-C', temp, *args], stderr=subprocess.DEVNULL).decode().strip()
            git('init')
            git('config', 'user.name', 'Test')
            git('config', 'user.email', 'test@example.invalid')
            (root / 'services').mkdir()
            (root / 'services/old.py').write_text('@router.get("/old")\ndef old(): pass\n')
            (root / 'services/linked.py').write_text('value = 1\n')
            (root / 'services/rename.py').write_text('@router.get("/same")\ndef same(): pass\n' + '# stable\n' * 30)
            git('add', '.')
            git('commit', '-m', 'base')
            base = git('rev-parse', 'HEAD')
            (root / 'services/old.py').unlink()
            (root / 'services/new.py').write_text('@router.post("/new")\ndef new(): pass\n')
            (root / 'services/linked.py').write_text('value = 2\n')
            git('mv', 'services/rename.py', 'services/renamed.py')
            git('add', '.')
            git('commit', '-m', 'change')
            reg = copy.deepcopy(self.reg)
            reg['reviewed_commit'] = base
            reg['requirements'][0]['evidence'] = [{'path': 'services/linked.py', 'symbol': 'value'}]
            result = m.scan(root, reg, self.rules)
            self.assertEqual(result['impacted'][0]['id'], 'FR-0101')
            self.assertTrue(any(c['signature'] == 'POST /new' for c in result['candidates']))
            self.assertTrue(any(c['signature'] == 'GET /old' for c in result['removed_entrypoints']))
            self.assertTrue(any(c['status'].startswith('R') for c in result['changes']))
            self.assertEqual(result, m.scan(root, reg, self.rules))
            # 등록·기각한 후보는 동일 범위 재스캔에서 다시 제시하지 않는다.
            reg['dismissed_candidates'] = [c['key'] for c in result['candidates']]
            self.assertEqual(m.scan(root, reg, self.rules)['candidates'], [])


if __name__ == '__main__':
    unittest.main()
