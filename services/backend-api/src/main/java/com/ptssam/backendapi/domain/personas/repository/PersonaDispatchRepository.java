package com.ptssam.backendapi.domain.personas.repository;

import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.util.UUID;

@Repository
@RequiredArgsConstructor
public class PersonaDispatchRepository {
    private final DatabaseClient db;

    public record Claim(UUID jobId, int attemptNo, int dispatchNo, String body) {}

    // 문서 분석이 끝난 구성에서 프롬프트가 아직 없는 위원만 전송한다.
    public Flux<Claim> claimDue(int limit, int maxDispatches, Duration lease, Duration grace) {
        return db.sql("""
                WITH due AS (
                    SELECT j.persona_generation_job_id AS id, s.project_id, s.persona_set_id, d.files,
                           targets.personas
                    FROM persona_generation_jobs j
                    JOIN persona_sets s USING (persona_set_id)
                    JOIN projects p ON p.id=s.project_id AND p.deleted_at IS NULL
                         AND (s.revision_key IS NULL) = (p.initial_persona_set_id IS NULL)
                    JOIN users u ON u.id=p.user_id AND u.deleted_at IS NULL
                    JOIN project_document_jobs d ON d.project_id=p.id AND d.status='SUCCEEDED'
                    CROSS JOIN LATERAL (
                        SELECT jsonb_agg(jsonb_build_object(
                            'personaId', person.persona_id::text, 'name', person.name,
                            'position', pos.code, 'field', f.code,
                            'specialty', COALESCE(
                                (SELECT string_agg(sps.name, ', ' ORDER BY sps.project_persona_specialty_id)
                                 FROM persona_specialties ps
                                 JOIN project_persona_specialties sps USING (project_persona_specialty_id)
                                 WHERE ps.persona_id = person.persona_id),
                                sp.name
                            ),
                            'gender', g.code, 'affinity', a.code)
                            || CASE WHEN person.field_data_id IS NULL THEN '{}'::jsonb
                                    ELSE jsonb_build_object('fieldDataId', person.field_data_id::text) END
                            ORDER BY m.display_order)
                            FILTER (WHERE person.prompt IS NULL) AS personas
                        FROM persona_set_members m
                        JOIN personas person USING (persona_id)
                        JOIN persona_positions pos USING (persona_position_id)
                        JOIN persona_fields f USING (persona_field_id)
                        JOIN persona_genders g USING (persona_gender_id)
                        JOIN persona_affinities a USING (persona_affinity_id)
                        LEFT JOIN project_persona_specialties sp USING (project_persona_specialty_id)
                        WHERE m.persona_set_id=s.persona_set_id
                        HAVING bool_and(person.project_id=s.project_id)
                           AND ((s.revision_key IS NULL AND count(*)=5 AND bool_and(person.prompt IS NULL))
                               OR (s.revision_key IS NOT NULL
                                   AND count(*) FILTER (WHERE person.prompt IS NULL) BETWEEN 1 AND 10))
                    ) targets
                    WHERE j.status='PENDING' AND j.dispatch_rejection_retry_at IS NULL
                      AND j.dispatch_attempts < :max AND j.next_dispatch_at <= now()
                    ORDER BY j.next_dispatch_at, j.persona_generation_job_id
                    LIMIT :limit FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE persona_generation_jobs j SET dispatch_attempts=j.dispatch_attempts+1,
                       next_dispatch_at=now()+(CASE WHEN j.dispatch_attempts+1=:max THEN :grace ELSE :lease END) * interval '1 millisecond'
                FROM due WHERE j.persona_generation_job_id=due.id
                RETURNING due.id, j.attempt_no, j.dispatch_attempts, jsonb_build_object(
                    'jobId', due.id, 'attemptNo', j.attempt_no, 'projectId', due.project_id::text,
                    'personaSetId', due.persona_set_id::text, 'files', due.files, 'personas', due.personas)::text AS body
                """).bind("max", maxDispatches).bind("limit", limit).bind("lease", lease.toMillis()).bind("grace", grace.toMillis())
                .map((row, meta) -> new Claim(row.get("id", UUID.class), row.get("attempt_no", Integer.class),
                        row.get("dispatch_attempts", Integer.class), row.get("body", String.class))).all();
    }

    // 선점 번호와 생성 시도를 함께 검사해 이전 전송 응답이 최신 상태나 콜백 결과를 덮지 않게 한다.
    public Mono<Void> accepted(Claim claim, Duration interval) {
        return updateClaim("SET status='DISPATCHED', next_dispatch_at=now()+:delay * interval '1 millisecond'", claim)
                .bind("delay", interval.toMillis()).then();
    }

    public Mono<Void> retryAfter(Claim claim, Duration delay) {
        return updateClaim("SET next_dispatch_at=now()+:delay * interval '1 millisecond'", claim)
                .bind("delay", delay.toMillis()).then();
    }

