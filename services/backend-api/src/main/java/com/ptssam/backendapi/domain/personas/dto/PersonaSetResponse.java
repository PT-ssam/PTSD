package com.ptssam.backendapi.domain.personas.dto;

import java.util.List;

public record PersonaSetResponse(String personaSetId, List<Member> personas) {

    public record Member(String personaId, String name, int displayOrder, Choice position, Choice field,
                         Specialty specialty, List<Specialty> specialties,
                         Choice gender, Choice affinity, String avatarId,
                         String fieldDataId, String fieldDataTitle) {
        public Member(String personaId, String name, int displayOrder, Choice position, Choice field,
                      Specialty specialty, Choice gender, Choice affinity, String avatarId) {
            this(personaId, name, displayOrder, position, field, specialty,
                    specialty == null ? List.of() : List.of(specialty), gender, affinity, avatarId, null, null);
        }

        public Member(String personaId, String name, int displayOrder, Choice position, Choice field,
                      Specialty specialty, Choice gender, Choice affinity) {
            this(personaId, name, displayOrder, position, field, specialty,
                    specialty == null ? List.of() : List.of(specialty), gender, affinity, null, null, null);
        }
    }

    public record Choice(String id, String code, String name) {}

    public record Specialty(String id, String name) {}
}
