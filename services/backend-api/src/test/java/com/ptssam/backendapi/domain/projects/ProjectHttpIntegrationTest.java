package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.global.security.JwtService;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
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
import java.security.MessageDigest;
import java.time.Duration;
import java.util.HexFormat;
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
@DisplayName("[API] 프로젝트 · 생성·파일 업로드·조회·등록 완료")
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

    @Nested
    @DisplayName("프로젝트 생성·목록 조회")
    class ProjectCreation {

        @Test
        @DisplayName("발표일을 한국 정오로 저장하고 미지정 날짜는 null로 반환한다")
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
    }

    @Nested
    @DisplayName("GET /api/project/{projectId}/files · 파일 조회")
    class FileList {

        @Test
        @DisplayName("활성 상태인 본인 프로젝트의 파일만 조회한다")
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
    }

    @Nested
    @DisplayName("파일 업로드 · 검증·재시도·중복 요청")
    class FileUpload {

        @Test
        @DisplayName("실패한 파일 종류를 반환하고 해당 파일 재시도 후 등록을 완료한다")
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
        @DisplayName("잘못된 PDF와 파일 누락 오류에 문서 종류를 포함한다")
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
        @DisplayName("RFP를 복수 저장하고 같은 파일 재전송 시 기존 ID를 반환한다")
        void storesMultipleRfpsAndReusesTheSameFileOnReplay() {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "Multiple RFPs"));
            String first = uploadedId(upload(id, "RFP", "%PDF-first").expectStatus().isCreated());
            String second = uploadedId(upload(id, "RFP", "%PDF-second").expectStatus().isCreated());
            assertThat(second).isNotEqualTo(first);
            assertThat(uploadedId(upload(id, "RFP", "%PDF-first").expectStatus().isOk())).isEqualTo(first);
            files(id, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(2)
                    .jsonPath("$.data[0].fileId").isEqualTo(first)
                    .jsonPath("$.data[1].fileId").isEqualTo(second)
                    .jsonPath("$.data[0].status").isEqualTo("UPLOADED");
        }

        @Test
        @DisplayName("제안서와 예상 Q&A는 종류별 한 개로 제한한다")
        void keepsSingleFileConstraintsForOtherTypes() {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "Single documents"));
            for (String type : new String[]{"PROPOSAL", "EXPECTED_QA"}) {
                String fileId = uploadedId(upload(id, type, "%PDF-original").expectStatus().isCreated());
                assertThat(uploadedId(upload(id, type, "%PDF-original").expectStatus().isOk())).isEqualTo(fileId);
                upload(id, type, "%PDF-other").expectStatus().isEqualTo(409).expectBody()
                        .jsonPath("$.data.fileType").isEqualTo(type);
            }
        }

        @Test
        @DisplayName("실패한 RFP 재시도 시 기존 파일과 예약 ID를 보존한다")
        void retriesFailedRfpWithoutDuplicatingOtherFiles() {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()))
                    .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("S3 failure")))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "Retry RFP"));
            String first = uploadedId(upload(id, "RFP", "%PDF-first").expectStatus().isCreated());
            upload(id, "RFP", "%PDF-second").expectStatus().isEqualTo(503);
            byte[] pending = files(id, owner).expectStatus().isOk().expectBody().returnResult().getResponseBody();
            String reservedId = mapper.readTree(pending).path("data").get(1).path("fileId").asString();
            assertThat(uploadedId(upload(id, "RFP", "%PDF-second").expectStatus().isCreated())).isEqualTo(reservedId);
            files(id, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(2)
                    .jsonPath("$.data[0].fileId").isEqualTo(first)
                    .jsonPath("$.data[1].status").isEqualTo("UPLOADED");
        }

        @Test
        @DisplayName("서로 다른 RFP 동시 업로드는 각각 201과 새 ID를 반환한다")
        void acceptsConcurrentDistinctRfps() throws Exception {
            verifyConcurrentRfps("%PDF-second", false);
        }

        @Test
        @DisplayName("동일 RFP 동시 업로드는 201과 200 및 같은 ID를 반환한다")
        void deduplicatesConcurrentIdenticalRfps() throws Exception {
            verifyConcurrentRfps("%PDF-first", true);
        }
    }

    @Nested
    @DisplayName("발표자료 교체 · 기존 파일 보존·세션 경합")
    class PresentationReplacement {

        @Test
        @DisplayName("세션 기록이 없는 준비 완료 프로젝트의 발표자료를 교체한다")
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
        @DisplayName("S3 교체 실패 시 기존 발표자료를 보존한다")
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
        @DisplayName("최초 업로드 실패 후 발표자료 예약을 교체한다")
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
        @DisplayName("종료된 세션이 있으면 발표자료 교체를 거절한다")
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
        @DisplayName("발표자료 업로드 중 세션이 생성되면 교체를 거절한다")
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
    }

    @Nested
    @DisplayName("POST /api/project/{projectId}/complete · 등록 완료")
    class Completion {

        @Test
        @DisplayName("완료 API는 복수 RFP와 제안서로 Q&A 없이 분석을 시작한다")
        void completesMultipleRfpsWithoutQaThroughHttp() {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "Multiple RFP completion"));
            upload(id, "RFP", "%PDF-first").expectStatus().isCreated();
            upload(id, "RFP", "%PDF-second").expectStatus().isCreated();
            upload(id, "PROPOSAL", "%PDF-proposal").expectStatus().isCreated();

            mutate(HttpMethod.POST, PROJECT + "/" + id + "/complete")
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.status").isEqualTo("PROCESSING");
        }

        @Test
        @DisplayName("완료 API는 RFP 세 개로 필수 제안서를 대신할 수 없다")
        void rejectsThreeRfpsThroughHttp() {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "Missing proposal"));
            for (int index = 0; index < 3; index++) {
                upload(id, "RFP", "%PDF-rfp-" + index).expectStatus().isCreated();
            }
            mutate(HttpMethod.POST, PROJECT + "/" + id + "/complete")
                    .exchange().expectStatus().isEqualTo(409);
        }

        @Test
        @DisplayName("선택 파일의 S3 업로드 중에는 완료를 거절하고 저장 후 재요청은 성공한다")
        void completionWaitsForOptionalUpload() throws Exception {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "Pending optional upload"));
            upload(id, "RFP", "%PDF-rfp").expectStatus().isCreated();
            upload(id, "PROPOSAL", "%PDF-proposal").expectStatus().isCreated();

            var enteredS3 = new CountDownLatch(1);
            var stored = new CompletableFuture<PutObjectResponse>();
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenAnswer(invocation -> {
                        enteredS3.countDown();
                        return stored;
                    });
            var upload = CompletableFuture.runAsync(() ->
                    upload(id, "PRESENTATION", "%PDF-slides").expectStatus().isCreated());
            try {
                assertThat(enteredS3.await(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS)).isTrue();
                mutate(HttpMethod.POST, PROJECT + "/" + id + "/complete")
                        .exchange().expectStatus().isEqualTo(409);
            } finally {
                stored.complete(PutObjectResponse.builder().build());
            }
            upload.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS);
            mutate(HttpMethod.POST, PROJECT + "/" + id + "/complete")
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.status").isEqualTo("PROCESSING");
            // 완료 후 늦게 도착한 새 RFP는 등록할 수 없다.
            upload(id, "RFP", "%PDF-late").expectStatus().isEqualTo(409);
        }
    }

    private void verifyConcurrentRfps(String secondContents, boolean sameContent) throws Exception {
        String id = create(Map.of("title", "Concurrent RFPs"));
        var enteredS3 = new CountDownLatch(2);
        var stored = new CompletableFuture<PutObjectResponse>();
        when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class))).thenAnswer(invocation -> {
            enteredS3.countDown();
            return stored;
        });
        var first = CompletableFuture.supplyAsync(() -> upload(id, "RFP", "%PDF-first")
                .expectStatus().is2xxSuccessful().expectBody().returnResult());
        var second = CompletableFuture.supplyAsync(() -> upload(id, "RFP", secondContents)
                .expectStatus().is2xxSuccessful().expectBody().returnResult());
        try {
            assertThat(enteredS3.await(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS)).isTrue();
        } finally {
            stored.complete(PutObjectResponse.builder().build());
        }
        var firstResult = first.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS);
        var secondResult = second.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS);
        assertThat(new int[]{firstResult.getStatus().value(), secondResult.getStatus().value()})
                .containsExactlyInAnyOrder(sameContent ? new int[]{201, 200} : new int[]{201, 201});

        var firstFile = mapper.readTree(firstResult.getResponseBody()).path("data");
        var secondFile = mapper.readTree(secondResult.getResponseBody()).path("data");
        String firstId = firstFile.path("fileId").asString();
        String secondId = secondFile.path("fileId").asString();
        assertThat(firstId.equals(secondId)).isEqualTo(sameContent);
        assertThat(firstFile.path("status").asString()).isEqualTo("UPLOADED");
        assertThat(secondFile.path("status").asString()).isEqualTo("UPLOADED");

        var requests = ArgumentCaptor.forClass(PutObjectRequest.class);
        verify(s3, org.mockito.Mockito.times(2)).putObject(requests.capture(), any(AsyncRequestBody.class));
        String firstKey = expectedRfpKey(id, "%PDF-first");
        String secondKey = expectedRfpKey(id, secondContents);
        assertThat(requests.getAllValues()).extracting(PutObjectRequest::key)
                .containsExactlyInAnyOrder(firstKey, secondKey);

        var rows = database.sql("""
                SELECT storage_key, status FROM project_files
                WHERE project_id = :id AND file_type = 'RFP'
                """).bind("id", Long.parseLong(id)).fetch().all().collectList().block(TIMEOUT);
        assertThat(rows).hasSize(sameContent ? 1 : 2);
        assertThat(rows).allSatisfy(row -> assertThat(row.get("status")).isEqualTo("UPLOADED"));
        assertThat(rows).extracting(row -> row.get("storage_key"))
                .containsExactlyInAnyOrder(sameContent
                        ? new String[]{firstKey} : new String[]{firstKey, secondKey});
        files(id, owner).expectStatus().isOk().expectBody()
                .jsonPath("$.data.length()").isEqualTo(sameContent ? 1 : 2);
    }

    private String expectedRfpKey(String projectId, String contents) throws Exception {
        byte[] digest = MessageDigest.getInstance("SHA-256")
                .digest(contents.getBytes(StandardCharsets.US_ASCII));
        return "projects/" + projectId + "/RFP/" + HexFormat.of().formatHex(digest) + ".pdf";
    }

    private String uploadedId(WebTestClient.ResponseSpec response) {
        byte[] body = response.expectBody().returnResult().getResponseBody();
        return mapper.readTree(body).path("data").path("fileId").asString();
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
