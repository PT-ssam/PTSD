package com.ptssam.backendapi.domain.user.dto;

import jakarta.validation.constraints.Email;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

public record SignUpRequest (


    @NotBlank(message = "이메일은 필수입니다.")
    @Email(message = "올바른 이메일 형식이 아닙니다.")
    @Size(max = 100, message = "이메일은 100자를 넘을 수 없습니다.")
    String email,

    @NotBlank(message = "비밀번호는 필수입니다.")
    @Size(min = 8, max = 72, message = "비밀번호는 8자 이상이어야 합니다.")
    String password,

    @NotBlank(message = "이름은 필수입니다.")
    @Size(max = 20, message = "이름은 20자를 넘을 수 없습니다.")
    String name,

    // 소속 입력을 활성화할 때 각 ID에 @Positive를 다시 적용한다.
    Long companyId,
    Long departmentId,
    Long jobPositionId
){}
