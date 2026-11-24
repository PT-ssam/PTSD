BEGIN;

ALTER TYPE session_status ADD VALUE 'EVALUATION_FAILED';
CREATE TYPE evaluation_job_status AS ENUM ('PENDING', 'DISPATCHED', 'SUCCEEDED', 'FAILED');

CREATE TABLE evaluation_jobs (
    job_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id BIGINT NOT NULL UNIQUE REFERENCES sessions (id),
    status evaluation_job_status NOT NULL DEFAULT 'PENDING',
    attempt_no INTEGER NOT NULL DEFAULT 1 CHECK (attempt_no >= 1),
    dispatch_attempts INTEGER NOT NULL DEFAULT 0 CHECK (dispatch_attempts >= 0),
    next_dispatch_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_heartbeat_at TIMESTAMPTZ,
    error_code VARCHAR(64),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMPTZ,
    CHECK ((status IN ('SUCCEEDED', 'FAILED')) = (completed_at IS NOT NULL)),
    CHECK ((status = 'FAILED') = (error_code IS NOT NULL)),
    CHECK (error_code IS NULL OR error_code ~ '^[A-Z][A-Z0-9_]{0,63}$'),
    CHECK (completed_at >= created_at)
);

-- 전송과 결과 조회를 기다리는 작업만 선점한다.
CREATE INDEX evaluation_jobs_active_idx
    ON evaluation_jobs (next_dispatch_at, job_id)
    WHERE status IN ('PENDING', 'DISPATCHED');

-- 회차당 작업이 하나이므로 작업 테이블의 session_id로 보고서를 연결한다.
CREATE TABLE session_reports (
    session_id BIGINT PRIMARY KEY REFERENCES evaluation_jobs (session_id),
    report_version VARCHAR(32) NOT NULL CHECK (report_version ~ '[^[:space:]]'),
    report JSONB NOT NULL CHECK (jsonb_typeof(report) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

COMMIT;
