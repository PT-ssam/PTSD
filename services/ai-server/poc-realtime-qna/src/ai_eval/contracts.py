"""Load the versioned JSON Schema contracts stored at the workspace root."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_CONTRACT_PATH = Path(__file__).resolve().parents[3] / "docs" / "ai-contracts-v1.json"


@lru_cache(maxsize=1)
def contract_bundle() -> dict[str, Any]:
    with _CONTRACT_PATH.open(encoding="utf-8") as contract_file:
        return json.load(contract_file)


def named_contract(name: str) -> dict[str, Any]:
    bundle = contract_bundle()
    try:
        definition = bundle["$defs"][name]
    except KeyError as exc:
        raise ValueError(f"Unknown AI contract: {name}") from exc
    return {
        "$schema": bundle["$schema"],
        "$defs": bundle["$defs"],
        **definition,
    }
