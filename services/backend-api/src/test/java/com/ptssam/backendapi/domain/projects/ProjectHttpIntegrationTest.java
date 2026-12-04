package com.ptssam.backendapi.domain.projects;

import com.ptssam.backendapi.domain.projects.repository.ProjectRepository;
import com.ptssam.backendapi.domain.projects.dto.PreparationProgress;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import com.ptssam.backendapi.support.TestHttp;
import com.ptssam.backendapi.global.security.JwtService;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.projects.service.ProjectService;
import org.springframework.transaction.ReactiveTransactionManager;
import org.springframework.transaction.reactive.TransactionalOperator;
import reactor.core.publisher.Sinks;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.reactive.server.WebTestClient;
import org.springframework.web.server.ResponseStatusException;
import software.amazon.awssdk.core.async.AsyncRequestBody;
import software.amazon.awssdk.services.s3.S3AsyncClient;
import software.amazon.awssdk.services.s3.model.DeleteObjectRequest;
import software.amazon.awssdk.services.s3.model.PutObjectRequest;
import software.amazon.awssdk.services.s3.model.PutObjectResponse;
import tools.jackson.databind.ObjectMapper;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.OffsetDateTime;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.function.Supplier;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT, properties = {
        "app.document-jobs.callback-token=" + DocumentJobHttpIntegrationTest.WORKER_TOKEN,
        "aws.s3.enabled=true", "aws.s3.region=ap-northeast-2", "aws.s3.bucket=test-project-files",
        "spring.webflux.multipart.max-disk-usage-per-part=400MB", "spring.webflux.multipart.max-parts=1"
})
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[API] 프로젝트 · 생성·삭제·파일 업로드·조회·등록 완료")
class ProjectHttpIntegrationTest {

    private static final String PROJECT = "/api/project";
    private static final Duration TIMEOUT = Duration.ofSeconds(10);

    @LocalServerPort int port;
    @Autowired DatabaseClient database;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @Autowired ProjectService projects;
    @Autowired ReactiveStringRedisTemplate redis;
    @Autowired ProjectRepository projectRepository;
    @Autowired ReactiveTransactionManager transactionManager;
    @MockitoBean S3AsyncClient s3;

    private WebTestClient client;
    private long owner;

    @BeforeEach
    void setUp() {
        client = TestHttp.client(port, TIMEOUT);
        owner = createUser();
    }

    @Nested
    @DisplayName("프로젝트 생성·목록 조회")
    class ProjectCreation {

        @Test
        @DisplayName("제목의 앞뒤 공백을 제거하고 중복을 검사한다")
        void rejectsEquivalentTitleForTheSameOwner() {
            List<String> titles = List.of("Plan A", "plan A", "PlanA", "Plan  A");
            titles.forEach(title -> create(Map.of("title", "\t " + title + " ")));

            assertTitleConflict(mutate(HttpMethod.POST, PROJECT).bodyValue(Map.of("title", " Plan A ")).exchange());
            long otherOwner = createUser();
            mutate(HttpMethod.POST, PROJECT).headers(h -> h.setBearerAuth(jwt.createAccessToken(otherOwner, 0)))
                    .bodyValue(Map.of("title", "Plan A")).exchange().expectStatus().isCreated();

            assertThat(database.sql("SELECT title FROM projects WHERE user_id = :owner")
                    .bind("owner", owner).mapValue(String.class).all().collectList().block(TIMEOUT))
                    .containsExactlyInAnyOrderElementsOf(titles);
        }

        @Test
        @DisplayName("비활성 사용자의 생성 요청은 이름 충돌과 구분한다")
        void distinguishesInactiveOwnerFromTitleConflict() {
            String title = "탈퇴 전 제안";
            create(Map.of("title", title));
            database.sql("UPDATE users SET deleted_at = CURRENT_TIMESTAMP WHERE id = :owner")
                    .bind("owner", owner).fetch().rowsUpdated().block(TIMEOUT);

            assertThatThrownBy(() -> projects.create(owner, title, null).block(TIMEOUT))
                    .isInstanceOfSatisfying(ResponseStatusException.class,
                            error -> assertThat(error.getStatusCode()).isEqualTo(HttpStatus.UNAUTHORIZED));
        }

        @Test
        @DisplayName("동시에 같은 제목으로 생성하면 한 건만 저장된다")
        void createsOnlyOneProjectForConcurrentExactTitles() throws Exception {
            var body = Map.of("title", "동시 생성");
            assertThat(raceProjectRequests(
                    () -> mutate(HttpMethod.POST, PROJECT).bodyValue(body).exchange(),
                    () -> mutate(HttpMethod.POST, PROJECT).bodyValue(body).exchange()))
                    .containsExactlyInAnyOrder(201, 409);

            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(1);
        }

        @Test
        @DisplayName("업로드된 파일의 파싱 작업이 PENDING이면 파싱 완료 수는 0이다")
        void excludesPendingJobsFromParsedCount() {
            String id = create(Map.of("title", "파싱 대기"));
            String key = ProjectFileFixtures.insertPdf(database, Long.parseLong(id), "RFP", "pending.pdf", "UPLOADED");
            insertParsingJob(key, "PENDING", null);

            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].projectId").isEqualTo(id)
                    .jsonPath("$.data[0].uploadedFileCount").isEqualTo(1)
                    .jsonPath("$.data[0].parsedFileCount").isEqualTo(0);
        }

