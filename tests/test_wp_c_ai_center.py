"""WP-C: AI Center — потоковый ответ без блокировки UI, история в проекте, профили, ключ в хранилище (offscreen)."""
from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from cartalyze.project import Project  # noqa: E402

from .helpers import write_pair  # noqa: E402

APP = QApplication.instance() or QApplication([])


def wait_thread(thread, timeout=60.0) -> None:
    t0 = time.time()
    while thread is not None and thread.isRunning() and time.time() - t0 < timeout:
        APP.processEvents()
        time.sleep(0.01)
    for _ in range(20):
        APP.processEvents()


class SlowSession:
    """Сеанс-заглушка: отдаёт фрагменты с паузой, пока GUI-поток должен оставаться отзывчивым."""

    def __init__(self) -> None:
        self.provider = SimpleNamespace(is_external=False, name='fake')
        self.consent_external = False
        self.history: list = []
        self.transcript: list = []
        self.release = threading.Event()

    def stream_turn(self, text, on_chunk, cancel=None):
        on_chunk('Первый ')
        self.release.wait(10)
        on_chunk('второй.')
        self.history += [{'role': 'user', 'content': text}, {'role': 'assistant', 'content': 'Первый второй.'}]
        return 'Первый второй.'

    def history_to_list(self):
        return list(self.history)


class AICenterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.settings = QSettings(str(self.dir / 's.ini'), QSettings.Format.IniFormat)
        ref, mov, *_ = write_pair(self.dir / 'm')
        self.project = Project('AI')
        self.project.add_layer(ref, 'Эталон', 'reference')
        self.project.add_layer(mov, 'Совмещаемая', 'moving')

    def tearDown(self):
        self.tmp.cleanup()

    def center(self):
        from cartalyze.gui.ai_center import AICenter
        return AICenter(self.project, self.settings)

    def test_offline_tool_table_and_history_roundtrip(self):
        ai = self.center()
        ai.provider.setCurrentIndex(ai.provider.findData('offline'))
        ai.input.setText('покажи слои')
        ai.send()
        wait_thread(ai.thread)
        html = ai.chat.toHtml()
        self.assertIn('Инструмент', html)
        self.assertIn('list_layers', html)
        self.assertIn('result_id', html)
        self.assertTrue(ai.send_btn.isEnabled())
        self.assertEqual(html.count('Офлайн-режим (без LLM)'), 1)            # ответ не задублирован
        from cartalyze.ai import agent
        if not hasattr(agent, 'save_history'):
            self.skipTest('ai.agent.save_history отсутствует')
        self.assertTrue(self.project.extra.get('ai_history'))
        ai2 = self.center()                                                  # новое окно на том же проекте
        self.assertIn('Восстановлена история', ai2.chat.toPlainText())
        self.assertIn('покажи слои', ai2.chat.toPlainText())
        ai2.clear_chat()
        self.assertNotIn('покажи слои', ai2.chat.toPlainText())
        hist = self.project.extra.get('ai_history')
        self.assertTrue(not hist or not (hist.get('messages') if isinstance(hist, dict) else hist))

    def test_mock_streams_and_is_marked(self):
        ai = self.center()
        ai.provider.setCurrentIndex(ai.provider.findData('mock'))
        chunks = []
        orig = ai._stream_chunk
        ai._stream_chunk = lambda t: (chunks.append(t), orig(t))
        ai.input.setText('привет')
        ai.send()
        wait_thread(ai.thread)
        self.assertGreater(len(chunks), 0)
        text = ai.chat.toPlainText()
        self.assertIn('[MOCK]', text)
        self.assertNotIn('▌', text)                                          # курсор потока убран
        self.assertEqual(text.count('[MOCK]'), 1)

    def test_streaming_does_not_block_ui(self):
        ai = self.center()
        fake = SlowSession()
        ai.session = fake
        ai.input.setText('вопрос')
        ai.send()
        t0 = time.time()
        while 'Первый' not in ai.chat.toPlainText() and time.time() - t0 < 10:
            APP.processEvents()
            time.sleep(0.01)
        self.assertTrue(ai.thread.isRunning())                               # ответ ещё идёт…
        self.assertIn('Первый', ai.chat.toPlainText())                       # …а фрагмент уже показан
        self.assertTrue(ai.stop_btn.isEnabled())
        fake.release.set()
        wait_thread(ai.thread)
        self.assertIn('Первый второй.', ai.chat.toPlainText())
        self.assertFalse(ai.stop_btn.isEnabled())

    def test_named_profiles_without_keys(self):
        ai = self.center()
        ai.provider.setCurrentIndex(ai.provider.findData('ollama'))
        ai.endpoint.setText('http://localhost:11434')
        ai.model.setEditText('llama3.1')
        self.assertTrue(ai.create_profile('Локальный'))
        self.assertFalse(ai.create_profile('Локальный'))                     # имя занято
        ai.provider.setCurrentIndex(ai.provider.findData('groq'))
        self.assertEqual(ai.current_profile_name(), '')                     # ручная смена — профиль снят
        self.assertTrue(ai.create_profile('Облако'))
        self.assertTrue(ai.select_profile('Локальный'))
        self.assertEqual(ai.provider_key(), 'ollama')
        self.assertEqual(ai.model.currentText(), 'llama3.1')
        self.assertTrue(ai.rename_profile('Локальный', 'Ollama дома'))
        self.assertEqual(ai.current_profile_name(), 'Ollama дома')
        self.assertTrue(ai.delete_profile('Облако'))
        self.assertEqual([p['name'] for p in ai.profiles()], ['Ollama дома'])
        ai2 = self.center()                                                  # выбор сохраняется
        self.assertEqual(ai2.current_profile_name(), 'Ollama дома')
        self.assertEqual(ai2.provider_key(), 'ollama')
        for p in ai.profiles():
            self.assertEqual(set(p), {'name', 'provider', 'endpoint', 'model'})

    def test_key_persist_checkbox_uses_keystore_only(self):
        stored = {}
        fake_kr = SimpleNamespace(set_password=lambda s, a, k: stored.__setitem__(a, k),
                                  get_password=lambda s, a: stored.get(a),
                                  delete_password=lambda s, a: stored.pop(a, None))
        with mock.patch.dict(os.environ), \
                mock.patch('cartalyze.assistant.keystore._keyring', return_value=fake_kr), \
                mock.patch.dict('cartalyze.assistant.keystore._session_keys', {}, clear=True):
            for k in ('MISTRAL_API_KEY', 'CARTALYZE_API_KEY_GROQ'):
                os.environ.pop(k, None)
            ai = self.center()
            ai.provider.setCurrentIndex(ai.provider.findData('groq'))
            self.assertNotIn('BLOCKED', ai.key_status.text())
            self.assertIn('не задан', ai.key_status.text())
            ai.persist_key.setChecked(True)
            self.assertEqual(ai.set_api_key('test-key-not-real'), 'keyring')
            self.assertEqual(stored, {'groq-api-key': 'test-key-not-real'})
            self.assertIn('системное хранилище', ai.key_status.text())
            ai.provider.setCurrentIndex(ai.provider.findData('mistral'))
            self.assertEqual(ai.set_api_key('other-test-key', persist=False), 'session')
            self.assertNotIn('mistral-api-key', stored)
            self.settings.sync()
            text = Path(self.settings.fileName()).read_text(encoding='utf-8')
            self.assertNotIn('test-key-not-real', text)
            self.assertNotIn('other-test-key', text)
        self.assertNotIn('test-key-not-real', str(self.project.extra))


if __name__ == '__main__':
    unittest.main()
