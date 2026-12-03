package com.ptssam.backendapi.domain.projects.dto;

import com.ptssam.backendapi.domain.personas.dto.PersonaSetResponse.Member;
import com.ptssam.backendapi.domain.sessions.entity.SessionMode;
import tools.jackson.databind.JsonNode;

import java.util.List;
import java.util.Map;

public record ProjectDashboardOverviewResponse(String projectId, List<SessionOverview> sessions,
                                               Map<String, String> personaFields,
                                               Map<String, String> questionTopics) {
    public record SessionOverview(String sessionId, SessionMode mode, long roundNumber,
                                  String startedAt, String endedAt, String completedAt,
                                  String reportVersion, JsonNode report,
                                  List<Member> personas, List<String> participantPersonaIds) {}
}
