import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval.document_jobs import InternalAuthError, internal_auth_error_handler
from src.file_jobs.api import router
from src.file_jobs.keys import document_key, valid_document_key


def test_reused_ids_do_not_reuse_old_artifacts(monkeypatch, tmp_path):
    monkeypatch.setenv('FILE_JOBS_REDIS_URL', 'redis://127.0.0.1:6379/15')
    from src.file_jobs import worker

    old = 'dev/2026.11.25/projects/42/files/7/11111111-1111-4111-8111-111111111111'
    new = 'dev/2026.11.25/projects/42/files/7/22222222-2222-4222-8222-222222222222'
    previous_key = old + '/file-jobs/v1/parsed/doc.json'
    objects = {previous_key: b'{"schema":"ptssam.parse/v1","text":"old"}'}

    class Storage:
        def get_bytes(self, key):
            return objects.get(key)

        def download(self, key, destination, *, max_bytes):
            assert key == new + '/source.pdf'
            destination.write_text('new')

        def put_if_absent(self, key, data, mime):
            assert key not in objects
            objects[key] = data
            return True

    def parse(source, target, **kwargs):
        assets = target / 'assets'
        assets.mkdir(parents=True)
        (assets / '1.png').write_bytes(b'new image')
        doc = target / 'doc.json'
        doc.write_text(json.dumps({'schema': 'ptssam.parse/v1', 'text': source.read_text()}))
        return doc

    monkeypatch.setattr(worker, 'S3Storage', Storage)
    monkeypatch.setattr(worker, 'parse_file', parse)
    monkeypatch.setattr('src.file_jobs.enrich.enrich_document', lambda doc: None)
    monkeypatch.setattr('src.file_jobs.embedding.embed_document', lambda doc, **kwargs: {'text': doc['text']})
    request = {'projectId': '42', 'fileId': '7', 'storageKey': new + '/source.pdf'}
    key = worker.process(worker.PARSE, request, tmp_path)
    assert key == new + '/file-jobs/v1/parsed/doc.json'
    assert json.loads(objects[key])['text'] == 'new'
    assert json.loads(objects[previous_key])['text'] == 'old'
    assert objects[new + '/file-jobs/v1/parsed/assets/1.png'] == b'new image'

    embedding = worker.process(worker.EMBED, {'projectId': '42', 'fileId': '7', 'jobId': 'new-job',
                                              'docJsonKey': key}, tmp_path)
    assert embedding == new + '/file-jobs/v1/embeddings/new-job.json'
    assert json.loads(objects[embedding])['text'] == 'new'
    assert valid_document_key('42', '7', key)
    assert not valid_document_key('42', '8', key)
    assert not valid_document_key('42', '7', '../' + key)
    assert document_key('42', '7', 'projects/42/legacy-hash.pdf') == 'projects/42/files/7/file-jobs/v1/parsed/doc.json'


def test_storage_capability_is_authenticated_and_uses_the_embedding_route_prefix(monkeypatch):
    monkeypatch.setenv('DOCUMENT_JOB_DISPATCH_TOKEN', 'test-token')
    app = FastAPI()
    app.add_exception_handler(InternalAuthError, internal_auth_error_handler)
    app.include_router(router)
    path = '/internal/file-embedding-jobs/storage-capability'
    with TestClient(app) as client:
        assert client.get(path).status_code == 401
        assert client.get(path, headers={'Authorization': 'Bearer test-token'}).status_code == 204
