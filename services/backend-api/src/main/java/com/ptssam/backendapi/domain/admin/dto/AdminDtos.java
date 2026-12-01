package com.ptssam.backendapi.domain.admin.dto;

import com.ptssam.backendapi.domain.user.entity.UserRole;
import jakarta.validation.constraints.Email;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Size;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Map;

public final class AdminDtos {

    private AdminDtos() {}

    public record AdminUserItem(
            String id,
            String email,
            String name,
            UserRole role,
            String department,
            String position,
            OffsetDateTime createdAt
    ) {}

    public record CreateAdminUserRequest(
            @NotBlank(message = "이메일은 필수입니다.")
            @Email(message = "올바른 이메일 형식이 아닙니다.")
            @Size(max = 100, message = "이메일은 100자 이하여야 합니다.")
            String email,

            @NotBlank(message = "이름은 필수입니다.")
            @Size(max = 100)
            String name,

            @NotBlank(message = "초기 비밀번호는 필수입니다.")
            @Size(min = 8, max = 100, message = "비밀번호는 8자 이상이어야 합니다.")
            String password,

            UserRole role
    ) {}

    public record UpdateAdminRoleRequest(
            @NotNull(message = "권한은 필수입니다.")
            UserRole role
    ) {}

    public record ResetPasswordRequest(
            @NotBlank(message = "새 비밀번호는 필수입니다.")
            @Size(min = 8, max = 100, message = "비밀번호는 8자 이상이어야 합니다.")
            String password
    ) {}

    public record AdminFailedJobItem(
            String jobType,
            String jobId,
            String projectId,
            String projectTitle,
            String errorCode,
            OffsetDateTime occurredAt
    ) {}

    public record AdminOverviewResponse(
            long totalUsers,
            long adminUsers,
            long totalProjects,
            Map<String, Long> projectsByStatus,
            long totalSessions,
            Map<String, Long> sessionsByStatus,
            Map<String, Long> parsingJobsByStatus,
            Map<String, Long> embeddingJobsByStatus,
            Map<String, Long> evaluationJobsByStatus,
            List<AdminFailedJobItem> recentFailedJobs
    ) {}

    public record AdminProjectItem(
            String id,
            String title,
            String status,
            String ownerName,
            String ownerEmail,
            long fileCount,
            long sessionCount,
            OffsetDateTime createdAt,
            OffsetDateTime updatedAt
    ) {}
}
