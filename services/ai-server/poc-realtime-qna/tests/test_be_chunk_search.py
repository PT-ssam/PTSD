import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest

from src.ai_eval import be_chunk_search

JOB_ID = "36ca663d-3b8e-4eeb-8e6e-43a06edf9195"


@pytest.fixture
def provider(monkeypatch):
    model = Mock(model_id='BAAI/bge-m3')
    model.embed.return_value = [SimpleNamespace(vector=[1.0, *([0.0] * 1023)])]
    monkeypatch.setattr(be_chunk_search, 'query_embedding_provider', lambda: model)
    monkeypatch.setenv('PTSSAM_BE_BASE_URL', 'http://backend:8080/')
    monkeypatch.setenv('DOCUMENT_JOB_CALLBACK_TOKEN', 'worker-test-token')
    return model


def test_search_preserves_original_source_ranges(provider):
    """같은 BGE-M3 모델과 토큰으로 검색하고 원문·좌표를 그대로 전달한다."""
    evidence = {'chunkId': '8', 'fileId': '3', 'text': '근거',
                'sourceRefs': [{'elementId': 'e1', 'loc': {'page': 12, 'bbox': [0, 0, 10, 5]},
                                'textRange': {'start': 0, 'end': 2}}]}

    def respond(request):
        assert request.method == 'POST'
        assert str(request.url) == 'http://backend:8080/api/internal/project/7/chunks/search'
        assert request.headers['authorization'] == 'Bearer worker-test-token'
        payload = json.loads(request.content)
        assert payload['jobId'] == JOB_ID
        assert 'sessionId' not in payload
        assert 'attemptNo' not in payload
        assert payload['fileIds'] == ['3']
        assert payload['topK'] == 2
        assert payload['model'] == 'BAAI/bge-m3'
        assert payload['queryEmbedding'] == provider.embed.return_value[0].vector
        return httpx.Response(200, json={'data': {'indexStatus': 'READY', 'chunks': [evidence]}})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert be_chunk_search.search_project_chunks('7', ' 질의 ', job_id=JOB_ID, file_ids=['3'], top_k=2, client=client) == {
            'indexStatus': 'READY', 'chunks': [evidence]}
    provider.embed.assert_called_once_with(['질의'])


def test_persona_job_search_sends_current_attempt(provider):
    """질문 생성 요청에서 받은 작업 UUID와 시도 번호를 같은 검색 요청으로 전달한다."""
    def response(request):
        body = json.loads(request.content)
        assert body['jobId'] == JOB_ID
        assert body['attemptNo'] == 2
        assert 'sessionId' not in body
        return httpx.Response(200, json={'data': {'indexStatus': 'READY', 'chunks': []}})

    with httpx.Client(transport=httpx.MockTransport(response)) as client:
        be_chunk_search.search_project_chunks('7', '질의', job_id=JOB_ID, attempt_no=2, client=client)


@pytest.mark.parametrize('scope', [
    {'session_id': '9', 'attempt_no': 1},
    {'job_id': JOB_ID, 'attempt_no': 0},
    {'job_id': JOB_ID, 'attempt_no': 1.9},
    {'job_id': JOB_ID, 'attempt_no': True},
])
def test_attempt_is_a_positive_integer_scoped_to_a_job(provider, scope):
    with pytest.raises(ValueError, match='시도 번호'):
        be_chunk_search.search_project_chunks('7', '질의', **scope)
    provider.embed.assert_not_called()


@pytest.mark.parametrize('state', ['READY', 'PENDING', 'FAILED', 'MODEL_MISMATCH'])
def test_index_state_is_not_lost(provider, state):
    """검색 결과가 비어도 준비 대기·실패·모델 불일치를 구분한다."""
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(
            200, json={'data': {'indexStatus': state, 'chunks': []}}))) as client:
        assert be_chunk_search.search_project_chunks('7', '질의', session_id='9', client=client)['indexStatus'] == state


def test_partial_search_preserves_failure_details_and_does_not_confirm_exhaustive_citations(provider):
    """부분 결과의 실패 코드는 보존하고 정확 인용이 유일하다고 단정하지 않는다."""
    data = {'indexStatus': 'PARTIAL', 'chunks': [{'chunkId': '3:e00001#0', 'fileId': '3'}],
            'failedFileIds': ['4'], 'fileErrors': [{'fileId': '4', 'errorCode': 'EMBEDDING_ARTIFACT_NOT_FOUND'}]}
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(200, json={'data': data}))) as client:
        assert be_chunk_search.search_project_chunks('7', '근거', session_id='9', client=client) == data
        with pytest.raises(ValueError, match='PARTIAL'):
            be_chunk_search.citation_chunks('7', JOB_ID, 1, ['3', '4'], client=client)


def test_without_service_token_does_not_embed_or_call(provider, monkeypatch):
    """서비스 토큰이 없으면 임베딩이나 조회를 실행하지 않는다."""
    monkeypatch.delenv('DOCUMENT_JOB_CALLBACK_TOKEN')
    monkeypatch.delenv('PTSSAM_BE_CALLBACK_TOKEN', raising=False)
    with pytest.raises(ValueError, match='서비스 토큰'):
        be_chunk_search.search_project_chunks('7', '질의', job_id=JOB_ID)
    provider.embed.assert_not_called()


def test_requires_exactly_one_scope(provider):
    """작업·세션 식별자 없이 공용 토큰만으로 검색하지 않는다."""
    for scope in ({}, {'job_id': JOB_ID, 'session_id': '9'}):
        with pytest.raises(ValueError, match='중 하나'):
            be_chunk_search.search_project_chunks('7', '질의', **scope)
    provider.embed.assert_not_called()


