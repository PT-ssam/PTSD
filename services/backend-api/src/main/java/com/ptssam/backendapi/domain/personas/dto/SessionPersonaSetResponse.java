package com.ptssam.backendapi.domain.personas.dto;

import java.util.List;

public record SessionPersonaSetResponse(String sessionId, String personaSetId,
                                       List<PersonaSetResponse.Member> personas, List<String> participantPersonaIds) {}
