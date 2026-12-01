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
            String avatarId,
            FieldDataSelection fieldData
    ) {
        public Member(Long personaId, PersonaDraft draft, String avatarId) {
            this(personaId, draft, avatarId, null);
        }
    }

    // fieldData 생략은 기존 연결 유지, { "fieldDataId": null }은 연결 해제.
    public record FieldDataSelection(@JsonDeserialize(using = LongIdDeserializer.class) Long fieldDataId) {}
}
