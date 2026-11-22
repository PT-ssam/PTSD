import os
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from src.web_demo import app
from src.ai_eval import lab_store
from src.ai_eval.lab_auth import current_user

class LabAuthTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH':self.tmp.name+'/lab.sqlite3'})
        self.env.start()
        self.a=TestClient(app)
        self.b=TestClient(app)
    def tearDown(self):
        self.a.close(); self.b.close(); self.env.stop(); self.tmp.cleanup()
    def register(self,client,email):
        return client.post('/api/auth/register',json={'email':email,'password':'correct horse battery staple'})
    def test_isolation_and_revocation(self):
        self.assertEqual(self.a.get('/api/lab/projects').status_code,401)
        self.assertEqual(self.register(self.a,'one@example.com').status_code,200)
        self.assertEqual(self.register(self.b,'two@example.com').status_code,200)
        created=self.a.post('/api/lab/projects',json={'title':'Private'})
        self.assertEqual(created.status_code,200)
        project_id=created.json()['project']['id']
        self.assertEqual(self.b.get('/api/lab/projects').json()['projects'],[])
        self.assertEqual(self.b.patch('/api/lab/projects/'+project_id,json={'title':'Stolen'}).status_code,404)
        self.assertEqual(self.b.get('/api/lab/projects/'+project_id+'/sessions').status_code,404)
        user=self.a.get('/api/auth/me').json()['user']['id']
        token=current_user.set(user)
        try: lab_store.save_session('private-session',{'project_id':project_id,'questions':[],'history':[],'ended':True,'index':None})
        finally: current_user.reset(token)
        self.assertEqual(self.b.get('/api/lab/session/private-session').status_code,404)
        self.assertEqual(self.b.get('/api/lab/session/private-session/report').status_code,404)
        self.assertEqual(self.a.get('/api/lab/session/private-session').status_code,200)
        self.assertEqual(self.a.post('/api/auth/logout').status_code,200)
        self.assertEqual(self.a.get('/api/lab/projects').status_code,401)
    def test_origin_rejected_and_password_hash(self):
        self.assertEqual(self.register(self.a,'one@example.com').status_code,200)
        self.assertEqual(self.a.post('/api/lab/projects',json={'title':'x'},headers={'Origin':'https://evil.example'}).status_code,403)
        with lab_store._connect() as db:
            row=db.execute('SELECT password_hash FROM lab_users').fetchone()
        self.assertNotIn('correct horse',row[0])
        self.assertEqual(self.b.post('/api/auth/login',json={'email':'one@example.com','password':'wrong password value'}).status_code,401)
