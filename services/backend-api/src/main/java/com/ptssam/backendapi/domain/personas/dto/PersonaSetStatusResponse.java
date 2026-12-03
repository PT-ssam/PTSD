package com.ptssam.backendapi.domain.personas.dto;

public record PersonaSetStatusResponse(String personaSetId, String generationStatus, String errorCode, Integer progressPercent, String trackingKey) {}
