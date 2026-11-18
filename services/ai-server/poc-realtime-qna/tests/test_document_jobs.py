"""BE → AI 문서 분석 작업(/internal/document-jobs) 수락 테스트.

S3 는 moto, BE 콜백은 httpx.MockTransport, 임베딩은 가짜 provider 로 바꾼다. 실제 자격증명 · 모델은 쓰지 않는다.
"""
from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import struct
import zipfile
import zlib

import boto3
import httpx
import pytest
from fastapi.testclient import TestClient
from moto import mock_aws

from src.ai_eval import doc_elements, document_jobs
from src.ai_eval.embeddings import EmbeddedText, normalize_vector
from src.ai_eval.object_storage import S3Storage

BUCKET = 'ptssam-test-bucket'
TOKEN = 'test-internal-token-for-unit-tests'
PROJECT = 'proj-1'
AUTH = {'X-Internal-Token': TOKEN}


# ---------------------------------------------------------------------------
# 작은 실제 형식 파일(PDF · MD · DOCX · TXT · PPTX)을 테스트 안에서 만든다

def _png() -> bytes:
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'\x00\xff\x00\x00')) + chunk(b'IEND', b''))


def _pdf(lines: list[str]) -> bytes:
    text = ' '.join(f'({line}) Tj 0 -16 Td' for line in lines)
    stream = f'BT /F1 12 Tf 72 720 Td {text} ET'.encode()
    objects = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
               b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R '
               b'/Resources << /Font << /F1 5 0 R >> >> >>',
               b'<< /Length %d >>\nstream\n' % len(stream) + stream + b'\nendstream',
               b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    out, offsets = io.BytesIO(), []
    out.write(b'%PDF-1.4\n')
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(b'%d 0 obj\n' % number + body + b'\nendobj\n')
    xref = out.tell()
    out.write(b'xref\n0 %d\n0000000000 65535 f \n' % (len(objects) + 1))
    for offset in offsets:
        out.write(b'%010d 00000 n \n' % offset)
    out.write(b'trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objects) + 1, xref))
    return out.getvalue()


_W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
_A = 'http://schemas.openxmlformats.org/drawingml/2006/main'
_R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
_P = 'http://schemas.openxmlformats.org/presentationml/2006/main'
_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'


def _docx() -> bytes:
    document = f'''<w:document xmlns:w="{_W}" xmlns:a="{_A}" xmlns:r="{_R}"><w:body>
<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>1. 사업 개요</w:t></w:r></w:p>
<w:p><w:r><w:t>본 제안은 스마트공장 데이터 플랫폼을 구축한다.</w:t></w:r></w:p>
<w:p></w:p>
<w:tbl><w:tr><w:tc><w:p><w:r><w:t>항목</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>배점</w:t></w:r></w:p></w:tc></w:tr>
<w:tr><w:tc><w:p><w:r><w:t>기술성</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>40</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
<w:p><w:r><w:drawing><a:graphic><a:graphicData><a:blip r:embed="rId5"/></a:graphicData></a:graphic></w:drawing></w:r></w:p>
<w:p><w:r><w:t>그림 1. 시스템 구성도</w:t></w:r></w:p>
</w:body></w:document>'''
    rels = f'''<Relationships xmlns="{_REL}"><Relationship Id="rId5" Type="image" Target="media/image1.png"/></Relationships>'''
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('word/document.xml', document)
        archive.writestr('word/_rels/document.xml.rels', rels)
        archive.writestr('word/media/image1.png', _png())
    return buffer.getvalue()


def _pptx() -> bytes:
    presentation = f'<p:presentation xmlns:p="{_P}" xmlns:r="{_R}"><p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst></p:presentation>'
    slide = f'''<p:sld xmlns:p="{_P}" xmlns:a="{_A}" xmlns:r="{_R}"><p:cSld><p:spTree>
<p:sp><p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr><p:txBody><a:p><a:r><a:t>추진 일정</a:t></a:r></a:p></p:txBody></p:sp>
<p:sp><p:txBody><a:p><a:r><a:t>1단계 설계 2개월, 2단계 구축 4개월</a:t></a:r></a:p></p:txBody></p:sp>
<p:pic><p:blipFill><a:blip r:embed="rId2"/></p:blipFill></p:pic>
</p:spTree></p:cSld></p:sld>'''
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr('ppt/presentation.xml', presentation)
        archive.writestr('ppt/_rels/presentation.xml.rels',
                         f'<Relationships xmlns="{_REL}"><Relationship Id="rId1" Type="slide" Target="slides/slide1.xml"/></Relationships>')
        archive.writestr('ppt/slides/slide1.xml', slide)
        archive.writestr('ppt/slides/_rels/slide1.xml.rels',
                         f'<Relationships xmlns="{_REL}"><Relationship Id="rId2" Type="image" Target="../media/chart.png"/></Relationships>')
        archive.writestr('ppt/media/chart.png', _png())
    return buffer.getvalue()


FIXTURES = {   # fileId: (fileType, 확장자, 내용)
    'rfp-a': ('RFP', 'pdf', _pdf(['Evaluation criteria: technical 40 points', 'Schedule: 6 months'])),
    'rfp-b': ('RFP', 'md', '# 과업 범위\n\n데이터 수집 체계를 구축한다.\n\n# 평가\n\n기술성 40점, 사업성 30점'.encode()),
    'prop-1': ('PROPOSAL', 'docx', _docx()),
    'add-1': ('ADDITIONAL', 'txt', '회사 소개서입니다.\n\n주요 실적: 스마트공장 12건'.encode()),
    'add-2': ('ADDITIONAL', 'pptx', _pptx()),
}


def _source_key(file_id: str, ext: str) -> str:
    return f'projects/{PROJECT}/files/{file_id}/source.{ext}'


def _files(ids=FIXTURES) -> list[dict]:
    return [{'fileId': fid, 'fileType': FIXTURES[fid][0], 'storageKey': _source_key(fid, FIXTURES[fid][1])}
            for fid in ids]


class FakeProvider:
    model_id = 'fake-embedding'
    dimensions = 8

    def __init__(self):
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        rows = []
        for text in texts:
            digest = hashlib.sha256(text.encode()).digest()
            vector = normalize_vector([b + 1 for b in digest[:8]])
            rows.append(EmbeddedText(vector, self.model_id, self.dimensions, hashlib.sha256(text.encode()).hexdigest()))
        return rows


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name, value in {
        'PTSSAM_INTERNAL_TOKEN': TOKEN, 'PTSSAM_S3_BUCKET': BUCKET, 'PTSSAM_S3_REGION': 'us-east-1',
        'AWS_ACCESS_KEY_ID': 'testing', 'AWS_SECRET_ACCESS_KEY': 'testing', 'AWS_SESSION_TOKEN': 'testing',
        'PTSSAM_JOB_DB_PATH': str(tmp_path / 'jobs.sqlite3'), 'PTSSAM_VECTOR_BACKEND': 'sqlite',
        'PTSSAM_VECTOR_DB_PATH': str(tmp_path / 'vectors.sqlite3'), 'PTSSAM_LAB_DB_PATH': str(tmp_path / 'lab.sqlite3'),
        'PTSSAM_BE_BASE_URL': 'http://be.test', 'PTSSAM_CALLBACK_BACKOFF_SEC': '0.01',
        'PTSSAM_CALLBACK_MAX_ATTEMPTS': '3',
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv('PTSSAM_S3_ENDPOINT_URL', raising=False)
    monkeypatch.delenv('PTSSAM_BE_CALLBACK_TOKEN', raising=False)
    provider = FakeProvider()
    monkeypatch.setattr(document_jobs, 'embedding_provider_factory', lambda: provider)

    callbacks: list[httpx.Request] = []
    responses: list[int] = []      # 비어 있으면 200

    def handler(request: httpx.Request) -> httpx.Response:
        callbacks.append(request)
        return httpx.Response(responses.pop(0) if responses else 200, json={})

    monkeypatch.setattr(document_jobs, 'callback_transport', httpx.MockTransport(handler))

    puts: list[str] = []
    original_put = S3Storage.put_bytes

    def recording_put(self, key, data, content_type):
        puts.append(key)
        return original_put(self, key, data, content_type)

    monkeypatch.setattr(S3Storage, 'put_bytes', recording_put)
    with mock_aws():
        s3 = boto3.client('s3', region_name='us-east-1')
        s3.create_bucket(Bucket=BUCKET)
        for fid, (_, ext, body) in FIXTURES.items():
            s3.put_object(Bucket=BUCKET, Key=_source_key(fid, ext), Body=body)
        from src.service_app import app
        with TestClient(app) as client:
            yield {'client': client, 's3': s3, 'callbacks': callbacks, 'responses': responses, 'puts': puts,
                   'provider': provider, 'tmp': tmp_path}
            document_jobs.runner.wait_idle(10)


def _submit(client, job_id='job-1', files=None, headers=AUTH):
    return client.post('/internal/document-jobs', headers=headers,
                       json={'jobId': job_id, 'projectId': PROJECT, 'files': files if files is not None else _files()})


def _done(env, job_id):
    assert document_jobs.runner.wait_idle(20)
    return env['client'].get(f'/internal/document-jobs/{job_id}', headers=AUTH).json()


# ---------------------------------------------------------------------------

def test_accepts_five_files_uploads_parsed_outputs_and_calls_back_once(env):
    client, s3 = env['client'], env['s3']
    response = _submit(client)
    assert response.status_code == 202
    assert response.json()['status'] == 'QUEUED' and response.json()['duplicate'] is False

    job = _done(env, 'job-1')
    assert job['status'] == 'SUCCEEDED', job
    assert job['error'] is None
    assert [f['status'] for f in job['files']] == ['SUCCEEDED'] * 5
    assert job['callback']['status'] == 'SENT'

    keys = {item['Key'] for item in s3.list_objects_v2(Bucket=BUCKET, Prefix=f'projects/{PROJECT}/')['Contents']}
    for fid in FIXTURES:
        prefix = f'projects/{PROJECT}/files/{fid}/parsed/'
        assert prefix + 'doc.json' in keys
        file_puts = [key for key in env['puts'] if key.startswith(prefix)]
        assert file_puts[-1] == prefix + 'doc.json', file_puts      # doc.json 이 마지막
        doc = json.loads(s3.get_object(Bucket=BUCKET, Key=prefix + 'doc.json')['Body'].read())
        assert doc['fileId'] == fid and doc['fileType'] == FIXTURES[fid][0] and doc['projectId'] == PROJECT
        ids = [element['elementId'] for element in doc['elements']]
        assert len(ids) == len(set(ids)) and all(ids)
        for asset in doc['assets']:
            assert asset['path'].startswith('assets/') and '://' not in asset['path']
            assert prefix + asset['path'] in keys
        for element in doc['elements']:
            if element['type'] == 'image':
                assert element['asset'].startswith('assets/')
                assert prefix + element['asset'] in keys

    # 이미지가 있는 파일(DOCX · PPTX)만 assets 가 생긴다
    assert any(k.startswith(f'projects/{PROJECT}/files/prop-1/parsed/assets/') for k in keys)
    assert any(k.startswith(f'projects/{PROJECT}/files/add-2/parsed/assets/') for k in keys)
    assert not any(k.startswith(f'projects/{PROJECT}/files/rfp-b/parsed/assets/') for k in keys)

    proposal = json.loads(s3.get_object(Bucket=BUCKET, Key=f'projects/{PROJECT}/files/prop-1/parsed/doc.json')['Body'].read())
    by_type = {}
    for element in proposal['elements']:
        by_type.setdefault(element['type'], []).append(element)
    assert by_type['heading'][0]['elementId'] == 'paragraph:1'
    assert by_type['table'][0]['elementId'] == 'table:1' and by_type['table'][0]['rows'][1] == ['기술성', '40']
    assert by_type['image'][0] == {**by_type['image'][0], 'elementId': 'image:1', 'asset': 'assets/image1.png'}

    # 청크는 fileId + elementId 를 가진다 (작업 메타 API · 벡터 저장소 둘 다)
    chunks = client.get('/internal/document-jobs/job-1/chunks', headers=AUTH).json()['chunks']
    assert {c['fileId'] for c in chunks} == set(FIXTURES)
    assert all(c['elementId'] for c in chunks)
    assert {'fileId': 'prop-1', 'elementId': 'table:1'}.items() <= next(
        c for c in chunks if c['elementId'] == 'table:1').items()
    with sqlite3.connect(env['tmp'] / 'vectors.sqlite3') as db:
        rows = db.execute("SELECT namespace, metadata_json FROM local_vectors").fetchall()
    assert len(rows) == len(chunks)
    for namespace, raw in rows:
        meta = json.loads(raw)
        assert namespace == f'doc:{PROJECT}:file:{meta["file_id"]}'
        assert meta['element_id'] and meta['project_id'] == PROJECT

    callbacks = env['callbacks']
    assert len(callbacks) == 1
    assert str(callbacks[0].url) == 'http://be.test/api/internal/document-jobs/job-1/result'
    assert callbacks[0].headers['X-Internal-Token'] == TOKEN
    body = json.loads(callbacks[0].content)
    assert body['status'] == 'SUCCEEDED' and body['jobId'] == 'job-1' and len(body['files']) == 5
    assert 'callback' not in body and all('elements' not in f for f in body['files'])

    # 같은 jobId 재전송: 다시 돌리지 않는다
    puts_before, embeds_before = len(env['puts']), env['provider'].calls
    again = _submit(client)
    assert again.status_code == 200
    assert again.json()['duplicate'] is True and again.json()['status'] == 'SUCCEEDED'
    document_jobs.runner.wait_idle(10)
    assert len(env['puts']) == puts_before and env['provider'].calls == embeds_before
    assert len(env['callbacks']) == 1


def test_element_ids_are_stable_across_parses(tmp_path):
    path = tmp_path / 'p.docx'
    path.write_bytes(_docx())
    first = [e['elementId'] for e in doc_elements.parse_file(path).elements]
    second = [e['elementId'] for e in doc_elements.parse_file(path).elements]
    assert first == second == ['paragraph:1', 'paragraph:2', 'table:1', 'image:1', 'paragraph:9']


def test_element_endpoint_reopens_cited_table(env):
    _submit(env['client'])
    _done(env, 'job-1')
    response = env['client'].get(f'/internal/projects/{PROJECT}/files/prop-1/elements/table:1', headers=AUTH)
    assert response.status_code == 200
    assert response.json()['element']['rows'][0] == ['항목', '배점']
    image = env['client'].get(f'/internal/projects/{PROJECT}/files/prop-1/elements/image:1', headers=AUTH).json()
    assert image['assetKey'] == f'projects/{PROJECT}/files/prop-1/parsed/assets/image1.png'


@pytest.mark.parametrize('ids, expected', [
    (['prop-1', 'add-1'], 'RFP'),                                   # RFP 없음
    (['rfp-a', 'prop-1', 'prop-1b'], 'PROPOSAL'),                   # 제안서 2개
    (['rfp-a', 'prop-1', 'qa-1', 'qa-2'], 'EXPECTED_QA'),           # 예상 Q&A 2개
])
def test_rejects_invalid_file_sets(env, ids, expected):
    files = []
    for fid in ids:
        kind = {'prop-1b': 'PROPOSAL', 'qa-1': 'EXPECTED_QA', 'qa-2': 'EXPECTED_QA'}.get(fid) or FIXTURES[fid][0]
        files.append({'fileId': fid, 'fileType': kind, 'storageKey': f'projects/{PROJECT}/files/{fid}/source.pdf'})
    response = _submit(env['client'], files=files)
    assert response.status_code == 422
    assert response.json()['error']['code'] == 'INVALID_FILE_SET'
    assert expected in response.json()['error']['message']
    assert env['client'].get('/internal/document-jobs/job-1', headers=AUTH).status_code == 404


def test_rejects_duplicate_file_id_unknown_type_and_hwp(env):
    files = _files(['rfp-a', 'prop-1'])
    assert _submit(env['client'], files=files + [files[0]]).json()['error']['code'] == 'INVALID_FILE_SET'
    bad_type = files + [{'fileId': 'x', 'fileType': 'SLIDES', 'storageKey': 'projects/p/files/x/source.pdf'}]
    assert _submit(env['client'], files=bad_type).json()['error']['code'] == 'INVALID_REQUEST'
    hwp = files + [{'fileId': 'h', 'fileType': 'ADDITIONAL', 'storageKey': 'projects/p/files/h/source.hwp'}]
    response = _submit(env['client'], files=hwp)
    assert response.status_code == 422 and 'HWP' in response.json()['error']['message']


def test_same_job_id_with_different_payload_conflicts(env):
    assert _submit(env['client'], files=_files(['rfp-a', 'prop-1'])).status_code == 202
    assert _submit(env['client'], files=_files(['rfp-b', 'prop-1'])).status_code == 409


def test_missing_source_object_fails_and_sends_failure_callback(env):
    files = _files(['rfp-a', 'prop-1', 'add-1'])
    files[1]['storageKey'] = f'projects/{PROJECT}/files/prop-1/source-missing.docx'
    assert _submit(env['client'], job_id='job-missing', files=files).status_code == 202
    job = _done(env, 'job-missing')
    assert job['status'] == 'FAILED'
    assert job['error']['code'] == 'SOURCE_NOT_FOUND' and job['error']['retryable'] is False
    assert [f['status'] for f in job['files']] == ['SUCCEEDED', 'FAILED', 'SKIPPED']
    assert len(env['callbacks']) == 1
    body = json.loads(env['callbacks'][0].content)
    assert body['status'] == 'FAILED' and body['error']['code'] == 'SOURCE_NOT_FOUND'


def test_requires_internal_token(env, monkeypatch):
    client = env['client']
    assert client.get('/health').status_code == 200
    assert _submit(client, headers={}).status_code == 401
    assert _submit(client, headers={'X-Internal-Token': 'wrong'}).json()['error']['code'] == 'UNAUTHORIZED'
    assert client.get('/internal/document-jobs/x').status_code == 401
    monkeypatch.delenv('PTSSAM_INTERNAL_TOKEN')
    response = _submit(client, headers={'X-Internal-Token': ''})
    assert response.status_code == 503 and response.json()['error']['code'] == 'INTERNAL_TOKEN_NOT_CONFIGURED'


def test_operational_app_hides_poc_routes(env):
    paths = set(env['client'].app.openapi()['paths'])
    assert all(path.startswith(('/internal/', '/health')) for path in paths), paths
    for path in ('/ai-lab', '/admin', '/api/proposals', '/api/lab/prepare', '/api/stt-benchmark/models', '/api/auth/login'):
        assert env['client'].get(path).status_code == 404, path


def test_callback_retries_server_errors_then_succeeds(env):
    env['responses'].extend([500, 503])
    _submit(env['client'], files=_files(['rfp-b', 'prop-1']))
    job = _done(env, 'job-1')
    assert job['callback'] == {'status': 'SENT', 'attempts': 3, 'lastError': None}
    assert len(env['callbacks']) == 3


def test_callback_gives_up_on_client_error_without_blocking(env):
    env['responses'].extend([400])
    _submit(env['client'], files=_files(['rfp-b', 'prop-1']))
    job = _done(env, 'job-1')
    assert job['status'] == 'SUCCEEDED'
    assert job['callback']['status'] == 'FAILED' and job['callback']['attempts'] == 1
    _submit(env['client'], job_id='job-2', files=_files(['rfp-b', 'prop-1']))   # 다음 작업은 그대로 돈다
    assert _done(env, 'job-2')['status'] == 'SUCCEEDED'


def test_restart_marks_running_job_interrupted_and_reports_failure(env):
    request = {'jobId': 'job-old', 'projectId': PROJECT, 'files': _files(['rfp-b', 'prop-1'])}
    with document_jobs._db() as db:
        db.execute('''INSERT INTO document_jobs (job_id, project_id, request_json, request_sha256, status, created_at,
                      updated_at) VALUES ('job-old', ?, ?, 'x', 'RUNNING', '2026-01-01', '2026-01-01')''',
                   (PROJECT, json.dumps(request)))
    document_jobs.runner.recover()
    job = _done(env, 'job-old')
    assert job['status'] == 'FAILED'
    assert job['error']['code'] == 'INTERRUPTED' and job['error']['retryable'] is True
    assert json.loads(env['callbacks'][-1].content)['error']['code'] == 'INTERRUPTED'
