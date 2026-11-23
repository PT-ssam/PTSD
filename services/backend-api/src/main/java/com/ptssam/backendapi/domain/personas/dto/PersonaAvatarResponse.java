package com.ptssam.backendapi.domain.personas.dto;

public record PersonaAvatarResponse(String avatarId, String genderCode,
                                   String ageGroup, String voicePackId, String imageUrl) {}
