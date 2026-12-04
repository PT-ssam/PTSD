package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.dto.InspectedFile;
import com.ptssam.backendapi.domain.projects.entity.DocumentFormat;
import com.ptssam.backendapi.domain.projects.entity.ProjectFileType;
import com.ptssam.backendapi.domain.projects.repository.ProjectFileRepository;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.support.TestHttp;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.reactivestreams.Publisher;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.reactive.server.WebTestClient;
import reactor.core.publisher.Flux;
import software.amazon.awssdk.core.async.AsyncResponseTransformer;
import software.amazon.awssdk.core.async.ResponsePublisher;
import software.amazon.awssdk.core.async.SdkPublisher;
import software.amazon.awssdk.services.s3.S3AsyncClient;
import software.amazon.awssdk.services.s3.model.GetObjectRequest;
import software.amazon.awssdk.services.s3.model.GetObjectResponse;
import software.amazon.awssdk.services.s3.model.S3Exception;

import java.io.IOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Arrays;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "aws.s3.enabled=true", "aws.s3.region=ap-northeast-2", "aws.s3.bucket=test-project-files"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 프로젝트 파일 · 인용 요소 원문 조회")
class ProjectFileElementIntegrationTest {
    private static final Duration TIMEOUT = Duration.ofSeconds(10);
    private static final String ELEMENT_PATH = "/api/project/{projectId}/files/{fileId}/elements/{elementId}";
    private static final String DOCUMENT = """
            {"sections": [], "elements": [
              {"id":"e00008","order":0,"type":"heading","text":"운영 계획","loc":{"page":12}},
              {"id":"e00003","order":1,"type":"paragraph","text":"복구한다. 복구한다.",
               "loc":{"page":12,"logical_page":10,"bbox":[1,2,3,4]}},
              {"id":"e00001","order":2,"type":"table","text":"운영 계획","loc":{"page":13},
               "table":{"rows":2,"cols":2,"cells":[{"r":0,"c":0,"rs":1,"cs":2,"text":"운영 계획"}]}}
            ], "assets": [{"path":"assets/private.png"}]}
            """;

    @LocalServerPort int port;
    @Autowired DatabaseClient db;
    @Autowired ProjectFileRepository files;
    @Autowired JwtService jwt;
    @MockitoBean S3AsyncClient s3;

    private WebTestClient client;
    private long owner;
    private long project;

    @BeforeEach
    void setUp() {
        client = TestHttp.client(port, TIMEOUT);
        owner = user();
        project = project(owner);
    }

    @Test
    @DisplayName("보고서 문단 번호는 같은 파일의 유일한 인용 요소로 복원하고 중복 문구는 거절한다")
    void resolvesLegacyParagraphByReportQuote() {
        long file = file(project, "문단.pdf");
        parsing(file, "SUCCEEDED", null);
        serve(parsedKey(project, file), DOCUMENT);
        String report = """
                {"questions":[{"evidence":[{"fileId":"%1$d","elementId":"paragraph:11","quote":"복구한다."}],
                    "claimChecks":[{"evidence":{"fileId":"%1$d","elementId":"paragraph:1","quote":"운영 계획"}}]}]}
                """.formatted(file);
        db.sql("""
                WITH s AS (
                    INSERT INTO sessions(project_id,user_id,status) VALUES (:project,:owner,'EVALUATED') RETURNING id
                ), j AS (
                    INSERT INTO evaluation_jobs(session_id,status,completed_at)
                    SELECT id,'SUCCEEDED',CURRENT_TIMESTAMP FROM s RETURNING session_id
                )
                INSERT INTO session_reports(session_id,report_version,report)
                SELECT session_id,'v1',CAST(:report AS jsonb) FROM j
                """).bind("project", project).bind("owner", owner).bind("report", report)
                .fetch().rowsUpdated().block(TIMEOUT);
        get(owner, project, file, "paragraph:11", "?context=1").expectStatus().isOk().expectBody()
                .jsonPath("$.data.current.elementId").isEqualTo("e00003")
                .jsonPath("$.data.before[0].elementId").isEqualTo("e00008")
                .jsonPath("$.data.after[0].elementId").isEqualTo("e00001");
        get(owner, project, file, "paragraph:1", "").expectStatus().isNotFound();
        get(owner, project, file, "paragraph:3", "").expectStatus().isNotFound();
    }

