import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.web_demo import app
from src.ai_eval import dbconn, lab_admin, lab_auth

PASSWORD = 'correct horse battery staple'


class LabAdminTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = self.tmp.name + '/lab.sqlite3'
        self.env = patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': self.db_path, 'PTSSAM_VECTOR_BACKEND': 'sqlite'})
        self.env.start()
        lab_admin.create_user('admin@example.com', 'ADMIN', PASSWORD)
        self.admin, self.user = TestClient(app), TestClient(app)
        self.login(self.admin, 'admin@example.com')
        self.user.post('/api/auth/register', json={'email': 'user@example.com', 'password': PASSWORD})

    def tearDown(self):
        self.admin.close(); self.user.close(); self.env.stop(); self.tmp.cleanup()

    def login(self, client, email, password=PASSWORD):
        return client.post('/api/auth/login', json={'email': email, 'password': password})

    def user_id(self, email):
        users = self.admin.get('/api/admin/users').json()['users']
        return next(u['id'] for u in users if u['email'] == email)

    def test_only_admin_can_use_admin_api(self):
        self.assertEqual(TestClient(app).get('/api/admin/overview').status_code, 401)
        self.assertEqual(self.user.get('/api/admin/users').status_code, 403)
        overview = self.admin.get('/api/admin/overview')
        self.assertEqual(overview.status_code, 200)
        self.assertEqual(overview.json()['users']['by_role'], {'USER': 1, 'REVIEWER': 0, 'ADMIN': 1})
        for path in ('/api/admin/projects', '/api/admin/personas'):
            self.assertEqual(self.admin.get(path).status_code, 200, path)

    def test_create_user_returns_one_time_password_that_logs_in(self):
        created = self.admin.post('/api/admin/users', json={'email': 'Rev@Example.com', 'role': 'REVIEWER'})
        self.assertEqual(created.status_code, 200)
        temp = created.json()['temporary_password']
        self.assertGreaterEqual(len(temp), 12)
        self.assertEqual(self.login(TestClient(app), 'rev@example.com', temp).json()['user']['role'], 'REVIEWER')
        self.assertEqual(self.admin.post('/api/admin/users', json={'email': 'rev@example.com'}).status_code, 409)
        self.assertEqual(self.admin.post('/api/admin/users', json={'email': 'x@y.z', 'role': 'ROOT'}).status_code, 422)

    def test_role_change_and_deactivation_revoke_sessions(self):
        uid = self.user_id('user@example.com')
        self.assertEqual(self.admin.patch(f'/api/admin/users/{uid}', json={'role': 'ADMIN'}).status_code, 200)
        self.assertIsNone(self.user.get('/api/auth/me').json()['user'])  # old session revoked
        self.login(self.user, 'user@example.com')
        self.assertEqual(self.user.get('/api/admin/users').status_code, 200)
        self.assertEqual(self.admin.patch(f'/api/admin/users/{uid}', json={'is_active': False}).status_code, 200)
        self.assertIsNone(self.user.get('/api/auth/me').json()['user'])
        denied = self.login(self.user, 'user@example.com')
        self.assertEqual(denied.status_code, 403)

    def test_guards_self_and_last_admin(self):
        me = self.user_id('admin@example.com')
        self.assertEqual(self.admin.patch(f'/api/admin/users/{me}', json={'role': 'USER'}).status_code, 409)
        uid = self.user_id('user@example.com')
        self.admin.patch(f'/api/admin/users/{uid}', json={'role': 'ADMIN'})
        other = TestClient(app); self.login(other, 'user@example.com')
        # Two admins: demoting one is fine, but the last remaining admin cannot be demoted.
        self.assertEqual(other.patch(f'/api/admin/users/{me}', json={'role': 'USER'}).status_code, 200)
        self.login(self.admin, 'admin@example.com')
        self.assertEqual(self.admin.get('/api/admin/users').status_code, 403)
        self.assertEqual(other.patch(f'/api/admin/users/{uid}', json={'role': 'USER'}).status_code, 409)

    def test_reset_password(self):
        uid = self.user_id('user@example.com')
        temp = self.admin.post(f'/api/admin/users/{uid}/reset-password').json()['temporary_password']
        self.assertIsNone(self.user.get('/api/auth/me').json()['user'])
        self.assertEqual(self.login(TestClient(app), 'user@example.com', PASSWORD).status_code, 401)
        self.assertEqual(self.login(TestClient(app), 'user@example.com', temp).status_code, 200)


@unittest.skipIf(dbconn.is_postgres(), 'SQLite 전용: CHECK 제약을 바꾸려고 테이블을 다시 만드는 경로(PostgreSQL은 ALTER 로 처리)')
class UserTableMigrationTest(unittest.TestCase):
    def test_two_role_table_is_rebuilt_without_losing_users_or_sessions(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': tmp + '/lab.sqlite3'}):
            db = sqlite3.connect(tmp + '/lab.sqlite3')
            db.executescript("""CREATE TABLE lab_users(id TEXT PRIMARY KEY,email TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, role TEXT NOT NULL DEFAULT 'USER' CHECK(role IN ('USER','ADMIN')));
                CREATE TABLE lab_auth_sessions(token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL REFERENCES lab_users(id) ON DELETE CASCADE,expires_at INTEGER NOT NULL);
                INSERT INTO lab_users(id,email,password_hash,role) VALUES('u1','a@b.c','x','ADMIN');
                INSERT INTO lab_auth_sessions VALUES('t','u1',9999999999);""")
            db.commit(); db.close()
            with lab_auth._db() as db:
                self.assertEqual(dict(db.execute('SELECT email, role, is_active FROM lab_users').fetchone()),
                                 {'email': 'a@b.c', 'role': 'ADMIN', 'is_active': 1})
                self.assertEqual(db.execute('SELECT COUNT(*) FROM lab_auth_sessions').fetchone()[0], 1)
                db.execute("UPDATE lab_users SET role='REVIEWER' WHERE id='u1'")


if __name__ == '__main__':
    unittest.main()
