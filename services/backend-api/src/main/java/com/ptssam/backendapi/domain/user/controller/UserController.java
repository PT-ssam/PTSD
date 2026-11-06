package com.ptssam.backendapi.domain.user.controller;


import com.ptssam.backendapi.domain.user.dto.SignUpRequest;
import com.ptssam.backendapi.domain.user.dto.SignUpResponse;
import com.ptssam.backendapi.domain.user.service.UserService;
import com.ptssam.backendapi.global.response.ApiResponse;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

@RestController
@RequestMapping("/user")
@RequiredArgsConstructor
public class UserController {

    private final UserService userService;

    @PostMapping("/signup")
    public Mono<ResponseEntity<ApiResponse<SignUpResponse>>> signUp(
            @Valid @RequestBody SignUpRequest request
            ){
        return userService.signUp(request)
                .map(response -> ApiResponse.respond(HttpStatus.CREATED, "회원가입이 완료됐습니다.", response));
    }
}
