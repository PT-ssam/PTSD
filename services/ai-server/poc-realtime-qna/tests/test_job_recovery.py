"""서버 시작 때 미완료 작업 복구: 작업 기록 저장소(BE)에 닿지 못해도 시작을 막지 않고 뒤에서 다시 시도한다."""
import unittest
from unittest.mock import patch

from src import service_app


class JobRecoveryRetryTest(unittest.TestCase):
    def test_retries_until_the_store_answers(self):
        calls = {'draft': 0, 'persona': 0}

        def draft():
            calls['draft'] += 1
            if calls['draft'] < 3:
                raise RuntimeError('BE not ready')

        def persona():
            calls['persona'] += 1

        with patch.object(service_app, 'recover_draft_jobs', draft, create=True), \
                patch.object(service_app, 'recover_persona_jobs', persona, create=True), \
                patch('time.sleep') as sleep:
            self.assertTrue(service_app._recover_jobs_with_retry(attempts=5))
        self.assertEqual((calls['draft'], calls['persona']), (3, 1))
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [5.0, 10.0])

    def test_gives_up_without_raising(self):
        def broken():
            raise RuntimeError('BE down')

        with patch.object(service_app, 'recover_draft_jobs', broken, create=True), \
                patch.object(service_app, 'recover_persona_jobs', broken, create=True), patch('time.sleep'):
            self.assertFalse(service_app._recover_jobs_with_retry(attempts=3))


if __name__ == '__main__':
    unittest.main()
