-- 최초 구성과 별도 구성이 같은 분야를 사용해도 참여 위원 ID는 서로 다르다.
INSERT INTO persona_positions(code, name) VALUES ('SESSION_TEST', '심사위원');
INSERT INTO persona_genders(code, name) VALUES ('SESSION_TEST', '미지정');
INSERT INTO persona_affinities(code, name) VALUES ('SESSION_TEST', '중립');

INSERT INTO persona_sets(project_id) VALUES (1), (2);
UPDATE projects p SET initial_persona_set_id = s.persona_set_id
FROM persona_sets s WHERE p.id = s.project_id AND p.id IN (1, 2);
INSERT INTO persona_sets(project_id) VALUES (1);

INSERT INTO personas(project_id, name, persona_position_id, persona_field_id, persona_gender_id,
                     persona_affinity_id, prompt)
SELECT s.project_id, '위원-' || s.persona_set_id || '-' || f.code, pos.persona_position_id,
       f.persona_field_id, g.persona_gender_id, a.persona_affinity_id, '질문을 생성하세요.'
FROM persona_sets s CROSS JOIN persona_fields f CROSS JOIN persona_positions pos
CROSS JOIN persona_genders g CROSS JOIN persona_affinities a
WHERE s.project_id IN (1, 2) AND f.required_for_initial AND pos.code = 'SESSION_TEST'
  AND g.code = 'SESSION_TEST' AND a.code = 'SESSION_TEST';

INSERT INTO persona_set_members(persona_set_id, persona_id, display_order)
SELECT s.persona_set_id, p.persona_id,
       row_number() OVER (PARTITION BY s.persona_set_id ORDER BY p.persona_id) - 1
FROM persona_sets s JOIN personas p ON p.project_id = s.project_id
JOIN persona_fields f USING (persona_field_id)
WHERE p.name = '위원-' || s.persona_set_id || '-' || f.code;

INSERT INTO persona_generation_jobs(persona_set_id, status, dispatch_attempts, completed_at, base_prompt_version)
SELECT persona_set_id, 'SUCCEEDED', 1, now(), 'v1' FROM persona_sets WHERE project_id IN (1, 2);
