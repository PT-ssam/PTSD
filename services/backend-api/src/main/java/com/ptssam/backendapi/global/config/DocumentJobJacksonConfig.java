package com.ptssam.backendapi.global.config;

import com.ptssam.backendapi.domain.personas.dto.RegisterInitialPersonaSetRequest;
import com.ptssam.backendapi.domain.projects.dto.DocumentJobResult;
import com.ptssam.backendapi.domain.personas.dto.PersonaGenerationResult;
import org.springframework.beans.factory.SmartInitializingSingleton;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import tools.jackson.databind.ObjectMapper;

@Configuration(proxyBeanMethods = false)
class DocumentJobJacksonConfig {

    // 서버가 요청을 받기 전에 워커 콜백 역직렬화기를 준비한다.
    @Bean
    SmartInitializingSingleton prepareDocumentJobResultReader(ObjectMapper mapper) {
        return () -> {
            mapper.readerFor(DocumentJobResult.class);
            mapper.readerFor(PersonaGenerationResult.class);
            mapper.readerFor(RegisterInitialPersonaSetRequest.class);
        };
    }
}
