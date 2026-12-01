"""계약 추가분 동결본(2026-11-23) — 팀 내부 경계 인터페이스 2개.

DocStore          AI 파이프라인 ↔ 저장소. SQLite 구현 = ai_eval.doc_store(현재), PostgreSQL `ai.*` 구현 = 이준영(TC-02).
                  시그니처는 doc_store.py 공개 함수 13개와 1:1. 백엔드 선택: PTSSAM_DOC_STORE=sqlite|postgres.
SessionTransport  턴 로직(박준형) → 오디오 계층(이준영): 질문 송출·이벤트 송신.
TurnHandler       오디오 계층(이준영) → 턴 로직(박준형): 세션 시작·턴 종료·수동 종료 통지.

이벤트 이름·필드는 02 6.2 + contracts/be_ai_v1_1.json 그대로(D13). 모든 메서드는 async — WS 서버는 asyncio 한 루프에서 돈다.
턴 로직은 on_turn_end 안에서 다음 질문을 바로 send_question 하고(300ms 목표, D36), 판정은 백그라운드 태스크로 돌려
judgment.update / followup.added를 send_event로 나중에 보낸다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Iterable, Protocol, runtime_checkable


# ---------------------------------------------------------------- DocStore

@runtime_checkable
class DocStore(Protocol):
    # 원문 · 이미지 · 요약
    def replace_units(self, project_id: str, file_id: str, kind: str, units: Iterable[Any]) -> int: ...
    def list_units(self, project_id: str, kind: str | None = None) -> list[dict]: ...
    def upsert_image(self, project_id: str, file_id: str, kind: str, *, locator: str, page_no: int | None,
                     sha256: str, mime: str, width: int | None, height: int | None, size: int,
                     stored_path: str | None, summary: dict | None, model: str | None, status: str) -> None: ...
    def delete_file_rows(self, project_id: str, file_id: str) -> None: ...
    def list_images(self, project_id: str) -> list[dict]: ...
    def save_summary(self, project_id: str, kind: str, file_id: str | None, summary: dict, model: str | None) -> None: ...
    def get_summaries(self, project_id: str) -> dict[str, dict]: ...
    # 질문 세트 누적 지표
    def question_stats(self, project_id: str) -> dict[str, dict]: ...
    def record_judgment(self, project_id: str, question_id: str, question_text: str, status: str,
                        round_id: str | None) -> dict: ...
    def add_field_hit(self, project_id: str, question_id: str, question_text: str) -> None: ...
    def add_field_question(self, project_id: str, text: str, matched_question_id: str | None, score: float | None,
                           source: str | None) -> None: ...
    def list_field_questions(self, project_id: str) -> list[dict]: ...
    def purge_project(self, project_id: str) -> None: ...


DOC_STORE_METHODS = ('replace_units', 'list_units', 'upsert_image', 'delete_file_rows', 'list_images', 'save_summary',
                     'get_summaries', 'question_stats', 'record_judgment', 'add_field_hit', 'add_field_question',
                     'list_field_questions', 'purge_project')
DOC_STORE_BACKENDS = ('sqlite', 'postgres')


class _ModuleStore:
    """Adapts the doc_store module (module-level functions) to the DocStore protocol."""

    def __init__(self, module):
        for name in DOC_STORE_METHODS:
            setattr(self, name, getattr(module, name))


def doc_store_backend() -> str:
    value = os.environ.get('PTSSAM_DOC_STORE', 'sqlite').strip().lower() or 'sqlite'
    if value not in DOC_STORE_BACKENDS:
        raise ValueError(f'PTSSAM_DOC_STORE must be one of {DOC_STORE_BACKENDS}, got {value!r}')
    return value


def open_doc_store() -> DocStore:
    """sqlite → ai_eval.doc_store. postgres → ai_eval.pg_doc_store.PgDocStore() (이준영 구현, 같은 13개 메서드)."""
    if doc_store_backend() == 'postgres':
        from .pg_doc_store import PgDocStore  # type: ignore[import-not-found]  # provided by the adapter PR
        return PgDocStore()
    from . import doc_store
    return _ModuleStore(doc_store)  # type: ignore[return-value]


# ---------------------------------------------------------------- session

@dataclass
class SessionContext:
    """session.start data (02 6.1, contract sessionStartMessage)."""
    session_id: str
    project_id: str | None = None
    user_id: str | None = None
    mode: str = 'PRACTICE'                       # PRACTICE | REAL
    round_no: int | None = None
    persona_set_id: str | None = None
    participant_persona_ids: list[str] = field(default_factory=list)
    max_duration_sec: int = 1800
    no_speech_timeout_sec: int = 15
    resume: dict | None = None

    @classmethod
    def from_message(cls, data: dict) -> 'SessionContext':
        limits = data.get('limits') or {}
        return cls(session_id=str(data['sessionId']), project_id=data.get('projectId'), user_id=data.get('userId'),
                   mode=data.get('mode') or 'PRACTICE', round_no=data.get('roundNo'),
                   persona_set_id=data.get('personaSetId'),
                   participant_persona_ids=[str(p) for p in data.get('participantPersonaIds') or []],
                   max_duration_sec=int(limits.get('maxDurationSec') or 1800),
                   no_speech_timeout_sec=int(limits.get('noSpeechTimeoutSec') or 15), resume=data.get('resume'))


@dataclass
class OutgoingQuestion:
    """question.ask data (contract questionAskEvent). audio_ref is the pre-synthesised TTS handle, or None."""
    turn_id: str
    question_ref: str
    persona_id: Any
    kind: str                                   # MAIN | FOLLOWUP | INTERRUPTION | BRIDGE
    question_no: int
    text: str
    parent_question_ref: str | None = None
    purpose_type: str | None = None
    purpose: str | None = None
    question_id: Any = None
    delivery: dict | None = None               # 질문 음성 연출(master_director). 계약 필드가 아니라 data()에 넣지 않는다

    def data(self, audio: dict | None) -> dict:
        return {'turnId': self.turn_id, 'questionRef': self.question_ref, 'questionId': self.question_id,
                'personaId': self.persona_id, 'kind': self.kind, 'parentQuestionRef': self.parent_question_ref,
                'questionNo': self.question_no, 'text': self.text, 'purposeType': self.purpose_type,
                'purpose': self.purpose, 'audio': audio}


@runtime_checkable
class SessionTransport(Protocol):
    """턴 로직 → 오디오 계층 (이준영 구현)."""

    async def send_question(self, question: OutgoingQuestion, audio_ref: str | None) -> None:
        """question.ask + (audio_ref 있으면) tts.start → BINARY → tts.end. audio=null이면 글자만."""

    async def send_event(self, type_: str, data: dict) -> None:
        """그 밖의 AI→FE 이벤트(judgment.update, followup.added, session.notice, session.ended, error …).
        봉투(v·seq·ts)는 transport가 붙인다."""


@runtime_checkable
class TurnHandler(Protocol):
    """오디오 계층 → 턴 로직 (박준형 구현)."""

    async def on_session_start(self, ctx: SessionContext) -> dict:
        """컨텍스트 로드 → session.ready data(personas, totalMainQuestions …) 반환. 실패 시 예외(CONTEXT_LOAD_FAILED)."""

    async def on_turn_end(self, turn_id: str, transcript: str, reason: str, speech_end_ms: int | None, *,
                          audio: bytes | None = None, stt: dict | None = None) -> None:
        """VAD/Smart Turn/NO_SPEECH/MAX_ANSWER로 턴이 끝남. 다음 질문을 즉시 send_question 하고 판정은 백그라운드.

        12/01 추가(키워드, 선택): audio = 이 턴의 16 kHz 모노 PCM s16le(보고서용 최종 전사 · 턴 음성 저장),
        stt = 실시간 전사 정보({source, stt_ms, keyterms, model_versions …}). 오디오 계층은 구현이 이 인자를 받을 때만
        넘긴다(받지 않는 예전 구현은 그대로 동작). transcript 는 실시간 전사이고 판단은 이것만 쓴다."""

    # 선택 훅(있을 때만 오디오 계층이 부른다)
    #   async def on_turn_interrupted(self, turn_id, *, audio, stt=None) -> None
    #       끼어들기로 끊긴 턴의 음성. 실시간 partial 로 남은 답변에 붙여 보고서용 최종 전사를 돌린다.
    #   stt_keyterms: list[str] | None
    #       실시간 스트리밍 STT 에 넘길 keyterm(제안 용어 사전). None 이면 오디오 계층 기본값.

    async def on_answer_finish(self, turn_id: str) -> None:
        """FE answer.finish(수동 종료) — 오디오 계층이 turn.end reason=MANUAL을 보낸 뒤 호출."""
