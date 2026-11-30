package com.ptssam.backendapi.domain.personas.dto;

import java.util.List;

public record PersonaGenerationResult(int attemptNo, String status, String basePromptVersion,
                                      List<Member> personas, String errorCode) {

    public record Member(long personaId, String prompt, List<GeneratedQuestion> questions) {}
}