    @Test
    @DisplayName("문서 중간의 인용 요소와 앞뒤 요소를 파싱 순서대로 반환한다")
    void returnsMiddleWithRepeatedQuote() {
        long file = file(project, "중간.pdf");
        String key = parsedKey(project, file).replace("/parsed/", "/retries/" + UUID.randomUUID() + "/parsed/");
        parsing(file, "SUCCEEDED", key);
        serve(key, DOCUMENT);

        get(owner, project, file, "e00003", "").expectStatus().isOk().expectBody()
                .jsonPath("$.data.fileId").isEqualTo(Long.toString(file))
                .jsonPath("$.data.before[0].elementId").isEqualTo("e00008")
                .jsonPath("$.data.current.text").isEqualTo("복구한다. 복구한다.")
                .jsonPath("$.data.current.loc.logical_page").isEqualTo(10)
                .jsonPath("$.data.after[0].elementId").isEqualTo("e00001")
                .jsonPath("$.data.storageKey").doesNotHaveJsonPath()
                .jsonPath("$.data.assets").doesNotHaveJsonPath();
    }

    @Test
    @DisplayName("HWP 파싱 요소의 줄 위치를 반환한다")
    void returnsHwpLineLocator() {
        long file = parsedFile(DocumentFormat.HWP);
        serve(parsedKey(project, file), """
                {"elements":[{"id":"e00001","type":"paragraph","text":"운영 계획",
                              "loc":{"locator":"line:12"}}]}
                """);

        get(owner, project, file, "e00001", "").expectStatus().isOk().expectBody()
                .jsonPath("$.data.current.loc.locator").isEqualTo("line:12")
                .jsonPath("$.data.current.loc.page").doesNotHaveJsonPath();
    }

    @Test
    @DisplayName("HWPX 파싱 요소의 문단 위치와 추정 쪽수 표시를 반환한다")
    void returnsHwpxParagraphAndEstimatedPage() {
        long file = parsedFile(DocumentFormat.HWPX);
        serve(parsedKey(project, file), """
                {"elements":[{"id":"e00001","type":"paragraph","text":"운영 계획",
                              "loc":{"locator":"section:2:paragraph:7","page":3,"page_estimated":true}}]}
                """);

        get(owner, project, file, "e00001", "").expectStatus().isOk().expectBody()
                .jsonPath("$.data.current.loc.locator").isEqualTo("section:2:paragraph:7")
                .jsonPath("$.data.current.loc.page").isEqualTo(3)
                .jsonPath("$.data.current.loc.page_estimated").isEqualTo(true);
    }

    @Test
    @DisplayName("첫·마지막 요소의 없는 이웃은 빈 배열이고 표의 행·열과 병합 정보를 반환한다")
    void returnsBoundariesAndTable() {
        long file = file(project, "표.pdf");
        parsing(file, "SUCCEEDED", null);
        serve(parsedKey(project, file), DOCUMENT);

        get(owner, project, file, "e00008", "").expectStatus().isOk().expectBody()
                .jsonPath("$.data.before.length()").isEqualTo(0)
                .jsonPath("$.data.after[0].elementId").isEqualTo("e00003");
        get(owner, project, file, "e00001", "").expectStatus().isOk().expectBody()
                .jsonPath("$.data.before[0].elementId").isEqualTo("e00003")
                .jsonPath("$.data.after.length()").isEqualTo(0)
                .jsonPath("$.data.current.table.rows").isEqualTo(2)
                .jsonPath("$.data.current.table.cols").isEqualTo(2)
                .jsonPath("$.data.current.table.cells[0].cs").isEqualTo(2);
        get(owner, project, file, "e00003", "?context=0").expectStatus().isOk().expectBody()
                .jsonPath("$.data.before.length()").isEqualTo(0)
                .jsonPath("$.data.after.length()").isEqualTo(0);
        get(owner, project, file, "e99999", "").expectStatus().isNotFound();
    }

