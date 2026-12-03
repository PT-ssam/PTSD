package com.ptssam.backendapi.domain.personas.dto;

import com.fasterxml.jackson.annotation.JsonUnwrapped;
import java.time.OffsetDateTime;
import java.util.List;

public final class Preset {
    private Preset() {}

    // 저장과 공개에 허용하는 위원 속성만 선언한다.
    public record Member(String fieldCode, String positionCode, String genderCode, String affinityCode,
                         String avatarId, List<String> specialtyNames) {}
    public record JudgeKey(String field, String position, String gender, String affinity, List<String> specialties) {
        public JudgeKey(Member member) {
            this(member.fieldCode(), member.positionCode(), member.genderCode(), member.affinityCode(),
                    member.specialtyNames().stream().sorted().toList());
        }
    }

    public record Create(String name, List<Member> members) {}
    public record Summary(String id, String name, String ownerName, boolean mine, boolean shared,
                          OffsetDateTime createdAt, int memberCount) {}
    public record Detail(@JsonUnwrapped Summary summary, List<Member> members) {}
}
