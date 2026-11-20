package com.ptssam.backendapi.domain.personas.service;

import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse;
import com.ptssam.backendapi.domain.personas.repository.PersonaQueryRepository;
import com.ptssam.backendapi.domain.personas.repository.PersonaQueryRepository.SetRow;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

@Service
@RequiredArgsConstructor
public class PersonaQueryService {
    private final PersonaQueryRepository repository;

    // 프로젝트의 최초 구성만 반환한다. 다섯 위원이 모두 준비되기 전에는 공개하지 않는다.
    public Mono<PersonaSetResponse> getInitial(long projectId, long userId) {
        return repository.findInitialMembers(projectId, userId).collectList()
                .map(rows -> {
                    if (rows.isEmpty()) {
                        throw new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.");
                    }
                    // 다른 프로젝트 구성원이 섞였거나 생성 중이면 일부 인물만 노출하지 않는다.
                    if (rows.size() != 5 || rows.stream().anyMatch(row -> row.member() == null)) {
                        throw new ResponseStatusException(HttpStatus.CONFLICT, "최초 심사위원 구성이 준비되지 않았습니다.");
                    }
                    return new PersonaSetResponse(rows.getFirst().setId().toString(),
                            rows.stream().map(SetRow::member).toList());
                });
    }
}
