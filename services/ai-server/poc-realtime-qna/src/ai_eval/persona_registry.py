"""Load draft persona seeds; production should pass versioned DB snapshots."""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

PERSONA_PATH = Path(__file__).resolve().parents[3] / "docs" / "judge-personas-v1.json"


@dataclass(frozen=True)
class PersonaSeed:
    role_key: str
    name: str
    domain_scope: tuple[str, ...]
    expert_feedback_scope: str
    persona_prompt: str


@lru_cache(maxsize=1)
def load_persona_seeds() -> dict[str, PersonaSeed]:
    with PERSONA_PATH.open(encoding="utf-8") as persona_file:
        payload = json.load(persona_file)
    seeds = payload.get("personas", [])
    registry = {
        item["role_key"]: PersonaSeed(
            role_key=item["role_key"],
            name=item["name"],
            domain_scope=tuple(item["domain_scope"]),
            expert_feedback_scope=item["expert_feedback_scope"],
            persona_prompt=item["persona_prompt"],
        )
        for item in seeds
    }
    expected = {"BIZ", "TEC", "OPS", "QSS", "PRF"}
    if set(registry) != expected or len(seeds) != 5:
        raise ValueError("Draft persona registry must contain each of the five roles exactly once")
    return registry
