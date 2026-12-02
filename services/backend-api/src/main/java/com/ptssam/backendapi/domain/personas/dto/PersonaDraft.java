package com.ptssam.backendapi.domain.personas.dto;

import com.ptssam.backendapi.global.jackson.LongIdDeserializer;
import tools.jackson.databind.annotation.JsonDeserialize;

import java.util.List;

public record PersonaDraft(
        String name,
        @JsonDeserialize(using = LongIdDeserializer.class) long positionId,
        @JsonDeserialize(using = LongIdDeserializer.class) long fieldId,
        @JsonDeserialize(using = LongIdDeserializer.class) Long specialtyId,
        @JsonDeserialize(contentUsing = LongIdDeserializer.class) List<Long> specialtyIds,
        List<String> technologySpecialtyRefs,
        @JsonDeserialize(using = LongIdDeserializer.class) long genderId,
        @JsonDeserialize(using = LongIdDeserializer.class) long affinityId
) {
    public PersonaDraft(String name, long positionId, long fieldId, Long specialtyId, long genderId, long affinityId) {
        this(name, positionId, fieldId, specialtyId, null, null, genderId, affinityId);
    }

    /** 선택된 세부분야 ID를 중복 제거·오름차순 정규화해 반환한다. */
    public List<Long> resolvedSpecialtyIds() {
        if (specialtyIds != null) {
            return specialtyIds.stream().filter(id -> id != null && id > 0).distinct().sorted().toList();
        }
        return specialtyId != null && specialtyId > 0 ? List.of(specialtyId) : List.of();
    }

    /** 선택 순서·중복과 무관한 동등 비교 및 revisionKey 계산용 정규화 사본을 반환한다. */
    public PersonaDraft canonical() {
        List<Long> ids = resolvedSpecialtyIds();
        Long primary = ids.isEmpty() ? null : ids.getFirst();
        return new PersonaDraft(name, positionId, fieldId, primary, ids, null, genderId, affinityId);
    }

    public PersonaDraft withResolvedSpecialties(List<Long> ids) {
        List<Long> sorted = ids == null ? List.of() : ids.stream().filter(id -> id != null && id > 0).distinct().sorted().toList();
        Long primary = sorted.isEmpty() ? null : sorted.getFirst();
        return new PersonaDraft(name, positionId, fieldId, primary, sorted, null, genderId, affinityId);
    }
}
