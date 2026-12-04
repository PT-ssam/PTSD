package com.ptssam.backendapi.domain.sessions.websocket;

import com.ptssam.backendapi.domain.sessions.dto.SessionDisconnectCheckpoint;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.node.ObjectNode;

import java.util.concurrent.TimeUnit;

final class SessionActiveClock {
    private static final String FIELD = "activeElapsedMs";
    private static final String DELIVERED = "lastDeliveredTurnId";
    private static final long MAX_MILLIS = TimeUnit.DAYS.toMillis(1);
    private long previousMillis;
    private Long startedNanos;
    private String lastDeliveredTurnId = "";

    synchronized void restore(JsonNode snapshot) {
        previousMillis = elapsedFrom(snapshot);
        lastDeliveredTurnId = snapshot.path(DELIVERED).asString(snapshot.path("currentTurnId").asString(""));
    }

    synchronized void start() {
        if (startedNanos == null) startedNanos = System.nanoTime();
    }

    private long elapsedMillis() {
        if (startedNanos == null) return 0;
        return Math.min(MAX_MILLIS, previousMillis + TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startedNanos));
    }

    synchronized ObjectNode checkpoint(ObjectNode snapshot) {
        long measured = elapsedMillis();
        long elapsed = Math.max(elapsedFrom(snapshot), measured);
        if (elapsed == 0 && startedNanos == null) return snapshot;
        if (startedNanos != null) previousMillis += elapsed - measured;
        var saved = snapshot.deepCopy().put(FIELD, elapsed);
        return startedNanos == null ? saved : saved.put(DELIVERED, lastDeliveredTurnId);
    }

    synchronized void deliver(String turnId) {
        if (!turnId.isBlank()) lastDeliveredTurnId = turnId;
    }

    synchronized SessionDisconnectCheckpoint disconnect() {
        return new SessionDisconnectCheckpoint(elapsedMillis(), startedNanos == null ? null : lastDeliveredTurnId);
    }

    private static long elapsedFrom(JsonNode snapshot) {
        var active = snapshot.path(FIELD);
        if (active.isIntegralNumber() && active.canConvertToLong() && active.longValue() >= 0) {
            return Math.min(MAX_MILLIS, active.longValue());
        }
        return Math.clamp(snapshot.path("elapsedSec").asLong(0), 0, MAX_MILLIS / 1000) * 1000;
    }
}
