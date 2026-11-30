package com.ptssam.backendapi.global.config;

import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import reactor.blockhound.BlockHound;

@Configuration
@Profile("local")
public class BlockHoundConfig {

    public BlockHoundConfig(){
        installBlockHound();
    }

    public static void installBlockHound() {
        // SCRAM 3.2의 DB 인증용 nonce 생성에서 발생하는 난수 파일 읽기만 허용한다.
        // 이 메서드 전체가 예외이며 호출자를 구분하지 않는다. 의존성 변경 시 범위를 재검토한다.
        // 애플리케이션 JWT·UUID 생성은 예외로 숨기지 않고 boundedElastic으로 분리한다.
        BlockHound.install(builder ->
                builder.allowBlockingCallsInside(
                        "com.ongres.scram.common.ScramFunctions",
                        "nonce"
                )
        );
    }
}