    @Test
    @DisplayName("동일한 요소 ID와 인용문이 여러 RFP에 있어도 지정한 파일의 이웃만 반환한다")
    void isolatesRfpFiles() {
        long first = file(project, "첫 RFP.pdf");
        long second = file(project, "둘째 RFP.pdf");
        parsing(first, "SUCCEEDED", null);
        parsing(second, "SUCCEEDED", null);
        String versionedRoot = "dev/2026.12.03/projects/" + project + "/files/" + second + "/" + UUID.randomUUID();
        db.sql("UPDATE project_files SET storage_key = :key WHERE id = :file")
                .bind("key", versionedRoot + "/source.pdf").bind("file", second)
                .fetch().rowsUpdated().block(TIMEOUT);
        serve(parsedKey(project, first), DOCUMENT);
        serve(versionedRoot + "/file-jobs/v1/parsed/doc.json", DOCUMENT.replace("운영 계획", "기술 계획"));

        get(owner, project, first, "e00003", "").expectStatus().isOk().expectBody()
                .jsonPath("$.data.before[0].text").isEqualTo("운영 계획");
        get(owner, project, second, "e00003", "").expectStatus().isOk().expectBody()
                .jsonPath("$.data.before[0].text").isEqualTo("기술 계획")
                .jsonPath("$.data.current.text").isEqualTo("복구한다. 복구한다.");
    }

    @Test
    @DisplayName("미인증·타인·프로젝트 불일치·삭제·파싱 미완료 요청은 S3에 접근하지 않는다")
    void rejectsBeforeS3() {
        long file = file(project, "보호 대상.pdf");
        long pending = file(project, "파싱 대기.pdf");
        long otherProject = project(owner);
        parsing(file, "SUCCEEDED", null);
        parsing(pending, "PENDING", null);

        client.get().uri(ELEMENT_PATH, project, file, "e00003").exchange().expectStatus().isUnauthorized();
        get(user(), project, file, "e00003", "").expectStatus().isNotFound();
        get(owner, otherProject, file, "e00003", "").expectStatus().isNotFound();
        get(owner, project, pending, "e00003", "").expectStatus().isNotFound();
        get(owner, project, file, "e00003", "?context=2").expectStatus().isBadRequest();

        db.sql("UPDATE project_files SET deleted_at = now() WHERE id = :file")
                .bind("file", file).fetch().rowsUpdated().block(TIMEOUT);
        get(owner, project, file, "e00003", "").expectStatus().isNotFound();

        long activeFile = file(project, "삭제 프로젝트.pdf");
        parsing(activeFile, "SUCCEEDED", null);
        db.sql("UPDATE projects SET deleted_at = now() WHERE id = :project")
                .bind("project", project).fetch().rowsUpdated().block(TIMEOUT);
        get(owner, project, activeFile, "e00003", "").expectStatus().isNotFound();
        verifyNoInteractions(s3);
    }

    @Test
    @DisplayName("S3 객체 없음과 손상된 파싱본을 구분하고 응답에 저장 키를 노출하지 않는다")
    void handlesArtifactErrors() {
        long absent = file(project, "객체 없음.pdf");
        long malformed = file(project, "손상.pdf");
        parsing(absent, "SUCCEEDED", null);
        parsing(malformed, "SUCCEEDED", null);
        when(s3.getObject(argThat((GetObjectRequest request) -> request != null
                        && request.key().equals(parsedKey(project, absent))),
                org.mockito.ArgumentMatchers.<AsyncResponseTransformer<GetObjectResponse, ResponsePublisher<GetObjectResponse>>>any()))
                .thenReturn(CompletableFuture.failedFuture(
                        S3Exception.builder().statusCode(404).message("private/storage/path").build()));
        serve(parsedKey(project, malformed), "{\"elements\":[{\"id\":");

        get(owner, project, absent, "e00003", "").expectStatus().isNotFound().expectBody()
                .jsonPath("$.message").isEqualTo("문서 원문 요소를 찾을 수 없습니다.");
        get(owner, project, malformed, "e00003", "").expectStatus().isEqualTo(503).expectBody()
                .jsonPath("$.message").isEqualTo("문서 원문을 읽을 수 없습니다.");
    }

