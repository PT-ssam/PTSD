-- schema.sql로 초기화하지 않는 기존 DB에 발표 예정 시각 컬럼을 추가한다.
ALTER TABLE projects ADD COLUMN IF NOT EXISTS presentation_at TIMESTAMPTZ;
