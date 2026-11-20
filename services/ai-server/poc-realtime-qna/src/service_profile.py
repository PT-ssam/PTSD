"""Service entry-point selection. The standalone PoC keeps its own entry point."""
import os


def profile() -> str:
    value = os.getenv('PTSSAM_PROFILE', os.getenv('AI_PROFILE', 'legacy')).strip().lower()
    if value not in {'legacy', 'local', 'dev', 'prod'}:
        raise ValueError(f'Unknown AI service profile: {value!r}')
    return value
