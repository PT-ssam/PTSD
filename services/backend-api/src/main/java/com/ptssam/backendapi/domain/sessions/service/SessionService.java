package com.ptssam.backendapi.domain.sessions.service;

import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;
import com.ptssam.backendapi.domain.sessions.repository.SessionRepository;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.UUID;

@Service
@RequiredArgsConstructor
public class SessionService {

    private static final Duration TICKET_TTL = Duration.ofSeconds(30);

    private final SessionRepository sessionRepository;
    private final UserRepository userRepository;
    private final ReactiveStringRedisTemplate redis;

    /**
     * 로그인한 사용자가 소유한 READY 프로젝트에 새 세션을 생성한다.
     *
     * <p>프로젝트가 없거나, 삭제됐거나, 다른 사용자 소유면 404 오류를 전달한다.
     * 소유한 프로젝트가 READY 상태가 아니면 409 오류를 전달한다.
     * 조회 시 프로젝트와 활성 회원 행에 공유 잠금을 걸고, 세션 저장까지 한 트랜잭션으로 처리한다.
     *
     * @param projectId 세션을 생성할 프로젝트 ID
     * @param userId 액세스 토큰으로 인증된 사용자 ID
     * @return PostgreSQL에 READY 상태로 저장된 세션 ID를 전달하는 Mono
     */
    @Transactional
    public Mono<Long> create(long projectId, long userId) {
        return sessionRepository.findOwnedProjectStatus(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .filter(ProjectStatus.READY::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "프로젝트가 연습 가능한 상태가 아닙니다.")))
                .flatMap(status -> sessionRepository.insert(projectId, userId));
    }

    /**
     * 로그인한 사용자가 소유한 READY 세션의 접속 티켓을 Redis에 30초간 저장한다.
     *
     * <p>조회할 수 없는 세션은 404, 조회했지만 READY가 아닌 세션은 409로 처리한다.
     *
     * @param sessionId 접속할 세션 ID
     * @param userId 액세스 토큰으로 인증된 사용자 ID
     * @return 티켓과 UTC 기준 만료 시각을 전달하는 Mono
     */
    public Mono<TicketResponse> issueTicket(long sessionId, long userId) {
        return sessionRepository.findOwnedSessionStatus(sessionId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "세션을 찾을 수 없습니다.")))
                .filter(SessionStatus.READY::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "접속할 수 없는 세션 상태입니다.")))
                // UUID 난수 초기화가 이벤트 루프를 막을 수 있어 별도 스케줄러에서 실행한다.
                .then(Mono.fromCallable(() -> UUID.randomUUID().toString())
                        .subscribeOn(Schedulers.boundedElastic()))
                .flatMap(ticket -> {
                    var expiresAt = OffsetDateTime.now(ZoneOffset.UTC).plus(TICKET_TTL);
                    return redis.opsForValue()
                            .setIfAbsent(ticketKey(sessionId, ticket), Long.toString(userId), TICKET_TTL)
                            .filter(Boolean.TRUE::equals)
                            .switchIfEmpty(Mono.error(new IllegalStateException("접속 티켓 충돌")))
                            .thenReturn(new TicketResponse(ticket, expiresAt.toString()));
                });
    }

    /**
     * Redis에서 티켓을 한 번만 꺼내고, 발급 이후에도 사용자와 세션 상태가 유효한지 확인한다.
     *
     * @param sessionId 접속 경로에 있는 세션 ID
     * @param ticket FE가 접속 요청에 전달한 일회용 티켓
     * @return 인증된 사용자 ID 또는 티켓이 만료됐거나 접속할 수 없는 경우 빈 Mono
     */
    public Mono<Long> consumeTicket(long sessionId, String ticket) {
        return redis.opsForValue().getAndDelete(ticketKey(sessionId, ticket))
                .map(Long::valueOf)
                .flatMap(userId -> sessionRepository.findOwnedSessionStatus(sessionId, userId)
                        .filter(SessionStatus.READY::equals)
                        .map(status -> userId));
    }

    // 티켓을 소비한 뒤에도 회원탈퇴와 같은 잠금으로 활성 계정과 세션 상태를 다시 확인한다.
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<Boolean> start(long sessionId, long userId) {
        return userRepository.lockActiveUser(userId)
                .flatMap(lockedUserId -> sessionRepository.start(sessionId, lockedUserId))
                .defaultIfEmpty(false);
    }

    public Mono<Void> end(long sessionId) {
        return sessionRepository.end(sessionId);
    }

    private static String ticketKey(long sessionId, String ticket) {
        // 티켓을 발급한 세션에 묶어 다른 세션 경로에서 사용할 수 없게 한다.
        return "ptssam:session:" + sessionId + ":ticket:" + ticket;
    }

    public record TicketResponse(String ticket, String expiresAt) {}
}
