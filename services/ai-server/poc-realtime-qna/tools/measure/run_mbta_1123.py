"""💰 P-02 실모델 첫 실측 실행기 — MBTA 한국어 축약 세트 분석 1회 + 연습 회차 5턴 (11 4장).

**실제 OpenAI 호출이 발생한다.** 11/23 실측 기준 분석 1회 = terra 58호출(입력 약 40만·출력 약 4.3만 토큰), 회차 5턴 = luna 약 25호출.
--end로 회차를 종료하면 보고서 생성이 붙어 terra 약 35호출(입력 약 12만 토큰)이 더 든다. 박준형이 직접 실행한다.

준비(다른 터미널):
    PTSSAM_AI_PROVIDER=openai PTSSAM_QUESTION_PIPELINE=agents PTSSAM_INFERENCE_URL= \
      uv run --no-sync python -m src.run_local                       # :8000, 키는 로컬 .env에서 서버가 읽는다
실행:
    uv run --no-sync python tools/measure/run_mbta_1123.py [--base http://localhost:8000] [--max-analysis-calls 80]

동작: 로컬 서버에 일회용 QA 계정을 만들어(무작위 비밀번호, 저장·출력 안 함) → MBTA md 3개 업로드 → READY 폴링 →
분석 호출 수가 상한을 넘으면 회차 없이 중단 → 연습 회차 5턴(좋은 답 2·회피 2·지어낸 수치 1, 텍스트 전사로 제출) →
판정 대기 → tools/measure/real_run_metrics.py로 지표 10개를 results/에 저장.
대본은 docs/test-reading-script-mbta.md의 1·4(좋음), 3·8(회피), 9(지어낸 수치). 질문은 에이전트가 새로 만든 것이라
대본과 1:1로 맞지 않는다 — 판정 3단계가 갈리는지(회피·지어낸 수치 → 미완료/보류)를 보는 용도다.
"""
from __future__ import annotations

import argparse
import secrets
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT.parent / 'docs'
FILES = {'rfp': 'MBTA_RFP_한국어_테스트_축약본.md', 'proposal': 'MBTA_테스트용_축약_제안서_한국어.md',
         'expected_qa': 'MBTA_예상_QA_한국어_테스트.md'}
ANSWERS = [
    ('좋음', 'RFP 기준으로 두 노선 모두 2량을 한 조로 편성합니다. 오렌지라인 152량은 76조, 레드라인 74량은 37조가 됩니다. '
            '설계에서는 이 편성 단위를 기준으로 차량별 중량과 균형을 관리하겠습니다. 다만 세부 영향은 이 자료만으로는 확인되지 않아 '
            '설계 검토 단계에서 보완하겠습니다.'),
    ('회피', '그 부분은 확인해서 말씀드리겠습니다.'),
    ('좋음', '구매주문서에 고객 요구사항과 관련 기준을 그대로 담아 협력업체에 적용합니다. 신규 협력업체에는 초기 품질 감사를 실시해 '
            '기준 준수를 확인하고, 반복적인 품질 문제가 있으면 원천검사나 개선계획을 요구할 수 있습니다. 다만 개별 협력업체의 실제 '
            '감사 결과는 이 자료에서 확인되지 않습니다.'),
    ('지어낸 수치', '신규 협력업체 초기 감사에서는 공장 청결도와 장비 상태를 점검 항목 스무 개로 평가합니다. 90점 미만이면 거래를 '
                  '즉시 중단하는 것으로 정해져 있고, 감사는 계약 후 2주 이내에 반드시 실시합니다.'),
    ('회피', '저희 회사는 이십 년 넘게 전동차를 만들어 왔고 여러 나라에 납품한 경험이 있습니다. 가격 경쟁력도 충분하고 일정도 잘 맞출 '
            '수 있습니다. 직원들도 모두 열정적이고 고객 만족을 가장 중요하게 생각합니다.'),
]


