"""Точка входа GUI: ``python -m cartalyze.gui.app``.

Ключи: ``--selftest`` (протокол selftest.log), ``--screenshots КАТАЛОГ`` (реальные снимки окна на демо-проекте),
``--demo`` (открыть демонстрационный проект), путь к ``*.czproj`` (открыть проект).
"""
from __future__ import annotations

import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv[1:])
    if '--selftest' in args:
        import tempfile
        import traceback

        from ..selftest import run
        code = 0
        try:
            text = '\n'.join(run())
        except Exception:  # noqa: BLE001 — протокол должен содержать причину, а не окно с трассировкой
            text, code = 'ОШИБКА самопроверки:\n' + traceback.format_exc(), 1  # i18n: skip
        log = Path('selftest.log')
        try:
            log.write_text(text + '\n', encoding='utf-8')     # у оконного exe на Windows нет stdout
        except OSError:                                        # каталог только для чтения
            log = Path(tempfile.gettempdir()) / 'cartalyze_selftest.log'
            log.write_text(text + '\n', encoding='utf-8')
        if sys.stdout is not None:
            print(text)
        return code
    try:                                   # масштаб интерфейса — до создания QApplication
        from ..settings import apply_ui_scale_env
        apply_ui_scale_env()
    except Exception:  # noqa: BLE001 — настройка масштаба не должна мешать запуску
        pass
    from PySide6.QtWidgets import QApplication

    from ..appcore import install_exception_hooks, setup_logging
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName('Cartalyze')
    if '--screenshots' in args:
        i = args.index('--screenshots')
        target = Path(args[i + 1]) if i + 1 < len(args) else Path('screenshots')
        from .screens import capture
        shots = capture(target)
        (target / 'done.txt').write_text(f'{len(shots)}\n', encoding='utf-8')
        return 0
    from ..i18n import set_language, tr
    from ..settings import get as setting
    set_language(str(setting('language') or 'ru'))
    from .main_window import MainWindow, active_window
    setup_logging().info('Запуск Cartalyze')
    window = MainWindow()

    def on_error(text: str) -> None:
        w = active_window() or window
        w.log('err', tr('Непредвиденная ошибка: {error}. Подробности — в журнале.', error=text))
    install_exception_hooks(on_error)
    app.commitDataRequest.connect(window.on_session_end)   # завершение сеанса / Restart Manager установщика
    window.show()
    if '--demo' in args:
        window.make_demo()
    else:
        projects = [a for a in args if a.lower().endswith('.czproj')]
        if projects:
            window.open_project(projects[0])
        else:
            window.check_recovery()          # несохранённая работа после сбоя (автосохранения)
    if window.session_ending:                # сеанс завершён, пока был открыт вопрос при запуске
        setup_logging().info('Завершение работы по запросу системы до начала работы')
        return 0
    code = app.exec()
    setup_logging().info('Завершение работы, код %s', code)
    return code


if __name__ == '__main__':
    sys.exit(main())
