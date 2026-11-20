-- 전송 한도를 소진한 대기 작업과 접수된 작업을 다음 조회 시각순으로 선점한다.
CREATE INDEX persona_generation_jobs_active_idx
    ON persona_generation_jobs (next_dispatch_at, persona_generation_job_id)
    WHERE status IN ('PENDING', 'DISPATCHED');
