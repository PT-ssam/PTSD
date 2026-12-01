package com.ptssam.backendapi.domain.admin.controller;

import com.ptssam.backendapi.domain.admin.dto.AdminDtos.AdminOverviewResponse;
import com.ptssam.backendapi.domain.admin.dto.AdminDtos.AdminProjectItem;
import com.ptssam.backendapi.domain.admin.dto.AdminDtos.AdminUserItem;
import com.ptssam.backendapi.domain.admin.dto.AdminDtos.CreateAdminUserRequest;
import com.ptssam.backendapi.domain.admin.dto.AdminDtos.ResetPasswordRequest;
import com.ptssam.backendapi.domain.admin.dto.AdminDtos.UpdateAdminRoleRequest;
import com.ptssam.backendapi.domain.admin.service.AdminService;
import com.ptssam.backendapi.global.response.ApiResponse;
import com.ptssam.backendapi.global.security.JwtService;
import jakarta.validation.Valid;
import jakarta.validation.constraints.Positive;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.annotation.CurrentSecurityContext;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import reactor.core.publisher.Mono;

import java.util.List;

@RestController
@RequestMapping("/admin")
@RequiredArgsConstructor
public class AdminController {

    private final AdminService adminService;

    @GetMapping("/users")
    public Mono<ResponseEntity<ApiResponse<List<AdminUserItem>>>> listUsers() {
        return adminService.listUsers()
                .map(users -> ApiResponse.respond(HttpStatus.OK, "사용자 목록을 조회했습니다.", users));
    }

    @PostMapping("/users")
    public Mono<ResponseEntity<ApiResponse<AdminUserItem>>> createUser(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @Valid @RequestBody CreateAdminUserRequest request
    ) {
        return adminService.createUser(claims.userId(), claims.authVersion(), request)
                .map(user -> ApiResponse.respond(HttpStatus.CREATED, "계정을 생성했습니다.", user));
    }

    @PatchMapping("/users/{userId}/role")
    public Mono<ResponseEntity<ApiResponse<AdminUserItem>>> updateRole(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable("userId") @Positive long targetUserId,
            @Valid @RequestBody UpdateAdminRoleRequest request
    ) {
        return adminService.updateRole(claims.userId(), claims.authVersion(), targetUserId, request.role())
                .map(user -> ApiResponse.respond(HttpStatus.OK, "권한을 변경했습니다.", user));
    }

    @PostMapping("/users/{userId}/reset-password")
    public Mono<ResponseEntity<ApiResponse<Void>>> resetPassword(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable("userId") @Positive long targetUserId,
            @Valid @RequestBody ResetPasswordRequest request
    ) {
        return adminService.resetPassword(claims.userId(), claims.authVersion(), targetUserId, request.password())
                .thenReturn(ApiResponse.respond(HttpStatus.OK, "비밀번호를 초기화했습니다.", null));
    }

    @DeleteMapping("/users/{userId}")
    public Mono<ResponseEntity<ApiResponse<Void>>> deleteUser(
            @CurrentSecurityContext(expression = "authentication.details") JwtService.AccessClaims claims,
            @PathVariable("userId") @Positive long targetUserId
    ) {
        return adminService.deleteUser(claims.userId(), claims.authVersion(), targetUserId)
                .thenReturn(ApiResponse.respond(HttpStatus.OK, "계정을 삭제했습니다.", null));
    }

    @GetMapping("/overview")
    public Mono<ResponseEntity<ApiResponse<AdminOverviewResponse>>> overview() {
        return adminService.getOverview()
                .map(data -> ApiResponse.respond(HttpStatus.OK, "운영자 대시보드 현황을 조회했습니다.", data));
    }

    @GetMapping("/projects")
    public Mono<ResponseEntity<ApiResponse<List<AdminProjectItem>>>> listProjects(
            @RequestParam(name = "limit", defaultValue = "50") int limit
    ) {
        return adminService.listProjects(limit)
                .map(projects -> ApiResponse.respond(HttpStatus.OK, "전체 프로젝트 목록을 조회했습니다.", projects));
    }
}
