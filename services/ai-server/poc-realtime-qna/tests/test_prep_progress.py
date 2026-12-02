"""Preparation telemetry, with optional loopback Redis integration."""
import multiprocessing
import os
import socket
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import Mock, call, patch

from src.ai_eval import be_jobs, prep_progress as prep
from tests.test_be_jobs import BeJobsBase, persona_request


class ProgressTest(unittest.TestCase):
    def test_draft_uses_polled_rows_and_only_the_draft_id(self):
        rows = [{'status': 'ANALYZING', 'progress': v} for v in (None, 0, 0, 1, 44, 44, 43, 49, 50)]
        rows.append({'status': 'READY', 'progress': 100})
        with patch.object(be_jobs.lab_store, 'get_proposal', side_effect=rows + rows) as read, \
                patch.object(be_jobs, '_sleep'), patch.object(be_jobs, '_ready_analysis', return_value={}), \
                patch.object(prep, 'publish') as publish:
            be_jobs._wait_ready('project', 'draft-id')
            be_jobs._wait_ready('project')
        self.assertEqual(read.call_args_list, [call('project', None)] * (2 * len(rows)))
        self.assertEqual(publish.call_args_list, [call('draft-raw:draft-id', n) for n in (0, 1, 44, 49, 50, 99)])

    def test_average_transitions_and_buckets(self):
        tracker = prep.QuestionProgress('job', 2, 2)
        with patch.object(prep, 'publish') as publish:
            tracker.update(0, 20)
            tracker.update(1, 20)
            tracker.update(0, 60)
            for n in range(61, 76):
                tracker.update(0, n)
            tracker.update(0, 60)
            tracker.update(0, 80)
        self.assertEqual(publish.call_args_list, [call('question:job:2', n) for n in (10, 20, 40, 45, 50)])

    def test_slow_writer_bounds_backlog_and_coalesces_updates(self):
        writer = prep._Writer()
        writer.capacity = 3
        started, release = Event(), Event()
        client = Mock()
        def slow(*args):
            started.set()
            release.wait(5)
        client.eval.side_effect = slow
        with patch.object(prep, '_client', return_value=client):
            writer.offer('url', 'inflight', 10)
            self.assertTrue(started.wait(1))
            thread = writer.thread
            try:
                for n in (10, 9, 10):
                    writer.offer('url', 'inflight', n)
                self.assertFalse(writer.pending)
                for i in range(50):
                    writer.offer('url', str(i), 1)
                for n in range(2, 100):
                    writer.offer('url', '49', n)
                self.assertEqual(len(writer.pending), 3)
                self.assertEqual(client.eval.call_count, 1)
            finally:
                release.set()
            thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual([(c.args[2], c.args[3]) for c in client.eval.call_args_list],
                         [(prep.PREFIX + k, n) for k, n in [('inflight', 10), ('47', 1), ('48', 1), ('49', 99)]])
        client.close.assert_called_once()

    def test_socket_timeout_and_cooldown_coalesce_to_latest(self):
        from redis.exceptions import TimeoutError as RedisTimeout
        writer = prep._Writer()
        writer.cooldown = 0.15
        # The TCP listener accepts connections into its backlog but never replies.
        with socket.socket() as server:
            server.bind(('127.0.0.1', 0))
            server.listen()
            url = f'redis://127.0.0.1:{server.getsockname()[1]}/0'
            client = prep._client(url)
            actual_eval = client.eval
            starts, timeouts, values = [], [], []
            started = Event()
            def record(*args):
                starts.append(time.monotonic())
                values.append(args[-1])
                started.set()
                try:
                    return actual_eval(*args)
                except RedisTimeout:
                    timeouts.append(time.monotonic())
                    raise
            with patch.object(prep, '_client', return_value=client), patch.object(client, 'eval', side_effect=record):
                writer.offer(url, 'question:a:1', 20)
                self.assertTrue(started.wait(1))
                thread = writer.thread
                for n in range(21, 100):
                    writer.offer(url, 'question:a:1', n)
                thread.join(4)
            self.assertFalse(thread.is_alive())
            self.assertEqual(values, [20, 99, 99])
            self.assertEqual(len(timeouts), 3)
            self.assertGreaterEqual(starts[1] - timeouts[0], writer.cooldown)
            self.assertGreaterEqual(timeouts[0] - starts[0], 0.15)

    @unittest.skipUnless(hasattr(os, 'fork'), 'requires fork')
    def test_fork_discards_parent_lock_and_pending_updates(self):
        def in_child():
            client = Mock()
            done = Event()
            client.close.side_effect = done.set
            with patch.object(prep, '_client', return_value=client):
                prep._writer.offer('url', 'child', 60)
                if not done.wait(1):
                    raise RuntimeError('child writer stalled')
                client.eval.assert_called_once_with(prep.MAX_SCRIPT, 1, prep.PREFIX + 'child', 60)
        process = multiprocessing.get_context('fork').Process(target=in_child)
        with prep._writer.lock:
            process.start()
            process.join(3)
        if process.is_alive():
            process.kill()
            process.join()
        self.assertEqual(process.exitcode, 0)

    @unittest.skipUnless(os.getenv('TEST_PREP_REDIS_URL'), 'requires disposable local Redis DB 0')
    def test_atomic_max_expiry_and_attempt_isolation(self):
        url = os.environ['TEST_PREP_REDIS_URL']
        client = prep._client(url)
        key = f'question:{uuid.uuid4()}'
        with patch.dict(os.environ, PTSSAM_PREP_REDIS_URL=url), ThreadPoolExecutor(8) as executor:
            list(executor.map(lambda n: prep.publish(key + ':1', n), [99, *range(96)]))
            prep.publish(key + ':2', 20)
        deadline = time.monotonic() + 3
        while client.get(prep.PREFIX + key + ':2') != b'20' and time.monotonic() < deadline:
            time.sleep(0.01)
        self.addCleanup(client.close)
        self.assertEqual(client.mget(prep.PREFIX + key + ':1', prep.PREFIX + key + ':2'), [b'99', b'20'])
        self.assertIn(client.ttl(prep.PREFIX + key + ':1'), range(86395, 86401))


