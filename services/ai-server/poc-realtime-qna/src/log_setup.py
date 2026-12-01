"""운영 앱 로그를 stdout 으로 내보낸다(→ 클러스터 로그 수집 → Grafana Loki).

예전에는 로깅 설정이 없어서 루트 기본값(WARNING)만 남았고, ptssam.* 의 INFO 로그(턴 지표 turn_metrics, 마이크 보정,
작업 진행 등)가 어디에도 기록되지 않았다.

  PTSSAM_LOG_LEVEL   ptssam.* 로거 수준(기본 INFO). 다른 라이브러리는 WARNING 이상만.
"""
from __future__ import annotations

import logging
import os
import sys

FORMAT = '%(asctime)s %(levelname)s %(name)s %(message)s'


def configure_logging() -> None:
    root = logging.getLogger()
    if not any(getattr(handler, '_ptssam', False) for handler in root.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter(FORMAT))
        handler._ptssam = True
        root.addHandler(handler)
    if root.level == logging.NOTSET or root.level > logging.WARNING:
        root.setLevel(logging.WARNING)
    level = os.environ.get('PTSSAM_LOG_LEVEL', 'INFO').strip().upper() or 'INFO'
    logging.getLogger('ptssam').setLevel(getattr(logging, level, logging.INFO))
