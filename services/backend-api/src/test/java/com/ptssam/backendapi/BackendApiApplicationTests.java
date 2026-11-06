package com.ptssam.backendapi;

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
class BackendApiApplicationTests {

    @Autowired
    private DatabaseClient databaseClient;

    @Test
    void contextLoads() {
    }

    @Test
    void connectsToTestDatabase() {
        String database = databaseClient.sql("SELECT current_database()")
                .mapValue(String.class)
                .one()
                .block(Duration.ofSeconds(10));

        assertEquals("ptssam_test", database);
    }

}
