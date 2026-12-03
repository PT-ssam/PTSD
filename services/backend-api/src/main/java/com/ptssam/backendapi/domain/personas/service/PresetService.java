package com.ptssam.backendapi.domain.personas.service;

import com.ptssam.backendapi.domain.personas.dto.Preset;
import com.ptssam.backendapi.domain.personas.repository.PresetRepository;
import com.ptssam.backendapi.domain.personas.repository.PresetRepository.Change;

import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Flux;
import reactor.core.publisher.Mono;
import tools.jackson.databind.ObjectMapper;

import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;

@Service
@RequiredArgsConstructor
public class PresetService {
    private final PresetRepository repository;
    private final ObjectMapper json;

    // 보관함과 공유 목록은 서로 다른 가시성 조건을 사용한다.
    public Flux<Preset.Summary> list(long user, String scope) {
        return switch (scope) {
            case "mine" -> repository.list(user, false);
            case "shared" -> repository.list(user, true);
            default -> throw invalid("scope는 mine 또는 shared여야 합니다.");
        };
    }

    public Mono<Preset.Detail> detail(long user, long id) {
        return repository.detail(user, id).switchIfEmpty(Mono.error(PresetService::missing));
    }

    @Transactional
    public Mono<Preset.Summary> create(long user, Preset.Create request) {
        String name = required(request.name(), 30);
        if (request.members() == null || request.members().size() < 5 || request.members().size() > 10) {
            throw invalid("심사위원은 5명 이상 10명 이하로 지정하세요.");
        }
        var members = request.members().stream().map(PresetService::normalize).toList();
        // 같은 명단 안에서는 얼굴만 다른 위원도 중복으로 본다.
        if (members.stream().map(Preset.JudgeKey::new).distinct().count() != members.size()) {
            throw invalid("같은 심사위원을 중복으로 지정할 수 없습니다.");
        }
        // 구성 전체의 중복 판정에는 아바타도 포함하고 표시 순서만 무시한다.
        var canonical = members.stream().map(m -> new Preset.Member(m.fieldCode(), m.positionCode(),
                        m.genderCode(), m.affinityCode(), m.avatarId(), m.specialtyNames().stream().sorted().toList()))
                .map(json::writeValueAsString).sorted().toList();
        byte[] hash = sha256(json.writeValueAsBytes(canonical));
        // 저장이 끝날 때까지 계정과 선택지를 잠가 비활성화와의 경합을 막는다.
        return repository.lockOwner(user).switchIfEmpty(Mono.error(PresetService::missing))
                .flatMap(owner -> Flux.fromIterable(members)
                        .concatMap(member -> repository.lockOptions(member).switchIfEmpty(
                                Mono.error(() -> invalid("사용할 수 없는 위원 선택지입니다."))))
                        .then(repository.insert(user, name, members, hash, owner))
                        .switchIfEmpty(Mono.error(() -> new ResponseStatusException(HttpStatus.CONFLICT,
                                "이미 저장한 구성입니다."))));
    }

    private static Preset.Member normalize(Preset.Member member) {
        if (member == null || member.specialtyNames() == null || member.specialtyNames().isEmpty()) {
            throw invalid("위원과 세부 분야가 필요합니다.");
        }
        var names = member.specialtyNames().stream().map(name -> required(name, 255)).distinct().toList();
        return new Preset.Member(required(member.fieldCode(), 100), required(member.positionCode(), 100),
                required(member.genderCode(), 100), required(member.affinityCode(), 100),
                required(member.avatarId(), Integer.MAX_VALUE), names);
    }

    private static String required(String value, int max) {
        if (value == null || value.isBlank() || value.indexOf(0) >= 0) throw invalid("필수 문자열을 확인하세요.");
        String clean = value.strip();
        if (clean.codePointCount(0, clean.length()) > max) throw invalid("문자열이 너무 깁니다.");
        return clean;
    }

    public Mono<Void> share(long user, long id) {
        return change(user, id, Change.SHARE);
    }

    public Mono<Void> unshare(long user, long id) {
        return change(user, id, Change.UNSHARE);
    }

    public Mono<Void> hide(long user, long id) {
        return change(user, id, Change.HIDE);
    }

    private Mono<Void> change(long user, long id, Change change) {
        return repository.change(user, id, change).filter(count -> count == 1)
                .switchIfEmpty(Mono.error(PresetService::missing)).then();
    }

    private static byte[] sha256(byte[] input) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(input);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    private static ResponseStatusException missing() {
        return new ResponseStatusException(HttpStatus.NOT_FOUND, "구성을 찾을 수 없습니다.");
    }

    private static ResponseStatusException invalid(String message) {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, message);
    }
}
