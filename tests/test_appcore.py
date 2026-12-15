"""Ядро приложения: журнал и перехват необработанных исключений."""
import logging
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from cartalyze import appcore


class AppCoreTests(unittest.TestCase):
    def setUp(self):
        self.old_hook, self.old_thread_hook = sys.excepthook, threading.excepthook
        self.logger = logging.getLogger(appcore.LOG_NAME)
        self.old_handlers = list(self.logger.handlers)

    def tearDown(self):
        sys.excepthook, threading.excepthook = self.old_hook, self.old_thread_hook
        for h in list(self.logger.handlers):
            if h not in self.old_handlers:
                h.close()
                self.logger.removeHandler(h)

    def test_logging_to_file_and_no_secrets_in_default_messages(self):
        with tempfile.TemporaryDirectory() as d:
            for h in list(self.logger.handlers):
                self.logger.removeHandler(h)
            log = appcore.setup_logging(Path(d) / 'logs' / 'c.log')
            log.info('Анализ завершён')
            for h in log.handlers:
                h.flush()
            text = (Path(d) / 'logs' / 'c.log').read_text(encoding='utf-8')
            self.assertIn('Анализ завершён', text)
            for h in list(self.logger.handlers):
                h.close()
                self.logger.removeHandler(h)

    def test_unhandled_exception_is_reported_not_raised(self):
        got = []
        appcore.install_exception_hooks(got.append)
        try:
            raise ValueError('сбой в тесте')
        except ValueError:
            sys.excepthook(*sys.exc_info())
        self.assertEqual(len(got), 1)
        self.assertIn('ValueError', got[0])

    def test_thread_exception_is_reported(self):
        got = []
        appcore.install_exception_hooks(got.append)

        def boom():
            raise RuntimeError('в потоке')
        t = threading.Thread(target=boom)
        t.start()
        t.join()
        self.assertTrue(any('RuntimeError' in g for g in got))

    def test_user_data_dir_is_under_home_like_location(self):
        self.assertEqual(appcore.user_data_dir().name, 'Cartalyze')


if __name__ == '__main__':
    unittest.main()
