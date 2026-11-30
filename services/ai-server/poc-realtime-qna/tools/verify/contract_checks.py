"""T02/T03 — BE↔AI contract checks (schema + cross-field rules that JSON Schema cannot express).

Used by tests/test_contract_be_ai.py and on captured real traffic:

    # one captured body
    uv run --no-sync python tools/verify/contract_checks.py validate personaGenerationJobResult captured_result.json
    # request + result pair (echoed attemptNo, persona coverage, duplicates, citations point at request files)
    uv run --no-sync python tools/verify/contract_checks.py pair captured_request.json captured_result.json

Schema source: contracts/be_ai_v1_1.json (frozen 2026-11-23, 계약 추가분 포함). The pre-freeze QA draft stays in
fixtures/contracts/be_ai_v1.json for history only.
Exit code 1 when anything fails, so it can gate CI or the daily 17:00 smoke.
"""
from __future__ import annotations

import argparse
import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = ROOT / 'contracts' / 'be_ai_v1_1.json'


@lru_cache(maxsize=1)
def bundle(path: str = str(CONTRACT)) -> dict:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def schema_for(name: str) -> dict:
    b = bundle()
    if name not in b['$defs']:
        raise KeyError(f'unknown contract schema: {name}')
    return {'$schema': b['$schema'], '$defs': b['$defs'], '$ref': f'#/$defs/{name}'}


def validate(name: str, body: Any) -> list[str]:
    """Schema errors as readable strings (empty = valid)."""
    validator = Draft202012Validator(schema_for(name))
    return [f"{'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message}"
            for e in sorted(validator.iter_errors(body), key=lambda e: list(e.absolute_path))]


def check_persona_pair(request: dict, result: dict) -> list[str]:
    """Cross-field rules for persona-generation-jobs (DB v2.05/2.07 + PersonaDispatcher):
    - result.attemptNo echoes request.attemptNo (BE drops stale attempts by this number)
    - SUCCEEDED covers every requested personaId exactly once and nothing else (one-transaction insert of all)
    - evidence citations only point at files that were in the request
    - no duplicate question text within one persona
    """
    errors = validate('personaGenerationJobRequest', request) + validate('personaGenerationJobResult', result)
    if errors:
        return errors
    if result['attemptNo'] != request['attemptNo']:
        errors.append(f"attemptNo {result['attemptNo']} != request {request['attemptNo']}")
    if result['status'] != 'SUCCEEDED':
        return errors
    wanted = [p['personaId'] for p in request['personas']]
    got = [str(p['personaId']) for p in result.get('personas', [])]
    if len(got) != len(set(got)):
        errors.append(f'duplicate personaId in result: {sorted({g for g in got if got.count(g) > 1})}')
    if missing := sorted(set(wanted) - set(got)):
        errors.append(f'missing personas: {missing}')
    if extra := sorted(set(got) - set(wanted)):
        errors.append(f'unknown personas: {extra}')
    files = {f['fileId'] for f in request['files'] if f.get('fileId')}
    wanted = [str(w) for w in wanted]
    for persona in result.get('personas', []):
        questions = [q if isinstance(q, dict) else {'text': q} for q in persona['questions']]
        texts = [q['text'].strip() for q in questions]
        if len(texts) != len(set(texts)):
            errors.append(f"duplicate question text for {persona['personaId']}")
        refs = [q.get('questionRef') for q in questions if q.get('questionRef')]
        if len(refs) != len(set(refs)):
            errors.append(f"duplicate questionRef for {persona['personaId']}")
        for question in questions:
            for ref in (question.get('evidence') or (question.get('meta') or {}).get('evidenceRefs') or []):
                if files and ref['fileId'] not in files:
                    errors.append(f"{persona['personaId']}: citation to file {ref['fileId']} not in request")
    return errors


def _load(path: str) -> Any:
    return json.loads(Path(path).read_text(encoding='utf-8'))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = parser.add_subparsers(dest='cmd', required=True)
    v = sub.add_parser('validate'); v.add_argument('schema'); v.add_argument('file')
    p = sub.add_parser('pair'); p.add_argument('request'); p.add_argument('result')
    args = parser.parse_args(argv)
    errors = validate(args.schema, _load(args.file)) if args.cmd == 'validate' \
        else check_persona_pair(_load(args.request), _load(args.result))
    for error in errors:
        print('FAIL', error)
    print('OK' if not errors else f'{len(errors)} problem(s)')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
