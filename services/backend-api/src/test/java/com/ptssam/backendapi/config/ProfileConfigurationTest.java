package com.ptssam.backendapi.config;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Named;
import org.junit.jupiter.api.Nested;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;
import org.springframework.boot.test.context.ConfigDataApplicationContextInitializer;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;
import org.springframework.core.env.MapPropertySource;
import org.springframework.core.env.StandardEnvironment;
import org.springframework.core.env.SystemEnvironmentPropertySource;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Map;
import java.util.stream.Stream;

import static org.assertj.core.api.Assertions.assertThat;

@DisplayName("[설정] 프로필 · 활성화·초기화·로그")
class ProfileConfigurationTest {
    @TempDir
    Path configDirectory;

    @Nested
    @DisplayName("프로필 선택 · 기본값·환경변수 우선순위")
    class ProfileSelection {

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

        @ParameterizedTest(name = "{index}. {0}")
        @MethodSource("com.ptssam.backendapi.config.ProfileConfigurationTest#deploymentProfileCases")
        @DisplayName("ACTIVE로 dev·prod 설정을 읽고 로컬 더미 데이터를 제외한다")
        void activeBridgeLoadsSharedProfileWithoutLocalSeeds(String profile, String mode) throws IOException {
            runner(Map.of("ACTIVE", profile)).run(context -> {
                assertThat(context).hasNotFailed();
                var environment = context.getEnvironment();
                assertThat(environment.getActiveProfiles()).containsExactly(profile);
                assertThat(environment.getProperty("app.dev-seed.enabled", Boolean.class)).isEqualTo(profile.equals("dev"));
                assertThat(environment.getProperty("spring.sql.init.mode")).isEqualTo(mode);
                assertThat(environment.getProperty("spring.sql.init.data-locations")).isNull();
                assertThat(environment.getProperty("spring.flyway.enabled", Boolean.class))
                        .isEqualTo(profile.equals("dev"));
                if (profile.equals("dev")) {
                    assertThat(environment.getProperty("spring.flyway.baseline-on-migrate")).isEqualTo("false");
                    assertThat(environment.getProperty("spring.flyway.baseline-version")).isEqualTo("36");
                    assertThat(environment.getProperty("spring.flyway.locations")).isEqualTo("classpath:db/migration");
                    assertThat(environment.getProperty("aws.s3.versioned-storage-enabled")).isEqualTo("false");
                    assertThat(environment.getProperty("aws.s3.storage-prefix")).isEqualTo("dev/2026.11.25");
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
    }

    @Nested
    @DisplayName("DB 초기화·개발 계정 생성 범위")
    class Initialization {

        @ParameterizedTest(name = "{index}. {0}")
        @MethodSource("com.ptssam.backendapi.config.ProfileConfigurationTest#initializationCases")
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
                assertThat(environment.getProperty("spring.flyway.enabled", Boolean.class)).isFalse();
            });
        }
    }

    @Nested
    @DisplayName("로그 시간대·기본 레벨")
    class Logging {

        @ParameterizedTest(name = "{index}. {0}")
        @MethodSource("com.ptssam.backendapi.config.ProfileConfigurationTest#loggingProfileCases")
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

    static Stream<Arguments> deploymentProfileCases() {
        return Stream.of(
                Arguments.of(Named.of("개발 환경 · Flyway 적용", "dev"), "never"),
                Arguments.of(Named.of("운영 환경 · DB 초기화 안 함", "prod"), "never"));
    }

    static Stream<Arguments> initializationCases() {
        return Stream.of(
                Arguments.of(Named.of("로컬 · 개발 계정 생성", "local"), "never", true),
                Arguments.of(Named.of("로컬·테스트 · 테스트 DB 초기화", "local,test"), "always", false));
    }

    static Stream<Arguments> loggingProfileCases() {
        return Stream.of(
                Arguments.of(Named.of("개발 환경", "dev")),
                Arguments.of(Named.of("운영 환경", "prod")),
                Arguments.of(Named.of("로컬 환경", "local")),
                Arguments.of(Named.of("테스트 환경", "test")));
    }
}
