package com.ptssam.backendapi.global.config;

import com.ptssam.backendapi.domain.projects.service.FileEmbeddingIndexer;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.boot.test.context.runner.ApplicationContextRunner;

import static org.assertj.core.api.Assertions.assertThat;

@DisplayName("[설정] 파일 임베딩 청크 적재")
class FileEmbeddingIndexConfigurationTest {
    private final ApplicationContextRunner runner = new ApplicationContextRunner()
            .withUserConfiguration(FileEmbeddingIndexConfiguration.class, FileEmbeddingIndexer.class);

    @ParameterizedTest(name = "S3_ENABLED={0}")
    @ValueSource(strings = {"false", "on", "yes", "1"})
    @DisplayName("S3 없이 청크 적재를 켜면 필요한 설정을 알려주고 기동을 중단한다")
    void rejectsIndexingWithoutS3(String s3Value) {
        runner.withPropertyValues("app.file-embedding.index.enabled=true", "aws.s3.enabled=" + s3Value)
                .run(context -> assertThat(context).hasFailed()
                        .getFailure().hasRootCauseMessage(
                                "청크 적재(FILE_EMBEDDING_INDEX_ENABLED)를 켜려면 S3_ENABLED=true가 필요합니다."));
    }

    @ParameterizedTest(name = "FILE_EMBEDDING_INDEX_ENABLED={0}")
    @ValueSource(strings = {"on", "yes", "1"})
    @DisplayName("적재 플래그에 워커가 인식하지 않는 별칭을 쓰면 기동을 중단한다")
    void rejectsIndexingAliases(String value) {
        runner.withPropertyValues("app.file-embedding.index.enabled=" + value, "aws.s3.enabled=true")
                .run(context -> assertThat(context).hasFailed().getFailure()
                        .hasRootCauseMessage("FILE_EMBEDDING_INDEX_ENABLED는 true 또는 false여야 합니다."));
    }

    @Test
    @DisplayName("청크 적재를 켜면 최초 초안이 적재 완료를 기다리도록 설정한다")
    void enablesInitialDraftGate() {
        new ApplicationContextRunner()
                .withUserConfiguration(FileEmbeddingIndexConfiguration.class)
                .withPropertyValues("app.file-embedding.index.enabled=TRUE", "aws.s3.enabled=TRUE")
                .run(context -> assertThat(context.getBean(FileEmbeddingIndexConfiguration.class).enabled()).isTrue());
    }

    @Test
    @DisplayName("청크 적재가 꺼져 있으면 S3 없이도 워커와 초안 대기 조건을 끈 채 기동한다")
    void acceptsDisabledIndexing() {
        runner.withPropertyValues("app.file-embedding.index.enabled=false", "aws.s3.enabled=false")
                .run(context -> {
                    assertThat(context).hasNotFailed().doesNotHaveBean(FileEmbeddingIndexer.class);
                    assertThat(context.getBean(FileEmbeddingIndexConfiguration.class).enabled()).isFalse();
                });
    }
}
