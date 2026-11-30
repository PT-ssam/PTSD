-- PT쌤 AI 저장소 스키마 (`ai`) — 마이그레이션 037. 036(public.project_file_chunks) 다음 번호.
-- 생성: poc-realtime-qna/tools/gen_pg_schema.py (손으로 고치지 말고 저장소 DDL을 고친 뒤 다시 생성한다).
-- 멱등: 여러 번 돌려도 된다(CREATE … IF NOT EXISTS). BE는 public, AI는 ai 스키마만 쓴다.
-- AI 서비스는 PTSSAM_DB_BACKEND=postgres + PTSSAM_PG_DSN 으로 이 테이블을 쓴다.
--   PTSSAM_PG_ENSURE_SCHEMA=1(기본)이면 AI가 처음 연결할 때 이 파일을 스스로 적용한다.
-- 시간 컬럼은 SQLite 저장소와 같은 TEXT(UTC 'YYYY-MM-DD HH:MM:SS' 또는 ISO 문자열)다. JSON은 *_json TEXT.
-- rowid 컬럼: SQLite 의 ORDER BY rowid(넣은 순서)를 그대로 쓰려고 둔 숨은 순번(코드의 SELECT * 결과에서는 빠진다).
-- ai.document_chunks 는 만들지 않는다(근거 청크는 BE public.project_file_chunks, PTSSAM_EVIDENCE_SOURCE=be).
--   문서 작업 청크 목록(document_jobs.py)은 ai.document_job_chunks 로 이름을 바꿔 둔다.

CREATE SCHEMA IF NOT EXISTS ai;

CREATE TABLE IF NOT EXISTS ai.ai_be_document_jobs (
    job_id text NOT NULL,
    project_id text NOT NULL,
    body_sha256 text NOT NULL,
    body_json text NOT NULL,
    status text NOT NULL,
    error_code text,
    poc_project_id text,
    persona_set_id text,
    callback_status text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT ai_be_document_jobs_pkey PRIMARY KEY (job_id)
);

CREATE TABLE IF NOT EXISTS ai.ai_be_draft_jobs (
    job_id text NOT NULL,
    project_id text NOT NULL,
    body_sha256 text NOT NULL,
    body_json text NOT NULL,
    status text NOT NULL,
    error_code text,
    personas_json text,
    poc_project_id text,
    callback_status text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT ai_be_draft_jobs_pkey PRIMARY KEY (job_id)
);

CREATE TABLE IF NOT EXISTS ai.ai_be_evaluation_jobs (
    job_id text NOT NULL,
    attempt_no bigint NOT NULL,
    body_sha text NOT NULL,
    body_json text NOT NULL,
    session_id text NOT NULL,
    status text NOT NULL,
    started_at text,
    heartbeat_at text,
    progress_done bigint DEFAULT 0 NOT NULL,
    progress_total bigint DEFAULT 0 NOT NULL,
    error_code text,
    result_json text,
    callback_status text,
    self_started bigint DEFAULT 0 NOT NULL,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT ai_be_evaluation_jobs_pkey PRIMARY KEY (job_id)
);

CREATE TABLE IF NOT EXISTS ai.ai_be_persona_jobs (
    job_id text NOT NULL,
    attempt_no bigint NOT NULL,
    body_sha256 text NOT NULL,
    body_json text NOT NULL,
    status text NOT NULL,
    error_code text,
    result_json text,
    callback_status text,
    created_at text NOT NULL,
    updated_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT ai_be_persona_jobs_pkey PRIMARY KEY (job_id, attempt_no)
);

CREATE TABLE IF NOT EXISTS ai.ai_be_persona_questions (
    question_id text NOT NULL,
    project_id text NOT NULL,
    be_persona_id text NOT NULL,
    job_id text NOT NULL,
    question_json text NOT NULL,
    created_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT ai_be_persona_questions_pkey PRIMARY KEY (question_id)
);
CREATE INDEX IF NOT EXISTS ai_be_persona_questions_job ON ai.ai_be_persona_questions USING btree (job_id, be_persona_id);

