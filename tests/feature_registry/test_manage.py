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

    def test_file_change_dismiss_is_limited_to_that_file_revision(self):
        """한 번 제외한 파일도 이후 수정은 다시 검토하고, 무관한 커밋에는 재표시하지 않는다."""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            def git(*args):
                return subprocess.check_output(['git', '-C', temp, *args], stderr=subprocess.DEVNULL).decode().strip()
            def commit(message):
                git('add', '.')
                git('commit', '-m', message)
                return git('rev-parse', 'HEAD')
            git('init')
            git('config', 'user.name', 'Test')
            git('config', 'user.email', 'test@example.invalid')
            (root / 'services').mkdir()
            target = root / 'services/unmapped.py'
            target.write_text('value = 0\n')
            base = commit('base')
            reg = copy.deepcopy(self.reg)
            reg['reviewed_commit'] = base
            def file_candidates():
                return [c for c in m.scan(root, reg, self.rules)['candidates']
                        if c['path'] == 'services/unmapped.py']

            target.write_text('value = 1\n')
            first_revision = commit('first change')
            first = file_candidates()[0]
            self.assertEqual(first['signature'], 'FILE_CHANGE')
            self.assertEqual(first['file_revision'], first_revision)
            self.assertIn(first['key'], m.report_markdown(m.scan(root, reg, self.rules)))
            # 실제 apply 결정을 거쳐 제외 기록을 저장하는 경로까지 확인한다.
            reg = m.apply_decisions(reg, self.rules,
                [{'action': 'dismiss', 'key': first['key'], 'reason': '이번 내부 처리 변경만 제외'}], first_revision)
            self.assertEqual(file_candidates(), [])
            self.assertEqual(file_candidates(), [])  # 같은 변경 재실행은 제외 유지

            (root / 'services/other.py').write_text('other = 1\n')
            commit('unrelated file')
            self.assertEqual(file_candidates(), [])  # 무관한 커밋으로 HEAD가 바뀌어도 재표시하지 않음

            target.write_text('value = 2\n')
            second_revision = commit('same file changed later')
            second = file_candidates()[0]
            self.assertNotEqual(second['key'], first['key'])
            self.assertEqual(second['file_revision'], second_revision)
            self.assertIn(second['key'], m.report_markdown(m.scan(root, reg, self.rules)))
            reg = m.apply_decisions(reg, self.rules,
                [{'action': 'dismiss', 'key': second['key'], 'reason': '두 번째 변경도 기능 추가 아님'}], second_revision)
            self.assertEqual(file_candidates(), [])

            # 과거에 제외한 내용으로 되돌린 경우도 새로운 변경이므로 다시 검토한다.
            target.write_text('value = 1\n')
            revert_revision = commit('return to previously dismissed content')
            reverted = file_candidates()[0]
            self.assertNotIn(reverted['key'], {first['key'], second['key']})
            self.assertEqual(reverted['file_revision'], revert_revision)
            # 검토 기준 커밋을 전진시킨 뒤 같은 파일을 수정해도 다시 감지한다.
            reg['reviewed_commit'] = revert_revision
            self.assertEqual(file_candidates(), [])
            target.write_text('value = 3\n')
            commit('change after checkpoint')
            self.assertEqual(len(file_candidates()), 1)

    def test_legacy_file_dismiss_does_not_hide_new_revision(self):
        """구버전 제외 키가 남아 있어도 새 변경 후보를 조용히 숨기지 않는다."""
        old_key = 'code.' + m.hashlib.sha256(b'services/unmapped.py\0FILE_CHANGE').hexdigest()[:24]
        new = m.candidate('services/unmapped.py', 'FILE_CHANGE', self.rules, file_revision=SHA)
        self.assertNotEqual(old_key, new['key'])
        with self.assertRaises(ValueError):
            m.candidate('services/unmapped.py', 'FILE_CHANGE', self.rules)

    def test_api_candidate_key_is_unchanged_by_file_revision(self):
        """이번 수정 대상이 아닌 API 후보 키와 기존 관리 번호는 변경하지 않는다."""
        old = 'code.' + m.hashlib.sha256(b'services/api.py\0POST /example').hexdigest()[:24]
        self.assertEqual(m.candidate('services/api.py', 'POST /example', self.rules)['key'], old)


if __name__ == '__main__':
    unittest.main()
