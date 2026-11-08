package com.ptssam.backendapi.domain.sessions.service;

import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Profile;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.UUID;

/**
 * 데모 리허설 회차와 WebSocket 접속 티켓을 Redis에서 관리한다.
 */
@Service
@Profile("ws-demo")
@RequiredArgsConstructor
public class DemoSessionService {
    private static final String PREFIX = "ptssam:ws-demo:session:";
    private static final Duration SESSION_TTL = Duration.ofHours(1);
    private static final Duration TICKET_TTL = Duration.ofSeconds(30);

    private final ReactiveStringRedisTemplate redis;

    /**
     * 새 회차를 만들고 소유자 ID를 Redis에 1시간 동안 저장한다.
     *
     * @param userId 인증된 사용자의 ID
     * @return 저장이 완료된 회차의 ID
     */
    public Mono<String> create(long userId) {
        return randomId().flatMap(sessionId ->
                redis.opsForValue()
                        .setIfAbsent(sessionKey(sessionId), Long.toString(userId), SESSION_TTL)
                        .filter(Boolean.TRUE::equals)
                        .switchIfEmpty(Mono.error(new IllegalStateException("회차 ID 충돌")))
                        .thenReturn(sessionId));
    }

    /**
     * 회차 소유자에게 30초 동안 유효한 일회용 WebSocket 티켓을 발급한다.
     * 회차가 없거나 요청자가 소유자가 아니면 모두 404로 처리한다.
     *
     * @param sessionId 접속할 회차의 ID
     * @param userId 티켓을 요청한 인증 사용자의 ID
     * @return 발급한 티켓과 UTC 기준 만료 시각
     */
    public Mono<TicketResponse> issueTicket(String sessionId, long userId) {
        String owner = Long.toString(userId);
        return redis.opsForValue().get(sessionKey(sessionId))
                .filter(owner::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "리허설 회차를 찾을 수 없습니다.")))
                .then(randomId())
                .flatMap(ticket -> Mono.defer(() -> {
                    var expiresAt = OffsetDateTime.now(ZoneOffset.UTC).plus(TICKET_TTL);
                    return redis.opsForValue()
                            .setIfAbsent(ticketKey(sessionId, ticket), owner, TICKET_TTL)
                            .filter(Boolean.TRUE::equals)
                            .switchIfEmpty(Mono.error(new IllegalStateException("티켓 충돌")))
                            .thenReturn(new TicketResponse(ticket, expiresAt.toString()));
                }));
    }

    /**
     * 티켓을 소비한 뒤 회차가 유효하고 소유자가 일치하는지 확인한다.
     *
     * @param sessionId 접속 요청의 회차 ID
     * @param ticket 접속 요청에 포함된 일회용 티켓
     * @return 검증된 소유자 ID 또는 검증에 실패한 경우 빈 {@link Mono}
     */
    public Mono<Long> consumeTicket(String sessionId, String ticket) {
        // 조회와 삭제를 한 연산으로 처리해 동시 요청에서도 티켓을 한 번만 사용할 수 있다.
        return redis.opsForValue().getAndDelete(ticketKey(sessionId, ticket))
                .flatMap(ticketOwner -> redis.opsForValue().get(sessionKey(sessionId))
                        .filter(ticketOwner::equals))
                .map(Long::valueOf);
    }

    /**
     * 티켓을 여러 장 발급받아도 같은 회차에서 AI 연결을 한 번만 시도하도록 표시한다.
     * 연결이 실패하거나 끊겨도 표시를 지우지 않으므로 다시 연결하려면 새 회차가 필요하다.
     *
     * @param sessionId 접속 티켓 검증을 통과한 회차의 ID
     * @return 처음 표시를 저장했으면 {@code true}, 이미 표시가 있으면 {@code false}
     */
    public Mono<Boolean> claimDemoStream(String sessionId) {
        return redis.opsForValue()
                .setIfAbsent(sessionKey(sessionId) + ":claimed", "1", SESSION_TTL);
    }

    // 첫 UUID 생성 시 난수 초기화가 이벤트 루프를 막을 수 있어 별도 스케줄러에서 실행한다.
    // TODO: blockhound 테스트 필요
    private static Mono<String> randomId() {
        return Mono.fromCallable(() -> UUID.randomUUID().toString())
                .subscribeOn(Schedulers.boundedElastic());
    }

    private static String sessionKey(String sessionId) {
        return PREFIX + sessionId;
    }

    private static String ticketKey(String sessionId, String ticket) {
        // 회차 ID를 키에 포함해 다른 회차에서는 이 티켓을 조회할 수 없다.
        return sessionKey(sessionId) + ":ticket:" + ticket;
    }

    public record TicketResponse(String ticket, String expiresAt) {}
}
