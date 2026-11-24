import json
import os
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.ai_eval import lab_store, proposals, tracing
from src.ai_eval.bedrock_gateway import OpenAIStructuredGateway
from src.ai_eval.embeddings import BGEM3Provider
from tests import test_proposals as tp


# These tests cover the legacy question pipeline (initial-25 per expected Q&A); the agent pipeline (default since
# sprint 11/23) is covered by test_agent_pipeline.py.
_PIPELINE_BEFORE = None


def setUpModule():
    global _PIPELINE_BEFORE
    import os
    _PIPELINE_BEFORE = os.environ.get('PTSSAM_QUESTION_PIPELINE')
    os.environ['PTSSAM_QUESTION_PIPELINE'] = 'legacy'


def tearDownModule():
    import os
    if _PIPELINE_BEFORE is None:
        os.environ.pop('PTSSAM_QUESTION_PIPELINE', None)
    else:
        os.environ['PTSSAM_QUESTION_PIPELINE'] = _PIPELINE_BEFORE


MMD_PATH = Path(__file__).resolve().parents[2] / 'docs' / 'langgraph' / 'analysis.mmd'


class FakeLangSmith:
    def __init__(self, fail=False):
        self.created, self.updated, self.fail = [], [], fail

    def create_run(self, **kwargs):
        if self.fail:
            raise ConnectionError('langsmith down')
        self.created.append(kwargs)

    def update_run(self, run_id, **kwargs):
        if self.fail:
            raise ConnectionError('langsmith down')
        self.updated.append({'id': run_id, **kwargs})

    def by_name(self, name):
        return [run for run in self.created if run['name'] == name]

    def outputs(self, run):
        return next((u.get('outputs') for u in self.updated if u['id'] == run['id'] and u.get('outputs')), None)


class FakeOpenAI:
    """OpenAI-compatible client answering like tests.test_proposals.FakeGateway (so the real gateway runs)."""

    def __init__(self):
        self.answers = tp.FakeGateway()
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, *, messages, response_format, **kwargs):
        name = response_format['json_schema']['name']
        data = self.answers.generate_json(task='', schema_name=name, schema={}, system_prompt='',
                                          payload=json.loads(messages[1]['content'])).data
        usage = SimpleNamespace(prompt_tokens=100, completion_tokens=20,
                                model_dump=lambda: {'prompt_tokens': 100, 'completion_tokens': 20})
        return SimpleNamespace(model='fake', usage=usage, choices=[SimpleNamespace(
            finish_reason='stop', message=SimpleNamespace(content=json.dumps(data, ensure_ascii=False), refusal=None))])


def real_gateway_with_fake_openai():
    with patch.dict(os.environ, {'OPENAI_API_KEY': 'test-key', 'PTSSAM_AI_PROVIDER': 'openai'}):
        gateway = OpenAIStructuredGateway()
    gateway._client = FakeOpenAI()
    return gateway


