package com.ptssam.backendapi.global.config;

import jakarta.validation.constraints.NotBlank;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.validation.annotation.Validated;
import software.amazon.awssdk.auth.credentials.ProfileCredentialsProvider;
import software.amazon.awssdk.regions.Region;
import software.amazon.awssdk.services.s3.S3AsyncClient;
import software.amazon.awssdk.services.s3.S3AsyncClientBuilder;

@Configuration
@EnableConfigurationProperties(S3ClientConfiguration.S3Properties.class)
@ConditionalOnProperty(prefix = "aws.s3", name = "enabled", havingValue = "true")
public class S3ClientConfiguration {

    @Bean(destroyMethod = "close")
    S3AsyncClient s3AsyncClient(S3Properties properties){
        var builder = S3AsyncClient.builder()
                .region(Region.of(properties.region()))
                .multipartEnabled(true);

        // 로컬은 지정한 AWS 프로파일을 쓰고, 배포는 SDK 기본 자격증명 체인을 쓴다.
        if (properties.profile() != null && !properties.profile().isBlank()) {
            builder.credentialsProvider(
                    ProfileCredentialsProvider.create(properties.profile()));
        }

        return builder.build();
    }

    @Validated
    @ConfigurationProperties(prefix = "aws.s3")
    public record S3Properties(
            @NotBlank String region,
            @NotBlank String bucket,
            String profile
    ){}
}
