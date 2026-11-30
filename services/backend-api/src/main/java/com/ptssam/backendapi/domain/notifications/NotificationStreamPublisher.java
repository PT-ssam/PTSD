package com.ptssam.backendapi.domain.notifications;

import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.codec.ServerSentEvent;
import org.springframework.stereotype.Service;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.atomic.AtomicLong;

@Service
public class NotificationStreamPublisher {
    private static final String PREFIX = "ptssam:notifications:user:";
    private static final Duration HEARTBEAT = Duration.ofSeconds(15);
    private final ReactiveStringRedisTemplate redis;
    private final AtomicLong sequence = new AtomicLong();
    private final Flux<Delivery> deliveries;

    public NotificationStreamPublisher(ReactiveStringRedisTemplate redis, ObjectMapper mapper) {
        this.redis = redis;
        // 파드 내 첫 탭이 Redis를 구독한다. 마지막 탭이 닫히면 구독을 반환한다.
        deliveries = Flux.defer(() -> redis.listenToPatternLater(PREFIX + "*")
                        .flatMapMany(messages -> messages.map(message -> {
                            String payload = message.getMessage();
                            return new Delivery(sequence.incrementAndGet(), message.getChannel(),
                                    mapper.readTree(payload).path("notificationId").asString(), payload);
                        }).startWith(new Delivery(0, "", "", ""))))
                .replay(1).refCount(1);
    }

    public Mono<Void> publish(long userId, String payload) {
        return redis.convertAndSend(PREFIX + userId, payload).then();
    }

    // Redis 구독 확인 후 ready를 보내면 FE가 DB 목록을 조회해 연결 전 공백을 메울 수 있다.
    public Flux<ServerSentEvent<String>> stream(long userId, Instant expiresAt) {
        return Flux.defer(() -> {
            Duration remaining = Duration.between(Instant.now(), expiresAt);
            if (remaining.isNegative() || remaining.isZero()) return Flux.empty();
            long connectedAt = sequence.get();
            String channel = PREFIX + userId;
            return deliveries.switchOnFirst((first, signals) -> {
                if (!first.hasValue()) return signals.thenMany(Flux.<ServerSentEvent<String>>empty());
                var events = signals.filter(d -> d.sequence() > connectedAt && channel.equals(d.channel()))
                        .map(d -> ServerSentEvent.builder(d.payload()).event("notification").id(d.id()).build());
                var pings = Flux.interval(HEARTBEAT).map(tick -> comment("ping"));
                return events.mergeWith(pings).startWith(comment("ready"));
            }).take(remaining);
        });
    }

    private static ServerSentEvent<String> comment(String text) {
        return ServerSentEvent.<String>builder().comment(text).build();
    }

    private record Delivery(long sequence, String channel, String id, String payload) {}
}