CREATE TABLE IF NOT EXISTS ai.ai_be_personas (
    be_persona_id text NOT NULL,
    project_id text NOT NULL,
    judge_key text NOT NULL,
    field_code text,
    voice text,
    updated_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT ai_be_personas_pkey PRIMARY KEY (be_persona_id)
);

CREATE TABLE IF NOT EXISTS ai.ai_be_projects (
    be_project_id text NOT NULL,
    project_id text NOT NULL,
    file_map text DEFAULT '{}'::text NOT NULL,
    updated_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT ai_be_projects_pkey PRIMARY KEY (be_project_id)
);

CREATE TABLE IF NOT EXISTS ai.ai_be_questions (
    question_ref text NOT NULL,
    project_id text NOT NULL,
    question_id text NOT NULL,
    be_persona_id text,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT ai_be_questions_pkey PRIMARY KEY (question_ref)
);

CREATE TABLE IF NOT EXISTS ai.ai_be_sessions (
    be_session_id text NOT NULL,
    round_id text NOT NULL,
    project_id text NOT NULL,
    mode text,
    ended_at text,
    updated_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT ai_be_sessions_pkey PRIMARY KEY (be_session_id)
);

CREATE TABLE IF NOT EXISTS ai.ai_question_meta (
    persona_id text NOT NULL,
    text_sha256 text NOT NULL,
    question_ref text NOT NULL,
    question_json text NOT NULL,
    created_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT ai_question_meta_pkey PRIMARY KEY (persona_id, text_sha256),
    CONSTRAINT ai_question_meta_question_ref_key UNIQUE (question_ref)
);

CREATE TABLE IF NOT EXISTS ai.document_job_chunks (
    job_id text NOT NULL,
    project_id text NOT NULL,
    file_id text NOT NULL,
    file_type text NOT NULL,
    element_id text NOT NULL,
    chunk_index bigint NOT NULL,
    char_start bigint NOT NULL,
    char_end bigint NOT NULL,
    namespace text NOT NULL,
    vector_id text NOT NULL,
    text_preview text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT document_job_chunks_pkey PRIMARY KEY (job_id, file_id, element_id, chunk_index)
);

CREATE TABLE IF NOT EXISTS ai.document_jobs (
    job_id text NOT NULL,
    project_id text NOT NULL,
    request_json text NOT NULL,
    request_sha256 text NOT NULL,
    status text NOT NULL,
    error_code text,
    error_message text,
    retryable bigint DEFAULT 0 NOT NULL,
    result_json text,
    callback_status text,
    callback_attempts bigint DEFAULT 0 NOT NULL,
    callback_last_error text,
    created_at text NOT NULL,
    started_at text,
    finished_at text,
    updated_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT document_jobs_pkey PRIMARY KEY (job_id)
);
CREATE INDEX IF NOT EXISTS ix_document_jobs_status ON ai.document_jobs USING btree (status);

CREATE TABLE IF NOT EXISTS ai.idempotency_requests (
    idempotency_key text NOT NULL,
    report_id text NOT NULL,
    question_id text NOT NULL,
    request_sha256 text NOT NULL,
    response_json text NOT NULL,
    created_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT idempotency_requests_pkey PRIMARY KEY (idempotency_key)
);

CREATE TABLE IF NOT EXISTS ai.item_reports (
    report_id text NOT NULL,
    question_id text NOT NULL,
    criterion_key text NOT NULL,
    item_score double precision NOT NULL,
    report_ready bigint NOT NULL,
    requires_human_review bigint NOT NULL,
    model_runs_json text DEFAULT '[]'::text NOT NULL,
    idempotency_key text NOT NULL,
    created_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT item_reports_pkey PRIMARY KEY (report_id, question_id),
    CONSTRAINT item_reports_idempotency_key_key UNIQUE (idempotency_key),
    CONSTRAINT item_reports_item_score_check CHECK (((item_score >= (0)::double precision) AND (item_score <= (100)::double precision))),
    CONSTRAINT item_reports_report_ready_check CHECK ((report_ready = ANY (ARRAY[(0)::bigint, (1)::bigint]))),
    CONSTRAINT item_reports_requires_human_review_check CHECK ((requires_human_review = ANY (ARRAY[(0)::bigint, (1)::bigint])))
);

