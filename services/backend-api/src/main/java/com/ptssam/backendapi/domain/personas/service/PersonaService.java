package com.ptssam.backendapi.domain.personas.service;

import com.ptssam.backendapi.domain.personas.exception.PersonaOptionInvalidException;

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
    private static final int MAX_MEMBER_COUNT = 10;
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
        return readyMembers(projectId, setId, personaId)
                .flatMap(members -> {
                    String avatarId = null;
                    int newOrder;
                    if (personaId == null) {
                        if (members.size() >= MAX_MEMBER_COUNT) {
                            return Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "심사위원은 최대 " + MAX_MEMBER_COUNT + "명까지 추가할 수 있습니다."));
                        }
                        // 조회 결과는 원본 display_order 순이며 중간의 빈 순서는 유지한다.
                        int lastOrder = members.getLast().displayOrder();
                        if (lastOrder == Integer.MAX_VALUE) {
                            return Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "마지막 표시 순서 뒤에 추가할 수 없습니다."));
                        }
                        newOrder = lastOrder + 1;
                    } else {
                        Member target = members.stream().filter(member -> member.personaId() == personaId)
                                .findFirst().orElseThrow();
                        if (target.draft().equals(draft)) {
                            return validateOptions(projectId, draft).thenReturn(new Revision(setId, false));
                        }
                        newOrder = target.displayOrder();
                        avatarId = target.avatarId();
                    }
                    return createRevision(projectId, members, newOrder, avatarId, draft, revisionKey);
                });
    }

    /** 위원과 질문을 재사용하고 새 구성에 아바타 선택을 저장한다. 동일 요청은 기존 구성 ID를 반환한다. */
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<Revision> changeAvatar(long projectId, long userId, long setId, long personaId, String avatarId) {
        return repository.lockOwnedProject(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .flatMap(project -> {
                    if (avatarId == null || avatarId.isBlank() || avatarId.indexOf(0) >= 0) {
                        return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "아바타 ID가 필요합니다."));
                    }
                    return repository.avatarRevisionKey(setId, personaId, avatarId);
                })
                .flatMap(key -> repository.findRevision(projectId, key).map(id -> new Revision(id, false))
                        .switchIfEmpty(Mono.defer(() -> readyMembers(projectId, setId, personaId)
                                .flatMap(members -> repository.lockAvatar(avatarId)
                                        .switchIfEmpty(Mono.error(new PersonaOptionInvalidException(
                                                "등록되지 않은 아바타입니다.")))
                                        .flatMap(avatar -> copyWithAvatar(projectId, setId, personaId, avatar, key, members))))));
    }

    private Mono<Revision> copyWithAvatar(long projectId, long setId, long personaId, String avatarId,
                                          byte[] key, List<Member> members) {
        Member target = members.stream().filter(member -> member.personaId() == personaId).findFirst().orElseThrow();
        if (avatarId.equals(target.avatarId())) return Mono.just(new Revision(setId, false));
        return repository.insertAvatarSet(projectId, setId, key)
                .flatMap(id -> Flux.fromIterable(members)
                        .concatMap(member -> repository.insertMember(id, member.personaId(), member.displayOrder(),
                                member.personaId() == personaId ? avatarId : member.avatarId()))
                        .then(Mono.just(new Revision(id, true))));
    }

    private Mono<List<Member>> readyMembers(long projectId, long setId, Long personaId) {
        var notFound = new ResponseStatusException(HttpStatus.NOT_FOUND, "수정할 심사위원을 찾을 수 없습니다.");
        return repository.lockSourceSet(projectId, setId)
                .flatMap(lockedSet -> repository.lockMembershipRows(lockedSet)
                        .then(repository.lockRevisionSource(projectId, lockedSet, personaId)))
                .switchIfEmpty(Mono.error(notFound))
                .filter(Boolean.TRUE::equals)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "구성이 공개되지 않았습니다.")))
                .thenMany(repository.members(setId)).collectList()
                .map(members -> {
                    if (members.stream().anyMatch(member -> member.projectId() != projectId)) {
                        throw new ResponseStatusException(HttpStatus.CONFLICT, "구성원의 프로젝트가 일치하지 않습니다.");
                    }
                    if (members.stream().anyMatch(member -> !member.ready())) {
                        throw new ResponseStatusException(HttpStatus.CONFLICT, "기준 구성에 미완성 심사위원이 있습니다.");
                    }
                    return members;
                });
    }

    private Mono<Revision> createRevision(long projectId, List<Member> members, int newOrder, String avatarId, PersonaDraft draft,
                                          byte[] revisionKey) {
        return validateOptions(projectId, draft)
                .then(repository.insertPersona(projectId, draft))
                .flatMap(newId -> repository.insertSet(projectId, revisionKey)
                        .flatMap(newSet -> copyMembers(newSet, members, newOrder, newId, avatarId)));
    }

    private Mono<Long> validateOptions(long projectId, PersonaDraft draft) {
        return repository.lockActiveFieldId(projectId, draft)
                .switchIfEmpty(Mono.error(new PersonaOptionInvalidException("유효하지 않은 선택지입니다.")));
    }

    // 속성을 수정한 위원은 기존 아바타를 계승하고, 새로 추가한 위원은 아바타 없이 시작한다.
    private Mono<Revision> copyMembers(long setId, List<Member> members, int newOrder, long newId, String avatarId) {
        return Flux.fromIterable(members)
                .filter(member -> member.displayOrder() != newOrder)
                .concatMap(member -> repository.insertMember(setId, member.personaId(), member.displayOrder(), member.avatarId()))
                .then(repository.insertMember(setId, newId, newOrder, avatarId))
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
