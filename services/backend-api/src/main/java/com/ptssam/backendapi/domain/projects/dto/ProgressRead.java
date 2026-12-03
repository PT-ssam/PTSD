package com.ptssam.backendapi.domain.projects.dto;

import java.util.function.Function;

/** A scoped optional cache key and a response constructed from the same SQL snapshot. */
public record ProgressRead<T>(String key, Function<Integer, T> resolve) {}