    // 거절을 기록한 작업은 next_dispatch_at만 읽는 구버전 파드도 선점하지 못한다.
    public Mono<Boolean> recordRejection(Claim claim) {
        if (claim.dispatchNo() != 1) return Mono.just(false);
        return updateClaim("SET dispatch_rejection_retry_at=now(), next_dispatch_at='infinity'", claim)
                .fetch().rowsUpdated().map(count -> count == 1);
    }

    // 삭제·잠금 여부는 처리 트랜잭션에서 다시 확인한다. 오래 기다린 작업부터 조회한다.
    public Flux<Lookup> findDueRejections(int limit) {
        return db.sql("""
                SELECT j.persona_generation_job_id, j.attempt_no FROM persona_generation_jobs j
                JOIN persona_sets s USING (persona_set_id)
                JOIN projects p ON p.id=s.project_id AND p.deleted_at IS NULL
                JOIN users u ON u.id=p.user_id AND u.deleted_at IS NULL
                WHERE j.status='PENDING' AND j.dispatch_rejection_retry_at <= now()
                ORDER BY j.dispatch_rejection_retry_at, j.persona_generation_job_id LIMIT :limit
                FOR UPDATE OF p, j SKIP LOCKED FOR SHARE OF u SKIP LOCKED
                """).bind("limit", limit).map((row, metadata) -> new Lookup(
                        row.get("persona_generation_job_id", UUID.class), row.get("attempt_no", Integer.class))).all();
    }

    public Mono<Void> retryRejectionAfter(Lookup lookup, Duration delay) {
        return db.sql("""
                UPDATE persona_generation_jobs SET dispatch_rejection_retry_at=now()+:delay * interval '1 millisecond'
                WHERE persona_generation_job_id=:id AND attempt_no=:attempt AND status='PENDING'
                    AND dispatch_rejection_retry_at <= now()
                """).bind("id", lookup.jobId()).bind("attempt", lookup.attemptNo()).bind("delay", delay.toMillis()).then();
    }

    public record Lookup(UUID jobId, int attemptNo) {}

    // 전송이 끝난 작업은 같은 시각 컬럼으로 GET 주기를 예약한다. 조회는 POST 횟수를 소비하지 않는다.
    public Flux<Lookup> claimLookups(int limit, int maxDispatches, Duration interval) {
        return db.sql("""
                WITH due AS (
                    SELECT j.persona_generation_job_id AS id FROM persona_generation_jobs j
                    JOIN persona_sets s USING (persona_set_id)
                    JOIN projects p ON p.id=s.project_id AND p.deleted_at IS NULL
                         AND (s.revision_key IS NULL) = (p.initial_persona_set_id IS NULL)
                    JOIN users u ON u.id=p.user_id AND u.deleted_at IS NULL
                    WHERE (j.status='DISPATCHED' OR (j.status='PENDING' AND j.dispatch_attempts>=:max)
                           OR (j.status='FAILED' AND j.error_code='AI_JOB_LOST'
                               AND (s.revision_key IS NOT NULL OR p.status='FAILED')))
                      AND j.dispatch_rejection_retry_at IS NULL AND j.next_dispatch_at <= now()
                    ORDER BY (j.status='FAILED'), j.next_dispatch_at, j.persona_generation_job_id LIMIT :limit
                    FOR UPDATE OF j SKIP LOCKED
                )
                UPDATE persona_generation_jobs j SET next_dispatch_at=now()+:delay * interval '1 millisecond'
                FROM due WHERE j.persona_generation_job_id=due.id RETURNING due.id, j.attempt_no
                """).bind("limit", limit).bind("max", maxDispatches).bind("delay", interval.toMillis())
                .map((row, meta) -> new Lookup(row.get("id", UUID.class), row.get("attempt_no", Integer.class))).all();
    }

    public Mono<Void> confirmRunning(Lookup lookup, int maxDispatches) {
        return db.sql("""
                UPDATE persona_generation_jobs SET status='DISPATCHED'
                WHERE persona_generation_job_id=:id AND attempt_no=:attempt AND status='PENDING'
                  AND dispatch_rejection_retry_at IS NULL AND dispatch_attempts>=:max
                """).bind("id", lookup.jobId()).bind("attempt", lookup.attemptNo()).bind("max", maxDispatches).then();
    }

    private DatabaseClient.GenericExecuteSpec updateClaim(String assignment, Claim claim) {
        return db.sql("UPDATE persona_generation_jobs " + assignment + """
                 WHERE persona_generation_job_id=:id AND status='PENDING' AND dispatch_rejection_retry_at IS NULL
                   AND attempt_no=:attempt AND dispatch_attempts=:dispatch
                """).bind("id", claim.jobId()).bind("attempt", claim.attemptNo()).bind("dispatch", claim.dispatchNo());
    }
}
