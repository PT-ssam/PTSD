"""BE id ↔ PoC id 매핑 (BE 연동 P-05·P-06·P-07 공용). ai_records(ai_state 문서)에 둔다 — PTSD-254.

  be_projects          BE projectId → PoC project id (+ BE fileId → PoC file id, 연결한 초안 작업)
  be_personas          BE personaId → (PoC project id, judge key J1..J5, field code, voice)      tag = PoC project id
  be_sessions          BE sessionId → (PoC round id, PoC project id, mode, ended_at)
  be_questions         questionRef  → (PoC project id, PoC question id, BE personaId)
  be_persona_questions PoC question id → 위원 설정으로 새로 만든 질문(작업·위원·시도별)        tag = job:persona:attempt

PTSSAM_STATE_BACKEND=be 이면 BE 내부 API(→ RDS)에, 기본은 파드의 SQLite(ai-state.sqlite3)에 저장된다.
키는 모두 문자열(BE BIGINT도 문자열)이다.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .ai_records import Table, key, now_seq

PROJECTS = Table('be_projects', tag_of=lambda row: None)
PERSONAS = Table('be_personas', tag_of=lambda row: row.get('project_id'))
SESSIONS = Table('be_sessions', tag_of=lambda row: None)
QUESTIONS = Table('be_questions', tag_of=lambda row: None)
PERSONA_QUESTIONS = Table('be_persona_questions',
                          tag_of=lambda row: f"{row['job_id']}:{row['be_persona_id']}:{row['attempt_no']}")
# 초안 작업 순서표: BE 프로젝트마다 접수된 초안(submittedAt·접수 순번). 늦게 도착한 옛 초안이 매핑을 덮지 않게 한다.
DRAFT_INDEX = Table('be_draft_index', tag_of=lambda row: None)


def _now() -> str:
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


# ---------------------------------------------------------------- projects

def link_project(be_project_id: str, project_id: str, file_map: dict[str, str] | None = None) -> None:
    """file_map: BE fileId → PoC file id."""
    PROJECTS.put(key(be_project_id), {'be_project_id': str(be_project_id), 'project_id': project_id,
                                      'file_map': dict(file_map or {}), 'updated_at': _now()})


def record_draft(be_project_id: str, job_id: str, submitted_at: str | None) -> None:
    """초안 작업을 접수할 때 순서표에 넣는다(be_initial_drafts.accept)."""
    entry = {'job_id': str(job_id), 'submitted_at': submitted_at or None, 'seq': now_seq()}

    def change(row):
        jobs = [j for j in (row or {}).get('jobs', []) if j['job_id'] != entry['job_id']]
        return {'be_project_id': str(be_project_id), 'jobs': [*jobs, entry][-50:]}
    DRAFT_INDEX.update(key(be_project_id), change)


def latest_draft(be_project_id: str) -> str | None:
    """submittedAt 이 가장 늦은 초안(없는 옛 요청은 가장 오래된 것으로 봄), 같으면 나중에 접수한 것."""
    jobs = (DRAFT_INDEX.get(key(be_project_id)) or {}).get('jobs') or []
    if not jobs:
        return None
    return max(jobs, key=lambda j: (j['submitted_at'] is not None, j['submitted_at'] or '', j['seq']))['job_id']


def link_project_for_draft(be_project_id: str, job_id: str, project_id: str, file_map: dict[str, str]) -> bool:
    """HTTP 도착 순서가 뒤집혀도 BE에서 나중에 만든 초안만 프로젝트 매핑을 바꾼다."""
    if latest_draft(be_project_id) != str(job_id):
        return False
    PROJECTS.put(key(be_project_id), {'be_project_id': str(be_project_id), 'project_id': project_id,
                                      'file_map': dict(file_map), 'draft_job_id': str(job_id), 'updated_at': _now()})
    return True


def project_for(be_project_id: str) -> tuple[str, dict[str, str]] | None:
    row = PROJECTS.get(key(be_project_id))
    return (row['project_id'], dict(row.get('file_map') or {})) if row else None


def project_links() -> list[tuple[str, str]]:
    """(BE projectId, PoC project id) 전체."""
    return [(row['be_project_id'], row['project_id']) for row in PROJECTS.list()]


# ---------------------------------------------------------------- personas

def link_persona(be_persona_id, project_id: str, judge_key: str, field_code: str | None = None,
                 voice: str | None = None) -> None:
    _link_personas(project_id, [(be_persona_id, judge_key, field_code, voice)])


def _link_personas(project_id, rows):
    for pid, judge_key, field, voice in rows:
        PERSONAS.put(key(pid), {'be_persona_id': str(pid), 'project_id': project_id, 'judge_key': judge_key,
                                'field_code': field, 'voice': voice, 'updated_at': _now()})


def personas_for(project_id: str) -> dict[str, dict]:
    """BE personaId → {judge_key, field_code, voice}."""
    return {row['be_persona_id']: {'judge_key': row['judge_key'], 'field_code': row['field_code'],
                                   'voice': row['voice']}
            for row in PERSONAS.list(tag=project_id) if row['project_id'] == project_id}


# ---------------------------------------------------------------- sessions

def link_session(be_session_id, round_id: str, project_id: str, mode: str | None = None) -> None:
    SESSIONS.put(key(be_session_id), {'be_session_id': str(be_session_id), 'round_id': round_id,
                                      'project_id': project_id, 'mode': mode, 'ended_at': None, 'updated_at': _now()})


def end_session(be_session_id) -> None:
    SESSIONS.set(key(be_session_id), ended_at=_now(), updated_at=_now())


def session_for(be_session_id) -> dict | None:
    return SESSIONS.get(key(be_session_id))


# ---------------------------------------------------------------- questions

def link_questions(project_id: str, rows: list[tuple[str, str, str | None]]) -> None:
    """rows: (questionRef, PoC question id, BE personaId).

    이미 다른 위원에게 발급된 참조는 덮어쓰지 않는다(PR #66 재현: 커스텀 위원 999 생성 때 위원 311 참조가 999로 바뀜).
    같은 위원·같은 질문의 재등록(재전송)은 그대로 둔다."""
    _link_questions(project_id, rows)


def _link_questions(project_id, rows):
    for ref, qid, pid in rows:
        pid = str(pid) if pid is not None else None
        new = {'question_ref': ref, 'project_id': project_id, 'question_id': qid, 'be_persona_id': pid}

        def change(row, new=new):
            if row is not None and row.get('be_persona_id') is not None and row['be_persona_id'] != new['be_persona_id']:
                return None
            return new
        QUESTIONS.update(key(ref), change)


def link_persona_result(job_id, attempt_no, project_id, persona_links, question_links) -> bool:
    """더 새로운 시도가 접수돼 있으면 연결하지 않는다(False)."""
    from .be_jobs import latest_attempt
    if latest_attempt(str(job_id)) > int(attempt_no):
        return False
    _link_personas(project_id, persona_links)
    _link_questions(project_id, question_links)
    return True


def save_persona_questions(project_id: str, be_persona_id, job_id: str, attempt_no: int, questions: list[dict]) -> None:
    """위원 설정을 반영해 새로 만든 질문(PoC 질문 형식). questionRef → question_id 로 다시 찾을 수 있게 보관한다."""
    base = now_seq()
    for offset, question in enumerate(questions):
        PERSONA_QUESTIONS.insert(key(question['id']), {
            'question_id': question['id'], 'project_id': project_id, 'be_persona_id': str(be_persona_id),
            'job_id': str(job_id), 'attempt_no': int(attempt_no), 'seq': base + offset, 'question': question,
            'created_at': _now()})


def persona_questions(job_id: str, be_persona_id, attempt_no: int = 1) -> list[dict]:
    """같은 작업으로 이미 만든 위원 질문(재실행 때 다시 만들지 않는다)."""
    rows = [row for row in PERSONA_QUESTIONS.list(tag=f'{job_id}:{be_persona_id}:{attempt_no}')
            if row['job_id'] == str(job_id) and row['be_persona_id'] == str(be_persona_id)
            and row['attempt_no'] == int(attempt_no)]
    return [row['question'] for row in sorted(rows, key=lambda row: row['seq'])]


def persona_question(question_id: str) -> dict | None:
    row = PERSONA_QUESTIONS.get(key(question_id))
    return row['question'] if row else None


def question_for(question_ref: str) -> dict | None:
    return QUESTIONS.get(key(question_ref))


# ---------------------------------------------------------------- 호환: 예전 SQL 읽기 (pg_doc_store.RegistryIdMap)

def _db():
    """읽기 전용 호환 계층. 예전 ai_be_projects · ai_be_questions · ai_be_sessions 테이블 모양을 메모리 SQLite 로 만들어 준다.

    pg_doc_store.RegistryIdMap(PTSSAM_DOC_STORE=postgres 일 때만 쓰임)이 이 테이블에 SQL 로 역조회한다.
    여기에 쓴 내용은 저장되지 않는다. 새 코드는 project_for · question_for · session_for 같은 함수를 쓴다."""
    import json
    import sqlite3
    db = sqlite3.connect(':memory:')
    db.row_factory = sqlite3.Row
    db.executescript('''
        CREATE TABLE ai_be_projects (be_project_id TEXT PRIMARY KEY, project_id TEXT, file_map TEXT, updated_at TEXT);
        CREATE TABLE ai_be_questions (question_ref TEXT PRIMARY KEY, project_id TEXT, question_id TEXT, be_persona_id TEXT);
        CREATE TABLE ai_be_sessions (be_session_id TEXT PRIMARY KEY, round_id TEXT, project_id TEXT, mode TEXT,
                                     ended_at TEXT, updated_at TEXT);
    ''')
    db.executemany('INSERT INTO ai_be_projects VALUES (?,?,?,?)',
                   [(r['be_project_id'], r['project_id'], json.dumps(r.get('file_map') or {}), r.get('updated_at'))
                    for r in PROJECTS.list()])
    db.executemany('INSERT INTO ai_be_questions VALUES (?,?,?,?)',
                   [(r['question_ref'], r['project_id'], r['question_id'], r.get('be_persona_id')) for r in QUESTIONS.list()])
    db.executemany('INSERT INTO ai_be_sessions VALUES (?,?,?,?,?,?)',
                   [(r['be_session_id'], r['round_id'], r['project_id'], r.get('mode'), r.get('ended_at'),
                     r.get('updated_at')) for r in SESSIONS.list()])
    return db
