"""T04 / daily 17:00 smoke — upload → analysis → round (N text answers) → end → report, over the HTTP API.

Targets the AI Lab API (PoC web app, src/run_local or the u1-6 deployment). It answers with text transcripts
(no audio), so it checks the pipeline, not STT. Every stage is timed; exit code 1 on any failure.
Makes real LLM calls on the server (analysis + judgment + report).

    # new project from the S2 virtual set (docs/PTSSAM_*.md)
    uv run --no-sync python tools/verify/e2e_smoke.py --base http://localhost:8000 --email qa@ptssam.test
    # deployed (path prefix included in --base), reuse an analysed project, 3 answers
    uv run --no-sync python tools/verify/e2e_smoke.py --base https://u1-6.skala-us.com/ptssam-api --project <id> --answers 3

Password: env QA_PASSWORD (never on the command line). The account must exist (POST /api/auth/register once).
The BE·FE integrated path (BE /api, persona-generation-jobs, session WS) is not covered here — when it exists,
add a --target be mode; until then this is the AI-side smoke and the PoC backup path.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

import httpx

from _qa_common import ROOT, md_table, write_report  # noqa: E402

DOCS = ROOT.parent / 'docs'
S2 = {'rfp': DOCS / 'PTSSAM_RFP_가상_테스트.md', 'proposal': DOCS / 'PTSSAM_제안서_가상_테스트.md',
      'expected_qa': DOCS / 'PTSSAM_예상_QA_가상_테스트.md'}
ANSWERS = [   # alternate good / evasive so both judgment branches run
    '답변이 끝나면 미리 준비한 다음 질문과 합성 음성을 바로 돌려주고 판정은 비동기로 처리합니다. 서버 처리 시간은 약 10ms로 '
    '줄였지만, 실제 사람 목소리로 발화 종료부터 첫 음성까지의 종단 p95는 아직 측정하지 못했습니다.',
    '그 부분은 확인해서 나중에 말씀드리겠습니다.',
    '질문마다 확인 목적과 해소 조건을 붙여 두고, 미완료이면 같은 위원이 빠진 부분만 꼬리 질문으로 묻습니다.',
    '네, 충분히 가능합니다. 문제없습니다.',
]


class Smoke:
    def __init__(self, base: str, timeout: float):
        self.client = httpx.Client(base_url=base.rstrip('/'), timeout=timeout, follow_redirects=True)
        self.steps: list[dict] = []

    def step(self, name: str, fn):
        started = time.perf_counter()
        try:
            detail = fn()
            self.steps.append({'step': name, 'ok': True, 'sec': round(time.perf_counter() - started, 2), 'detail': detail})
            print(f'  OK   {name} ({self.steps[-1]["sec"]}s) {detail or ""}')
            return detail
        except Exception as exc:
            self.steps.append({'step': name, 'ok': False, 'sec': round(time.perf_counter() - started, 2), 'detail': str(exc)[:300]})
            print(f'  FAIL {name}: {exc}')
            raise

    def check(self, response: httpx.Response, *ok: int) -> dict:
        if response.status_code not in (ok or (200,)):
            raise RuntimeError(f'{response.request.method} {response.request.url.path} → {response.status_code} {response.text[:200]}')
        return response.json() if response.content else {}


def run(args) -> dict:
    s = Smoke(args.base, args.timeout)
    password = os.environ.get('QA_PASSWORD')
    if not password:
        raise SystemExit('QA_PASSWORD 환경변수가 필요합니다')
    report: dict = {'base': args.base, 'steps': s.steps}
    try:
        s.step('login', lambda: s.check(s.client.post('/api/auth/login', json={'email': args.email, 'password': password}))
               .get('user', {}).get('role'))
        project_id = args.project
        if not project_id:
            def upload():
                files = {k: (p.name, p.read_bytes(), 'text/markdown') for k, p in S2.items()}
                body = s.check(s.client.post('/api/proposals', data={'title': f'QA smoke {time.strftime("%m%d %H:%M")}'},
                                             files=files), 200, 202)
                return body['proposal']['id']
            project_id = s.step('upload', upload)

        def wait_analysis():
            deadline = time.time() + args.analysis_timeout
            while time.time() < deadline:
                detail = s.check(s.client.get(f'/api/proposals/{project_id}'))
                detail = detail.get('proposal', detail)
                if detail['status'] == 'READY':
                    return f"questions ready (stage={detail.get('stage')})"
                if detail['status'] == 'FAILED':
                    raise RuntimeError(f"analysis FAILED: {detail.get('error')}")
                time.sleep(5)
            raise TimeoutError(f'analysis not READY within {args.analysis_timeout}s')
        s.step('analysis', wait_analysis)
        report['project_id'] = project_id

        started = s.step('round_start', lambda: s.check(s.client.post(f'/api/proposals/{project_id}/rounds', json={})))
        round_id, turn = started['round_id'], started['turn']
        report['round_id'] = round_id
        for i in range(args.answers):
            if not turn:
                break
            answer = ANSWERS[i % len(ANSWERS)]
            result = s.step(f'answer_{i + 1}', lambda t=turn, a=answer: s.check(s.client.post(
                f'/api/rounds/{round_id}/answer', data={'turn_id': t['turn_id'], 'transcript': a, 'duration_sec': 20})))
            turn = None if result.get('ended') else result.get('turn')
        s.step('round_end', lambda: s.check(s.client.post(f'/api/rounds/{round_id}/end',
                                                          json={'reason': 'user', 'duration_sec': 120})) and 'ended')

        def wait_report():
            deadline = time.time() + args.report_timeout
            while time.time() < deadline:
                r = s.client.get(f'/api/rounds/{round_id}/report')
                if r.status_code == 200:
                    body = r.json()
                    questions = body.get('questions') or []
                    if not questions:
                        raise RuntimeError('report has no questions')
                    return f"{len(questions)} questions scored"
                if r.status_code != 202:
                    raise RuntimeError(f'report → {r.status_code} {r.text[:200]}')
                time.sleep(5)
            raise TimeoutError(f'report not ready within {args.report_timeout}s')
        s.step('report', wait_report)
        report['ok'] = True
    except Exception:
        report['ok'] = False
    return report


def markdown(report: dict) -> str:
    rows = [[st['step'], '통과' if st['ok'] else '실패', st['sec'], st['detail']] for st in report['steps']]
    return '\n'.join([f"# E2E 스모크 — {'통과' if report['ok'] else '실패'}", '',
                      f"대상 {report['base']} · project {report.get('project_id')} · round {report.get('round_id')}", '',
                      md_table(['단계', '결과', '초', '내용'], rows)]) + '\n'


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--base', required=True)
    parser.add_argument('--email', required=True)
    parser.add_argument('--project', help='reuse an analysed project (skip upload)')
    parser.add_argument('--answers', type=int, default=2)
    parser.add_argument('--timeout', type=float, default=60)
    parser.add_argument('--analysis-timeout', type=float, default=900)
    parser.add_argument('--report-timeout', type=float, default=600)
    parser.add_argument('--out')
    args = parser.parse_args(argv)
    report = run(args)
    md = markdown(report)
    paths = write_report('e2e_smoke', report, md, args.out)
    print(md)
    print('saved:', *paths)
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    sys.exit(main())
