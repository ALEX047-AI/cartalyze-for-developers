# Руководство разработчика

Структура — в [ARCHITECTURE.md](../ARCHITECTURE.md). Основные точки входа: `cartalyze.analysis.run_analysis` (вычисление), `cartalyze.project.Project` (состояние), `cartalyze.assistant.tools.ToolRegistry` (команды помощника), `cartalyze.gui.main_window.MainWindow`.

- Новый метод сравнения: добавьте функцию-маску, зарегистрируйте имя в `analysis.METHODS`/`METHOD_NOTES`, дополните `gui/panels.METHOD_TITLES` и тесты.
- Новый инструмент помощника: `Tool` с JSON-схемой (`additionalProperties` запрещены схемой), функция возвращает только реальные данные; изменяющие инструменты помечаются `needs_confirmation=True`.
- Длительная работа: `TaskThread` + `CancelToken.check()` между этапами.
- Стиль: PEP 8, type hints, `pathlib`, `ruff check .` (правила в `ruff.toml`; длинные строки унаследованного кода P4.x исключены).
- Запуск тестов GUI без дисплея: `QT_QPA_PLATFORM=offscreen`.
