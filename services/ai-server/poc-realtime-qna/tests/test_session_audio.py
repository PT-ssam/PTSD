"""J-03 WS 오디오 계층 테스트. 음성 엔진(VAD · STT · Smart Turn · TTS)과 턴 로직을 가짜로 바꿔 모델 없이 돈다.

턴 로직 결합(박준형 TurnLogic)은 수요일 11:30에 실제로 붙여 본다. 여기서는 SessionTransport · WS 경로 · 턴 종료 규칙만 본다.
"""
import asyncio
import json
import os
import time
import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from src.ai_eval import be_contract as C
from src.ai_eval import session_audio as SA
from src.ai_eval.interfaces import OutgoingQuestion
from src.ai_eval.session_turns import TurnLogic

SPEECH = b'\x10\x00' * 320          # 640 B, 가짜 VAD에서 "말"
SILENCE = bytes(640)                # 640 B, "무음"
TTS_BYTES = 9600                    # 200 ms @ 24 kHz → 바이너리 2조각


def question(no, kind='MAIN'):
    return OutgoingQuestion(turn_id=f't{no}', question_ref=f'00000000-0000-4000-8000-00000000000{no}',
                            persona_id='7', kind=kind, question_no=no, text=f'{no}번 질문입니다. 근거를 말씀해 주세요.')


class FakeTurns:
    """TurnHandler 가짜: 질문 n개를 묻고 끝나면 session.ended."""
    instances = []

    def __init__(self, transport, n=3, fail_start=False):
        self.transport, self.n, self.fail_start = transport, n, fail_start
        self.turns, self.ended_with = [], None
        FakeTurns.instances.append(self)

    async def on_session_start(self, ctx):
        if self.fail_start:
            error = RuntimeError('회차 컨텍스트를 불러오지 못했습니다.')
            error.code = 'CONTEXT_LOAD_FAILED'
            raise error
        self.ctx = ctx
        await self.transport.send_question(question(1), None)
        return {'personas': [{'personaId': '7', 'voice': 'cedar'}]}

    async def on_turn_end(self, turn_id, transcript, reason, speech_end_ms):
        self.turns.append((turn_id, transcript, reason, speech_end_ms))
        if len(self.turns) < self.n:
            await self.transport.send_question(question(len(self.turns) + 1), None)
        else:
            await self.transport.send_event('session.ended', {'reason': 'QUESTIONS_EXHAUSTED',
                                                              'completedTurns': len(self.turns),
                                                              'mainAsked': self.n, 'followupsAsked': 0})

    async def on_answer_finish(self, turn_id):
        return None


    async def on_session_end(self, reason='USER'):
        self.ended_with = reason
        await self.transport.send_event('session.ended', {'reason': reason, 'completedTurns': len(self.turns),
                                                          'mainAsked': len(self.turns) + 1, 'followupsAsked': 0})

class InterruptingTurns(FakeTurns):
    """답변 도중 두 번째 확인에서 끼어든다(조건 판단은 턴 로직 몫이라 여기서는 횟수만 센다)."""

    def __init__(self, transport, **kwargs):
        super().__init__(transport, **kwargs)
        self.checks, self.interrupted = [], []

    async def maybe_interrupt(self, turn_id, partial, elapsed_sec):
        self.checks.append((turn_id, elapsed_sec))
        return question(9, kind='INTERRUPTION') if len(self.checks) == 2 else None

    async def send_interruption(self, q):
        self.interrupted.append(q.turn_id)
        await self.transport.send_question(q, None)



class Engines:
    def __init__(self, probabilities=None, tts=True, tts_fail=False, stream=None, directed=False, directed_fail=False,
                 text_turn=None):
        self.probabilities = list(probabilities or [])
        self.voices, self.stt_inputs, self.streams, self.directed_calls = [], [], [], []
        self.smart_turn_inputs, self.text_turn_inputs = [], []
        self.text_turn = None if text_turn is None else list(text_turn)    # 가짜 Namo p(끝) 순서
        self.tts, self.tts_fail = tts, tts_fail
        self.stream = stream                    # None | 'ok' | 'fail': 가짜 스트리밍 전사
        self.directed, self.directed_fail = directed, directed_fail

    def build(self):
        def synthesize(text, voice):
            self.voices.append(voice)
            if self.tts_fail:
                raise RuntimeError('tts down')
            return bytes(TTS_BYTES)

        def transcribe(pcm):
            self.stt_inputs.append(len(pcm))
            return f'답변 {len(self.stt_inputs)}'

        def probability(pcm):
            self.smart_turn_inputs.append(len(pcm))
            time.sleep(0.05)                    # 판단 중에도 프레임이 계속 들어오는 상황을 일부러 만든다
            return self.probabilities.pop(0) if self.probabilities else 0.9

        def text_probability(text):
            self.text_turn_inputs.append(text)
            return self.text_turn.pop(0) if self.text_turn else 0.9

        def stream_factory(on_partial):
            fake = FakeStream(on_partial, fail=self.stream == 'fail')
            self.streams.append(fake)
            return fake

        def synthesize_directed(text, voice, delivery):
            self.directed_calls.append((voice, delivery))
            if self.directed_fail:
                raise RuntimeError('elevenlabs down')
            return bytes(TTS_BYTES)

        return SA.AudioEngines(vad_factory=lambda: (lambda frame: any(frame)), transcribe=transcribe,
                               turn_probability=probability, synthesize=synthesize if self.tts else None,
                               synthesize_directed=synthesize_directed if self.directed else None,
                               stream_factory=stream_factory if self.stream else None,
                               text_turn_probability=text_probability if self.text_turn is not None else None)

