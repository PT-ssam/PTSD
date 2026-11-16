package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.global.security.JwtService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.reactive.server.WebTestClient;
import software.amazon.awssdk.core.async.AsyncRequestBody;
import software.amazon.awssdk.services.s3.S3AsyncClient;
import software.amazon.awssdk.services.s3.model.DeleteObjectRequest;
import software.amazon.awssdk.services.s3.model.DeleteObjectResponse;
import software.amazon.awssdk.services.s3.model.PutObjectRequest;
import software.amazon.awssdk.services.s3.model.PutObjectResponse;
import tools.jackson.databind.ObjectMapper;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "aws.s3.enabled=true", "aws.s3.region=ap-northeast-2", "aws.s3.bucket=test-project-files",
        "spring.webflux.multipart.max-disk-usage-per-part=400MB", "spring.webflux.multipart.max-parts=1"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
class ProjectHttpIntegrationTest {

    private static final String PROJECT = "/api/project";
    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @LocalServerPort int port;
    @Autowired DatabaseClient database;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @MockitoBean S3AsyncClient s3;

    private WebTestClient client;
    private long owner;

    @BeforeEach
    void setUp() {
        client = WebTestClient.bindToServer().baseUrl("http://localhost:" + port)
                .responseTimeout(TIMEOUT).build();
        owner = createUser();
    }

