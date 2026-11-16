package com.ptssam.backendapi.support;

import com.ptssam.backendapi.global.config.BlockHoundConfig;
import org.junit.platform.launcher.LauncherSession;
import org.junit.platform.launcher.LauncherSessionListener;

/** 테스트 검색·실행 전에 설치해 이미 실행 중인 Reactor 스케줄러의 계측을 피한다. */
public class BlockHoundTestSessionListener implements LauncherSessionListener {
    @Override
    public void launcherSessionOpened(LauncherSession session) {
        BlockHoundConfig.installBlockHound();
    }
}
