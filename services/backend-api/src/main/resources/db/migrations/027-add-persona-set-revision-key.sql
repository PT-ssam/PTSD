BEGIN;

-- 최초 구성과 기존 구성은 키 없이 유지한다.
ALTER TABLE persona_sets ADD COLUMN revision_key BYTEA UNIQUE CHECK (octet_length(revision_key) = 32);

COMMIT;
