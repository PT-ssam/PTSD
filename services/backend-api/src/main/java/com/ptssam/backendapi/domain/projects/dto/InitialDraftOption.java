package com.ptssam.backendapi.domain.projects.dto;

import com.fasterxml.jackson.annotation.JsonInclude;

@JsonInclude(JsonInclude.Include.NON_NULL)
public record InitialDraftOption(String id, String name, String fieldId) {}