        @Test
        @DisplayName("파싱·임베딩·적재 성공은 각각 집계하고 대기·실패·취소 파일은 성공 수에서 제외한다")
        void countsEachFileStageSeparately() {
            String id = create(Map.of("title", "파일별 문서 진행"));
            long project = Long.parseLong(id);
            String indexed = ProjectFileFixtures.insertPdf(database, project, "RFP", "indexed.pdf", "UPLOADED");
            String indexPending = ProjectFileFixtures.insertPdf(database, project, "RFP", "index-pending.pdf", "UPLOADED");
            String indexFailed = ProjectFileFixtures.insertPdf(database, project, "RFP", "index-failed.pdf", "UPLOADED");
            String embedFailed = ProjectFileFixtures.insertPdf(database, project, "RFP", "embed-failed.pdf", "UPLOADED");
            String canceled = ProjectFileFixtures.insertPdf(database, project, "RFP", "canceled.pdf", "UPLOADED");
            String parsing = ProjectFileFixtures.insertPdf(database, project, "RFP", "parsing.pdf", "UPLOADED");
            insertEmbeddingJob(indexed, "SUCCEEDED", "SUCCEEDED");
            insertEmbeddingJob(indexPending, "SUCCEEDED", "PENDING");
            insertEmbeddingJob(indexFailed, "SUCCEEDED", "FAILED");
            insertEmbeddingJob(embedFailed, "FAILED", "");
            insertEmbeddingJob(canceled, "SUCCEEDED", "SUCCEEDED");
            insertParsingJob(parsing, "PROCESSING", null);
            database.sql("UPDATE project_files SET deleted_at = CURRENT_TIMESTAMP WHERE storage_key = :key")
                    .bind("key", canceled).then().block(TIMEOUT);

            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].projectId").isEqualTo(id)
                    .jsonPath("$.data[0].uploadedFileCount").isEqualTo(5)
                    .jsonPath("$.data[0].parsedFileCount").isEqualTo(4)
                    .jsonPath("$.data[0].embeddedFileCount").isEqualTo(3)
                    .jsonPath("$.data[0].indexedFileCount").isEqualTo(1)
                    .jsonPath("$.data[0].fileIndexingEnabled").isEqualTo(false);
        }

        @Test
        @DisplayName("준비된 프로젝트에서 리비전 키가 있는 추가·수정 질문 작업만 진행 상태에 반영한다")
        void reportsActiveCustomQuestionsWithoutChangingProjectReadiness() {
            long project = Long.parseLong(create(Map.of("title", "질문을 추가할 프로젝트")));
            long initial = insertPersonaGeneration(project, false);
            database.sql("UPDATE projects SET initial_persona_set_id = :initial WHERE id = :project")
                    .bind("initial", initial).bind("project", project).then().block(TIMEOUT);
            assertQuestionGeneration(project, "UPLOADING", false);
            finishPersonaGeneration(initial);
            database.sql("UPDATE projects SET status = 'READY' WHERE id = :project")
                    .bind("project", project).then().block(TIMEOUT);
            assertQuestionGeneration(project, "READY", false);

            // 공개된 최초 구성과 ID가 달라도 리비전 키가 없으면 커스텀 작업으로 집계하지 않는다.
            insertPersonaGeneration(project, false);
            long other = projects.create(createUser(), "다른 사용자 프로젝트", null).block(TIMEOUT);
            insertPersonaGeneration(other, true);
            assertQuestionGeneration(project, "READY", false);

            long revision = insertPersonaGeneration(project, true);
            assertQuestionGeneration(project, "READY", true);
            database.sql("UPDATE persona_generation_jobs SET status = 'DISPATCHED' WHERE persona_set_id = :set")
                    .bind("set", revision).then().block(TIMEOUT);
            assertQuestionGeneration(project, "READY", true);
            finishPersonaGeneration(revision);
            assertQuestionGeneration(project, "READY", false);
        }

        @Test
        void progressUsesFileCountsThenCurrentDraftAndQuestionAttempts() {
            long project = Long.parseLong(create(Map.of("title", "준비 진행률")));
            database.sql("UPDATE projects SET status = 'PROCESSING' WHERE id = :p")
                    .bind("p", project).then().block(TIMEOUT);
            String file = ProjectFileFixtures.insertPdf(database, project, "RFP", "progress.pdf", "UPLOADED");
            UUID draft = database.sql("""
                    INSERT INTO project_document_jobs(project_id, files, status) VALUES (:p, '[]', 'DISPATCHED')
                    RETURNING job_id
                    """).bind("p", project).mapValue(UUID.class).one().block(TIMEOUT);
            String draftKey = "ptssam:prep:draft-raw:" + draft;
            putProgress(draftKey, "99");
            assertProgress(project, "FILE_ANALYSIS", 0);
            insertEmbeddingJob(file, "SUCCEEDED", "PENDING");
            for (int[] sample : new int[][]{{0, 25}, {49, 49}, {50, 50}, {75, 65}, {99, 79}}) {
                putProgress(draftKey, Integer.toString(sample[0]));
                assertProgress(project, sample[0] < 50 ? "PERSONA_GENERATION" : "QUESTION_GENERATION", sample[1]);
            }

            long initial = insertPersonaGeneration(project, false);
            String question = questionKey(initial);
            putProgress(question + "1", "99");
            // The same project with indexing enabled still has one of three file steps outstanding.
            var indexedDetail = projectRepository.findOwnedDetail(project, owner, false, true).block(TIMEOUT);
            assertThat(indexedDetail.key()).isNull();
            assertThat(indexedDetail.resolve().apply(null).preparationProgress())
                    .satisfies(progress -> {
                        assertThat(progress.stage()).isEqualTo(PreparationProgress.Stage.FILE_ANALYSIS);
                        assertThat(progress.percent()).isEqualTo(16);
                    });
            assertProgress(project, "QUESTION_GENERATION", 99);
            database.sql("UPDATE persona_generation_jobs SET attempt_no = 2 WHERE persona_set_id = :s")
                    .bind("s", initial).then().block(TIMEOUT);
            assertProgress(project, "QUESTION_GENERATION", 80);
            finishPersonaGeneration(initial);
            database.sql("UPDATE projects SET status = 'READY', initial_persona_set_id = :s WHERE id = :p")
                    .bind("s", initial).bind("p", project).then().block(TIMEOUT);
            assertProgress(project, "READY", 100);

            long custom = insertPersonaGeneration(project, true);
            putProgress(questionKey(custom) + "1", "37");
            assertProgress(project, "QUESTION_REGENERATION", 37);
            String uri = PROJECT + "/" + project + "/persona-sets/" + custom + "/status";
            client.get().uri(uri).headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody().jsonPath("$.data.progressPercent").isEqualTo(37);
            String customTracking = questionKey(custom).substring("ptssam:prep:".length());
            redis.delete(questionKey(custom) + "1").block(TIMEOUT);
            client.get().uri(uri).headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody().jsonPath("$.data.progressPercent").isEmpty()
                    .jsonPath("$.data.trackingKey").isEqualTo(customTracking + "1");
            database.sql("UPDATE persona_generation_jobs SET attempt_no = 2 WHERE persona_set_id = :s")
                    .bind("s", custom).then().block(TIMEOUT);
            client.get().uri(uri).headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody().jsonPath("$.data.trackingKey").isEqualTo(customTracking + "2");
            finishPersonaGeneration(custom);
            client.get().uri(uri).headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody().jsonPath("$.data.progressPercent").isEqualTo(100);
            assertProgress(project, "READY", 100);
        }

        @Test
        void progressBatchOmitsInaccessibleIdsAndRejectsOversizedRequests() {
            long own = Long.parseLong(create(Map.of("title", "active")));
            long trash = Long.parseLong(create(Map.of("title", "deleted")));
            projects.delete(owner, trash).block(TIMEOUT);
            long foreign = projects.create(createUser(), "another owner", null).block(TIMEOUT);
            String path = "/api/projects/preparation-progress?ids=";
            client.get().uri(path + trash + "," + foreign + "," + own + "," + own)
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0))).exchange().expectStatus().isOk()
                    .expectBody().jsonPath("$.data.length()").isEqualTo(1)
                    .jsonPath("$.data[0].projectId").isEqualTo(Long.toString(own))
                    .jsonPath("$.data[0].status").isEqualTo("UPLOADING")
                    .jsonPath("$.data[0].preparationProgress").isEmpty();
            client.get().uri(path + String.join(",", java.util.Collections.nCopies(51, "1")))
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0))).exchange().expectStatus().isBadRequest();
        }

        private String questionKey(long set) {
            return "ptssam:prep:question:" + database.sql("""
                    SELECT persona_generation_job_id FROM persona_generation_jobs WHERE persona_set_id = :s
                    """).bind("s", set).mapValue(UUID.class).one().block(TIMEOUT) + ":";
        }

        private void putProgress(String key, String value) {
            redis.opsForValue().set(key, value, Duration.ofMinutes(2)).block(TIMEOUT);
        }

        private void assertProgress(long project, String stage, int percent) {
            for (String path : java.util.List.of("/api/projects", PROJECT + "/" + project,
                    "/api/projects/preparation-progress?ids=" + project)) {
                String progress = path.startsWith("/api/projects") ? "$.data[0].preparationProgress" : "$.data.preparationProgress";
                client.get().uri(path).headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                        .exchange().expectStatus().isOk().expectBody()
                        .jsonPath(progress + ".trackingKey").isNotEmpty()
                        .jsonPath(progress + ".stage").isEqualTo(stage)
                        .jsonPath(progress + ".percent").isEqualTo(percent);
            }
        }

        private void assertQuestionGeneration(long project, String status, boolean generating) {
            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].projectId").isEqualTo(Long.toString(project))
                    .jsonPath("$.data[0].status").isEqualTo(status)
                    .jsonPath("$.data[0].personaQuestionsGenerating").isEqualTo(generating);
        }

        private long insertPersonaGeneration(long project, boolean revision) {
            return database.sql("""
                    WITH new_set AS (
                        INSERT INTO persona_sets (project_id, revision_key)
                        VALUES (:project, CASE WHEN :revision THEN sha256(convert_to(gen_random_uuid()::text, 'UTF8')) END)
                        RETURNING persona_set_id
                    )
                    INSERT INTO persona_generation_jobs (persona_set_id)
                    SELECT persona_set_id FROM new_set RETURNING persona_set_id
                    """).bind("project", project).bind("revision", revision).mapValue(Long.class).one().block(TIMEOUT);
        }

        private void finishPersonaGeneration(long set) {
            database.sql("""
                    UPDATE persona_generation_jobs SET status = 'SUCCEEDED', completed_at = CURRENT_TIMESTAMP
                    WHERE persona_set_id = :set
                    """).bind("set", set).then().block(TIMEOUT);
        }

        @Test
        @DisplayName("인증 없이 프로젝트 목록을 요청하면 401을 반환한다")
        void requiresAuthenticationToListProjects() {
            client.get().uri("/api/projects").exchange().expectStatus().isUnauthorized();
        }

        @Test
        @DisplayName("시작 순서가 뒤집혀도 연습·실전 통틀어 평가 완료 순서로 최신·직전 점수를 반환한다")
        void selectsScoresByCompletionAcrossModes() {
            String project = create(Map.of("title", "최근 평가 점수"));
            insertSession(project, "PRACTICE", "ENDED", "2026-11-15T05:00:00Z");
            insertEvaluation(project, "REAL", "2026-11-16T05:00:00Z", "2026-11-23T05:00:00Z",
                    "{\"LOGIC\":10}");
            String latest = insertEvaluation(project, "PRACTICE", "2026-11-17T05:00:00Z",
                    "2026-11-24T05:00:00Z", "{\"ACCURACY\":6,\"LOGIC\":6,\"PERSUASIVENESS\":6,\"ATTITUDE\":7}");
            String previous = insertEvaluation(project, "REAL", "2026-11-19T05:00:00Z",
                    "2026-11-23T05:00:00Z", "{\"ACCURACY\":null,\"LOGIC\":8,\"PERSUASIVENESS\":9,\"ATTITUDE\":9}");
            insertEvaluation(project, "REAL", "2026-11-20T05:00:00Z", "2026-11-25T05:00:00Z",
                    "{\"ACCURACY\":null,\"LOGIC\":\"10\",\"OTHER\":10}");

            byte[] history = client.get().uri(PROJECT + "/" + project + "/sessions?mode=PRACTICE")
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody().returnResult().getResponseBody();
            var historySession = mapper.readTree(history).path("data").path(0);
            assertThat(historySession.path("sessionId").asString()).isEqualTo(latest);
            int historyRoundNumber = historySession.path("roundNumber").asInt();
            assertThat(historyRoundNumber).isEqualTo(2);

            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].projectId").isEqualTo(project)
                    .jsonPath("$.data[0].latestScore.sessionId").isEqualTo(latest)
                    .jsonPath("$.data[0].latestScore.sessionNo").isEqualTo(historyRoundNumber)
                    .jsonPath("$.data[0].latestScore.mode").isEqualTo("PRACTICE")
                    .jsonPath("$.data[0].latestScore.metrics.accuracy").isEqualTo(6)
                    .jsonPath("$.data[0].latestScore.metrics.logic").isEqualTo(6)
                    .jsonPath("$.data[0].latestScore.metrics.persuasion").isEqualTo(6)
                    .jsonPath("$.data[0].latestScore.metrics.attitude").isEqualTo(7)
                    .jsonPath("$.data[0].latestScore.average").isEqualTo(6.3)
                    .jsonPath("$.data[0].previousScore.sessionId").isEqualTo(previous)
                    .jsonPath("$.data[0].previousScore.sessionNo").isEqualTo(2)
                    .jsonPath("$.data[0].previousScore.mode").isEqualTo("REAL")
                    .jsonPath("$.data[0].previousScore.metrics.accuracy").hasJsonPath()
                    .jsonPath("$.data[0].previousScore.metrics.accuracy").isEqualTo(null)
                    .jsonPath("$.data[0].previousScore.average").isEqualTo(8.7)
                    .jsonPath("$.data[0].scoringSession").hasJsonPath()
                    .jsonPath("$.data[0].scoringSession").isEqualTo(null);
        }

        @Test
        @DisplayName("평가 중인 여러 회차 중 최근 시작한 회차를 점수와 분리해 반환한다")
        void returnsLatestScoringSessionSeparately() {
            long preparing = Long.parseLong(create(Map.of("title", "질문 생성 중")));
            database.sql("UPDATE projects SET status = 'PROCESSING' WHERE id = :p")
                    .bind("p", preparing).then().block(TIMEOUT);
            long generation = insertPersonaGeneration(preparing, false);
            putProgress(questionKey(generation) + "1", "60");
            String project = create(Map.of("title", "평가 중"));
            String finished = insertEvaluation(project, "PRACTICE", "2026-11-17T05:00:00Z",
                    "2026-11-20T05:00:00Z", "{\"LOGIC\":8}");
            insertEvaluation(project, "REAL", "2026-11-20T05:00:00Z", null, "{}");
            String scoring = insertEvaluation(project, "PRACTICE", "2026-11-21T05:00:00Z", null,
                    "{\"LOGIC\":10}");
            database.sql("""
                    UPDATE evaluation_jobs SET progress_attempt_no = attempt_no, progress_percent = 48
                    WHERE session_id = :id
                    """).bind("id", Long.parseLong(scoring)).fetch().rowsUpdated().block(TIMEOUT);

            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].latestScore.sessionId").isEqualTo(finished)
                    .jsonPath("$.data[0].latestScore.average").isEqualTo(8.0)
                    .jsonPath("$.data[0].previousScore").hasJsonPath()
                    .jsonPath("$.data[0].previousScore").isEqualTo(null)
                    .jsonPath("$.data[0].scoringSession.sessionId").isEqualTo(scoring)
                    .jsonPath("$.data[0].scoringSession.sessionNo").isEqualTo(2)
                    .jsonPath("$.data[0].scoringSession.mode").isEqualTo("PRACTICE")
                    .jsonPath("$.data[0].scoringSession.progress").isEqualTo(48);

            String progressBatch = "/api/projects/preparation-progress?ids=" + project + "," + preparing;
            client.get().uri(progressBatch).headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].projectId").isEqualTo(Long.toString(preparing))
                    .jsonPath("$.data[0].preparationProgress.stage").isEqualTo("QUESTION_GENERATION")
                    .jsonPath("$.data[0].preparationProgress.percent").isEqualTo(92)
                    .jsonPath("$.data[0].scoringSession").hasJsonPath()
                    .jsonPath("$.data[0].scoringSession").isEqualTo(null)
                    .jsonPath("$.data[1].projectId").isEqualTo(project)
                    .jsonPath("$.data[1].scoringSession.sessionId").isEqualTo(scoring)
                    .jsonPath("$.data[1].scoringSession.sessionNo").isEqualTo(2)
                    .jsonPath("$.data[1].scoringSession.mode").isEqualTo("PRACTICE")
                    .jsonPath("$.data[1].scoringSession.progress").isEqualTo(48)
                    .jsonPath("$.data[1].latestScore").doesNotHaveJsonPath()
                    .jsonPath("$.data[1].fileCounts").doesNotHaveJsonPath();

            database.sql("UPDATE evaluation_jobs SET attempt_no = attempt_no + 1 WHERE session_id = :id")
                    .bind("id", Long.parseLong(scoring)).fetch().rowsUpdated().block(TIMEOUT);
            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].scoringSession.progress").hasJsonPath()
                    .jsonPath("$.data[0].scoringSession.progress").isEqualTo(null);
            client.get().uri(progressBatch).headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[1].scoringSession.progress").hasJsonPath()
                    .jsonPath("$.data[1].scoringSession.progress").isEqualTo(null);
        }

        @Test
        @DisplayName("보고서 없는 평가 대기 회차도 진행률 null로 반환한다")
        void returnsQueuedScoringSessionWithoutReport() {
            String project = create(Map.of("title", "평가 대기"));
            String queued = insertSession(project, "REAL", "EVALUATING", "2026-11-21T05:00:00Z");
            database.sql("INSERT INTO evaluation_jobs (session_id, status) VALUES (:id, 'PENDING')")
                    .bind("id", Long.parseLong(queued)).then().block(TIMEOUT);

            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].latestScore").hasJsonPath()
                    .jsonPath("$.data[0].latestScore").isEqualTo(null)
                    .jsonPath("$.data[0].scoringSession.sessionId").isEqualTo(queued)
                    .jsonPath("$.data[0].scoringSession.sessionNo").isEqualTo(1)
                    .jsonPath("$.data[0].scoringSession.mode").isEqualTo("REAL")
                    .jsonPath("$.data[0].scoringSession.progress").hasJsonPath()
                    .jsonPath("$.data[0].scoringSession.progress").isEqualTo(null);
        }

        @ParameterizedTest
        @ValueSource(booleans = {true, false})
        @DisplayName("채점 성공이나 실패가 확정되면 목록에서 진행 중 회차가 사라진다")
        void hidesScoringSessionAfterEvaluation(boolean succeeded) {
            String project = create(Map.of("title", "채점 종료"));
            String session = insertSession(project, "REAL", "EVALUATING", "2026-11-21T05:00:00Z");
            UUID jobId = database.sql("""
                    INSERT INTO evaluation_jobs (session_id, status, dispatch_attempts, progress_attempt_no, progress_percent)
                    VALUES (:id, 'DISPATCHED', 1, 1, 99) RETURNING job_id
                    """).bind("id", Long.parseLong(session)).mapValue(UUID.class).one().block(TIMEOUT);
            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].scoringSession.progress").isEqualTo(99);

            var result = succeeded
                    ? Map.of("attemptNo", 1, "status", "SUCCEEDED", "reportVersion", "ptssam.report/v1",
                            "report", Map.of("sessionId", session, "questions", List.of(), "summary", Map.of("LOGIC", 8)))
                    : Map.of("attemptNo", 1, "status", "FAILED", "errorCode", "EVALUATION_LLM_FAILED");
            client.post().uri("/api/internal/evaluation-jobs/{jobId}/result", jobId)
                    .headers(h -> h.setBearerAuth(DocumentJobHttpIntegrationTest.WORKER_TOKEN))
                    .contentType(MediaType.APPLICATION_JSON).bodyValue(result)
                    .exchange().expectStatus().isNoContent();

            var body = client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].scoringSession").hasJsonPath()
                    .jsonPath("$.data[0].scoringSession").isEqualTo(null);
            if (succeeded) {
                body.jsonPath("$.data[0].latestScore.sessionId").isEqualTo(session);
            } else {
                body.jsonPath("$.data[0].latestScore").hasJsonPath()
                        .jsonPath("$.data[0].latestScore").isEqualTo(null);
            }
            client.get().uri("/api/projects/preparation-progress?ids=" + project)
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].scoringSession").hasJsonPath()
                    .jsonPath("$.data[0].scoringSession").isEqualTo(null);
        }

        @Test
        @DisplayName("같은 사용자의 프로젝트별 점수를 구분하고 채점값이 없으면 점수를 null로 반환한다")
        void returnsScoresForEachProjectAndNullForUnscoredProject() {
            String first = create(Map.of("title", "첫 번째 점수"));
            String second = create(Map.of("title", "두 번째 점수"));
            String unscored = create(Map.of("title", "점수 없음"));
            insertEvaluation(first, "REAL", "2026-11-19T05:00:00Z", "2026-11-23T05:00:00Z", "{\"LOGIC\":9}");
            insertEvaluation(second, "PRACTICE", "2026-11-20T05:00:00Z", "2026-11-24T05:00:00Z", "{\"ATTITUDE\":6}");
            insertEvaluation(unscored, "REAL", "2026-11-21T05:00:00Z", "2026-11-25T05:00:00Z", "{}");

            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(3)
                    .jsonPath("$.data[0].projectId").isEqualTo(unscored)
                    .jsonPath("$.data[0].latestScore").hasJsonPath()
                    .jsonPath("$.data[0].latestScore").isEqualTo(null)
                    .jsonPath("$.data[0].previousScore").hasJsonPath()
                    .jsonPath("$.data[0].previousScore").isEqualTo(null)
                    .jsonPath("$.data[1].projectId").isEqualTo(second)
                    .jsonPath("$.data[1].latestScore.average").isEqualTo(6.0)
                    .jsonPath("$.data[2].projectId").isEqualTo(first)
                    .jsonPath("$.data[2].latestScore.average").isEqualTo(9.0);
        }

        private String insertEvaluation(String project, String mode, String startedAt, String completedAt, String summary) {
            var insert = database.sql("""
                    WITH session_row AS (
                        INSERT INTO sessions (project_id, user_id, mode, status, started_at, ended_at)
                        VALUES (:project, :owner, CAST(:mode AS session_mode), CAST(:sessionStatus AS session_status),
                                CAST(:startedAt AS timestamptz), CAST(:startedAt AS timestamptz))
                        RETURNING id, ended_at
                    ), job_row AS (
                        INSERT INTO evaluation_jobs (session_id, status, created_at, completed_at)
                        SELECT id, CAST(:jobStatus AS evaluation_job_status), ended_at, CAST(:completedAt AS timestamptz)
                        FROM session_row
                        RETURNING session_id
                    )
                    INSERT INTO session_reports (session_id, report_version, report)
                    SELECT session_id, 'ptssam.report/v1', jsonb_build_object('summary', CAST(:summary AS jsonb))
                    FROM job_row
                    RETURNING session_id
                    """).bind("project", Long.parseLong(project)).bind("owner", owner).bind("mode", mode)
                    .bind("startedAt", OffsetDateTime.parse(startedAt))
                    .bind("sessionStatus", completedAt == null ? "EVALUATING" : "EVALUATED")
                    .bind("jobStatus", completedAt == null ? "DISPATCHED" : "SUCCEEDED")
                    .bind("summary", summary);
            insert = completedAt == null ? insert.bindNull("completedAt", OffsetDateTime.class)
                    : insert.bind("completedAt", OffsetDateTime.parse(completedAt));
            return insert.mapValue(Long.class).one().block(TIMEOUT).toString();
        }

        @Test
        @DisplayName("프로젝트별 파일과 평가 상태를 포함한 연습·실전 시작 회차를 집계한다")
        void countsFilesAndStartedSessionsPerProject() {
            long project = Long.parseLong(create(Map.of("title", "연습 중")));
            String empty = create(Map.of("title", "신규"));
            String first = ProjectFileFixtures.insertPdf(database, project, "RFP", "first.pdf", "UPLOADED");
            String second = ProjectFileFixtures.insertPdf(database, project, "RFP", "second.pdf", "UPLOADED");
            String failed = ProjectFileFixtures.insertPdf(database, project, "PROPOSAL", "proposal.pdf", "UPLOADED");
            ProjectFileFixtures.insertPdf(database, project, "EXPECTED_QA", "qa.pdf", "UPLOADED");
            ProjectFileFixtures.insertPdf(database, project, "ADDITIONAL", "extra.pdf", "UPLOADING");
            insertParsingJob(first, "SUCCEEDED", null);
            insertParsingJob(second, "PROCESSING", null);
            insertParsingJob(failed, "FAILED", "DOCUMENT_PARSE_FAILED");
            database.sql("""
                    INSERT INTO sessions (project_id, user_id, mode, status, started_at)
                    VALUES (:project, :owner, 'PRACTICE', 'IN_PROGRESS', '2026-11-19T14:00:00+09:00'),
                           (:project, :owner, 'PRACTICE', 'PAUSED', '2026-11-17T14:00:00+09:00'),
                           (:project, :owner, 'REAL', 'ENDED', '2026-11-18T14:00:00+09:00'),
                           (:project, :owner, 'PRACTICE', 'EVALUATING', '2026-11-16T14:00:00+09:00'),
                           (:project, :owner, 'PRACTICE', 'ENDED', '2026-11-13T14:00:00+09:00'),
                           (:project, :owner, 'REAL', 'EVALUATED', '2026-11-15T14:00:00+09:00'),
                           (:project, :owner, 'REAL', 'EVALUATION_FAILED', '2026-11-14T14:00:00+09:00'),
                           (:project, :owner, 'PRACTICE', 'READY', NULL),
                           (:project, :owner, 'REAL', 'READY', NULL)
                    """).bind("project", project).bind("owner", owner).then().block(TIMEOUT);

            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(2)
                    .jsonPath("$.data[0].projectId").isEqualTo(empty)
                    .jsonPath("$.data[0].fileCounts").isEqualTo(Map.of("RFP", 0, "PROPOSAL", 0, "EXPECTED_QA", 0, "ADDITIONAL", 0))
                    .jsonPath("$.data[0].uploadedFileCount").isEqualTo(0)
                    .jsonPath("$.data[0].parsedFileCount").isEqualTo(0)
                    .jsonPath("$.data[0].sessionCount").isEqualTo(0)
                    .jsonPath("$.data[0].sessionCounts.PRACTICE").isEqualTo(0)
                    .jsonPath("$.data[0].sessionCounts.REAL").isEqualTo(0)
                    .jsonPath("$.data[0].latestScore").hasJsonPath()
                    .jsonPath("$.data[0].latestScore").isEqualTo(null)
                    .jsonPath("$.data[0].lastSessionStartedAt").hasJsonPath()
                    .jsonPath("$.data[0].lastSessionStartedAt").isEqualTo(null)
                    .jsonPath("$.data[1].projectId").isEqualTo(Long.toString(project))
                    .jsonPath("$.data[1].fileCounts").isEqualTo(Map.of("RFP", 2, "PROPOSAL", 1, "EXPECTED_QA", 1, "ADDITIONAL", 1))
                    .jsonPath("$.data[1].uploadedFileCount").isEqualTo(4)
                    .jsonPath("$.data[1].parsedFileCount").isEqualTo(1)
                    .jsonPath("$.data[1].sessionCount").isEqualTo(7)
                    .jsonPath("$.data[1].sessionCounts.PRACTICE").isEqualTo(4)
                    .jsonPath("$.data[1].sessionCounts.REAL").isEqualTo(3)
                    .jsonPath("$.data[1].latestScore").hasJsonPath()
                    .jsonPath("$.data[1].latestScore").isEqualTo(null)
                    .jsonPath("$.data[1].lastSessionStartedAt").isEqualTo("2026-11-19T05:00:00Z");
        }

        @Test
        @DisplayName("타인 프로젝트와 삭제된 내 프로젝트의 파일·회차는 목록과 집계에서 제외한다")
        void excludesOtherUsersAndDeletedProjects() {
            String visible = create(Map.of("title", "조회할 내 프로젝트"));
            long other = projects.create(createUser(), "타인 프로젝트", null).block(TIMEOUT);
            long deleted = projects.create(owner, "삭제할 내 프로젝트", null).block(TIMEOUT);
            for (long hidden : new long[]{other, deleted}) {
                String key = ProjectFileFixtures.insertPdf(database, hidden, "RFP", "hidden.pdf", "UPLOADED");
                insertParsingJob(key, "SUCCEEDED", null);
                database.sql("""
                        INSERT INTO sessions (project_id, user_id, mode, status, started_at)
                        SELECT p.id, p.user_id, modes.mode::session_mode, 'IN_PROGRESS', CURRENT_TIMESTAMP
                        FROM projects p CROSS JOIN (VALUES ('PRACTICE'), ('REAL')) modes(mode)
                        WHERE p.id = :id
                        """).bind("id", hidden).then().block(TIMEOUT);
            }
            database.sql("UPDATE projects SET deleted_at = CURRENT_TIMESTAMP WHERE id = :id")
                    .bind("id", deleted).then().block(TIMEOUT);

            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(1)
                    .jsonPath("$.data[0].projectId").isEqualTo(visible)
                    .jsonPath("$.data[0].fileCounts.RFP").isEqualTo(0)
                    .jsonPath("$.data[0].uploadedFileCount").isEqualTo(0)
                    .jsonPath("$.data[0].parsedFileCount").isEqualTo(0)
                    .jsonPath("$.data[0].sessionCount").isEqualTo(0)
                    .jsonPath("$.data[0].sessionCounts.PRACTICE").isEqualTo(0)
                    .jsonPath("$.data[0].sessionCounts.REAL").isEqualTo(0)
                    .jsonPath("$.data[0].lastSessionStartedAt").isEqualTo(null);
        }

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
    @DisplayName("DELETE /api/project/{projectId} · 프로젝트 소프트 삭제")
    class ProjectDeletion {

        @Test
        @DisplayName("삭제 후 목록과 상세에서 숨기고 파일·파싱 작업·세션은 보존한다")
        void hidesProjectAndPreservesRecords() {
            String projectId = create(Map.of("title", "삭제할 프로젝트"));
            long id = Long.parseLong(projectId);
            String key = ProjectFileFixtures.insertPdf(database, id, "RFP", "source.pdf", "UPLOADED");
            insertParsingJob(key, "PENDING", null);
            database.sql("""
                    INSERT INTO sessions (project_id, user_id, status)
                    VALUES (:id, :user, 'READY')
                    """).bind("id", id).bind("user", owner).then().block(TIMEOUT);

            mutate(HttpMethod.DELETE, PROJECT + "/" + projectId)
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.message").isEqualTo("프로젝트를 삭제했습니다.");

            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
            client.get().uri(PROJECT + "/{id}", projectId).headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isNotFound();
            files(projectId, owner).expectStatus().isNotFound();
            client.get().uri(PROJECT + "/{id}/sessions", projectId)
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isNotFound();

            assertThat(database.sql("""
                    SELECT p.deleted_at, p.status::text, f.storage_key
                    FROM projects p
                    JOIN project_files f ON f.project_id = p.id AND f.deleted_at IS NULL
                    JOIN project_file_parsing_jobs j ON j.file_id = f.id
                    JOIN sessions s ON s.project_id = p.id
                    WHERE p.id = :id AND j.status = 'PENDING' AND s.status = 'READY'
                    """).bind("id", id).fetch().one().block(TIMEOUT))
                    .containsEntry("storage_key", key)
                    .containsEntry("status", "UPLOADING")
                    .hasEntrySatisfying("deleted_at", value -> assertThat(value).isNotNull());
            verify(s3, never()).deleteObject(any(DeleteObjectRequest.class));
        }

        @Test
        @DisplayName("미인증은 401, 타인 소유·없는 ID·이미 삭제된 프로젝트는 404를 반환한다")
        void rejectsUnavailableProjects() {
            String ownId = create(Map.of("title", "내 프로젝트"));
            long otherId = projects.create(createUser(), "타인 프로젝트", null).block(TIMEOUT);

            mutate(HttpMethod.DELETE, PROJECT + "/" + ownId).headers(h -> h.remove("Authorization"))
                    .exchange().expectStatus().isUnauthorized();
            mutate(HttpMethod.DELETE, PROJECT + "/" + otherId).exchange().expectStatus().isNotFound();
            mutate(HttpMethod.DELETE, PROJECT + "/9223372036854775807").exchange().expectStatus().isNotFound();
            mutate(HttpMethod.DELETE, PROJECT + "/" + ownId).exchange().expectStatus().isOk();
            mutate(HttpMethod.DELETE, PROJECT + "/" + ownId).exchange().expectStatus().isNotFound();

            assertThat(database.sql("SELECT deleted_at IS NULL FROM projects WHERE id = :id")
                    .bind("id", otherId).mapValue(Boolean.class).one().block(TIMEOUT)).isTrue();
        }
    }

    @Nested
    @DisplayName("프로젝트 휴지통 · 삭제 목록과 복구")
    class ProjectTrash {

        @Test
        @DisplayName("삭제한 제목은 재사용할 수 있고 복구 충돌 시 기존 제안은 휴지통에 남는다")
        void keepsProjectInTrashWhenItsExactTitleWasReused() {
            var body = Map.of("title", "복구 대상");
            String original = create(body);
            mutate(HttpMethod.DELETE, PROJECT + "/" + original).exchange().expectStatus().isOk();
            String replacement = create(body);

            assertTitleConflict(mutate(HttpMethod.POST, restorePath(original)).exchange());
            trash("").expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(1)
                    .jsonPath("$.data[0].projectId").isEqualTo(original);

            mutate(HttpMethod.DELETE, PROJECT + "/" + replacement).exchange().expectStatus().isOk();
            mutate(HttpMethod.POST, restorePath(original)).exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.projectId").isEqualTo(original);
        }

        @Test
        @DisplayName("복구와 제목 수정이 동시에 같은 제목을 요청하면 한 건만 성공한다")
        void onlyOneWriteWinsWhenRestoreAndRenameRace() throws Exception {
            String title = "복구·수정 경합";
            String original = create(Map.of("title", title));
            mutate(HttpMethod.DELETE, PROJECT + "/" + original).exchange().expectStatus().isOk();
            String other = create(Map.of("title", "수정 전 제목"));

            assertThat(raceProjectRequests(
                    () -> mutate(HttpMethod.POST, restorePath(original)).exchange(),
                    () -> mutate(HttpMethod.PATCH, PROJECT + "/" + other).bodyValue(Map.of("title", title)).exchange()))
                    .containsExactlyInAnyOrder(200, 409);
            assertThat(database.sql("""
                    SELECT count(*) FROM projects WHERE user_id = :owner AND title = :title AND deleted_at IS NULL
                    """).bind("owner", owner).bind("title", title).mapValue(Long.class).one().block(TIMEOUT))
                    .isEqualTo(1L);
        }

        @Test
        @DisplayName("내 삭제 프로젝트만 최신순으로 반환하고 삭제 시각이 같으면 ID로 페이지를 나눈다")
        void listsOwnedTrashInStableOrder() {
            long older = projects.create(owner, "이전에 삭제", null).block(TIMEOUT);
            long first = projects.create(owner, "같은 시각 첫 번째", null).block(TIMEOUT);
            long second = projects.create(owner, "같은 시각 두 번째", null).block(TIMEOUT);
            long other = projects.create(createUser(), "타인 프로젝트", null).block(TIMEOUT);
            projects.create(owner, "활성 프로젝트", null).block(TIMEOUT);

            database.sql("""
                    UPDATE projects SET deleted_at = CASE WHEN id = :older THEN :olderTime ELSE :newerTime END
                    WHERE id IN (:older, :first, :second, :other)
                    """).bind("older", older).bind("first", first).bind("second", second).bind("other", other)
                    .bind("olderTime", OffsetDateTime.parse("2026-11-22T10:05:00Z"))
                    .bind("newerTime", OffsetDateTime.parse("2026-11-23T10:05:00Z"))
                    .then().block(TIMEOUT);

            trash("?size=2").expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(2)
                    .jsonPath("$.data[0].projectId").isEqualTo(Long.toString(second))
                    .jsonPath("$.data[0].title").isEqualTo("같은 시각 두 번째")
                    .jsonPath("$.data[0].deletedAt").isEqualTo("2026-11-23T10:05:00Z")
                    .jsonPath("$.data[1].projectId").isEqualTo(Long.toString(first));
            trash("?page=1&size=2").expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(1)
                    .jsonPath("$.data[0].projectId").isEqualTo(Long.toString(older));
            trash("?page=2&size=2").expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
        }

        @Test
        @DisplayName("복구와 재요청은 기존 상태·파일·회차를 보존하고 프로젝트를 다시 노출한다")
        void restoresOriginalProjectAndAllowsRetry() {
            String projectId = create(Map.of("title", "복구할 프로젝트"));
            long id = Long.parseLong(projectId);
            String key = ProjectFileFixtures.insertPdf(database, id, "RFP", "source.pdf", "UPLOADED");
            database.sql("UPDATE projects SET status = 'READY' WHERE id = :id")
                    .bind("id", id).then().block(TIMEOUT);
            database.sql("""
                    INSERT INTO sessions (project_id, user_id, status, started_at, ended_at)
                    VALUES (:id, :user, 'EVALUATED', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                    """).bind("id", id).bind("user", owner).then().block(TIMEOUT);
            mutate(HttpMethod.DELETE, PROJECT + "/" + projectId).exchange().expectStatus().isOk();

            for (int request = 0; request < 2; request++) {
                mutate(HttpMethod.POST, restorePath(projectId)).exchange().expectStatus().isOk().expectBody()
                        .jsonPath("$.data.projectId").isEqualTo(projectId)
                        .jsonPath("$.data.status").isEqualTo("READY");
            }

            trash("").expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].projectId").isEqualTo(projectId)
                    .jsonPath("$.data[0].sessionCount").isEqualTo(1);
            files(projectId, owner).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(1);
            assertThat(database.sql("SELECT storage_key FROM project_files WHERE project_id = :id")
                    .bind("id", id).mapValue(String.class).one().block(TIMEOUT)).isEqualTo(key);
        }

        @Test
        @DisplayName("인증·CSRF·소유권과 페이지 입력을 확인한다")
        void enforcesAccessAndPagination() {
            long other = projects.create(createUser(), "타인 프로젝트", null).block(TIMEOUT);
            database.sql("UPDATE projects SET deleted_at = CURRENT_TIMESTAMP WHERE id = :id")
                    .bind("id", other).then().block(TIMEOUT);

            client.get().uri("/api/projects/trash").exchange().expectStatus().isUnauthorized();
            trash("?page=-1").expectStatus().isBadRequest();
            trash("?size=0").expectStatus().isBadRequest();
            trash("?size=101").expectStatus().isBadRequest();
            client.post().uri(restorePath(Long.toString(other)))
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isForbidden();
            mutate(HttpMethod.POST, restorePath(Long.toString(other))).exchange().expectStatus().isNotFound();
            mutate(HttpMethod.POST, restorePath(Long.toString(Long.MAX_VALUE))).exchange().expectStatus().isNotFound();
            assertThat(database.sql("SELECT deleted_at IS NOT NULL FROM projects WHERE id = :id")
                    .bind("id", other).mapValue(Boolean.class).one().block(TIMEOUT)).isTrue();
        }

        @Test
        @DisplayName("삭제 트랜잭션이 프로젝트 행을 잡고 있으면 복구가 기다렸다가 적용된다")
        void serializesWithProjectDeletion() throws Exception {
            String projectId = create(Map.of("title", "삭제와 복구가 겹치는 프로젝트"));
            var held = Sinks.<Integer>one();
            var release = Sinks.<Void>one();
            var deleting = TransactionalOperator.create(transactionManager).transactional(
                    database.sql("UPDATE projects SET deleted_at = CURRENT_TIMESTAMP WHERE id = :id RETURNING pg_backend_pid()")
                            .bind("id", Long.parseLong(projectId)).mapValue(Integer.class).one()
                            .doOnNext(held::tryEmitValue).then(release.asMono())).toFuture();
            CompletableFuture<WebTestClient.ResponseSpec> restoring;
            try {
                int holder = held.asMono().block(TIMEOUT);
                restoring = CompletableFuture.supplyAsync(() ->
                        mutate(HttpMethod.POST, restorePath(projectId)).exchange());
                awaitBlockedConnection(holder);
            } finally {
                release.tryEmitEmpty();
                deleting.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS);
            }
            restoring.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS).expectStatus().isOk();
            trash("").expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
        }

        private WebTestClient.ResponseSpec trash(String query) {
            return client.get().uri("/api/projects/trash" + query)
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0))).exchange();
        }

        private String restorePath(String projectId) {
            return PROJECT + "/" + projectId + "/restore";
        }
    }

    private String insertSession(String project, String mode, String status, String startedAt) {
        var insert = database.sql("""
                INSERT INTO sessions (project_id, user_id, mode, status, started_at, ended_at)
                VALUES (:project, :owner, CAST(:mode AS session_mode), CAST(:status AS session_status),
                        CAST(:start AS timestamptz), CAST(:end AS timestamptz))
                RETURNING id
                """).bind("project", Long.parseLong(project)).bind("owner", owner)
                .bind("mode", mode).bind("status", status);
        insert = startedAt == null ? insert.bindNull("start", String.class) : insert.bind("start", startedAt);
        insert = startedAt == null || status.equals("IN_PROGRESS") ? insert.bindNull("end", String.class)
                : insert.bind("end", java.time.Instant.parse(startedAt).plusSeconds(60).toString());
        return insert.mapValue(Long.class).one().block(TIMEOUT).toString();
    }

    @Nested
    @DisplayName("GET /api/project/{projectId}/sessions · 평가 완료 회차 조회")
    class SessionList {

        @Test
        @DisplayName("모드별 시작 순서로 회차를 매기고 평가 완료 세션만 최신순으로 반환한다")
        void numbersAllStartedSessionsBeforeFiltering() {
            String project = create(Map.of("title", "회차 조회"));
            String otherProject = create(Map.of("title", "별도 프로젝트"));
            insertSession(otherProject, "PRACTICE", "EVALUATED", "2026-10-01T00:00:00Z");
            insertSession(project, "PRACTICE", "READY", null);

            String earlier = "2026-10-02T00:00:00Z";
            String later = "2026-10-03T00:00:00Z";
            // 늦게 시작한 세션을 먼저 삽입해 ID 순서와 시작 시각 순서를 구분한다.
            String firstTie = insertSession(project, "PRACTICE", "EVALUATED", later);
            String lastTie = insertSession(project, "PRACTICE", "EVALUATED", later);
            insertSession(project, "PRACTICE", "IN_PROGRESS", earlier);
            insertSession(project, "PRACTICE", "EVALUATING", earlier);
            insertSession(project, "REAL", "ENDED", earlier);
            String realId = insertSession(project, "REAL", "EVALUATED", earlier);

            var newest = expectedSession(lastTie, "PRACTICE", 4, later);
            var next = expectedSession(firstTie, "PRACTICE", 3, later);
            var real = expectedSession(realId, "REAL", 2, earlier);
            sessions(project, "").expectStatus().isOk().expectBody()
                    .jsonPath("$.data").isEqualTo(java.util.List.of(newest, next, real));
            sessions(project, "?mode=PRACTICE").expectStatus().isOk().expectBody()
                    .jsonPath("$.data").isEqualTo(java.util.List.of(newest, next));
            sessions(project, "?mode=REAL").expectStatus().isOk().expectBody()
                    .jsonPath("$.data").isEqualTo(java.util.List.of(real));
        }

        @Test
        @DisplayName("평가 완료 회차가 없으면 빈 배열을 반환하고 알 수 없는 모드는 400을 반환한다")
        void returnsEmptyArrayAndRejectsInvalidMode() {
            String project = create(Map.of("title", "빈 목록"));
            sessions(project, "").expectStatus().isOk().expectBody().jsonPath("$.data").isEqualTo(java.util.List.of());
            insertSession(project, "REAL", "EVALUATING", "2026-10-01T00:00:00Z");
            sessions(project, "?mode=REAL").expectStatus().isOk().expectBody()
                    .jsonPath("$.data").isEqualTo(java.util.List.of());
            sessions(project, "?mode=UNKNOWN").expectStatus().isBadRequest();
        }

        @Test
        @DisplayName("미인증은 401, 타인 소유·존재하지 않거나 삭제된 프로젝트는 404를 반환한다")
        void requiresActiveOwnedProject() {
            String project = create(Map.of("title", "접근 제한"));
            String path = PROJECT + "/" + project + "/sessions";
            client.get().uri(path).exchange().expectStatus().isUnauthorized();
            long other = createUser();
            client.get().uri(path).headers(h -> h.setBearerAuth(jwt.createAccessToken(other, 0)))
                    .exchange().expectStatus().isNotFound();
            sessions(Long.toString(Long.MAX_VALUE), "").expectStatus().isNotFound();
            database.sql("UPDATE projects SET deleted_at = CURRENT_TIMESTAMP WHERE id = :id")
                    .bind("id", Long.parseLong(project)).then().block(TIMEOUT);
            sessions(project, "").expectStatus().isNotFound();
        }

        private WebTestClient.ResponseSpec sessions(String project, String query) {
            return client.get().uri(PROJECT + "/" + project + "/sessions" + query)
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0))).exchange();
        }

        private Map<String, Object> expectedSession(String id, String mode, int round, String startedAt) {
            return Map.of("sessionId", id, "mode", mode, "roundNumber", round, "status", "EVALUATED",
                    "startedAt", startedAt, "endedAt", java.time.Instant.parse(startedAt).plusSeconds(60).toString());
        }
    }

    @Nested
    @DisplayName("GET /api/project/{projectId}/session-scores · 평가 완료 회차 점수")
    class SessionScores {

        @Test
        @DisplayName("보고서가 저장된 평가 완료 회차만 모드별 회차 번호와 요약 점수를 최신순으로 반환한다")
        void returnsEvaluatedSessionsWithReportSummary() {
            String project = create(Map.of("title", "회차 점수"));
            insertSession(project, "PRACTICE", "ENDED", "2026-10-01T00:00:00Z");
            String practice = insertScored(project, "PRACTICE", "2026-10-02T00:00:00Z", """
                    {"summary":{"ACCURACY":5,"LOGIC":3,"PERSUASIVENESS":2,"ATTITUDE":6},"durationMs":94300,
                     "counts":{"questions":3,"followups":1},"rfpConvertedScore":{"total":42.5,"max":100}}
                    """);
            // 정확성이 해당 없음(null)이면 지표는 null, 평균은 나머지 지표로 낸다.
            String real = insertScored(project, "REAL", "2026-10-03T00:00:00Z", """
                    {"summary":{"ACCURACY":null,"LOGIC":8,"PERSUASIVENESS":9,"ATTITUDE":9}}
                    """);
            insertSession(project, "REAL", "EVALUATING", "2026-10-04T00:00:00Z");

            scores(project, "").expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(2)
                    .jsonPath("$.data[0].sessionId").isEqualTo(real)
                    .jsonPath("$.data[0].mode").isEqualTo("REAL")
                    .jsonPath("$.data[0].roundNumber").isEqualTo(1)
                    .jsonPath("$.data[0].metrics.accuracy").isEqualTo(null)
                    .jsonPath("$.data[0].metrics.logic").isEqualTo(8)
                    .jsonPath("$.data[0].average").isEqualTo(8.7)
                    .jsonPath("$.data[0].durationMs").isEqualTo(null)
                    .jsonPath("$.data[0].questionCount").isEqualTo(null)
                    .jsonPath("$.data[1].sessionId").isEqualTo(practice)
                    .jsonPath("$.data[1].roundNumber").isEqualTo(2)
                    .jsonPath("$.data[1].startedAt").isEqualTo("2026-10-02T00:00:00Z")
                    .jsonPath("$.data[1].completedAt").isEqualTo("2026-10-02T00:05:00Z")
                    .jsonPath("$.data[1].metrics.accuracy").isEqualTo(5)
                    .jsonPath("$.data[1].metrics.logic").isEqualTo(3)
                    .jsonPath("$.data[1].metrics.persuasion").isEqualTo(2)
                    .jsonPath("$.data[1].metrics.attitude").isEqualTo(6)
                    .jsonPath("$.data[1].average").isEqualTo(4.0)
                    .jsonPath("$.data[1].durationMs").isEqualTo(94300)
                    .jsonPath("$.data[1].questionCount").isEqualTo(3)
                    .jsonPath("$.data[1].followupCount").isEqualTo(1)
                    .jsonPath("$.data[1].rfpScore").isEqualTo(42.5);
            scores(project, "?mode=PRACTICE").expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(1)
                    .jsonPath("$.data[0].sessionId").isEqualTo(practice);
        }

        @Test
        @DisplayName("회차가 없으면 빈 배열, 알 수 없는 모드는 400, 미인증 401, 타인·삭제 프로젝트는 404를 반환한다")
        void emptyInvalidAndAccessRules() {
            String project = create(Map.of("title", "점수 접근"));
            scores(project, "").expectStatus().isOk().expectBody().jsonPath("$.data").isEqualTo(java.util.List.of());
            scores(project, "?mode=UNKNOWN").expectStatus().isBadRequest();
            String path = PROJECT + "/" + project + "/session-scores";
            client.get().uri(path).exchange().expectStatus().isUnauthorized();
            long other = createUser();
            client.get().uri(path).headers(h -> h.setBearerAuth(jwt.createAccessToken(other, 0)))
                    .exchange().expectStatus().isNotFound();
            database.sql("UPDATE projects SET deleted_at = CURRENT_TIMESTAMP WHERE id = :id")
                    .bind("id", Long.parseLong(project)).then().block(TIMEOUT);
            scores(project, "").expectStatus().isNotFound();
        }

        private WebTestClient.ResponseSpec scores(String project, String query) {
            return client.get().uri(PROJECT + "/" + project + "/session-scores" + query)
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0))).exchange();
        }

        // 평가 완료 회차 + 성공한 평가 작업(시작 5분 뒤 완료) + 보고서
        private String insertScored(String project, String mode, String startedAt, String report) {
            return database.sql("""
                    WITH session_row AS (
                        INSERT INTO sessions (project_id, user_id, mode, status, started_at, ended_at)
                        VALUES (:project, :owner, CAST(:mode AS session_mode), 'EVALUATED',
                                CAST(:startedAt AS timestamptz), CAST(:startedAt AS timestamptz) + INTERVAL '2 minutes')
                        RETURNING id, started_at
                    ), job_row AS (
                        INSERT INTO evaluation_jobs (session_id, status, created_at, completed_at)
                        SELECT id, 'SUCCEEDED', started_at + INTERVAL '2 minutes', started_at + INTERVAL '5 minutes'
                        FROM session_row
                        RETURNING session_id
                    )
                    INSERT INTO session_reports (session_id, report_version, report)
                    SELECT session_id, 'ptssam.report/v1', CAST(:report AS jsonb) FROM job_row
                    RETURNING session_id
                    """).bind("project", Long.parseLong(project)).bind("owner", owner).bind("mode", mode)
                    .bind("startedAt", OffsetDateTime.parse(startedAt)).bind("report", report)
                    .mapValue(Long.class).one().block(TIMEOUT).toString();
        }
    }

    @Nested
    @DisplayName("PATCH /api/project/{projectId} · 제목·발표일 수정")
    class ProjectUpdate {

        private String path;

        @BeforeEach
        void createDatedProject() {
            path = PROJECT + "/" + create(Map.of("title", "기존 제목", "presentationAt", "2026-06-01T03:00:00Z"));
        }

        @Test
        @DisplayName("제목만 수정하면 기존 발표일을 유지한다")
        void changesOnlyTitle() {
            mutate(HttpMethod.PATCH, path).bodyValue(Map.of("title", "새 제목")).exchange().expectStatus().isOk();
            assertStoredInfo("새 제목", "2026-06-01T03:00:00Z");
        }

        @Test
        @DisplayName("제목 수정 시 앞뒤 공백을 제거하고 이름 충돌 시 발표일을 유지한다")
        void keepsStoredInfoOnEquivalentTitleConflict() {
            create(Map.of("title", "중복 제목"));
            mutate(HttpMethod.PATCH, path).bodyValue(Map.of("title", "기존 제목")).exchange().expectStatus().isOk();
            assertTitleConflict(mutate(HttpMethod.PATCH, path)
                    .bodyValue(Map.of("title", " 중복 제목 ", "presentationAt", "2027-01-01T03:00:00Z")).exchange());
            assertStoredInfo("기존 제목", "2026-06-01T03:00:00Z");

            mutate(HttpMethod.PATCH, path).bodyValue(Map.of("title", "\t새  제목 ")).exchange().expectStatus().isOk();
            assertStoredInfo("새  제목", "2026-06-01T03:00:00Z");
        }

        @Test
        @DisplayName("발표일을 null로 보내면 기존 제목을 유지하고 발표일을 해제한다")
        void clearsPresentationDate() {
            mutate(HttpMethod.PATCH, path).contentType(MediaType.APPLICATION_JSON)
                    .bodyValue("{\"presentationAt\":null}").exchange().expectStatus().isOk();
            assertStoredInfo("기존 제목", null);
        }

        @Test
        @DisplayName("타인의 프로젝트 수정은 404를 반환하고 기존 정보를 유지한다")
        void rejectsOtherOwner() {
            long other = createUser();
            mutate(HttpMethod.PATCH, path).headers(h -> h.setBearerAuth(jwt.createAccessToken(other, 0)))
                    .bodyValue(Map.of("title", "새 제목")).exchange().expectStatus().isNotFound();
            assertStoredInfo("기존 제목", "2026-06-01T03:00:00Z");
        }

        @Test
        @DisplayName("삭제된 프로젝트 수정은 404를 반환한다")
        void rejectsDeletedProject() {
            database.sql("UPDATE projects SET deleted_at = CURRENT_TIMESTAMP WHERE id = :id")
                    .bind("id", Long.parseLong(path.substring(path.lastIndexOf('/') + 1)))
                    .fetch().rowsUpdated().block(TIMEOUT);
            mutate(HttpMethod.PATCH, path).bodyValue(Map.of("title", "새 제목")).exchange().expectStatus().isNotFound();
        }

        @Test
        @DisplayName("제목에 U+0000이 있으면 400을 반환하고 제목과 발표일을 유지한다")
        void rejectsNullCharacterInTitle() {
            assertRejectedWithoutChanges(Map.of("title", "새\0제목", "presentationAt", "2027-01-01T03:00:00Z"));
        }

        @ParameterizedTest(name = "{0}")
        @CsvSource({
                "PostgreSQL 하한 미만, -5000-01-01T00:00:00Z",
                "드라이버가 음의 무한대로 바꾸는 마지막 서울 날짜, -4713-12-31T00:00:00Z",
                "PostgreSQL 상한 초과, +294277-01-01T00:00:00Z",
                "OffsetDateTime 최댓값의 서울 날짜 변환 초과, +999999999-12-31T23:59:59.999999999-18:00"
        })
        @DisplayName("저장할 수 없는 ISO 발표일은 400을 반환하고 제목과 발표일을 유지한다")
        void rejectsUnrepresentableDates(String description, String date) {
            assertRejectedWithoutChanges(Map.of("title", "새 제목", "presentationAt", date));
        }

        @ParameterizedTest(name = "{0}")
        @CsvSource({
                "서울 자정 직전, 2026-12-31T14:59:59Z, 2026-12-31T03:00:00Z",
                "서울 자정, 2026-12-31T15:00:00Z, 2027-01-01T03:00:00Z",
                "저장 가능한 첫 서울 날짜, -4712-01-01T00:00:00Z, -4712-01-01T03:32:08Z",
                "저장 가능한 마지막 서울 날짜, +294276-12-31T00:00:00Z, +294276-12-31T03:00:00Z"
        })
        @DisplayName("서울 자정을 기준으로 해당 날짜의 정오를 반환하고 저장한다")
        void storesNoonOfSeoulDate(String description, String input, String expected) {
            mutate(HttpMethod.PATCH, path).bodyValue(Map.of("presentationAt", input)).exchange()
                    .expectStatus().isOk().expectBody().jsonPath("$.data.presentationAt").isEqualTo(expected);
            assertStoredInfo("기존 제목", expected);
        }

        private void assertRejectedWithoutChanges(Map<String, String> body) {
            mutate(HttpMethod.PATCH, path).bodyValue(body).exchange().expectStatus().isBadRequest();
            assertStoredInfo("기존 제목", "2026-06-01T03:00:00Z");
        }

        private void assertStoredInfo(String expectedTitle, String expectedDate) {
            client.get().uri(path).headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data.title").isEqualTo(expectedTitle)
                    .jsonPath("$.data.presentationAt").isEqualTo(expectedDate);
        }
    }

    @Nested
    @DisplayName("GET /api/project/{projectId}/files · 파일 조회")
    class FileList {

        @Test
        @DisplayName("업로드 중인 파일은 UPLOADING이고 파싱 상태와 실패 코드는 null이다")
        void returnsUploadingFileBeforeParsingJobExists() {
            String id = create(Map.of("title", "업로드 진행 중"));
            ProjectFileFixtures.insertPdf(database, Long.parseLong(id), "RFP", "uploading.pdf", "UPLOADING");

            files(id, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(1)
                    .jsonPath("$.data[0].originalName").isEqualTo("uploading.pdf")
                    .jsonPath("$.data[0].status").isEqualTo("UPLOADING")
                    .jsonPath("$.data[0].parsingStatus").hasJsonPath()
                    .jsonPath("$.data[0].parsingStatus").isEqualTo(null)
                    .jsonPath("$.data[0].parsingErrorCode").hasJsonPath()
                    .jsonPath("$.data[0].parsingErrorCode").isEqualTo(null);
        }

        @ParameterizedTest(name = "{index}. {0}")
        @CsvSource({
                "파싱 대기, PENDING",
                "파싱 진행 중, PROCESSING",
                "파싱 성공, SUCCEEDED",
                "오류 코드가 없는 기존 실패 작업, FAILED"
        })
        @DisplayName("업로드 상태와 파싱 상태를 각각 반환한다")
        void returnsParsingStatusWithNullErrorCode(String description, String status) {
            String projectId = create(Map.of("title", description));
            String key = ProjectFileFixtures.insertPdf(database, Long.parseLong(projectId), "RFP", "rfp.pdf", "UPLOADED");
            insertParsingJob(key, status, null);

            files(projectId, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(1)
                    .jsonPath("$.data[0].status").isEqualTo("UPLOADED")
                    .jsonPath("$.data[0].parsingStatus").isEqualTo(status)
                    .jsonPath("$.data[0].parsingErrorCode").hasJsonPath()
                    .jsonPath("$.data[0].parsingErrorCode").isEqualTo(null);
        }

        @Test
        @DisplayName("업로드된 파일의 파싱 실패 코드와 작업이 없는 기존 파일을 함께 반환한다")
        void listsParsingFailureAndLegacyFile() {
            String projectId = create(Map.of("title", "파일 파싱"));
            long project = Long.parseLong(projectId);
            String failed = ProjectFileFixtures.insertPdf(database, project, "RFP", "failed.pdf", "UPLOADED");
            ProjectFileFixtures.insertPdf(database, project, "RFP", "legacy.pdf", "UPLOADED");
            insertParsingJob(failed, "FAILED", "DOCUMENT_PARSE_FAILED");

            files(projectId, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(2)
                    .jsonPath("$.data[0].status").isEqualTo("UPLOADED")
                    .jsonPath("$.data[0].parsingStatus").isEqualTo("FAILED")
                    .jsonPath("$.data[0].parsingErrorCode").isEqualTo("DOCUMENT_PARSE_FAILED")
                    .jsonPath("$.data[1].originalName").isEqualTo("legacy.pdf")
                    .jsonPath("$.data[1].parsingStatus").isEqualTo(null)
                    .jsonPath("$.data[1].parsingErrorCode").isEqualTo(null);
        }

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
    @DisplayName("DELETE /api/project/{projectId}/files/{fileId} · 파일 삭제")
    class FileDeletion {

        private static final String CONTENT = "%PDF-delete";
        private String projectId;
        private String fileId;

        @BeforeEach
        void uploadFile() {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            projectId = create(Map.of("title", "파일 삭제"));
            fileId = uploadedId(upload(projectId, "RFP", CONTENT).expectStatus().isCreated());
        }

        @AfterEach
        void retainsS3Objects() {
            verify(s3, never()).deleteObject(any(DeleteObjectRequest.class));
        }

        @ParameterizedTest
        @ValueSource(strings = {"RFP", "ADDITIONAL", "PROPOSAL", "EXPECTED_QA"})
        @DisplayName("취소된 행과 키는 보존하고 동일 파일 재등록 후 중복 요청은 새 ID를 반환한다")
        void reuploadsCancelledFileAndReusesOnlyActiveReplacement(String type) {
            String original = type.equals("RFP") ? fileId
                    : uploadedId(upload(projectId, type, CONTENT).expectStatus().isCreated());
            assertThat(parsingJob(Long.parseLong(original))).containsEntry("status", "PENDING");
            delete(projectId, original).expectStatus().isOk();
            assertCancelled(original);

            String replacement = uploadedId(upload(projectId, type, CONTENT).expectStatus().isCreated());
            assertThat(replacement).isNotEqualTo(original);
            assertThat(uploadedId(upload(projectId, type, CONTENT).expectStatus().isOk())).isEqualTo(replacement);
            assertThat(parsingJob(Long.parseLong(replacement))).containsEntry("status", "PENDING");
            assertCancelled(original);
        }

        @Test
        @DisplayName("취소된 완료·전송 중 파일은 목록·집계·완료 스냅샷에서 제외한다")
        void excludesCancelledUploadsFromCountsAndCompletionSnapshot() {
            String activeRfp = uploadedId(upload(projectId, "RFP", "%PDF-active").expectStatus().isCreated());
            String proposal = uploadedId(upload(projectId, "PROPOSAL", "%PDF-proposal").expectStatus().isCreated());
            database.sql("UPDATE project_file_parsing_jobs SET status = 'SUCCEEDED' WHERE file_id IN (:old, :active)")
                    .bind("old", Long.parseLong(fileId)).bind("active", Long.parseLong(activeRfp)).then().block(TIMEOUT);
            ProjectFileFixtures.insertPdf(database, Long.parseLong(projectId), "ADDITIONAL", "pending.pdf", "UPLOADING");
            String pending = storedFile(projectId, "ADDITIONAL").get("id").toString();
            delete(projectId, fileId).expectStatus().isOk();
            delete(projectId, pending).expectStatus().isOk();
            assertCancelled(fileId);
            assertCancelled(pending);

            files(projectId, owner).expectStatus().isOk().expectBody()
                    .jsonPath("$.data.length()").isEqualTo(2)
                    .jsonPath("$.data[0].fileId").isEqualTo(activeRfp)
                    .jsonPath("$.data[1].fileId").isEqualTo(proposal);
            client.get().uri("/api/projects").headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isOk().expectBody()
                    .jsonPath("$.data[0].projectId").isEqualTo(projectId)
                    .jsonPath("$.data[0].fileCounts").isEqualTo(Map.of("RFP", 1, "PROPOSAL", 1, "EXPECTED_QA", 0, "ADDITIONAL", 0))
                    .jsonPath("$.data[0].uploadedFileCount").isEqualTo(2)
                    .jsonPath("$.data[0].parsedFileCount").isEqualTo(1);

            mutate(HttpMethod.POST, PROJECT + "/" + projectId + "/complete")
                    .exchange().expectStatus().isOk().expectBody().jsonPath("$.data.status").isEqualTo("PROCESSING");
            var keys = database.sql("""
                    SELECT entry->>'storageKey' FROM project_document_jobs j, jsonb_array_elements(j.files) entry
                    WHERE j.project_id = :id
                    """).bind("id", Long.parseLong(projectId)).mapValue(String.class).all().collectList().block(TIMEOUT);
            assertThat(keys).containsExactlyInAnyOrder(expectedFileKey(projectId, activeRfp, "pdf"),
                    expectedFileKey(projectId, proposal, "pdf"));
        }

        @Test
        @DisplayName("타인 소유, 다른 프로젝트 소속, 존재하지 않는 프로젝트·파일은 404를 반환한다")
        void rejectsUnownedOrMissingFile() {
            mutate(HttpMethod.DELETE, filePath(projectId, fileId))
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(createUser(), 0)))
                    .exchange().expectStatus().isNotFound();
            delete(create(Map.of("title", "다른 프로젝트")), fileId).expectStatus().isNotFound();
            delete(Long.toString(Long.MAX_VALUE), fileId).expectStatus().isNotFound();
            delete(projectId, Long.toString(Long.MAX_VALUE)).expectStatus().isNotFound();
            assertFilePreserved();
        }

        @ParameterizedTest
        @ValueSource(strings = {"PROCESSING", "READY", "FAILED"})
        @DisplayName("UPLOADING 이외의 프로젝트는 409를 반환한다")
        void rejectsDeletionAfterUploading(String status) {
            database.sql("UPDATE projects SET status = CAST(:status AS project_status) WHERE id = :id")
                    .bind("status", status).bind("id", Long.parseLong(projectId)).then().block(TIMEOUT);

            delete(projectId, fileId).expectStatus().isEqualTo(409);
            assertFilePreserved();
        }

        @Test
        @DisplayName("인증된 소유자도 CSRF 토큰 없이 삭제하면 403을 반환한다")
        void requiresCsrfToken() {
            client.delete().uri(filePath(projectId, fileId))
                    .headers(h -> h.setBearerAuth(jwt.createAccessToken(owner, 0)))
                    .exchange().expectStatus().isForbidden();
            assertFilePreserved();
        }

        @Test
        @DisplayName("취소 뒤 완료된 PUT은 409이고 취소 행과 원본 키를 보존하며 파싱 작업을 만들지 않는다")
        void rejectsPendingPutAfterCancellation() throws Exception {
            var entered = new CountDownLatch(1);
            var put = new CompletableFuture<PutObjectResponse>();
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class))).thenAnswer(call -> {
                entered.countDown();
                return put;
            });
            var uploadResult = CompletableFuture.supplyAsync(() -> upload(projectId, "ADDITIONAL", "%PDF-pending"));
            String pendingId;
            try {
                assertThat(entered.await(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS)).isTrue();
                var reserved = storedFile(projectId, "ADDITIONAL");
                assertThat(reserved).containsEntry("status", "UPLOADING");
                pendingId = reserved.get("id").toString();

                delete(projectId, pendingId).expectStatus().isOk();
                assertCancelled(pendingId);
                assertThat(uploadResult.isDone()).isFalse();
            } finally {
                put.complete(PutObjectResponse.builder().build());
            }

            uploadResult.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS).expectStatus().isEqualTo(409);
            assertCancelled(pendingId);
        }

        @Test
        @DisplayName("삭제된 파싱 작업의 늦은 결과는 404이고 재업로드한 파일에 영향을 주지 않는다")
        void rejectsLateCallbackForDeletedJob() {
            UUID dispatched = database.sql("""
                    UPDATE project_file_parsing_jobs SET status = 'PROCESSING', dispatch_attempts = 1
                    WHERE file_id = :id RETURNING job_id
                    """).bind("id", Long.parseLong(fileId)).mapValue(UUID.class).one().block(TIMEOUT);
            assertThat(dispatched).isNotNull();
            delete(projectId, fileId).expectStatus().isOk();
            String replacement = uploadedId(upload(projectId, "RFP", CONTENT).expectStatus().isCreated());
            var newJob = parsingJob(Long.parseLong(replacement));
            assertThat(newJob).containsEntry("status", "PENDING");

            client.post().uri("/api/internal/file-parsing-jobs/{jobId}/result", dispatched)
                    .headers(h -> h.setBearerAuth(DocumentJobHttpIntegrationTest.WORKER_TOKEN))
                    .bodyValue(Map.of("status", "SUCCEEDED")).exchange().expectStatus().isNotFound();

            assertThat(parsingJob(Long.parseLong(fileId))).isNull();
            assertThat(parsingJob(Long.parseLong(replacement))).isEqualTo(newJob);
        }

        @Test
        @DisplayName("필수 RFP 삭제와 완료 요청이 겹치면 삭제 커밋 후 완료는 409를 반환한다")
        void completionWaitsForRequiredFileDeletion() throws Exception {
            upload(projectId, "PROPOSAL", "%PDF-proposal").expectStatus().isCreated();
            var held = Sinks.<Integer>one();
            var release = Sinks.<Void>one();
            // 파싱 행에서 DELETE를 멈춰 프로젝트 잠금을 보유한 채 /complete를 받게 한다.
            var hold = TransactionalOperator.create(transactionManager).transactional(
                    database.sql("SELECT pg_backend_pid() FROM project_file_parsing_jobs WHERE file_id = :id FOR UPDATE")
                            .bind("id", Long.parseLong(fileId)).mapValue(Integer.class).one()
                            .doOnNext(held::tryEmitValue).then(release.asMono())).toFuture();
            CompletableFuture<WebTestClient.ResponseSpec> deleting;
            CompletableFuture<WebTestClient.ResponseSpec> completing;
            try {
                int holder = held.asMono().block(TIMEOUT);
                deleting = CompletableFuture.supplyAsync(() -> delete(projectId, fileId));
                int deleter = awaitBlockedConnection(holder);
                completing = CompletableFuture.supplyAsync(() ->
                        mutate(HttpMethod.POST, PROJECT + "/" + projectId + "/complete").exchange());
                awaitBlockedConnection(deleter);
            } finally {
                release.tryEmitEmpty();
                hold.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS);
            }
            deleting.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS).expectStatus().isOk();
            completing.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS).expectStatus().isEqualTo(409);
            assertCancelled(fileId);
            assertThat(database.sql("""
                    SELECT p.status::text FROM projects p WHERE p.id = :id
                    AND NOT EXISTS (SELECT 1 FROM project_document_jobs j WHERE j.project_id = p.id)
                    """).bind("id", Long.parseLong(projectId)).mapValue(String.class).one().block(TIMEOUT))
                    .isEqualTo("UPLOADING");
        }

        private String filePath(String project, String file) {
            return PROJECT + "/" + project + "/files/" + file;
        }

        private WebTestClient.ResponseSpec delete(String project, String file) {
            return mutate(HttpMethod.DELETE, filePath(project, file)).exchange();
        }

        private void assertCancelled(String id) {
            var row = database.sql("SELECT deleted_at, storage_key FROM project_files WHERE project_id = :project AND id = :id")
                    .bind("project", Long.parseLong(projectId)).bind("id", Long.parseLong(id)).fetch().one().block(TIMEOUT);
            assertThat(row).containsEntry("storage_key", expectedFileKey(projectId, id, "pdf"));
            assertThat(row.get("deleted_at")).isNotNull();
            assertThat(parsingJob(Long.parseLong(id))).isNull();
        }

        private void assertFilePreserved() {
            files(projectId, owner).expectStatus().isOk().expectBody().jsonPath("$.data[0].fileId").isEqualTo(fileId);
            assertThat(parsingJob(Long.parseLong(fileId))).containsEntry("status", "PENDING");
        }
    }

    @Nested
    @DisplayName("파일 업로드 · 검증·재시도·중복 요청")
    class FileUpload {


        @ParameterizedTest(name = "{index}. {0}")
        @ValueSource(strings = {"RFP", "PROPOSAL", "EXPECTED_QA", "ADDITIONAL"})
        @DisplayName("엑셀 업로드 후 같은 파일 재전송 → 동일 파일·파싱 작업 유지")
        void uploadsWorkbook(String type) throws Exception {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            byte[] workbook = new org.springframework.core.io.ClassPathResource("fixtures/project-document.xlsx").getContentAsByteArray();
            String project = create(Map.of("title", "엑셀 자료"));
            String file = uploadedId(uploadBytes(project, type, "자료.XLSX", "application/octet-stream", workbook)
                    .expectStatus().isCreated());
            var job = parsingJob(Long.parseLong(file));
            assertThat(job).containsEntry("status", "PENDING");
            assertThat(uploadedId(uploadBytes(project, type, "다른이름.xlsx", "application/octet-stream", workbook)
                    .expectStatus().isOk())).isEqualTo(file);
            assertThat(parsingJob(Long.parseLong(file))).isEqualTo(job);
            var request = ArgumentCaptor.forClass(PutObjectRequest.class);
            verify(s3).putObject(request.capture(), any(AsyncRequestBody.class));
            assertThat(request.getValue().key()).isEqualTo(expectedFileKey(project, file, "xlsx"));
            assertThat(request.getValue().contentType()).isEqualTo("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet");
        }

        @ParameterizedTest(name = "{index}. {0} 파일의 내용·형식별 중복 판정")
        @ValueSource(strings = {"RFP", "ADDITIONAL"})
        @DisplayName("내용이 같은 TXT·MD → 형식별 두 행, 같은 형식 재전송 → 기존 ID")
        void distinguishesTextFormatsWithIdenticalBytes(String type) throws Exception {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "형식별 중복 판정"));
            String content = "# 동일한 UTF-8 본문\n";
            String txtId = uploadedId(upload(id, type, "same.txt", "text/plain", content).expectStatus().isCreated());
            String mdId = uploadedId(upload(id, type, "same.md", "text/markdown", content).expectStatus().isCreated());
            // 중복은 내용 해시와 형식을 함께 기준으로 판정한다. 같은 바이트도 TXT·MD는 별도 파일이다.
            assertThat(mdId).isNotEqualTo(txtId);
            assertThat(uploadedId(upload(id, type, "renamed.txt", "text/plain", content).expectStatus().isOk())).isEqualTo(txtId);
            assertThat(uploadedId(upload(id, type, "renamed.md", "text/markdown", content).expectStatus().isOk())).isEqualTo(mdId);
            String txtKey = expectedFileKey(id, txtId, "txt");
            String mdKey = expectedFileKey(id, mdId, "md");
            var rows = database.sql("SELECT storage_key, content_type, content_sha256, file_extension FROM project_files WHERE project_id = :id")
                    .bind("id", Long.parseLong(id)).fetch().all().collectList().block(TIMEOUT);
            assertThat(rows).containsExactlyInAnyOrder(
                    Map.of("storage_key", txtKey, "content_type", "text/plain; charset=UTF-8",
                            "content_sha256", sha256(content), "file_extension", "txt"),
                    Map.of("storage_key", mdKey, "content_type", "text/markdown; charset=UTF-8",
                            "content_sha256", sha256(content), "file_extension", "md"));
            var requests = ArgumentCaptor.forClass(PutObjectRequest.class);
            verify(s3, org.mockito.Mockito.times(2)).putObject(requests.capture(), any(AsyncRequestBody.class));
            assertThat(requests.getAllValues()).extracting(PutObjectRequest::key)
                    .containsExactlyInAnyOrder(txtKey, mdKey);
            files(id, owner).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(2);
        }


        @ParameterizedTest(name = "{index}. {0} 저장·재시도")
        @CsvSource({"txt, text/plain; charset=UTF-8", "md, text/markdown; charset=UTF-8"})
        @DisplayName("TXT·MD 업로드 실패 후 재시도 → 동일 ID·키·MIME 보존")
        void storesTextFormatsAndRetriesWithoutDuplicate(String extension, String mime) throws Exception {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("S3 test failure")))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "텍스트 재시도"));
            String content = "# 자료\n한글 본문\t확인\n";
            String filename = "document." + extension;
            // 클라이언트 MIME을 신뢰하지 않고 검사 결과로 S3·DB MIME을 결정해야 한다.
            upload(id, "RFP", filename, "application/octet-stream", content)
                    .expectStatus().isEqualTo(503).expectBody()
                    .jsonPath("$.data.fileType").isEqualTo("RFP");
            var pending = storedFile(id, "RFP");
            String key = expectedFileKey(id, pending.get("id").toString(), extension);
            assertThat(pending.get("status")).isEqualTo("UPLOADING");
            assertThat(pending.get("content_sha256")).isEqualTo(sha256(content));
            assertThat(pending.get("file_extension")).isEqualTo(extension);
            assertThat(pending.get("storage_key")).isEqualTo(key);
            assertThat(pending.get("content_type")).isEqualTo(mime);
            String reservedId = pending.get("id").toString();

            assertThat(uploadedId(upload(id, "RFP", filename, "application/octet-stream", content)
                    .expectStatus().isCreated())).isEqualTo(reservedId);
            assertThat(uploadedId(upload(id, "RFP", filename, "application/octet-stream", content)
                    .expectStatus().isOk())).isEqualTo(reservedId);
            var stored = storedFile(id, "RFP");
            assertThat(stored.get("status")).isEqualTo("UPLOADED");
            assertThat(stored.get("storage_key")).isEqualTo(key);
            assertThat(stored.get("content_type")).isEqualTo(mime);
            assertThat(((Number) stored.get("file_size")).longValue()).isEqualTo(content.getBytes(StandardCharsets.UTF_8).length);
            files(id, owner).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(1);
            var requests = ArgumentCaptor.forClass(PutObjectRequest.class);
            verify(s3, org.mockito.Mockito.times(2)).putObject(requests.capture(), any(AsyncRequestBody.class));
            assertThat(requests.getAllValues()).allSatisfy(request -> {
                assertThat(request.key()).isEqualTo(key);
                assertThat(request.contentType()).isEqualTo(mime);
            });
        }

        @ParameterizedTest(name = "{index}. {2}")
        @CsvSource({
                "RFP, UPLOADED, 제안요청서 · 저장 완료 파일 재전송",
                "RFP, UPLOADING, 제안요청서 · 저장 중단 파일 재시도",
                "ADDITIONAL, UPLOADED, 추가자료 · 저장 완료 파일 재전송",
                "ADDITIONAL, UPLOADING, 추가자료 · 저장 중단 파일 재시도",
                "PROPOSAL, UPLOADED, 제안서 · 저장 완료 파일 재전송",
                "PROPOSAL, UPLOADING, 제안서 · 저장 중단 파일 재시도",
                "EXPECTED_QA, UPLOADED, 예상 질의응답 · 저장 완료 파일 재전송",
                "EXPECTED_QA, UPLOADING, 예상 질의응답 · 저장 중단 파일 재시도"
        })
        @DisplayName("기존 키 파일 재시도 → 기존 ID·키·원래 이름 보존, 예약 파일만 기존 키에 저장")
        void retriesLegacyFileWithoutChangingItsIdentity(String type, String status, String label) throws Exception {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String projectId = create(Map.of("title", "기존 파일 재시도"));
            String content = "%PDF-legacy-file";
            String hash = sha256(content);
            String legacyKey = "projects/" + projectId + "/" + type + "/" + hash + ".pdf";
            // 기존 이름의 확장자가 실제 저장 형식과 달라도 중복 여부는 내용 해시와 실제 파일 형식으로 판단한다.
            String originalName = "legacy-unexpected-name.txt";
            Long legacyId = database.sql("""
                    INSERT INTO project_files
                        (project_id, file_type, original_name, storage_key, content_type, file_size,
                         content_sha256, file_extension, status)
                    VALUES (:project, CAST(:type AS project_file_type), :name, :key, 'application/pdf',
                            :size, :hash, 'pdf', :status)
                    RETURNING id
                    """).bind("project", Long.parseLong(projectId)).bind("type", type)
                    .bind("name", originalName).bind("key", legacyKey)
                    .bind("size", (long) content.getBytes(StandardCharsets.UTF_8).length)
                    .bind("hash", hash).bind("status", status).mapValue(Long.class).one().block(TIMEOUT);

            // 응답을 받지 못해 이름을 바꿔 재전송해도 파일 ID와 최초 등록 이름은 유지된다.
            byte[] response = upload(projectId, type, "renamed.pdf", "application/pdf", content)
                    .expectStatus().isEqualTo(status.equals("UPLOADED") ? 200 : 201)
                    .expectBody().returnResult().getResponseBody();
            var data = mapper.readTree(response).path("data");
            assertThat(data.path("fileId").asString()).isEqualTo(legacyId.toString());
            assertThat(data.path("originalName").asString()).isEqualTo(originalName);
            assertThat(data.path("status").asString()).isEqualTo("UPLOADED");
            assertThat(uploadedId(upload(projectId, type, "another.pdf", "application/pdf", content)
                    .expectStatus().isOk())).isEqualTo(legacyId.toString());
            var row = storedFile(projectId, type);
            assertThat(row.get("id")).isEqualTo(legacyId);
            assertThat(row.get("storage_key")).isEqualTo(legacyKey);
            assertThat(row.get("original_name")).isEqualTo(originalName);
            assertThat(row.get("content_sha256")).isEqualTo(hash);
            assertThat(row.get("file_extension")).isEqualTo("pdf");
            assertThat(row.get("status")).isEqualTo("UPLOADED");
            files(projectId, owner).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(1);
            // 중단된 업로드만 옛 S3 키로 다시 저장한다. 이미 완료한 파일은 S3를 호출하지 않는다.
            if (status.equals("UPLOADING")) {
                assertThat(parsingJob(legacyId)).containsEntry("status", "PENDING");
                var request = ArgumentCaptor.forClass(PutObjectRequest.class);
                verify(s3).putObject(request.capture(), any(AsyncRequestBody.class));
                assertThat(request.getValue().key()).isEqualTo(legacyKey);
                assertThat(request.getValue().contentType()).isEqualTo("application/pdf");
            } else {
                assertThat(parsingJob(legacyId)).isNull();
                verify(s3, never()).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
            }
            verify(s3, never()).deleteObject(any(DeleteObjectRequest.class));
        }

        @Test
        @DisplayName("파싱 작업 등록 실패 → 파일 상태 롤백, 재시도 시 같은 파일에 대기 작업 등록")
        void rollsBackCompletionAndRetriesWithSameFileId() {
            String project = create(Map.of("title", "파싱 작업 등록 실패"));
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("저장 실패")))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));

            upload(project, "RFP", "%PDF-retry").expectStatus().isEqualTo(503);
            var reserved = storedFile(project, "RFP");
            long fileId = (Long) reserved.get("id");
            assertThat(reserved).containsEntry("status", "UPLOADING");
            assertThat(parsingJob(fileId)).isNull();

            // 테스트 파일 한 건의 작업 INSERT만 거절해 S3 저장 이후 DB 실패를 재현한다.
            String constraint = "test_reject_parsing_" + fileId;
            database.sql("ALTER TABLE project_file_parsing_jobs ADD CONSTRAINT " + constraint
                    + " CHECK (file_id <> " + fileId + ") NOT VALID").then().block(TIMEOUT);
            try {
                upload(project, "RFP", "%PDF-retry").expectStatus().isEqualTo(500);
                verify(s3, org.mockito.Mockito.times(2)).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
                assertThat(storedFile(project, "RFP")).containsEntry("status", "UPLOADING");
                assertThat(parsingJob(fileId)).isNull();
            } finally {
                database.sql("ALTER TABLE project_file_parsing_jobs DROP CONSTRAINT " + constraint)
                        .then().block(TIMEOUT);
            }

            assertThat(uploadedId(upload(project, "RFP", "%PDF-retry").expectStatus().isCreated()))
                    .isEqualTo(Long.toString(fileId));
            assertThat(storedFile(project, "RFP")).containsEntry("status", "UPLOADED");
            assertThat(parsingJob(fileId)).containsEntry("status", "PENDING");
        }

        @Test
        @DisplayName("분석 중인 파일 재전송 → 같은 파일 ID와 진행 중인 작업 유지")
        void preservesProcessingJobOnReplay() {
            String project = create(Map.of("title", "분석 중 재전송"));
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = uploadedId(upload(project, "RFP", "%PDF-replay").expectStatus().isCreated());
            long fileId = Long.parseLong(id);
            var job = parsingJob(fileId);
            assertThat(job).containsEntry("status", "PENDING");
            database.sql("UPDATE project_file_parsing_jobs SET status = 'PROCESSING' WHERE file_id = :id")
                    .bind("id", fileId).then().block(TIMEOUT);

            assertThat(uploadedId(upload(project, "RFP", "%PDF-replay").expectStatus().isOk())).isEqualTo(id);
            assertThat(parsingJob(fileId)).containsEntry("job_id", job.get("job_id"))
                    .containsEntry("status", "PROCESSING");
            verify(s3).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
        }

        @Test
        @DisplayName("확장자 불일치·텍스트 제어 문자 → S3 업로드·DB 예약 없이 거절")
        void rejectsInvalidDocumentBeforeStorage() {
            String id = create(Map.of("title", "형식 검증"));
            upload(id, "RFP", "document.docx", "application/pdf", "%PDF-test")
                    .expectStatus().isEqualTo(415).expectBody().jsonPath("$.data.fileType").isEqualTo("RFP");
            upload(id, "RFP", "document.txt", "text/plain", "본문\u0000")
                    .expectStatus().isEqualTo(415).expectBody().jsonPath("$.data.fileType").isEqualTo("RFP");
            verify(s3, never()).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
            Long count = database.sql("SELECT count(*) FROM project_files WHERE project_id = :id")
                    .bind("id", Long.parseLong(id)).mapValue(Long.class).one().block(TIMEOUT);
            assertThat(count).isZero();
        }

        @Test
        @DisplayName("실패한 파일 종류를 반환하고 해당 파일 재시도 후 등록을 완료한다")
        void reportsFileTypeOnFailureAndCompletesAfterRetryingOnlyThatFile() {
            var uploadAttempt = new java.util.concurrent.atomic.AtomicInteger();
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class))).thenAnswer(invocation -> {
                if (uploadAttempt.incrementAndGet() == 3) {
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
        @DisplayName("예상 Q&A는 한 개로 제한한다")
        void keepsSingleFileConstraintsForOtherTypes() throws Exception {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "Single documents"));
            String type = "EXPECTED_QA";
            String fileId = uploadedId(upload(id, type, "%PDF-original").expectStatus().isCreated());
            assertThat(uploadedId(upload(id, type, "%PDF-original").expectStatus().isOk())).isEqualTo(fileId);
            upload(id, type, "%PDF-other").expectStatus().isEqualTo(409).expectBody()
                    .jsonPath("$.data.fileType").isEqualTo(type);
            var row = storedFile(id, type);
            assertThat(row.get("storage_key")).isEqualTo(expectedFileKey(id, fileId, "pdf"));
            assertThat(row.get("content_sha256")).isEqualTo(sha256("%PDF-original"));
            assertThat(row.get("file_extension")).isEqualTo("pdf");
        }

        @ParameterizedTest
        @ValueSource(strings = {"RFP", "PROPOSAL", "ADDITIONAL"})
        void onlyOneDistinctFileWinsLastSlot(String type) throws Exception {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "업로드 한도"));
            String first = uploadedId(upload(id, type, "%PDF-0").expectStatus().isCreated());
            for (int index = 1; index < 4; index++) {
                upload(id, type, "%PDF-" + index).expectStatus().isCreated();
            }
            assertThat(raceProjectRequests(() -> upload(id, type, "%PDF-a"), () -> upload(id, type, "%PDF-b")))
                    .containsExactlyInAnyOrder(201, 409);
            assertThat(uploadedId(upload(id, type, "%PDF-0").expectStatus().isOk())).isEqualTo(first);
            verify(s3, org.mockito.Mockito.times(5)).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
        }

        @Test
        void uploadQueryRequiresOnePositiveBigintPerParameter() {
            String id = create(Map.of("title", "재시도 식별자"));
            for (String param : List.of("retryFileId", "analysisAttempt")) {
                for (String value : List.of("", "=", "=0", "=-1", "=1.2", "=abc", "=9223372036854775808",
                        "=1&" + param + "=2")) {
                    upload(id, "PROPOSAL?" + param + value, "%PDF-test").expectStatus().isBadRequest();
                }
            }
            files(id, owner).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
            verify(s3, never()).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
        }

        @Test
        void guardedRetryCannotCreateOrRedirectAReservation() {
            String id = create(Map.of("title", "예약 검증"));
            String other = create(Map.of("title", "다른 프로젝트"));
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("upload failed")));
            upload(id, "PROPOSAL", "first.txt", "text/plain", "alpha").expectStatus().isEqualTo(503);
            long target = (long) storedFile(id, "PROPOSAL").get("id");
            String guard = "?retryFileId=" + target;
            org.mockito.Mockito.clearInvocations(s3);
            upload(id, "PROPOSAL" + guard, "first.txt", "text/plain", "beta").expectStatus().isEqualTo(409);
            upload(id, "PROPOSAL" + guard, "first.md", "text/plain", "alpha").expectStatus().isEqualTo(409);
            upload(id, "RFP" + guard, "first.txt", "text/plain", "alpha").expectStatus().isEqualTo(409);
            upload(other, "PROPOSAL" + guard, "first.txt", "text/plain", "alpha").expectStatus().isEqualTo(409);
            long originalOwner = owner;
            owner = createUser();
            try {
                upload(id, "PROPOSAL" + guard, "first.txt", "text/plain", "alpha").expectStatus().isNotFound();
            } finally {
                owner = originalOwner;
            }
            files(other, owner).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
            files(id, owner).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(1);
            assertThat(parsingJob(target)).isNull();
            mutate(HttpMethod.DELETE, PROJECT + "/" + id + "/files/" + target).exchange().expectStatus().isOk();
            upload(id, "PROPOSAL" + guard, "first.txt", "text/plain", "alpha").expectStatus().isEqualTo(409);
            files(id, owner).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(0);
            verify(s3, never()).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
        }

        @Test
        void guardedRetryAtCapacityCompletesOnlyTheOriginalReservation() {
            String id = create(Map.of("title", "한도에서 재시도"));
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("upload failed")))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            upload(id, "PROPOSAL", "%PDF-original").expectStatus().isEqualTo(503);
            long target = (long) storedFile(id, "PROPOSAL").get("id");
            for (int i = 0; i < 4; i++) upload(id, "PROPOSAL", "%PDF-" + i).expectStatus().isCreated();
            String path = "PROPOSAL?retryFileId=" + target;
            upload(id, path, "%PDF-0").expectStatus().isEqualTo(409);
            assertThat(uploadedId(upload(id, path, "renamed.pdf", "application/pdf", "%PDF-original")
                    .expectStatus().isCreated())).isEqualTo(Long.toString(target));
            var job = parsingJob(target);
            assertThat(job).containsEntry("status", "PENDING");
            assertThat(uploadedId(upload(id, path, "%PDF-original").expectStatus().isOk())).isEqualTo(Long.toString(target));
            assertThat(parsingJob(target)).isEqualTo(job);
            files(id, owner).expectStatus().isOk().expectBody().jsonPath("$.data.length()").isEqualTo(5);
            verify(s3, org.mockito.Mockito.times(6)).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
        }

        @Test
        void identicalProposalsShareOneReservation() throws Exception {
            verifyConcurrentFiles("PROPOSAL", "%PDF-first", true);
        }

        @Test
        void legacyOverLimitAllowsReplayAndCompletionButRejectsNewContent() {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "기존 초과 파일 보존"));
            String first = uploadedId(upload(id, "RFP", "%PDF-first").expectStatus().isCreated());
            for (int i = 1; i < 6; i++) {
                ProjectFileFixtures.insertPdf(database, Long.parseLong(id), "RFP", "legacy-" + i + ".pdf", "UPLOADED");
            }
            assertThat(uploadedId(upload(id, "RFP", "%PDF-first").expectStatus().isOk())).isEqualTo(first);
            upload(id, "RFP", "%PDF-seventh").expectStatus().isEqualTo(409);
            upload(id, "PROPOSAL", "%PDF-proposal").expectStatus().isCreated();
            for (int i = 0; i < 2; i++) {
                mutate(HttpMethod.POST, PROJECT + "/" + id + "/complete").exchange().expectStatus().isOk();
                assertThat(database.sql("SELECT jsonb_array_length(files) FROM project_document_jobs WHERE project_id = :id")
                        .bind("id", Long.parseLong(id)).mapValue(Integer.class).one().block(TIMEOUT)).isEqualTo(7);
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
            verifyConcurrentFiles("RFP", "%PDF-second", false);
        }

        @Test
        @DisplayName("동일 RFP 동시 업로드는 201과 200 및 같은 ID를 반환한다")
        void deduplicatesConcurrentIdenticalRfps() throws Exception {
            verifyConcurrentFiles("RFP", "%PDF-first", true);
        }
    }

    @Nested
    @DisplayName("추가자료 · 복수 업로드·재시도·소유권·상태 제한")
    class AdditionalUploads {

        @Test
        @DisplayName("PDF·TXT 추가자료는 덮어쓰지 않고 각각 저장한다")
        void storesAdditionalFormatsWithoutOverwriting() throws Exception {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "복수 추가자료"));
            String pdfId = uploadedId(upload(id, "ADDITIONAL", "%PDF-original").expectStatus().isCreated());
            var original = storedFile(id, "ADDITIONAL");
            String content = "추가 자료\n본문";
            String txtId = uploadedId(upload(id, "ADDITIONAL", "notes.txt", "application/pdf", content)
                    .expectStatus().isCreated());
            assertThat(txtId).isNotEqualTo(pdfId);
            assertThat(uploadedId(upload(id, "ADDITIONAL", "%PDF-original").expectStatus().isOk())).isEqualTo(pdfId);
            assertThat(uploadedId(upload(id, "ADDITIONAL", "notes.txt", "text/plain", content)
                    .expectStatus().isOk())).isEqualTo(txtId);
            var rows = additionalRows(id);
            assertThat(rows).hasSize(2);
            assertThat(rows.get(0)).isEqualTo(original);
            assertThat(rows.get(1).get("storage_key")).isEqualTo(expectedFileKey(id, txtId, "txt"));
            assertThat(rows.get(1).get("content_type")).isEqualTo("text/plain; charset=UTF-8");
            assertThat(rows.get(1).get("content_sha256")).isEqualTo(sha256(content));
            assertThat(rows.get(1).get("file_extension")).isEqualTo("txt");
            var requests = ArgumentCaptor.forClass(PutObjectRequest.class);
            verify(s3, org.mockito.Mockito.times(2)).putObject(requests.capture(), any(AsyncRequestBody.class));
            assertThat(requests.getAllValues()).extracting(PutObjectRequest::contentType)
                    .containsExactly("application/pdf", "text/plain; charset=UTF-8");
            verify(s3, never()).deleteObject(any(DeleteObjectRequest.class));
        }

        @Test
        @DisplayName("실패한 추가자료 재시도는 예약 ID를 재사용하고 다른 파일을 보존한다")
        void retriesFailedAdditionalWithoutOverwriting() {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()))
                    .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("S3 failure")))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "추가자료 재시도"));
            upload(id, "ADDITIONAL", "%PDF-first").expectStatus().isCreated();
            var original = additionalRows(id).getFirst();
            upload(id, "ADDITIONAL", "%PDF-second").expectStatus().isEqualTo(503);
            var pending = additionalRows(id).get(1);
            assertThat(pending.get("status")).isEqualTo("UPLOADING");
            // 실패한 예약이 있어도 다른 추가자료를 별도 행으로 등록할 수 있다.
            upload(id, "ADDITIONAL", "%PDF-third").expectStatus().isCreated();
            assertThat(uploadedId(upload(id, "ADDITIONAL", "%PDF-second").expectStatus().isCreated()))
                    .isEqualTo(pending.get("id").toString());
            assertThat(uploadedId(upload(id, "ADDITIONAL", "%PDF-second").expectStatus().isOk()))
                    .isEqualTo(pending.get("id").toString());
            var rows = additionalRows(id);
            assertThat(rows).hasSize(3);
            assertThat(rows.get(0)).isEqualTo(original);
            assertThat(rows.get(1).get("storage_key")).isEqualTo(pending.get("storage_key"));
            assertThat(rows).allSatisfy(row -> assertThat(row.get("status")).isEqualTo("UPLOADED"));
            verify(s3, org.mockito.Mockito.times(4)).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
            verify(s3, never()).deleteObject(any(DeleteObjectRequest.class));
        }

        @Test
        @DisplayName("서로 다른 추가자료 동시 업로드 → 두 ID·두 파일")
        void acceptsConcurrentDistinctAdditionalFiles() throws Exception {
            verifyConcurrentFiles("ADDITIONAL", "%PDF-second", false);
        }

        @Test
        @DisplayName("동일 추가자료 동시 업로드 → 동일 ID·한 파일")
        void deduplicatesConcurrentIdenticalAdditionalFiles() throws Exception {
            verifyConcurrentFiles("ADDITIONAL", "%PDF-first", true);
        }

        @ParameterizedTest(name = "{index}. {0}·종료 세션={1}")
        @CsvSource({"PROCESSING, false", "READY, false", "FAILED, false", "READY, true"})
        @DisplayName("등록 완료 후 추가자료 업로드·재전송은 세션 유무와 무관하게 409")
        void rejectsAdditionalAfterCompletion(String status, boolean endedSession) {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "완료 후 추가자료 금지"));
            upload(id, "ADDITIONAL", "%PDF-original").expectStatus().isCreated();
            var original = additionalRows(id);
            database.sql("UPDATE projects SET status = CAST(:status AS project_status) WHERE id = :id")
                    .bind("status", status).bind("id", Long.parseLong(id)).then().block(TIMEOUT);
            if (endedSession) {
                database.sql("INSERT INTO sessions (project_id, user_id, status) VALUES (:id, :owner, 'ENDED')")
                        .bind("id", Long.parseLong(id)).bind("owner", owner).then().block(TIMEOUT);
            }
            for (String content : new String[]{"%PDF-new", "%PDF-original"}) {
                upload(id, "ADDITIONAL", content).expectStatus().isEqualTo(409).expectBody()
                        .jsonPath("$.data.fileType").isEqualTo("ADDITIONAL");
            }
            assertThat(additionalRows(id)).isEqualTo(original);
            verify(s3).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
            verify(s3, never()).deleteObject(any(DeleteObjectRequest.class));
        }

        @Test
        @DisplayName("다른 사용자·미인증 추가자료 업로드는 기존 파일을 변경하지 않는다")
        void rejectsUnownedAndUnauthenticatedAdditionalUpload() {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "추가자료 권한"));
            upload(id, "ADDITIONAL", "%PDF-original").expectStatus().isCreated();
            var original = additionalRows(id);
            long actualOwner = owner;
            owner = createUser();
            try {
                upload(id, "ADDITIONAL", "%PDF-foreign").expectStatus().isNotFound();
            } finally {
                owner = actualOwner;
            }
            // 유효한 CSRF 토큰을 유지하고 인증 헤더만 제거해 인증 거부를 검증한다.
            mutate(HttpMethod.PUT, PROJECT + "/" + id + "/files/ADDITIONAL")
                    .headers(headers -> headers.remove("Authorization"))
                    .contentType(MediaType.parseMediaType("multipart/form-data; boundary=anonymous-test"))
                    .bodyValue("--anonymous-test\r\nContent-Disposition: form-data; name=\"file\"; filename=\"a.pdf\"\r\n\r\n%PDF-test\r\n--anonymous-test--\r\n")
                    .exchange().expectStatus().isUnauthorized();
            assertThat(additionalRows(id)).isEqualTo(original);
            verify(s3).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
            verify(s3, never()).deleteObject(any(DeleteObjectRequest.class));
        }
    }

    @Nested
    @DisplayName("POST /api/project/{projectId}/complete · 등록 완료")
    class Completion {


        @Test
        @DisplayName("완료 트랜잭션이 먼저 잠금 → 추가자료 예약 대기·커밋 후 409·스냅샷 보존")
        void completionLockWinsAgainstWaitingAdditionalReservation() throws Exception {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "완료가 먼저 잠근 프로젝트"));
            upload(id, "RFP", "%PDF-rfp").expectStatus().isCreated();
            upload(id, "PROPOSAL", "%PDF-proposal").expectStatus().isCreated();
            upload(id, "ADDITIONAL", "%PDF-existing").expectStatus().isCreated();
            var originalFiles = additionalRows(id);
            org.mockito.Mockito.clearInvocations(s3);

            var held = Sinks.<CompletionSnapshot>one();
            var release = Sinks.<Void>one();
            // 실제 서비스 완료 로직을 외부 트랜잭션에 참여시키고 커밋 직전에만 멈춘다.
            // 다른 연결에서는 아직 UPLOADING이므로 HTTP 요청이 reserve까지 진입한다.
            var completion = TransactionalOperator.create(transactionManager).transactional(
                    database.sql("SELECT pg_backend_pid()").mapValue(Integer.class).one()
                            .flatMap(pid -> projects.completeUploads(owner, Long.parseLong(id))
                                    .doOnNext(status -> assertThat(status).isEqualTo(ProjectStatus.PROCESSING))
                                    .then(database.sql("SELECT files::text FROM project_document_jobs WHERE project_id = :id")
                                            .bind("id", Long.parseLong(id)).mapValue(String.class).one())
                                    .map(files -> new CompletionSnapshot(pid, files)))
                            .flatMap(snapshot -> {
                                held.tryEmitValue(snapshot);
                                return release.asMono().thenReturn(snapshot);
                            })).toFuture();
            CompletableFuture<Void> uploading;
            CompletionSnapshot snapshot;
            try {
                snapshot = held.asMono().block(TIMEOUT);
                uploading = CompletableFuture.runAsync(() -> upload(id, "ADDITIONAL", "%PDF-late")
                        .expectStatus().isEqualTo(409).expectBody()
                        .jsonPath("$.data.fileType").isEqualTo("ADDITIONAL"));
                // 해당 완료 연결이 예약 잠금 조회를 실제로 막는 것을 확인한다. 시간 경과로 순서를 추측하지 않는다.
                var waiting = database.sql("""
                        SELECT EXISTS (SELECT 1 FROM pg_stat_activity
                            WHERE datname = current_database() AND wait_event_type = 'Lock'
                              AND :pid = ANY(pg_blocking_pids(pid))
                              AND query LIKE '%FOR NO KEY UPDATE OF p%')
                        """).bind("pid", snapshot.backendPid()).mapValue(Boolean.class).one();
                assertThat(waiting.filter(Boolean.TRUE::equals)
                        .repeatWhenEmpty(repeats -> repeats.delayElements(Duration.ofMillis(20)))
                        .block(TIMEOUT)).isTrue();
                assertThat(uploading.isDone()).isFalse();
                verify(s3, never()).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
            } finally {
                release.tryEmitEmpty();
            }
            assertThat(completion.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS)).isEqualTo(snapshot);
            uploading.get(TIMEOUT.toMillis(), TimeUnit.MILLISECONDS);
            assertThat(additionalRows(id)).isEqualTo(originalFiles);
            assertThat(database.sql("SELECT files::text FROM project_document_jobs WHERE project_id = :id")
                    .bind("id", Long.parseLong(id)).mapValue(String.class).one().block(TIMEOUT))
                    .isEqualTo(snapshot.files());
            assertThat(database.sql("SELECT status::text FROM projects WHERE id = :id")
                    .bind("id", Long.parseLong(id)).mapValue(String.class).one().block(TIMEOUT))
                    .isEqualTo("PROCESSING");
            verify(s3, never()).putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class));
            verify(s3, never()).deleteObject(any(DeleteObjectRequest.class));
        }

        @ParameterizedTest(name = "{index}. 추가자료 {0}개")
        @ValueSource(ints = {0, 1, 3})
        @DisplayName("완료 API는 추가자료 0·1·복수 개와 필수 파일로 분석을 시작한다")
        void completesMultipleRfpsWithoutQaThroughHttp(int additionalCount) {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "Multiple RFP completion"));
            upload(id, "RFP", "%PDF-first").expectStatus().isCreated();
            upload(id, "RFP", "%PDF-second").expectStatus().isCreated();
            upload(id, "PROPOSAL", "%PDF-proposal").expectStatus().isCreated();
            for (int index = 0; index < additionalCount; index++) {
                upload(id, "ADDITIONAL", "%PDF-extra-" + index).expectStatus().isCreated();
            }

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
        @DisplayName("추가자료 저장 실패 → 완료 409·동일 예약 재시도 후 완료 성공")
        void completesAfterRetryingFailedAdditional() {
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            String id = create(Map.of("title", "실패한 추가자료 완료 제한"));
            upload(id, "RFP", "%PDF-rfp").expectStatus().isCreated();
            upload(id, "PROPOSAL", "%PDF-proposal").expectStatus().isCreated();
            when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class)))
                    .thenReturn(CompletableFuture.failedFuture(new IllegalStateException("S3 failure")))
                    .thenReturn(CompletableFuture.completedFuture(PutObjectResponse.builder().build()));
            upload(id, "ADDITIONAL", "%PDF-extra").expectStatus().isEqualTo(503);
            var pending = additionalRows(id).getFirst();
            mutate(HttpMethod.POST, PROJECT + "/" + id + "/complete").exchange().expectStatus().isEqualTo(409);
            assertThat(uploadedId(upload(id, "ADDITIONAL", "%PDF-extra").expectStatus().isCreated()))
                    .isEqualTo(pending.get("id").toString());
            mutate(HttpMethod.POST, PROJECT + "/" + id + "/complete").exchange().expectStatus().isOk()
                    .expectBody().jsonPath("$.data.status").isEqualTo("PROCESSING");
            assertThat(additionalRows(id)).hasSize(1);
        }

        @Test
        @DisplayName("추가자료 S3 업로드 중에는 완료를 거절하고 저장 후 재요청은 성공한다")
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
                    upload(id, "ADDITIONAL", "%PDF-slides").expectStatus().isCreated());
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

    private record CompletionSnapshot(int backendPid, String files) {}

    private void verifyConcurrentFiles(String type, String secondContents, boolean sameContent) throws Exception {
        String id = create(Map.of("title", "동시 업로드 " + type));
        var enteredS3 = new CountDownLatch(2);
        var stored = new CompletableFuture<PutObjectResponse>();
        when(s3.putObject(any(PutObjectRequest.class), any(AsyncRequestBody.class))).thenAnswer(invocation -> {
            enteredS3.countDown();
            return stored;
        });
        var first = CompletableFuture.supplyAsync(() -> upload(id, type, "%PDF-first")
                .expectStatus().is2xxSuccessful().expectBody().returnResult());
        var second = CompletableFuture.supplyAsync(() -> upload(id, type, secondContents)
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
        String firstKey = expectedFileKey(id, firstId, "pdf");
        String secondKey = expectedFileKey(id, secondId, "pdf");
        assertThat(requests.getAllValues()).extracting(PutObjectRequest::key)
                .containsExactlyInAnyOrder(firstKey, secondKey);

        var rows = database.sql("""
                SELECT id, storage_key, status, content_sha256, file_extension FROM project_files
                WHERE project_id = :id AND file_type = CAST(:type AS project_file_type)
                """).bind("id", Long.parseLong(id)).bind("type", type).fetch().all().collectList().block(TIMEOUT);
        assertThat(rows).hasSize(sameContent ? 1 : 2);
        assertThat(rows).allSatisfy(row -> {
            assertThat(row.get("status")).isEqualTo("UPLOADED");
            assertThat(row.get("file_extension")).isEqualTo("pdf");
        });
        for (var row : rows) {
            assertThat(parsingJob((Long) row.get("id"))).containsEntry("status", "PENDING");
            String content = row.get("id").toString().equals(firstId) ? "%PDF-first" : secondContents;
            assertThat(row.get("content_sha256")).isEqualTo(sha256(content));
        }
        assertThat(rows).extracting(row -> row.get("storage_key"))
                .containsExactlyInAnyOrder(sameContent
                        ? new String[]{firstKey} : new String[]{firstKey, secondKey});
        files(id, owner).expectStatus().isOk().expectBody()
                .jsonPath("$.data.length()").isEqualTo(sameContent ? 1 : 2);
    }

    private void insertParsingJob(String storageKey, String status, String errorCode) {
        var insert = database.sql("""
                INSERT INTO project_file_parsing_jobs (file_id, status, error_code)
                SELECT id, :status, :code FROM project_files WHERE storage_key = :key
                """).bind("key", storageKey).bind("status", status);
        var bound = errorCode == null ? insert.bindNull("code", String.class) : insert.bind("code", errorCode);
        assertThat(bound.fetch().rowsUpdated().block(TIMEOUT)).isEqualTo(1L);
    }

    private void insertEmbeddingJob(String storageKey, String status, String indexStatus) {
        insertParsingJob(storageKey, "SUCCEEDED", null);
        database.sql("""
                INSERT INTO project_file_embedding_jobs
                    (file_id, status, error_code, index_status, artifact_key,
                     next_index_at, indexed_at, embedding_model, index_error_code)
                SELECT id, :status, CASE WHEN :status = 'FAILED' THEN 'DOCUMENT_EMBEDDING_FAILED' END,
                       NULLIF(:index, ''), CASE WHEN :index <> '' THEN storage_key || '.embedding.json' END,
                       CASE WHEN :index = 'PENDING' THEN CURRENT_TIMESTAMP END,
                       CASE WHEN :index = 'SUCCEEDED' THEN CURRENT_TIMESTAMP END,
                       CASE WHEN :index = 'SUCCEEDED' THEN 'BAAI/bge-m3' END,
                       CASE WHEN :index = 'FAILED' THEN 'DOCUMENT_INDEX_FAILED' END
                FROM project_files WHERE storage_key = :key
                """).bind("key", storageKey).bind("status", status).bind("index", indexStatus)
                .then().block(TIMEOUT);
    }

    private Map<String, Object> parsingJob(long fileId) {
        return database.sql("SELECT job_id, status FROM project_file_parsing_jobs WHERE file_id = :id")
                .bind("id", fileId).fetch().one().block(TIMEOUT);
    }

    private int awaitBlockedConnection(int blocker) {
        return database.sql("""
                SELECT pid FROM pg_stat_activity WHERE datname = current_database()
                AND wait_event_type = 'Lock' AND :pid = ANY(pg_blocking_pids(pid))
                """).bind("pid", blocker).mapValue(Integer.class).one()
                .repeatWhenEmpty(retries -> retries.delayElements(Duration.ofMillis(20))).block(TIMEOUT);
    }

    private String expectedFileKey(String projectId, String fileId, String extension) {
        return "projects/" + projectId + "/files/" + fileId + "/source." + extension;
    }

    private String uploadedId(WebTestClient.ResponseSpec response) {
        byte[] body = response.expectBody().returnResult().getResponseBody();
        return mapper.readTree(body).path("data").path("fileId").asString();
    }

    private java.util.List<Map<String, Object>> additionalRows(String id) {
        return database.sql("""
                SELECT id, storage_key, content_type, original_name, file_size, status, content_sha256, file_extension FROM project_files
                WHERE project_id = :id AND file_type = 'ADDITIONAL' ORDER BY id
                """).bind("id", Long.parseLong(id)).fetch().all().collectList().block(TIMEOUT);
    }

    private Map<String, Object> storedFile(String projectId, String type) {
        return database.sql("""
                SELECT id, storage_key, content_type, original_name, file_size, status, content_sha256, file_extension FROM project_files
                WHERE project_id = :id AND file_type = CAST(:type AS project_file_type)
                """).bind("id", Long.parseLong(projectId)).bind("type", type).fetch().one().block(TIMEOUT);
    }

    private String sha256(String contents) throws Exception {
        return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256")
                .digest(contents.getBytes(StandardCharsets.UTF_8)));
    }

    private long createUser() {
        return database.sql("INSERT INTO users (email, password, name) VALUES (:email, 'unused', 'Owner') RETURNING id")
                .bind("email", UUID.randomUUID() + "@example.invalid").mapValue(Long.class).one().block(TIMEOUT);
    }

    private static void assertTitleConflict(WebTestClient.ResponseSpec response) {
        response.expectStatus().isEqualTo(409).expectBody()
                .jsonPath("$.message").isEqualTo("같은 이름의 제안이 이미 있습니다.");
    }

    private static List<Integer> raceProjectRequests(Supplier<WebTestClient.ResponseSpec> first,
                                                      Supplier<WebTestClient.ResponseSpec> second) throws Exception {
        var start = new CompletableFuture<Void>();
        var firstResponse = start.thenApplyAsync(ignored -> first.get().expectBody().returnResult().getStatus().value());
        var secondResponse = start.thenApplyAsync(ignored -> second.get().expectBody().returnResult().getStatus().value());
        start.complete(null);
        return List.of(firstResponse.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS),
                secondResponse.get(TIMEOUT.toSeconds(), TimeUnit.SECONDS));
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
        return upload(id, type, "document.pdf", "application/pdf", contents);
    }

    private WebTestClient.ResponseSpec upload(String id, String type, String filename, String contentType, String contents) {
        return uploadBytes(id, type, filename, contentType, contents == null ? null : contents.getBytes(StandardCharsets.UTF_8));
    }

    private WebTestClient.ResponseSpec uploadBytes(String id, String type, String filename, String contentType, byte[] contents) {
        // 바이너리 원본을 보존하고 이벤트 루프에서 경계용 난수를 생성하지 않는다.
        String boundary = "test-project-pdf";
        String header = contents == null
                ? "Content-Disposition: form-data; name=\"wrongPart\"\r\n\r\nmissing file"
                : "Content-Disposition: form-data; name=\"file\"; filename=\"" + filename + "\"\r\n"
                        + "Content-Type: " + contentType + "\r\n\r\n";
        var body = new java.io.ByteArrayOutputStream();
        body.writeBytes(("--" + boundary + "\r\n" + header).getBytes(StandardCharsets.UTF_8));
        if (contents != null) body.writeBytes(contents);
        body.writeBytes(("\r\n--" + boundary + "--\r\n").getBytes(StandardCharsets.UTF_8));
        return mutate(HttpMethod.PUT, PROJECT + "/" + id + "/files/" + type)
                .contentType(MediaType.parseMediaType("multipart/form-data; boundary=" + boundary))
                .bodyValue(body.toByteArray()).exchange();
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
