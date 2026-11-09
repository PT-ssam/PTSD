package com.ptssam.backendapi.domain.projects.service;


import com.ptssam.backendapi.domain.projects.repository.ProjectRepository;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

@Service
@RequiredArgsConstructor
public class ProjectService {

    private final ProjectRepository projectRepository;

    public Mono<Long> create(long userId, String title){
        return projectRepository.insert(userId, title.strip())
                .switchIfEmpty(Mono.error(new ResponseStatusException(
                        HttpStatus.UNAUTHORIZED,"활성 사용자 계정이 필요합니다.")
                ));
    }
}
