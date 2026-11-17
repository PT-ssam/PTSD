package com.ptssam.backendapi.global.config;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.r2dbc.core.DatabaseClient;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.transaction.ReactiveTransactionManager;

import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;

@DisplayName("개발 시드 활성화와 비밀번호 검증")
class DevelopmentSeedConfigTest {
    @ParameterizedTest
    @CsvSource({"local,true,true", "dev,true,true", "local,false,false", "dev,false,false",
            "test,true,false", "prod,true,false", "'local,test',true,false", "'dev,test',true,false",
            "'local,prod',true,false", "'dev,prod',true,false", "other,true,false"})
    @DisplayName("명시적으로 켠 local·dev에만 실행 빈을 등록하고 test·prod는 항상 제외한다")
    void activatesOnlyForAllowedProfiles(String profiles, boolean enabled, boolean expected) {
        new ApplicationContextRunner()
                .withInitializer(context -> context.getEnvironment().setActiveProfiles(profiles.split(",")))
                .withUserConfiguration(DevelopmentSeedConfig.class)
                .withBean(DatabaseClient.class, () -> mock(DatabaseClient.class))
                .withBean(ReactiveTransactionManager.class, () -> mock(ReactiveTransactionManager.class))
                .withBean(PasswordEncoder.class, () -> mock(PasswordEncoder.class))
                .withPropertyValues("app.dev-seed.enabled=" + enabled, "spring.sql.init.mode=never",
                        "app.dev-seed.password=Test1234!", "app.dev-seed.admin-password=Admin1234!")
                .run(context -> {
                    assertThat(context).hasNotFailed();
                    assertThat(context.getBeansOfType(ApplicationRunner.class)).hasSize(expected ? 1 : 0);
                });
    }

    static Stream<String> invalidPasswords() {
        return Stream.of(null, "", "        ", "short12", "a".repeat(73), "한".repeat(25));
    }

    @ParameterizedTest
    @MethodSource("invalidPasswords")
    @DisplayName("일반·관리자 비밀번호가 잘못되면 해싱과 DB 작업 전에 거부하고 비밀값을 노출하지 않는다")
    void validatesBothPasswordsBeforeHashing(String invalid) {
        var database = mock(DatabaseClient.class);
        var manager = mock(ReactiveTransactionManager.class);
        var encoder = mock(PasswordEncoder.class);
        for (boolean admin : new boolean[]{false, true}) {
            var seed = new DevelopmentSeedConfig(database, manager, encoder,
                    admin ? "Valid1234!" : invalid, admin ? invalid : "Valid1234!");
            assertThatThrownBy(() -> seed.seed().block())
                    .isInstanceOf(IllegalArgumentException.class)
                    .hasMessageStartingWith(admin ? "app.dev-seed.admin-password:" : "app.dev-seed.password:");
        }
        verifyNoInteractions(database, manager, encoder);
    }
}
