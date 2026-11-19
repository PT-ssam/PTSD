package com.ptssam.backendapi;

import com.ptssam.backendapi.support.TestHttp;
import com.ptssam.backendapi.domain.user.entity.User;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import com.ptssam.backendapi.global.config.BlockHoundConfig;
import com.ptssam.backendapi.global.security.JwtService;
import io.r2dbc.pool.ConnectionPool;
import io.r2dbc.pool.ConnectionPoolConfiguration;
import io.r2dbc.spi.*;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.reactor.netty.NettyReactiveWebServerFactory;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.boot.web.server.WebServerFactoryCustomizer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.core.env.Environment;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.client.reactive.ReactorClientHttpConnector;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.netty.http.client.HttpClient;
import reactor.netty.resources.LoopResources;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.Supplier;

import static org.junit.jupiter.api.Assertions.*;

// 명시적으로 실행할 때만 활성화: PTSSAM_LOAD_TEST=true ./gradlew test --tests '*DatabaseLoadTest' --rerun-tasks
// 클라이언트와 서버가 같은 JVM·PC를 사용한다. 운영 환경 처리량을 보장하는 벤치마크가 아니다.
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@Import(DatabaseLoadTest.TestEndpoints.class)
@EnabledIfEnvironmentVariable(named = "PTSSAM_LOAD_TEST", matches = "true")
@DisplayName("[진단] 명시 실행 · HTTP·DB·이벤트 루프 부하")
class DatabaseLoadTest {
    static { BlockHoundConfig.installBlockHound(); }
    @Autowired Environment environment;
    @Autowired UserRepository users;
    @Autowired PasswordEncoder encoder;
    @Autowired JwtService jwt;
    @Autowired ObjectMapper mapper;
    @Autowired TestEndpoints endpoints;
    @Autowired ConnectionFactory applicationFactory;
    @LocalServerPort int port;
    private WebClient client;
    private LoopResources clientLoops;
    private User user;
    private String access;
    private final Set<String> refreshIds = java.util.concurrent.ConcurrentHashMap.newKeySet();
    private final List<Map<String, Object>> reports = new ArrayList<>();

    @BeforeEach void setUp() {
        var opts = ConnectionFactoryOptions.parse(environment.getRequiredProperty("spring.r2dbc.url"));
        assertEquals("ptssam_test", opts.getValue(ConnectionFactoryOptions.DATABASE));
        user = users.save(User.builder().email("load-" + UUID.randomUUID() + "@example.invalid")
                .password(encoder.encode("LoadTest1234!")).name("부하 테스트").build())
                .block(Duration.ofSeconds(10));
        assertNotNull(user);
        endpoints.userId = user.getId();
        access = jwt.createAccessToken(user.getId(), 0);
        clientLoops = LoopResources.create("load-client", 2, true);
        client = WebClient.builder().clientConnector(new ReactorClientHttpConnector(
                        HttpClient.create().runOn(clientLoops, false).responseTimeout(Duration.ofSeconds(15))))
                .baseUrl(TestHttp.baseUrl(port)).build();
    }

    @AfterEach void cleanUp() {
        try {
            // 로그인·재발급으로 생성한 정확한 JTI만 삭제한다. FLUSHDB나 광범위 삭제는 하지 않는다.
            var redis = new org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory(
                    environment.getRequiredProperty("spring.data.redis.host"),
                    environment.getProperty("spring.data.redis.port", Integer.class, 6379));
            redis.afterPropertiesSet(); redis.start();
            try {
                var template = new org.springframework.data.redis.core.ReactiveStringRedisTemplate(redis);
                if (user != null && !refreshIds.isEmpty()) {
                    template.delete(Flux.fromIterable(refreshIds).map(id ->
                            "ptssam:auth:refresh:{" + user.getId() + "}:" + id)).block(Duration.ofSeconds(10));
                }
            } finally { redis.destroy(); }
        } finally {
            if (user != null) users.deleteById(user.getId()).block(Duration.ofSeconds(10));
            if (clientLoops != null) clientLoops.disposeLater().block(Duration.ofSeconds(10));
        }
    }

