package com.ptssam.backendapi.domain.personas.repository;

import com.ptssam.backendapi.domain.personas.dto.GeneratedQuestion;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import io.r2dbc.spi.Row;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.util.UUID;

@Repository
@RequiredArgsConstructor
public class PersonaResultRepository {
    private static final String ACTIVE_JOB = """
            SELECT j.persona_generation_job_id, s.persona_set_id, s.project_id, p.user_id, p.analysis_attempt, p.status::text AS project_status, p.initial_persona_set_id,
                   s.revision_key IS NULL AS initial, j.attempt_no, j.dispatch_attempts, j.status::text, j.error_code
            FROM persona_generation_jobs j
            JOIN persona_sets s USING (persona_set_id)
            JOIN projects p ON p.id = s.project_id AND p.deleted_at IS NULL
            JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
            """;
    private final DatabaseClient db;

    public record Job(UUID id, long setId, long projectId, long userId, long analysisAttempt, String projectStatus, Long initialSetId, boolean initial, int attemptNo,
                      int dispatchAttempts, String status, String errorCode) {}

    // 같은 프로젝트 등록·삭제와 같은 행에서 직렬화하고 콜백 처리 동안 현재 시도를 고정한다.
    public Mono<Job> lockJob(UUID jobId) {
        return db.sql(ACTIVE_JOB + """
                WHERE j.persona_generation_job_id = :job
                FOR UPDATE OF p, j FOR SHARE OF u
                """).bind("job", jobId).map((row, meta) -> mapJob(row)).one();
    }

    // 후보 조회 후 다른 파드나 콜백이 먼저 처리했는지 다시 확인한다.
    public Mono<Job> lockRejectedJob(UUID jobId, int attemptNo) {
        return db.sql(ACTIVE_JOB + """
                WHERE j.persona_generation_job_id=:job AND j.attempt_no=:attempt AND j.status='PENDING'
                  AND j.dispatch_rejection_retry_at <= now()
                FOR UPDATE OF p, j SKIP LOCKED FOR SHARE OF u SKIP LOCKED
                """).bind("job", jobId).bind("attempt", attemptNo).map((row, meta) -> mapJob(row)).one();
    }

    private static Job mapJob(Row row) {
        return new Job(row.get("persona_generation_job_id", UUID.class), row.get("persona_set_id", Long.class),
                row.get("project_id", Long.class), row.get("user_id", Long.class), row.get("analysis_attempt", Long.class),
                row.get("project_status", String.class), row.get("initial_persona_set_id", Long.class),
                row.get("initial", Boolean.class), row.get("attempt_no", Integer.class),
                row.get("dispatch_attempts", Integer.class), row.get("status", String.class), row.get("error_code", String.class));
    }

    public record Target(long id, long projectId, String prompt, Long fieldDataId) {}

    public Flux<Target> lockTargets(long setId) {
        return db.sql("""
                SELECT p.persona_id, p.project_id, p.prompt, p.field_data_id FROM persona_set_members m
                JOIN personas p USING (persona_id)
                WHERE m.persona_set_id=:set ORDER BY p.persona_id FOR UPDATE OF p
                """).bind("set", setId).map((row, meta) -> new Target(row.get("persona_id", Long.class),
                        row.get("project_id", Long.class), row.get("prompt", String.class),
                        row.get("field_data_id", Long.class))).all();
    }

    // 자료 행을 잠근 뒤 현재 버전을 읽는다. 개별 수정에서는 교체할 위원만 검사에서 뺀다.
    public Mono<Boolean> fieldDataCurrent(long projectId, long setId, Long excludedPersonaId) {
        String linked = """
                FROM persona_sets s JOIN persona_set_members m USING (persona_set_id)
                JOIN personas p USING (persona_id)
                JOIN field_data d ON d.id = p.field_data_id
                WHERE s.project_id = :project AND s.persona_set_id = :set
                  AND p.persona_id IS DISTINCT FROM CAST(:excluded AS bigint)
                """;
        var lock = db.sql("SELECT d.id " + linked + " ORDER BY d.id FOR SHARE OF d")
                .bind("project", projectId).bind("set", setId);
        var check = db.sql("SELECT NOT EXISTS (SELECT 1 " + linked + """
                AND (d.deleted_at IS NOT NULL OR d.question_version <> p.field_data_question_version))
                """).bind("project", projectId).bind("set", setId);
        if (excludedPersonaId == null) {
            lock = lock.bindNull("excluded", Long.class);
            check = check.bindNull("excluded", Long.class);
        } else {
            lock = lock.bind("excluded", excludedPersonaId);
            check = check.bind("excluded", excludedPersonaId);
        }
        return lock.mapValue(Long.class).all().then(check.mapValue(Boolean.class).one());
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

    public Mono<Void> publish(Job job, String version, boolean recovering) {
        var complete = db.sql("""
                UPDATE persona_generation_jobs SET status='SUCCEEDED', completed_at=now(),
                       base_prompt_version=:version, error_code=NULL, dispatch_rejection_retry_at=NULL
                WHERE persona_generation_job_id=:id
                """).bind("id", job.id()).bind("version", version).then();
        if (!job.initial()) return complete;
        // 질문을 모두 저장한 최초 구성만 공개하고, 처리 중인 프로젝트를 시작 가능 상태로 전환한다.
        return complete.then(db.sql("""
                UPDATE projects
                SET initial_persona_set_id=:set,
                    status=CASE WHEN status='PROCESSING' OR (:recovering AND status='FAILED')
                                THEN 'READY'::project_status ELSE status END,
                    updated_at=CURRENT_TIMESTAMP
                WHERE id=:project
                """).bind("set", job.setId()).bind("project", job.projectId()).bind("recovering", recovering).then());
    }

    public Mono<Void> markFailed(Job job, String errorCode) {
        var fail = db.sql("""
                UPDATE persona_generation_jobs SET status='FAILED', completed_at=now(),
                       error_code=:error, dispatch_rejection_retry_at=NULL
                WHERE persona_generation_job_id=:job
                """).bind("job", job.id()).bind("error", errorCode).then();
        if (!job.initial()) return fail;
        // 최초 준비가 실패한 프로젝트만 실패로 바꾼다. 이전에 공개한 구성은 계속 사용할 수 있다.
        return fail.then(db.sql("""
                UPDATE projects SET status='FAILED', updated_at=CURRENT_TIMESTAMP
                WHERE id=:project AND status='PROCESSING' AND initial_persona_set_id IS NULL
                """).bind("project", job.projectId()).then());
    }
}
