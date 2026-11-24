import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from src.ai_eval import jobs, lab_store, proposals

OLD_TOKEN = '2020-01-01T00:00:00.000000+00:00'


class JobTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': str(Path(self.tmp.name) / 'lab.sqlite3')})
        self.env.start()
        for name in ('PTSSAM_ROLE', 'PTSSAM_JOB_QUEUE', 'PTSSAM_JOB_LEASE_SEC'):
            os.environ.pop(name, None)
        self.calls: list[dict] = []
        self.kind = f'test-{self._testMethodName}'
        jobs.register(self.kind, self.calls.append)
        self.store = jobs.JobStore()

    def tearDown(self):
        jobs._registry.pop(self.kind, None)
        self.env.stop()
        self.tmp.cleanup()

    def set_role(self, role, queue=None):
        os.environ['PTSSAM_ROLE'] = role
        if queue:
            os.environ['PTSSAM_JOB_QUEUE'] = queue
        else:
            os.environ.pop('PTSSAM_JOB_QUEUE', None)

    def worker(self, **kwargs):
        return jobs.Worker(store=self.store, queue=kwargs.pop('queue', jobs.DbQueue()), poll=0.01, **kwargs)


class RoleConfigTest(JobTestBase):
    def test_default_is_all_inline(self):
        self.assertEqual((jobs.role(), jobs.queue_kind(), jobs.enabled()), ('all', 'inline', False))

    def test_split_roles_default_to_db_queue_and_reject_inline(self):
        self.set_role('web')
        self.assertEqual(jobs.queue_kind(), 'db')
        self.set_role('worker', 'inline')
        with self.assertRaises(jobs.JobConfigurationError):
            jobs.queue_kind()
        self.set_role('nope')
        with self.assertRaises(jobs.JobConfigurationError):
            jobs.role()


