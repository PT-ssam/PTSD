package com.ptssam.backendapi.domain.personas.dto;

import java.util.List;

public record ProjectPersonaSpecialtyResponse(String fieldCode, List<Specialty> specialties) {
    public record Specialty(String specialtyId, String name) {}
}
