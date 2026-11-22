CREATE TABLE persona_avatars (
    avatar_id TEXT PRIMARY KEY,
    gender_code VARCHAR(100) REFERENCES persona_genders (code),
    age_group TEXT NOT NULL,
    voice_pack_id TEXT
);

-- 기존 코드와 표시명을 보존한다. 비활성 행도 새 표준 코드의 중복 생성을 막는다.
INSERT INTO persona_genders (code, name)
SELECT d.code, d.label || '성'
FROM (VALUES ('MALE', '남'), ('FEMALE', '여')) AS d(code, label)
WHERE NOT EXISTS (
    SELECT 1 FROM persona_genders g
    WHERE g.code = d.code OR g.name IN (d.label, d.label || '성')
);

-- 코드 또는 이름으로 식별한 후보가 여러 개이거나, 비활성이거나,
-- 표준 코드와 남녀 표시명이 상충하면 해당 얼굴의 gender_code는 NULL로 둔다.
-- 아바타별 음성팩 매핑은 아직 정의되지 않았다.
INSERT INTO persona_avatars (avatar_id, gender_code, age_group)
SELECT face.avatar_id, (
    SELECT min(g.code) FROM persona_genders g
    WHERE g.code = CASE face.gender_label WHEN '남' THEN 'MALE' ELSE 'FEMALE' END
       OR g.name IN (face.gender_label, face.gender_label || '성')
    HAVING count(*) = 1 AND bool_and(g.is_active)
       AND bool_and(g.code <> CASE face.gender_label WHEN '남' THEN 'FEMALE' ELSE 'MALE' END)
       AND bool_and(CASE face.gender_label WHEN '남' THEN g.name NOT IN ('여', '여성')
                                           ELSE g.name NOT IN ('남', '남성') END)
), face.age_group
FROM (VALUES
    ('m1', '남', '중년'),
    ('m2', '남', '장년'),
    ('m3', '남', '청년'),
    ('m4', '남', '중년'),
    ('m5', '남', '청년'),
    ('m6', '남', '장년'),
    ('m7', '남', '중년'),
    ('m8', '남', '청년'),
    ('f1', '여', '중년'),
    ('f2', '여', '장년'),
    ('f3', '여', '청년'),
    ('f4', '여', '중년'),
    ('f5', '여', '청년'),
    ('f6', '여', '장년'),
    ('f7', '여', '중년'),
    ('f8', '여', '청년')
) AS face(avatar_id, gender_label, age_group);

ALTER TABLE persona_set_members ADD COLUMN avatar_id TEXT REFERENCES persona_avatars (avatar_id);

ALTER TABLE persona_sets ADD COLUMN generation_source_set_id BIGINT REFERENCES persona_sets (persona_set_id);
