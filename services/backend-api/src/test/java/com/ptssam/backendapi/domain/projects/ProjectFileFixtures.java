package com.ptssam.backendapi.domain.projects;

import org.springframework.r2dbc.core.DatabaseClient;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Duration;
import java.util.HexFormat;

// 완료·전송 테스트용 파일을 실제 업로드와 같은 키·해시 형식으로 등록한다.
final class ProjectFileFixtures {
    private ProjectFileFixtures() {}

    static String insertPdf(DatabaseClient database, long project, String type, String name, String status) {
        byte[] content = ("%PDF-test-fixture " + name).getBytes(StandardCharsets.UTF_8);
        String hash;
        try {
            hash = HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(content));
        } catch (NoSuchAlgorithmException impossible) {
            throw new AssertionError(impossible);
        }
        return database.sql("""
                WITH reserved AS (SELECT nextval(pg_get_serial_sequence('project_files', 'id')) AS id)
                INSERT INTO project_files
                    (id, project_id, file_type, original_name, storage_key, content_type, file_size,
                     content_sha256, file_extension, status)
                SELECT id, :project, CAST(:type AS project_file_type), :name,
                       'projects/' || :project || '/files/' || id || '/source.pdf',
                       'application/pdf', :size, :hash, 'pdf', :status
                FROM reserved RETURNING storage_key
                """)
                .bind("project", project).bind("type", type).bind("name", name)
                .bind("size", (long) content.length).bind("hash", hash).bind("status", status)
                .mapValue(String.class).one().block(Duration.ofSeconds(10));
    }
}
