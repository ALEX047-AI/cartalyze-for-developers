"""Точка входа GUI: ``python -m cartalyze.gui.app``."""
from __future__ import annotations

import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv[1:])
    if '--selftest' in args:
        from ..selftest import run
        text = '\n'.join(run())
        Path('selftest.log').write_text(text + '\n', encoding='utf-8')     # у оконного exe на Windows нет stdout
        if sys.stdout is not None:
            print(text)
        return 0
    from PySide6.QtWidgets import QApplication

    from ..appcore import install_exception_hooks, setup_logging
    from .main_window import MainWindow
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName('Cartalyze')
    setup_logging().info('Запуск Cartalyze')
    window = MainWindow()
    install_exception_hooks(lambda text: window.log('err', f'Непредвиденная ошибка: {text}. Подробности — в журнале.'))
    window.show()
    code = app.exec()
    setup_logging().info('Завершение работы, код %s', code)
    return code


if __name__ == '__main__':
    sys.exit(main())
