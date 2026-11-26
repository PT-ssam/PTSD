package com.ptssam.backendapi.domain.personas.dto;

import java.util.List;

import java.util.UUID;

public record RegisterInitialPersonaSetRequest(List<PersonaDraft> personas, UUID jobId) {}
