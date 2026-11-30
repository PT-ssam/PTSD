package com.ptssam.backendapi.domain.personas.dto;

import com.ptssam.backendapi.global.jackson.LongIdDeserializer;
import tools.jackson.databind.annotation.JsonDeserialize;

public record PersonaDraft(
        String name,
        @JsonDeserialize(using = LongIdDeserializer.class) long positionId,
        @JsonDeserialize(using = LongIdDeserializer.class) long fieldId,
        @JsonDeserialize(using = LongIdDeserializer.class) Long specialtyId,
        @JsonDeserialize(using = LongIdDeserializer.class) long genderId,
        @JsonDeserialize(using = LongIdDeserializer.class) long affinityId
) {}
