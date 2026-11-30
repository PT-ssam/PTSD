"""T08/T09 — every cited quote must really exist in the cited document (target: 100%).

Walks any JSON (question pool, proposal detail, round report, A/B output…) and checks every object that has a
`quote` plus `file_id`/`fileId`: the quote (normalized: NFKC, no spaces/punctuation, lowercase) must be a substring
of that file's parsed text. Locator is checked loosely (same page/section prefix exists in that file).

Corpus sources (pick one):
  --project <id>   the project's ingest manifests (<data>/files/<id>/*.ingest.json) = exactly what the model saw
  --corpus <json>  a list of {file_id, locator, quote} passages, or an object with "corpus" (e.g. tests/fixtures/ab_agents_cases.json)

    # input saved from the API, e.g. curl -b cookie .../ptssam-api/api/rounds/<id>/report > report.json
    uv run --no-sync python tools/verify/check_citations.py report.json --project <project_id>
    uv run --no-sync python tools/verify/check_citations.py results/ab_agents_<ts>.json --corpus tests/fixtures/ab_agents_cases.json
Exit code 1 if any citation is not found.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterator

from _qa_common import md_table, normalize_text, write_report  # noqa: E402

MIN_QUOTE_CHARS = 6        # shorter quotes (after normalization) are reported as "too short" instead of matched


def iter_citations(node: Any, path: str = '$') -> Iterator[tuple[str, dict]]:
    if isinstance(node, dict):
        if isinstance(node.get('quote'), str) and (node.get('file_id') or node.get('fileId')):
            yield path, node
        for key, value in node.items():
            yield from iter_citations(value, f'{path}.{key}')
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from iter_citations(value, f'{path}[{i}]')


def load_corpus(project: str | None, corpus_path: str | None) -> dict[str, list[dict]]:
    passages: list[dict] = []
    if corpus_path:
        data = json.loads(Path(corpus_path).read_text(encoding='utf-8'))
        passages = data.get('corpus', []) if isinstance(data, dict) else data
    elif project:
        from src.ai_eval import lab_store
        folder = lab_store.data_root() / 'files' / project
        for manifest in sorted(folder.glob('*.ingest.json')):
            passages += json.loads(manifest.read_text(encoding='utf-8')).get('excerpts', [])
    by_file: dict[str, list[dict]] = defaultdict(list)
    for p in passages:
        by_file[p['file_id']].append({'locator': p.get('locator') or '', 'norm': normalize_text(p.get('quote') or '')})
    return by_file


def _locator_root(locator: str) -> str:
    # page:12:part:2 -> page:12 ; section:3:paragraph:4 -> section:3:paragraph:4 ; p.43 -> p.43
    return re.sub(r':part:\d+$', '', (locator or '').strip().lower())


def check(document: Any, corpus: dict[str, list[dict]]) -> dict:
    results = []
    for path, ref in iter_citations(document):
        file_id = ref.get('file_id') or ref.get('fileId')
        quote = normalize_text(ref['quote'])
        passages = corpus.get(file_id)
        if passages is None:
            status = 'file_not_in_corpus'
        elif len(quote) < MIN_QUOTE_CHARS:
            status = 'too_short'
        elif any(quote in p['norm'] for p in passages):
            status = 'ok'
        elif any(quote in p['norm'] for other, ps in corpus.items() if other != file_id for p in ps):
            status = 'found_in_other_file'
        else:
            status = 'not_found'
        locator_ok = None
        if status == 'ok' and ref.get('locator'):
            root = _locator_root(ref['locator'])
            locator_ok = any(_locator_root(p['locator']) == root and quote in p['norm'] for p in passages)
        results.append({'path': path, 'file_id': file_id, 'locator': ref.get('locator'), 'quote': ref['quote'][:120],
                        'status': status, 'locator_ok': locator_ok})
    checked = [r for r in results if r['status'] not in ('file_not_in_corpus', 'too_short')]
    ok = sum(r['status'] == 'ok' for r in checked)
    loc = [r['locator_ok'] for r in results if r['locator_ok'] is not None]
    return {'citations': len(results), 'checked': len(checked), 'ok': ok,
            'real_rate': None if not checked else round(ok / len(checked), 4),
            'locator_rate': None if not loc else round(sum(loc) / len(loc), 4),
            'by_status': {s: sum(r['status'] == s for r in results) for s in sorted({r['status'] for r in results})},
            'results': results}


def markdown(report: dict, source: str) -> str:
    bad = [r for r in report['results'] if r['status'] != 'ok' or r['locator_ok'] is False]
    return '\n'.join([
        f'# 근거 인용 실재 검사 — {source}', '',
        md_table(['인용 수', '검사', '실재', '실재율(목표 1.0)', '위치 일치율', '상태별'],
                 [[report['citations'], report['checked'], report['ok'], report['real_rate'], report['locator_rate'],
                   json.dumps(report['by_status'], ensure_ascii=False)]]),
        '', '## 문제 인용', md_table(['경로', '파일', '위치', '상태', '위치 일치', '인용'],
                                    [[r['path'], r['file_id'], r['locator'], r['status'], r['locator_ok'], r['quote']] for r in bad])
    ]) + '\n'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('input', help='JSON file to scan')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--project')
    group.add_argument('--corpus')
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    report = check(json.loads(Path(args.input).read_text(encoding='utf-8')), load_corpus(args.project, args.corpus))
    md = markdown(report, args.input)
    paths = write_report('citations', report, md, args.out)
    print(md)
    print('saved:', *paths)
    return 0 if report['real_rate'] in (None, 1.0) else 1


if __name__ == '__main__':
    sys.exit(main())
