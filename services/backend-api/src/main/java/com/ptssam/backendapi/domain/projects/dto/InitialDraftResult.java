package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.personas.dto.PersonaDraft;
import com.ptssam.backendapi.domain.personas.dto.TechnologySpecialtyDraft;

import java.util.List;
import java.util.UUID;

public record InitialDraftResult(
        UUID jobId,
        String projectId,
        String status,
        String errorCode,
        List<PersonaDraft> personas,
        List<TechnologySpecialtyDraft> technologySpecialties
) {
    public InitialDraftResult(UUID jobId, String projectId, String status,
                              String errorCode, List<PersonaDraft> personas) {
        this(jobId, projectId, status, errorCode, personas, null);
    }
}