    @Test
    @DisplayName("현재 요소와 앞뒤 문맥을 찾으면 다운로드의 나머지를 취소한다")
    void cancelsBodyAfterReadingWindow() throws InterruptedException {
        long file = file(project, "스트리밍.pdf");
        parsing(file, "SUCCEEDED", null);
        var canceled = new CountDownLatch(1);
        // Jackson의 읽기 버퍼는 채우되 뒤따르는 객체 데이터는 완료하지 않는다.
        String partial = DOCUMENT.substring(0, DOCUMENT.indexOf("], \"assets\"")) + " ".repeat(16 * 1024);
        var prefix = ByteBuffer.wrap(partial.getBytes(StandardCharsets.UTF_8));
        serve(parsedKey(project, file), null,
                Flux.just(prefix).concatWith(Flux.never()).doOnCancel(canceled::countDown));

        get(owner, project, file, "e00003", "").expectStatus().isOk().expectBody()
                .jsonPath("$.data.current.elementId").isEqualTo("e00003")
                .jsonPath("$.data.after[0].elementId").isEqualTo("e00001");
        assertThat(canceled.await(2, TimeUnit.SECONDS)).isTrue();
    }

    @Test
    @DisplayName("S3 헤더 또는 실제 다운로드가 64 MiB를 넘으면 스트림을 취소하고 503을 반환한다")
    void rejectsOversizedBodies() throws InterruptedException {
        long reported = file(project, "용량 헤더.pdf");
        long streamed = file(project, "용량 스트림.pdf");
        parsing(reported, "SUCCEEDED", null);
        parsing(streamed, "SUCCEEDED", null);
        var reportedCanceled = new CountDownLatch(1);
        var streamedCanceled = new CountDownLatch(1);
        serve(parsedKey(project, reported), 64L * 1024 * 1024 + 1,
                Flux.<ByteBuffer>never().doOnCancel(reportedCanceled::countDown));

        byte[] spaces = new byte[64 * 1024];
        Arrays.fill(spaces, (byte) ' ');
        var body = Flux.just(ByteBuffer.wrap(new byte[]{'{'}))
                .concatWith(Flux.range(0, 1024).map(index -> ByteBuffer.wrap(spaces)))
                .concatWith(Flux.never())
                .doOnCancel(streamedCanceled::countDown);
        serve(parsedKey(project, streamed), null, body);

        get(owner, project, reported, "e00003", "").expectStatus().isEqualTo(503);
        get(owner, project, streamed, "e00003", "").expectStatus().isEqualTo(503);
        assertThat(reportedCanceled.await(2, TimeUnit.SECONDS)).isTrue();
        assertThat(streamedCanceled.await(2, TimeUnit.SECONDS)).isTrue();
    }

    @Test
    @DisplayName("S3 응답이 일부 도착한 뒤 다운로드가 실패하면 503을 반환한다")
    void handlesDownloadFailureAfterPartialBody() {
        long file = file(project, "전송 실패.pdf");
        parsing(file, "SUCCEEDED", null);
        var prefix = ByteBuffer.wrap("{\"elements\":[{\"id\":".getBytes(StandardCharsets.UTF_8));
        var body = Flux.just(prefix).concatWith(Flux.<ByteBuffer>error(new IOException("stream disconnected"))
                .delaySubscription(Duration.ofMillis(30)));
        serve(parsedKey(project, file), null, body);

        get(owner, project, file, "e00003", "").expectStatus().isEqualTo(503).expectBody()
                .jsonPath("$.message").isEqualTo("문서 원문을 읽을 수 없습니다.");
    }

