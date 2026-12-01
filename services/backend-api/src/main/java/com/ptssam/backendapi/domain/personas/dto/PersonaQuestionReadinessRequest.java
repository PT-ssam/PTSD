package com.ptssam.backendapi.domain.personas.dto;

import com.ptssam.backendapi.global.jackson.LongIdDeserializer;
import tools.jackson.databind.annotation.JsonDeserialize;

public record PersonaQuestionReadinessRequest(
        PersonaDraft draft,
        @JsonDeserialize(using = LongIdDeserializer.class) Long fieldDataId
) {}
