package com.ptssam.backendapi.domain.sessions.service;

import com.ptssam.backendapi.domain.projects.entity.ProjectStatus;
import com.ptssam.backendapi.domain.sessions.repository.SessionRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

@Service
@RequiredArgsConstructor
public class SessionService {

    private final SessionRepository sessionRepository;

    /**
     * 로그인한 사용자가 소유한 READY 프로젝트에 새 세션을 생성한다.
     *
     * <p>프로젝트가 없거나, 삭제됐거나, 다른 사용자 소유면 404 오류를 전달한다.
     * 소유한 프로젝트가 READY 상태가 아니면 409 오류를 전달한다.
     * 조회 시 프로젝트 행에 공유 잠금을 걸고, 세션 저장까지 한 트랜잭션으로 처리한다.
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
}
