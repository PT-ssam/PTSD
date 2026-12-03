package com.ptssam.backendapi.domain.sessions;

import com.ptssam.backendapi.domain.sessions.entity.SessionStatus;
import com.ptssam.backendapi.domain.sessions.repository.SessionRepository;
import com.ptssam.backendapi.domain.sessions.service.SessionService;
import com.ptssam.backendapi.domain.user.repository.UserRepository;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;
import reactor.test.StepVerifier;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.Mockito.*;

@DisplayName("[서비스] 회차 취소")
class SessionCancelTest {
    private final SessionRepository sessions = mock(SessionRepository.class);
    private final UserRepository users = mock(UserRepository.class);
    private final SessionService service = new SessionService(sessions, null, users, null, null);

    @Test
    @DisplayName("다른 사용자의 회차는 404로 응답하고 변경하지 않는다")
    void hidesUnownedSession() {
        when(users.lockActiveUser(7L)).thenReturn(Mono.just(7L));
        when(sessions.findOwnedSessionStatus(3, 7, 0)).thenReturn(Mono.empty());
        StepVerifier.create(service.cancel(3, 7, 0)).expectErrorSatisfies(error ->
                assertThat(((ResponseStatusException) error).getStatusCode()).isEqualTo(HttpStatus.NOT_FOUND)).verify();
        verify(sessions, never()).cancel(anyLong(), anyLong());
    }

    @Test
    @DisplayName("조회 직후 종료가 먼저 확정되면 취소는 409로 응답한다")
    void rejectsLostRace() {
        when(users.lockActiveUser(7L)).thenReturn(Mono.just(7L));
        when(sessions.findOwnedSessionStatus(3, 7, 0)).thenReturn(Mono.just(SessionStatus.IN_PROGRESS));
        when(sessions.cancel(3, 7)).thenReturn(Mono.just(false));
        StepVerifier.create(service.cancel(3, 7, 0)).expectErrorSatisfies(error ->
                assertThat(((ResponseStatusException) error).getStatusCode()).isEqualTo(HttpStatus.CONFLICT)).verify();
    }
}
