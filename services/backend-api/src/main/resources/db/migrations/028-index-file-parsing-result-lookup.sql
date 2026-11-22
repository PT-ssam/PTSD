CREATE INDEX project_file_parsing_jobs_processing_lookup_idx
    ON project_file_parsing_jobs (next_dispatch_at, job_id) WHERE status = 'PROCESSING';