    @Test @DisplayName("동시 요청·풀 대기·물리 연결 생성·API·이벤트 루프 지연을 기록한다")
    void exerciseAllScenarios() throws Exception {
        List<String> modes = List.of("baseline", "pool20", "pool2", "new-connection", "expire200ms", "slow-query-control");
        try {
            for (String mode : modes) {
                for (int concurrency : List.of(10, 40)) {
                    ConnectionFactory direct = directFactory();
                    CountingFactory counted = new CountingFactory(direct);
                    ConnectionPool pool = null;
                    if (!mode.equals("baseline") && !mode.equals("new-connection")) {
                        int size = mode.equals("pool2") || mode.equals("slow-query-control") ? 2 : 20;
                        var config = ConnectionPoolConfiguration.builder(counted).initialSize(size).maxSize(size)
                                .maxAcquireTime(Duration.ofSeconds(10));
                        if (mode.equals("expire200ms")) config.maxLifeTime(Duration.ofMillis(200));
                        pool = new ConnectionPool(config.build());
                        pool.warmup().block(Duration.ofSeconds(10));
                    }
                    endpoints.factory = pool == null ? counted : pool;
                    endpoints.mode = mode;
                    try {
                        // HTTP/JWT/serialization warm-up is excluded, physical re-creation during load is counted.
                        Flux.range(0, 80).concatMap(i -> probe()).then().block(Duration.ofSeconds(20));
                        counted.connectMs.clear();
                        Stats stats = new Stats(mode, concurrency);
                        ConnectionPool activePool = pool;
                        try (LagProbe lag = new LagProbe(endpoints.loops, activePool)) {
                            runWorkers(concurrency, Duration.ofSeconds(3), () -> probe().doOnNext(result -> {
                                stats.acquire.add(result.acquireMs());
                                stats.query.add(result.queryMs());
                            }).then(), stats);
                            reports.add(stats.report(lag, counted));
                        }
                    } finally {
                        if (pool != null) pool.disposeLater().block(Duration.ofSeconds(10));
                    }
                }
            }
            // Actual production login/refresh handlers, real DB/Redis/BCrypt. Test-only GET is not used here.
            var csrf = client.get().uri("/api/user/csrf").exchangeToMono(response -> {
                var cookie = response.cookies().getFirst("XSRF-TOKEN");
                return response.bodyToMono(JsonNode.class).map(body -> new Csrf(cookie.getValue(),
                        body.path("data").path("token").asString()));
            }).block(Duration.ofSeconds(10));
            assertNotNull(csrf);
            for (int concurrency : List.of(1, 10)) {
                Stats stats = new Stats("actual-login", concurrency);
                try (LagProbe lag = new LagProbe(endpoints.loops,
                        applicationFactory instanceof ConnectionPool pool ? pool : null)) {
                    runWorkers(concurrency, Duration.ofSeconds(3), () -> login(csrf).then(), stats);
                    reports.add(stats.report(lag, null));
                }
            }
            for (int concurrency : List.of(1, 10)) {
                // Each worker owns one session and rotates it sequentially. No intentional replay race.
                List<Session> sessions = new ArrayList<>();
                for (int i = 0; i < concurrency; i++) sessions.add(new Session(login(csrf).block(Duration.ofSeconds(10))));
                Stats stats = new Stats("actual-refresh", concurrency);
                try (LagProbe lag = new LagProbe(endpoints.loops,
                        applicationFactory instanceof ConnectionPool pool ? pool : null)) {
                    long started = System.nanoTime();
                    long deadline = started + Duration.ofSeconds(3).toNanos();
                    Flux.fromIterable(sessions).flatMap(session -> Mono.defer(() ->
                                    stats.observe(refresh(csrf, session.token)
                                            .doOnNext(token -> session.token = token).then())
                                            .doOnError(error -> session.failed = true)
                                            .onErrorResume(error -> Mono.empty()))
                            .repeat(() -> !session.failed && System.nanoTime() < deadline).then(), concurrency)
                            .then().block(Duration.ofSeconds(45));
                    stats.seconds = (System.nanoTime() - started) / 1e9;
                    reports.add(stats.report(lag, null));
                }
            }
        } finally {
            Map<String, Object> report = new LinkedHashMap<>();
            report.put("scope", "localhost test DB, real HTTP+Security, 2 server NIO loops / 2 separate client loops, closed-loop fixed concurrency, 80 GET warm-up requests, 3 seconds per row; same JVM/PC, not production capacity");
            report.put("java", System.getProperty("java.version"));
            report.put("os", System.getProperty("os.name") + " " + System.getProperty("os.arch"));
            report.put("blockhound", "enabled; allowance policy is defined in BlockHoundConfig");
            report.put("rows", reports);
            Path output = Path.of(System.getenv().getOrDefault("PTSSAM_LOAD_REPORT", "/tmp/ptssam-db-load.json"));
            Files.writeString(output, mapper.writerWithDefaultPrettyPrinter().writeValueAsString(report));
            for (Map<String, Object> row : reports) System.out.println("LOAD_RESULT " + mapper.writeValueAsString(row));
            System.out.println("LOAD_REPORT " + output);
        }
        assertEquals(16, reports.size());
        assertTrue(reports.stream().allMatch(row -> ((Number) row.get("errors")).intValue() == 0),
                "부하 중 실패 요청이 있음. JSON 보고서의 오류 유형·표본을 확인할 것");
    }

