package com.ptssam.backendapi.domain.personas.dto;

import com.fasterxml.jackson.annotation.JsonInclude;

public record PersonaSetMemberPlan(Long reusedPersonaId, PersonaDraft newDraft, String avatarId,
                                   @JsonInclude(JsonInclude.Include.NON_NULL) Long fieldDataId,
                                   @JsonInclude(JsonInclude.Include.NON_NULL) Long fieldDataQuestionVersion) {
    public PersonaSetMemberPlan(Long reusedPersonaId, PersonaDraft newDraft, String avatarId, Long fieldDataId) {
        this(reusedPersonaId, newDraft, avatarId, fieldDataId, null);
    }
}
