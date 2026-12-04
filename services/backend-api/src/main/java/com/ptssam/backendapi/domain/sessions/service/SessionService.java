package com.ptssam.backendapi.domain.sessions.service;

import com.ptssam.backendapi.domain.sessions.dto.SessionConnectionConflict;
import com.ptssam.backendapi.domain.sessions.dto.SessionDisconnectCheckpoint;
import com.ptssam.backendapi.global.util.UuidGenerator;
import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.sessions.dto.CreateSessionRequest.FieldDataSelection;
import com.ptssam.backendapi.domain.sessions.dto.SessionStartData;
import com.ptssam.backendapi.domain.sessions.dto.SessionResumeData;
import com.ptssam.backendapi.domain.sessions.dto.SessionReportResponse;
import com.ptssam.backendapi.domain.sessions.dto.SessionReportRow;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;
import com.ptssam.backendapi.domain.sessions.repository.SessionFieldDataRepository;
import com.ptssam.backendapi.domain.sessions.repository.SessionRepository;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import io.r2dbc.spi.R2dbcException;
import io.r2dbc.spi.R2dbcTransientException;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.dao.TransientDataAccessException;
import org.springframework.data.redis.core.ReactiveStringRedisTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.core.scheduler.Schedulers;
import reactor.util.retry.Retry;
import tools.jackson.databind.ObjectMapper;

import java.time.Duration;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Objects;
import java.util.UUID;

@Service
@RequiredArgsConstructor
public class SessionService {
    public static final String FIELD_DATA_CHANGED = "FIELD_DATA_CHANGED";

    private static final Duration TICKET_TTL = Duration.ofSeconds(30);

    private final SessionRepository sessionRepository;
    private final SessionFieldDataRepository fieldDataRepository;
    private final UserRepository userRepository;
    private final ReactiveStringRedisTemplate redis;
    private final ObjectMapper objectMapper;

    @Value("${app.ws.resume-timeout}")
    private Duration resumeTimeout;

    /** 최초 구성의 전원이 참여하는 세션을 생성한다. */
    @Transactional
    public Mono<Long> create(long projectId, long userId, SessionMode mode) {
        return create(projectId, userId, mode, null, null, null, null);
    }