class AnalysisGraphTest(tp.ProposalApiTest):
    def setUp(self):
        super().setUp()
        self.addCleanup(tracing.set_client, None)

    def test_graph_structure_and_saved_mermaid(self):
        graph = proposals.analysis_graph().get_graph()
        self.assertEqual(set(graph.nodes) - {'__start__', '__end__'}, set(proposals.ANALYSIS_NODES))
        edges = {(e.source, e.target): e.conditional for e in graph.edges}
        for pair in (('__start__', 'ingest'),
                     ('ingest', 'evaluation_items'), ('ingest', 'rfp_requirements'),   # parallel
                     ('evaluation_items', 'rfp_alignment'), ('rfp_requirements', 'rfp_alignment'),     # join
                     ('rfp_alignment', 'expected_qa_generation'), ('expected_qa_generation', 'judge_composition')):
            self.assertIn(pair, edges)
        ingest = proposals.build_ingest_graph().get_graph()
        self.assertEqual(set(ingest.nodes) - {'__start__', '__end__'}, set(proposals.INGEST_NODES))
        self.assertIn(('document_parse', 'evidence_index'), {(e.source, e.target) for e in ingest.edges})
        self.assertTrue(edges[('judge_composition', 'initial_questions')])  # Send fan-out
        self.assertTrue(edges[('judge_composition', 'gap_questions')])
        for pair in (('initial_questions', 'question_index'), ('gap_questions', 'question_index'),
                     ('question_index', 'finalize'), ('finalize', '__end__')):
            self.assertIn(pair, edges)
        self.assertEqual(MMD_PATH.read_text(encoding='utf-8'), proposals.analysis_graph_mermaid(),
                         'docs/langgraph/analysis.mmd is stale; regenerate it')

    def test_stage_order_and_fan_out_per_expected_qa(self):
        stages, contexts = [], []
        original_set = proposals._Progress._set

        def spy(progress, stage, value):
            if not stages or stages[-1] != stage:
                stages.append(stage)
            return original_set(progress, stage, value)

        original_generate = tp.FakeGateway.generate_json

        def record_context(gateway, **kwargs):
            if kwargs['schema_name'] == 'ptssam_initial_question_batch_v2':
                from src.ai_eval.ai_log import current_log_context
                contexts.append(current_log_context())
            return original_generate(gateway, **kwargs)

        with patch.object(proposals._Progress, '_set', spy), patch.object(tp.FakeGateway, 'generate_json', record_context):
            pid = self.create().json()['proposal']['id']
        self.assertEqual(stages, ['문서 읽기', '근거 색인', '평가 항목 추출', '심사위원 구성', '질문 생성'])
        self.assertEqual(len(contexts), 2)  # one Send branch per expected-QA item
        self.assertEqual({c['expected_qa_index'] for c in contexts}, {1, 2})
        self.assertTrue(all(c['project_id'] == pid and c['purpose'] == 'initial_questions' for c in contexts))
        analysis = json.loads(lab_store.get_proposal(pid, None)['analysis_json'])
        self.assertEqual(len(analysis['questions']), 51)
        self.assertEqual(set(analysis['stage_timings_sec']), {'문서 읽기', '근거 색인', '평가 항목 추출', '심사위원 구성',
                                                              '질문 생성', 'rfp_requirements', 'rfp_alignment', 'total'})

    def test_one_failed_branch_is_excluded_not_fatal(self):
        original = tp.FakeGateway.generate_json

        def flaky(gateway, **kwargs):
            if kwargs['schema_name'] == 'ptssam_initial_question_batch_v2' and kwargs['payload']['expected_qa_item_id'] == '2':
                raise RuntimeError('model hiccup')
            return original(gateway, **kwargs)

        with patch.object(tp.FakeGateway, 'generate_json', flaky):
            pid = self.create().json()['proposal']['id']
        analysis = json.loads(lab_store.get_proposal(pid, None)['analysis_json'])
        self.assertEqual({q['expected_qa_index'] for q in analysis['questions'] if q.get('origin') != 'GAP'}, {1})
        self.assertIn('Q2', analysis['warnings'][0])

    def test_trace_tree_graph_nodes_llm_runs_and_metadata(self):
        fake = FakeLangSmith()
        tracing.set_client(fake)
        with patch.object(proposals, 'configured_gateway', real_gateway_with_fake_openai):
            pid = self.create().json()['proposal']['id']
        self.assertEqual(lab_store.get_proposal(pid, None)['status'], 'READY')
        by_id = {run['id']: run for run in fake.created}
        [root] = [run for run in fake.created if not run.get('parent_run_id')]
        self.assertEqual(root['name'], 'proposal_analysis')
        names = Counter(run['name'] for run in fake.created)
        for node in (*proposals.ANALYSIS_NODES, *proposals.INGEST_NODES):
            self.assertGreaterEqual(names[node], 1, node)
        self.assertEqual(names['initial_questions'], 4)  # 2 graph-node runs + 2 LLM runs named by purpose
        self.assertEqual(names['gap_questions'], 2)      # 1 graph-node run + 1 LLM run
        llm = [run for run in fake.created if run['run_type'] == 'llm']
        self.assertEqual(Counter(run['name'] for run in llm),
                         Counter({'evaluation_items': 1, 'judge_composition': 1, 'initial_questions': 2,
                                  'rfp_requirements': 1, 'rfp_alignment': 1, 'gap_questions': 1}))
        for run in llm:
            parent = by_id[run['parent_run_id']]
            self.assertEqual(parent['name'], run['name'])  # LLM runs are named by purpose = their graph node
            metadata = run['extra']['metadata']
            self.assertEqual((metadata['project_id'], metadata['ls_model_name'], metadata['task']),
                             (pid, 'gpt-6.1-terra', 'initial_questions'))
            self.assertEqual(run['inputs']['messages'][0]['role'], 'system')
            outputs = fake.outputs(run)
            self.assertEqual(outputs['usage_metadata'], {'input_tokens': 100, 'output_tokens': 20, 'total_tokens': 120})

    def test_tracing_backend_failure_never_breaks_analysis(self):
        tracing.set_client(FakeLangSmith(fail=True))
        with patch.object(proposals, 'configured_gateway', real_gateway_with_fake_openai):
            pid = self.create().json()['proposal']['id']
        self.assertEqual(lab_store.get_proposal(pid, None)['status'], 'READY')


