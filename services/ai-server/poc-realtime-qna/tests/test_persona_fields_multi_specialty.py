import unittest
from src.ai_eval import be_contract, be_initial_drafts


class PersonaFieldsMultiSpecialtyTest(unittest.TestCase):
    def _base_options(self, new_fields=True):
        if new_fields:
            fields = [
                {'id': '1', 'name': '사업'},
                {'id': '2', 'name': '기술'},
                {'id': '3', 'name': '수행'},
                {'id': '4', 'name': '재무'},
                {'id': '5', 'name': '운영'},
            ]
            specialties = [
                {'id': '101', 'name': '필요성·목적', 'fieldId': '1'},
                {'id': '102', 'name': '목표·성과', 'fieldId': '1'},
                {'id': '301', 'name': '인력·자원', 'fieldId': '3'},
                {'id': '302', 'name': '일정·절차', 'fieldId': '3'},
                {'id': '401', 'name': '사업비 산정', 'fieldId': '4'},
                {'id': '402', 'name': '경제성·효과', 'fieldId': '4'},
                {'id': '501', 'name': '인수·전환', 'fieldId': '5'},
                {'id': '502', 'name': '유지·지원', 'fieldId': '5'},
            ]
        else:
            fields = [
                {'id': '1', 'name': '재무'},
                {'id': '2', 'name': '기술'},
                {'id': '3', 'name': '보안'},
                {'id': '4', 'name': '도메인'},
                {'id': '5', 'name': '운영'},
            ]
            specialties = [
                {'id': '101', 'name': '사업비 산정', 'fieldId': '1'},
                {'id': '201', 'name': '아키텍처', 'fieldId': '2'},
                {'id': '301', 'name': '정보보호 관리', 'fieldId': '3'},
                {'id': '401', 'name': '업무 프로세스', 'fieldId': '4'},
                {'id': '501', 'name': '유지보수', 'fieldId': '5'},
            ]
        return {
            'requiredFields': fields,
            'positions': [{'id': '10', 'name': '실무진'}, {'id': '11', 'name': '대학교수'}],
            'genders': [{'id': '20', 'name': '남성'}, {'id': '21', 'name': '여성'}],
            'affinities': [{'id': '30', 'name': '우호'}, {'id': '31', 'name': '중립'}, {'id': '32', 'name': '공격'}],
            'specialties': specialties,
        }

    def _analysis(self, with_tech=True):
        return {
            'evaluation_items': [
                {'name': '인증·권한 설계', 'description': '보안 및 시스템 인증 요구'},
                {'name': '데이터 이관 검증', 'description': '이관 데이터 무결성 테스트'},
            ] if with_tech else [{'name': '사업 추진 배경', 'description': '배경 설명'}],
            'judges': [
                {'base_role': 'PRF', 'name': '사업 위원', 'specialty': 'LLM이 지어낸 임의 분야'},
                {'base_role': 'TEC', 'name': '기술 위원', 'specialty': '클라우드 아키텍처' if with_tech else '',
                 'focus_topics': ['API 연동'] if with_tech else []},
                {'base_role': 'QSS', 'name': '수행 위원', 'specialty': '임의 수행 분야'},
                {'base_role': 'BIZ', 'name': '재무 위원', 'specialty': '임의 재무 분야'},
                {'base_role': 'OPS', 'name': '운영 위원', 'specialty': '임의 운영 분야'},
            ],
        }

    def test_new_five_fields_strictly_use_fixed_ids_and_rfp_tech_refs(self):
        options = self._base_options(new_fields=True)
        bundle = be_initial_drafts.build_drafts_bundle(self._analysis(with_tech=True), options)
        tech = bundle['technologySpecialties']
        personas = bundle['personas']

        self.assertEqual(len(personas), 5)
        self.assertGreaterEqual(len(tech), 2)
        self.assertEqual(tech[0]['name'], '인증·권한 설계')

        valid_by_field = {}
        for s in options['specialties']:
            valid_by_field.setdefault(s['fieldId'], set()).add(s['id'])

        tech_refs = {t['ref'] for t in tech}
        for p in personas:
            if p['fieldId'] == '2':
                self.assertEqual(p['specialtyIds'], [])
                self.assertTrue(len(p['technologySpecialtyRefs']) >= 1)
                self.assertTrue(set(p['technologySpecialtyRefs']).issubset(tech_refs))
            else:
                self.assertEqual(p['technologySpecialtyRefs'], [])
                self.assertTrue(len(p['specialtyIds']) >= 1)
                self.assertTrue(set(p['specialtyIds']).issubset(valid_by_field[p['fieldId']]))

        errors = be_contract.validate('registerInitialPersonaSetRequest', {
            'jobId': 'job-1',
            'technologySpecialties': tech,
            'personas': personas,
        })
        self.assertEqual(errors, [])

    def test_rfp_without_tech_requirements_falls_back_to_default_tech_specialty(self):
        bundle = be_initial_drafts.build_drafts_bundle(self._analysis(with_tech=False), self._base_options(new_fields=True))
        self.assertEqual(bundle['technologySpecialties'], [{'ref': 'tech-1', 'name': '기술 요구 검토'}])
        tech_persona = next(p for p in bundle['personas'] if p['fieldId'] == '2')
        self.assertEqual(tech_persona['technologySpecialtyRefs'], ['tech-1'])

    def test_legacy_security_domain_request_still_succeeds(self):
        bundle = be_initial_drafts.build_drafts_bundle(self._analysis(with_tech=True), self._base_options(new_fields=False))
        self.assertEqual(len(bundle['personas']), 5)
        for p in bundle['personas']:
            if p['fieldId'] != '2':
                self.assertEqual(len(p['specialtyIds']), 1)


if __name__ == '__main__':
    unittest.main()