CREATE TABLE IF NOT EXISTS ai.item_feedback (
    report_id text NOT NULL,
    question_id text NOT NULL,
    judge_id text NOT NULL,
    role text NOT NULL,
    feedback text NOT NULL,
    claims_json text DEFAULT '[]'::text NOT NULL,
    evidence_refs_json text DEFAULT '[]'::text NOT NULL,
    audit_status text NOT NULL,
    audit_reason text,
    revision_count bigint NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT item_feedback_pkey PRIMARY KEY (report_id, question_id, judge_id),
    CONSTRAINT item_feedback_report_id_question_id_fkey FOREIGN KEY (report_id, question_id) REFERENCES ai.item_reports(report_id, question_id) ON DELETE CASCADE,
    CONSTRAINT item_feedback_audit_status_check CHECK ((audit_status = ANY (ARRAY['PENDING'::text, 'PASS'::text, 'REWRITE'::text, 'HUMAN_REVIEW'::text]))),
    CONSTRAINT item_feedback_check CHECK (((audit_status <> 'REWRITE'::text) OR (revision_count < 2))),
    CONSTRAINT item_feedback_revision_count_check CHECK (((revision_count >= 0) AND (revision_count <= 2)))
);

CREATE TABLE IF NOT EXISTS ai.item_scores (
    report_id text NOT NULL,
    question_id text NOT NULL,
    judge_id text NOT NULL,
    score bigint NOT NULL,
    role text NOT NULL,
    is_domain_expert bigint NOT NULL,
    excluded_from_mean bigint NOT NULL,
    exclusion_reason text,
    rationale text NOT NULL,
    evidence_refs_json text DEFAULT '[]'::text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT item_scores_pkey PRIMARY KEY (report_id, question_id, judge_id),
    CONSTRAINT item_scores_report_id_question_id_fkey FOREIGN KEY (report_id, question_id) REFERENCES ai.item_reports(report_id, question_id) ON DELETE CASCADE,
    CONSTRAINT item_scores_excluded_from_mean_check CHECK ((excluded_from_mean = ANY (ARRAY[(0)::bigint, (1)::bigint]))),
    CONSTRAINT item_scores_is_domain_expert_check CHECK ((is_domain_expert = ANY (ARRAY[(0)::bigint, (1)::bigint]))),
    CONSTRAINT item_scores_score_check CHECK (((score >= 0) AND (score <= 100)))
);

CREATE TABLE IF NOT EXISTS ai.lab_ai_logs (
    id bigint GENERATED BY DEFAULT AS IDENTITY,
    created_at text NOT NULL,
    task text,
    model text,
    schema_name text,
    prompt_version text,
    status text NOT NULL,
    error text,
    latency_ms bigint,
    retry_count bigint,
    input_tokens bigint,
    output_tokens bigint,
    reasoning_effort text,
    user_id text,
    project_id text,
    round_id text,
    turn_id text,
    purpose text,
    system_prompt text,
    request_json text,
    response_json text,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_ai_logs_pkey PRIMARY KEY (id),
    CONSTRAINT lab_ai_logs_status_check CHECK ((status = ANY (ARRAY['OK'::text, 'ERROR'::text])))
);
CREATE INDEX IF NOT EXISTS lab_ai_logs_created ON ai.lab_ai_logs USING btree (created_at);
CREATE INDEX IF NOT EXISTS lab_ai_logs_project ON ai.lab_ai_logs USING btree (project_id, id);
CREATE INDEX IF NOT EXISTS lab_ai_logs_round ON ai.lab_ai_logs USING btree (round_id, id);
CREATE INDEX IF NOT EXISTS lab_ai_logs_task ON ai.lab_ai_logs USING btree (task, id);

