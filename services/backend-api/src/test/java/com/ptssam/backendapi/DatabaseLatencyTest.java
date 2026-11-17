package com.ptssam.backendapi;

import com.ptssam.backendapi.global.config.BlockHoundConfig;
import io.r2dbc.spi.Connection;
import io.r2dbc.spi.ConnectionFactories;
import io.r2dbc.spi.ConnectionFactory;
import io.r2dbc.spi.ConnectionFactoryOptions;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.env.Environment;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;
import reactor.blockhound.BlockingOperationError;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import reactor.test.StepVerifier;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

import static org.junit.jupiter.api.Assertions.*;

@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[진단] DB · 연결·조회 지연 측정 (성능 보장 아님)")
class DatabaseLatencyTest {
    static { BlockHoundConfig.installBlockHound(); }
    private static final Duration TIMEOUT = Duration.ofSeconds(30);
    @Autowired Environment environment;
    @Autowired ConnectionFactory pooled;

    @Test @DisplayName("신규 물리 연결·기존 연결 조회·풀 획득과 조회를 분리 측정한다")
    void measureConnectionAndQueryLatency() {
        var options = ConnectionFactoryOptions.parse(environment.getRequiredProperty("spring.r2dbc.url"));
        assertEquals("ptssam_test", options.getValue(ConnectionFactoryOptions.DATABASE));
        ConnectionFactory direct = ConnectionFactories.get(options.mutate()
                .option(ConnectionFactoryOptions.USER, environment.getRequiredProperty("spring.r2dbc.username"))
                .option(ConnectionFactoryOptions.PASSWORD, environment.getRequiredProperty("spring.r2dbc.password"))
                .build());

        List<Double> connectTimes = new ArrayList<>(), freshQueryTimes = new ArrayList<>();
        // 초기화 비용도 보려고 신규 연결의 첫 표본은 버리지 않는다. 종료 시간은 별도다.
        Flux.range(0, 20).concatMap(index -> Mono.defer(() -> {
            long start = System.nanoTime();
            return Mono.usingWhen(Mono.from(direct.create()).doOnNext(connection ->
                            connectTimes.add(millisSince(start))),
                    connection -> timedQuery(connection).doOnNext(freshQueryTimes::add),
                    connection -> Mono.from(connection.close()));
        })).then().block(TIMEOUT);

        List<Double> reusedQueryTimes = Mono.usingWhen(Mono.from(direct.create()),
                connection -> Flux.range(0, 110)
                        .concatMap(index -> timedQuery(connection))
                        .skip(10).collectList(),
                connection -> Mono.from(connection.close())).block(TIMEOUT);

        // 먼저 풀 연결 하나를 준비한다. 이후 획득 대기 + 쿼리 + 풀 반환을 함께 측정한다.
        Mono.usingWhen(Mono.from(pooled.create()), DatabaseLatencyTest::query,
                connection -> Mono.from(connection.close())).block(TIMEOUT);
        List<Double> pooledTimes = Flux.range(0, 100).concatMap(index -> Mono.defer(() -> {
            long start = System.nanoTime();
            return Mono.usingWhen(Mono.from(pooled.create()), DatabaseLatencyTest::query,
                    connection -> Mono.from(connection.close())).map(value -> millisSince(start));
        })).collectList().block(TIMEOUT);

        print("new-connection-including-auth", connectTimes, 20);
        print("first-query-on-new-connection", freshQueryTimes, 20);
        print("query-on-reused-connection", reusedQueryTimes, 100);
        print("warm-pool-acquire-query-release", pooledTimes, 100);
        System.out.println("DB_LATENCY_SCOPE: localhost ptssam_test SELECT 1, sequential, BlockHound enabled; excludes HTTP/real SQL/load");
    }

    @Test @DisplayName("SCRAM 허용 후에도 일반 애플리케이션 sleep은 감지한다")
    void stillDetectsApplicationBlocking() {
        StepVerifier.create(Mono.fromCallable(() -> {
                    Thread.sleep(10);
                    return 1;
                }).subscribeOn(Schedulers.parallel()))
                .expectError(BlockingOperationError.class).verify(Duration.ofSeconds(5));
    }

    private static Mono<Integer> query(Connection connection) {
        return Flux.from(connection.createStatement("SELECT 1").execute())
                .concatMap(result -> result.map((row, metadata) -> row.get(0, Integer.class)))
                .single().doOnNext(value -> assertEquals(1, value));
    }

    private static Mono<Double> timedQuery(Connection connection) {
        return Mono.defer(() -> {
            long start = System.nanoTime();
            return query(connection).map(value -> millisSince(start));
        });
    }

    private static double millisSince(long start) { return (System.nanoTime() - start) / 1_000_000.0; }

    private static void print(String name, List<Double> values, int expected) {
        assertNotNull(values);
        assertEquals(expected, values.size());
        List<Double> sorted = values.stream().sorted().toList();
        System.out.printf(Locale.ROOT,
                "DB_LATENCY %s n=%d first=%.3f mean=%.3f p50=%.3f p95=%.3f max=%.3f ms%n",
                name, values.size(), values.getFirst(),
                values.stream().mapToDouble(Double::doubleValue).average().orElseThrow(),
                sorted.get((int) Math.ceil(sorted.size() * .50) - 1),
                sorted.get((int) Math.ceil(sorted.size() * .95) - 1), sorted.getLast());
    }
}
