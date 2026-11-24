"""임시 실시간 회차 WebSocket: ``/internal/ws/sessions`` (텍스트 모드, 11/24).

BE(SessionWebSocketHandler)가 ``ws://ai-api:5001/internal/ws/sessions``로 접속하고
``Authorization: Bearer ${DOCUMENT_JOB_DISPATCH_TOKEN}``을 보낸다. 오디오 계층(이준영 ``SessionTransport``,
STT·Smart Turn·TTS)이 붙기 전까지 BE·FE가 연결·인증·이벤트 흐름을 시험할 수 있게 하는 **텍스트 전용** 구현이다.

받는 메시지(BE가 중계하는 FE 메시지, JSON 텍스트 프레임):
  session.start  {sessionId, projectId?, mode?, roundNo?, personaSetId?, participantPersonaIds?, limits?}
  answer.text    {turnId, transcript, reason?}      ← 임시(개발용): 오디오 대신 답변 전사를 글로 보낸다
  answer.finish  {turnId}                           ← 수동 종료. 텍스트 모드에서는 무시(answer.text가 턴을 끝냄)
  session.end    {}                                 → session.ended {reason: "USER"} 후 연결 종료
  (바이너리 프레임 = 오디오 → 텍스트 모드에서는 무시)
보내는 메시지: session.ready → question.ask → judgment.update / followup.added / session.notice / session.ended / error
  봉투는 {v:1, type, ts, seq, data}.

오디오 계층이 붙으면 이 라우트의 WsTransport를 오디오 transport로 바꾸고 answer.text 대신 STT 결과로 on_turn_end를 부른다.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from . import be_contract
from .interfaces import OutgoingQuestion, SessionContext
from .session_turns import SessionError, TurnLogic

logger = logging.getLogger(__name__)
router = APIRouter()
WS_PATH = '/internal/ws/sessions'


def _expected_token() -> str:
    return (os.environ.get('DOCUMENT_JOB_DISPATCH_TOKEN') or os.environ.get('PTSSAM_INTERNAL_TOKEN') or '').strip()


def authorized(headers) -> bool:
    """Bearer = DOCUMENT_JOB_DISPATCH_TOKEN. 토큰이 설정되지 않았으면 PTSSAM_WS_ALLOW_NO_TOKEN=on(로컬)일 때만 허용."""
    expected = _expected_token()
    if not expected:
        return os.environ.get('PTSSAM_WS_ALLOW_NO_TOKEN', '').strip().lower() in ('1', 'on', 'true', 'yes')
    scheme, _, token = (headers.get('authorization') or '').partition(' ')
    return scheme.lower() == 'bearer' and hmac.compare_digest(token.strip().encode(), expected.encode())


class WsTransport:
    """SessionTransport over the BE WebSocket (text only: question.ask carries audio=null).

    Sends are held until session.ready goes out, so the first question.ask never precedes session.ready."""

    def __init__(self, ws: WebSocket):
        self.ws = ws
        self.seq = 0
        self._lock = asyncio.Lock()
        self._held: list[tuple[str, dict]] | None = []
        self.closed = False

    async def _send(self, type_: str, data: dict) -> None:
        if self.closed:
            return
        async with self._lock:
            self.seq += 1
            try:
                await self.ws.send_text(json.dumps(be_contract.envelope(type_, data, self.seq), ensure_ascii=False))
            except Exception:  # peer gone; background judgments may still try to send
                self.closed = True

    async def emit(self, type_: str, data: dict) -> None:
        if self._held is not None:
            self._held.append((type_, data))
        else:
            await self._send(type_, data)

    async def release(self, ready: dict) -> None:
        """session.ready 를 보내고, 그동안 모아 둔 이벤트(첫 question.ask 등)를 순서대로 보낸다."""
        held, self._held = self._held or [], None
        await self._send('session.ready', ready)
        for type_, data in held:
            await self._send(type_, data)

    async def send_question(self, question: OutgoingQuestion, audio_ref: str | None) -> None:
        await self.emit('question.ask', question.data(None))

    async def send_event(self, type_: str, data: dict) -> None:
        await self.emit(type_, data)


async def _error(transport: WsTransport, code: str, message: str, *, fatal: bool, turn_id: str | None = None) -> None:
    data = {'code': code, 'fatal': fatal, 'message': message}
    if turn_id:
        data['turnId'] = turn_id
    if transport._held is not None:      # before session.ready: send immediately
        await transport._send('error', data)
    else:
        await transport.emit('error', data)


@router.websocket(WS_PATH)
async def session_socket(ws: WebSocket):
    if not authorized(ws.headers):
        await ws.close(code=1008)        # before accept → client sees HTTP 403
        return
    await ws.accept()
    transport = WsTransport(ws)
    logic = TurnLogic(transport)
    started = False
    try:
        while True:
            frame = await ws.receive()
            if frame.get('type') == 'websocket.disconnect':
                break
            text = frame.get('text')
            if text is None:             # binary audio: handled by the audio layer later
                continue
            try:
                message = json.loads(text)
                type_, data = message.get('type'), message.get('data') or {}
            except (ValueError, AttributeError):
                await _error(transport, 'INVALID_EVENT', '올바른 JSON 메시지가 아닙니다.', fatal=False)
                continue
            if type_ == 'session.start':
                if started:
                    await _error(transport, 'INVALID_EVENT', '이미 시작된 세션입니다.', fatal=False)
                    continue
                try:
                    ready = await logic.on_session_start(SessionContext.from_message(data))
                except SessionError as exc:
                    await _error(transport, exc.code, str(exc), fatal=True)
                    break
                except (KeyError, ValueError) as exc:
                    await _error(transport, 'INVALID_EVENT', f'session.start 형식 오류: {exc}', fatal=True)
                    break
                started = True
                await transport.release(ready)
            elif not started:
                await _error(transport, 'INVALID_EVENT', 'session.start 전에는 다른 메시지를 받을 수 없습니다.', fatal=False)
            elif type_ == 'answer.text':
                turn_id = str(data.get('turnId') or '')
                await logic.on_turn_end(turn_id, str(data.get('transcript') or ''),
                                        str(data.get('reason') or 'MANUAL'), data.get('speechEndMs'))
            elif type_ == 'answer.finish':
                continue
            elif type_ == 'session.end':
                await logic.on_session_end('USER')
                break
            else:
                await _error(transport, 'INVALID_EVENT', f'알 수 없는 메시지: {type_}', fatal=False)
            if logic.ended:              # questions exhausted / time limit → session.ended already sent
                break
    except WebSocketDisconnect:
        pass
    finally:
        if started and not logic.ended:
            try:
                await logic.on_session_end('USER')   # BE/FE dropped the socket: close the round
            except Exception:
                logger.exception('session end after disconnect failed')
        transport.closed = True
        try:
            await ws.close()
        except Exception:
            pass
