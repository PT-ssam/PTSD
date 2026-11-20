package com.ptssam.backendapi.domain.personas.dto;

public record PersonaDraft(String name, long positionId, long fieldId, Long specialtyId,
                                 long genderId, long affinityId) {}
