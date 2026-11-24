-- PT쌤 계약 v1.1 추가분 — `ai` 스키마 신규 테이블 5개 + 폴백 1개 (06 D12·D38, 2026-11-23 동결)
-- BE 마이그레이션 030-create-ai-vectors.sql(02 4.2)에 이어서 넣는다. 소유: BE 마이그레이션, 읽기/쓰기: AI(ai_worker).
-- PoC SQLite 대응(src/ai_eval/doc_store.py): lab_document_units / lab_document_images / lab_document_summaries /
--                                          lab_question_stats / lab_field_questions — 컬럼 이름·의미 동일.
-- 코드 경계: src/ai_eval/interfaces.py DocStore(메서드 13개), PTSSAM_DOC_STORE=postgres.

CREATE SCHEMA IF NOT EXISTS ai;

-- 원문: 파싱된 텍스트 단위(쪽·슬라이드·문단). 파일 교체 시 file_id 단위로 지우고 다시 넣는다.
CREATE TABLE IF NOT EXISTS ai.document_units (
    project_id  BIGINT  NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    file_id     BIGINT  NOT NULL REFERENCES project_files (id) ON DELETE CASCADE,
    kind        project_file_type NOT NULL,          -- RFP | PROPOSAL | EXPECTED_QA | ADDITIONAL
    seq         INTEGER NOT NULL CHECK (seq >= 1),
    locator     TEXT    NOT NULL,                    -- page:12 / slide:3 / section:1:paragraph:4
    section     TEXT,
    page_no     INTEGER,
    text        TEXT    NOT NULL,
    PRIMARY KEY (project_id, file_id, seq)
);

-- 이미지: 추출 그림 1장 = 1행. 바이트는 S3(stored_path), 요약 JSON은 일반 API 호출(비전) 결과.
CREATE TABLE IF NOT EXISTS ai.document_images (
    project_id   BIGINT NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    file_id      BIGINT NOT NULL REFERENCES project_files (id) ON DELETE CASCADE,
    kind         project_file_type NOT NULL,
    locator      TEXT   NOT NULL,                    -- page:12:image:1 / slide:3:image:2 / image:4
    page_no      INTEGER,
    sha256       CHAR(64) NOT NULL,
    mime         VARCHAR(64),
    width        INTEGER,
    height       INTEGER,
    bytes        INTEGER,
    stored_path  TEXT,                               -- projects/{p}/files/{f}/images/{sha256}.{ext}
    summary      JSONB,                              -- {kind, title, summary, numbers[], text_in_image, useful}
    model        VARCHAR(64),
    status       VARCHAR(16) NOT NULL DEFAULT 'OK' CHECK (status IN ('OK', 'SKIPPED', 'NO_VISION', 'ERROR')),
    PRIMARY KEY (project_id, file_id, locator)
);

-- 요약: RFP / PROPOSAL 요약 JSON(프로젝트·종류당 1행).
CREATE TABLE IF NOT EXISTS ai.document_summaries (
    project_id  BIGINT NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    kind        project_file_type NOT NULL,
    file_id     BIGINT REFERENCES project_files (id) ON DELETE SET NULL,
    summary     JSONB  NOT NULL,                     -- {title, overview, key_points[], numbers[], evaluation_criteria[], risks[]}
    model       VARCHAR(64),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (project_id, kind)
);

-- 질문 세트 누적 지표 = 변하는 컬럼의 정본(현재 우선순위·판정 유무·신뢰도·사용자 지수, D38-2).
-- 신뢰도 = 1 − 0.5·exp(−field_hits/2), 사용자 지수 = (incomplete + 0.6·hold)/(asked + 1) — 계산은 AI 코드(question_set.py).
CREATE TABLE IF NOT EXISTS ai.question_stats (
    project_id     BIGINT NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    question_ref   UUID   NOT NULL,                  -- = BE questions.ai_question_ref
    question_text  TEXT   NOT NULL DEFAULT '',
    asked          INTEGER NOT NULL DEFAULT 0,
    complete       INTEGER NOT NULL DEFAULT 0,
    incomplete     INTEGER NOT NULL DEFAULT 0,
    hold           INTEGER NOT NULL DEFAULT 0,
    field_hits     INTEGER NOT NULL DEFAULT 0,
    last_status    VARCHAR(16) CHECK (last_status IN ('complete', 'incomplete', 'hold', 'unclassified')),
    last_session_id BIGINT REFERENCES sessions (id) ON DELETE SET NULL,
    updated_at     TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (project_id, question_ref)
);

-- 현장 피드백: 실제 심사에서 나온 질문 원문과 매칭된 질문(코사인 ≥ 0.80이면 matched_question_ref).
CREATE TABLE IF NOT EXISTS ai.field_questions (
    id                    BIGSERIAL PRIMARY KEY,
    project_id            BIGINT NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
    text                  TEXT   NOT NULL,
    matched_question_ref  UUID,
    score                 REAL,
    source                VARCHAR(128),
    created_at            TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS field_questions_project_idx ON ai.field_questions (project_id);

-- 폴백(02 5.4): BE가 questions.ai_question_ref / meta 2컬럼을 못 받을 때만 사용. 콜백은 문자열 질문만 보내고
-- 객체 전체를 여기 둔다. 실시간 동작은 AI 키(question_ref)로 하므로 시연 영향 없음.
CREATE TABLE IF NOT EXISTS ai.question_meta (
    persona_id     BIGINT NOT NULL REFERENCES personas (persona_id) ON DELETE CASCADE,
    text_sha256    CHAR(64) NOT NULL,
    question_ref   UUID   NOT NULL UNIQUE,
    question       JSONB  NOT NULL,                  -- contracts/be_ai_v1_1.json#/$defs/generatedQuestion
    created_at     TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (persona_id, text_sha256)
);

-- BE questions 2컬럼(06 통합 (c), 02 5.4 권장안)
ALTER TABLE questions ADD COLUMN IF NOT EXISTS ai_question_ref UUID UNIQUE;
ALTER TABLE questions ADD COLUMN IF NOT EXISTS meta JSONB;     -- contracts/be_ai_v1_1.json#/$defs/questionMeta

-- 권한(계정명은 인프라가 정함)
-- GRANT SELECT, INSERT, UPDATE, DELETE ON ai.document_units, ai.document_images, ai.document_summaries,
--       ai.question_stats, ai.field_questions, ai.question_meta TO ai_worker;
-- GRANT USAGE, SELECT ON SEQUENCE ai.field_questions_id_seq TO ai_worker;
