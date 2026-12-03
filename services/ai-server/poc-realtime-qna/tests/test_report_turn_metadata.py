from __future__ import annotations

import asyncio
import io
import os
import tempfile
import unittest
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from src.ai_eval import be_registry, evaluation_jobs, lab_store, round_reports, rounds, session_turns, turn_audio
from src.ai_eval.interfaces import SessionContext


def _make_wav(duration_ms: int, rate: int = 16000) -> bytes:
    frames = int(round(rate * duration_ms / 1000.0))
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(b'\x00\x00' * frames)
    return buf.getvalue()


class ReportTurnMetadataTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._db_path = os.path.join(self._tmp.name, 'lab.sqlite3')
        self._env = mock.patch.dict(os.environ, {
            'PTSSAM_LAB_DB_PATH': self._db_path,
            'PTSSAM_TURN_AUDIO_STORE': 'local',
        })
        self._env.start()
        lab_store.seed_project('proj-288', title='턴 메타 테스트', owner_id=None, status='READY')

    def tearDown(self) -> None:
        self._env.stop()
        self._tmp.cleanup()

    def test_counts_match_returned_turns_and_audio_duration_metadata(self) -> None:
        wav_main = _make_wav(2500)
        wav_intr = _make_wav(1250)
        self.assertEqual(turn_audio.wav_duration_ms(wav_main), 2500)
        self.assertEqual(turn_audio.wav_duration_ms(wav_intr), 1250)
        self.assertIsNone(turn_audio.wav_duration_ms(b'not-a-wav'))

        meta_main = turn_audio.describe('r-288', 1, 't-main', len(wav_main),
                                        duration_ms=turn_audio.wav_duration_ms(wav_main))
        meta_main['status'] = 'stored'
        meta_intr = turn_audio.describe('r-288', 2, 't-intr', len(wav_intr),
                                        duration_ms=turn_audio.wav_duration_ms(wav_intr))
        meta_intr['status'] = 'stored'
        meta_legacy = {'store': 'local', 'key': 'session-audio/r-288/003-t-legacy.wav',
                       'bytes': 40044, 'status': 'stored'}
        meta_failed = {'store': 'local', 'key': 'session-audio/r-288/004-t-failed.wav',
                       'bytes': 40044, 'duration_ms': 999, 'status': 'failed'}

        q1 = {'id': 'q-1', 'question_text': '주 질문 1', 'asker': 'J1', 'item_key': 'ITEM_1', 'criterion_key': 'A/B'}
        q1_fu = {'id': 'q-1-fu', 'parent_question_id': 'q-1', 'question_text': '꼬리 질문 1', 'asker': 'J1'}
        q1_empty_fu = {'id': 'q-1-empty', 'parent_question_id': 'q-1', 'question_text': '미답변 꼬리 질문', 'asker': 'J1'}
        q2 = {'id': 'q-2', 'question_text': '주 질문 2(구버전 녹음)', 'asker': 'J2', 'item_key': 'ITEM_1', 'criterion_key': 'A/C'}
        q3 = {'id': 'q-3', 'question_text': '주 질문 3(실패 녹음)', 'asker': 'J2', 'item_key': 'ITEM_1', 'criterion_key': 'A/D'}

        state = {
            'questions': [q1, q1_fu, q1_empty_fu, q2, q3],
            'judges': [{'key': 'J1', 'persona_id': 11}, {'key': 'J2', 'persona_id': 12}],
            'turns': [
                {'id': 't-main', 'seq': 1, 'question_id': 'q-1', 'question_no': 1, 'kind': 'QUESTION',
                 'judge_key': 'J1', 'text': '주 질문 1',
                 'answer': {'transcript': '메인 답변', 'parts': [{'seq': 1, 'transcript': '메인 답변', 'audio': meta_main}]}},
                {'id': 't-intr', 'seq': 2, 'question_id': 'q-1', 'question_no': 1, 'kind': 'INTERRUPTION',
                 'judge_key': 'J1', 'text': '끼어들기 질문',
                 'answer': {'transcript': '끼어들기 답변', 'parts': [{'seq': 2, 'transcript': '끼어들기 답변', 'audio': meta_intr}]}},
                {'id': 't-fu-text', 'seq': 3, 'question_id': 'q-1-fu', 'question_no': 1, 'kind': 'FOLLOWUP',
                 'judge_key': 'J1', 'text': '꼬리 질문 1',
                 'answer': {'transcript': '텍스트 답변', 'parts': [{'seq': 3, 'transcript': '텍스트 답변'}]}},
                # answer dict가 있지만 전사/녹음이 모두 비어 있는 미답변 턴 -> 반환 턴 및 counts에서 제외돼야 함
                {'id': 't-fu-empty', 'seq': 4, 'question_id': 'q-1-empty', 'question_no': 1, 'kind': 'FOLLOWUP',
                 'judge_key': 'J1', 'text': '미답변 꼬리 질문',
                 'answer': {'transcript': '', 'parts': [{'seq': 4, 'transcript': '   '}]}},
                {'id': 't-legacy', 'seq': 5, 'question_id': 'q-2', 'question_no': 2, 'kind': 'QUESTION',
                 'judge_key': 'J2', 'text': '주 질문 2(구버전 녹음)',
                 'answer': {'transcript': '구버전 답변', 'parts': [{'seq': 5, 'transcript': '구버전 답변', 'audio': meta_legacy}]}},
                {'id': 't-failed', 'seq': 6, 'question_id': 'q-3', 'question_no': 3, 'kind': 'QUESTION',
                 'judge_key': 'J2', 'text': '주 질문 3(실패 녹음)',
                 'answer': {'transcript': '저장 실패 답변', 'parts': [{'seq': 6, 'transcript': '저장 실패 답변', 'audio': meta_failed}]}},
            ],
        }
        # 일부러 어긋난 raw counts를 넣어 to_report_v1이 실제 반환 turns 기준으로 재집계하는지 검증
        raw_report = {
            'scale': 10,
            'duration_sec': 45.0,
            'indicators': {'accuracy': {'avg': 8}},
            'lowest_indicator': 'accuracy',
            'item_table': [],
            'counts': {'questions': 99, 'followups': 99, 'interruptions': 99},
            'end_reason': 'user',
            'questions': [
                {'no': 1, 'question_id': 'q-1', 'judge_key': 'J1', 'item_key': 'ITEM_1', 'scores': {}, 'evidence': []},
                {'no': 2, 'question_id': 'q-2', 'judge_key': 'J2', 'item_key': 'ITEM_1', 'scores': {}, 'evidence': []},
                {'no': 3, 'question_id': 'q-3', 'judge_key': 'J2', 'item_key': 'ITEM_1', 'scores': {}, 'evidence': []},
            ],
        }

        with mock.patch.object(turn_audio, 'load', side_effect=AssertionError('must not download WAV on report build')):
            v1 = evaluation_jobs.to_report_v1('s-288', 'PRACTICE', state, raw_report, 'proj-288')

        self.assertEqual(v1['counts'], {'questions': 3, 'followups': 1, 'interruptions': 1})
        by_turn = {t['turnId']: t for q in v1['questions'] for t in q['turns']}
        self.assertNotIn('t-fu-empty', by_turn)
        self.assertEqual(by_turn['t-main']['audioDurationMs'], 2500)
        self.assertEqual(by_turn['t-intr']['audioDurationMs'], 1250)
        self.assertIsNone(by_turn['t-fu-text']['audioDurationMs'])
        self.assertIsNone(by_turn['t-legacy']['audioDurationMs'])
        self.assertIsNone(by_turn['t-failed']['audioDurationMs'])

    def test_pending_voice_save_has_no_report_duration(self) -> None:
        part = {'seq': 1, 'transcript': 'answer'}
        rounds._prepare_voice_part('r-288', None, part, 't-1', _make_wav(250), {})
        state = {'questions': [{'id': 'q1'}], 'turns': [
            {'id': 't-1', 'seq': 1, 'kind': 'QUESTION', 'question_id': 'q1',
             'answer': {'parts': [part], 'transcript': 'answer'}}]}
        report = {'questions': [{'question_id': 'q1'}]}
        result = evaluation_jobs.to_report_v1('s-288', 'PRACTICE', state, report, 'proj-288')
        self.assertIsNone(result['questions'][0]['turns'][0]['audioDurationMs'])

    def test_truncated_upload_has_no_wav_duration(self) -> None:
        self.assertIsNone(turn_audio.wav_duration_ms(_make_wav(250)[:-2]))

    def test_pause_and_resume_exclude_away_time_from_round_duration(self) -> None:
        round_id = 'r-pause-resume'
        two_hours_ago = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec='seconds')
        state = {
            'kind': 'round',
            'round_id': round_id,
            'round_no': 1,
            'status': 'IN_PROGRESS',
            'started_at': two_hours_ago,
            'ended_at': None,
            'duration_sec': None,
            'questions': [{'id': 'q-1', 'question_text': '질문 1', 'asker': 'J1'}],
            'turns': [{'id': 't-1', 'seq': 1, 'question_id': 'q-1', 'question_no': 1, 'kind': 'QUESTION',
                       'judge_key': 'J1', 'text': '질문 1',
                       'answer': {'transcript': '답변 1', 'parts': [{'seq': 1, 'transcript': '답변 1'}]}}],
        }
        rounds._insert_round(round_id, 'proj-288', None, state)

        # Case 1: 2시간 전 시작했지만 120초 진행 후 일시정지 -> 10초 전 이어하기 -> 종료
        rounds.pause_round(round_id, None, elapsed_sec=120)
        rounds.resume_round(round_id, None, elapsed_sec=120)
        ten_sec_ago = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat(timespec='seconds')
        rounds.update_state(round_id, None, lambda st: st.__setitem__('resumed_at', ten_sec_ago))
        ended = rounds.end_round(round_id, None, duration_sec=None, reason='user', report_runner=lambda *_: None)
        self.assertGreaterEqual(ended['summary']['duration_sec'], 128.0)
        self.assertLess(ended['summary']['duration_sec'], 150.0)

        # Case 2: 일시정지된 상태 그대로 직접 종료(평가) -> 누적 95초만 반영
        round_id_paused = 'r-ended-while-paused'
        rounds._insert_round(round_id_paused, 'proj-288', None, dict(state, round_id=round_id_paused, round_no=2))
        rounds.pause_round(round_id_paused, None, elapsed_sec=95)
        ended_paused = rounds.end_round(round_id_paused, None, duration_sec=None, reason='user',
                                        report_runner=lambda *_: None)
        self.assertEqual(ended_paused['summary']['duration_sec'], 95.0)

    def test_session_turn_handler_passes_active_elapsed_sec_on_end(self) -> None:
        round_id = 'r-ws-elapsed'
        two_hours_ago = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec='seconds')
        state = {
            'kind': 'round',
            'round_id': round_id,
            'round_no': 1,
            'status': 'IN_PROGRESS',
            'started_at': two_hours_ago,
            'ended_at': None,
            'duration_sec': None,
            'questions': [{'id': 'q-1', 'question_text': '질문 1', 'asker': 'J1'}],
            'current_turn_id': 't-2',
            'turns': [{'id': 't-1', 'seq': 1, 'question_id': 'q-1', 'question_no': 1, 'kind': 'QUESTION',
                       'judge_key': 'J1', 'text': '질문 1',
                       'answer': {'transcript': '답변 1', 'parts': [{'seq': 1, 'transcript': '답변 1'}]}},
                      {'id': 't-2', 'seq': 2, 'question_id': 'q-1', 'question_no': 2, 'kind': 'QUESTION',
                       'judge_key': 'J1', 'text': '질문 2'}],
        }
        rounds._insert_round(round_id, 'proj-288', None, state)

        class _FakeTransport:
            def __init__(self):
                self.events = []

            async def send_question(self, question, audio):
                self.events.append(('question.ask', question))

            async def send_event(self, type_, data):
                self.events.append((type_, data))

        transport = _FakeTransport()
        handler = session_turns.TurnLogic(transport)
        handler.round_id = round_id
        handler.project_id = 'proj-288'
        handler.ctx = SessionContext(session_id='s-ws-288', mode='PRACTICE')

        be_registry.link_session(handler.ctx.session_id, round_id, handler.project_id, handler.ctx.mode)

        async def run():
            snap = await handler.on_session_pause(elapsed_sec=120)
            self.assertEqual(snap['elapsedSec'], 120)
            resumed = await handler.on_session_resume(handler.ctx, snap)
            self.assertEqual(resumed['elapsedSec'], 120)
            with mock.patch.object(rounds, 'end_round', wraps=rounds.end_round) as spy_end, \
                    mock.patch.object(handler, '_self_evaluate', new=mock.AsyncMock()):
                # report_runner를 막기 위해 _spawn을 no-op 처리
                with mock.patch.object(rounds, '_spawn'):
                    await handler.on_session_end('USER', elapsed_sec=185)
                spy_end.assert_called_once()
                self.assertEqual(spy_end.call_args.kwargs['duration_sec'], 185.0)

        asyncio.run(run())
        row = rounds.get_round(round_id, None)
        self.assertEqual(row['state']['duration_sec'], 185.0)


if __name__ == '__main__':
    unittest.main()
