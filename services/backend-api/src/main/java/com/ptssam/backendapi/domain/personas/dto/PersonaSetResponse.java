package com.ptssam.backendapi.domain.personas.dto;

import java.util.List;

public record PersonaSetResponse(String personaSetId, List<Member> personas) {

    public record Member(String personaId, String name, int displayOrder, Choice position, Choice field,
                         Specialty specialty, Choice gender, Choice affinity) {}

    public record Choice(String id, String code, String name) {}

    public record Specialty(String id, String name) {}
}
