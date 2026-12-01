package com.ptssam.backendapi.domain.personas.dto;

import java.util.List;
import com.ptssam.backendapi.global.jackson.LongIdDeserializer;
import tools.jackson.databind.annotation.JsonDeserialize;

public record PersonaGenerationResult(int attemptNo, String status, String basePromptVersion,
                                      List<Member> personas, String errorCode) {

    public record Member(long personaId, String prompt, List<GeneratedQuestion> questions,
                         @JsonDeserialize(using = LongIdDeserializer.class) Long fieldDataId) {
        public Member(long personaId, String prompt, List<GeneratedQuestion> questions) {
            this(personaId, prompt, questions, null);
        }
    }
}
