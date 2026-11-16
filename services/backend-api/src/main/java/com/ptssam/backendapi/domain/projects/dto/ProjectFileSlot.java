package com.ptssam.backendapi.domain.projects.dto;

public record ProjectFileSlot (
        long id,
        String originalName,
        String storageKey,
        boolean uploaded
){}
