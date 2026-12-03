package com.ptssam.backendapi.domain.personas.repository;

import com.ptssam.backendapi.domain.personas.dto.Preset;

import io.r2dbc.spi.Row;
import lombok.RequiredArgsConstructor;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Repository;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

import java.time.OffsetDateTime;
import java.util.Arrays;
import java.util.List;

@Repository
@RequiredArgsConstructor
public class PresetRepository {
    private final DatabaseClient db;
    private final ObjectMapper json;

    private static final String SUMMARY = """
            SELECT p.id, p.name, u.name AS owner_name, p.owner_id = :user AS mine, p.shared,
                   p.created_at, jsonb_array_length(p.members) AS member_count
            """;
    private static final String FROM = """
             FROM persona_presets p JOIN users u ON u.id = p.owner_id AND u.deleted_at IS NULL
            """;

    public Flux<Preset.Summary> list(long user, boolean shared) {
        String predicate = shared ? "p.shared" : "p.owner_id = :user AND NOT p.hidden";
        return db.sql(SUMMARY + FROM + " WHERE " + predicate + " ORDER BY p.created_at DESC, p.id DESC")
                .bind("user", user).map((row, meta) -> summary(row)).all();
    }

    public Mono<Preset.Detail> detail(long user, long id) {
        return db.sql(SUMMARY + ", p.members::text AS roster" + FROM
                        + " WHERE p.id = :id AND (p.shared OR (p.owner_id = :user AND NOT p.hidden))")
                .bind("user", user).bind("id", id)
                .map((row, meta) -> new Preset.Detail(summary(row),
                        List.copyOf(Arrays.asList(json.readValue(row.get("roster", String.class), Preset.Member[].class)))))
                .one();
    }

    private static Preset.Summary summary(Row row) {
        return new Preset.Summary(row.get("id", Long.class).toString(), row.get("name", String.class),
                row.get("owner_name", String.class), row.get("mine", Boolean.class), row.get("shared", Boolean.class),
                row.get("created_at", OffsetDateTime.class), row.get("member_count", Integer.class));
    }

    public Mono<String> lockOwner(long user) {
        return db.sql("SELECT name FROM users WHERE id = :user AND deleted_at IS NULL FOR SHARE")
                .bind("user", user).mapValue(String.class).one();
    }

    public Mono<Preset.Summary> insert(long user, String name, List<Preset.Member> members, byte[] hash, String owner) {
        return db.sql("""
                        INSERT INTO persona_presets(owner_id, name, members, roster_hash)
                        VALUES (:user, :name, CAST(:members AS jsonb), :hash)
                        ON CONFLICT (owner_id, roster_hash) WHERE NOT hidden DO NOTHING
                        RETURNING id, created_at
                        """).bind("user", user).bind("name", name).bind("members", json.writeValueAsString(members))
                        .bind("hash", hash).map((row, meta) -> new Preset.Summary(row.get("id", Long.class).toString(),
                                name, owner, true, false, row.get("created_at", OffsetDateTime.class), members.size()))
                        .one();
    }

    public Mono<String> lockOptions(Preset.Member m) {
        return db.sql("""
                SELECT av.avatar_id FROM persona_fields f
                JOIN persona_positions p ON p.code = :position AND p.is_active
                JOIN persona_genders g ON g.code = :gender AND g.is_active
                JOIN persona_affinities a ON a.code = :affinity AND a.is_active
                JOIN persona_avatars av ON av.avatar_id = :avatar AND av.gender_code = g.code
                WHERE f.code = :field AND f.is_active FOR SHARE OF f, p, g, a, av
                """).bind("field", m.fieldCode()).bind("position", m.positionCode()).bind("gender", m.genderCode())
                .bind("affinity", m.affinityCode()).bind("avatar", m.avatarId()).mapValue(String.class).one();
    }

    public enum Change { SHARE, UNSHARE, HIDE }

    public Mono<Long> change(long user, long id, Change change) {
        String assignment = switch (change) {
            case SHARE -> "shared = TRUE";
            case UNSHARE -> "shared = FALSE";
            case HIDE -> "hidden = TRUE";
        };
        // 소유자·공개 가능 여부를 UPDATE 조건에서 함께 검사해 경합 시에도 권한을 보장한다.
        String visibility = change == Change.UNSHARE ? "" : " AND NOT hidden";
        return db.sql("UPDATE persona_presets SET " + assignment + " WHERE id = :id AND owner_id = :user"
                        + visibility + " AND EXISTS (SELECT 1 FROM users WHERE id = :user AND deleted_at IS NULL FOR SHARE)")
                .bind("id", id).bind("user", user).fetch().rowsUpdated();
    }

}
