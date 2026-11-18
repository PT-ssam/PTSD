import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.ai_eval.bedrock_gateway import configured_gateway, GatewayConfigurationError, OpenAIStructuredGateway
from src.ai_eval.lab_backend import lab_status


class ProviderSelectionTest(unittest.TestCase):
    def test_openai_omits_unsupported_temperature(self):
        with patch.dict(os.environ, {'PTSSAM_AI_PROVIDER': 'openai', 'OPENAI_API_KEY': 'test-key'}, clear=True):
            gateway = configured_gateway()
            response = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok":true}', refusal=None), finish_reason='stop')])
            with patch.object(gateway._client.chat.completions, 'create', return_value=response) as create:
                result = gateway.generate_json(task='session_updates', schema_name='check', schema={'type':'object','properties':{'ok':{'type':'boolean'}},'required':['ok'],'additionalProperties':False}, system_prompt='Check.', payload={})
                self.assertTrue(result.data['ok'])
                self.assertNotIn('temperature', create.call_args.kwargs)

    def test_openai_is_explicit_and_uses_selected_models(self):
        with patch.dict(os.environ, {'PTSSAM_AI_PROVIDER': 'openai', 'OPENAI_API_KEY': 'test-key'}, clear=True):
            gateway = configured_gateway()
            self.assertIsInstance(gateway, OpenAIStructuredGateway)
            self.assertEqual(gateway._models['initial_questions'], 'gpt-6.1-terra')
            self.assertEqual(gateway._models['session_updates'], 'gpt-6-luna')
            self.assertTrue(lab_status()['ai_available'])

    def test_provider_never_silently_falls_back(self):
        with patch.dict(os.environ, {'PTSSAM_AI_PROVIDER': 'openai', 'BEDROCK_API_KEY': 'test'}, clear=True):
            with self.assertRaises(GatewayConfigurationError):
                configured_gateway()
        with patch.dict(os.environ, {'PTSSAM_AI_PROVIDER': 'bedrock', 'OPENAI_API_KEY': 'test'}, clear=True):
            with self.assertRaises(GatewayConfigurationError):
                configured_gateway()

    def test_invalid_provider_is_rejected(self):
        with patch.dict(os.environ, {'PTSSAM_AI_PROVIDER': 'typo'}, clear=True):
            with self.assertRaises(GatewayConfigurationError):
                configured_gateway()

if __name__ == '__main__':
    unittest.main()


class SchemaSubsetPropertyNameTest(unittest.TestCase):
    def test_property_named_like_keyword_is_kept(self):
        from src.ai_eval.bedrock_gateway import bedrock_schema_subset, validate_bedrock_strict_shape
        schema = {'type': 'object', 'additionalProperties': False, 'required': ['title', 'minimum'],
                  'title': 'Doc', 'properties': {'title': {'type': 'string', 'minLength': 1},
                                                 'minimum': {'type': 'integer', 'maximum': 5}}}
        subset = bedrock_schema_subset(schema)
        self.assertNotIn('title', {k for k in subset if k != 'properties' and k != 'required'})
        self.assertEqual(set(subset['properties']), {'title', 'minimum'})
        self.assertEqual(subset['properties']['title'], {'type': 'string'})
        validate_bedrock_strict_shape(subset)
