package com.ptssam.backendapi.domain.calendar;

/**
 * 일정 한 건. FE 목업(calendarApi.js)의 발표일 항목과 같은 모양이다.
 * kind=pres: 프로젝트 발표 예정일(하루 종일). start·end는 한국 날짜(YYYY-MM-DD).
 */
public record CalendarItem(String id, String kind, String projectId, String title,
                           String start, String end, boolean allDay) {

    static CalendarItem presentation(long projectId, String title, String date) {
        return new CalendarItem("pres-" + projectId, "pres", Long.toString(projectId), title + " 발표",
                date, date, true);
    }
}
