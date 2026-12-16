"""Сквозная проверка всех AI-провайдеров через локальные эмуляторы их протоколов (tests/ai_fake_servers.py).

Только 127.0.0.1: реальные облачные сервисы не вызываются, ключи — фиктивные строки, собираемые во время
выполнения. Системное хранилище ключей (keyring) и переменные окружения с ключами на время тестов отключены,
чтобы ни один настоящий ключ не мог быть прочитан.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from cartalyze.ai.agent import AgentSession, StructuredOutputError
from cartalyze.ai.providers import AIError, MockProvider, OfflineProvider, create_provider, default_profile
from cartalyze.ai.tools import MAX_RESULT_CHARS, Tool, ToolContext
from cartalyze.assistant.mistral import AssistantError, MistralClient, MistralConfig
from cartalyze.project import Project
from cartalyze.tasks import Cancelled, CancelToken
from tests.ai_fake_servers import FULL_TEXT, PIECES, BlackholeListener, ProviderEmulator
from tests.helpers import write_pair

KEY = 'sk-e2e-' + 'LOCALONLY' + '-0123456789abcdef'          # фиктивный ключ (только для эмулятора)
WRONG = 'sk-wrong-' + 'NOTAKEY' + '-fedcba9876543210'
MSG = [{'role': 'user', 'content': 'привет'}]
# провайдер Cartalyze -> (протокол эмулятора, модель)
PROVIDERS = {
    'mistral': ('openai', 'test-model'), 'groq': ('openai', 'test-model'), 'openrouter': ('openai', 'test-model'),
    'custom': ('openai', 'test-model'), 'ollama': ('ollama', 'llama3.2:3b'),
    'anthropic': ('anthropic', 'claude-test'), 'gemini': ('gemini', 'gemini-test'),
}
KEY_ENV = ('MISTRAL_API_KEY', 'CARTALYZE_API_KEY_GROQ', 'CARTALYZE_API_KEY_OPENROUTER', 'CARTALYZE_API_KEY_CUSTOM',
           'CARTALYZE_API_KEY_ANTHROPIC', 'CARTALYZE_API_KEY_GEMINI', 'CARTALYZE_API_KEY_OLLAMA')
CHAT_PATH = {'openai': '/chat/completions', 'anthropic': '/messages', 'ollama': '/api/chat',
             'gemini': ':generateContent'}


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.records: list[str] = []

    def emit(self, record):
        try:
            self.records.append(record.getMessage())
        except Exception:  # noqa: BLE001
            self.records.append(str(record.msg))


def cancel_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == 'cartalyze-ai-cancel' and t.is_alive()]


def wait_until(pred, limit=3.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


class IsolatedKeys(unittest.TestCase):
    """Без keyring и переменных окружения с ключами; журнал перехватывается и проверяется на утечку ключа."""

    @classmethod
    def setUpClass(cls):
        cls._patches = [mock.patch('cartalyze.assistant.keystore._keyring', return_value=None),
                        mock.patch.dict('cartalyze.assistant.keystore._session_keys', {}, clear=True),
                        mock.patch.dict(os.environ, {k: '' for k in KEY_ENV})]
        for p in cls._patches:
            p.start()
        cls.log = _Capture()
        root = logging.getLogger()
        cls._old_level = root.level
        root.addHandler(cls.log)
        root.setLevel(logging.DEBUG)

    @classmethod
    def tearDownClass(cls):
        root = logging.getLogger()
        root.removeHandler(cls.log)
        root.setLevel(cls._old_level)
        for p in reversed(cls._patches):
            p.stop()

    def tearDown(self):
        text = '\n'.join(self.log.records)
        self.assertNotIn(KEY, text)
        self.assertNotIn(WRONG, text)


class ProviderE2ETests(IsolatedKeys):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.servers = {
            'openai': ProviderEmulator('openai', KEY).start(),
            'anthropic': ProviderEmulator('anthropic', KEY, models=('claude-test',)).start(),
            'gemini': ProviderEmulator('gemini', KEY, models=('gemini-test',)).start(),
            'ollama': ProviderEmulator('ollama', None, models=('llama3.2:3b',)).start(),
        }
        cls.other = ProviderEmulator('openai', KEY).start()
        for s in cls.servers.values():
            s.httpd.other_port = cls.other.port

    @classmethod
    def tearDownClass(cls):
        for s in (*cls.servers.values(), cls.other):
            s.stop()
        super().tearDownClass()

    def setUp(self):
        for s in (*self.servers.values(), self.other):
            s.reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / 'проект'
        self.root.mkdir()
        self.project = Project('E2E')

    def tearDown(self):
        for s in self.servers.values():
            s.httpd.release.set()
            s.httpd.gate.set()
        self.tmp.cleanup()
        super().tearDown()

    # --- помощники
    def srv(self, name) -> ProviderEmulator:
        return self.servers[PROVIDERS[name][0]]

    def make(self, name, scenario, key=KEY, timeout=5.0, model=None, retries=None):
        proto, default_model = PROVIDERS[name]
        prof = default_profile(name, endpoint=self.servers[proto].base(scenario), model=model or default_model,
                               timeout=timeout)
        pv = create_provider(prof, None if name == 'ollama' else key)
        pv.backoff = 0.01
        if retries is not None:
            pv.max_retries = retries
        return pv

    def session(self, pv, **kw) -> AgentSession:
        self.events: list[tuple[str, dict]] = []
        return AgentSession(pv, ToolContext(self.project, root=self.root),
                            on_event=lambda k, d: self.events.append((k, d)), **kw)

    def assert_no_key(self, *objs):
        for o in objs:
            self.assertNotIn(KEY, str(o))
            self.assertNotIn(WRONG, str(o))

    # ======================================================================= обычный ответ, модели, заголовки
    def test_normal_answer_models_and_auth_headers(self):
        for name, (proto, model) in PROVIDERS.items():
            with self.subTest(provider=name):
                srv = self.srv(name)
                srv.reset()
                pv = self.make(name, 'ok')
                self.assertEqual(pv.chat(MSG)['content'], 'Ответ эмулятора')
                req = srv.requests[-1]
                self.assertIn(CHAT_PATH[proto], req['path'])
                h = req['headers']
                if proto == 'openai':
                    self.assertEqual(h['authorization'], f'Bearer {KEY}')
                    self.assertEqual(req['body']['model'], model)
                    self.assertFalse(req['body'].get('stream'))
                elif proto == 'anthropic':
                    self.assertEqual(h['x-api-key'], KEY)
                    self.assertEqual(h['anthropic-version'], '2023-06-01')
                    self.assertNotIn('authorization', h)
                elif proto == 'gemini':
                    self.assertEqual(h['x-goog-api-key'], KEY)
                    self.assertNotIn(KEY, req['path'])
                    self.assertIn('/models/gemini-test:generateContent', req['path'])
                else:
                    self.assertNotIn('authorization', h)
                    self.assertIs(req['body']['stream'], False)
                if name == 'openrouter':
                    self.assertEqual(h.get('x-title'), 'Cartalyze')
                self.assertIn(model, pv.list_models())
                v = pv.validate_connection()
                self.assertTrue(v['reachable'])
                self.assertTrue(v['model_listed'])

    # ======================================================================= поток
    def test_streaming_is_incremental_and_ordered(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                srv = self.srv(name)
                srv.reset()
                got, gate_closed_at_first = [], None
                for piece in self.make(name, 'gated').stream(MSG):
                    if not got:
                        gate_closed_at_first = not srv.gate.is_set()
                        sent = [e for e in srv.events if e[0] == 'sent']
                        self.assertEqual(len(sent), 1)         # сервер ещё не отправил остальное
                        srv.gate.set()
                    got.append(piece)
                self.assertTrue(gate_closed_at_first, 'первый фрагмент пришёл только после всего ответа')
                self.assertEqual(got, PIECES)
                self.assertEqual(''.join(got), FULL_TEXT)
                req = srv.requests[-1]
                if PROVIDERS[name][0] == 'gemini':
                    self.assertIn(':streamGenerateContent?alt=sse', req['path'])
                else:
                    self.assertIs(req['body']['stream'], True)

    def test_openai_usage_chunk_with_empty_choices(self):
        for name in ('mistral', 'groq', 'openrouter', 'custom'):
            with self.subTest(provider=name):
                self.assertEqual(''.join(self.make(name, 'usage').stream(MSG)), FULL_TEXT)

    # ======================================================================= отмена
    def test_cancel_mid_stream_stops_promptly_and_closes_connection(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                srv = self.srv(name)
                srv.reset()
                token = CancelToken()
                got = []
                t0 = None
                with self.assertRaises(Cancelled):
                    for piece in self.make(name, 'stall_stream', timeout=20).stream(MSG, token):
                        got.append(piece)
                        threading.Timer(0.1, token.cancel).start()
                        t0 = time.monotonic()
                elapsed = time.monotonic() - t0
                self.assertEqual(got, PIECES[:1])
                self.assertLess(elapsed, 1.5, f'отмена заняла {elapsed:.2f} с')
                self.assertTrue(wait_until(lambda: any(e[0] == 'client_closed' for e in srv.events)),
                                'клиент не закрыл соединение')
                self.assertTrue(wait_until(lambda: not cancel_threads(), 2.0), 'остался поток наблюдателя отмены')

    def test_cancel_while_waiting_for_response_headers(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                srv = self.srv(name)
                srv.reset()
                token = CancelToken()
                threading.Timer(0.2, token.cancel).start()
                t0 = time.monotonic()
                with self.assertRaises(Cancelled):
                    self.make(name, 'stall_headers', timeout=20).chat(MSG, cancel=token)
                self.assertLess(time.monotonic() - t0, 1.5)
                self.assertEqual(len(srv.requests), 1)                  # отмена не повторяется
                self.assertTrue(wait_until(lambda: any(e[0] == 'client_closed' for e in srv.events)))
                self.assertTrue(wait_until(lambda: not cancel_threads(), 2.0))

    def test_cancel_during_tcp_connect(self):
        hole = BlackholeListener()
        try:
            if not hole.connect_stalls():
                self.skipTest('Стек TCP этой ОС отклоняет, а не задерживает соединения сверх backlog')
            prof = default_profile('custom', endpoint=f'http://127.0.0.1:{hole.port}/v1', model='m', timeout=10)
            pv = create_provider(prof, KEY)
            token = CancelToken()
            threading.Timer(0.2, token.cancel).start()
            t0 = time.monotonic()
            with self.assertRaises(Cancelled):
                pv.chat(MSG, cancel=token)
            self.assertLess(time.monotonic() - t0, 1.5)
            self.assertTrue(wait_until(lambda: not cancel_threads(), 2.0))
        finally:
            hole.close()

    # ======================================================================= тайм-ауты
    def test_connect_timeout(self):
        hole = BlackholeListener()
        try:
            if not hole.connect_stalls():
                self.skipTest('Стек TCP этой ОС отклоняет, а не задерживает соединения сверх backlog')
            for name in PROVIDERS:
                with self.subTest(provider=name):
                    proto, model = PROVIDERS[name]
                    suffix = {'openai': '/v1', 'anthropic': '/v1', 'gemini': '/v1beta', 'ollama': ''}[proto]
                    prof = default_profile(name, endpoint=f'http://127.0.0.1:{hole.port}{suffix}', model=model,
                                           timeout=0.3)
                    pv = create_provider(prof, None if name == 'ollama' else KEY)
                    pv.max_retries, pv.backoff = 1, 0.01
                    t0 = time.monotonic()
                    with self.assertRaises(AIError) as cm:
                        pv.chat(MSG)
                    self.assertEqual(cm.exception.kind, 'timeout')
                    self.assertIn('не удалось подключиться к серверу за 0.3 с', str(cm.exception))
                    self.assertEqual(pv.calls, 2)                       # 1 + ограниченный повтор
                    self.assertLess(time.monotonic() - t0, 2.5)
                    self.assert_no_key(cm.exception)
        finally:
            hole.close()

    def test_response_timeout_bounded_retries(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                srv = self.srv(name)
                srv.reset()
                pv = self.make(name, 'stall_headers', timeout=0.4, retries=1)
                t0 = time.monotonic()
                with self.assertRaises(AIError) as cm:
                    pv.chat(MSG)
                self.assertEqual(cm.exception.kind, 'timeout')
                self.assertIn('сервер не ответил за 0.4 с', str(cm.exception))
                self.assertEqual(len(srv.requests), 2)
                self.assertLess(time.monotonic() - t0, 3.0)
                self.assert_no_key(cm.exception)

    def test_read_timeout_mid_stream_not_retried(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                srv = self.srv(name)
                srv.reset()
                got = []
                with self.assertRaises(AIError) as cm:
                    for piece in self.make(name, 'stall_stream', timeout=0.4).stream(MSG):
                        got.append(piece)
                self.assertEqual(cm.exception.kind, 'timeout')
                self.assertIn('нет данных дольше 0.4 с', str(cm.exception))
                self.assertEqual(got, PIECES[:1])
                self.assertEqual(len(srv.requests), 1)                  # начатый поток не повторяется

    # ======================================================================= авторизация
    def test_auth_error_never_leaks_key(self):
        for name in PROVIDERS:
            if name == 'ollama':
                continue                                             # Ollama без ключа: см. test_status_errors
            with self.subTest(provider=name):
                srv = self.srv(name)
                srv.reset()
                pv = self.make(name, 'ok', key=WRONG)
                with self.assertRaises(AIError) as cm:
                    pv.chat(MSG)
                exc = cm.exception
                self.assertEqual(exc.kind, 'auth')
                self.assertIn('Ключ API отклонён', str(exc))
                self.assertIn('Incorrect API key provided', str(exc))   # сообщение сервера показано…
                self.assertIn('[секрет скрыт]', str(exc))               # …но ключ из него вычищен
                self.assert_no_key(exc, repr(exc), exc.args)
                self.assertEqual(len(srv.requests), 1)                  # 401 не повторяется
                with self.assertRaises(AIError) as cm2:
                    list(pv.stream(MSG))
                self.assert_no_key(cm2.exception)
                s = self.session(pv)
                with self.assertRaises(AIError):
                    s.ask('покажи слои')
                self.assert_no_key(self.events, s.history_to_list(), s.transcript, repr(pv), pv.profile.to_dict())
                errs = [d for k, d in self.events if k == 'error']
                self.assertEqual(errs[0]['kind'], 'auth')

    def test_status_errors_classified(self):
        cases = [('e401', 'auth', 'Ключ API отклонён (401)'), ('e403', 'forbidden', 'запрещён (403)'),
                 ('e402', 'billing', '402'), ('e500', 'server', 'HTTP 500'),
                 ('e503', 'server', 'временно недоступны (503)'), ('e429', 'rate_limit', 'лимит запросов (429)'),
                 ('e400', 'http', 'Некорректный запрос (400)')]
        for name in PROVIDERS:
            for sc, kind, text in cases:
                with self.subTest(provider=name, scenario=sc):
                    srv = self.srv(name)
                    srv.reset()
                    with self.assertRaises(AIError) as cm:
                        self.make(name, sc).chat(MSG)
                    self.assertEqual(cm.exception.kind, kind)
                    self.assertIn(text, str(cm.exception))
                    self.assertIn('emulated HTTP', str(cm.exception))   # подробность сервера показана
                    expected = 3 if kind in ('server', 'rate_limit') else 1
                    self.assertEqual(len(srv.requests), expected, 'повторы: только 429/5xx, не более 2')

    def test_model_not_found(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                srv = self.srv(name)
                srv.reset()
                pv = self.make(name, 'ok', model='no-such-model')
                for call in (lambda: pv.chat(MSG), lambda: list(pv.stream(MSG))):
                    with self.assertRaises(AIError) as cm:
                        call()
                    self.assertEqual(cm.exception.kind, 'not_found')
                    self.assertIn('Модель или адрес API не найдены (404)', str(cm.exception))
                    self.assertIn('no-such-model', str(cm.exception))
                self.assertEqual(len(srv.requests), 2)                  # 404 не повторяется
                self.assertFalse(pv.validate_connection()['model_listed'])

    def test_rate_limit_retry_after(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                srv = self.srv(name)
                srv.reset()
                self.assertEqual(self.make(name, 'flaky429').chat(MSG)['content'], 'Ответ эмулятора')
                self.assertEqual(len(srv.requests), 2)
                srv.reset()
                t0 = time.monotonic()
                with self.assertRaises(AIError) as cm:
                    self.make(name, 'ra_long').chat(MSG)
                self.assertLess(time.monotonic() - t0, 1.0)             # Retry-After: 3600 — не ждём
                self.assertEqual(cm.exception.kind, 'rate_limit')
                self.assertEqual(cm.exception.retry_after, 3600)
                self.assertIn('повторите через 3600 с', str(cm.exception))
                self.assertEqual(len(srv.requests), 1)

    # ======================================================================= повреждённые ответы
    def test_malformed_json_and_broken_streams(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                with self.assertRaises(AIError) as cm:
                    self.make(name, 'badjson').chat(MSG)
                self.assertEqual(cm.exception.kind, 'bad_json')
                for sc, kind in (('stream_badjson', 'bad_json'), ('truncated', 'stream_broken'),
                                 ('truncated_chunked', 'stream_broken'), ('stream_error', 'server')):
                    got = []
                    with self.assertRaises(AIError, msg=sc) as cm:
                        for piece in self.make(name, sc).stream(MSG):
                            got.append(piece)
                    self.assertEqual(cm.exception.kind, kind, sc)
                    self.assertLessEqual(len(got), len(PIECES), sc)

    def test_redirect_not_followed_key_not_forwarded(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                self.other.reset()
                pv = self.make(name, 'redirect')
                for call in (lambda: pv.chat(MSG), lambda: list(pv.stream(MSG))):
                    with self.assertRaises(AIError) as cm:
                        call()
                    self.assertEqual(cm.exception.kind, 'redirect')
                self.assertEqual(self.other.requests, [])

    # ======================================================================= инструменты
    def _tool_round(self, name, plan, confirm=lambda _m: False, extra_tool: Tool | None = None):
        srv = self.srv(name)
        srv.reset()
        srv.httpd.tool_plan = plan
        s = self.session(self.make(name, 'tools'), confirm=confirm)
        if extra_tool is not None:
            s.registry.tools[extra_tool.name] = extra_tool
        answer = s.ask('выполни')
        self.assertEqual(len(srv.tool_feedback), 1, 'результат инструмента не вернулся модели')
        return answer, srv.tool_feedback[0], s

    def test_tool_valid_call_executes(self):
        ref, *_ = write_pair(self.root / 'img')
        self.project.add_layer(ref, 'Слой A', 'reference')
        for name in PROVIDERS:
            with self.subTest(provider=name):
                answer, fb, s = self._tool_round(name, [('list_layers', {})])
                self.assertIn('"ok": true', fb[0])
                self.assertIn('Слой A', fb[0])
                self.assertIn('untrusted_data', fb[0])                  # результат передан как данные
                rid = [d for k, d in self.events if k == 'tool_card' and d['status'] == 'finished'][0]['result_id']
                self.assertIn(rid, answer)
                self.assertIn(rid, s.context.runner.results)

    def test_tool_unknown_refused(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                _a, fb, _s = self._tool_round(name, [('run_shell', {'cmd': 'del /s *'})])
                self.assertIn('Неизвестный инструмент', fb[0])
                self.assertIn('"rejected": true', fb[0])

    def test_tool_invalid_args_refused(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                _a, fb, _s = self._tool_round(name, [('inspect_crs', {'layer_id': 123}),
                                                     ('run_registration', {'mode': 'orb', 'extra': 1}),
                                                     ('run_experiment', {'key': 'refinement', 'repeats': 99})])
                self.assertEqual(len(fb), 3)
                for r in fb:
                    self.assertIn('Недопустимые аргументы', r)
        _a, fb, _s = self._tool_round('custom', [('inspect_crs', '{"layer_id": ')])   # битый JSON (OpenAI)
        self.assertIn('Недопустимые аргументы', fb[0])

    def test_tool_path_traversal_refused(self):
        asked = []
        for name in PROVIDERS:
            with self.subTest(provider=name):
                _a, fb, _s = self._tool_round(
                    name, [('export_report', {'filename': '../../outside.html', 'overwrite': True}),
                           ('export_report', {'filename': '..\\..\\outside.html'}),
                           ('export_report', {'filename': 'C:/Windows/evil.html'}),
                           ('export_report', {'filename': '/tmp/evil.html'})],
                    confirm=lambda m: asked.append(m) or True)
                self.assertEqual(len(fb), 4)
                for r in fb:
                    self.assertIn('"ok": false', r)
                    self.assertTrue('вне каталога проекта' in r or 'Недопустимые аргументы' in r, r)
                self.assertEqual(asked, [], 'опасный путь дошёл до подтверждения')
        self.assertFalse((self.root.parent.parent / 'outside.html').exists())
        self.assertFalse((self.root.parent / 'outside.html').exists())

    def test_tool_output_size_limited(self):
        big = Tool('big_dump', 'Большой результат (тест)', {'type': 'object', 'properties': {}},
                   lambda _c, _a, _t: {'blob': 'Ж' * 50_000, 'quote': '"' * 2000})
        for name in PROVIDERS:
            with self.subTest(provider=name):
                _a, fb, s = self._tool_round(name, [('big_dump', {})], extra_tool=big)
                self.assertIn('truncated', fb[0])
                self.assertLess(len(fb[0]), MAX_RESULT_CHARS * 2 + 500)
                body = json.dumps(self.srv(name).requests[-1]['body'], ensure_ascii=False)
                self.assertLess(len(body), s.max_context_chars + 20_000)

    def test_modify_tool_ids_unique_across_turns(self):
        """Ollama и Gemini не дают id вызовов: повторная команда в новом ходе не должна считаться «повтором»."""
        for name in PROVIDERS:
            with self.subTest(provider=name):
                self.project.annotations.clear()
                srv = self.srv(name)
                srv.reset()
                srv.httpd.tool_plan = [('create_annotation', {'kind': 'note', 'rect': [1, 2, 0, 0], 'text': 'x'})]
                s = self.session(self.make(name, 'tools'), confirm=lambda _m: True)
                s.ask('добавь заметку')
                s.ask('добавь ещё одну')
                self.assertEqual(len(self.project.annotations), 2)
                self.assertFalse(any('replayed' in r for fb in srv.tool_feedback for r in fb))

    # ======================================================================= структурированный ответ
    def test_structured_answer_schema(self):
        schema = {'type': 'object', 'required': ['layer', 'count'], 'additionalProperties': False,
                  'properties': {'layer': {'type': 'string'}, 'count': {'type': 'integer'}}}
        for name in PROVIDERS:
            with self.subTest(provider=name):
                srv = self.srv(name)
                srv.reset()
                srv.httpd.script = ['Вот ответ без JSON', '```json\n{"layer": "A", "count": 3}\n```']
                s = self.session(self.make(name, 'script'))
                self.assertEqual(s.ask_structured('сколько', schema), {'layer': 'A', 'count': 3})
                self.assertEqual(len(srv.requests), 2)                  # один повтор с перечнем ошибок
                srv.reset()
                srv.httpd.script = ['{"layer": 1}', '{"layer": "A", "count": 1, "extra": true}']
                with self.assertRaises(StructuredOutputError) as cm:
                    s.ask_structured('сколько', schema)
                self.assertTrue(any('лишнее поле' in e for e in cm.exception.errors))
                self.assertEqual(len(srv.requests), 2)

    # ======================================================================= история после сбоя
    def test_history_consistent_after_cancel_and_error(self):
        for name in PROVIDERS:
            with self.subTest(provider=name):
                srv = self.srv(name)
                srv.reset()
                s = self.session(self.make(name, 'ok'))
                self.assertEqual(s.ask('первый'), 'Ответ эмулятора')
                before = list(s.history)
                s.provider.profile = default_profile(name, endpoint=srv.base('stall_headers'),
                                                     model=PROVIDERS[name][1], timeout=20)
                token = CancelToken()
                threading.Timer(0.15, token.cancel).start()
                with self.assertRaises(Cancelled):
                    s.ask('второй', token)
                self.assertEqual(s.history, before)
                s.provider.profile = default_profile(name, endpoint=srv.base('e500'), model=PROVIDERS[name][1])
                with self.assertRaises(AIError):
                    s.stream_reply('третий')
                self.assertEqual(s.history, before)
                s.provider.profile = default_profile(name, endpoint=srv.base('ok'), model=PROVIDERS[name][1])
                self.assertEqual(s.ask('четвёртый'), 'Ответ эмулятора')  # эмулятор принял историю
                self.assertEqual([m['content'] for m in s.history if m['role'] == 'user'], ['первый', 'четвёртый'])

    def test_tool_loop_then_cancel_keeps_history_valid(self):
        """Отмена после tool_calls: в истории не остаётся вызовов без результатов (иначе 400 у OpenAI)."""
        srv = self.srv('custom')
        srv.reset()
        srv.httpd.tool_plan = [('list_layers', {})]
        s = self.session(self.make('custom', 'tools'))
        token = CancelToken()
        orig = s.registry.call

        def call_then_cancel(*a, **k):
            out = orig(*a, **k)
            token.cancel()
            return out
        s.registry.call = call_then_cancel
        with self.assertRaises(Cancelled):
            s.ask('слои', token)
        self.assertEqual(s.history, [])
        s.registry.call = orig
        srv.httpd.tool_plan = []
        s.provider.profile = default_profile('custom', endpoint=srv.base('ok'), model='test-model')
        self.assertEqual(s.ask('ещё раз'), 'Ответ эмулятора')


class LegacyMistralClientTests(IsolatedKeys):
    """Унаследованный клиент RC.4 (настройки «Помощник ИИ»): OpenAI-совместимый протокол без потока."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.srv = ProviderEmulator('openai', KEY).start()
        cls.other = ProviderEmulator('openai', KEY).start()
        cls.srv.httpd.other_port = cls.other.port

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.other.stop()
        super().tearDownClass()

    def setUp(self):
        self.srv.reset()
        self.other.reset()

    def client(self, scenario, key=KEY, timeout=5.0, model='test-model'):
        return MistralClient(MistralConfig(self.srv.base(scenario), model, timeout), api_key=key)

    def test_ok_tools_and_check(self):
        self.assertEqual(self.client('ok').chat(MSG)['content'], 'Ответ эмулятора')
        self.assertEqual(self.srv.requests[-1]['headers']['authorization'], f'Bearer {KEY}')
        self.assertTrue(self.client('ok').check_connection()['model_listed'])
        self.srv.httpd.tool_plan = [('list_layers', {})]
        msg = self.client('tools').chat(MSG, [{'type': 'function', 'function': {'name': 'list_layers'}}])
        self.assertEqual(msg['tool_calls'][0]['function']['name'], 'list_layers')

    def test_errors(self):
        for sc, kind in (('e401', 'auth'), ('e403', 'auth'), ('e402', 'billing'), ('e429', 'rate_limit'),
                         ('e500', 'server'), ('badjson', 'server'), ('redirect', 'redirect')):
            with self.subTest(scenario=sc):
                with self.assertRaises(AssistantError) as cm:
                    self.client(sc).chat(MSG)
                self.assertEqual(cm.exception.kind, kind)
                self.assertNotIn(KEY, str(cm.exception))
        self.assertEqual(self.other.requests, [], 'ключ ушёл по перенаправлению')
        with self.assertRaises(AssistantError) as cm:
            self.client('ok', key=WRONG).chat(MSG)
        self.assertEqual(cm.exception.kind, 'auth')
        self.assertNotIn(WRONG, str(cm.exception))
        with self.assertRaises(AssistantError) as cm:
            self.client('ok', model='nope').chat(MSG)
        self.assertEqual(cm.exception.kind, 'http')
        self.assertIn('404', str(cm.exception))

    def test_timeout(self):
        t0 = time.monotonic()
        with self.assertRaises(AssistantError) as cm:
            self.client('stall_headers', timeout=0.4).chat(MSG)
        self.assertEqual(cm.exception.kind, 'timeout')
        self.assertLess(time.monotonic() - t0, 2.0)


class NoNetworkModesTests(unittest.TestCase):
    """Offline и Mock не открывают сетевых соединений."""

    def test_offline_and_mock_make_no_connections(self):
        attempts = []

        def deny(*a, **k):
            attempts.append(a)
            raise OSError('сеть запрещена в этом тесте')
        with mock.patch.object(socket.socket, 'connect', deny), mock.patch('socket.create_connection', deny):
            s = AgentSession(OfflineProvider(), ToolContext(Project('O')))
            self.assertIn('Офлайн-режим', s.ask('покажи слои'))
            m = AgentSession(MockProvider([{'content': 'раз два'}]), ToolContext(Project('M')))
            self.assertEqual(m.stream_reply('x').strip(), '[MOCK] раз два')
        self.assertEqual(attempts, [])


if __name__ == '__main__':
    unittest.main()
