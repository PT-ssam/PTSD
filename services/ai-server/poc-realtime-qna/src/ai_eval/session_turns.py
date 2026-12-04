"""WS 턴 로직 (P-06): `interfaces.TurnHandler` 구현. 오디오 계층(이준영, `SessionTransport`)과 rounds 엔진 사이의 얇은 층.

흐름 (02 6.2 · 11 5.3 · 계약 v1.1):
  session.start → on_session_start: BE id → PoC 프로젝트·위원 매핑(be_registry) → rounds.start_round → session.ready data
                  반환 → 첫 질문 send_question.
  turn.end      → on_turn_end: rounds.answer_turn(답변 기록 + 백그라운드 판정 예약 + 다음 질문 즉시 선택, D36)
                  → 다음 질문 send_question (판정을 기다리지 않음, 목표 ≤300ms) → 백그라운드 태스크가 판정 완료를
                  기다렸다가 judgment.update / followup.added 를 send_event.
  NO_SPEECH     → 빈 전사로 기록 → rounds가 LLM 없이 _no_response_judgment(미완료 → RED).
  질문 소진      → 남은 판정을 내보낸 뒤 session.notice QUESTIONS_EXHAUSTED + session.ended, 회차 종료(보고서 준비).

rounds 엔진(start_round / answer_turn / end_round / wait_background / get_round)은 그대로 재사용한다(동기 함수 →
asyncio.to_thread). 변환은 모두 be_contract가 한다.

환경 변수
  PTSSAM_TURN_JUDGE_WAIT_SEC   백그라운드 판정 대기 상한(기본 60초). 넘기면 다음 턴·종료 때 다시 내보낸다.
  PTSSAM_TURN_BRIDGE           on이면 다음 질문 송출 전에 판정을 최대 PTSSAM_TURN_BRIDGE_WAIT_SEC(기본 2.5초) 기다린다
                               (지연만 추가; BRIDGE 맞장구 송출·꼬리질문 끼워넣기는 미구현 — 02 6.2 BRIDGE 규칙의 자리만
                               잡아 둠). 기본 off.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

from . import be_contract, be_registry, rounds
from .interfaces import OutgoingQuestion, SessionContext, SessionTransport

logger = logging.getLogger('ptssam.session_turns')


class CheckpointLost(ValueError):
    code = 'CHECKPOINT_LOST'


def _spoken(turn: dict) -> str:
    """말할 문장. 쿠션어(끼어들기 첫마디 포함)는 턴을 만들 때 cushions.py 가 정해 spoken_text 에 넣어 두었다."""
    return turn.get('spoken_text') or turn['text']


def _delivery(state: dict, turn: dict) -> dict | None:
    """우호도 × 이벤트 × 압박 단계 → 질문 음성 연출(감정 · 속도 · 안정도). 실패해도 질문은 그대로 보낸다."""
    try:
        from .master_director import direct_turn
        return {**direct_turn(state, turn).as_dict(), 'lead_in': turn.get('lead_in') or '',
                'judge_key': turn.get('judge_key')}
    except Exception:
        logger.warning('question delivery unavailable', exc_info=True)
        return None
# BE 페르소나 작업의 affinity 코드 → 회차 설정(modes) attitude 값
ATTITUDE_FROM_BE = {'FRIENDLY': 'friendly', 'NEUTRAL': 'neutral', 'CHALLENGING': 'hostile'}

AUDIO_IN = {'encoding': 'pcm_s16le', 'sampleRateHz': 16000, 'channels': 1, 'frameBytes': 640}
AUDIO_OUT = {'encoding': 'pcm_s16le', 'sampleRateHz': 24000, 'channels': 1}
END_REASON = {'USER': 'user', 'TIME_LIMIT': 'timeout', 'QUESTIONS_EXHAUSTED': 'completed', 'ERROR': 'user'}


class SessionError(Exception):
    """Fatal session error; `code` is the 02 6.2 error code (CONTEXT_LOAD_FAILED, NO_QUESTIONS …)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def judge_wait_sec() -> float:
    return _float_env('PTSSAM_TURN_JUDGE_WAIT_SEC', 60.0)


def bridge_enabled() -> bool:
    return os.environ.get('PTSSAM_TURN_BRIDGE', 'off').strip().lower() in ('1', 'on', 'true', 'yes')


