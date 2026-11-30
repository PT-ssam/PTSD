package com.ptssam.backendapi.domain.notifications;

import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.ThreadLocalRandom;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import reactor.test.StepVerifier;
import tools.jackson.databind.json.JsonMapper;

@DisplayName("[알림] Redis 메시지와 SSE 연결")
class NotificationStreamIntegrationTest {
    private LettuceConnectionFactory factory;
    private NotificationStreamPublisher publisher;
    private NotificationStreamPublisher receiver;
    private long userId;

    @BeforeEach
    void connect() {
        String host = System.getenv().getOrDefault("SPRING_DATA_REDIS_HOST", "127.0.0.1");
        int port = Integer.parseInt(System.getenv().getOrDefault("SPRING_DATA_REDIS_PORT", "6379"));
        factory = new LettuceConnectionFactory(host, port);
        factory.afterPropertiesSet();
        var redis = new ReactiveStringRedisTemplate(factory);
        publisher = new NotificationStreamPublisher(redis, JsonMapper.builder().build());
        receiver = new NotificationStreamPublisher(redis, JsonMapper.builder().build());
        userId = ThreadLocalRandom.current().nextLong(1_000_000_000L, 2_000_000_000L);
    }

    @AfterEach
    void disconnect() {
        factory.destroy();
    }

    @Test
    @DisplayName("다른 인스턴스에서 발행해도 내 알림만 ID와 함께 수신한다")
    void deliversOnlyToRecipient() {
        String payload = "{\"notificationId\":\"42\"}";
        StepVerifier.create(receiver.stream(userId, Instant.now().plusSeconds(20)))
                .expectNextMatches(event -> "ready".equals(event.comment()))
                .then(() -> publisher.publish(userId + 1, "{\"notificationId\":\"41\"}")
                        .then(publisher.publish(userId, payload)).block(Duration.ofSeconds(3)))
                .expectNextMatches(event -> "notification".equals(event.event()) && "42".equals(event.id())
                        && payload.equals(event.data()))
                .thenCancel().verify(Duration.ofSeconds(5));
    }

    @Test
    @DisplayName("토큰의 남은 유효 시간이 지나면 열린 스트림을 종료한다")
    void endsAtExpiry() {
        StepVerifier.create(receiver.stream(userId, Instant.now().plusSeconds(2)))
                .expectNextMatches(event -> "ready".equals(event.comment()))
                .expectComplete().verify(Duration.ofSeconds(4));
    }
}
