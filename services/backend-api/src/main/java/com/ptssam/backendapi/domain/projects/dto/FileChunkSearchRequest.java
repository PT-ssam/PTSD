package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.global.jackson.LongIdDeserializer;
import tools.jackson.databind.annotation.JsonDeserialize;

import java.util.List;
import java.util.UUID;

public record FileChunkSearchRequest(
        UUID jobId,
        @JsonDeserialize(using = LongIdDeserializer.class) Long attemptNo,
        @JsonDeserialize(using = LongIdDeserializer.class) Long sessionId,
        String model,
        List<Float> queryEmbedding,
        Integer topK,
        @JsonDeserialize(contentUsing = LongIdDeserializer.class) List<Long> fileIds,
        @JsonDeserialize(using = LongIdDeserializer.class) Long afterChunkId
) {}