class TurnLogic:
    """One instance per WS session. Not thread-safe; all calls come from the session's event loop."""

    def __init__(self, transport: SessionTransport, *, owner: str | None = None):
        self.transport = transport
        self.owner = owner
        self.ctx: SessionContext | None = None
        self.round_id: str | None = None
        self.project_id: str | None = None
        self.persona_by_judge: dict[str, Any] = {}
        self._interrupt_checks: dict[str, int] = {}
        self._interrupted_turns: set[str] = set()
        self.current_turn_id: str | None = None
        self.asked_at: float | None = None
        self.ended = False
        self.selection_ms: list[int] = []
        self._emitted_judgments: set[str] = set()
        self._emitted_followups: set[str] = set()
        self._sweep_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._main_asked = 0
        self._followups_asked = 0
        self._asked_turns: list[dict] = []
        self._personas_payload: list[dict] = []
        self._base_elapsed_sec: float = 0.0
        self._base_limit_sec: float = 0.0
        self._segment_started_at: float | None = None
        self._replaying_turn: str | None = None
        # ① 실시간 STT keyterm(제안 용어 사전). 세션 시작 뒤 백그라운드로 읽는다. None 이면 오디오 계층이 기본값을 쓴다.
        self.stt_keyterms: list[str] | None = None

    def _active_elapsed_sec(self) -> float:
        return self._base_elapsed_sec + self._segment_elapsed_sec()

    def _segment_elapsed_sec(self) -> float:
        return max(0.0, time.monotonic() - self._segment_started_at) if self._segment_started_at is not None else 0.0

    def time_limit_reached(self) -> bool:
        return self._base_limit_sec + self._segment_elapsed_sec() >= rounds.TIME_LIMIT_SEC

    def can_deliver_question(self, turn_id: str) -> bool:
        return turn_id == self._replaying_turn or not self.time_limit_reached()

    # ------------------------------------------------------------ TurnHandler

    async def on_session_start(self, ctx: SessionContext) -> dict:
        self.ctx = ctx
        started, judges, total = await asyncio.to_thread(self._start, ctx)
        self.round_id = started['round_id']
        be_registry.link_session(ctx.session_id, self.round_id, self.project_id, ctx.mode)
        voices = be_registry.personas_for(self.project_id)
        tts = self._tts_voices([self.persona_by_judge.get(judge['key'], judge['key']) for judge in judges])
        personas = []
        for judge in judges:
            pid = self.persona_by_judge.get(judge['key'], judge['key'])
            mapped = voices.get(str(pid)) or {}
            personas.append({'personaId': pid, 'name': judge.get('name') or judge['key'],
                             'fieldCode': mapped.get('field_code') or be_contract.ROLE_FIELD.get(judge.get('base_role'),
                                                                                                 'DOMAIN'),
                             'voice': mapped.get('voice')})
            if tts.get(str(pid)):
                personas[-1]['ttsVoice'] = tts[str(pid)]     # 오디오 계층만 쓴다(session.ready 로는 안 나감)
        self._personas_payload = [{k: v for k, v in p.items() if k != 'ttsVoice'} for p in personas]
        self._base_elapsed_sec = 0.0
        self._base_limit_sec = 0.0
        self._segment_started_at = time.monotonic()
        ready = {'sessionId': ctx.session_id, 'mode': ctx.mode, 'audioIn': AUDIO_IN, 'audioOut': AUDIO_OUT,
                 'personas': personas, 'totalMainQuestions': total, 'stateVersion': 1}
        self._spawn(self._load_stt_keyterms())
        first = await asyncio.to_thread(self._turn_question, started['turn']['turn_id'])
        await self._send(first)
        return ready

    async def _load_stt_keyterms(self) -> None:
        """제안 용어 사전 → Deepgram keyterm(실험 03번: 문서 용어, 숫자 제외, 50개). 세션 시작을 막지 않는다."""
        from . import deepgram_stt, term_dictionary

        def load():
            return deepgram_stt.select_keyterms(term_dictionary.load_dictionary(self.project_id).terms)
        try:
            self.stt_keyterms = await asyncio.to_thread(load)
        except Exception:
            logger.warning('session %s: STT keyterms unavailable; streaming without the proposal dictionary',
                           self.ctx.session_id if self.ctx else '-', exc_info=True)

    def _was_interrupted(self, turn_id: str) -> bool:
        if turn_id in self._interrupted_turns:
            return True
        if self.round_id is None:
            return False
        row = rounds.get_round(self.round_id, self.owner)
        state = (row or {}).get('state') or {}
        return any(t.get('kind') == 'INTERRUPTION' and t.get('parent_turn_id') == turn_id
                   for t in state.get('turns') or [])

    async def on_turn_end(self, turn_id: str, transcript: str, reason: str, speech_end_ms: int | None, *,
                          audio: bytes | None = None, stt: dict | None = None) -> None:
        """audio: 이 턴의 16 kHz PCM(보고서용 최종 전사 · 저장), stt: 실시간 전사 정보. stt 가 있으면 음성 회차 경로
        (판단은 실시간 전사, 최종 전사는 rounds 'stt' 작업)로 기록한다."""
        if self.round_id is None or self.ended:
            return
        if turn_id in self._interrupted_turns:
            if reason != 'NO_SPEECH' and audio:
                await self.on_turn_interrupted(turn_id, audio=audio, stt=stt)
            logger.info('session %s turn %s (%s): already superseded by interruption; skipped answer_turn',
                        self.ctx.session_id if self.ctx else '-', turn_id, reason)
            return
        if turn_id != self.current_turn_id:
            await self.transport.send_event('error', {'code': 'INVALID_EVENT', 'fatal': False, 'turnId': turn_id,
                                                      'message': '현재 답변할 차례의 질문이 아닙니다.'})
            return
        text = '' if reason == 'NO_SPEECH' else (transcript or '')
        duration = max(0.0, time.monotonic() - (self.asked_at or time.monotonic()))
        started = time.perf_counter()
        advance = not self.time_limit_reached()
        try:
            _, question = await asyncio.to_thread(self._answer, turn_id, text, duration,
                                                  None if reason == 'NO_SPEECH' else audio, stt, advance=advance)
        except rounds.RoundConflict as exc:
            if await asyncio.to_thread(self._was_interrupted, turn_id):
                self._interrupted_turns.add(turn_id)
                if reason != 'NO_SPEECH' and audio:
                    await self.on_turn_interrupted(turn_id, audio=audio, stt=stt)
                logger.info('session %s turn %s (%s): superseded by concurrent interruption; audio attached',
                            self.ctx.session_id if self.ctx else '-', turn_id, reason)
                return
            await self.transport.send_event('error', {'code': 'INVALID_EVENT', 'fatal': False, 'turnId': turn_id,
                                                      'message': str(exc)})
            return
        if question is not None and bridge_enabled():
            question = await self._bridge(question)
        ms = round((time.perf_counter() - started) * 1000)
        self.selection_ms.append(ms)
        logger.info('session %s turn %s (%s): next question selected in %sms (judgment async)',
                    self.ctx.session_id if self.ctx else '-', turn_id, reason, ms)
        if question is not None:
            await self._send(question)
            if not self.ended:
                self._spawn(self._emit_when_judged())
            return
        self.current_turn_id = None
        await self._finish('TIME_LIMIT' if not advance or self.time_limit_reached() else 'QUESTIONS_EXHAUSTED')

    async def maybe_interrupt(self, turn_id: str, partial: str, elapsed_sec: float) -> OutgoingQuestion | None:
        """오디오 계층이 답변을 듣는 동안 주기적으로 부른다. 마스터 오케스트레이터 조건(답변 시간 · 중간 전사 길이 ·
        판단 횟수, 공격형 위원이면 더 일찍)이 맞을 때만 LLM 끼어들기 판단(check_interruption)을 한다."""
        from . import master_director
        if self.round_id is None or self.ended or turn_id != self.current_turn_id or self.time_limit_reached():
            return None
        try:
            row = await asyncio.to_thread(rounds.get_round, self.round_id, self.owner)
            state = (row or {}).get('state') or {}
        except Exception:
            return None
        checks = self._interrupt_checks.get(turn_id, 0)
        if not master_director.interruption_ready(state, elapsed_sec=elapsed_sec, partial_chars=len(partial.strip()),
                                                  checks_done=checks):
            return None
        self._interrupt_checks[turn_id] = checks + 1
        return await self.check_interruption(turn_id, partial, elapsed_sec)

    async def check_interruption(self, turn_id: str, partial: str, elapsed_sec: float) -> OutgoingQuestion | None:
        """마스터 오케스트레이터의 끼어들기: 답변 도중 다른 위원이 끼어들지(LLM 판단).
        끼어들면 회차에 INTERRUPTION 턴을 남기고 그 질문을 돌려준다(보내기는 오디오 계층이 turn.end 뒤에)."""
        if self.round_id is None or self.ended or turn_id != self.current_turn_id or self.time_limit_reached():
            return None

        def run():
            return rounds.interrupt_check(self.round_id, self.owner, turn_id=turn_id,
                                          partial_transcript=partial, elapsed_sec=elapsed_sec,
                                          can_interrupt=lambda: not self.time_limit_reached())
        try:
            result = await asyncio.to_thread(run)
        except rounds.RoundConflict:
            return None
        except Exception:
            logger.warning('interruption check failed for turn %s', turn_id, exc_info=True)
            return None
        if not result.get('interrupt') or turn_id != self.current_turn_id:
            return None
        self._interrupted_turns.add(turn_id)
        return await asyncio.to_thread(self._turn_question, result['turn']['turn_id'])

    async def send_interruption(self, question: OutgoingQuestion) -> None:
        original_asked_at = self.asked_at
        await self._send(question, count=False)
        if self.current_turn_id != question.turn_id and not self.ended:
            self.asked_at = original_asked_at

    async def on_unasked_question_timeout(self, question: OutgoingQuestion,
                                          interrupted_turn: str | None = None) -> None:
        if self.ended:
            return
        discarded = await asyncio.to_thread(rounds.discard_unasked_turn, self.round_id, self.owner,
                                            question.turn_id, restore_interrupted=interrupted_turn is not None)
        if interrupted_turn is not None:
            if discarded:
                self._interrupted_turns.discard(interrupted_turn)
                self.current_turn_id = interrupted_turn
                self._asked_turns = [turn for turn in self._asked_turns if turn['turnId'] != question.turn_id]
            return
        self._asked_turns = [turn for turn in self._asked_turns if turn['turnId'] != question.turn_id]
        self._main_asked = sum(turn['kind'] == 'MAIN' for turn in self._asked_turns)
        self._followups_asked = sum(turn['kind'] == 'FOLLOWUP' for turn in self._asked_turns)
        self.current_turn_id = None
        await self._finish('TIME_LIMIT')

    async def on_turn_interrupted(self, turn_id: str, *, audio: bytes | None, stt: dict | None = None) -> None:
        """끼어들기로 끊긴 턴의 음성: 실시간 partial 로 남은 답변에 붙여 보고서용 최종 전사를 돌린다(판단은 그대로)."""
        if self.round_id is None or not audio:
            return
        from . import deepgram_stt
        try:
            await asyncio.to_thread(rounds.attach_part_audio, self.round_id, self.owner, turn_id=turn_id,
                                    audio=deepgram_stt.wav_bytes(audio), live_stt=stt)
        except Exception:
            logger.warning('could not attach the interrupted answer audio for turn %s', turn_id, exc_info=True)

    async def on_answer_finish(self, turn_id: str) -> None:
        """No-op: the audio layer emits turn.end reason=MANUAL and then calls on_turn_end."""
        return None

    # ------------------------------------------------------------ extra hooks (FE session.end / time limit)

    async def on_session_pause(self, *, elapsed_sec: int = 0, voices: dict | None = None) -> dict:
        if self.round_id is None:
            raise RuntimeError('진행 중인 라운드가 없습니다.')
        accumulated = max(0, int(elapsed_sec))
        await asyncio.to_thread(rounds.pause_round, self.round_id, self.owner, elapsed_sec=accumulated)
        self.ended = True
        self._base_elapsed_sec = float(accumulated)
        self._segment_started_at = None
        return self.recovery_snapshot(elapsed_sec=accumulated, voices=voices)

    def on_transport_loss(self) -> None:
        # 이 연결의 턴 처리를 중지하고 저장된 라운드는 재접속에 남긴다.
        self.ended = True

    def recovery_snapshot(self, *, elapsed_sec: int, voices: dict | None = None) -> dict:
        return {
            'roundId': self.round_id,
            'projectId': self.project_id,
            'mode': self.ctx.mode if self.ctx else 'PRACTICE',
            'elapsedSec': elapsed_sec,
            'currentTurnId': self.current_turn_id,
            'mainAsked': self._main_asked,
            'followupsAsked': self._followups_asked,
            'askedTurns': list(self._asked_turns),
            'personaByJudge': dict(self.persona_by_judge),
            'personas': list(self._personas_payload),
            'voices': dict(voices or {}),
        }

    async def on_session_resume(self, ctx: SessionContext, snapshot: dict) -> dict:
        round_id = str(snapshot.get('roundId') or '').strip()
        resumed_elapsed = max(0, int(snapshot.get('elapsedSec') or 0))
        active_ms = snapshot.get('activeElapsedMs')
        limit_elapsed = max(resumed_elapsed, active_ms / 1000) if type(active_ms) is int else resumed_elapsed
        # 시작 때 저장한 서버 매핑만 신뢰한다. 레거시 저장본도 매핑이 없으면 재시도 가능한 실패다.
        binding = await asyncio.to_thread(be_registry.session_for, ctx.session_id) if ctx else None
        if not binding or str(binding.get('round_id')) != round_id or binding.get('project_id') != snapshot.get('projectId'):
            raise rounds.RoundConflict('회차의 세션 연결 정보를 확인할 수 없습니다.')
        row = await asyncio.to_thread(rounds.get_round, round_id, self.owner)
        if row is None:
            raise CheckpointLost('저장된 회차를 찾을 수 없습니다.')
        if snapshot.get('projectId') != row.get('project_id'):
            raise rounds.RoundConflict('저장된 회차의 프로젝트가 일치하지 않습니다.')
        self.owner = row.get('owner_id')
        self.ctx = ctx
        self.round_id = round_id
        self.project_id = row['project_id']
        self.persona_by_judge = dict(snapshot.get('personaByJudge') or {})
        self._asked_turns = list(snapshot.get('askedTurns') or [])
        state = row['state']
        current = state.get('current_turn_id')
        counted = bool(current and any(t['turnId'] == current for t in self._asked_turns))
        last_delivered = snapshot.get('lastDeliveredTurnId', current if counted else None)
        delivered = counted and last_delivered == current
        if state['status'] == 'IN_PROGRESS' and current and limit_elapsed >= rounds.TIME_LIMIT_SEC and not delivered:
            pending = rounds._turn(state, current)
            restore_parent = bool(last_delivered and pending and pending['kind'] == 'INTERRUPTION'
                                  and pending.get('parent_turn_id') == last_delivered)
            if await asyncio.to_thread(rounds.discard_unasked_turn, round_id, self.owner, current,
                                       restore_interrupted=restore_parent):
                self._asked_turns = [turn for turn in self._asked_turns if turn['turnId'] != current]
                state = (await asyncio.to_thread(rounds.get_round, round_id, self.owner))['state']
                current = state.get('current_turn_id')
                counted = bool(current and any(t['turnId'] == current for t in self._asked_turns))
                delivered = bool(current and last_delivered == current)
        if state['status'] == 'IN_PROGRESS' and not state.get('current_turn_id'):
            timed_out = state.get('time_limit_reached') or limit_elapsed >= rounds.TIME_LIMIT_SEC
            if not timed_out:
                state = await asyncio.to_thread(rounds.recover_between_turns, round_id, self.owner)
            if not state.get('current_turn_id'):
                await asyncio.to_thread(self._persist_dynamic_questions, state)
                await asyncio.to_thread(rounds.end_round, round_id, self.owner, duration_sec=resumed_elapsed,
                                        reason='timeout' if timed_out else 'completed', verify_exhaustion=not timed_out)
                state = (await asyncio.to_thread(rounds.get_round, round_id, self.owner))['state']
                be_registry.end_session(ctx.session_id)
        if state['status'] != 'IN_PROGRESS':
            reason = {'user': 'USER', 'completed': 'QUESTIONS_EXHAUSTED', 'timeout': 'TIME_LIMIT'}.get(state.get('end_reason'))
            if not (reason and state.get('ended_at') and (reason == 'TIME_LIMIT' or rounds.answered_count(state))):
                raise rounds.RoundConflict('이미 종료된 회차입니다.')
            self.ended = True
            self.round_id = round_id
            return {'recoveredEnd': {'sessionId': ctx.session_id, 'roundId': round_id, 'reason': reason, 'completedTurns': rounds.answered_count(state),
                                     'mainAsked': sum(t['kind'] == 'QUESTION' for t in state['turns']),
                                     'followupsAsked': sum(t['kind'] == 'FOLLOWUP' for t in state['turns'])}}
        state = await asyncio.to_thread(rounds.resume_round, round_id, self.owner, elapsed_sec=resumed_elapsed)
        self._main_asked = int(snapshot.get('mainAsked') or 0)
        self._followups_asked = int(snapshot.get('followupsAsked') or 0)
        self._personas_payload = list(snapshot.get('personas') or [])
        self._base_elapsed_sec = float(resumed_elapsed)
        self._base_limit_sec = limit_elapsed
        self._segment_started_at = time.monotonic()
        self.ended = False
        if self.project_id:
            self._spawn(self._load_stt_keyterms())
        turn_id = state.get('current_turn_id')
        if turn_id:
            question = self._outgoing(state, rounds._turn(state, turn_id))
            self._replaying_turn = turn_id if delivered and current == turn_id else None
            await self._send(question, count=not counted or current != turn_id)
        return {
            'sessionId': ctx.session_id,
            'mode': ctx.mode,
            'audioIn': AUDIO_IN,
            'audioOut': AUDIO_OUT,
            'personas': list(self._personas_payload),
            'elapsedSec': int(limit_elapsed),
            'asked': list(self._asked_turns),
            'askedTurns': list(self._asked_turns),
        }

    async def on_session_end(self, reason: str = 'USER', *, elapsed_sec: float | None = None) -> None:
        if not self.ended:
            await self._finish(reason, elapsed_sec=elapsed_sec)

    async def drain(self) -> None:
        """Wait for background emitters (tests, graceful shutdown)."""
        while self._tasks:
            batch = tuple(self._tasks)
            await asyncio.gather(*batch, return_exceptions=True)
            # 이미 끝난 태스크만 있으면 gather가 콜백 실행 전에 반환할 수 있다.
            self._tasks.difference_update(batch)

    # ------------------------------------------------------------ rounds (sync, in threads)

    def _start(self, ctx: SessionContext):
        resolved = be_registry.project_for(ctx.project_id) if ctx.project_id else None
        be_rows: list[dict] = []
        if resolved:
            project_id = resolved[0]
            try:
                _, _, be_rows = be_session_questions(ctx.session_id)
            except SessionError:
                be_rows = []
        elif ctx.project_id and rounds.get_project(ctx.project_id, self.owner) is not None:
            project_id = ctx.project_id                      # PoC 화면/테스트: PoC 프로젝트 id를 그대로 받은 경우
        else:
            # develop 7668b74: session.start에 BE projectId·참여 위원이 오지만 매핑이 없을 수 있다(파드 재시작 등).
            # 44bcbb9: {sessionId}만. 두 경우 모두 BE 세션 질문 API의 metadata.questionRef로 프로젝트를 찾는다.
            # 조직 BE(develop 44bcbb9): session.start = {sessionId}만. 질문 목록은 BE 내부 API에서 가져온다.
            project_id, persona_ids, be_rows = be_session_questions(ctx.session_id)
            if not ctx.participant_persona_ids:
                ctx.participant_persona_ids = persona_ids
        project = rounds.get_project(project_id, self.owner) if project_id else None
        if project is None:
            raise SessionError('CONTEXT_LOAD_FAILED', f'project not found for BE project {ctx.project_id!r}')
        self.project_id = project_id
        if self.owner is None:
            self.owner = project.get('owner_id')
        analysis = rounds.project_analysis(project)
        judges = [j for j in analysis.get('judges') or [] if isinstance(j, dict) and j.get('key')]
        base_by_key = {j['key']: j for j in judges}
        mapped = be_registry.personas_for(project_id)
        profiles: dict[str, dict] = {}
        if ctx.participant_persona_ids:
            try:
                from . import be_jobs
                profiles = be_jobs.persona_profiles(ctx.participant_persona_ids)
            except Exception:
                profiles = {}
        seated: list[str] = []
        participant_judges: list[dict] = []
        judge_key_by_persona: dict[str, str] = {}
        used_keys: set[str] = set()
        missing_personas: list[str] = []
        for pid in ctx.participant_persona_ids:
            pid_str = str(pid)
            info = mapped.get(pid_str)
            if not info:
                missing_personas.append(pid_str)
                continue
            base_key = info['judge_key']
            base = base_by_key.get(base_key)
            if base is None:
                missing_personas.append(pid_str)
                continue
            key = base_key if base_key not in used_keys else f'{base_key}#{pid_str}'
            used_keys.add(key)
            entry = {**base, 'key': key, 'base_judge_key': base_key, 'persona_id': _persona_id(pid)}
            profile = profiles.get(pid_str) or {}
            if profile.get('name'):
                entry['name'] = profile['name']
            participant_judges.append(entry)
            self.persona_by_judge[key] = _persona_id(pid)
            judge_key_by_persona[pid_str] = key
            seated.append(key)
        if ctx.participant_persona_ids and (
            missing_personas or set(judge_key_by_persona.keys()) != {str(p) for p in ctx.participant_persona_ids}
        ):
            raise SessionError('CONTEXT_LOAD_FAILED',
                               f'참여 심사위원 정보를 찾을 수 없습니다: {", ".join(missing_personas)}')
        options: dict = {'mode': 'practice' if ctx.mode == 'PRACTICE' else 'real'}
        if seated:
            options['judge_keys'] = seated
        if participant_judges:
            options['participant_judges'] = participant_judges
            options['persona_by_judge'] = dict(self.persona_by_judge)
        if be_rows:
            enriched = []
            for row in be_rows:
                pid_str = str(row.get('personaId')) if row.get('personaId') is not None else ''
                info = mapped.get(pid_str) or {}
                jkey = judge_key_by_persona.get(pid_str) or info.get('judge_key')
                enriched.append({**row, 'judge_key': jkey,
                                 'be_persona_id': _persona_id(pid_str) if pid_str else None})
            options['be_questions'] = enriched
        attitudes = self._attitudes(seated)
        if attitudes:
            # 심사위원 설정의 우호도 → 질문 말머리 · 꼬리질문 수(modes)
            options['personas'] = attitudes
        try:
            started = rounds.start_round(project_id, self.owner, options)
        except rounds.RoundConflict as exc:
            code = 'NO_QUESTIONS' if '질문' in str(exc) else 'CONTEXT_LOAD_FAILED'
            raise SessionError(code, str(exc)) from exc
        except ValueError as exc:
            raise SessionError('CONTEXT_LOAD_FAILED', str(exc)) from exc
        state = rounds.get_round(started['round_id'], self.owner)['state']
        sat = participant_judges if participant_judges else [j for j in judges if not seated or j['key'] in seated]
        total = sum(1 for q in state['questions'] if q.get('origin') != 'DYNAMIC')
        return started, sat, total

    def _tts_voices(self, persona_ids: list) -> dict[str, str]:
        """위원별 한국어 TTS 목소리(성별 × 나이대 × 우호도, voice_casting). 실패하면 빈 값(기존 목소리)."""
        from . import be_jobs
        from ..voice_casting import cast
        try:
            profiles = be_jobs.persona_profiles([pid for pid in persona_ids if pid is not None])
            return cast({str(pid): profiles.get(str(pid), {}) for pid in persona_ids if pid is not None})
        except Exception:
            logger.warning('voice casting failed; using default voices', exc_info=True)
            return {}

    def _attitudes(self, seated: list[str]) -> dict[str, dict[str, str]]:
        """회차 위원 키 → {'attitude': friendly|neutral|hostile}. BE 우호도 코드를 회차 설정 값으로 바꾼다."""
        from . import be_jobs
        keys = {key: self.persona_by_judge.get(key) for key in seated if self.persona_by_judge.get(key) is not None}
        try:
            codes = be_jobs.persona_affinities(keys.values())
        except Exception:
            logger.warning('persona affinities unavailable; round uses default attitudes', exc_info=True)
            return {}
        mapped = {key: ATTITUDE_FROM_BE.get(codes.get(str(pid), '')) for key, pid in keys.items()}
        return {key: {'attitude': attitude} for key, attitude in mapped.items() if attitude}

    def _turn_question(self, turn_id: str) -> OutgoingQuestion:
        state = rounds.get_round(self.round_id, self.owner)['state']
        return self._outgoing(state, rounds._turn(state, turn_id))

    def _outgoing(self, state: dict, turn: dict) -> OutgoingQuestion:
        question = rounds._question(state, turn['question_id'])
        followup = turn['kind'] != 'QUESTION'
        parent = None
        if followup and question.get('parent_question_id'):
            parent = be_contract.question_ref(rounds._question(state, question['parent_question_id']))
        purpose_type = question.get('purpose_type') if question.get('purpose_type') in be_contract.PURPOSE_TYPES else None
        delivery = _delivery(state, turn)
        persona_map = state.get('persona_by_judge') or self.persona_by_judge
        persona_id = persona_map.get(turn['judge_key'], self.persona_by_judge.get(turn['judge_key'], turn['judge_key']))
        if turn['kind'] == 'QUESTION' and question.get('be_persona_id') is not None:
            persona_id = question['be_persona_id']
        return OutgoingQuestion(
            turn_id=turn['id'], question_ref=be_contract.question_ref(question),
            persona_id=persona_id,
            kind={'QUESTION': 'MAIN', 'FOLLOWUP': 'FOLLOWUP', 'INTERRUPTION': 'INTERRUPTION'}.get(turn['kind'], 'MAIN'),
            question_no=int(turn.get('question_no') or 1), text=_spoken(turn)[:300],
            parent_question_ref=parent, purpose_type=purpose_type if followup else None,
            purpose=(question.get('purpose') or None) if followup else None,
            delivery=delivery)

    def _answer(self, turn_id: str, text: str, duration: float, audio: bytes | None = None, stt: dict | None = None,
                *, advance: bool = True):
        voice: dict = {}
        if stt is not None:
            from . import deepgram_stt
            voice = {'live_stt': stt,
                     'audio': ('turn.wav', 'audio/wav', deepgram_stt.wav_bytes(audio)) if audio else None}
        result = rounds.answer_turn(self.round_id, self.owner, turn_id=turn_id, transcript=text,
                                    duration_sec=round(duration, 1), advance=advance, **voice)
        if result.get('pending_return'):
            # 음성 회차: 끼어든 질문에 답하면 원래 질문은 끼어들기 전까지의 답으로 판정한다.
            result = rounds.return_after_interruption(self.round_id, self.owner, 'next', advance=advance)
        nxt = result.get('turn')
        if result.get('ended') or nxt is None:
            return result, None
        return result, self._turn_question(nxt['turn_id'])

    def _collect(self) -> tuple[list[tuple[str, dict]], list[tuple[str, dict]]]:
        """New judgment.update / followup.added payloads (not yet emitted)."""
        row = rounds.get_round(self.round_id, self.owner)
        if row is None:
            return [], []
        state = row['state']
        judgments, followups = [], []
        for turn in state['turns']:
            if turn['id'] in self._emitted_judgments or turn.get('judgment_status') != 'done' or not turn.get('judgment'):
                continue
            current = rounds._question(state, turn['question_id'])
            propagated = [be_contract.question_ref(rounds._question(state, rec['question_id']))
                          for rec in state.get('propagations') or []
                          if rec.get('source_question_id') == current['id'] and rec.get('propagated')]
            data = be_contract.judgment_update_data(turn['id'], be_contract.question_ref(current), turn['judgment'],
                                                    propagated)
            judgments.append((turn['id'], data))
        by_id = {q['id']: q for q in state['questions']}
        for item in state['questions']:
            if item.get('origin') != 'DYNAMIC' or item['id'] in self._emitted_followups:
                continue
            parent = by_id.get(item.get('parent_question_id'))
            if parent is None:
                continue
            persona = self.persona_by_judge.get(item.get('asker'), item.get('asker'))
            followups.append((item['id'], be_contract.followup_added_data(item, be_contract.question_ref(parent),
                                                                           persona)))
        return judgments, followups

    # ------------------------------------------------------------ async helpers

    async def _send(self, question: OutgoingQuestion, *, count: bool = True) -> None:
        self.current_turn_id = question.turn_id
        self.asked_at = time.monotonic()
        if count and question.kind == 'MAIN':
            self._main_asked += 1
        elif count and question.kind == 'FOLLOWUP':
            self._followups_asked += 1
        if not any(x.get('turnId') == question.turn_id for x in self._asked_turns):
            self._asked_turns.append({'turnId': question.turn_id, 'kind': question.kind,
                                      'questionNo': question.question_no})
        await self.transport.send_question(question, None)   # audio_ref: the audio layer synthesises / fetches TTS

    def _spawn(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _emit_when_judged(self) -> None:
        try:
            await asyncio.to_thread(rounds.wait_background, self.round_id, kinds=('judge',), timeout=judge_wait_sec())
            await self._sweep()
        except Exception:
            logger.exception('could not emit judgments for round %s', self.round_id)

    async def _sweep(self) -> None:
        async with self._sweep_lock:
            judgments, followups = await asyncio.to_thread(self._collect)
            for turn_id, data in judgments:
                self._emitted_judgments.add(turn_id)
                await self.transport.send_event('judgment.update', data)
            for qid, data in followups:
                self._emitted_followups.add(qid)
                await self.transport.send_event('followup.added', data)

    def _persist_dynamic_questions(self, state: dict) -> None:
        """세션 종료 확정 시 실제 답변된 동적 질문(FOLLOWUP·INTERRUPTION)만 BE questions(priority=0)에 멱등 저장한다."""
        if not self.ctx:
            return
        from . import be_jobs
        answered_qids = {
            turn.get('question_id'): turn
            for turn in (state.get('turns') or [])
            if turn.get('answer') and turn.get('question_id')
        }
        by_id = {q['id']: q for q in (state.get('questions') or []) if isinstance(q, dict) and q.get('id')}
        for q in (state.get('questions') or []):
            if not isinstance(q, dict) or q.get('origin') != 'DYNAMIC':
                continue
            turn = answered_qids.get(q.get('id'))
            if not turn:
                continue
            pid = self.persona_by_judge.get(turn.get('judge_key') or q.get('asker'))
            # BE 에는 원래 질문을 저장한다(쿠션어는 실시간 음성 · 자막에만, cushions.py)
            text = str(turn.get('text') or q.get('question_text') or turn.get('spoken_text') or '').strip()
            if pid is None or not str(pid).isdigit() or not text:
                continue
            parent = by_id.get(q.get('parent_question_id')) if q.get('parent_question_id') else None
            kind = 'INTERRUPTION' if turn.get('kind') == 'INTERRUPTION' else 'FOLLOWUP'
            payload = {
                'personaId': int(str(pid)),
                'text': text,
                'priority': 0,
                'metadata': {
                    'questionRef': be_contract.question_ref(q),
                    'parentQuestionId': parent.get('be_question_id') if parent else None,
                    'parentQuestionRef': be_contract.question_ref(parent) if parent else None,
                    'kind': kind,
                    'purposeType': q.get('purpose_type'),
                    'purpose': q.get('purpose'),
                    'sessionId': str(self.ctx.session_id),
                },
            }
            try:
                be_jobs.post_to_be(f'/internal/sessions/{self.ctx.session_id}/questions', payload)
            except Exception:
                logger.warning('could not persist dynamic question to BE for session %s', self.ctx.session_id, exc_info=True)

    async def _bridge(self, question: OutgoingQuestion) -> OutgoingQuestion:
        """PTSSAM_TURN_BRIDGE: wait ≤ PTSSAM_TURN_BRIDGE_WAIT_SEC for the judgment; a follow-up queued meanwhile is
        not swapped in here (the queue already returned the next turn) — it simply comes next. Kept minimal on
        purpose: it only delays the next question so the follow-up order matches the demo script."""
        await asyncio.to_thread(rounds.wait_background, self.round_id, kinds=('judge',),
                                timeout=_float_env('PTSSAM_TURN_BRIDGE_WAIT_SEC', 2.5))
        return question

    async def _self_evaluate(self) -> None:
        """02 7.4 11/27 폴백: BE 평가 작업이 없을 때 AI가 session.ended 직후 스스로 평가를 시작한다(PTSSAM_EVAL_SELF_START)."""
        from . import evaluation_jobs
        if not evaluation_jobs.self_start_enabled():
            return
        try:
            await asyncio.to_thread(evaluation_jobs.self_evaluate, self.ctx.session_id)
        except Exception:
            logger.exception('self evaluation could not start for session %s', self.ctx.session_id)

    async def _finish(self, reason: str, *, elapsed_sec: float | None = None) -> None:
        if self.ended:
            return
        self.ended = True
        active_duration = float(elapsed_sec) if elapsed_sec is not None else self._active_elapsed_sec()
        self._base_elapsed_sec = max(0.0, active_duration)
        self._segment_started_at = None
        if reason == 'QUESTIONS_EXHAUSTED':
            await self.transport.send_event('session.notice', {'code': 'QUESTIONS_EXHAUSTED', 'remainingSec': 0})
        await asyncio.to_thread(rounds.wait_background, self.round_id, kinds=('judge',), timeout=judge_wait_sec())
        await self.drain()
        await self._sweep()
        state = (await asyncio.to_thread(rounds.get_round, self.round_id, self.owner))['state']
        completed = rounds.answered_count(state)
        if completed:
            await asyncio.to_thread(self._persist_dynamic_questions, state)
        if completed or reason == 'TIME_LIMIT':
            try:
                await asyncio.to_thread(rounds.end_round, self.round_id, self.owner, duration_sec=active_duration,
                                        reason=END_REASON.get(reason, 'user'))
            except Exception:
                logger.exception('could not end round %s', self.round_id)
        if self.ctx:
            be_registry.end_session(self.ctx.session_id)
            if completed or reason != 'TIME_LIMIT':
                await self._self_evaluate()
        await self.transport.send_event('session.ended', {'reason': reason, 'completedTurns': completed,
                                                          'mainAsked': self._main_asked,
                                                          'followupsAsked': self._followups_asked})


def be_session_questions(session_id: str) -> tuple[str, list[str], list[dict]]:
    """GET /api/internal/sessions/{sessionId}/questions (BE PR #42) → (PoC project id, BE persona ids, BE question rows).
    BE 응답 data[] = {questionId, personaId, text, priority, metadata}. metadata.questionRef(AI가 페르소나 콜백 때 보낸
    값)로 be_registry에서 PoC 프로젝트를 찾는다. 404 = 진행 중 세션 없음, 빈 배열 = 출제 후보 없음."""
    from . import be_jobs
    got = be_jobs.get_from_be(f'/internal/sessions/{session_id}/questions')
    if got is None:
        raise SessionError('CONTEXT_LOAD_FAILED', 'session.start has no projectId and PTSSAM_BE_BASE_URL is unset')
    status, body = got
    if status == 404:
        raise SessionError('CONTEXT_LOAD_FAILED', f'BE has no in-progress session {session_id}')
    if status != 200 or not isinstance(body, dict):
        raise SessionError('CONTEXT_LOAD_FAILED', f'BE session questions → HTTP {status}')
    rows = body.get('data') if isinstance(body.get('data'), list) else []
    if not rows:
        raise SessionError('NO_QUESTIONS', f'BE session {session_id} has no candidate questions')
    persona_ids = list(dict.fromkeys(str(row.get('personaId')) for row in rows if row.get('personaId') is not None))
    projects = []
    for row in rows:
        ref = (row.get('metadata') or {}).get('questionRef')
        linked = be_registry.question_for(str(ref)) if ref else None
        if linked:
            projects.append(linked['project_id'])
    if not projects:
        raise SessionError('CONTEXT_LOAD_FAILED', 'no BE question maps to an AI project (metadata.questionRef unknown)')
    return max(set(projects), key=projects.count), persona_ids, rows


def be_session_context(session_id: str) -> tuple[str, list[str]]:
    project_id, persona_ids, _ = be_session_questions(session_id)
    return project_id, persona_ids


def _persona_id(value) -> Any:
    text = str(value)
    return int(text) if text.isdigit() else text