CREATE TABLE IF NOT EXISTS ai.lab_app_logs (
    id bigint GENERATED BY DEFAULT AS IDENTITY,
    created_at text NOT NULL,
    level text NOT NULL,
    levelno bigint NOT NULL,
    logger text,
    message text,
    exc_text text,
    user_id text,
    project_id text,
    round_id text,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_app_logs_pkey PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS lab_app_logs_created ON ai.lab_app_logs USING btree (created_at);
CREATE INDEX IF NOT EXISTS lab_app_logs_level ON ai.lab_app_logs USING btree (levelno, id);

CREATE TABLE IF NOT EXISTS ai.lab_users (
    id text NOT NULL,
    email text NOT NULL,
    password_hash text NOT NULL,
    created_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    role text DEFAULT 'USER'::text NOT NULL,
    is_active bigint DEFAULT 1 NOT NULL,
    last_login_at text,
    name text,
    dept text,
    title text,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_users_pkey PRIMARY KEY (id),
    CONSTRAINT lab_users_email_key UNIQUE (email),
    CONSTRAINT lab_users_is_active_check CHECK ((is_active = ANY (ARRAY[(0)::bigint, (1)::bigint]))),
    CONSTRAINT lab_users_role_check CHECK ((role = ANY (ARRAY['USER'::text, 'REVIEWER'::text, 'ADMIN'::text])))
);

CREATE TABLE IF NOT EXISTS ai.lab_auth_sessions (
    token_hash text NOT NULL,
    user_id text NOT NULL,
    expires_at bigint NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_auth_sessions_pkey PRIMARY KEY (token_hash),
    CONSTRAINT lab_auth_sessions_user_id_fkey FOREIGN KEY (user_id) REFERENCES ai.lab_users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS ai.lab_document_images (
    project_id text NOT NULL,
    file_id text NOT NULL,
    kind text NOT NULL,
    locator text NOT NULL,
    page_no bigint,
    sha256 text NOT NULL,
    mime text,
    width bigint,
    height bigint,
    bytes bigint,
    stored_path text,
    summary_json text,
    model text,
    status text DEFAULT 'OK'::text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_document_images_pkey PRIMARY KEY (project_id, file_id, locator)
);

CREATE TABLE IF NOT EXISTS ai.lab_document_summaries (
    project_id text NOT NULL,
    kind text NOT NULL,
    file_id text,
    summary_json text NOT NULL,
    model text,
    updated_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_document_summaries_pkey PRIMARY KEY (project_id, kind)
);

CREATE TABLE IF NOT EXISTS ai.lab_document_units (
    project_id text NOT NULL,
    file_id text NOT NULL,
    kind text NOT NULL,
    seq bigint NOT NULL,
    locator text NOT NULL,
    section text,
    page_no bigint,
    text text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_document_units_pkey PRIMARY KEY (project_id, file_id, seq)
);

CREATE TABLE IF NOT EXISTS ai.lab_field_questions (
    id bigint GENERATED BY DEFAULT AS IDENTITY,
    project_id text NOT NULL,
    text text NOT NULL,
    matched_question_id text,
    score double precision,
    source text,
    created_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_field_questions_pkey PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS lab_field_questions_project ON ai.lab_field_questions USING btree (project_id);

CREATE TABLE IF NOT EXISTS ai.lab_flow_steps (
    id bigint GENERATED BY DEFAULT AS IDENTITY,
    created_at text NOT NULL,
    flow text NOT NULL,
    kind text NOT NULL,
    step text NOT NULL,
    status text NOT NULL,
    latency_ms bigint,
    input_json text,
    output_json text,
    error text,
    user_id text,
    project_id text,
    round_id text,
    turn_id text,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_flow_steps_pkey PRIMARY KEY (id),
    CONSTRAINT lab_flow_steps_status_check CHECK ((status = ANY (ARRAY['OK'::text, 'ERROR'::text])))
);
CREATE INDEX IF NOT EXISTS lab_flow_steps_created ON ai.lab_flow_steps USING btree (created_at);
CREATE INDEX IF NOT EXISTS lab_flow_steps_project ON ai.lab_flow_steps USING btree (project_id, id);
CREATE INDEX IF NOT EXISTS lab_flow_steps_round ON ai.lab_flow_steps USING btree (round_id, id);
CREATE INDEX IF NOT EXISTS lab_flow_steps_voice ON ai.lab_flow_steps USING btree (flow, user_id, created_at);

CREATE TABLE IF NOT EXISTS ai.lab_jobs (
    id text NOT NULL,
    kind text NOT NULL,
    payload_json text NOT NULL,
    dedupe_key text,
    status text NOT NULL,
    attempts bigint DEFAULT 0 NOT NULL,
    max_attempts bigint NOT NULL,
    worker_id text,
    lease_until double precision,
    error text,
    created_at double precision NOT NULL,
    updated_at double precision NOT NULL,
    started_at double precision,
    finished_at double precision,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT lab_jobs_dedupe_key_key UNIQUE (dedupe_key)
);
CREATE INDEX IF NOT EXISTS lab_jobs_status ON ai.lab_jobs USING btree (status, created_at);

CREATE TABLE IF NOT EXISTS ai.lab_judge_panels (
    id text NOT NULL,
    owner_id text NOT NULL,
    project_id text NOT NULL,
    kind text NOT NULL,
    mode text,
    name text,
    source text,
    panel_json text NOT NULL,
    at_ms bigint NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_judge_panels_pkey PRIMARY KEY (id),
    CONSTRAINT lab_judge_panels_kind_check CHECK ((kind = ANY (ARRAY['prep'::text, 'history'::text])))
);
CREATE INDEX IF NOT EXISTS lab_judge_panels_owner ON ai.lab_judge_panels USING btree (owner_id, project_id, kind, at_ms);
CREATE UNIQUE INDEX IF NOT EXISTS lab_judge_panels_prep ON ai.lab_judge_panels USING btree (owner_id, project_id) WHERE (kind = 'prep'::text);

CREATE TABLE IF NOT EXISTS ai.lab_judge_presets (
    id text NOT NULL,
    owner_id text NOT NULL,
    owner_name text NOT NULL,
    name text NOT NULL,
    project_name text DEFAULT ''::text NOT NULL,
    panel_json text NOT NULL,
    at_ms bigint NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_judge_presets_pkey PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS lab_judge_presets_at ON ai.lab_judge_presets USING btree (at_ms DESC);

CREATE TABLE IF NOT EXISTS ai.lab_login_attempts (
    attempt_key text NOT NULL,
    failures bigint NOT NULL,
    expires_at bigint NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_login_attempts_pkey PRIMARY KEY (attempt_key)
);

CREATE TABLE IF NOT EXISTS ai.lab_practice_quiz (
    project_id text NOT NULL,
    section_key text NOT NULL,
    analyzed_at text,
    generator text,
    items_json text NOT NULL,
    sources_json text NOT NULL,
    created_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_practice_quiz_pkey PRIMARY KEY (project_id, section_key)
);

CREATE TABLE IF NOT EXISTS ai.lab_practice_scores (
    owner_id text NOT NULL,
    project_id text NOT NULL,
    section_key text NOT NULL,
    best_score bigint DEFAULT 0 NOT NULL,
    best_correct bigint DEFAULT 0 NOT NULL,
    best_total bigint DEFAULT 0 NOT NULL,
    best_combo bigint DEFAULT 0 NOT NULL,
    plays bigint DEFAULT 0 NOT NULL,
    updated_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_practice_scores_pkey PRIMARY KEY (owner_id, project_id, section_key)
);

CREATE TABLE IF NOT EXISTS ai.lab_projects (
    id text NOT NULL,
    title text NOT NULL,
    created_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    updated_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    deleted_at text,
    owner_id text,
    presentation_date text,
    status text DEFAULT 'READY'::text NOT NULL,
    progress bigint DEFAULT 0,
    stage text,
    error text,
    analysis_json text,
    analysis_started_at text,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_projects_pkey PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS ai.lab_project_files (
    id text NOT NULL,
    project_id text NOT NULL,
    kind text NOT NULL,
    filename text NOT NULL,
    size bigint NOT NULL,
    pages bigint,
    stored_path text NOT NULL,
    created_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_project_files_pkey PRIMARY KEY (id),
    CONSTRAINT lab_project_files_project_id_fkey FOREIGN KEY (project_id) REFERENCES ai.lab_projects(id),
    CONSTRAINT lab_project_files_kind_check CHECK ((kind = ANY (ARRAY['RFP'::text, 'PROPOSAL'::text, 'EXPECTED_QA'::text, 'PRESENTATION'::text])))
);
CREATE INDEX IF NOT EXISTS lab_project_files_project ON ai.lab_project_files USING btree (project_id, kind);

CREATE TABLE IF NOT EXISTS ai.lab_question_feedback (
    owner_id text NOT NULL,
    project_id text NOT NULL,
    question_key text NOT NULL,
    rating text,
    reason text,
    bookmarked bigint DEFAULT 0 NOT NULL,
    bookmarked_at text,
    title text,
    round_id text,
    question_no bigint,
    snapshot_json text,
    updated_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_question_feedback_pkey PRIMARY KEY (owner_id, project_id, question_key),
    CONSTRAINT lab_question_feedback_rating_check CHECK (((rating IS NULL) OR (rating = ANY (ARRAY['up'::text, 'down'::text]))))
);

CREATE TABLE IF NOT EXISTS ai.lab_question_stats (
    project_id text NOT NULL,
    question_id text NOT NULL,
    question_text text DEFAULT ''::text NOT NULL,
    asked bigint DEFAULT 0 NOT NULL,
    complete bigint DEFAULT 0 NOT NULL,
    incomplete bigint DEFAULT 0 NOT NULL,
    hold bigint DEFAULT 0 NOT NULL,
    field_hits bigint DEFAULT 0 NOT NULL,
    last_status text,
    last_round_id text,
    updated_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_question_stats_pkey PRIMARY KEY (project_id, question_id)
);

CREATE TABLE IF NOT EXISTS ai.lab_sessions (
    id text NOT NULL,
    project_id text,
    state_json text NOT NULL,
    created_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    updated_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    owner_id text,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_sessions_pkey PRIMARY KEY (id),
    CONSTRAINT lab_sessions_project_id_fkey FOREIGN KEY (project_id) REFERENCES ai.lab_projects(id)
);
CREATE INDEX IF NOT EXISTS lab_sessions_project ON ai.lab_sessions USING btree (project_id, created_at);

CREATE TABLE IF NOT EXISTS ai.lab_reports (
    session_id text NOT NULL,
    report_json text NOT NULL,
    updated_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_reports_pkey PRIMARY KEY (session_id),
    CONSTRAINT lab_reports_session_id_fkey FOREIGN KEY (session_id) REFERENCES ai.lab_sessions(id)
);

CREATE TABLE IF NOT EXISTS ai.lab_schedule_categories (
    id text NOT NULL,
    owner_id text NOT NULL,
    name text NOT NULL,
    color text NOT NULL,
    created_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_schedule_categories_pkey PRIMARY KEY (id)
);

CREATE TABLE IF NOT EXISTS ai.lab_schedules (
    id text NOT NULL,
    owner_id text NOT NULL,
    project_id text,
    title text NOT NULL,
    start_date text NOT NULL,
    end_date text NOT NULL,
    all_day bigint DEFAULT 0 NOT NULL,
    start_time text,
    end_time text,
    memo text,
    created_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    updated_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    category_id text,
    done bigint DEFAULT 0 NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_schedules_pkey PRIMARY KEY (id),
    CONSTRAINT lab_schedules_all_day_check CHECK ((all_day = ANY (ARRAY[(0)::bigint, (1)::bigint])))
);
CREATE INDEX IF NOT EXISTS lab_schedules_owner ON ai.lab_schedules USING btree (owner_id, start_date);

CREATE TABLE IF NOT EXISTS ai.lab_term_dictionary (
    id text NOT NULL,
    project_id text NOT NULL,
    term text NOT NULL,
    kind text NOT NULL,
    source text NOT NULL,
    freq bigint DEFAULT 0 NOT NULL,
    score double precision DEFAULT 0 NOT NULL,
    hidden bigint DEFAULT 0 NOT NULL,
    created_at text DEFAULT to_char((now() AT TIME ZONE 'UTC'::text), 'YYYY-MM-DD HH24:MI:SS'::text) NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_term_dictionary_pkey PRIMARY KEY (id),
    CONSTRAINT lab_term_dictionary_project_id_term_key UNIQUE (project_id, term),
    CONSTRAINT lab_term_dictionary_source_check CHECK ((source = ANY (ARRAY['auto'::text, 'user'::text])))
);
CREATE INDEX IF NOT EXISTS lab_term_dictionary_project ON ai.lab_term_dictionary USING btree (project_id, hidden, score);

CREATE TABLE IF NOT EXISTS ai.lab_term_vocab (
    project_id text NOT NULL,
    vocab_json text NOT NULL,
    built_at text NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT lab_term_vocab_pkey PRIMARY KEY (project_id)
);

CREATE TABLE IF NOT EXISTS ai.session_attempts_v1 (
    session_id text NOT NULL,
    attempt_id text NOT NULL,
    question_id text NOT NULL,
    criterion_key text NOT NULL,
    input_quality text NOT NULL,
    status text,
    transcript text,
    judgment_json text,
    counted bigint NOT NULL,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT session_attempts_v1_pkey PRIMARY KEY (session_id, attempt_id)
);

CREATE TABLE IF NOT EXISTS ai.session_questions_v1 (
    session_id text NOT NULL,
    question_id text NOT NULL,
    criterion_key text NOT NULL,
    question_text text NOT NULL,
    status text,
    rowid bigint GENERATED ALWAYS AS IDENTITY,
    CONSTRAINT session_questions_v1_pkey PRIMARY KEY (session_id, question_id)
);
-- 벡터(pgvector, 1024차원, 코사인). 팀 DDL 리뷰 합의: ai.question_vectors. 회차 동적 질문 namespace = q:{roundId}.
-- metadata 키: question_id, question_text, criterion_key, item_key, asker, origin.
-- ai.lab_document_vectors 는 AI Lab 단독 실행(제안서 업로드 근거)만 쓴다. BE 연동 경로는 비어 있다.
-- 인덱스: 정확 검색(D2-1). 프로젝트당 2만 행이 넘으면
--   CREATE INDEX ON ai.question_vectors USING hnsw (embedding vector_cosine_ops);
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;
CREATE TABLE IF NOT EXISTS ai.question_vectors (
    namespace   TEXT        NOT NULL,
    vector_id   TEXT        NOT NULL,
    project_id  BIGINT,
    session_id  TEXT,
    model_id    TEXT        NOT NULL,
    embedding   vector(1024) NOT NULL,
    metadata    JSONB       NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (namespace, vector_id)
);
CREATE INDEX IF NOT EXISTS question_vectors_project ON ai.question_vectors (project_id);
CREATE INDEX IF NOT EXISTS question_vectors_session ON ai.question_vectors (session_id);
CREATE TABLE IF NOT EXISTS ai.lab_document_vectors (
    namespace   TEXT        NOT NULL,
    vector_id   TEXT        NOT NULL,
    project_id  BIGINT,
    session_id  TEXT,
    model_id    TEXT        NOT NULL,
    embedding   vector(1024) NOT NULL,
    metadata    JSONB       NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (namespace, vector_id)
);
CREATE INDEX IF NOT EXISTS lab_document_vectors_project ON ai.lab_document_vectors (project_id);
CREATE INDEX IF NOT EXISTS lab_document_vectors_session ON ai.lab_document_vectors (session_id);