class FakeStream:
    """engines.stream_factory 가짜: 받은 프레임 수를 세고, finish()에서 최종 글자를 돌려준다(또는 실패)."""

    def __init__(self, on_partial, fail=False):
        self.on_partial, self.fail = on_partial, fail
        self.frames, self.finished, self.closed = 0, False, False

    def send(self, pcm):
        self.frames += 1
        if self.frames == 1:                    # 말하는 동안 실시간 전사(①)가 들어온 상황
            asyncio.get_running_loop().create_task(self.on_partial('답변을 마치겠습니다.'))

    async def finish(self):
        self.finished = True
        if self.fail:
            raise RuntimeError('stream down')
        await self.on_partial('스트림 중간')
        return '스트림 전사'

    async def aclose(self):
        self.closed = True


def start_message(**data):
    return json.dumps({'v': 1, 'type': 'session.start', 'seq': 0, 'ts': '2026-11-25T02:30:00Z',
                       'data': {'sessionId': '1', **data}})


class SessionDrainTest(unittest.IsolatedAsyncioTestCase):
    def owners(self):
        return (SA.AudioSession(mock.AsyncMock(), mock.AsyncMock(),
                                handler_factory=FakeTurns, engines=Engines().build()),
                TurnLogic(mock.AsyncMock()))

    async def test_end_handler_internal_type_error_is_logged_once(self):
        """종료 처리 내부 오류는 원래 예외를 기록하고 재호출하지 않는다."""
        session, _ = self.owners()
        end = mock.AsyncMock(side_effect=TypeError('종료 저장 실패'))
        session.handler = mock.Mock(on_session_end=end)
        with self.assertLogs(SA.logger, level='ERROR') as captured:
            await session._call_session_end('USER')
        end.assert_awaited_once_with('USER', elapsed_sec=0)
        self.assertIn('종료 저장 실패', captured.output[0])

    async def test_pause_write_failure_preserves_running_timer(self):
        """정지 시간 저장이 실패해도 종료와 재시도에 필요한 진행 상태를 유지한다."""
        _, logic = self.owners()
        logic.round_id = 'r1'
        logic._segment_started_at = 10
        with mock.patch('src.ai_eval.rounds.pause_round', side_effect=RuntimeError('저장 실패')):
            with self.assertRaisesRegex(RuntimeError, '저장 실패'):
                await logic.on_session_pause(elapsed_sec=8)
        self.assertFalse(logic.ended)
        self.assertEqual(logic._segment_started_at, 10)

    async def test_audio_pause_failure_keeps_listening(self):
        """일시정지 실패 시 녹음 중인 턴과 무음 감시를 유지한다."""
        session, _ = self.owners()
        session.handler = mock.Mock(on_session_pause=mock.AsyncMock(side_effect=RuntimeError('저장 실패')))
        session._listening = 'turn-1'
        watchdog = session._watchdog = mock.Mock()
        with mock.patch.object(session, 'send_error', new_callable=mock.AsyncMock) as error:
            await session._on_pause()
        self.assertEqual(session._listening, 'turn-1')
        watchdog.cancel.assert_not_called()
        self.assertEqual(error.await_args.args[0], 'PAUSE_FAILED')

    async def test_disconnect_preserves_round_for_resume(self):
        session, logic = self.owners()
        session.handler = logic
        session.started = True
        logic.round_id = 'round-1'
        logic.current_turn_id = 'turn-2'
        snapshot = logic.recovery_snapshot(elapsed_sec=9)
        with mock.patch.object(logic, 'on_session_end', new_callable=mock.AsyncMock) as end:
            await session.close()
        end.assert_not_awaited()
        self.assertEqual((snapshot['roundId'], snapshot['currentTurnId']), ('round-1', 'turn-2'))

    async def test_finished_round_cannot_be_resumed(self):
        """종료된 라운드를 가리키는 체크포인트로는 진행 상태를 복원하지 않는다."""
        _, logic = self.owners()
        with mock.patch('src.ai_eval.rounds.get_round', return_value={'state': {'status': 'ENDED'}}):
            from src.ai_eval.rounds import RoundConflict
            with self.assertRaises(RoundConflict):
                await logic.on_session_resume(None, {'roundId': 'closed'})
        self.assertIsNone(logic.round_id)

    def observe_gathers(self, observed):
        gather = asyncio.gather
        seen = set()

        def checked_gather(*tasks, **kwargs):
            batch = frozenset(tasks)
            # 같은 그룹을 반복 대기하면 타임아웃에 맡기지 않고 즉시 실패시킨다.
            self.assertNotIn(batch, seen, '이미 기다린 태스크 그룹을 다시 기다렸습니다.')
            seen.add(batch)
            observed.put_nowait(batch)
            return gather(*tasks, **kwargs)

        return mock.patch.object(asyncio, 'gather', side_effect=checked_gather)

    async def next_gather(self, observed, drain):
        batch_ready = asyncio.create_task(observed.get())
        try:
            done, _ = await asyncio.wait({batch_ready, drain}, timeout=2,
                                         return_when=asyncio.FIRST_COMPLETED)
            if drain in done:
                drain.result()
                self.fail('다음 태스크 그룹을 기다리기 전에 drain이 끝났습니다.')
            self.assertIn(batch_ready, done, '제한 시간 안에 다음 대기를 확인하지 못했습니다.')
            return batch_ready.result()
        finally:
            if not batch_ready.done():
                batch_ready.cancel()
                await asyncio.wait({batch_ready})

    async def test_drains_already_completed_tracked_task(self):
        """완료됐지만 추적 목록에 남아 있는 태스크도 정리한다."""
        for owner in self.owners():
            with self.subTest(owner=type(owner).__name__):
                task = asyncio.create_task(asyncio.sleep(0))
                await task
                owner._tasks.add(task)
                task.add_done_callback(owner._tasks.discard)
                observed = asyncio.Queue()
                with self.observe_gathers(observed):
                    await owner.drain()
                self.assertEqual(observed.get_nowait(), {task})
                self.assertTrue(observed.empty())
                self.assertFalse(owner._tasks)

    async def test_drains_tasks_added_while_waiting(self):
        """먼저 기다리던 태스크가 새 작업을 등록하면 그 작업도 마칠 때까지 기다린다."""
        gather = asyncio.gather
        for owner in self.owners():
            with self.subTest(owner=type(owner).__name__):
                allow_spawn = asyncio.Event()
                allow_finish = asyncio.Event()
                completed = asyncio.Event()
                observed = asyncio.Queue()
                followup_task = None

                async def followup():
                    await allow_finish.wait()
                    completed.set()

                async def first():
                    nonlocal followup_task
                    await allow_spawn.wait()
                    owner._spawn(followup())
                    followup_task, = owner._tasks - {first_task}

                owner._spawn(first())
                first_task, = owner._tasks
                with self.observe_gathers(observed):
                    drain = asyncio.create_task(owner.drain())
                    failure = None
                    try:
                        first_batch = await self.next_gather(observed, drain)
                        self.assertEqual(first_batch, {first_task})
                        allow_spawn.set()
                        second_batch = await self.next_gather(observed, drain)
                        self.assertIsNotNone(followup_task)
                        self.assertEqual(second_batch, {followup_task})
                        self.assertFalse(followup_task.done())
                        self.assertFalse(drain.done())
                    except BaseException as error:
                        failure = error
                        drain.cancel()
                        raise
                    finally:
                        allow_spawn.set()
                        allow_finish.set()
                        # drain이 목록을 잘못 비워도 테스트가 등록한 태스크는 직접 기다린다.
                        try:
                            await asyncio.wait_for(gather(first_task, return_exceptions=True), timeout=2)
                            tasks = [drain] if followup_task is None else [drain, followup_task]
                            await asyncio.wait_for(gather(*tasks, return_exceptions=True), timeout=2)
                        except TimeoutError:
                            if failure is None:
                                raise
                            failure.add_note('최초 실패 뒤 태스크를 정리하는 중에도 시간 제한을 초과했습니다.')
                drain.result()
                self.assertTrue(completed.is_set())
                self.assertFalse(owner._tasks)


