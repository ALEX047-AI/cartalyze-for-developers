"""WP A2: история диалога AI (без секретов), потоковый ответ, структурированный ответ по JSON Schema."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from cartalyze.ai.agent import (
    MAX_HISTORY_MESSAGES,
    SECRET_MASK,
    AgentSession,
    StructuredOutputError,
    extract_json,
    load_history,
    redact_secrets,
    save_history,
    validate_schema,
)
from cartalyze.ai.providers import AIError, MockProvider, OfflineProvider, OpenAICompatibleProvider, default_profile
from cartalyze.ai.tools import ToolContext
from cartalyze.events import get_bus
from cartalyze.project import Project
from tests.http_fake import FakeServer

FAKE_KEY = 'sk' + '-' + 'abcdefghijklmnopqrstuvwxyz' + '0123'      # собирается во время выполнения (скан секретов)

SCHEMA = {'type': 'object', 'required': ['layer', 'count', 'kind'],
          'properties': {'layer': {'type': 'string'}, 'count': {'type': 'integer'},
                         'kind': {'enum': ['raster', 'vector']},
                         'tags': {'type': 'array', 'items': {'type': 'string'}}}}


class AgentA2Tests(unittest.TestCase):
    def setUp(self):
        self.project = Project('AI A2')

    def session(self, provider, **kw) -> AgentSession:
        return AgentSession(provider, ToolContext(self.project), **kw)

    # --- история
    def test_history_redacts_secrets_and_roundtrips_project(self):
        prov = OpenAICompatibleProvider(default_profile('custom', endpoint='http://127.0.0.1:9/v1', model='m'),
                                        api_key='session-key-123456789')
        s = self.session(prov)
        s.history = [
            {'role': 'tool', 'tool_call_id': 'x', 'name': 'list_layers', 'content': 'висящий ответ'},
            {'role': 'user', 'content': f'мой ключ {FAKE_KEY} и api_key=supersecret99'},
            {'role': 'assistant', 'content': '', 'tool_calls': [
                {'id': 'c1', 'type': 'function', 'function': {'name': 'list_layers', 'arguments': {'a': 1}}}]},
            {'role': 'tool', 'tool_call_id': 'c1', 'name': 'list_layers', 'content': 'Bearer abcdefghijklmnopqrstuv'},
            {'role': 'assistant', 'content': 'ключ сеанса session-key-123456789 не показываю'},
            {'role': 'system', 'content': 'служебное'},
            {'role': 'hacker', 'content': 'x'},
        ]
        data = s.history_to_list()
        text = repr(data)
        for secret in (FAKE_KEY, 'supersecret99', 'abcdefghijklmnopqrstuv',
                       'session-key-123456789'):
            self.assertNotIn(secret, text)
        self.assertIn(SECRET_MASK, text)
        self.assertEqual([m['role'] for m in data], ['user', 'assistant', 'tool', 'assistant'])
        self.assertEqual(data[1]['tool_calls'][0]['function']['arguments'], '{"a": 1}')
        n = save_history(self.project, s)
        self.assertEqual(n, 4)
        with tempfile.TemporaryDirectory() as d:
            loaded = Project.load(self.project.save(Path(d) / 'ai.czproj'))
        restored = load_history(loaded)
        self.assertEqual(restored, data)
        s2 = self.session(MockProvider())
        self.assertEqual(s2.load_history(restored), 4)
        self.assertEqual(s2.transcript[0]['role'], 'user')
        self.assertEqual(load_history(Project('пусто')), [])
        with self.assertRaises(ValueError):
            s2.load_history('не список')

    def test_history_cap_and_message_length(self):
        s = self.session(MockProvider())
        s.history = [{'role': 'user' if i % 2 else 'assistant', 'content': 'x' * 20000} for i in range(500)]
        data = s.history_to_list()
        self.assertLessEqual(len(data), MAX_HISTORY_MESSAGES)
        self.assertTrue(all(len(m['content']) <= 8000 for m in data))
        self.assertEqual(redact_secrets('пароль: qwerty123'), SECRET_MASK)

    # --- поток
    def test_stream_turn_mock_streams_chunks(self):
        s = self.session(MockProvider([{'content': 'раз два три'}]))
        chunks, ai_events = [], []
        tok = get_bus().subscribe('ai.message', lambda topic, **kw: ai_events.append(kw))
        try:
            reply = s.stream_turn('Привет', chunks.append)
        finally:
            get_bus().unsubscribe(tok)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(''.join(chunks), reply)
        self.assertIn('[MOCK]', reply)
        self.assertEqual(s.history[-1], {'role': 'assistant', 'content': reply})
        self.assertTrue(any(e['streamed'] and e['text'] == reply for e in ai_events))

    def test_stream_turn_offline_single_block_and_bad_callback(self):
        s = self.session(OfflineProvider())

        def bad(_piece):
            raise RuntimeError('сбой интерфейса')
        reply = s.stream_turn('что ты умеешь', bad)
        self.assertIn('Офлайн', reply)
        got = []
        reply2 = self.session(OfflineProvider()).stream_turn('что ты умеешь', got.append)
        self.assertEqual(got, [reply2])

    def test_stream_turn_via_local_http_sse(self):
        with FakeServer() as srv:
            prov = OpenAICompatibleProvider(default_profile('custom', endpoint=srv.base('sse'), model='test-model'))
            chunks = []
            reply = self.session(prov).stream_turn('Название?', chunks.append)
        self.assertEqual(chunks, ['Кар', 'та', 'лайз'])
        self.assertEqual(reply, 'Карталайз')
        self.assertTrue(srv.requests[0]['body']['stream'])

    # --- структурированный ответ
    def test_ask_structured_valid_and_repaired(self):
        s = self.session(MockProvider([{'content': '```json\n{"layer": "Карта 1950", "count": 3, "kind": "raster"}\n```'}]))
        self.assertEqual(s.ask_structured('Опиши слой', SCHEMA), {'layer': 'Карта 1950', 'count': 3, 'kind': 'raster'})
        prov = MockProvider([{'content': '{"layer": "A", "count": "три", "kind": "raster"}'},
                             {'content': '{"layer": "A", "count": 3, "kind": "vector", "tags": ["x"]}'}])
        s2 = self.session(prov)
        self.assertEqual(s2.ask_structured('Опиши', SCHEMA)['kind'], 'vector')
        repair = prov.received[1][-1]['content']
        self.assertIn('$.count', repair)
        self.assertIn('JSON Schema', prov.received[0][0]['content'])

    def test_ask_structured_errors(self):
        prov = MockProvider([{'content': '{"layer": 1}'}, {'content': 'не JSON'}])
        with self.assertRaises(StructuredOutputError) as cm:
            self.session(prov).ask_structured('x', SCHEMA)
        self.assertEqual(cm.exception.kind, 'schema')
        self.assertIn('ответ не содержит JSON', cm.exception.errors)
        with self.assertRaises(StructuredOutputError) as cm2:
            self.session(MockProvider([{'content': '{"layer": 1}'}])).ask_structured('x', SCHEMA, retries=0)
        self.assertTrue(any('обязательного поля' in e for e in cm2.exception.errors))
        with self.assertRaises(AIError) as off:
            self.session(OfflineProvider()).ask_structured('x', SCHEMA)
        self.assertEqual(off.exception.kind, 'unsupported')
        with self.assertRaises(AIError):
            self.session(MockProvider()).ask_structured('x', {})
        with FakeServer() as srv:
            prov = OpenAICompatibleProvider(default_profile('custom', endpoint=srv.base('ok'), model='test-model'))
            with self.assertRaises(StructuredOutputError):
                self.session(prov).ask_structured('x', SCHEMA, retries=0)

    def test_validate_schema_subset(self):
        self.assertEqual(validate_schema({'layer': 'a', 'count': 1, 'kind': 'raster'}, SCHEMA), [])
        errs = validate_schema({'layer': 'a', 'count': True, 'kind': 'x', 'tags': ['ok', 2]}, SCHEMA)
        self.assertEqual(len(errs), 3)                    # bool не integer, enum, items
        self.assertEqual(validate_schema(1.5, {'type': ['number', 'null']}), [])
        self.assertTrue(validate_schema({'a': 1, 'b': 2}, {'type': 'object', 'properties': {'a': {}},
                                                           'additionalProperties': False}))
        self.assertTrue(validate_schema('x', {'type': 'array'}))
        with self.assertRaises(ValueError):
            validate_schema(1, {'type': 'decimal'})
        self.assertEqual(extract_json('[MOCK] [1, 2]'), [1, 2])
        with self.assertRaises(ValueError):
            extract_json('нет {')


if __name__ == '__main__':
    unittest.main()