    @Test
    void storesSeoulNoonAndReturnsNullForProjectsWithoutDate() {
        create(Map.of("title", "First", "presentationAt", "2026-12-31T14:59:59Z"));
        create(Map.of("title", "Second", "presentationAt", "2026-12-31T15:00:00Z"));
        create(Map.of("title", "Undated"));
        mutate(HttpMethod.POST, PROJECT).bodyValue(Map.of("title", "Invalid", "presentationAt", "2026-12-09"))
                .exchange().expectStatus().isBadRequest();

        client.get().uri("/api/projects").headers(headers -> headers.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .exchange().expectStatus().isOk().expectBody()
                .jsonPath("$.data.length()").isEqualTo(3)
                .jsonPath("$.data[0].presentationAt").isEqualTo(null)
                .jsonPath("$.data[1].presentationAt").isEqualTo("2027-01-01T03:00:00Z")
                .jsonPath("$.data[2].presentationAt").isEqualTo("2026-12-31T03:00:00Z");
    }

    @Test
    void listsOnlyFilesOfAnActiveOwnedProject() {
        String projectId = create(Map.of("title", "Empty"));
        files(projectId, owner).expectStatus().isOk().expectBody().jsonPath("$.data").isEmpty();
        files(projectId, createUser()).expectStatus().isNotFound();
        files(Long.toString(Long.MAX_VALUE), owner).expectStatus().isNotFound();
        client.get().uri(PROJECT + "/{id}/files", projectId).exchange().expectStatus().isUnauthorized();

        database.sql("UPDATE projects SET deleted_at = CURRENT_TIMESTAMP WHERE id = :id")
                .bind("id", Long.parseLong(projectId)).then().block(TIMEOUT);
        files(projectId, owner).expectStatus().isNotFound();
    }

    @Test
    void reportsFileTypeOnFailureAndCompletesAfterRetryingOnlyThatFile() {
        AtomicBoolean failProposal = new AtomicBoolean(true);
        when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class))).thenAnswer(invocation -> {
            PutObjectRequest request = invocation.getArgument(0);
            if (request.key().contains("/PROPOSAL/") && failProposal.getAndSet(false)) {
                return CompletableFuture.failedFuture(new IllegalStateException("S3 test failure"));
            }
            return CompletableFuture.completedFuture(PutObjectResponse.builder().build());
        });
        String id = create(Map.of("title", "Retry proposal"));
        upload(id, "EXPECTED_QA", "%PDF-qa").expectStatus().isCreated();
        upload(id, "RFP", "%PDF-rfp").expectStatus().isCreated();
        upload(id, "PROPOSAL", "%PDF-proposal").expectStatus().isEqualTo(503).expectBody()
                .jsonPath("$.data.fileType").isEqualTo("PROPOSAL");

        files(id, owner).expectStatus().isOk().expectBody()
                .jsonPath("$.data[0].fileType").isEqualTo("RFP")
                .jsonPath("$.data[1].fileType").isEqualTo("PROPOSAL")
                .jsonPath("$.data[1].status").isEqualTo("UPLOADING")
                .jsonPath("$.data[1].storageKey").doesNotExist()
                .jsonPath("$.data[2].fileType").isEqualTo("EXPECTED_QA");
        mutate(HttpMethod.POST, PROJECT + "/" + id + "/complete").exchange().expectStatus().isEqualTo(409)
                .expectBody().jsonPath("$.data.fileType").doesNotExist();

        upload(id, "PROPOSAL", "%PDF-proposal").expectStatus().isCreated().expectBody()
                .jsonPath("$.data.fileType").isEqualTo("PROPOSAL")
                .jsonPath("$.data.status").isEqualTo("UPLOADED");
        upload(id, "PROPOSAL", "%PDF-proposal").expectStatus().isOk();
        mutate(HttpMethod.POST, PROJECT + "/" + id + "/complete").exchange().expectStatus().isOk()
                .expectBody().jsonPath("$.data.status").isEqualTo("PROCESSING");
    }

    @Test
    void preservesKnownFileTypeForInvalidPdfAndMissingFilePart() {
        String id = create(Map.of("title", "Invalid file"));
        upload(id, "PROPOSAL", "not a pdf").expectStatus().isEqualTo(415).expectBody()
                .jsonPath("$.data.fileType").isEqualTo("PROPOSAL");
        upload(id, "PROPOSAL", null).expectStatus().isBadRequest().expectBody()
                .jsonPath("$.data.fileType").isEqualTo("PROPOSAL");
        upload(id, "UNKNOWN", "%PDF-proposal").expectStatus().isBadRequest().expectBody()
                .jsonPath("$.data.fileType").doesNotExist();
    }

    @Test
    void replacesPresentationOnReadyProjectWithoutSessions() {
        String id = createReadyProjectWithPresentation();
        String originalKey = presentationKey(id);

        upload(id, "PRESENTATION", "%PDF-new").expectStatus().isOk().expectBody()
                .jsonPath("$.data.status").isEqualTo("UPLOADED")
                .jsonPath("$.data.fileType").isEqualTo("PRESENTATION");
        assertThat(presentationKey(id)).isNotEqualTo(originalKey);
        verify(s3).deleteObject(DeleteObjectRequest.builder().bucket("test-project-files").key(originalKey).build());
    }

    @Test
    void keepsOriginalPresentationWhenS3RejectsReplacement() {
        String id = createReadyProjectWithPresentation();
        String originalKey = presentationKey(id);
        when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("S3 test failure")));

        upload(id, "PRESENTATION", "%PDF-new").expectStatus().isEqualTo(503);
        assertThat(presentationKey(id)).isEqualTo(originalKey);
        verify(s3, never()).deleteObject(DeleteObjectRequest.builder().bucket("test-project-files").key(originalKey).build());
    }

    @Test
    void replacesPresentationReservationAfterTheFirstUploadFailed() {
        when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("S3 test failure")))
                .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
        when(s3.deleteObject(any(DeleteObjectRequest.class)))
                .thenReturn(CompletableFuture.completedFuture(DeleteObjectResponse.builder().build()));
        String id = create(Map.of("title", "Retry presentation with a different file"));
        upload(id, "PRESENTATION", "%PDF-original").expectStatus().isEqualTo(503);
        String originalKey = presentationKey(id);

        upload(id, "PRESENTATION", "%PDF-new").expectStatus().isCreated().expectBody()
                .jsonPath("$.data.status").isEqualTo("UPLOADED");
        assertThat(presentationKey(id)).isNotEqualTo(originalKey);
    }

    @Test
    void rejectsReplacementWhenAnEndedSessionExists() {
        String id = createReadyProjectWithPresentation();
        String originalKey = presentationKey(id);
        database.sql("""
                INSERT INTO sessions (project_id, user_id, status) VALUES (:id, :owner, 'ENDED')
                """).bind("id", Long.parseLong(id)).bind("owner", owner).then().block(TIMEOUT);

        upload(id, "PRESENTATION", "%PDF-new").expectStatus().isEqualTo(409)
                .expectBody().jsonPath("$.data.fileType").isEqualTo("PRESENTATION");
        assertThat(presentationKey(id)).isEqualTo(originalKey);
        verify(s3, never()).deleteObject(any(DeleteObjectRequest.class));
    }

    @Test
    void rejectsReplacementIfFirstSessionCommitsWhileTheNewFileIsUploading() throws Exception {
        String id = createReadyProjectWithPresentation();
        String originalKey = presentationKey(id);
        var uploading = new CountDownLatch(1);
        var s3Result = new CompletableFuture<PutObjectResponse>();
        when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class))).thenAnswer(invocation -> {
            uploading.countDown();
            return s3Result;
        });

        var replacement = CompletableFuture.runAsync(() ->
                upload(id, "PRESENTATION", "%PDF-new").expectStatus().isEqualTo(409));
        try {
            assertThat(uploading.await(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS)).isTrue();
            mutate(HttpMethod.POST, "/api/sessions").bodyValue(Map.of("projectId", Long.parseLong(id)))
                    .exchange().expectStatus().isCreated();
        } finally {
            s3Result.complete(PutObjectResponse.builder().build());
        }
        replacement.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS);
        assertThat(presentationKey(id)).isEqualTo(originalKey);
        verify(s3, never()).deleteObject(DeleteObjectRequest.builder().bucket("test-project-files").key(originalKey).build());
    }

    private String createReadyProjectWithPresentation() {
        when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
        when(s3.deleteObject(any(DeleteObjectRequest.class)))
                .thenReturn(CompletableFuture.completedFuture(DeleteObjectResponse.builder().build()));
        String id = create(Map.of("title", "Presentation replacement"));
        upload(id, "PRESENTATION", "%PDF-original").expectStatus().isCreated();
        database.sql("UPDATE projects SET status = 'READY' WHERE id = :id")
                .bind("id", Long.parseLong(id)).then().block(TIMEOUT);
        return id;
    }

    private String presentationKey(String id) {
        return database.sql("""
                SELECT storage_key FROM project_files WHERE project_id = :id AND file_type = 'PRESENTATION'
                """).bind("id", Long.parseLong(id)).mapValue(String.class).one().block(TIMEOUT);
    }

    private long createUser() {
        return database.sql("INSERT INTO users (email, password, name) VALUES (:email, 'unused', 'Owner') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(TIMEOUT);
    }

    private String create(Map<String, String> body) {
        byte[] response = mutate(HttpMethod.POST, PROJECT).bodyValue(body).exchange()
                .expectStatus().isCreated().expectBody().returnResult().getResponseBody();
        return mapper.readTree(response).path("data").path("projectId").asString();
    }

    private WebTestClient.ResponseSpec files(String id, long userId) {
        return client.get().uri(PROJECT + "/{id}/files", id)
                .headers(headers -> headers.setBearerAuth(jwt.createAccessToken(userId, 0))).exchange();
    }

    private WebTestClient.ResponseSpec upload(String id, String type, String contents) {
        // 테스트 클라이언트가 이벤트 루프에서 multipart 경계용 난수를 읽지 않도록 고정한다.
        String boundary = "test-project-pdf";
        String part = contents == null
                ? "Content-Disposition: form-data; name=\"wrongPart\"\r\n\r\nmissing file"
                : "Content-Disposition: form-data; name=\"file\"; filename=\"document.pdf\"\r\n"
                        + "Content-Type: application/pdf\r\n\r\n" + contents;
        byte[] body = ("--" + boundary + "\r\n" + part + "\r\n--" + boundary + "--\r\n")
                .getBytes(StandardCharsets.US_ASCII);
        return mutate(HttpMethod.PUT, PROJECT + "/" + id + "/files/" + type)
                .contentType(MediaType.parseMediaType("multipart/form-data; boundary=" + boundary))
                .bodyValue(body).exchange();
    }

    private WebTestClient.RequestBodySpec mutate(HttpMethod method, String path) {
        var csrf = client.get().uri("/api/user/csrf").exchange().expectStatus().isOk()
                .expectBody().returnResult();
        String token = mapper.readTree(csrf.getResponseBody()).path("data").path("token").asString();
        return client.method(method).uri(path)
                .headers(headers -> headers.setBearerAuth(jwt.createAccessToken(owner, 0)))
                .cookie("XSRF-TOKEN", csrf.getResponseCookies().getFirst("XSRF-TOKEN").getValue())
                .header("X-XSRF-TOKEN", token);
    }
}
