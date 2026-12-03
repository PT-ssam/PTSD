package com.ptssam.backendapi.domain.personas.service;

import com.ptssam.backendapi.domain.personas.exception.PersonaOptionInvalidException;

import com.ptssam.backendapi.domain.personas.dto.PersonaDraft;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetMemberPlan;
import com.ptssam.backendapi.domain.personas.dto.SavePersonaSetRequest;
import com.ptssam.backendapi.domain.personas.dto.TechnologySpecialtyDraft;
import com.ptssam.backendapi.domain.personas.repository.PersonaRepository;
import com.ptssam.backendapi.domain.personas.repository.PersonaResultRepository;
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
import tools.jackson.databind.ObjectMapper;

import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.function.Function;
import java.util.stream.IntStream;
import java.util.stream.Collectors;

@Service
@RequiredArgsConstructor
public class PersonaService {
    static final int INITIAL_MEMBER_COUNT = 5;
    private static final int MAX_MEMBER_COUNT = 10;
    private final PersonaRepository repository;
    private final PersonaResultRepository results;
    private final ObjectMapper objectMapper;

    /** AI가 생성한 최초 5명을 등록한다. 최초 구성 공개는 생성 작업 성공을 처리하는 쪽에서 담당한다. */
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<Long> registerInitialSet(long projectId, List<PersonaDraft> drafts) {
        return registerInitialSet(projectId, drafts, null);
    }

    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<Long> registerInitialSet(long projectId, List<PersonaDraft> drafts,
                                         List<TechnologySpecialtyDraft> technologySpecialties) {
        List<PersonaDraft> rawInput = drafts == null ? List.of() : new ArrayList<>(drafts);
        List<TechnologySpecialtyDraft> techSpecs = technologySpecialties == null ? List.of() : technologySpecialties;
        return repository.lockProject(projectId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .flatMap(project -> resolveTechnologySpecialties(projectId, rawInput, techSpecs)
                        .flatMap(input -> repository.findCandidates(projectId, project.initialSetId()).collectList()
                                .flatMap(sets -> {
                                    boolean published = project.initialSetId() != null;
                                    if (sets.isEmpty() && !published) return create(projectId, input);
                                    if (sets.size() != 1) return Mono.error(conflict());
                                    return replay(projectId, sets.getFirst(), published, input);
                                })));
    }

    private Mono<List<PersonaDraft>> resolveTechnologySpecialties(long projectId, List<PersonaDraft> rawInput,
                                                                  List<TechnologySpecialtyDraft> techSpecs) {
        boolean hasRefs = rawInput.stream().anyMatch(d -> d != null && d.technologySpecialtyRefs() != null && !d.technologySpecialtyRefs().isEmpty());
        if (techSpecs.isEmpty() && !hasRefs) {
            return Mono.just(rawInput.stream().map(d -> d == null ? null : d.canonical()).toList());
        }
        return repository.findActiveFieldIdByCode("TECHNOLOGY")
                .switchIfEmpty(Mono.error(invalidDrafts()))
                .flatMap(techFieldId -> {
                    var refMap = new java.util.LinkedHashMap<String, Long>();
                    return Flux.fromIterable(techSpecs)
                            .concatMap(item -> {
                                if (item == null || item.ref() == null || item.ref().isBlank()
                                        || item.name() == null || item.name().isBlank()) {
                                    return Mono.error(invalidDrafts());
                                }
                                String cleanName = item.name().trim();
                                if (cleanName.length() > 255) {
                                    return Mono.error(invalidDrafts());
                                }
                                return repository.upsertTechnologySpecialty(projectId, techFieldId, cleanName)
                                        .doOnNext(id -> refMap.put(item.ref().trim(), id));
                            })
                            .then(Mono.fromCallable(() -> {
                                List<PersonaDraft> resolved = new ArrayList<>(rawInput.size());
                                for (PersonaDraft d : rawInput) {
                                    if (d == null) {
                                        resolved.add(null);
                                        continue;
                                    }
                                    List<String> refs = d.technologySpecialtyRefs();
                                    if (refs != null && !refs.isEmpty()) {
                                        if (d.fieldId() != techFieldId) throw invalidDrafts();
                                        List<Long> ids = new ArrayList<>(d.resolvedSpecialtyIds());
                                        for (String ref : refs) {
                                            Long mapped = ref == null ? null : refMap.get(ref.trim());
                                            if (mapped == null) throw invalidDrafts();
                                            ids.add(mapped);
                                        }
                                        resolved.add(d.withResolvedSpecialties(ids));
                                    } else {
                                        resolved.add(d.canonical());
                                    }
                                }
                                return resolved;
                            }));
                });
    }

    public record Revision(long setId, boolean created) {}

    /** 기준 구성과 과거 회차를 보존하면서 최종 명단과 필요한 생성 작업을 함께 저장한다. */
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<Revision> saveSet(long projectId, long userId, SavePersonaSetRequest request) {
        return repository.lockOwnedProject(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .flatMap(project -> {
                    validateRoster(request);
                    long sourceSetId = request.sourcePersonaSetId();
                    return readyMembers(projectId, sourceSetId, null)
                            .flatMap(source -> saveResolvedRoster(projectId, userId, sourceSetId, source, request.members()));
                });
    }

    private static void validateRoster(SavePersonaSetRequest request) {
        if (request.sourcePersonaSetId() == null || request.sourcePersonaSetId() <= 0) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "기준 심사위원 구성 ID가 필요합니다.");
        }
        var members = request.members();
        if (members == null || members.size() < INITIAL_MEMBER_COUNT || members.size() > MAX_MEMBER_COUNT) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "심사위원은 5명 이상 10명 이하로 지정하세요.");
        }
        var existingIds = new HashSet<Long>();
        for (var member : members) {
            if (member == null || (member.personaId() == null && member.draft() == null)
                    || (member.draft() != null && invalidName(member.draft()))) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "심사위원 ID 또는 유효한 위원 설정이 필요합니다.");
            }
            if (member.personaId() != null && (member.personaId() <= 0 || !existingIds.add(member.personaId()))) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "심사위원 ID는 중복 없이 지정하세요.");
            }
            if (member.avatarId() != null && (member.avatarId().isBlank() || member.avatarId().indexOf(0) >= 0)) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "유효한 아바타 ID가 필요합니다.");
            }
        }
    }

    private Mono<Revision> saveResolvedRoster(long projectId, long userId, long sourceSetId, List<Member> source,
                                             List<SavePersonaSetRequest.Member> requested) {
        var byId = source.stream().collect(Collectors.toMap(Member::personaId, Function.identity()));
        return Flux.fromIterable(requested)
                .concatMap(member -> resolveFieldData(userId, member, byId.get(member.personaId()))
                        .flatMap(plan -> validateMemberOptions(projectId, plan).thenReturn(plan)))
                .collectList()
                .flatMap(roster -> repository.bulkRevisionKey(sourceSetId, objectMapper.writeValueAsString(roster))
                        .flatMap(key -> repository.findRevision(projectId, key)
                                .map(setId -> new Revision(setId, false))
                                .switchIfEmpty(Mono.defer(() -> reusePrepared(projectId, roster)
                                        .flatMap(resolved -> storeRoster(projectId, sourceSetId, source, resolved, key))))));
    }

    // 변경된 자료로는 새 위원을 만들어 질문을 다시 준비한다. 기존 회차는 원래 위원을 보존한다.
    private Mono<PersonaSetMemberPlan> resolveFieldData(long userId, SavePersonaSetRequest.Member member, Member previous) {
        var plan = planMember(member, previous);
        Long dataId = plan.newDraft() == null ? previous.fieldDataId() : plan.fieldDataId();
        if (dataId == null) return Mono.just(plan);
        var draft = plan.newDraft() == null ? previous.draft() : plan.newDraft();
        var missing = member.fieldData() == null
                ? Mono.just(new PersonaSetMemberPlan(null, draft, plan.avatarId(), null))
                : Mono.<PersonaSetMemberPlan>error(fieldDataUnavailable());
        return repository.lockFieldData(userId, draft.fieldId(), dataId)
                .map(version -> plan.newDraft() == null && previous.fieldDataQuestionVersion() == version
                        ? plan : new PersonaSetMemberPlan(null, draft, plan.avatarId(), dataId, version == 0 ? null : version))
                .switchIfEmpty(missing);
    }

    private PersonaSetMemberPlan planMember(SavePersonaSetRequest.Member member, Member previous) {
        if (member.personaId() != null && previous == null) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "기준 구성의 심사위원을 찾을 수 없습니다.");
        }
        var rawDraft = member.draft();
        if (rawDraft != null && hasInvalidSpecialtyIds(rawDraft)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "세부분야는 유효한 ID를 1개 이상 선택해야 합니다.");
        }
        var draft = rawDraft == null ? previous.draft() : rawDraft.canonical();
        String avatar = member.avatarId() != null ? member.avatarId() : (previous == null ? null : previous.avatarId());
        Long fieldDataId = member.fieldData() != null ? member.fieldData().fieldDataId()
                : inheritedFieldData(previous, draft);
        boolean unchanged = previous != null && draft.equals(previous.draft())
                && Objects.equals(fieldDataId, previous.fieldDataId());
        return unchanged ? new PersonaSetMemberPlan(previous.personaId(), null, avatar, null)
                : new PersonaSetMemberPlan(null, draft, avatar, fieldDataId);
    }

    private static Long inheritedFieldData(Member previous, PersonaDraft draft) {
        return previous != null && previous.draft().fieldId() == draft.fieldId() ? previous.fieldDataId() : null;
    }

    // 저장할 때는 미리보기와 별개로 활성 선택지와 자료 소유권을 다시 확인한다.
    private Mono<Void> validateMemberOptions(long projectId, PersonaSetMemberPlan plan) {
        Mono<Void> options = plan.newDraft() == null ? Mono.empty() : validateOptions(projectId, plan.newDraft()).then();
        Mono<Void> avatar = plan.avatarId() == null ? Mono.empty() : repository.lockAvatar(plan.avatarId())
                .switchIfEmpty(Mono.error(new PersonaOptionInvalidException("등록되지 않은 아바타입니다."))).then();
        return options.then(avatar);
    }

    // 같은 자료를 연결해 질문을 이미 만든 위원이 있으면 그 위원의 질문 ID를 그대로 사용한다.
    private Mono<List<PersonaSetMemberPlan>> reusePrepared(long projectId, List<PersonaSetMemberPlan> roster) {
        var used = new HashSet<Long>();
        roster.stream().map(PersonaSetMemberPlan::reusedPersonaId).filter(Objects::nonNull).forEach(used::add);
        return Flux.fromIterable(roster).concatMap(member -> {
            if (member.newDraft() == null) return Mono.just(member);
            return repository.findPreparedPersona(projectId, member.newDraft(), member.fieldDataId(), used.toArray(Long[]::new))
                    .map(id -> {
                        used.add(id);
                        return new PersonaSetMemberPlan(id, null, member.avatarId(), null);
                    }).defaultIfEmpty(member);
        }).collectList();
    }

    /** 설정 창에서 현재 위원과 자료 조합의 질문이 이미 준비됐는지 확인한다. */
    @Transactional(isolation = Isolation.READ_COMMITTED)
    public Mono<Boolean> questionReadiness(long projectId, long userId, PersonaDraft draft, Long fieldDataId) {
        if (invalidName(draft)) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "유효한 심사위원 설정이 필요합니다."));
        }
        return repository.lockOwnedProject(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .then(validateOptions(projectId, draft))
                .then(fieldDataId == null ? Mono.empty() : requireFieldData(userId, draft.fieldId(), fieldDataId))
                .then(repository.findPreparedPersona(projectId, draft, fieldDataId, new Long[0]).hasElement());
    }

    private Mono<Void> requireFieldData(long userId, long fieldId, long fieldDataId) {
        return repository.lockFieldData(userId, fieldId, fieldDataId)
                .switchIfEmpty(Mono.error(fieldDataUnavailable()))
                .then();
    }

    private static ResponseStatusException fieldDataUnavailable() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, "선택한 현장데이터를 사용할 수 없거나 위원 분야의 Q&A가 없습니다.");
    }

    private Mono<Revision> storeRoster(long projectId, long sourceSetId, List<Member> source,
                                       List<PersonaSetMemberPlan> roster, byte[] key) {
        boolean needsGeneration = roster.stream().anyMatch(member -> member.newDraft() != null);
        if (!needsGeneration && source.size() == roster.size() && IntStream.range(0, roster.size()).allMatch(index ->
                source.get(index).personaId() == roster.get(index).reusedPersonaId()
                        && Objects.equals(source.get(index).avatarId(), roster.get(index).avatarId()))) {
            return Mono.just(new Revision(sourceSetId, false));
        }
        // 새 위원이 없으면 이미 성공한 작업을 참조해 즉시 세션에서 사용할 수 있다.
        Mono<Long> newSet = needsGeneration ? repository.insertSet(projectId, key)
                : repository.insertAvatarSet(projectId, sourceSetId, key);
        return newSet.flatMap(setId -> Flux.fromIterable(roster).index().concatMap(entry -> {
                    var member = entry.getT2();
                    Mono<Long> persona = member.newDraft() == null ? Mono.just(member.reusedPersonaId())
                            : repository.insertPersona(projectId, member.newDraft(), member.fieldDataId());
                    return persona.flatMap(id -> repository.insertMember(
                            setId, id, entry.getT1().intValue(), member.avatarId()));
                })
                .then(needsGeneration ? repository.insertPendingJob(setId) : Mono.empty())
                .thenReturn(new Revision(setId, true)));
    }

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
                    if (hasInvalidSpecialtyIds(draft)) {
                        return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "세부분야는 유효한 ID를 1개 이상 선택해야 합니다."));
                    }
                    PersonaDraft canonical = draft.canonical();
                    Mono<Long> version = personaId == null ? Mono.just(0L)
                            : repository.lockRevisionFieldDataVersion(setId, personaId, canonical.fieldId()).defaultIfEmpty(0L);
                    Mono<Void> source = personaId == null ? Mono.empty()
                            : repository.lockRevisionSource(projectId, setId, personaId)
                                    .switchIfEmpty(Mono.error(notFound)).then();
                    // 복사할 위원이 오래된 자료를 쓰고 있으면 작업 등록이나 기존 결과 반환 전에 막는다.
                    return source.then(results.fieldDataCurrent(projectId, setId, personaId))
                            .filter(Boolean.TRUE::equals)
                            .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT,
                                    "다른 심사위원의 현장데이터가 변경됐습니다. 심사위원 구성을 한 번에 다시 저장해 주세요.")))
                            .then(version).flatMap(currentVersion -> repository.revisionKey(setId, personaId, canonical)
                            .flatMap(key -> currentVersion == 0 ? Mono.just(key) : repository.bulkRevisionKey(setId,
                                    objectMapper.writeValueAsString(List.of("field-data",
                                            java.util.HexFormat.of().formatHex(key), currentVersion))))
                            .flatMap(key -> repository.findRevision(projectId, key)
                                    .map(resultId -> new Revision(resultId, false))
                                    .switchIfEmpty(Mono.defer(() -> reviseSource(
                                            projectId, userId, setId, personaId, canonical, key, currentVersion)))));
                });
    }

    private Mono<Revision> reviseSource(long projectId, long userId, long setId, Long personaId, PersonaDraft draft,
                                        byte[] revisionKey, long currentVersion) {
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
                        if (target.draft().equals(draft) && target.fieldDataQuestionVersion() == currentVersion) {
                            return validateOptions(projectId, draft).thenReturn(new Revision(setId, false));
                        }
                        newOrder = target.displayOrder();
                        avatarId = target.avatarId();
                    }
                    Long fieldDataId = members.stream().filter(member -> Objects.equals(member.personaId(), personaId))
                            .findFirst().map(member -> inheritedFieldData(member, draft)).orElse(null);
                    String selectedAvatar = avatarId;
                    Mono<java.util.Optional<Long>> available = fieldDataId == null ? Mono.just(java.util.Optional.empty())
                            : repository.lockFieldData(userId, draft.fieldId(), fieldDataId)
                                    .map(version -> java.util.Optional.of(fieldDataId)).defaultIfEmpty(java.util.Optional.empty());
                    return available.flatMap(link -> createRevision(projectId, userId, members, newOrder,
                            selectedAvatar, draft, link.orElse(null), revisionKey));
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

    private Mono<Revision> createRevision(long projectId, long userId, List<Member> members, int newOrder,
                                          String avatarId, PersonaDraft draft, Long fieldDataId, byte[] revisionKey) {
        return validateOptions(projectId, draft)
                .then(fieldDataId == null ? Mono.empty() : requireFieldData(userId, draft.fieldId(), fieldDataId))
                .then(repository.insertPersona(projectId, draft, fieldDataId))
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

    private static boolean hasInvalidSpecialtyIds(PersonaDraft draft) {
        if (draft.specialtyIds() == null) return false;
        return draft.specialtyIds().isEmpty()
                || draft.specialtyIds().stream().anyMatch(id -> id == null || id <= 0);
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
