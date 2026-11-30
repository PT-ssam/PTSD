package com.ptssam.backendapi.domain.user.dto;

import com.ptssam.backendapi.domain.user.entity.UserRole;

public record UserProfileResponse(
        long userId,
        String email,
        String name,
        UserRole role,
        String company,
        String department,
        String position
) {}
