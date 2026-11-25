package com.ptssam.backendapi.domain.personas.repository;

import com.ptssam.backendapi.domain.personas.dto.GeneratedQuestion;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Mono;
import reactor.core.publisher.Flux;

import java.util.UUID;

@Repository
@RequiredArgsConstructor
public class PersonaResultRepository {
    private final DatabaseClient db;

    public record Job(long setId, long projectId, Long initialSetId, boolean initial, int attemptNo, int dispatchAttempts,
                      String status, String errorCode) {}

    // 같은 프로젝트 등록·삭제와 같은 행에서 직렬화하고 콜백 처리 동안 현재 시도를 고정한다.
    public Mono<Job> lockJob(UUID jobId) {
        return db.sql("""
                SELECT s.persona_set_id, s.project_id, p.initial_persona_set_id, s.revision_key IS NULL AS initial, j.attempt_no,
                       j.dispatch_attempts, j.status::text, j.error_code
                FROM persona_generation_jobs j
                JOIN persona_sets s USING (persona_set_id)
                JOIN projects p ON p.id = s.project_id AND p.deleted_at IS NULL
                JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                WHERE j.persona_generation_job_id = :job
                FOR UPDATE OF p, j FOR SHARE OF u
                """).bind("job", jobId).map((row, meta) -> new Job(row.get("persona_set_id", Long.class),
                        row.get("project_id", Long.class), row.get("initial_persona_set_id", Long.class), row.get("initial", Boolean.class),
                        row.get("attempt_no", Integer.class), row.get("dispatch_attempts", Integer.class),
                        row.get("status", String.class), row.get("error_code", String.class))).one();
    }

    public record Target(long id, long projectId, String prompt) {}

    public Flux<Target> lockTargets(long setId) {
        return db.sql("""
                SELECT p.persona_id, p.project_id, p.prompt FROM persona_set_members m
                JOIN personas p USING (persona_id)
                WHERE m.persona_set_id=:set ORDER BY p.persona_id FOR UPDATE OF p
                """).bind("set", setId).map((row, meta) -> new Target(row.get("persona_id", Long.class),
                        row.get("project_id", Long.class), row.get("prompt", String.class))).all();
    }

    public Mono<Void> savePrompt(long persona, String prompt) {
        return db.sql("UPDATE personas SET prompt=:prompt WHERE persona_id=:id")
                .bind("prompt", prompt).bind("id", persona).then();
    }

    public Mono<Void> addQuestion(long persona, GeneratedQuestion question) {
        return db.sql("""
                INSERT INTO questions(persona_id, question_text, priority, metadata)
                VALUES (:id, :text, :priority, CAST(:metadata AS jsonb))
                """).bind("id", persona).bind("text", question.text())
                .bind("priority", question.priority()).bind("metadata", question.metadata().toString()).then();
    }

    public Mono<Void> publish(UUID jobId, Job job, String version) {
        var complete = db.sql("""
                UPDATE persona_generation_jobs SET status='SUCCEEDED', completed_at=now(), base_prompt_version=:version
                WHERE persona_generation_job_id=:id
                """).bind("id", jobId).bind("version", version).then();
        if (!job.initial()) return complete;
        // 최초 질문 저장이 끝나면 구성을 공개하고, 분석 중인 프로젝트는 세션을 만들 수 있게 한다.
        return complete.then(db.sql("""
                UPDATE projects
                SET initial_persona_set_id = :set,
                    status = CASE WHEN status = 'PROCESSING' THEN 'READY' ELSE status END,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = :project
                """).bind("set", job.setId()).bind("project", job.projectId()).then());
    }

    public Mono<Void> markFailed(UUID jobId, String errorCode) {
        return db.sql("""
                UPDATE persona_generation_jobs SET status='FAILED', completed_at=now(), error_code=:error
                WHERE persona_generation_job_id=:job
                """).bind("job", jobId).bind("error", errorCode).then();
    }
}
