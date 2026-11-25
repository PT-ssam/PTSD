package com.ptssam.backendapi.domain.personas.dto;

import com.ptssam.backendapi.global.jackson.LongIdDeserializer;
import tools.jackson.databind.annotation.JsonDeserialize;

import java.util.List;

public record SavePersonaSetRequest(
        @JsonDeserialize(using = LongIdDeserializer.class) Long sourcePersonaSetId,
        List<Member> members
) {
    public record Member(
            @JsonDeserialize(using = LongIdDeserializer.class) Long personaId,
            PersonaDraft draft,
            String avatarId
    ) {}
}
