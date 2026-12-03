package com.ptssam.backendapi.domain.personas.service;

import com.ptssam.backendapi.domain.projects.service.PreparationProgressReader;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;

import com.ptssam.backendapi.domain.personas.dto.PersonaOptionsResponse;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetStatusResponse;
import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse;
import com.ptssam.backendapi.domain.personas.dto.ProjectPersonaSpecialtyResponse;
import com.ptssam.backendapi.domain.personas.dto.ProjectPersonaSpecialtyResponse.Specialty;
import com.ptssam.backendapi.domain.personas.dto.ProjectPersonaSpecialtyRow;
import com.ptssam.backendapi.domain.personas.dto.SessionPersonaSetResponse;
import com.ptssam.backendapi.domain.personas.repository.PersonaQueryRepository;
import com.ptssam.backendapi.domain.personas.repository.PersonaQueryRepository.SessionMemberRow;
import com.ptssam.backendapi.domain.personas.repository.PersonaQueryRepository.SetRow;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.util.List;

@Service
@RequiredArgsConstructor
public class PersonaQueryService {
    private final PersonaQueryRepository repository;
    private final PreparationProgressReader progress;

    // 프로젝트별 세부분야는 제외하고 모든 프로젝트에서 공유하는 선택지만 반환한다.
    public Mono<PersonaOptionsResponse> listOptions() {
        return Mono.zip(repository.findFields().collectList(), repository.findPositions().collectList(),
                        repository.findGenders().collectList(), repository.findAffinities().collectList(),
                        repository.findAvatars().collectList())
                .map(options -> new PersonaOptionsResponse(options.getT1(), options.getT2(),
                        options.getT3(), options.getT4(), options.getT5()));
    }

    // 소유한 프로젝트의 활성 세부 분야를 분야 코드별로 묶어 반환한다.
    public Mono<List<ProjectPersonaSpecialtyResponse>> listSpecialties(long projectId, long userId) {
        return repository.findOwnedSpecialties(projectId, userId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "프로젝트를 찾을 수 없습니다.")))
                .filter(row -> row.specialtyId() != null)
                .bufferUntilChanged(ProjectPersonaSpecialtyRow::fieldCode)
                .map(rows -> new ProjectPersonaSpecialtyResponse(rows.getFirst().fieldCode(),
                        rows.stream().map(row -> new Specialty(row.specialtyId().toString(), row.name())).toList()))
                .collectList();
    }

    // 소유한 구성에 작업 기록이 없으면 준비 상태를 추정하지 않고 409로 응답한다.
    public Mono<PersonaSetStatusResponse> getSetStatus(long projectId, long userId, long personaSetId) {
        return repository.findOwnedSetStatus(projectId, userId, personaSetId)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.NOT_FOUND, "심사위원 구성을 찾을 수 없습니다.")))
                .flatMap(progress::readOne)
                .filter(status -> status.generationStatus() != null)
                .switchIfEmpty(Mono.error(new ResponseStatusException(HttpStatus.CONFLICT, "구성의 생성 작업 기록이 없습니다.")));
    }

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

    public Mono<PersonaSetResponse> getSet(long projectId, long userId, long setId) {
        return repository.findOwnedSetMembers(projectId, userId, setId).collectList().map(rows -> {
            if (rows.isEmpty()) {
                throw new ResponseStatusException(HttpStatus.NOT_FOUND, "심사위원 구성을 찾을 수 없습니다.");
            }
            if (rows.stream().anyMatch(row -> row.member() == null)) {
                throw new ResponseStatusException(HttpStatus.CONFLICT, "심사위원 구성 기록이 일치하지 않습니다.");
            }
            return new PersonaSetResponse(Long.toString(setId), rows.stream().map(SetRow::member).toList());
        });
    }

    // 현재 프로젝트의 최초 구성으로 대체하지 않고 해당 회차에 기록된 위원만 반환한다.
    public Mono<SessionPersonaSetResponse> getSessionSet(long projectId, long userId, Long sessionId) {
        return repository.findSessionMembers(projectId, userId, sessionId).collectList().map(rows -> {
            if (rows.isEmpty()) {
                throw new ResponseStatusException(HttpStatus.NOT_FOUND, "조회할 회차가 없습니다.");
            }
            if (rows.stream().anyMatch(row -> row.member() == null)) {
                throw new ResponseStatusException(HttpStatus.CONFLICT, "회차의 심사위원 구성 기록이 없습니다.");
            }
            var first = rows.getFirst();
            var participants = rows.stream().filter(SessionMemberRow::participated)
                    .map(row -> row.member().personaId()).toList();
            // 구성 밖 참여 기록과 최소 인원에 못 미치는 실전 기록은 조회를 거절한다.
            if (participants.isEmpty() || participants.size() != first.participantCount()
                    || (first.realMode() && participants.size() < SessionMode.MIN_REAL_PARTICIPANTS)) {
                throw new ResponseStatusException(HttpStatus.CONFLICT, "회차의 심사위원 참여 기록이 일치하지 않습니다.");
            }
            return new SessionPersonaSetResponse(Long.toString(first.sessionId()), first.setId().toString(),
                    rows.stream().map(SessionMemberRow::member).toList(),
                    participants);
        });
    }
}