    /**
     * 로그인한 사용자가 소유한 READY 프로젝트에 세션을 생성한다.
     * 프로젝트와 활성 회원의 공유 잠금을 유지하면서 세션, 참여자, 선택한 현장데이터를 한 트랜잭션에 저장한다.
     * 프로젝트가 없거나 삭제됐거나 다른 사용자 소유이면 404, 준비되지 않았으면 409를 반환한다.
     * 명시한 구성이 해당 프로젝트에 없으면 404, 기본으로 사용할 최초 구성이 없으면 409를 반환한다.
     *
     * @param projectId 세션을 생성할 프로젝트 ID
     * @param userId 인증된 사용자 ID
     * @param mode 연습 또는 실전 모드
     * @param personaSetId 직접 선택한 구성 ID. 이전 회차 ID와 함께 지정할 수 없다.
     * @param sourceSessionId 구성을 가져올 같은 프로젝트의 회차 ID. 둘 다 생략하면 최초 구성을 사용한다.
     * @param participantPersonaIds 실제 참여자 ID 목록. 생략하면 구성원 전원이 참여한다.
     * @param fieldDataSelections 참여 위원별 현장데이터 선택. 자료 ID가 없으면 연결 없이 진행한다.
     * @return READY 상태로 저장된 세션 ID
     */
    @Transactional
    public Mono<Long> create(long projectId, long userId, SessionMode mode, Long personaSetId, Long sourceSessionId,
                             List<Long> participantPersonaIds, List<FieldDataSelection> fieldDataSelections) {
        if (personaSetId != null && sourceSessionId != null) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "구성 ID와 이전 회차 ID 중 하나만 지정하세요."));
        }
        return sessionRepository.findOwnedProject(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .flatMap(project -> {
                    if (project.status() != ProjectStatus.READY) {
                        return Mono.error(new ResponseStatusException(
                                HttpStatus.CONFLICT, "프로젝트가 연습 가능한 상태가 아닙니다."));
                    }
                    return resolveSetId(projectId, userId, project.initialSetId(), personaSetId, sourceSessionId);
                })
                .flatMap(setId -> sessionRepository.findSetReady(projectId, setId)
                        .switchIfEmpty(Mono.error(new ResponseStatusException(
                                personaSetId == null ? HttpStatus.CONFLICT : HttpStatus.NOT_FOUND,
                                "페르소나 구성을 찾을 수 없습니다.")))
                        .filter(Boolean.TRUE::equals)
                        .switchIfEmpty(Mono.error(new ResponseStatusException(
                                HttpStatus.CONFLICT, "페르소나 구성이 준비되지 않았습니다.")))
                        .flatMap(ready -> sessionRepository.findMembers(projectId, setId))
                        .map(members -> selectParticipants(members, participantPersonaIds, mode))
                        .flatMap(ids -> sessionRepository.insert(projectId, userId, mode, setId)
                                .flatMap(id -> sessionRepository.insertParticipants(id, ids)
                                        .then(Mono.defer(() -> saveFieldDataLinks(id, userId, ids, fieldDataSelections)))
                                        .then(fieldDataRepository.configuredLinksCurrent(id, userId)
                                                .filter(Boolean.TRUE::equals).switchIfEmpty(Mono.error(new ResponseStatusException(
                                                        HttpStatus.CONFLICT, "현장데이터가 변경됐습니다. 심사위원 구성을 다시 저장해 주세요."))))
                                        .then(fieldDataRepository.insertConfiguredLinks(id))
                                        .thenReturn(id))));
    }

    // 요청한 위원 모두가 실제 참여자여야 하며, 한 위원에 대한 선택은 한 번만 받는다.
    private Mono<Void> saveFieldDataLinks(long sessionId, long userId, List<Long> participants,
                                          List<FieldDataSelection> selections) {
        if (selections == null || selections.isEmpty()) return Mono.empty();

        var links = new HashMap<Long, Long>();
        for (var selection : selections) {
            if (!participants.contains(selection.personaId()) || links.containsKey(selection.personaId())) {
                return Mono.error(new ResponseStatusException(
                        HttpStatus.BAD_REQUEST, "현장데이터는 참여 위원별로 한 번만 선택할 수 있습니다."));
            }
            links.put(selection.personaId(), selection.fieldDataId());
        }
        links.values().removeIf(Objects::isNull);
        if (links.isEmpty()) return Mono.empty();

        return fieldDataRepository.insertLinks(sessionId, userId, links)
                .filter(inserted -> inserted == links.size())
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.BAD_REQUEST, "선택한 현장데이터를 사용할 수 없거나 위원 분야의 Q&A가 없습니다.")))
                .then();
    }

    // 이전 회차에서는 구성 ID만 읽는다. 참여자와 진행 상태는 새 회차 요청으로 결정한다.
    private Mono<Long> resolveSetId(long projectId, long userId, Long initialSetId, Long personaSetId,
                                    Long sourceSessionId) {
        if (sourceSessionId == null) {
            return Mono.justOrEmpty(personaSetId == null ? initialSetId : personaSetId)
                    .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "최초 구성이 없습니다.")));
        }
        return sessionRepository.findSourceSet(projectId, userId, sourceSessionId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "이전 회차를 찾을 수 없습니다.")))
                .flatMap(Mono::justOrEmpty)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "이전 회차의 구성이 없습니다.")));
    }

    private List<Long> selectParticipants(List<SessionRepository.SetMember> members, List<Long> requested,
                                          SessionMode mode) {
        if (members.isEmpty() || members.stream().anyMatch(member -> !member.belongsToProject())) {
            throw new ResponseStatusException(HttpStatus.CONFLICT, "구성원이 준비되지 않았습니다.");
        }
        List<Long> all = members.stream().map(SessionRepository.SetMember::id).toList();
        List<Long> selected = requested == null ? all : requested;
        if (requested != null && (requested.isEmpty() || requested.stream().anyMatch(id -> id == null || id <= 0)
                || new HashSet<>(requested).size() != requested.size() || !all.containsAll(requested))) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "참여자는 구성원 중에서 중복 없이 선택해야 합니다.");
        }
        if (mode == SessionMode.REAL && selected.size() < SessionMode.MIN_REAL_PARTICIPANTS) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "실전 모드에는 심사위원이 최소 5명 필요합니다.");
        }
        return selected;
    }

    /**
     * 로그인한 사용자가 소유한 READY 세션의 접속 티켓을 Redis에 30초간 저장한다.
     *
     * <p>조회할 수 없는 세션은 404, 조회했지만 READY가 아닌 세션은 409로 처리한다.
     *
     * @param sessionId 접속할 세션 ID
     * @param userId 액세스 토큰으로 인증된 사용자 ID
     * @param authVersion 요청에 사용된 액세스 토큰의 인증 버전
     * @return 티켓과 UTC 기준 만료 시각을 전달하는 Mono
     */
    public Mono<TicketResponse> issueTicket(long sessionId, long userId, int authVersion) {
        return sessionRepository.findOwnedSessionStatus(sessionId, userId, authVersion)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "세션을 찾을 수 없습니다.")))
                .filter(SessionStatus::connectable)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.CONFLICT, "접속할 수 없는 세션 상태입니다.")))
                // UUID 난수 초기화가 이벤트 루프를 막을 수 있어 별도 스케줄러에서 실행한다.
                .then(Mono.fromCallable(UuidGenerator::newString)
                        .subscribeOn(Schedulers.boundedElastic()))
                .flatMap(ticket -> {
                    var expiresAt = OffsetDateTime.now(ZoneOffset.UTC).plus(TICKET_TTL);
                    // 버전 0은 롤링 배포 중 구버전 파드도 읽을 수 있도록 기존 형식을 사용한다.
                    String ticketOwner = authVersion == 0 ? Long.toString(userId) : userId + ":" + authVersion;
                    return redis.opsForValue()
                            .setIfAbsent(ticketKey(sessionId, ticket), ticketOwner, TICKET_TTL)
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
     * @return 인증된 사용자 ID와 버전, 또는 티켓이 만료됐거나 접속할 수 없는 경우 빈 Mono
     */
    public Mono<TicketOwner> consumeTicket(long sessionId, String ticket) {
        return redis.opsForValue().getAndDelete(ticketKey(sessionId, ticket))
                .map(value -> {
                    String[] fields = value.split(":", 2);
                    // 배포 직전에 발급된 티켓은 사용자 ID만 저장돼 있다.
                    int authVersion = fields.length == 1 ? 0 : Integer.parseInt(fields[1]);
                    return new TicketOwner(Long.parseLong(fields[0]), authVersion);
                })
                .flatMap(owner -> sessionRepository.findOwnedSessionStatus(sessionId, owner.userId(), owner.authVersion())
                        .filter(SessionStatus::connectable)
                        .map(status -> owner));
    }

    // 티켓 소비 후에도 사용자 행을 잠그고, 탈퇴나 비밀번호 변경이 먼저 반영됐으면 시작을 거부한다.
    public Mono<SessionConnectionConflict> findConnectionConflict(long sessionId, long userId, int authVersion) {
        return sessionRepository.findConnectionConflict(sessionId, userId, authVersion);
    }

    @Transactional
    public Mono<Void> cancel(long sessionId, long userId, int authVersion) {
        return userRepository.lockActiveUser(userId)
                .flatMap(locked -> sessionRepository.findOwnedSessionStatus(sessionId, locked, authVersion))
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "세션을 찾을 수 없습니다.")))
                .flatMap(status -> sessionRepository.cancel(sessionId, userId))
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "취소할 수 없는 회차입니다.")))
                .then();
    }

    @Transactional
    public Mono<Void> cancelRelay(long sessionId, long userId, UUID token) {
        return userRepository.lockActiveUser(userId)
                .flatMap(owner -> sessionRepository.cancelRelay(sessionId, owner, token))
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(new IllegalStateException("취소할 연결이 만료됐습니다."))).then();
    }

    public Mono<Boolean> resetUnconnectedStart(long sessionId) {
        return sessionRepository.resetUnconnectedStart(sessionId);
    }

    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<SessionStartData> start(long sessionId, long userId, int authVersion) {
        return userRepository.lockActiveUser(userId)
                .flatMap(lockedUserId -> fieldDataRepository.configuredLinksCurrent(sessionId, lockedUserId)
                        .filter(Boolean.TRUE::equals)
                        .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, FIELD_DATA_CHANGED)))
                        .flatMap(current -> sessionRepository.start(sessionId, lockedUserId, authVersion)));
    }

    @Transactional
    public Mono<SessionResumeData> claimResume(long sessionId, long userId, int authVersion) {
        return userRepository.lockActiveUser(userId)
                .flatMap(locked -> sessionRepository.claimResume(sessionId, locked, authVersion, resumeTimeout.toMillis()));
    }

    @Transactional
    public Mono<Boolean> pause(long sessionId, long userId, int schemaVersion, String snapshotJson) {
        return userRepository.lockActiveUser(userId)
                .flatMap(locked -> sessionRepository.pause(sessionId, schemaVersion, snapshotJson));
    }

    @Transactional
    public Mono<Boolean> confirmResume(long sessionId, long userId, int authVersion, UUID token) {
        return userRepository.lockActiveUser(userId)
                .flatMap(locked -> sessionRepository.confirmResume(sessionId, locked, authVersion, token));
    }

    @Transactional
    public Mono<Void> releaseResume(long sessionId, long userId, UUID token) {
        return releaseResume(sessionId, userId, token,
                new SessionDisconnectCheckpoint(0, null));
    }

    @Transactional
    public Mono<Void> releaseResume(long sessionId, long userId, UUID token,
                                    SessionDisconnectCheckpoint checkpoint) {
        return userRepository.lockActiveUser(userId).flatMap(locked -> sessionRepository.releaseResume(sessionId, token, checkpoint));
    }

    public Mono<String> findStartQuestions(long sessionId) {
        return sessionRepository.findStartQuestions(sessionId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "진행 중인 세션을 찾을 수 없습니다.")));
    }

    // 진행 중인 회차에서 위원에게 직접 지정한 현장 Q&A를 조회한다.
    public Mono<String> findFieldData(long sessionId) {
        return fieldDataRepository.findForActiveSession(sessionId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "진행 중인 세션을 찾을 수 없습니다.")));
    }

    public Mono<Long> addSessionQuestion(long sessionId, long personaId, String text, Integer priority,
                                         tools.jackson.databind.JsonNode metadata) {
        String trimmed = text == null ? "" : text.trim();
        if (trimmed.isEmpty()) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "질문 내용이 비어 있습니다."));
        }
        int resolvedPriority = priority == null ? 0 : priority;
        if (metadata != null && !metadata.isNull() && !metadata.isObject()) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "metadata는 JSON 객체여야 합니다."));
        }
        String metadataJson = (metadata == null || metadata.isNull()) ? "{}" : metadata.toString();
        String questionRef = (metadata != null && metadata.hasNonNull("questionRef"))
                ? metadata.get("questionRef").asText() : null;
        return sessionRepository.addSessionQuestion(sessionId, personaId, trimmed, resolvedPriority, metadataJson, questionRef)
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.NOT_FOUND, "세션 또는 참여 심사위원을 찾을 수 없습니다.")));
    }

    // 평가 중에는 상태만, 완료 또는 실패 시에는 해당 결과도 함께 내려준다.
    public Mono<SessionReportResponse> findReport(long sessionId, long userId, int authVersion) {
        return sessionRepository.findOwnedReport(sessionId, userId, authVersion)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "세션을 찾을 수 없습니다.")))
                .map(row -> toReportResponse(sessionId, row));
    }

    private SessionReportResponse toReportResponse(long sessionId, SessionReportRow row) {
        String id = Long.toString(sessionId);
        switch (row.status()) {
            case EVALUATING -> {
                if ("PENDING".equals(row.jobStatus()) || "DISPATCHED".equals(row.jobStatus())) {
                    return new SessionReportResponse(id, row.status(), null, null, null, List.of(), row.progressPercent());
                }
            }
            case EVALUATED -> {
                if (row.reportJson() != null && row.reportVersion() != null) {
                    return new SessionReportResponse(id, row.status(), row.reportVersion(),
                            objectMapper.readTree(row.reportJson()), null, row.bookmarkedQuestionRefs(), 100);
                }
            }
            case EVALUATION_FAILED -> {
                if ("FAILED".equals(row.jobStatus()) && row.errorCode() != null) {
                    return new SessionReportResponse(id, row.status(), null, null, row.errorCode(), List.of(), null);
                }
            }
            default -> { }
        }
        throw new ResponseStatusException(HttpStatus.CONFLICT, "평가 결과를 조회할 수 없는 세션 상태입니다.");
    }

    // 정상 종료 후 평가를 등록한다. 일시적인 DB 오류가 나면 상태 전환과 작업 등록을 함께 재시도한다.
    public Mono<Void> endAndQueueEvaluation(long sessionId) {
        return Mono.defer(() -> sessionRepository.endAndQueueEvaluation(sessionId))
                .retryWhen(Retry.backoff(2, Duration.ofMillis(100))
                        .filter(SessionService::isTransientEvaluationDatabaseError)
                        .onRetryExhaustedThrow((spec, signal) -> signal.failure()));
    }

    private static boolean isTransientEvaluationDatabaseError(Throwable error) {
        Throwable databaseError = error instanceof R2dbcException ? error : error.getCause();
        // 드라이버의 트랜잭션 오류, 잠금 대기 초과, 연결 단절은 Spring 분류에서 빠질 수 있다.
        return error instanceof TransientDataAccessException
                || databaseError instanceof R2dbcException r2dbc
                && (r2dbc instanceof R2dbcTransientException
                    || "55P03".equals(r2dbc.getSqlState()) || "08006".equals(r2dbc.getSqlState()));
    }

    // 종료 확인 전에 중계가 끝나면 회차 종료 시각만 기록한다.
    public Mono<Boolean> saveCheckpoint(long sessionId, UUID token, String snapshot) {
        return sessionRepository.saveCheckpoint(sessionId, token, snapshot);
    }

    @Transactional
    public Mono<Void> completeRecoveredEvaluation(long sessionId, long userId, int authVersion, UUID token) {
        return confirmResume(sessionId, userId, authVersion, token)
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(new IllegalStateException("회차 복구 권한이 만료됐습니다.")))
                .then(Mono.defer(() -> sessionRepository.endAndQueueEvaluation(sessionId)));
    }

    public Mono<Void> endLostCheckpoint(long sessionId, UUID token) {
        return sessionRepository.endLostCheckpoint(sessionId, token);
    }

    public Mono<Void> disconnectInitial(long sessionId,
                                         SessionDisconnectCheckpoint checkpoint) {
        return sessionRepository.disconnectInitial(sessionId, checkpoint);
    }

    public Mono<Void> end(long sessionId) {
        return sessionRepository.end(sessionId);
    }

    private static String ticketKey(long sessionId, String ticket) {
        // 티켓을 발급한 세션에 묶어 다른 세션 경로에서 사용할 수 없게 한다.
        return "ptssam:session:" + sessionId + ":ticket:" + ticket;
    }

    public record TicketResponse(String ticket, String expiresAt) {}

    public record TicketOwner(long userId, int authVersion) {}
}