class SessionAudioTest(unittest.TestCase):
    env = {'PTSSAM_VAD_SILENCE_MS': '200', 'PTSSAM_MAX_ANSWER_SEC': '120', 'PTSSAM_NO_SPEECH_SEC': '30',
           'DOCUMENT_JOB_DISPATCH_TOKEN': 'ws-token', 'PTSSAM_INTERNAL_TOKEN': ''}
    headers = {'Authorization': 'Bearer ws-token'}

    def setUp(self):
        FakeTurns.instances = []
        self.patch = mock.patch.dict(os.environ, self.env)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def client(self, engines=None, **turn_kwargs):
        self.engines = engines or Engines()
        app = FastAPI()
        app.include_router(SA.create_router(handler_factory=lambda t: FakeTurns(t, **turn_kwargs),
                                            engines_factory=self.engines.build))
        return TestClient(app)

    def connect(self, client):
        return client.websocket_connect(SA.WS_PATH, headers=self.headers)

    def start(self, ws, chunks=2, **data):
        ws.send_text(start_message(**data))
        ready = ws.receive_json()
        self.assertEqual(ready['type'], 'session.ready')
        return ready, self.recv_question(ws, chunks)

    def recv_question(self, ws, chunks=2):
        msg = ws.receive_json()
        self.assertEqual(msg['type'], 'question.ask')
        self.assertEqual(C.validate('questionAskEvent', msg), [])
        audio = [ws.receive_bytes() for _ in range(chunks)]
        return msg, audio

    def answer(self, ws, speech_frames=15, silence_frames=12):
        for _ in range(speech_frames):
            ws.send_bytes(SPEECH)
        for _ in range(silence_frames):
            ws.send_bytes(SILENCE)

    def recv_turn_end(self, ws):
        msg = ws.receive_json()
        self.assertEqual(msg['type'], 'turn.end')
        self.assertEqual(C.validate('turnEndEvent', msg), [])
        return msg['data']

    def test_three_questions_flow(self):
        with self.client() as client, self.connect(client) as ws:
            ready, first = self.start(ws, projectId='42', mode='PRACTICE')
            self.assertEqual(ready['seq'], 1)                 # session.ready가 첫 메시지
            seqs = [ready['seq']]
            for no in (1, 2, 3):
                ask, audio = first if no == 1 else self.recv_question(ws)
                seqs.append(ask['seq'])
                self.assertEqual(ask['data']['turnId'], f't{no}')
                self.assertEqual(ask['data']['audio']['durationMs'], 200)
                self.assertEqual([len(chunk) for chunk in audio], [4800, 4800])
                self.answer(ws)
                end = self.recv_turn_end(ws)
                self.assertEqual((end['turnId'], end['reason']), (f't{no}', 'VAD'))
                self.assertIsInstance(end['speechEndMs'], int)
            ended = ws.receive_json()
            self.assertEqual(ended['type'], 'session.ended')
            self.assertEqual(C.validate('sessionEndedEvent', ended), [])
        turns = FakeTurns.instances[0].turns
        self.assertEqual([(t[0], t[1], t[2]) for t in turns],
                         [('t1', '답변 1', 'VAD'), ('t2', '답변 2', 'VAD'), ('t3', '답변 3', 'VAD')])
        self.assertEqual(seqs, sorted(seqs))
        # 전사 버퍼 = 말 15프레임 + 판단까지의 무음 10프레임(200 ms), 말 앞 무음이 없으니 pre-roll 0
        self.assertEqual(self.engines.stt_inputs[0], 25 * 640)
        self.assertEqual(self.engines.voices, ['cedar', 'cedar', 'cedar'])   # 첫 질문도 ready 뒤에 합성 → 위원 목소리

    def test_smart_turn_continuing_waits_for_next_silence(self):
        engines = Engines(probabilities=[0.1, 0.9])
        with self.client(engines, n=1) as client, self.connect(client) as ws:
            self.start(ws)
            self.answer(ws, silence_frames=12)          # 무음 → Smart Turn "아직" → 끝나지 않음
            time.sleep(0.2)
            self.answer(ws, speech_frames=5, silence_frames=12)
            end = self.recv_turn_end(ws)
            self.assertEqual(end['reason'], 'VAD')
            ws.receive_json()                           # session.ended
        self.assertEqual(engines.stt_inputs, [(15 + 12 + 5 + 10) * 640])

    def test_no_speech(self):
        with mock.patch.dict(os.environ, {'PTSSAM_NO_SPEECH_SEC': '0.3'}):
            with self.client(n=1) as client, self.connect(client) as ws:
                self.start(ws)
                for _ in range(5):
                    ws.send_bytes(SILENCE)
                end = self.recv_turn_end(ws)
                self.assertEqual((end['reason'], end['speechEndMs']), ('NO_SPEECH', None))
                ws.receive_json()
        self.assertEqual(FakeTurns.instances[0].turns[0][1:3], ('', 'NO_SPEECH'))
        self.assertEqual(self.engines.stt_inputs, [])

    def test_max_answer(self):
        with mock.patch.dict(os.environ, {'PTSSAM_MAX_ANSWER_SEC': '0.2'}):
            with self.client(n=1) as client, self.connect(client) as ws:
                self.start(ws)
                self.answer(ws, speech_frames=15, silence_frames=0)
                self.assertEqual(self.recv_turn_end(ws)['reason'], 'MAX_ANSWER')
                ws.receive_json()

    def test_invalid_frames_are_dropped(self):
        with self.client(n=1) as client, self.connect(client) as ws:
            self.start(ws)
            ws.send_bytes(b'\x01' * 100)
            self.answer(ws)
            self.assertEqual(self.recv_turn_end(ws)['reason'], 'VAD')
            ws.receive_json()

    def test_streaming_stt_gives_final_transcript_and_failure_retranscribes(self):
        """턴마다 스트림을 열어 프레임을 보내고 최종 글자를 쓴다. 스트림이 실패하면 턴 전체를 transcribe로 다시 전사한다."""
        for mode, expected, whole_stt in (('ok', '스트림 전사', 0), ('fail', '답변 1', 1)):
            with self.subTest(stream=mode):
                engines = Engines(stream=mode)
                with self.client(engines, n=1) as client, self.connect(client) as ws:
                    self.start(ws)
                    self.answer(ws)
                    self.assertEqual(self.recv_turn_end(ws)['reason'], 'VAD')
                    ws.receive_json()                   # session.ended
                time.sleep(0.1)
                turn = FakeTurns.instances[-1].turns[0]
                self.assertEqual(turn[1], expected)
                self.assertEqual(len(engines.stt_inputs), whole_stt)
                [stream] = engines.streams
                self.assertGreater(stream.frames, 0)
                self.assertTrue(stream.finished and stream.closed)

    def test_interruption_ends_turn_as_interrupted_and_sends_question(self):
        os.environ['PTSSAM_INTERRUPT_CHECK_SEC'] = '0.1'
        self.addCleanup(os.environ.pop, 'PTSSAM_INTERRUPT_CHECK_SEC', None)
        app = FastAPI()
        engines = Engines()
        app.include_router(SA.create_router(handler_factory=lambda t: InterruptingTurns(t, n=2),
                                            engines_factory=engines.build))
        with TestClient(app) as client, self.connect(client) as ws:
            self.start(ws)
            for _ in range(20):                       # 말하는 중(무음 없음) → 끼어들기 확인이 돈다
                ws.send_bytes(SPEECH)
                time.sleep(0.02)
            end = self.recv_turn_end(ws)
            self.assertEqual((end['turnId'], end['reason'], end['speechEndMs']), ('t1', 'INTERRUPTED', None))
            ask, _ = self.recv_question(ws)
            self.assertEqual((ask['data']['turnId'], ask['data']['kind']), ('t9', 'INTERRUPTION'))
            ws.send_text(json.dumps({'v': 1, 'type': 'session.end', 'data': {}}))
            self.assertEqual(ws.receive_json()['type'], 'session.ended')
            self.assertEqual(ws.receive()['type'], 'websocket.close')
        turns = FakeTurns.instances[-1]
        self.assertEqual(turns.interrupted, ['t9'])
        self.assertEqual(turns.turns, [])             # 끼어든 턴은 전사·on_turn_end 없이 끝난다
        self.assertEqual(engines.stt_inputs, [])

    def test_text_only_when_tts_fails(self):
        with self.client(Engines(tts_fail=True), n=1) as client, self.connect(client) as ws:
            ws.send_text(start_message())
            self.assertEqual(ws.receive_json()['type'], 'session.ready')
            ask = ws.receive_json()
            self.assertEqual((ask['type'], ask['data']['audio']), ('question.ask', None))
            self.answer(ws)
            self.assertEqual(self.recv_turn_end(ws)['reason'], 'VAD')
            ws.receive_json()

    def test_directed_tts_is_used_first_and_falls_back_to_default(self):
        """PTSSAM_TTS_PROVIDER=elevenlabs: 연출 합성을 먼저 쓰고, 실패하면 기본 합성(OpenAI)으로 대신한다."""
        for fail in (False, True):
            with self.subTest(directed_fail=fail):
                engines = Engines(directed=True, directed_fail=fail)
                with self.client(engines, n=1) as client, self.connect(client) as ws:
                    _, (ask, _) = self.start(ws)
                    self.assertIsNotNone(ask['data']['audio'])
                self.assertEqual(len(engines.directed_calls), 1)
                self.assertEqual(len(engines.voices), 1 if fail else 0)   # 기본 합성은 실패했을 때만

    def test_start_failure_ends_session_with_error(self):
        with self.client(fail_start=True) as client, self.connect(client) as ws:
            ws.send_text(start_message())
            error = ws.receive_json()
            self.assertEqual((error['type'], error['data']['code'], error['data']['fatal']),
                             ('error', 'CONTEXT_LOAD_FAILED', True))

    def test_disconnect_calls_on_session_end(self):
        with self.client() as client:
            with self.connect(client) as ws:
                self.start(ws)
            time.sleep(0.2)
        self.assertEqual(FakeTurns.instances[0].ended_with, 'USER')

    def test_bearer_token(self):
        with self.client() as client:
            for headers in ({}, {'Authorization': 'Bearer nope'}):
                with self.subTest(headers=headers), self.assertRaises(WebSocketDisconnect):
                    with client.websocket_connect(SA.WS_PATH, headers=headers) as ws:
                        ws.receive_text()
        with mock.patch.dict(os.environ, {'DOCUMENT_JOB_DISPATCH_TOKEN': ''}):
            with self.client() as client, self.assertRaises(WebSocketDisconnect):
                with client.websocket_connect(SA.WS_PATH) as ws:
                    ws.receive_text()
            with mock.patch.dict(os.environ, {'PTSSAM_WS_ALLOW_NO_TOKEN': 'on'}):
                with self.client() as client, client.websocket_connect(SA.WS_PATH) as ws:
                    self.start(ws)

    def test_session_end_sends_user_ended_and_closes(self):
        with self.client() as client, self.connect(client) as ws:
            self.start(ws)
            self.answer(ws)
            self.recv_turn_end(ws)
            self.recv_question(ws)
            ws.send_text(json.dumps({'v': 1, 'type': 'session.end', 'data': {}}))
            ended = ws.receive_json()
            self.assertEqual((ended['type'], ended['data']['reason']), ('session.ended', 'USER'))
            self.assertEqual(C.validate('sessionEndedEvent', ended), [])
            with self.assertRaises(WebSocketDisconnect):     # AI가 연결을 닫는다(BE는 ACK로 중계를 끝낸다)
                ws.receive_json()
        self.assertEqual(FakeTurns.instances[0].ended_with, 'USER')

    def test_answer_finish_ends_turn_manually(self):
        with self.client(n=1) as client, self.connect(client) as ws:
            _, (ask, _) = self.start(ws)
            self.answer(ws, speech_frames=8, silence_frames=0)
            ws.send_text(json.dumps({'v': 1, 'type': 'answer.finish', 'data': {'turnId': ask['data']['turnId']}}))
            end = self.recv_turn_end(ws)
            self.assertEqual(end['reason'], 'MANUAL')
            ws.receive_json()
        self.assertEqual(FakeTurns.instances[0].turns[0][1:3], ('답변 1', 'MANUAL'))
        self.assertEqual(self.engines.stt_inputs, [8 * 640])

    def test_answer_text_skips_stt(self):
        with self.client(n=1) as client, self.connect(client) as ws:
            _, (ask, _) = self.start(ws)
            ws.send_text(json.dumps({'v': 1, 'type': 'answer.text',
                                     'data': {'turnId': ask['data']['turnId'], 'transcript': '글로 답합니다.'}}))
            self.assertEqual(self.recv_turn_end(ws)['reason'], 'MANUAL')
            ws.receive_json()
        self.assertEqual(FakeTurns.instances[0].turns[0][1:3], ('글로 답합니다.', 'MANUAL'))
        self.assertEqual(self.engines.stt_inputs, [])

    def test_error_events(self):
        with self.client(n=1) as client, self.connect(client) as ws:
            ws.send_text(json.dumps({'v': 1, 'type': 'answer.text', 'data': {'turnId': 't', 'transcript': 'x'}}))
            error = ws.receive_json()
            self.assertEqual((error['data']['code'], error['data']['fatal']), ('INVALID_EVENT', False))
            ws.send_text('not json')
            self.assertEqual(ws.receive_json()['data']['code'], 'INVALID_EVENT')
            _, (ask, _) = self.start(ws)
            for message, code in ((json.dumps({'v': 1, 'type': 'session.pause', 'data': {}}), 'UNSUPPORTED_EVENT'),
                                  (json.dumps({'v': 1, 'type': 'what.ever', 'data': {}}), 'INVALID_EVENT'),
                                  (json.dumps({'v': 1, 'type': 'answer.finish', 'data': {'turnId': 'old'}}),
                                   'INVALID_EVENT')):
                ws.send_text(message)
                error = ws.receive_json()
                self.assertEqual((error['type'], error['data']['code'], error['data']['fatal']), ('error', code, False))
            self.answer(ws)                                  # 오류 뒤에도 회차는 계속된다
            self.assertEqual(self.recv_turn_end(ws)['turnId'], ask['data']['turnId'])
            ended = ws.receive_json()
            self.assertEqual((ended['type'], ended['data']['reason'], ended['data']['completedTurns']),
                             ('session.ended', 'QUESTIONS_EXHAUSTED', 1))
            close = ws.receive()
            self.assertEqual((close['type'], close['code']), ('websocket.close', 1000))

    def test_resume_is_not_supported_yet(self):
        with self.client() as client, self.connect(client) as ws:
            ws.send_text(json.dumps({'v': 1, 'type': 'session.resume', 'data': {'sessionId': '1'}}))
            error = ws.receive_json()
            self.assertEqual((error['data']['code'], error['data']['fatal']), ('UNSUPPORTED_EVENT', True))
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()

    def test_pause_and_resume_round_trip(self):
        class PausableTurns(FakeTurns):
            async def on_session_pause(self, *, elapsed_sec=0, voices=None):
                return {'roundId': 'r-1', 'elapsedSec': elapsed_sec, 'currentTurnId': 't1', 'voices': voices or {}}

            async def on_session_resume(self, ctx, snapshot):
                await self.transport.send_question(question(1), None)
                return {'sessionId': ctx.session_id, 'mode': ctx.mode, 'personas': [], 'elapsedSec': snapshot['elapsedSec']}

        app = FastAPI()
        engines = Engines()
        app.include_router(SA.create_router(handler_factory=lambda t: PausableTurns(t, n=2),
                                            engines_factory=engines.build))
        with TestClient(app) as client:
            with self.connect(client) as ws:
                self.start(ws)
                ws.send_text(json.dumps({'v': 1, 'type': 'session.pause', 'data': {}}))
                paused = ws.receive_json()
                self.assertEqual(paused['type'], 'session.paused')
                checkpoint = paused['data']['checkpoint']
                self.assertEqual(checkpoint['schemaVersion'], 1)
                self.assertEqual(checkpoint['snapshot']['currentTurnId'], 't1')
                with self.assertRaises(WebSocketDisconnect):
                    ws.receive_json()
            self.assertIsNone(FakeTurns.instances[-1].ended_with)   # 일시정지는 on_session_end 를 호출하지 않는다

            with self.connect(client) as ws:
                resume_msg = json.loads(start_message())
                resume_msg['type'] = 'session.resume'
                resume_msg['data']['checkpoint'] = checkpoint
                ws.send_text(json.dumps(resume_msg))
                resumed = ws.receive_json()
                self.assertEqual(resumed['type'], 'session.resumed')
                ask, _ = self.recv_question(ws)
                self.assertEqual(ask['data']['turnId'], 't1')
                self.assertIn('1번 질문입니다', ask['data']['text'])

    def test_interruption_pre_synthesizes_tts_before_turn_end(self):
        os.environ['PTSSAM_INTERRUPT_CHECK_SEC'] = '0.1'
        self.addCleanup(os.environ.pop, 'PTSSAM_INTERRUPT_CHECK_SEC', None)
        app = FastAPI()
        engines = Engines()
        app.include_router(SA.create_router(handler_factory=lambda t: InterruptingTurns(t, n=2),
                                            engines_factory=engines.build))
        with TestClient(app) as client, self.connect(client) as ws:
            self.start(ws)
            self.assertEqual(len(engines.voices), 1)          # 첫 질문 TTS 1회
            for _ in range(20):
                ws.send_bytes(SPEECH)
                time.sleep(0.02)
            end = self.recv_turn_end(ws)
            self.assertEqual((end['turnId'], end['reason']), ('t1', 'INTERRUPTED'))
            self.assertEqual(len(engines.voices), 2)          # turn.end 직전에 이미 끼어들기 TTS 합성 완료
            ask, _ = self.recv_question(ws)
            self.assertEqual((ask['data']['turnId'], ask['data']['kind']), ('t9', 'INTERRUPTION'))
            self.assertEqual(len(engines.voices), 2)          # question.ask 시 중복 합성 없음
            ws.send_text(json.dumps({'v': 1, 'type': 'session.end', 'data': {}}))
            ws.receive_json()

    def test_turn_metrics_logged(self):
        with self.assertLogs('ptssam.turn_metrics', level='INFO') as logs:
            with self.client(n=1) as client, self.connect(client) as ws:
                self.start(ws)
                self.answer(ws)
                self.recv_turn_end(ws)
                ws.receive_json()
        record = json.loads(logs.records[0].getMessage())
        for key in ('turnId', 'reason', 'speech_end', 'smart_turn_ts', 'turn_end_sent_ts', 'ws_sent_ts',
                    'tts_first_byte_ms', 'stt_ms'):
            self.assertIn(key, record)


    def turn_metrics(self, engines, answer_frames, **env):
        """한 턴을 답하고 turn.end 사유와 턴 지표(ptssam.turn_metrics)를 돌려준다."""
        with mock.patch.dict(os.environ, env), self.assertLogs('ptssam.turn_metrics', level='INFO') as logs:
            with self.client(engines, n=1) as client, self.connect(client) as ws:
                self.start(ws)
                self.answer(ws, *answer_frames)
                reason = self.recv_turn_end(ws)['reason']
                ws.receive_json()                   # session.ended
        return reason, json.loads(logs.records[-1].getMessage())

    def test_namo_ends_turn_from_live_transcript(self):
        """스트리밍 전사가 열린 턴은 무음이 이어질 때 실시간 글자를 Namo 가 보고 끝낸다(Smart Turn 은 부르지 않는다)."""
        engines = Engines(stream='ok', text_turn=[0.9])
        reason, metrics = self.turn_metrics(engines, (15, 12))
        self.assertEqual(reason, 'VAD')
        self.assertEqual(engines.text_turn_inputs, ['답변을 마치겠습니다.'])
        self.assertEqual(engines.smart_turn_inputs, [])
        self.assertEqual((metrics['turn_model'], metrics['turn_decision'], metrics['turn_prob']), ('namo', 'END', 0.9))

    def test_namo_not_finished_waits_until_silence_fallback(self):
        """Namo 가 "아직"이면 같은 글자로는 다시 묻지 않고, 무음이 PTSSAM_TURN_FALLBACK_MS 에 닿으면 끝낸다."""
        engines = Engines(stream='ok', text_turn=[0.1])
        reason, metrics = self.turn_metrics(engines, (15, 22), PTSSAM_TURN_FALLBACK_MS='400')
        self.assertEqual(reason, 'VAD')
        self.assertEqual(engines.text_turn_inputs, ['답변을 마치겠습니다.'])
        self.assertEqual((metrics['turn_model'], metrics['turn_decision']), ('namo', 'FALLBACK'))

    def test_without_live_transcript_smart_turn_decides(self):
        """스트리밍 전사가 없는 턴(SenseVoice 등)은 Namo 가 있어도 Smart Turn(음성)으로 판단한다."""
        engines = Engines(text_turn=[0.9])
        reason, metrics = self.turn_metrics(engines, (15, 12))
        self.assertEqual(reason, 'VAD')
        self.assertEqual(engines.text_turn_inputs, [])
        self.assertEqual(len(engines.smart_turn_inputs), 1)
        self.assertEqual(metrics['turn_model'], 'smart-turn')