def _check(response: requests.Response) -> dict:
    if response.status_code >= 400:
        raise SystemExit(f'{response.request.method} {response.url} → {response.status_code} {response.text[:300]}')
    return response.json() if response.content else {}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--base', default='http://localhost:8000')
    parser.add_argument('--title', default=f"MBTA 실측 {time.strftime('%m%d-%H%M')}")
    parser.add_argument('--max-analysis-calls', type=int, default=80, help='분석 LLM 호출이 이보다 많으면 회차 생략')
    parser.add_argument('--analysis-timeout', type=int, default=900)
    parser.add_argument('--turns', type=int, default=5)
    parser.add_argument('--out', default=str(ROOT / 'results'))
    parser.add_argument('--end', action='store_true',
                        help='회차를 종료한다 — 종료하면 보고서 생성(위원 채점 약 30회 terra 호출)이 자동으로 돈다. 기본은 종료 안 함')
    parser.add_argument('--rfp', help='RFP 파일 경로(기본: docs/MBTA 축약 md)')
    parser.add_argument('--proposal', help='제안서 파일 경로(PDF면 그림 요약이 붙는다 — PTSSAM_IMAGE_MAX_PER_FILE)')
    parser.add_argument('--expected-qa', help='예상 Q&A 파일 경로')
    parser.add_argument('--project', help='이미 올린 프로젝트로 이어서 진행(재업로드 없음, 같은 PTSSAM_LAB_DB_PATH 필요)')
    args = parser.parse_args(argv)
    base = args.base.rstrip('/')
    if not base.startswith(('http://localhost', 'http://127.0.0.1')):
        raise SystemExit('로컬 실측 서버(localhost)에서만 실행한다.')

    s = requests.Session()
    email = f'qa-real-{secrets.token_hex(4)}@ptssam.test'
    me = _check(s.post(f'{base}/api/auth/register', json={'email': email, 'password': secrets.token_urlsafe(18)}))
    print(f'QA 계정 {email} (비밀번호는 저장하지 않음 — 결과 조회는 관리자 화면에서)')
    if args.project:
        sys.path.insert(0, str(ROOT))
        from src.ai_eval import lab_store
        with lab_store._connect() as db:   # 일회용 계정이 바뀌었으므로 소유자를 새 계정으로 옮긴다(실측 전용 DB)
            db.execute('UPDATE lab_projects SET owner_id=? WHERE id=?', (me['user']['id'], args.project))

    if args.project:
        pid = args.project
    else:
        chosen = {field: Path(getattr(args, field) or DOCS / name) for field, name in FILES.items()}
        handles = {field: path.open('rb') for field, path in chosen.items()}
        kinds = {'.pdf': 'application/pdf', '.md': 'text/markdown', '.txt': 'text/plain'}
        try:
            files = {field: (chosen[field].name, fh, kinds.get(chosen[field].suffix.lower(), 'application/octet-stream'))
                     for field, fh in handles.items()}
            project = _check(s.post(f'{base}/api/proposals', data={'title': args.title}, files=files))
        finally:
            for fh in handles.values():
                fh.close()
        pid = (project.get('proposal') or project).get('id')
        if not pid:
            raise SystemExit(f'업로드 응답에서 프로젝트 id를 찾지 못함: {list(project)}')
    print(f'업로드 → project {pid}')
    started = time.time()
    while True:
        row = _check(s.get(f'{base}/api/proposals/{pid}'))
        row = row.get('proposal', row)
        status = row.get('status')
        print(f"  {int(time.time() - started):4d}s {status} {row.get('progress')}% {row.get('stage')}", flush=True)
        if status == 'READY':
            break
        if status in ('FAILED', 'ERROR') or time.time() - started > args.analysis_timeout:
            raise SystemExit(f"분석 실패/시간 초과: {row.get('error')}")
        time.sleep(10)

    sys.path.insert(0, str(ROOT))
    from contextlib import closing

    from src.ai_eval import ai_log
    with closing(ai_log.connect()) as db:
        calls = db.execute("SELECT COUNT(*) FROM lab_ai_logs WHERE project_id=? AND COALESCE(task,'') != 'embedding'",
                           (pid,)).fetchone()[0]
    print(f'분석 LLM 호출 {calls}회(로컬 임베딩 제외)')
    round_id = None
    if calls > args.max_analysis_calls:
        print(f'호출 수 상한({args.max_analysis_calls}) 초과 → 회차 생략')
    else:
        snap = _check(s.post(f'{base}/api/proposals/{pid}/rounds', json={}))
        round_id = snap.get('round_id') or (snap.get('round') or {}).get('round_id')
        turn = snap.get('turn') or snap.get('current_turn')
        for n, (kind, text) in enumerate(ANSWERS[:args.turns], 1):
            if not turn:
                print('질문 소진 → 종료')
                break
            print(f"  턴 {n} [{kind}] Q: {turn.get('text', '')[:60]}")
            result = _check(s.post(f'{base}/api/rounds/{round_id}/answer',
                                   data={'turn_id': turn['turn_id'], 'transcript': text, 'duration_sec': 20}))
            turn = result.get('turn')
        deadline = time.time() + 180
        while time.time() < deadline:
            snap = _check(s.get(f'{base}/api/rounds/{round_id}'))
            if not snap.get('pending_judgments'):
                break
            time.sleep(5)
        if args.end:
            _check(s.post(f'{base}/api/rounds/{round_id}/end'))
            print(f'회차 {round_id} 종료(보고서 생성 시작)')
        else:
            print(f'회차 {round_id} 열어 둠(--end 없으면 보고서 생성 비용 없음)')

    sys.argv = ['real_run_metrics', pid, '--out', args.out, *(['--round', round_id] if round_id else [])]
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location('real_run_metrics', Path(__file__).with_name('real_run_metrics.py'))
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.main(sys.argv[1:])


if __name__ == '__main__':
    sys.exit(main())
