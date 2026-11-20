package com.ptssam.backendapi.domain.personas.service;

import com.ptssam.backendapi.domain.personas.dto.PersonaDraft;
import com.ptssam.backendapi.domain.personas.repository.PersonaRepository;
import com.ptssam.backendapi.domain.personas.repository.PersonaRepository.ExistingSet;
import com.ptssam.backendapi.domain.personas.repository.PersonaRepository.Member;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class PersonaService {
    static final int INITIAL_MEMBER_COUNT = 5;
    private final PersonaRepository repository;

    /** AI가 생성한 최초 5명을 등록한다. 최초 구성 공개는 생성 작업 성공을 처리하는 쪽에서 담당한다. */
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<Long> registerInitialSet(long projectId, List<PersonaDraft> drafts) {
        List<PersonaDraft> input = drafts == null ? List.of() : new ArrayList<>(drafts);
        return repository.lockProject(projectId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .flatMap(project -> repository.findCandidates(projectId, project.initialSetId()).collectList()
                        .flatMap(sets -> {
                            boolean published = project.initialSetId() != null;
                            if (sets.isEmpty() && !published) return create(projectId, input);
                            if (sets.size() != 1) return Mono.error(conflict());
                            return replay(projectId, sets.getFirst(), published, input);
                        }));
    }

    private Mono<Long> replay(long projectId, ExistingSet set, boolean published, List<PersonaDraft> input) {
        // 작업이 진행되거나 선택지가 비활성화되어도 최초 입력이 같으면 기존 작업을 그대로 둔다.
        if (set.jobStatus() == null || published != "SUCCEEDED".equals(set.jobStatus())) {
            return Mono.error(conflict());
        }
        return repository.members(set.id()).collectList().map(members -> {
            if (members.size() != INITIAL_MEMBER_COUNT || input.size() != members.size()
                    || members.stream().anyMatch(member -> member.projectId() != projectId)) {
                throw conflict();
            }
            var saved = members.stream().map(Member::draft).collect(Collectors.toSet());
            if (!saved.equals(new HashSet<>(input))) throw conflict();
            return set.id();
        });
    }

    private Mono<Long> create(long projectId, List<PersonaDraft> input) {
        if (input.size() != INITIAL_MEMBER_COUNT || input.stream().anyMatch(draft ->
                draft == null || draft.name() == null || draft.name().isBlank() || draft.name().indexOf(0) >= 0)) {
            return Mono.error(invalidDrafts());
        }
        var requestedFields = input.stream().map(PersonaDraft::fieldId).collect(Collectors.toSet());
        return repository.requiredInitialFieldIds().collect(Collectors.toSet())
                .filter(required -> requestedFields.size() == INITIAL_MEMBER_COUNT && required.equals(requestedFields))
                .switchIfEmpty(Mono.error(invalidDrafts()))
                .thenMany(Flux.fromIterable(input)
                        .concatMap(draft -> repository.lockActiveFieldId(projectId, draft)
                                .switchIfEmpty(Mono.error(invalidDrafts()))))
                .then(repository.insertSet(projectId))
                .flatMap(setId -> Flux.fromIterable(input)
                        .concatMap(draft -> repository.insertPersona(projectId, draft))
                        .sort().index()
                        .concatMap(entry -> repository.insertMember(setId, entry.getT2(), entry.getT1().intValue()))
                        .then(repository.insertPendingJob(setId))
                        .thenReturn(setId));
    }

    private static ResponseStatusException invalidDrafts() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST,
                "필수 다섯 분야마다 이름과 유효한 선택지를 가진 심사위원 한 명이 필요합니다.");
    }

    private static ResponseStatusException conflict() {
        return new ResponseStatusException(HttpStatus.CONFLICT, "기존 최초 심사위원 구성과 일치하지 않습니다.");
    }
}