    private Mono<ProbeResult> probe() {
        return client.get().uri("/api/load-test/probe").headers(h -> h.setBearerAuth(access))
                .retrieve().bodyToMono(ProbeResult.class);
    }

    private Mono<String> login(Csrf csrf) {
        return client.post().uri("/api/user/login").cookie("XSRF-TOKEN", csrf.cookie())
                .header("X-XSRF-TOKEN", csrf.token()).contentType(MediaType.APPLICATION_JSON)
                .bodyValue(Map.of("email", user.getEmail(), "password", "LoadTest1234!"))
                .exchangeToMono(response -> tokenResponse(response));
    }

    private Mono<String> refresh(Csrf csrf, String token) {
        return client.post().uri("/api/user/refresh").cookie("XSRF-TOKEN", csrf.cookie())
                .cookie("refreshToken", token).header("X-XSRF-TOKEN", csrf.token())
                .exchangeToMono(response -> tokenResponse(response));
    }

    private Mono<String> tokenResponse(org.springframework.web.reactive.function.client.ClientResponse response) {
        if (!response.statusCode().is2xxSuccessful()) return response.createException().flatMap(Mono::error);
        var cookie = response.cookies().getFirst("refreshToken");
        if (cookie == null) return response.releaseBody().then(Mono.error(new IllegalStateException("missing refresh cookie")));
        String raw = cookie.getValue();
        // Release/consume the response before starting the next rotation, and validate returned access token too.
        return response.bodyToMono(JsonNode.class).map(body -> {
            assertEquals(user.getId(), jwt.validateAccessToken(body.path("data").path("accessToken").asString()).userId());
            refreshIds.add(jwt.validateRefreshToken(raw).tokenId());
            return raw;
        });
    }

    private void runWorkers(int concurrency, Duration duration, Supplier<Mono<Void>> operation, Stats stats) {
        long started = System.nanoTime(), deadline = started + duration.toNanos();
        Flux.range(0, concurrency).flatMap(worker -> Mono.defer(() ->
                        stats.observe(operation.get()).onErrorResume(error -> Mono.empty()))
                .repeat(() -> System.nanoTime() < deadline).then(), concurrency)
                .then().block(Duration.ofSeconds(45));
        stats.seconds = (System.nanoTime() - started) / 1e9;
    }

    private ConnectionFactory directFactory() {
        return ConnectionFactories.get(ConnectionFactoryOptions.parse(environment.getRequiredProperty("spring.r2dbc.url"))
                .mutate().option(ConnectionFactoryOptions.USER, environment.getRequiredProperty("spring.r2dbc.username"))
                .option(ConnectionFactoryOptions.PASSWORD, environment.getRequiredProperty("spring.r2dbc.password")).build());
    }

    record ProbeResult(double acquireMs, double queryMs) {}
    record Csrf(String cookie, String token) {}
    static class Session { String token; boolean failed; Session(String token) { this.token = token; } }

    @TestConfiguration(proxyBeanMethods = false)
    @RestController
    static class TestEndpoints {
        final LoopResources loops = LoopResources.create("load-server", 2, true);
        volatile ConnectionFactory factory;
        volatile String mode;
        volatile Long userId;
        @Bean WebServerFactoryCustomizer<NettyReactiveWebServerFactory> loadServerLoops() {
            return factory -> factory.addServerCustomizers(server -> server.runOn(loops, false));
        }
        @jakarta.annotation.PreDestroy void stop() { loops.disposeLater().block(Duration.ofSeconds(10)); }
        @GetMapping("/load-test/probe") Mono<ProbeResult> probe() {
            if (mode.equals("baseline")) return Mono.just(new ProbeResult(0, 0));
            return Mono.defer(() -> {
                long start = System.nanoTime();
                AtomicLong acquired = new AtomicLong();
                return Mono.usingWhen(Mono.from(factory.create()).doOnNext(c -> acquired.set(System.nanoTime())),
                        c -> {
                            String sql = mode.equals("slow-query-control")
                                    ? "SELECT id FROM users, pg_sleep(0.01) WHERE id=$1"
                                    : "SELECT id FROM users WHERE id=$1";
                            return Flux.from(c.createStatement(sql).bind(0, userId).execute())
                                    .concatMap(result -> result.map((row, meta) -> row.get("id", Long.class)))
                                    .single().map(id -> {
                                        if (!id.equals(userId)) throw new IllegalStateException("unexpected test user");
                                        return new ProbeResult((acquired.get() - start) / 1e6,
                                                (System.nanoTime() - acquired.get()) / 1e6);
                                    });
                        }, c -> Mono.from(c.close()));
            });
        }
    }

