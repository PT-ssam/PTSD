BEGIN;

-- 신규 부서의 미지정 직책을 자동 생성한다. 회사용 미지정 부서는 007의 트리거가 처리한다.
CREATE FUNCTION create_department_unassigned_position() RETURNS trigger LANGUAGE plpgsql AS '
BEGIN
    INSERT INTO job_positions (department_id, name) VALUES (NEW.id, NULL)
    ON CONFLICT (department_id, name) DO NOTHING;
    RETURN NEW;
END;
';

CREATE TRIGGER departments_create_unassigned_position
AFTER INSERT ON departments FOR EACH ROW WHEN (NEW.name IS NOT NULL)
EXECUTE FUNCTION create_department_unassigned_position();

-- 기존 부서에서도 직책을 생략할 수 있게 미지정 직책을 채운다.
INSERT INTO job_positions (department_id, name)
SELECT id, NULL FROM departments WHERE name IS NOT NULL
ON CONFLICT (department_id, name) DO NOTHING;

COMMIT;
