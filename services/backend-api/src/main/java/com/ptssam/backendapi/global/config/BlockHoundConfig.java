package com.ptssam.backendapi.global.config;

import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Profile;
import reactor.blockhound.BlockHound;

@Configuration
@Profile("local")
public class BlockHoundConfig {

    public BlockHoundConfig(){
        BlockHound.install();
        /**
        BlockHound.install(builder ->
                builder.allowBlockingCallsInside(
                        "com.ongres.scram.common.ScramFunctions",
                        "nonce"
                )
        );
         */
    }
}
