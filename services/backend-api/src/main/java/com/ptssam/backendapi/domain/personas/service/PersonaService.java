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

    public record Revision(long setId, boolean created) {}

    /** 원본을 보존하고 변경된 위원만 새 구성에 교체한다. 변경이 없으면 원본 ID를, 이전 편집을 재요청하면 당시 결과 ID를 반환한다. */
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<Revision> reviseMember(long projectId, long userId, long setId, long personaId, PersonaDraft draft) {
        return revise(projectId, userId, setId, personaId, draft);
    }

    /** 원본 위원을 그대로 복사하고 마지막 표시 순서 다음에 새 위원 한 명을 추가한다. */
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<Revision> addMember(long projectId, long userId, long setId, PersonaDraft draft) {
        return revise(projectId, userId, setId, null, draft);
    }

    private Mono<Revision> revise(long projectId, long userId, long setId, Long personaId, PersonaDraft draft) {
        var notFound = new ResponseStatusException(HttpStatus.NOT_FOUND, "수정할 심사위원을 찾을 수 없습니다.");
        return repository.lockOwnedProject(projectId, userId)
                .switchIfEmpty(Mono.error(notFound))
                .flatMap(project -> {
                    if (invalidName(draft)) {
                        return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "유효한 심사위원 이름이 필요합니다."));
                    }
                    return repository.revisionKey(setId, personaId, draft);
                })
                .flatMap(revisionKey -> repository.findRevision(projectId, revisionKey)
                        .map(resultId -> new Revision(resultId, false))
                        .switchIfEmpty(Mono.defer(() -> reviseSource(projectId, setId, personaId, draft, revisionKey))));
    }

    private Mono<Revision> reviseSource(long projectId, long setId, Long personaId, PersonaDraft draft,
                                        byte[] revisionKey) {
        var notFound = new ResponseStatusException(HttpStatus.NOT_FOUND, "수정할 심사위원을 찾을 수 없습니다.");
        return repository.lockSourceSet(projectId, setId)
                .flatMap(lockedSet -> repository.lockMembershipRows(lockedSet)
                        .then(repository.lockRevisionSource(projectId, lockedSet, personaId)))
                .switchIfEmpty(Mono.error(notFound))
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "구성이 공개되지 않았습니다.")))
                .thenMany(repository.members(setId)).collectList()
                .flatMap(members -> {
                    if (members.size() < INITIAL_MEMBER_COUNT || members.size() > 8) {
                        return Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "기준 구성에는 심사위원이 5~8명 필요합니다."));
                    }
                    if (members.stream().anyMatch(member -> member.projectId() != projectId)) {
                        return Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "구성원의 프로젝트가 일치하지 않습니다."));
                    }
                    if (members.stream().anyMatch(member -> !member.ready())) {
                        return Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "기준 구성에 미완성 심사위원이 있습니다."));
                    }
                    int newOrder;
                    if (personaId == null) {
                        if (members.size() == 8) {
                            return Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "구성원이 이미 8명입니다."));
                        }
                        // 조회 결과는 원본 display_order 순이며 중간의 빈 순서는 유지한다.
                        int lastOrder = members.getLast().displayOrder();
                        if (lastOrder == Integer.MAX_VALUE) {
                            return Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "마지막 표시 순서 뒤에 추가할 수 없습니다."));
                        }
                        newOrder = lastOrder + 1;
                    } else {
                        Member target = members.stream().filter(member -> member.personaId() == personaId)
                                .findFirst().orElseThrow(() -> notFound);
                        if (target.draft().equals(draft)) return Mono.just(new Revision(setId, false));
                        newOrder = target.displayOrder();
                    }
                    return createRevision(projectId, members, newOrder, draft, revisionKey);
                });
    }

    private Mono<Revision> createRevision(long projectId, List<Member> members, int newOrder, PersonaDraft draft,
                                          byte[] revisionKey) {
        return repository.lockActiveFieldId(projectId, draft)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "유효하지 않은 선택지입니다.")))
                .then(repository.insertPersona(projectId, draft))
                .flatMap(newId -> repository.insertSet(projectId, revisionKey)
                        .flatMap(newSet -> copyMembers(newSet, members, newOrder, newId)));
    }

    private Mono<Revision> copyMembers(long setId, List<Member> members, int newOrder, long newId) {
        return Flux.fromIterable(members)
                .filter(member -> member.displayOrder() != newOrder)
                .concatMap(member -> repository.insertMember(setId, member.personaId(), member.displayOrder()))
                .then(repository.insertMember(setId, newId, newOrder))
                .then(repository.insertPendingJob(setId))
                .thenReturn(new Revision(setId, true));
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
        if (input.size() != INITIAL_MEMBER_COUNT || input.stream().anyMatch(PersonaService::invalidName)) {
            return Mono.error(invalidDrafts());
        }
        var requestedFields = input.stream().map(PersonaDraft::fieldId).collect(Collectors.toSet());
        return repository.requiredInitialFieldIds().collect(Collectors.toSet())
                .filter(required -> requestedFields.size() == INITIAL_MEMBER_COUNT && required.equals(requestedFields))
                .switchIfEmpty(Mono.error(invalidDrafts()))
                .thenMany(Flux.fromIterable(input)
                        .concatMap(draft -> repository.lockActiveFieldId(projectId, draft)
                                .switchIfEmpty(Mono.error(invalidDrafts()))))
                .then(repository.insertSet(projectId, null))
                .flatMap(setId -> Flux.fromIterable(input)
                        .concatMap(draft -> repository.insertPersona(projectId, draft))
                        .sort().index()
                        .concatMap(entry -> repository.insertMember(setId, entry.getT2(), entry.getT1().intValue()))
                        .then(repository.insertPendingJob(setId))
                        .thenReturn(setId));
    }

    private static boolean invalidName(PersonaDraft draft) {
        return draft == null || draft.name() == null || draft.name().isBlank() || draft.name().indexOf(0) >= 0;
    }

    private static ResponseStatusException invalidDrafts() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST,
                "필수 다섯 분야마다 이름과 유효한 선택지를 가진 심사위원 한 명이 필요합니다.");
    }

    private static ResponseStatusException conflict() {
        return new ResponseStatusException(HttpStatus.CONFLICT, "기존 최초 심사위원 구성과 일치하지 않습니다.");
    }
}
