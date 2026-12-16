"""AI Center (GUI, offscreen) против локальных эмуляторов провайдеров: отправка, потоковый вывод, «Стоп»,
показ ошибок, история с очисткой секретов, переключение профилей, Offline без сети.

Только 127.0.0.1; keyring и переменные окружения с ключами отключены (см. tests.test_ai_providers_e2e).
"""
from __future__ import annotations

import json
import os
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from cartalyze.project import Project  # noqa: E402
from tests import test_ai_providers_e2e as base  # noqa: E402
from tests.ai_fake_servers import FULL_TEXT, PIECES, ProviderEmulator  # noqa: E402
from tests.helpers import write_pair  # noqa: E402

APP = QApplication.instance() or QApplication([])
SESSION_KEY = 'local-session-' + 'credential-7Q2W9E4R'      # не похож на известные форматы: маскируется точно


def pump(pred, limit=10.0) -> bool:
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit:
        APP.processEvents()
        if pred():
            return True
        time.sleep(0.01)
    APP.processEvents()
    return pred()


def finished(ai) -> bool:
    return ai.thread is None or not ai.thread.isRunning()


class AICenterE2ETests(base.IsolatedKeys):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.openai = ProviderEmulator('openai', SESSION_KEY).start()
        cls.anthropic = ProviderEmulator('anthropic', base.KEY, models=('claude-test',)).start()
        cls.ollama = ProviderEmulator('ollama', None, models=('llama3.2:3b',)).start()

    @classmethod
    def tearDownClass(cls):
        for s in (cls.openai, cls.anthropic, cls.ollama):
            s.stop()
        super().tearDownClass()

    def setUp(self):
        for s in (self.openai, self.anthropic, self.ollama):
            s.reset()
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.settings = QSettings(str(self.dir / 's.ini'), QSettings.Format.IniFormat)
        ref, mov, *_ = write_pair(self.dir / 'm')
        self.project = Project('AI E2E')
        self.project.add_layer(ref, 'Эталон', 'reference')
        self.project.add_layer(mov, 'Совмещаемая', 'moving')
        self.logs: list[str] = []
        self.centers = []

    def tearDown(self):
        for s in (self.openai, self.anthropic, self.ollama):
            s.httpd.release.set()
            s.httpd.gate.set()
        for ai in self.centers:
            if ai.thread is not None:
                ai.stop()
                ai.thread.wait(5000)
        self.tmp.cleanup()
        super().tearDown()

    def center(self, project=None):
        from cartalyze.gui.ai_center import AICenter
        ai = AICenter(project or self.project, self.settings)
        ai.log.connect(lambda lvl, msg: self.logs.append(f'{lvl}: {msg}'))
        self.centers.append(ai)
        return ai

    def configure(self, ai, provider, endpoint, model, key=None):
        ai.provider.setCurrentIndex(ai.provider.findData(provider))
        ai.endpoint.setText(endpoint)
        ai.model.setEditText(model)
        if key:
            self.assertEqual(ai.set_api_key(key, persist=False), 'session')

    def send(self, ai, text):
        ai.input.setText(text)
        ai.send()

    def assert_no_secret(self, ai, *secrets):
        self.settings.sync()
        blobs = [ai.chat.toHtml(), ai.conn.text(), ai.key_status.text(), '\n'.join(self.logs),
                 json.dumps(self.project.extra, ensure_ascii=False, default=str),
                 Path(self.settings.fileName()).read_text(encoding='utf-8')]
        for blob in blobs:
            for s in secrets:
                self.assertNotIn(s, blob)

    # ------------------------------------------------------------------------------------------------
    def test_send_streams_incrementally(self):
        ai = self.center()
        self.configure(ai, 'custom', self.openai.base('gated'), 'test-model', SESSION_KEY)
        self.send(ai, 'привет')
        self.assertTrue(pump(lambda: PIECES[0] in ai.chat.toPlainText()))
        self.assertFalse(self.openai.gate.is_set())             # остальное сервер ещё не отправил…
        self.assertTrue(ai.thread.isRunning())                   # …а первый фрагмент уже на экране
        self.assertTrue(ai.stop_btn.isEnabled())
        self.assertFalse(ai.send_btn.isEnabled())
        self.assertIn('▌', ai.chat.toPlainText())
        self.openai.gate.set()
        self.assertTrue(pump(lambda: finished(ai)))
        pump(lambda: False, 0.1)
        text = ai.chat.toPlainText()
        self.assertIn(FULL_TEXT, text)
        self.assertNotIn('▌', text)
        self.assertEqual(text.count(FULL_TEXT), 1)
        self.assertTrue(ai.send_btn.isEnabled())
        self.assertFalse(ai.stop_btn.isEnabled())
        self.assertEqual(self.openai.requests[-1]['headers']['authorization'], f'Bearer {SESSION_KEY}')
        self.assertTrue(self.project.extra.get('ai_history'))
        self.assert_no_secret(ai, SESSION_KEY)

    def test_stop_button_cancels_stream(self):
        ai = self.center()
        self.configure(ai, 'custom', self.openai.base('stall_stream'), 'test-model', SESSION_KEY)
        self.send(ai, 'долгий ответ')
        self.assertTrue(pump(lambda: PIECES[0] in ai.chat.toPlainText()))
        t0 = time.monotonic()
        ai.stop_btn.click()
        self.assertTrue(pump(lambda: finished(ai), 3.0))
        elapsed = time.monotonic() - t0
        pump(lambda: False, 0.1)
        self.assertLess(elapsed, 2.0, f'«Стоп» сработал за {elapsed:.2f} с')
        self.assertIn('[ответ прерван]', ai.chat.toPlainText())
        self.assertTrue(ai.send_btn.isEnabled())
        self.assertFalse(ai.stop_btn.isEnabled())
        self.assertTrue(pump(lambda: any(e[0] == 'client_closed' for e in self.openai.events), 3.0))
        self.assertTrue(pump(lambda: not base.cancel_threads(), 3.0))
        self.assertEqual(ai.session.history, [])                 # прерванный ход не попал в историю модели
        self.openai.httpd.release.set()
        ai.endpoint.setText(self.openai.base('ok'))              # после остановки чат снова работает
        ai.session = None
        self.send(ai, 'ещё раз')
        self.assertTrue(pump(lambda: finished(ai) and FULL_TEXT in ai.chat.toPlainText()))

    def test_error_display_once_and_key_not_shown(self):
        ai = self.center()
        self.configure(ai, 'anthropic', self.anthropic.base('ok'), 'claude-test', base.WRONG)
        self.send(ai, 'привет')
        self.assertTrue(pump(lambda: finished(ai)))
        pump(lambda: False, 0.1)
        text = ai.chat.toPlainText()
        self.assertEqual(text.count('Ключ API отклонён'), 1, text)
        self.assertIn('auth', text)
        self.assertTrue(ai.send_btn.isEnabled())
        self.assert_no_secret(ai, base.WRONG)
        ai2 = self.center()
        self.configure(ai2, 'custom', self.openai.base('e500'), 'test-model', SESSION_KEY)
        self.send(ai2, 'привет')
        self.assertTrue(pump(lambda: finished(ai2)))
        pump(lambda: False, 0.1)
        self.assertEqual(ai2.chat.toPlainText().count('Ошибка сервера (HTTP 500)'), 1)
        self.assert_no_secret(ai2, SESSION_KEY)

    def test_history_persisted_with_redaction(self):
        ai = self.center()
        self.configure(ai, 'custom', self.openai.base('ok'), 'test-model', SESSION_KEY)
        self.send(ai, f'мой ключ {SESSION_KEY}, ещё password=hunter2secret и {base.KEY}')
        self.assertTrue(pump(lambda: finished(ai)))
        pump(lambda: False, 0.1)
        hist = json.dumps(self.project.extra['ai_history'], ensure_ascii=False)
        for secret in (SESSION_KEY, 'hunter2secret', base.KEY):
            self.assertNotIn(secret, hist)
        self.assertIn('[секрет скрыт]', hist)
        self.assertIn(FULL_TEXT, hist)
        path = self.project.save(self.dir / 'проект.czproj')
        raw = path.read_text(encoding='utf-8')
        for secret in (SESSION_KEY, 'hunter2secret', base.KEY):
            self.assertNotIn(secret, raw)
        loaded = Project.load(path)
        ai2 = self.center(loaded)
        restored = ai2.chat.toPlainText()
        self.assertIn('Восстановлена история', restored)
        self.assertIn('[секрет скрыт]', restored)
        self.assertIn(FULL_TEXT, restored)
        self.configure(ai2, 'custom', self.openai.base('ok'), 'test-model', SESSION_KEY)
        self.openai.reset()
        self.send(ai2, 'продолжим')                             # восстановленная история уходит модели
        self.assertTrue(pump(lambda: finished(ai2)))
        sent = self.openai.requests[-1]['body']['messages']
        self.assertEqual([m['role'] for m in sent], ['system', 'user', 'assistant', 'user'])
        self.assertNotIn(SESSION_KEY, json.dumps(sent, ensure_ascii=False))

    def test_profile_switching_routes_to_right_server(self):
        ai = self.center()
        self.configure(ai, 'ollama', self.ollama.base('ok'), 'llama3.2:3b')
        self.assertTrue(ai.create_profile('Локальный'))
        self.configure(ai, 'custom', self.openai.base('ok'), 'test-model')
        self.assertTrue(ai.create_profile('Свой сервер'))
        ai.set_api_key(SESSION_KEY, persist=False)
        for name, srv, other, path in (('Локальный', self.ollama, self.openai, '/ok/api/chat'),
                                       ('Свой сервер', self.openai, self.ollama, '/ok/v1/chat/completions'),
                                       ('Локальный', self.ollama, self.openai, '/ok/api/chat')):
            with self.subTest(profile=name):
                srv.reset()
                other.reset()
                self.assertTrue(ai.select_profile(name))
                self.assertIsNone(ai.session)                    # смена профиля — новый сеанс
                self.send(ai, f'вопрос для {name}')
                self.assertTrue(pump(lambda: finished(ai)))
                pump(lambda: False, 0.1)
                self.assertEqual([r['path'] for r in srv.requests if r['method'] == 'POST'], [path])
                self.assertEqual(other.requests, [])
        self.assertEqual(ai.chat.toPlainText().count(FULL_TEXT), 3)
        for p in ai.profiles():
            self.assertEqual(set(p), {'name', 'provider', 'endpoint', 'model'})
        self.assert_no_secret(ai, SESSION_KEY)

    def test_offline_mode_without_network(self):
        attempts = []

        def deny(*a, **k):
            attempts.append(a)
            raise OSError('сеть запрещена в этом тесте')
        with mock.patch.object(socket.socket, 'connect', deny), mock.patch('socket.create_connection', deny):
            ai = self.center()
            ai.provider.setCurrentIndex(ai.provider.findData('offline'))
            self.send(ai, 'покажи слои')
            self.assertTrue(pump(lambda: finished(ai), 30))
            pump(lambda: False, 0.1)
        text = ai.chat.toPlainText()
        self.assertIn('Офлайн-режим (без LLM)', text)
        self.assertIn('list_layers', ai.chat.toHtml())
        self.assertIn('Эталон', text)
        self.assertEqual(attempts, [])


if __name__ == '__main__':
    unittest.main()
