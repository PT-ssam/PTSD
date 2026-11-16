package com.ptssam.backendapi.config;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.CsvSource;
import org.springframework.boot.test.context.ConfigDataApplicationContextInitializer;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.core.env.MapPropertySource;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.core.env.SystemEnvironmentPropertySource;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

@DisplayName("환경별 설정")
class ProfileConfigurationTest {
    @TempDir
    Path configDirectory;

    @Test
    @DisplayName("프로필 미지정 시 local과 DB 초기화를 켜지 않는다")
    void missingProfileDoesNotActivateLocalOrInitializeSql() throws IOException {
        runner(Map.of()).run(context -> {
            assertThat(context).hasNotFailed();
            assertThat(context.getEnvironment().getActiveProfiles()).isEmpty();
            assertThat(context.getEnvironment().getProperty("spring.sql.init.mode")).isEqualTo("never");
            assertThat(context.getEnvironment().getProperty("spring.sql.init.data-locations")).isNull();
        });
    }

    @ParameterizedTest
    @CsvSource({"dev,always", "prod,never"})
    @DisplayName("ACTIVE로 dev·prod 설정을 읽고 로컬 더미 데이터를 제외한다")
    void activeBridgeLoadsSharedProfileWithoutLocalSeeds(String profile, String mode) throws IOException {
        runner(Map.of("ACTIVE", profile)).run(context -> {
            assertThat(context).hasNotFailed();
            var environment = context.getEnvironment();
            assertThat(environment.getActiveProfiles()).containsExactly(profile);
            assertThat(environment.getProperty("app.dev-seed.enabled", Boolean.class)).isEqualTo(profile.equals("dev"));
            assertThat(environment.getProperty("spring.sql.init.mode")).isEqualTo(mode);
            assertThat(environment.getProperty("spring.sql.init.data-locations")).isNull();
            if (profile.equals("dev")) {
                assertThat(environment.getProperty("spring.sql.init.schema-locations"))
                        .isEqualTo("classpath:schema.sql");
            }
        });
    }

    @Test
    @DisplayName("표준 프로필 환경변수가 ACTIVE보다 우선한다")
    void standardProfileEnvironmentVariableOverridesActiveBridge() throws IOException {
        runner(Map.of("ACTIVE", "dev", "SPRING_PROFILES_ACTIVE", "prod")).run(context -> {
            assertThat(context).hasNotFailed();
            assertThat(context.getEnvironment().getActiveProfiles()).containsExactly("prod");
            assertThat(context.getEnvironment().getProperty("spring.sql.init.mode")).isEqualTo("never");
        });
    }

    @ParameterizedTest
    @CsvSource({"local,never,true", "'local,test',always,false"})
    @DisplayName("개발 계정 자동 생성과 테스트 초기화 범위를 분리한다")
    void localSeedIsScopedAndTestProfileCanOverrideCommonInit(String profiles, String mode,
                                                            boolean seedExpected) throws IOException {
        runner(Map.of("SPRING_PROFILES_ACTIVE", profiles)).run(context -> {
            assertThat(context).hasNotFailed();
            var environment = context.getEnvironment();
            assertThat(environment.getActiveProfiles()).containsExactly(profiles.split(","));
            assertThat(environment.getProperty("spring.sql.init.mode")).isEqualTo(mode);
            assertThat(environment.getProperty("spring.sql.init.data-locations")).isNull();
            assertThat(environment.getProperty("app.dev-seed.enabled", Boolean.class)).isEqualTo(seedExpected);
        });
    }

    @ParameterizedTest
    @CsvSource({"dev", "prod", "local", "test"})
    @DisplayName("모든 프로필에 한국시간 로그와 INFO 기본값을 적용한다")
    void loggingDefaultsApplyAcrossProfiles(String profile) throws IOException {
        runner(Map.of("SPRING_PROFILES_ACTIVE", profile)).run(context -> {
            assertThat(context).hasNotFailed();
            var environment = context.getEnvironment();
            assertThat(environment.getProperty("logging.pattern.dateformat"))
                    .isEqualTo("yyyy-MM-dd'T'HH:mm:ss.SSSXXX,Asia/Seoul");
            assertThat(environment.getProperty("logging.level.root")).isEqualTo("INFO");
            assertThat(environment.getProperty("logging.level.org.springframework.security")).isEqualTo("INFO");
            assertThat(environment.getProperty("logging.file.name")).isNull();
            assertThat(environment.getProperty("logging.file.path")).isNull();
        });
    }

    private ApplicationContextRunner runner(Map<String, Object> variables) throws IOException {
        // 공유 설정만 복사하고 개발자 개인 local 파일은 읽지 않는다.
        for (String name : new String[]{"application.properties", "application-dev.properties",
                "application-prod.properties", "application-test.properties"}) {
            try (var input = getClass().getResourceAsStream("/" + name)) {
                if (input == null) {
                    throw new IOException("Missing configuration resource: " + name);
                }
                Files.copy(input, configDirectory.resolve(name));
            }
        }
        // 설정만 검증하며 DB·Redis·네트워크 클라이언트는 시작하지 않는다.
        return new ApplicationContextRunner().withInitializer(context -> {
            var sources = context.getEnvironment().getPropertySources();
            sources.remove(StandardEnvironment.SYSTEM_PROPERTIES_PROPERTY_SOURCE_NAME);
            sources.remove(StandardEnvironment.SYSTEM_ENVIRONMENT_PROPERTY_SOURCE_NAME);
            sources.addFirst(new SystemEnvironmentPropertySource("profileTestEnvironment", variables));
            sources.addFirst(new MapPropertySource("isolatedConfigLocation", Map.of(
                    "spring.config.location", configDirectory.toUri().toString())));
            new ConfigDataApplicationContextInitializer().initialize(context);
        });
    }
}