class TurnModelTest(unittest.TestCase):
    def test_namo_when_model_files_exist_unless_smart_turn_is_forced(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as voice:
            with mock.patch.dict(os.environ, {'PTSSAM_VOICE_MODELS_DIR': voice, 'PTSSAM_TURN_MODEL': ''}):
                self.assertEqual(SA.turn_model(), 'smart-turn')            # 모델 파일 없음
                folder = Path(voice) / 'namo-korean'
                folder.mkdir()
                (folder / 'model_quant.onnx').write_bytes(b'')
                (folder / 'tokenizer.json').write_text('{}')
                self.assertEqual(SA.turn_model(), 'namo')
                with mock.patch.dict(os.environ, {'PTSSAM_TURN_MODEL': 'smart-turn'}):
                    self.assertEqual(SA.turn_model(), 'smart-turn')


class CollectorTest(unittest.TestCase):
    def test_pre_roll_and_silence_check_once(self):
        collector = SA.TurnCollector(silence_ms=100, max_answer_ms=10_000)
        collector.start('t1')
        events = [collector.feed(SILENCE, False) for _ in range(15)]
        events += [collector.feed(SPEECH, True) for _ in range(3)]
        events += [collector.feed(SILENCE, False) for _ in range(12)]
        self.assertEqual(events.count('CHECK'), 1)
        self.assertEqual(len(collector.audio), (min(15, SA.PRE_ROLL_FRAMES) + 3 + 12) * 640)


if __name__ == '__main__':
    unittest.main()
