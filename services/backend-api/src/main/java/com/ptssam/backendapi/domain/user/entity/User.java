package com.ptssam.backendapi.domain.user.entity;

import lombok.*;
import org.springframework.data.annotation.Id;
import org.springframework.data.annotation.ReadOnlyProperty;
import org.springframework.data.relational.core.mapping.Column;
import org.springframework.data.relational.core.mapping.Table;

import java.time.OffsetDateTime;

@Table("users")
@Getter
@Builder
@NoArgsConstructor(access = AccessLevel.PROTECTED)
@AllArgsConstructor
public class User {

    @Id
    private Long id;

    private String email;

    // 비밀번호 원문 X 해시값으로 저장함
    private String password;

    @ReadOnlyProperty
    @Column("auth_version")
    private int authVersion;

    private String name;

    @Column("job_position_id")
    private Long jobPositionId;

    @ReadOnlyProperty
    @Column("created_at")
    private OffsetDateTime createdAt;

    @ReadOnlyProperty
    @Column("updated_at")
    private OffsetDateTime updatedAt;

    @Column("deleted_at")
    private OffsetDateTime deletedAt;
}
