import json

from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.ai_eval.document_jobs import InternalAuthError, internal_auth_error_handler
from src.file_jobs.api import router
from src.file_jobs.keys import document_key, retry_document_key, valid_document_key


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

    # 수동 재파싱은 같은 원본을 쓰면서 손상된 이전 결과를 덮거나 재사용하지 않는다.
    job_id = '33333333-3333-4333-8333-333333333333'
    retry_key = retry_document_key('42', '7', request['storageKey'], job_id)
    objects[key] = b'{'
    retry = {**request, 'jobId': job_id, 'docJsonKey': retry_key}
    retry_dir = tmp_path / 'retry'
    retry_dir.mkdir()
    assert worker.process(worker.PARSE, retry, retry_dir) == retry_key
    assert objects[key] == b'{'
    assert json.loads(objects[retry_key])['text'] == 'new'
    assert valid_document_key('42', '7', retry_key)
    assert not valid_document_key('42', '8', retry_key)
    embedding = worker.process(worker.EMBED, {**retry, 'jobId': 'retry-embedding'}, retry_dir)
    assert embedding == retry_key.removesuffix('parsed/doc.json') + 'embeddings/retry-embedding.json'
    assert json.loads(objects[embedding])['text'] == 'new'


def test_parsing_only_accepts_retry_key_for_current_job(monkeypatch):
    """같은 작업의 재전송 본문을 보존하고 다른 작업의 산출물 키는 거절한다."""
    from src.file_jobs import store

    monkeypatch.setenv('DOCUMENT_JOB_DISPATCH_TOKEN', 'test-token')
    accepted = []

    def enqueue(kind, request):
        accepted.append(request)
        return {'request': json.dumps(request), 'job_id': request['jobId'], 'status': 'QUEUED', 'attempts': '0'}, False, False

    monkeypatch.setattr(store, 'enqueue', enqueue)
    app = FastAPI()
    app.include_router(router)
    job_id = '33333333-3333-4333-8333-333333333333'
    request = {'jobId': job_id, 'projectId': '42', 'fileId': '7', 'fileType': 'RFP',
               'storageKey': 'projects/42/files/7/source.pdf'}
    retry = retry_document_key('42', '7', request['storageKey'], job_id)
    with TestClient(app, headers={'Authorization': 'Bearer test-token'}) as client:
        uri = '/internal/file-parsing-jobs'
        assert client.post(uri, json=request).status_code == 202
        assert 'docJsonKey' not in accepted[0]
        assert accepted[0]['originalName'] is None
        assert client.post(uri, json={**request, 'docJsonKey': retry}).status_code == 202
        assert client.post(uri, json={**request, 'docJsonKey': retry}).status_code == 202
        wrong_key = retry.replace(job_id, '44444444-4444-4444-8444-444444444444')
        assert client.post(uri, json={**request, 'docJsonKey': wrong_key}).json()['error']['code'] == 'INVALID_DOC_KEY'
        assert accepted[1] == accepted[2]
        assert len(accepted) == 3


def test_storage_capability_is_authenticated_and_uses_the_embedding_route_prefix(monkeypatch):
    monkeypatch.setenv('DOCUMENT_JOB_DISPATCH_TOKEN', 'test-token')
    app = FastAPI()
    app.add_exception_handler(InternalAuthError, internal_auth_error_handler)
    app.include_router(router)
    path = '/internal/file-embedding-jobs/storage-capability'
    with TestClient(app) as client:
        assert client.get(path).status_code == 401
        assert client.get(path, headers={'Authorization': 'Bearer test-token'}).status_code == 204


def test_v3_embedding_writes_parts_before_manifest(monkeypatch, tmp_path):
    """FILE_EMBEDDING_ARTIFACT=v3: part 파일을 모두 쓴 뒤 manifest 를 manifest 키에 쓴다."""
    monkeypatch.setenv('FILE_JOBS_REDIS_URL', 'redis://127.0.0.1:6379/15')
    monkeypatch.setenv('FILE_EMBEDDING_ARTIFACT', 'v3')
    from src.file_jobs import embedding, worker

    doc_key = 'projects/42/files/7/file-jobs/v1/parsed/doc.json'
    objects = {doc_key: b'{"schema":"ptssam.parse/v1"}'}
    order = []

    class Storage:
        def get_bytes(self, key):
            return objects.get(key)

        def put_if_absent(self, key, data, mime):
            order.append(key)
            objects[key] = data
            return True

    chunks = [{'chunkId': f'7:e{i}#0', 'text': f'원문 {i}', 'sectionPath': [], 'sourceRefs': [],
               'contentSha256': 'a' * 64, 'vector': [0.5] * 1024} for i in range(3)]
    result = {'schema': embedding.LEGACY_SCHEMA, 'projectId': '42', 'fileId': '7', 'sourceSha256': 'b' * 64,
              'model': 'BAAI/bge-m3', 'dimensions': 1024, 'chunks': chunks}
    monkeypatch.setattr(worker, 'S3Storage', Storage)
    monkeypatch.setattr(embedding, 'PART_CHUNKS', 2)
    monkeypatch.setattr('src.file_jobs.embedding.embed_document', lambda doc, **kwargs: result)

    artifact = worker.process(worker.EMBED, {'projectId': '42', 'fileId': '7', 'jobId': 'job-1',
                                             'docJsonKey': doc_key}, tmp_path)
    assert artifact == 'projects/42/files/7/file-jobs/v1/embeddings/job-1.json'
    base = artifact.removesuffix('.json')
    assert order == [f'{base}/part-0000.json', f'{base}/part-0001.json', artifact]
    manifest = json.loads(objects[artifact])
    assert (manifest['schema'], manifest['chunkCount'], [p['count'] for p in manifest['parts']]) == \
        ('ptssam.embedding/v3', 3, [2, 1])


def test_default_embedding_artifact_is_single_v2_json(monkeypatch, tmp_path):
    monkeypatch.setenv('FILE_JOBS_REDIS_URL', 'redis://127.0.0.1:6379/15')
    monkeypatch.delenv('FILE_EMBEDDING_ARTIFACT', raising=False)
    from src.file_jobs import worker

    doc_key = 'projects/42/files/7/file-jobs/v1/parsed/doc.json'
    objects = {doc_key: b'{"schema":"ptssam.parse/v1"}'}

    class Storage:
        def get_bytes(self, key):
            return objects.get(key)

        def put_if_absent(self, key, data, mime):
            objects[key] = data
            return True

    monkeypatch.setattr(worker, 'S3Storage', Storage)
    monkeypatch.setattr('src.file_jobs.embedding.embed_document',
                        lambda doc, **kwargs: {'schema': 'ptssam.embedding/v2', 'chunks': []})
    artifact = worker.process(worker.EMBED, {'projectId': '42', 'fileId': '7', 'jobId': 'job-2',
                                             'docJsonKey': doc_key}, tmp_path)
    assert set(objects) == {doc_key, artifact}
    assert json.loads(objects[artifact])['schema'] == 'ptssam.embedding/v2'
