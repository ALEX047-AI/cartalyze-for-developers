"""CT-26 и протоколы провайдеров AI Center через локальный HTTP-сервер (без внешней сети и ключей)."""
from __future__ import annotations

import os
import threading
import time
import unittest

from cartalyze.ai.providers import (
    EXTENSION_ADAPTERS,
    PRESETS,
    REQUIRED_ADAPTERS,
    AIError,
    AnthropicProvider,
    GeminiProvider,
    MockProvider,
    OfflineProvider,
    OllamaProvider,
    OpenAICompatibleProvider,
    create_provider,
    default_profile,
)
from cartalyze.assistant import keystore
from cartalyze.contracts import ProviderProfile
from cartalyze.tasks import Cancelled, CancelToken
from tests.http_fake import FakeServer

KEY = 'sk-test-SECRET-123'
MSG = [{'role': 'user', 'content': 'привет'}]


def prof(provider: str, base: str, **kw) -> ProviderProfile:
    return default_profile(provider, endpoint=base, model=kw.pop('model', 'test-model'), **kw)


class ProviderProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = FakeServer().__enter__()
        cls.other = FakeServer().__enter__()
        cls.srv.httpd.other_port = cls.other.port

    @classmethod
    def tearDownClass(cls):
        cls.srv.__exit__()
        cls.other.__exit__()

    def setUp(self):
        self.srv.requests.clear()
        self.other.requests.clear()
        self.srv.httpd.counter = 0

    def p(self, scenario, cls=OpenAICompatibleProvider, provider='custom', key=KEY, **kw):
        pv = cls(prof(provider, self.srv.base(scenario), **kw), key)
        pv.backoff = 0.01
        return pv

    def test_presets_cover_required_and_extensions(self):
        for name in (*REQUIRED_ADAPTERS, *EXTENSION_ADAPTERS, 'offline', 'mock'):
            self.assertIn(name, PRESETS)
            create_provider(default_profile(name))        # создание без модели допустимо (ручной выбор позже)

    def test_chat_and_auth_header(self):
        msg = self.p('ok').chat(MSG)
        self.assertEqual(msg['content'], 'привет')
        self.assertEqual(self.srv.requests[-1]['headers']['authorization'], f'Bearer {KEY}')

    def test_list_models_and_validate(self):
        pv = self.p('ok')
        self.assertEqual(pv.list_models(), ['test-model', 'other'])
        v = pv.validate_connection()
        self.assertTrue(v['reachable'])
        self.assertTrue(v['model_listed'])

    def test_streaming_sse(self):
        self.assertEqual(''.join(self.p('sse').stream(MSG)), 'Карталайз')

    def test_stream_broken(self):
        with self.assertRaises(AIError) as cm:
            list(self.p('sse_broken').stream(MSG))
        self.assertEqual(cm.exception.kind, 'stream_broken')

    def test_stream_cancel(self):
        token = CancelToken()
        got = []
        timer = threading.Timer(0.2, token.cancel)
        timer.start()
        t0 = time.monotonic()
        with self.assertRaises(Cancelled):
            for piece in self.p('sse_slow').stream(MSG, token):
                got.append(piece)
        self.assertLess(time.monotonic() - t0, 3.0)
        self.assertLess(len(got), 120)

    def test_status_errors(self):
        for code, kind in ((401, 'auth'), (402, 'billing'), (403, 'forbidden'), (429, 'rate_limit'), (500, 'server')):
            with self.subTest(code=code):
                with self.assertRaises(AIError) as cm:
                    self.p(f'e{code}').chat(MSG)
                self.assertEqual(cm.exception.kind, kind)
                self.assertNotIn(KEY, str(cm.exception))

    def test_retry_only_retryable(self):
        self.srv.requests.clear()
        with self.assertRaises(AIError):
            self.p('e401').chat(MSG)
        self.assertEqual(len(self.srv.requests), 1)           # 401 не повторяется
        self.srv.requests.clear()
        with self.assertRaises(AIError):
            self.p('e500').chat(MSG)
        self.assertEqual(len(self.srv.requests), 3)           # 1 + 2 ограниченных повтора
        self.assertEqual(self.p('flaky429').chat(MSG)['content'], 'после повтора')

    def test_timeout(self):
        with self.assertRaises(AIError) as cm:
            self.p('slow', timeout=0.3).chat(MSG)
        self.assertEqual(cm.exception.kind, 'timeout')

    def test_bad_json(self):
        with self.assertRaises(AIError) as cm:
            self.p('badjson').chat(MSG)
        self.assertEqual(cm.exception.kind, 'bad_json')

    def test_redirect_not_followed_auth_not_forwarded(self):
        for call in (lambda pv: pv.chat(MSG), lambda pv: pv.list_models()):
            with self.assertRaises(AIError) as cm:
                call(self.p('redirect'))
            self.assertEqual(cm.exception.kind, 'redirect')
        self.assertEqual(self.other.requests, [])

    def test_no_key(self):
        os.environ.pop('CARTALYZE_API_KEY_GROQ', None)
        pv = create_provider(prof('groq', 'https://api.groq.com/openai/v1'))
        pv._session_key = None
        if keystore.get_key('groq'):
            self.skipTest('В системном keyring есть ключ groq')
        with self.assertRaises(AIError) as cm:
            pv.chat(MSG)
        self.assertEqual(cm.exception.kind, 'no_key')

    def test_no_network(self):
        pv = OpenAICompatibleProvider(prof('custom', 'http://127.0.0.1:9/v1', timeout=2), None)
        with self.assertRaises(AIError) as cm:
            pv.chat(MSG)
        self.assertIn(cm.exception.kind, ('network', 'timeout'))

    def test_key_not_in_repr_or_profile(self):
        pv = self.p('ok')
        self.assertNotIn(KEY, repr(pv))
        self.assertNotIn(KEY, str(pv.profile.to_dict()))

    def test_env_key_ref(self):
        os.environ['CZ_TEST_KEY_REF'] = 'envkey'
        try:
            pv = OpenAICompatibleProvider(prof('custom', self.srv.base('ok'), key_ref='env:CZ_TEST_KEY_REF'))
            pv.chat(MSG)
            self.assertEqual(self.srv.requests[-1]['headers']['authorization'], 'Bearer envkey')
        finally:
            del os.environ['CZ_TEST_KEY_REF']

    def test_endpoint_validation(self):
        for bad in ('http://example.com/v1', 'ftp://x', 'https://user:pw@x.com/v1', 'https://x.com/v1?key=1'):
            with self.assertRaises(AIError):
                OpenAICompatibleProvider(prof('custom', bad))

    def test_missing_model_manual_choice(self):
        pv = OpenAICompatibleProvider(prof('custom', self.srv.base('ok'), model=''), KEY)
        self.assertEqual(pv.list_models(), ['test-model', 'other'])
        with self.assertRaises(AIError) as cm:
            pv.chat(MSG)
        self.assertEqual(cm.exception.kind, 'config')

    def test_ollama(self):
        pv = self.p('ollama', OllamaProvider, 'ollama', key=None, model='llama3.2:3b')
        self.assertIn('llama3.2:3b', pv.list_models())
        self.assertEqual(''.join(pv.stream(MSG)), 'Оллама')
        self.assertEqual(pv.chat(MSG)['content'], 'ответ ollama')
        tools = [{'type': 'function', 'function': {'name': 'list_layers', 'parameters': {'type': 'object'}}}]
        calls = pv.chat(MSG, tools)['tool_calls']
        self.assertEqual(calls[0]['function']['name'], 'list_layers')
        self.assertNotIn('authorization', self.srv.requests[-1]['headers'])

    def test_anthropic(self):
        pv = self.p('anthropic', AnthropicProvider, 'anthropic')
        self.assertEqual(''.join(pv.stream(MSG)), 'Антропик')
        h = self.srv.requests[-1]['headers']
        self.assertEqual(h['x-api-key'], KEY)
        self.assertIn('anthropic-version', h)
        self.assertNotIn('authorization', h)
        tools = [{'type': 'function', 'function': {'name': 'list_layers', 'parameters': {'type': 'object'}}}]
        msg = pv.chat([{'role': 'system', 'content': 'sys'}, *MSG], tools)
        self.assertEqual(msg['tool_calls'][0]['function']['name'], 'list_layers')
        body = self.srv.requests[-1]['body']
        self.assertEqual(body['system'], 'sys')
        self.assertIn('input_schema', body['tools'][0])
        _, conv = AnthropicProvider.convert_messages([
            {'role': 'assistant', 'content': '', 'tool_calls': msg['tool_calls']},
            {'role': 'tool', 'tool_call_id': 'tu_1', 'content': '{}'}])
        self.assertEqual(conv[0]['content'][0]['type'], 'tool_use')
        self.assertEqual(conv[1]['content'][0]['type'], 'tool_result')

    def test_gemini_key_in_header_not_url(self):
        pv = self.p('gemini', GeminiProvider, 'gemini', model='gemini-test')
        self.assertEqual(''.join(pv.stream(MSG)), 'Джемини')
        req = self.srv.requests[-1]
        self.assertEqual(req['headers']['x-goog-api-key'], KEY)
        self.assertNotIn(KEY, req['path'])
        tools = [{'type': 'function', 'function': {'name': 'list_layers', 'parameters': {'type': 'object'}}}]
        self.assertEqual(pv.chat(MSG, tools)['tool_calls'][0]['function']['name'], 'list_layers')
        self.assertEqual(pv.list_models(), ['gemini-test'])

    def test_offline_and_mock_labelled(self):
        off = OfflineProvider()
        self.assertFalse(off.capabilities()['llm'])
        tools = [{'type': 'function', 'function': {'name': 'list_layers'}}]
        self.assertEqual(off.chat([{'role': 'user', 'content': 'покажи слои'}], tools)['tool_calls'][0]['function']
                         ['name'], 'list_layers')
        self.assertIn('Офлайн', off.chat([{'role': 'user', 'content': 'расскажи анекдот'}])['content'])
        m = MockProvider([{'content': 'x'}])
        out = m.chat(MSG)
        self.assertTrue(out['mock'])
        self.assertTrue(out['content'].startswith('[MOCK]'))
        self.assertFalse(m.capabilities()['live'])


if __name__ == '__main__':
    unittest.main()