    static class CountingFactory implements ConnectionFactory {
        final ConnectionFactory delegate;
        final Queue<Double> connectMs = new ConcurrentLinkedQueue<>();
        CountingFactory(ConnectionFactory delegate) { this.delegate = delegate; }
        public Mono<? extends Connection> create() {
            return Mono.defer(() -> {
                long start = System.nanoTime();
                return Mono.from(delegate.create()).doOnNext(c -> connectMs.add((System.nanoTime() - start) / 1e6));
            });
        }
        public ConnectionFactoryMetadata getMetadata() { return delegate.getMetadata(); }
    }

    static class LagProbe implements AutoCloseable {
        final Queue<Double> lagMs = new ConcurrentLinkedQueue<>();
        final List<ScheduledFuture<?>> jobs = new ArrayList<>();
        final AtomicInteger pendingMax = new AtomicInteger(), allocatedMax = new AtomicInteger();
        LagProbe(LoopResources loops, ConnectionPool pool) {
            for (var executor : loops.onServer(false)) {
                AtomicLong expected = new AtomicLong(System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(10));
                jobs.add(executor.scheduleAtFixedRate(() -> {
                    long due = expected.getAndAdd(TimeUnit.MILLISECONDS.toNanos(10));
                    lagMs.add(Math.max(0, (System.nanoTime() - due) / 1e6));
                    if (pool != null) pool.getMetrics().ifPresent(m -> {
                        pendingMax.accumulateAndGet(m.pendingAcquireSize(), Math::max);
                        allocatedMax.accumulateAndGet(m.allocatedSize(), Math::max);
                    });
                }, 10, 10, TimeUnit.MILLISECONDS));
            }
        }
        public void close() { jobs.forEach(job -> job.cancel(false)); }
    }

    static class Stats {
        final String mode; final int concurrency;
        final Queue<Double> latency = new ConcurrentLinkedQueue<>(), failedLatency = new ConcurrentLinkedQueue<>();
        final Queue<Double> acquire = new ConcurrentLinkedQueue<>(), query = new ConcurrentLinkedQueue<>();
        final Queue<String> failures = new ConcurrentLinkedQueue<>();
        final AtomicInteger errors = new AtomicInteger();
        double seconds;
        Stats(String mode, int concurrency) { this.mode = mode; this.concurrency = concurrency; }
        Mono<Void> observe(Mono<Void> operation) {
            return Mono.defer(() -> {
                long start = System.nanoTime();
                return operation.doOnSuccess(v -> latency.add((System.nanoTime() - start) / 1e6))
                        .doOnError(error -> {
                            errors.incrementAndGet(); failedLatency.add((System.nanoTime() - start) / 1e6);
                            if (failures.size() < 5) failures.add(error.getClass().getSimpleName() + ": " +
                                    (error instanceof org.springframework.web.reactive.function.client.WebClientResponseException e
                                            ? e.getStatusCode().value() : "request failed"));
                        });
            });
        }
        Map<String, Object> report(LagProbe probe, CountingFactory counted) {
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("mode", mode); out.put("concurrency", concurrency); out.put("seconds", seconds);
            out.put("success", latency.size()); out.put("errors", errors.get());
            out.put("successRps", latency.size() / seconds); out.put("httpMs", distribution(latency));
            out.put("failedHttpMs", distribution(failedLatency)); out.put("acquireMs", distribution(acquire));
            out.put("queryMs", distribution(query)); out.put("eventLoopLagMs", distribution(probe.lagMs));
            out.put("pendingAcquireMax", probe.pendingMax.get()); out.put("allocatedMax", probe.allocatedMax.get());
            out.put("physicalConnectMs", counted == null ? null : distribution(counted.connectMs));
            out.put("failureSamples", new ArrayList<>(failures));
            return out;
        }
        static Map<String, Object> distribution(Collection<Double> values) {
            if (values.isEmpty()) return Map.of("n", 0);
            List<Double> sorted = values.stream().sorted().toList();
            return Map.of("n", sorted.size(), "mean", sorted.stream().mapToDouble(Double::doubleValue).average().orElseThrow(),
                    "p50", percentile(sorted, .5), "p95", percentile(sorted, .95), "p99", percentile(sorted, .99),
                    "max", sorted.getLast());
        }
        static double percentile(List<Double> sorted, double p) { return sorted.get((int) Math.ceil(sorted.size() * p) - 1); }
    }
}
