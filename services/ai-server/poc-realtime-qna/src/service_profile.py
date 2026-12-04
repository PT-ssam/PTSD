"""서비스 프로필: legacy(예전 문서 분석 작업) · local · dev · prod(파일 작업 + BE 연동 작업 + 음성 회차)."""
import os


def profile() -> str:
    value = os.getenv('PTSSAM_PROFILE', os.getenv('AI_PROFILE', 'legacy')).strip().lower()
    if value not in {'legacy', 'local', 'dev', 'prod'}:
        raise ValueError(f'Unknown AI service profile: {value!r}')
    return value