class ProgressJobTest(BeJobsBase):
    def test_redis_outage_preserves_result_and_callback(self):
        self.analyzed_project()
        writer = prep._Writer()
        writer.cooldown = 0.01
        started, release, expired = Event(), Event(), Event()
        client = Mock()
        def stalled(*args):
            started.set()
            if not release.wait(5):
                expired.set()
            raise TimeoutError
        client.eval.side_effect = stalled
        req = persona_request()
        with patch.dict(os.environ, PTSSAM_PREP_REDIS_URL='redis://localhost:1/0'), \
                patch.object(prep, '_writer', writer), patch.object(prep, '_client', return_value=client):
            prep.publish('draft:stalled', 40)
            self.assertTrue(started.wait(1))
            thread = writer.thread
            try:
                self.client.post('/internal/persona-generation-jobs', json=req)
                self.assertEqual(self.callbacks('/result')[-1][1]['status'], 'SUCCEEDED')
                self.assertEqual(be_jobs._persona_row(req['jobId'], 1)['status'], 'SUCCEEDED')
                self.assertEqual(client.eval.call_count, 1)
                self.assertFalse(expired.is_set())
            finally:
                release.set()
                thread.join(2)

    def test_failed_attempt_then_committed_success(self):
        req = persona_request()
        req['personas'] = [{**req['personas'][0], 'specialty': 'custom'}]
        events = []
        def record(key, percent):
            if percent == 99:
                row = be_jobs._persona_row(req['jobId'], 2)
                self.assertEqual(row['status'], 'SUCCEEDED')
                self.assertTrue(row['result_json'])
            events.append((key, percent))
        with patch.object(prep, 'publish', side_effect=record):
            self.client.post('/internal/persona-generation-jobs', json=req)
            self.assertEqual(self.callbacks('/result')[-1][1]['status'], 'FAILED')
            self.analyzed_project()
            self.client.post('/internal/persona-generation-jobs', json={**req, 'attemptNo': 2})
        self.assertEqual(self.callbacks('/result')[-1][1]['status'], 'SUCCEEDED')
        key = f"question:{req['jobId']}:2"
        self.assertTrue(all(k == key for k, _ in events))
        values = [n for _, n in events]
        self.assertEqual(values, sorted(set(values)))
        self.assertTrue({20, 60, 75, 80, 95, 99}.issubset(values), values)
