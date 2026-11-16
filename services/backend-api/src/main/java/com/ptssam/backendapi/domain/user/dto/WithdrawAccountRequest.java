package com.ptssam.backendapi.domain.user.dto;

import jakarta.validation.constraints.NotBlank;

public record WithdrawAccountRequest(
        @NotBlank(message = "현재 비밀번호는 필수입니다.") String currentPassword
) {}
