package com.ptssam.backendapi;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.TestPropertySource;

import java.time.Duration;

import static org.junit.jupiter.api.Assertions.assertEquals;

@SpringBootTest
@ActiveProfiles({"local", "test"})
@TestPropertySource("classpath:application-test.properties")
@DisplayName("[공통] 애플리케이션 · 시작·테스트 DB 연결")
class BackendApiApplicationTests {

    @Autowired
    private DatabaseClient databaseClient;

    @DisplayName("애플리케이션 시작 → Spring 컨텍스트 로드 성공")
    @Test
    void contextLoads() {
    }

    @DisplayName("DB 연결 → 테스트 전용 데이터베이스 사용")
    @Test
    void connectsToTestDatabase() {
        String database = databaseClient.sql("SELECT current_database()")
                .mapValue(String.class)
                .one()
                .block(Duration.ofSeconds(10));

        assertEquals("ptssam_test", database);
    }

}