def _chunk(file_id, text, *spans, order=0, page=1, first_element=1):
    return {'fileId': file_id, 'fileType': 'RFP', 'text': text, 'sectionPath': [], 'chunkOrder': order,
            'sourceRefs': [{'elementId': f'e{first_element + i:05d}',
                            'loc': {'sheet': '시트', 'cellRange': 'B3:D3', 'page': page},
                            'textRange': {'start': start, 'end': end}}
                           for i, (start, end) in enumerate(spans)]}


def _find(chunks, quote):
    return be_chunk_search.find_cited_sources(be_chunk_search.citation_runs(chunks), quote, 'RFP')


def test_citation_preserves_original_ranges_and_rejects_ambiguous_documents():
    """원문 범위 바깥은 인용하지 않고, 다른 RFP에도 같은 문구가 있으면 제외한다."""
    first = _chunk('1', '좌석 37\n검색용 문맥\n복구 시간', (0, 5), (13, 18))
    second = _chunk('2', '좌석 37', (0, 5))
    [match] = _find([first], '좌석 37')
    assert (match['file_id'], match['locator'], match['quote']) == ('1', 'sheet:시트!B3:D3', '좌석 37')
    assert _find([first, second], '좌석 37') == []
    assert _find([first], '검색용 문맥') == []


def test_citation_connects_adjacent_elements_and_checks_page_markers():
    """한 청크 또는 연속 청크의 요소를 인용하고, 페이지·생략된 요소·파일 경계를 확인한다."""
    first = _chunk('1', '생략된 문맥\n좌석 확보\n복구 준비', (7, 12), (13, 18), page=11)
    second = _chunk('1', '목표 30분', (0, 6), order=1, page=12, first_element=3)
    quote = '[p.11]\n- 좌석 확보\n복구 준비\n[p.12]\n목표 30분'
    matches = _find([second, first], quote)
    assert [(m['element_id'], m['page'], m['quote']) for m in matches] == [
        ('e00001', 11, '좌석 확보'), ('e00002', 11, '복구 준비'), ('e00003', 12, '목표 30분')]
    assert _find([first, second], quote.replace('[p.12]', '[p.13]')) == []
    missing = _chunk('1', '목표 30분', (0, 6), order=1, page=12, first_element=4)
    assert _find([first, missing], quote) == []
    assert _find([first, {**second, 'fileId': '2'}], quote) == []


@pytest.mark.parametrize(('source', 'quote'), [
    ('137', '37'), ('-37', '37'), ('1.37', '37'), ('37.5', '37'), ('37.5', '37.'), ('37.5', '.5'),
    ('37%', '37'), ('37 %', '37'), ('37％', '37'), ('37/100', '37'), ('37 / 100', '37'),
    ('37/100', '100'), ('1 / 37', '37'), ('37/1000', '37/100'),
])
def test_citation_does_not_match_part_of_a_different_number(source, quote):
    """숫자·백분율·분수의 일부는 같은 인용으로 보지 않는다."""
    assert _find([_chunk('1', source, (0, len(source)))], quote) == []


@pytest.mark.parametrize('number', ['37', '.5', '37%', '37/100', '37 / 100'])
def test_citation_accepts_complete_number(number):
    """원문과 같은 숫자 표현은 그대로 인용한다."""
    source = f'달성률 {number} (목표)'
    [match] = _find([_chunk('1', source, (0, len(source)))], number)
    assert match['quote'] == number


@pytest.mark.parametrize('number', ['37 %', '37 / 100'])
def test_evidence_length_limit_does_not_end_inside_number(number):
    prefix = '원문 ' * 99
    quote = prefix + number
    [match] = _find([_chunk('1', quote, (0, len(quote)))], quote)
    assert match['quote'] == prefix.strip()



def test_heading_is_context_and_is_not_included_in_evidence():
    """페이지 표식 뒤 제목은 원문 대신 같은 청크의 섹션 문맥으로만 확인한다."""
    source = '복구 목표 30분'
    chunk = {**_chunk('1', source, (0, len(source)), page=12), 'sectionPath': ['서비스', '운영']}
    [match] = _find([chunk], '[p.12]\n## 운영\n복구 목표 30분')
    assert match['section'] == '서비스 > 운영'
    assert match['quote'] == source
    assert _find([chunk], '[p.12]\n## 보안\n복구 목표 30분') == []
    assert _find([chunk], '[p.12]\n## 운영') == []


@pytest.mark.parametrize(('left', 'right', 'quote'), [
    ('지표 37', '.5 적용', '지표 37'),
    ('지표 37', '.5 적용', '.5 적용'),
    ('지표 37.', '5 적용', '37.'),
    ('지표 .', '5 적용', '5 적용'),
    ('지표 -', '.5 적용', '.5 적용'),
    ('지표 37', '% 적용', '37'),
    ('지표 37', '/100 적용', '37'),
])
def test_citation_rejects_numbers_cut_between_chunks_of_the_same_element(left, right, quote):
    """같은 요소가 청크 둘로 잘려도 절단된 숫자를 완전한 인용으로 반환하지 않는다."""
    before = _chunk('1', left, (0, len(left)))
    after = _chunk('1', right, (0, len(right)), order=1)
    assert _find([before, after], quote) == []
    [match] = _find([before, after], '적용')
    assert match['quote'] == '적용'