    @Test
    @DisplayName("셀 좌표가 없거나 병합 범위가 표를 벗어나면 503을 반환한다")
    void rejectsInvalidTableCoordinates() {
        long noRow = file(project, "행 좌표 없음.pdf");
        long spanOutOfBounds = file(project, "병합 범위 오류.pdf");
        parsing(noRow, "SUCCEEDED", null);
        parsing(spanOutOfBounds, "SUCCEEDED", null);
        serve(parsedKey(project, noRow), DOCUMENT.replace("\"r\":0,", ""));
        serve(parsedKey(project, spanOutOfBounds), DOCUMENT.replace("\"cs\":2", "\"cs\":3"));

        get(owner, project, noRow, "e00001", "").expectStatus().isEqualTo(503);
        get(owner, project, spanOutOfBounds, "e00001", "").expectStatus().isEqualTo(503);
    }

    private WebTestClient.ResponseSpec get(long user, long projectId, long fileId, String element, String query) {
        return client.get().uri(ELEMENT_PATH + query, projectId, fileId, element)
                .headers(headers -> headers.setBearerAuth(jwt.createAccessToken(user, 0))).exchange();
    }

    private void serve(String key, String document) {
        byte[] data = document.getBytes(StandardCharsets.UTF_8);
        int middle = data.length / 2;
        serve(key, (long) data.length, Flux.defer(() -> Flux.just(
                ByteBuffer.wrap(data, 0, middle).slice(),
                ByteBuffer.wrap(data, middle, data.length - middle).slice())));
    }

    private void serve(String key, Long contentLength, Publisher<ByteBuffer> body) {
        when(s3.getObject(argThat((GetObjectRequest request) -> request != null && key.equals(request.key())),
                org.mockito.ArgumentMatchers.<AsyncResponseTransformer<GetObjectResponse, ResponsePublisher<GetObjectResponse>>>any()))
                .thenAnswer(invocation -> {
                    var headers = GetObjectResponse.builder().contentLength(contentLength).build();
                    return CompletableFuture.completedFuture(new ResponsePublisher<>(headers, SdkPublisher.adapt(body)));
                });
    }

    private long user() {
        return db.sql("INSERT INTO users (email, password, name) VALUES (:email, 'unused', 'Owner') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(TIMEOUT);
    }

    private long project(long user) {
        return db.sql("INSERT INTO projects(user_id, title) VALUES (:user, :title) RETURNING id")
                .bind("user", user).bind("title", "원문 조회 " + UUID.randomUUID()).mapValue(Long.class).one().block(TIMEOUT);
    }

    private long file(long projectId, String name) {
        String key = ProjectFileFixtures.insertPdf(db, projectId, "RFP", name, "UPLOADED");
        return db.sql("SELECT id FROM project_files WHERE storage_key = :key")
                .bind("key", key).mapValue(Long.class).one().block(TIMEOUT);
    }

    private long parsedFile(DocumentFormat format) {
        var reserved = files.reserve(project, owner, ProjectFileType.RFP, "문서." + format.extension(),
                new InspectedFile(100, "a".repeat(64), format), null, 1).block(TIMEOUT);
        files.markUploadedAndEnqueueParsing(reserved.fileId(), project, owner, reserved.storageKey(), 1).block(TIMEOUT);
        db.sql("UPDATE project_file_parsing_jobs SET status = 'SUCCEEDED' WHERE file_id = :file")
                .bind("file", reserved.fileId()).fetch().rowsUpdated().block(TIMEOUT);
        return reserved.fileId();
    }

    private void parsing(long file, String status, String key) {
        var statement = db.sql("""
                INSERT INTO project_file_parsing_jobs (file_id, status, doc_json_key)
                VALUES (:file, :status, :key)
                """).bind("file", file).bind("status", status);
        (key == null ? statement.bindNull("key", String.class) : statement.bind("key", key))
                .fetch().rowsUpdated().block(TIMEOUT);
    }

    private static String parsedKey(long project, long file) {
        return "projects/" + project + "/files/" + file + "/file-jobs/v1/parsed/doc.json";
    }
}
