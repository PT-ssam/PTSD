package com.ptssam.backendapi.domain.calendar;

import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;
import reactor.core.publisher.Mono;

import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.time.YearMonth;
import java.time.ZoneId;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.regex.Pattern;

@Service
@RequiredArgsConstructor
public class CalendarService {
    // FE는 보는 달 앞뒤 2달(5개월)을 한 번에 받는다. 넉넉히 2년까지 허용한다.
    static final int MAX_MONTHS = 24;
    private static final ZoneId KST = ZoneId.of("Asia/Seoul");
    private static final Pattern MONTH = Pattern.compile("\\d{4}-\\d{2}");

    private final DatabaseClient database;

    public Mono<Map<String, List<CalendarItem>>> months(long userId, String from, String to) {
        YearMonth first = parse(from);
        YearMonth last = parse(to);
        if (last.isBefore(first)) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST, "조회 기간을 확인해 주세요."));
        }
        if (ChronoUnit.MONTHS.between(first, last) + 1 > MAX_MONTHS) {
            return Mono.error(new ResponseStatusException(HttpStatus.BAD_REQUEST,
                    "일정은 한 번에 " + MAX_MONTHS + "개월까지 조회할 수 있습니다."));
        }

        // 발표일은 한국 날짜 기준으로 달에 넣는다(FE도 한국 날짜로 표시).
        OffsetDateTime start = first.atDay(1).atStartOfDay(KST).toOffsetDateTime();
        OffsetDateTime end = last.plusMonths(1).atDay(1).atStartOfDay(KST).toOffsetDateTime();
        Map<String, List<CalendarItem>> months = new LinkedHashMap<>();
        for (YearMonth month = first; !month.isAfter(last); month = month.plusMonths(1)) {
            months.put(month.toString(), new ArrayList<>());
        }

        return database.sql("""
                        SELECT p.id, p.title, p.presentation_at
                        FROM projects p
                        JOIN users u ON u.id = p.user_id AND u.deleted_at IS NULL
                        WHERE p.user_id = :userId AND p.deleted_at IS NULL
                          AND p.presentation_at >= :start AND p.presentation_at < :end
                        ORDER BY p.presentation_at, p.id
                        """)
                .bind("userId", userId).bind("start", start).bind("end", end)
                .map((row, metadata) -> {
                    LocalDate date = row.get("presentation_at", OffsetDateTime.class)
                            .atZoneSameInstant(KST).toLocalDate();
                    return Map.entry(YearMonth.from(date).toString(), CalendarItem.presentation(
                            row.get("id", Long.class), row.get("title", String.class), date.toString()));
                })
                .all()
                .doOnNext(entry -> months.get(entry.getKey()).add(entry.getValue()))
                .then(Mono.fromSupplier(() -> months));
    }

    private static YearMonth parse(String value) {
        if (value == null || !MONTH.matcher(value).matches()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "조회 기간은 YYYY-MM 형식이어야 합니다.");
        }
        try {
            return YearMonth.parse(value);
        } catch (DateTimeParseException error) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "조회 기간은 YYYY-MM 형식이어야 합니다.");
        }
    }
}