class JobStoreTest(JobTestBase):
    def test_worker_consumes_and_completes(self):
        job_id = jobs.submit(self.kind, {'n': 1}, store=self.store, queue=jobs.DbQueue())
        self.assertEqual(self.store.get(job_id).status, jobs.QUEUED)
        self.assertTrue(self.worker().run_once())
        self.assertEqual(self.calls, [{'n': 1}])
        job = self.store.get(job_id)
        self.assertEqual((job.status, job.attempts, job.error), (jobs.DONE, 1, None))
        self.assertFalse(self.worker().run_once())   # nothing left

    def test_duplicate_delivery_runs_once(self):
        job_id, created = self.store.enqueue(self.kind, {'n': 2}, dedupe_key='same')
        again, created_again = self.store.enqueue(self.kind, {'n': 2}, dedupe_key='same')
        self.assertEqual((again, created, created_again), (job_id, True, False))
        first, second = self.worker(), self.worker()
        self.assertTrue(first.deliver(job_id))
        self.assertFalse(second.deliver(job_id))      # e.g. the same id pushed twice to Redis
        self.assertFalse(first.deliver(job_id))
        self.assertEqual(self.calls, [{'n': 2}])

    def test_concurrent_claims_have_one_winner(self):
        job_id, _ = self.store.enqueue(self.kind, {})
        results, barrier = [], threading.Barrier(4)

        def claim(i):
            barrier.wait()
            results.append(self.store.claim(job_id, f'w{i}', 30))
        threads = [threading.Thread(target=claim, args=(i,)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(result is not None for result in results), 1)

    def test_handler_exception_marks_failed(self):
        jobs.register(self.kind, lambda payload: (_ for _ in ()).throw(RuntimeError('boom')))
        job_id, _ = self.store.enqueue(self.kind, {})
        self.assertTrue(self.worker().run_once())
        job = self.store.get(job_id)
        self.assertEqual(job.status, jobs.FAILED)
        self.assertIn('boom', job.error)

    def test_stale_lease_is_requeued_then_given_up(self):
        dead = []
        jobs.register(self.kind, self.calls.append, on_dead=lambda payload, error: dead.append(error), max_attempts=2)
        job_id, _ = self.store.enqueue(self.kind, {'n': 3})
        self.assertIsNotNone(self.store.claim(job_id, 'crashed-1', 0.01))   # worker dies without finishing
        time.sleep(0.03)
        self.assertEqual(self.worker().recover(), [(job_id, 'requeued')])
        job = self.store.get(job_id)
        self.assertEqual((job.status, job.worker_id, job.attempts), (jobs.QUEUED, None, 1))
        self.assertIsNotNone(self.store.claim(job_id, 'crashed-2', 0.01))
        time.sleep(0.03)
        self.assertEqual(self.worker().recover(), [(job_id, 'failed')])
        self.assertEqual(self.store.get(job_id).status, jobs.FAILED)
        self.assertEqual(len(dead), 1)
        self.assertEqual(self.calls, [])

    def test_heartbeat_keeps_the_lease_and_late_finish_is_rejected(self):
        job_id, _ = self.store.enqueue(self.kind, {})
        self.store.claim(job_id, 'alive', 0.05)
        time.sleep(0.03)
        self.assertTrue(self.store.heartbeat(job_id, 'alive', 30))
        time.sleep(0.03)
        self.assertEqual(self.store.recover_stale(lease=30), [])
        self.assertFalse(self.store.heartbeat(job_id, 'someone-else', 30))
        self.assertFalse(self.store.finish(job_id, 'someone-else'))
        self.assertTrue(self.store.finish(job_id, 'alive'))

    def test_worker_heartbeat_renews_during_a_long_job(self):
        jobs.register(self.kind, lambda payload: time.sleep(0.25))
        job_id, _ = self.store.enqueue(self.kind, {})
        worker = self.worker(lease=0.1)
        runner = threading.Thread(target=worker.run_once)
        runner.start()
        time.sleep(0.18)                            # past the first lease; heartbeats every lease/3
        self.assertEqual(self.store.recover_stale(lease=0.1), [])
        runner.join()
        self.assertEqual(self.store.get(job_id).status, jobs.DONE)


class RedisQueueTest(JobTestBase):
    def setUp(self):
        super().setUp()
        try:
            import fakeredis
        except ImportError:
            self.skipTest('fakeredis not installed (uv run --with fakeredis)')
        self.queue = jobs.RedisQueue(client=fakeredis.FakeRedis(decode_responses=True))

    def test_ids_flow_through_redis_and_duplicates_are_dropped(self):
        job_id = jobs.submit(self.kind, {'n': 4}, store=self.store, queue=self.queue)
        self.queue.push(job_id)                     # duplicate delivery
        self.assertEqual(self.queue.pop(1), job_id)
        worker = self.worker(queue=self.queue)
        self.assertTrue(worker.deliver(job_id))
        self.assertEqual(self.queue.pop(1), job_id)
        self.assertFalse(worker.deliver(job_id))
        self.assertEqual(self.calls, [{'n': 4}])

    def test_lost_message_is_found_by_polling(self):
        job_id, _ = self.store.enqueue(self.kind, {'n': 5})   # never pushed
        self.assertTrue(self.worker(queue=self.queue).run_once(timeout=1))
        self.assertEqual(self.store.get(job_id).status, jobs.DONE)


class ProposalAnalysisJobTest(JobTestBase):
    def setUp(self):
        super().setUp()
        self.runs: list[tuple[str, str]] = []
        self.patch = patch.object(proposals, 'run_analysis', lambda pid, token: self.runs.append((pid, token)))
        self.patch.start()
        self.recovered = proposals._recovered

    def tearDown(self):
        self.patch.stop()
        proposals._recovered = self.recovered
        super().tearDown()

    def proposal(self, token=OLD_TOKEN):
        return lab_store.create_proposal('제안', None, None, token)

    def lab_jobs_exists(self):
        with sqlite3.connect(os.environ['PTSSAM_LAB_DB_PATH']) as db:
            return db.execute("SELECT 1 FROM sqlite_master WHERE name='lab_jobs'").fetchone() is not None

    def test_default_role_runs_in_process_thread_without_job_rows(self):
        pid = self.proposal()
        proposals._start_analysis(pid, OLD_TOKEN)
        deadline = time.monotonic() + 5
        while not self.runs and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.runs, [(pid, OLD_TOKEN)])
        self.assertFalse(self.lab_jobs_exists())

    def test_web_role_enqueues_without_running_then_worker_runs(self):
        self.set_role('web')
        pid = self.proposal()
        proposals._start_analysis(pid, OLD_TOKEN)
        time.sleep(0.05)
        self.assertEqual(self.runs, [])
        queued = self.store.list(status=jobs.QUEUED, kind=proposals.ANALYSIS_JOB)
        self.assertEqual([job.payload for job in queued], [{'project_id': pid, 'token': OLD_TOKEN}])
        self.set_role('worker')
        self.assertTrue(jobs.Worker(store=self.store, queue=jobs.DbQueue(), kinds=(proposals.ANALYSIS_JOB,)).run_once())
        self.assertEqual(self.runs, [(pid, OLD_TOKEN)])
        self.assertEqual(self.store.get(queued[0].id).status, jobs.DONE)

    def test_lost_worker_requeues_with_new_token_then_fails_the_proposal(self):
        self.set_role('worker')
        pid = self.proposal()
        job_id = jobs.submit(proposals.ANALYSIS_JOB, {'project_id': pid, 'token': OLD_TOKEN}, store=self.store)
        tokens = [OLD_TOKEN]
        for attempt in range(jobs.DEFAULT_MAX_ATTEMPTS):
            self.assertIsNotNone(self.store.claim(job_id, f'dead-{attempt}', 0.01))
            time.sleep(0.03)
            outcome = self.store.recover_stale(lease=30)
            row = lab_store.get_proposal(pid, None)
            if attempt < jobs.DEFAULT_MAX_ATTEMPTS - 1:
                self.assertEqual(outcome, [(job_id, 'requeued')])
                new_token = self.store.get(job_id).payload['token']
                self.assertNotIn(new_token, tokens)            # old run is fenced by the token check
                self.assertEqual((row['status'], row['analysis_started_at']), ('ANALYZING', new_token))
                tokens.append(new_token)
        self.assertEqual(outcome, [(job_id, 'failed')])
        self.assertEqual((row['status'], row['error']), ('FAILED', proposals.INTERRUPTED_MESSAGE))
        self.assertEqual(self.runs, [])

    def test_requeue_is_cancelled_when_proposal_was_reanalysed(self):
        self.set_role('worker')
        pid = self.proposal()
        job_id = jobs.submit(proposals.ANALYSIS_JOB, {'project_id': pid, 'token': OLD_TOKEN}, store=self.store)
        self.store.claim(job_id, 'dead', 0.01)
        lab_store.update_proposal(pid, analysis_started_at='newer-run')
        time.sleep(0.03)
        self.assertEqual(self.store.recover_stale(lease=30), [(job_id, 'cancelled')])
        self.assertEqual(lab_store.get_proposal(pid, None)['analysis_started_at'], 'newer-run')

    def test_queue_mode_startup_recovery_spares_live_jobs(self):
        self.set_role('web')
        live = self.proposal()
        orphan = self.proposal()
        fresh = self.proposal(proposals._now())
        jobs.submit(proposals.ANALYSIS_JOB, {'project_id': live, 'token': OLD_TOKEN}, store=self.store)
        proposals._recovered = False
        self.assertEqual(proposals.recover_interrupted_analyses(), 0)      # web never marks anything
        self.assertEqual(lab_store.get_proposal(orphan, None)['status'], 'ANALYZING')
        self.set_role('worker')
        proposals._recovered = False
        self.assertEqual(proposals.recover_interrupted_analyses(), 1)
        status = {pid: lab_store.get_proposal(pid, None)['status'] for pid in (live, orphan, fresh)}
        self.assertEqual(status, {live: 'ANALYZING', orphan: 'FAILED', fresh: 'ANALYZING'})

    def test_default_startup_recovery_unchanged(self):
        pid = self.proposal()
        proposals._recovered = False
        self.assertEqual(proposals.recover_interrupted_analyses(), 1)
        self.assertEqual(lab_store.get_proposal(pid, None)['status'], 'FAILED')
        self.assertFalse(self.lab_jobs_exists())


if __name__ == '__main__':
    unittest.main()
