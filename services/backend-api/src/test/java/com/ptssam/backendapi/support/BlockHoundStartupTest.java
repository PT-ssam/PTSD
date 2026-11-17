package com.ptssam.backendapi.support;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import reactor.blockhound.BlockingOperationError;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import reactor.test.StepVerifier;

import java.time.Duration;

@DisplayName("[공통] BlockHound · 초기 설치·타이머 동작")
class BlockHoundStartupTest {
    @Test
    @DisplayName("Spring 컨텍스트 없이도 이벤트 루프의 블로킹을 감지한다")
    void detectsBlockingBeforeSpringContext() {
        StepVerifier.create(Mono.fromCallable(() -> {
                    Thread.sleep(1);
                    return true;
                }).subscribeOn(Schedulers.parallel()))
                .expectError(BlockingOperationError.class)
                .verify(Duration.ofSeconds(3));
    }

    @Test
    @DisplayName("parallel 스케줄러의 각 타이머가 정상 실행된다")
    void timersRemainOperational() {
        int tasks = Schedulers.DEFAULT_POOL_SIZE * 2;
        StepVerifier.create(Flux.range(0, tasks)
                        .concatMap(index -> Mono.delay(Duration.ofMillis(1))))
                .expectNextCount(tasks)
                .expectComplete()
                .verify(Duration.ofSeconds(5));
    }
}
