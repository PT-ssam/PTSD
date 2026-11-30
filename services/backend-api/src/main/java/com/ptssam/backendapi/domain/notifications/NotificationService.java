package com.ptssam.backendapi.domain.notifications;

import java.time.Duration;
import java.util.List;
import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.reactive.TransactionSynchronization;
import org.springframework.transaction.reactive.TransactionSynchronizationManager;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

@Service
@Slf4j
@RequiredArgsConstructor
public class NotificationService {
    private final NotificationRepository repository;
    private final NotificationStreamPublisher publisher;
    private final ObjectMapper mapper;

    public Mono<Void> record(long userId, String type, long projectId, Long sessionId,
                             Long personaSetId, String eventKey) {
        return TransactionSynchronizationManager.forCurrentTransaction().flatMap(tx ->
                repository.insert(userId, type, projectId, sessionId, personaSetId, eventKey)
                        .doOnNext(item -> {
                            String payload = mapper.writeValueAsString(item);
                            tx.registerSynchronization(new TransactionSynchronization() {
                                @Override
                                public Mono<Void> afterCommit() {
                                    return Mono.defer(() -> publisher.publish(userId, payload))
                                            .timeout(Duration.ofSeconds(2))
                                            .onErrorResume(error -> {
                                                log.warn("Failed to publish committed notification {}", item.notificationId(), error);
                                                return Mono.empty();
                                            });
                                }
                            });
                        }).then());
    }

    public record Page(List<NotificationItem> items, long unreadCount, String nextCursor) {}

    Mono<Page> list(long userId, boolean unread, Long cursor, int limit) {
        if (limit < 1 || limit > 50 || (cursor != null && cursor <= 0)) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "페이지 범위를 확인해 주세요."));
        }
        return repository.page(userId, unread, cursor, limit + 1).collectList()
                .zipWith(repository.unreadCount(userId), (rows, count) -> {
                    if (rows.size() <= limit) return new Page(rows, count, null);
                    return new Page(rows.subList(0, limit), count, rows.get(limit - 1).notificationId());
                });
    }

    Mono<Void> read(long userId, long id) {
        return repository.read(userId, id).flatMap(updated -> updated == 0
                ? Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "알림을 찾을 수 없습니다."))
                : Mono.empty());
    }

    Mono<Void> readAll(long userId) {
        return repository.readAll(userId);
    }
}
