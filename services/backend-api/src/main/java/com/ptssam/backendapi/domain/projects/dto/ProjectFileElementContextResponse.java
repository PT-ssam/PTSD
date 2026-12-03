package com.ptssam.backendapi.domain.projects.dto;

import tools.jackson.databind.JsonNode;

import java.util.List;

public record ProjectFileElementContextResponse(
        String fileId, List<Element> before, Element current, List<Element> after
) {
    public record Element(String elementId, String type, String text, JsonNode loc, Table table) {}

    public record Table(int rows, int cols, List<Cell> cells) {}

    public record Cell(int r, int c, int rs, int cs, String text) {}
}