class TracingSwitchTest(unittest.TestCase):
    def tearDown(self):
        tracing.set_client(None)

    def test_disabled_without_key_or_under_tests(self):
        with patch.dict(os.environ, {'LANGSMITH_TRACING': 'true', 'LANGSMITH_API_KEY': ''}):
            self.assertFalse(tracing.enabled())
            self.assertFalse(tracing.status()['api_key_present'])
        with patch.dict(os.environ, {'LANGSMITH_TRACING': 'false', 'LANGSMITH_API_KEY': 'lsv2-secret-value'}):
            self.assertFalse(tracing.enabled())
        with patch.dict(os.environ, {'LANGSMITH_TRACING': 'true', 'LANGSMITH_API_KEY': 'lsv2-secret-value'}):
            self.assertFalse(tracing.enabled())  # unittest run without opt-in
            with patch.dict(os.environ, {'PTSSAM_TRACING_IN_TESTS': '1'}):
                self.assertTrue(tracing.enabled())
            self.assertNotIn('secret', json.dumps(tracing.status()))

    def test_noop_span_never_builds_a_client(self):
        with patch.dict(os.environ, {'LANGSMITH_TRACING': 'true', 'LANGSMITH_API_KEY': ''}), \
                patch('langsmith.Client', side_effect=AssertionError('must not be constructed')):
            with tracing.span('x', run_type='llm', inputs={'a': 1}) as run:
                run.outputs({'b': 2}); run.metadata(c=3)
            with tracing.graph_context():
                pass

    def test_embedding_run_has_counts_only(self):
        fake = FakeLangSmith()
        tracing.set_client(fake)

        class Model:
            def encode(self, texts, **kwargs):
                return [[1.0] + [0.0] * 1023 for _ in texts]

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {'PTSSAM_LAB_DB_PATH': tmp + '/lab.sqlite3'}):
            BGEM3Provider(model=Model()).embed(['비밀 근거 문장', '두 번째'])
        [run] = fake.created
        self.assertEqual((run['name'], run['run_type'], run['inputs']), ('embedding', 'embedding', {'count': 2, 'chars': 12}))
        self.assertNotIn('비밀', json.dumps(fake.created + fake.updated, ensure_ascii=False, default=str))
        self.assertEqual(fake.outputs(run), {'count': 2, 'dimensions': 1024})


if __name__ == '__main__':
    unittest.main()
