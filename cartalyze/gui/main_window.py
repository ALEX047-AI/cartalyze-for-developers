"""Главное окно Cartalyze."""
from __future__ import annotations

import sys
import threading
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QSettings, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, appcore  # noqa: F401  (регистрирует NullHandler журнала)
from ..analysis import AnalysisParams, run_analysis
from ..assistant.agent import Assistant
from ..assistant.mistral import AssistantError, MistralClient
from ..assistant.profiles import load_profile, readiness
from ..assistant.tools import Context
from ..export import EXPORT_EXT, ExportError, export_result, export_rois
from ..geo import GeoError, GeoRef, distance_m, parse_crs
from ..io_raster import RasterData, to_rgb_u8
from ..project import PROJECT_SUFFIX, Project, ProjectError
from ..project_ops import (
    UndoStack,
    autosave,
    export_archive,
    import_archive,
    load_recovered,
    recovery_candidates,
    save_with_backup,
    snapshot,
)
from .ai_center import AICenter
from .bottom import BottomPanel
from .dialogs import AboutDialog, AssistantSettingsDialog
from .icons import icon, logo_pixmap
from .panels import (
    AnnotationPanel,
    AssistantPanel,
    ComparisonPanel,
    EnginesPanel,
    LayerPanel,
    RegistrationPanel,
    ResearchPanel,
)
from .preview3d_widget import Preview3DWidget
from .studios import BatchStudio, EpochsStudio, ObjectsStudio, SourceCatalogDialog, StatsStudio, TileSourceDialog
from .theme import PALETTES, stylesheet
from .viewer import MapView
from .workers import TaskThread

REPO_URL = 'https://github.com/ALEX047-AI/Cartalyze'


def docs_file() -> Path | None:
    """Руководство пользователя внутри пакета/сборки; None, если файла нет."""
    roots = [Path(getattr(sys, '_MEIPASS', '')) / 'docs', Path(__file__).resolve().parents[2] / 'docs']
    for r in roots:
        if (r / 'USER_GUIDE.md').is_file():
            return r / 'USER_GUIDE.md'
    return None


class ConfirmBridge(QObject):
    """Подтверждение действия помощника: вызывается из рабочего потока, показывается в GUI-потоке."""
    request = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._event = threading.Event()
        self._answer = False
        self.request.connect(self._show)

    def _show(self, message: str) -> None:
        box = QMessageBox(self.parent())
        box.setWindowTitle('Подтверждение действия помощника')
        box.setText(f'Помощник просит выполнить:\n{message}')
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        self._answer = box.exec() == QMessageBox.StandardButton.Yes
        self._event.set()

    def ask(self, message: str) -> bool:
        self._event.clear()
        self.request.emit(message)
        self._event.wait(timeout=300)
        return self._answer


class MainWindow(QMainWindow):
    def __init__(self, project: Project | None = None, settings: QSettings | None = None) -> None:
        super().__init__()
        self.settings = settings or QSettings('Cartalyze', 'Cartalyze')
        self.project = project or Project()
        self.thread: TaskThread | None = None
        self.assist_thread: TaskThread | None = None
        self.research_thread: TaskThread | None = None
        self.config = load_profile(self.settings, str(self.settings.value('assistant/provider', 'mistral')))
        self._syncing = False
        self.resize(1366, 768)
        self.setMinimumSize(1000, 600)
        self._build()
        self.apply_theme(self.settings.value('theme', 'dark'))
        self._rebuild_project_state()
        self.refresh_assistant_state()

    # ---- построение -------------------------------------------------
    def _build(self) -> None:
        self.layers = LayerPanel(self.project)
        self.registration = RegistrationPanel(self.project)
        self.comparison = ComparisonPanel(self.project)
        self.research = ResearchPanel()
        self.annotations = AnnotationPanel(self.project)
        self.pick_target = ''
        self._roi_first: tuple[float, float] | None = None
        self.assistant_panel = AssistantPanel()
        self.view_ref, self.view_mov, self.view_res = MapView(), MapView(), MapView()
        self.view_ref.set_empty_text('Эталон: назначьте слою роль «Эталон»')
        self.view_mov.set_empty_text('Совмещаемая карта: назначьте слою роль «Совмещаемая»')
        self.view_res.set_empty_text('Результата нет: выполните анализ')

        maps = QSplitter(Qt.Orientation.Horizontal)
        self.maps_splitter = maps
        self.map_boxes = []
        for title, v in (('Эталон', self.view_ref), ('Совмещаемая', self.view_mov)):
            box = QWidget()
            lay = QVBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(0)
            cap = QLabel(title.upper())
            cap.setObjectName('panelhead')
            lay.addWidget(cap)
            lay.addWidget(v)
            maps.addWidget(box)
            self.map_boxes.append(box)
        maps.setStretchFactor(0, 1)
        maps.setStretchFactor(1, 1)

        result_box = QWidget()
        rl = QVBoxLayout(result_box)
        self.res_mode = QComboBox()
        for key, title in (('overlay', 'Наложение различий'), ('swipe', 'Шторка'),
                           ('blend', 'Наложение карт'), ('mask', 'Маска различий'), ('registered', 'Совмещённая карта')):
            self.res_mode.addItem(title, key)
        self.res_mode.currentIndexChanged.connect(self.update_result_view)
        self.res_slider = QSlider(Qt.Orientation.Horizontal)
        self.res_slider.setRange(0, 100)
        self.res_slider.setValue(50)
        self.res_slider.valueChanged.connect(self.update_result_view)
        rl.addLayout(self._row(QLabel('Режим'), self.res_mode, QLabel('Положение / прозрачность'), self.res_slider))
        rl.addWidget(self.view_res, 1)

        self.tabs = QTabWidget()
        self.tabs.addTab(maps, 'Карты и регистрация')
        self.tabs.addTab(result_box, 'Результат')
        self.preview3d = Preview3DWidget()
        self.tabs.addTab(self.preview3d, '3D (базовый просмотр)')
        self.tabs.addTab(self.research, 'Исследования')
        # 2.0: новые рабочие пространства (вкладки 4..8)
        self.objects_studio = ObjectsStudio(self.project)
        self.epochs_studio = EpochsStudio(self.project)
        self.stats_studio = StatsStudio(self.project)
        self.ai_center = AICenter(self.project, self.settings, confirm=lambda m: self.confirm_bridge.ask(m))
        self.batch_studio = BatchStudio()
        for page, title in ((self.objects_studio, 'Объекты'), (self.epochs_studio, 'Эпохи'),
                            (self.stats_studio, 'Статистика'), (self.ai_center, 'AI Center'),
                            (self.batch_studio, 'Пакет')):
            self.tabs.addTab(page, title)
            page.log.connect(self.log)
        self.objects_studio.changed.connect(self._mark)
        self.epochs_studio.changed.connect(self._mark)
        self.ai_center.project_changed.connect(self._ai_changed_project)
        self.undo_stack = UndoStack()
        self._snap = None
        self._restoring = False
        self.autosave_timer = QTimer(self)
        self.autosave_timer.setInterval(120_000)
        self.autosave_timer.timeout.connect(self._autosave)
        self.autosave_timer.start()
        self.tabs.tabBar().hide()                       # навигация — верхняя панель рабочих пространств (nav)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.nav = QTabBar()
        self.nav.setExpanding(False)
        self.nav.setDrawBase(False)
        for title in ('Карта', '3D Studio', 'Research Studio', 'Объекты', 'Эпохи', 'Статистика', 'AI Center',
                      'Пакет'):
            self.nav.addTab(title)
        self.nav.currentChanged.connect(self._nav_changed)
        self.view_mode = 'side'
        self.bottom = BottomPanel(self.project)

        self.start = self._start_page()
        self.hint = QLabel('')
        self.hint.setObjectName('hint')
        self.hint.setWordWrap(True)
        workspace = QWidget()
        wl = QVBoxLayout(workspace)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(0)
        wl.addWidget(self.nav)
        wl.addWidget(self.hint)
        wl.addWidget(self.tabs, 1)
        self.workspace = workspace
        self.stack = QStackedWidget()
        self.stack.addWidget(self.start)
        self.stack.addWidget(self.workspace)
        self.setCentralWidget(self.stack)

        self.project_info = QLabel('')
        self.project_info.setObjectName('mono')
        self.project_info.setWordWrap(True)
        left_box = QWidget()
        ll = QVBoxLayout(left_box)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        self.project_info.setContentsMargins(8, 4, 8, 4)
        ll.addWidget(self.project_info)
        ll.addWidget(self.layers, 1)
        left = self._dock('Проект и слои', left_box, Qt.DockWidgetArea.LeftDockWidgetArea)
        right = self.side_tabs = QTabWidget()
        self.engines = EnginesPanel()
        right.addTab(self.registration, 'Регистрация')
        right.addTab(self.comparison, 'Сравнение')
        right.addTab(self.annotations, 'Заметки')
        right.addTab(self.engines, 'Движки')
        params = self._dock('Параметры операции', right, Qt.DockWidgetArea.RightDockWidgetArea)
        self.bottom_dock = self._dock('Сводка', self.bottom, Qt.DockWidgetArea.BottomDockWidgetArea)
        self.bottom_dock.setTitleBarWidget(QWidget())      # у нижней панели свои вкладки вместо заголовка
        self.bottom_dock.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        self.assist_dock = self._dock('Помощник', self.assistant_panel, Qt.DockWidgetArea.RightDockWidgetArea)
        self.tabifyDockWidget(params, self.assist_dock)         # помощник — вкладка рядом с параметрами, а не поверх
        self.assist_dock.hide()
        self._docks = (left, params)
        self._docks_sized = False

        self.mode_label = QLabel('')
        self.coord_label = QLabel('')
        self.crs_label = QLabel('')
        self.scale_label = QLabel('')
        self.engine_label = QLabel('')
        self.state_label = QLabel('Готово')
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(140)
        self.progress.setMaximumHeight(12)
        self.progress.setTextVisible(False)
        self.progress.hide()
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        for w in (self.progress, self.state_label, self.mode_label, self.engine_label, self.scale_label, self.crs_label,
                  self.coord_label):
            sb.addPermanentWidget(w)
        self.tool_actions: dict[str, QAction] = {}
        self._icon_actions: list[tuple[QAction, str]] = []
        self._menus()
        self._toolbar()
        self._connect()
        self._leave_workspace()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._docks_sized:          # ширина боковых панелей задаётся после первого показа окна
            self._docks_sized = True
            self.resizeDocks(list(self._docks), [290, 380], Qt.Orientation.Horizontal)
            self.resizeDocks([self.bottom_dock], [150], Qt.Orientation.Vertical)
        QTimer.singleShot(0, self._equalize_maps)

    def _equalize_maps(self) -> None:
        total = sum(self.maps_splitter.sizes())
        self.maps_splitter.setSizes([total // 2, total - total // 2])
        self.fit_all()

    @staticmethod
    def _row(*widgets) -> QHBoxLayout:
        row = QHBoxLayout()
        for w in widgets:
            row.addWidget(w)
        return row

    def _dock(self, title, widget, area) -> QDockWidget:
        dock = QDockWidget(title, self)
        dock.setWidget(widget)
        dock.setObjectName(title)
        self.addDockWidget(area, dock)
        return dock

    def _start_page(self) -> QWidget:
        """Стартовое окно Concept D: карточка с действиями слева, состояние движков и недавние проекты справа."""
        page = QWidget()
        page.setObjectName('startpage')
        outer = QVBoxLayout(page)
        outer.addStretch(1)
        card = QFrame()
        card.setObjectName('card')
        card.setFixedWidth(900)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        head = QWidget()
        hl = QHBoxLayout(head)
        hl.setContentsMargins(16, 12, 16, 12)
        self.logo_label = QLabel()
        hl.addWidget(self.logo_label)
        names = QVBoxLayout()
        names.setSpacing(0)
        title = QLabel('CARTALYZE')
        title.setObjectName('title')
        sub = QLabel(f'Платформа пространственного анализа и сравнения карт · версия {__version__}')
        sub.setObjectName('muted')
        names.addWidget(title)
        names.addWidget(sub)
        hl.addLayout(names, 1)
        self.theme_button = QPushButton('')
        self.theme_button.clicked.connect(lambda: self.apply_theme('light' if self.theme_name == 'dark' else 'dark'))
        hl.addWidget(self.theme_button)
        cl.addWidget(head)
        line = QFrame()
        line.setObjectName('hline')
        line.setFixedHeight(1)
        cl.addWidget(line)
        body = QHBoxLayout()
        body.setContentsMargins(16, 14, 16, 14)
        body.setSpacing(24)
        left = QVBoxLayout()
        left.setSpacing(6)
        cap = QLabel('ДЕЙСТВИЯ')
        cap.setObjectName('kv')
        left.addWidget(cap)
        self.start_buttons = {}
        for key, text, hint, fn, primary in (
                ('new', 'Создать проект', 'Пустой проект: затем импортируйте две карты', self.new_project, True),
                ('open', 'Открыть проект…', 'Файл .czproj с диска', self.open_project, False),
                ('demo', 'Демонстрационный проект', 'Синтетические карты с условной привязкой и синтетическая DEM', self.make_demo, False),
                ('settings', 'Настройки', 'Тема, движок по умолчанию, подключение ИИ-помощника', self.open_settings, False),
                ('docs', 'Документация', 'Руководство пользователя и сочетания клавиш', self.open_docs, False)):
            b = QPushButton(f'{text}\n{hint}')
            b.setProperty('primary', primary)
            b.setProperty('startaction', True)
            b.setMinimumHeight(46)
            b.setToolTip(hint)
            b.clicked.connect(lambda _=False, f=fn: f())
            left.addWidget(b)
            self.start_buttons[key] = b
        left.addStretch(1)
        body.addLayout(left, 1)
        right = QVBoxLayout()
        right.setSpacing(6)
        cap2 = QLabel('ВЫЧИСЛИТЕЛЬНЫЕ ДВИЖКИ')
        cap2.setObjectName('kv')
        right.addWidget(cap2)
        self.start_engines = QLabel('')
        self.start_engines.setObjectName('mono')
        right.addWidget(self.start_engines)
        self.recent_title = QLabel('НЕДАВНИЕ ПРОЕКТЫ')
        self.recent_title.setObjectName('kv')
        right.addSpacing(10)
        right.addWidget(self.recent_title)
        self.recent_box = QVBoxLayout()
        self.recent_box.setSpacing(2)
        right.addLayout(self.recent_box)
        right.addStretch(1)
        body.addLayout(right, 1)
        cl.addLayout(body)
        foot = QLabel('Различия пикселей не равны подтверждённым изменениям территории. '
                      'Расстояния и площади считаются только при наличии геопривязки.')
        foot.setObjectName('muted')
        foot.setWordWrap(True)
        foot.setContentsMargins(16, 0, 16, 10)
        cl.addWidget(foot)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(card)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(1)
        self._fill_recent()
        self._fill_start_engines()
        return page

    def _fill_start_engines(self) -> None:
        from ..analysis import engine_status
        st = engine_status()
        q = 'готов' if st['qgis']['available'] else 'недоступен (Native работает без QGIS)'
        self.start_engines.setText(f'Native (OpenCV)   готов\nQGIS / GDAL       {q}')

    def open_settings(self) -> None:
        from .dialogs import SettingsDialog
        dlg = SettingsDialog(self.settings, self.theme_name, self)
        if dlg.exec():
            self.apply_theme(dlg.theme())
            self.settings.setValue('engine_default', dlg.engine())
            self.settings.setValue('memory_limit_gib', dlg.memory_limit_gib())
            self.registration.engine.setCurrentIndex(max(0, self.registration.engine.findData(dlg.engine())))
        if dlg.assistant_requested:
            self.assistant_settings()

    def open_docs(self) -> None:
        f = docs_file()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(f)) if f else QUrl(REPO_URL))

    def _fill_recent(self) -> None:
        import json
        import time as _t
        while self.recent_box.count():
            w = self.recent_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        recent = [p for p in self.settings.value('recent', []) or [] if Path(p).is_file()][:6]
        if not recent:
            lab = QLabel('Пока пусто — создайте проект или откройте демонстрационный.')
            lab.setObjectName('muted')
            self.recent_box.addWidget(lab)
        for p in recent:
            try:
                n = len(json.loads(Path(p).read_text(encoding='utf-8')).get('layers', []))
                info = f'{n} слоёв'
            except (OSError, ValueError):
                info = 'файл не читается'
            when = _t.strftime('%d.%m.%Y %H:%M', _t.localtime(Path(p).stat().st_mtime))
            b = QPushButton(f'{Path(p).stem}\n{when} · {info}')
            b.setProperty('startaction', True)
            b.setToolTip(p)
            b.clicked.connect(lambda _=False, path=p: self.open_project(path))
            self.recent_box.addWidget(b)

    def _menus(self) -> None:
        mb = self.menuBar()
        f = mb.addMenu('Файл')
        self._act(f, 'Новый проект', self.new_project, QKeySequence.StandardKey.New)
        self._act(f, 'Открыть проект…', self.open_project, QKeySequence.StandardKey.Open)
        self.act_save = self._act(f, 'Сохранить', self.save_project, QKeySequence.StandardKey.Save)
        self._act(f, 'Сохранить как…', self.save_project_as, QKeySequence('Ctrl+Shift+S'))
        self._act(f, 'Сохранить с копиями данных…', lambda: self.save_project_as(True))
        self._act(f, 'Экспорт переносимого архива (.czpkg)…', self.export_archive_clicked)
        self._act(f, 'Открыть переносимый архив…', self.import_archive_clicked)
        self._act(f, 'Восстановить после сбоя…', self.recover_clicked)
        f.addSeparator()
        self._act(f, 'Импорт карты…', self.import_raster)
        self._act(f, 'Импорт GeoJSON…', self.import_vector)
        self._act(f, 'Импорт векторов (SHP, GPKG, KML, CSV)…', self.import_vector_any)
        self.export_menu = f.addMenu('Экспорт результата')
        for fmt, title in (('png', 'Изображение PNG'), ('jpeg', 'Изображение JPEG'), ('geotiff', 'GeoTIFF'),
                           ('geojson', 'GeoJSON (требуется геопривязка)'), ('csv', 'Таблица CSV'),
                           ('html', 'Отчёт HTML'), ('json', 'Метаданные JSON')):
            self._act(self.export_menu, title, lambda fm=fmt: self.export_clicked(fm))
        f.addSeparator()
        self._act(f, 'Стартовое окно', self.close_project_to_start)
        self._act(f, 'Выход', self.close, QKeySequence.StandardKey.Quit)
        e = mb.addMenu('Правка')
        self.act_undo = self._act(e, 'Отменить', self.undo_clicked, QKeySequence.StandardKey.Undo)
        self.act_redo = self._act(e, 'Повторить', self.redo_clicked, QKeySequence.StandardKey.Redo)
        v = mb.addMenu('Вид')
        self._act(v, 'Тёмная тема', lambda: self.apply_theme('dark'))
        self._act(v, 'Светлая тема', lambda: self.apply_theme('light'))
        v.addSeparator()
        self.act_sync = QAction('Синхронные карты', self, checkable=True, checked=True)
        self.act_sync.toggled.connect(lambda _on: self.refresh_status())
        v.addAction(self.act_sync)
        self._act(v, 'Переключить 2D/3D', lambda: self.toggle_3d())
        self._act(v, 'Вписать карты в окно', lambda: self.fit_all())
        v.addSeparator()
        self._act(v, 'Панель проекта и слоёв', lambda: self._toggle_dock(self._docks[0]))
        self._act(v, 'Панель параметров', lambda: self._toggle_dock(self._docks[1]))
        self._act(v, 'Нижняя панель', lambda: self._toggle_dock(self.bottom_dock))
        self._act(v, 'Показать/скрыть помощника', lambda: self._toggle_dock(self.assist_dock))
        d = mb.addMenu('Данные')
        self._act(d, 'Импорт карты…', self.import_raster)
        self._act(d, 'Импорт векторов (GeoJSON, SHP, GPKG, KML, CSV)…', self.import_vector_any)
        self._act(d, 'Каталог источников…', lambda: SourceCatalogDialog(self.project, self).exec())
        self._act(d, 'Сетевая карта (XYZ/WMS/WMTS)…', self.network_map_clicked)
        m = mb.addMenu('Карты')
        self._act(m, 'Импортировать карту…', self.import_raster)
        self._act(m, 'Ручная регистрация', lambda: self._open_side(0))
        self._act(m, 'Автоматическая регистрация (ORB/SIFT)', lambda: self._open_side(0, 'orb'))
        self._act(m, 'Показать контрольные точки', lambda: self.set_view_mode('points'))
        a = mb.addMenu('Анализ')
        self._act(a, 'Выполнить анализ', self.run_analysis_clicked)
        self._act(a, 'Отмена', self.cancel_analysis, QKeySequence('Esc'))
        self._act(a, 'Параметры сравнения', lambda: self._open_side(1))
        self._act(a, 'Области интереса и заметки', lambda: self._open_side(2))
        self._act(a, 'Research Studio', lambda: self.nav.setCurrentIndex(2))
        self._act(a, 'Объекты и редактор разметки', lambda: self.nav.setCurrentIndex(3))
        self._act(a, 'Эпохи и трекинг', lambda: self.nav.setCurrentIndex(4))
        self._act(a, 'Статистика', lambda: self.nav.setCurrentIndex(5))
        self._act(a, 'Пакетная обработка', lambda: self.nav.setCurrentIndex(7))
        t = mb.addMenu('Инструменты')
        self._act(t, 'Движки Native / QGIS', lambda: self._open_side(3))
        self._act(t, 'Временная шкала', lambda: self._open_bottom(2))
        self._act(t, 'AI Center', lambda: self.nav.setCurrentIndex(6))
        self._act(t, 'Настройки помощника (RC.4)…', self.assistant_settings)
        h = mb.addMenu('Справка')
        self._act(h, 'Документация', self.open_docs)
        self._act(h, 'О программе', lambda: AboutDialog(self).exec())

    def _open_side(self, index: int, registration: str | None = None) -> None:
        self._docks[1].show()
        self.side_tabs.setCurrentIndex(index)
        if registration:
            self.registration.mode.setCurrentIndex(max(0, self.registration.mode.findData(registration)))
        self.nav.setCurrentIndex(0)

    def _open_bottom(self, index: int) -> None:
        self.bottom_dock.show()
        self.bottom.setCurrentIndex(index)

    def _act(self, menu, title, fn, shortcut=None) -> QAction:
        act = QAction(title, self)
        if shortcut:
            act.setShortcut(shortcut)
        act.triggered.connect(lambda _=False: fn())
        menu.addAction(act)
        return act

    def _connect(self) -> None:
        self.layers.changed.connect(self._layers_changed)
        self.layers.add_raster.connect(self.import_raster)
        self.layers.add_vector.connect(self.import_vector)
        self.registration.points_changed.connect(self._points_changed)
        self.registration.pick_toggled.connect(lambda on: self._pick_toggled(on, 'registration'))
        self.annotations.roi_requested.connect(lambda on: self._pick_toggled(on, 'roi'))
        self.annotations.note_requested.connect(lambda on: self._pick_toggled(on, 'note'))
        self.annotations.changed.connect(self._annotations_changed)
        self.annotations.export_requested.connect(self.export_rois_clicked)
        self.comparison.open_requested.connect(self.open_run)
        self.comparison.repeat_requested.connect(self.repeat_run)
        self.view_mov.clicked.connect(self.registration.on_moving_click)
        self.view_ref.clicked.connect(self._ref_clicked)
        for v in (self.view_ref, self.view_mov):
            v.view_changed.connect(lambda v=v: self._sync_views(v))
            v.view_changed.connect(self.refresh_status)
            v.cursor_moved.connect(lambda x, y, v=v: self._show_coords(v, x, y))
        self.view_res.cursor_moved.connect(lambda x, y: self._show_coords(self.view_ref, x, y))
        self.comparison.run_requested.connect(self.run_analysis_clicked)
        self.comparison.cancel_requested.connect(self.cancel_analysis)
        self.comparison.export_requested.connect(self.export_clicked)
        self.research.run_requested.connect(self.run_research)
        self.research.cancel_requested.connect(self.cancel_research)
        self.research.export_requested.connect(self.export_research_clicked)
        self.engines.engine_selected.connect(self._engine_selected)
        self.registration.engine.currentIndexChanged.connect(lambda _i: self.engines.refresh(self.registration.engine.currentData()))
        self.bottom.timeline.changed.connect(self._timeline_changed)
        self.bottom.objects.export_requested.connect(self.export_objects_clicked)
        self.assistant_panel.send_requested.connect(self.ask_assistant)
        self.assistant_panel.cancel_requested.connect(self.cancel_assistant)
        self.assistant_panel.settings_requested.connect(self.assistant_settings)
        self.confirm_bridge = ConfirmBridge(self)

    # ---- панель инструментов -------------------------------------------
    def _tool_action(self, key: str, title: str, tip: str, fn, shortcut=None, checkable=False) -> QAction:
        act = QAction(title, self)
        act.setCheckable(checkable)
        keys = ''
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
            keys = f' ({act.shortcut().toString(QKeySequence.SequenceFormat.NativeText)})'
        act.setToolTip(f'{title}{keys}\n{tip}' if tip else f'{title}{keys}')
        act.setStatusTip(tip or title)
        if checkable:
            act.toggled.connect(lambda on, k=key: fn(on))
        else:
            act.triggered.connect(lambda _=False: fn())
        self._icon_actions.append((act, key))
        self.tool_actions[key] = act
        return act

    def _toolbar(self) -> None:
        tb = QToolBar('Инструменты', self)
        tb.setObjectName('maintoolbar')
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, tb)
        self.toolbar = tb
        A = self._tool_action
        tb.addAction(A('new', 'Новый проект', 'Пустой проект', self.new_project))
        tb.addAction(A('open', 'Открыть проект', 'Файл .czproj', self.open_project))
        tb.addAction(A('save', 'Сохранить', 'Сохранить проект', self.save_project))
        tb.addAction(A('import', 'Импорт карты', 'PNG, JPEG, TIFF/GeoTIFF', self.import_raster, 'Ctrl+I'))
        tb.addSeparator()
        modes = QActionGroup(self)
        self.mode_actions = {}
        for key, title, tip in (
                ('single', 'Одна карта', 'Только эталон'),
                ('side', 'Две карты', 'Эталон и совмещаемая рядом, синхронный сдвиг и масштаб'),
                ('overlay', 'Наложение', 'Совмещённая карта поверх эталона с регулируемой прозрачностью (нужен результат анализа)'),
                ('slider', 'Шторка', 'Сравнение шторкой (нужен результат анализа)'),
                ('changes', 'Изменения', 'Маска различий пикселей поверх эталона (нужен результат анализа)'),
                ('points', 'Точки', 'Контрольные точки на обеих картах и панель регистрации')):
            act = A('mode_' + key, title, tip, lambda on, k=key: on and self.set_view_mode(k), None, True)
            act.setIcon(icon(key, '#888888', 20))
            self._icon_actions[-1] = (act, key)
            modes.addAction(act)
            tb.addAction(act)
            self.mode_actions[key] = act
        self.mode_actions['side'].setChecked(True)
        tb.addSeparator()
        group = QActionGroup(self)
        group.setExclusive(False)
        for key, title, tip, sc in (
                ('pan', 'Перемещение', 'Колесо мыши — масштаб, перетаскивание — сдвиг', 'V'),
                ('measure', 'Измерение', 'Два клика на эталоне; метры — только при геопривязке', 'M'),
                ('register', 'Контрольные точки', 'Пары точек на совмещаемой карте и эталоне', 'P'),
                ('roi', 'Область интереса', 'Два угла прямоугольника на эталоне', 'R'),
                ('note', 'Заметка', 'Клик на эталоне; текст берётся из вкладки «Заметки»', 'N')):
            act = A(key, title, tip, lambda on, k=key: self._set_tool(k, on), sc, True)
            group.addAction(act)
            tb.addAction(act)
        self.tool_actions['pan'].setChecked(True)
        tb.addSeparator()
        tb.addAction(A('zoom_in', 'Увеличить', '', lambda: self._zoom(1.25), QKeySequence.StandardKey.ZoomIn))
        tb.addAction(A('zoom_out', 'Уменьшить', '', lambda: self._zoom(0.8), QKeySequence.StandardKey.ZoomOut))
        tb.addAction(A('fit', 'Вписать в окно', 'Показать карты целиком', self.fit_all, 'Ctrl+0'))
        tb.addSeparator()
        tb.addAction(A('compare', 'Сравнить карты', 'Выполнить анализ изменений', self.run_analysis_clicked, 'Ctrl+R'))
        tb.addAction(A('view3d', '2D / 3D', 'Переключить плоский и 3D-просмотр', self.toggle_3d, 'Ctrl+3'))
        exp = A('export', 'Экспорт результата', 'PNG, GeoJSON, отчёт…', lambda: None)
        btn = QToolButton()
        btn.setDefaultAction(exp)
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        from PySide6.QtWidgets import QMenu
        menu = QMenu(btn)
        for fmt, title in (('png', 'Изображение PNG'), ('geotiff', 'GeoTIFF'), ('geojson', 'GeoJSON'),
                           ('html', 'Отчёт HTML'), ('json', 'Метаданные JSON')):
            menu.addAction(title, lambda f=fmt: self.export_clicked(f))
        btn.setMenu(menu)
        self.export_button = btn
        tb.addWidget(btn)
        spacer = QWidget()
        spacer.setStyleSheet('background: transparent;')
        spacer.setSizePolicy(spacer.sizePolicy().horizontalPolicy().Expanding, spacer.sizePolicy().verticalPolicy())
        tb.addWidget(spacer)
        tb.addAction(A('layers', 'Панель слоёв', 'Показать или скрыть', lambda: self._toggle_dock(self._docks[0]), 'F3'))
        tb.addAction(A('settings', 'Панель параметров', 'Регистрация, сравнение, заметки, исследования',
                       lambda: self._toggle_dock(self._docks[1]), 'F4'))
        tb.addAction(A('assistant', 'Помощник', 'Необязательный ИИ-помощник', lambda: self._toggle_dock(self.assist_dock), 'Ctrl+L'))
        tb.addAction(A('help', 'Справка', 'Документация', self.open_docs, 'F1'))

    def _toggle_dock(self, dock: QDockWidget) -> None:
        if dock is self.assist_dock:
            show = not (dock.isVisible() and not dock.visibleRegion().isEmpty())
            dock.setVisible(show)
            if show:
                dock.raise_()
            return
        dock.setVisible(not dock.isVisible())

    def _zoom(self, factor: float) -> None:
        views = (self.view_res,) if self.tabs.currentIndex() == 1 else (self.view_ref, self.view_mov)
        for v in views:
            if v.has_image():
                v._user_zoomed = True
                v.scale(factor, factor)
                v.view_changed.emit()

    def toggle_3d(self) -> None:
        self.tabs.setCurrentIndex(0 if self.tabs.currentIndex() == 2 else 2)

    def _set_tool(self, name: str, on: bool) -> None:
        mapping = {'register': self.registration.pick, 'roi': self.annotations.roi_btn, 'note': self.annotations.note_btn}
        if self.tabs.currentIndex() != 0 and name != 'pan':
            self.tabs.setCurrentIndex(0)
        if name in mapping:
            mapping[name].setChecked(on)
        elif name == 'measure':
            self._pick_toggled(on, 'measure')
        else:                                           # перемещение: сбросить все режимы кликов
            for b in mapping.values():
                if b.isChecked():
                    b.setChecked(False)
            if self.pick_target == 'measure':
                self._pick_toggled(False, 'measure')
        self._sync_tool_actions()
        self.update_hint()

    def _sync_tool_actions(self) -> None:
        current = {'': 'pan'}.get(self.pick_target, self.pick_target)
        key = {'registration': 'register'}.get(current, current)
        for k in ('pan', 'measure', 'register', 'roi', 'note'):
            act = self.tool_actions[k]
            act.blockSignals(True)
            act.setChecked(k == key)
            act.blockSignals(False)

    def _enter_workspace(self) -> None:
        first = self.stack.currentWidget() is not self.workspace
        self.stack.setCurrentWidget(self.workspace)
        self.toolbar.show()
        if first:                               # панели, свёрнутые пользователем, повторно не раскрываются
            for d in (*self._docks, self.bottom_dock):
                d.show()
        self.menuBar().show()
        QTimer.singleShot(0, self._equalize_maps)
        self.update_hint()
        self.refresh_status()

    def _leave_workspace(self) -> None:
        self._docks_saved = None
        self.nav.setCurrentIndex(0)
        self.stack.setCurrentWidget(self.start)
        self.toolbar.hide()
        for d in (*self._docks, self.assist_dock, self.bottom_dock):
            d.hide()
        self.hint.setText('')
        self.refresh_status()

    def update_hint(self) -> None:
        """Подсказка «что делать дальше» — только по реальному состоянию проекта."""
        p = self.project
        ref, mov = p.layer_by_role('reference'), p.layer_by_role('moving')
        tool = self.pick_target
        if ref is None or mov is None:
            text = 'Шаг 1. Импортируйте две карты (кнопка «Импорт» или панель «Слои») и назначьте роли «Эталон» и «Совмещаемая».'
        elif tool == 'measure':
            text = 'Измерение: отметьте две точки на эталоне. Метры считаются только при наличии геопривязки.'
        elif tool == 'roi':
            text = 'Область интереса: отметьте два противоположных угла на эталоне.'
        elif tool == 'note':
            text = 'Заметка: введите текст на вкладке «Заметки» и кликните по эталону.'
        elif tool == 'registration':
            text = 'Контрольные точки: кликните объект на совмещаемой карте, затем тот же объект на эталоне.'
        elif p.last_result is None:
            n = len(p.registration['source'])
            if n >= 3:
                text = f'Шаг 2 выполнен: пар контрольных точек — {n}. Нажмите «Сравнить карты» на панели инструментов.'
            else:
                text = ('Шаг 2. Поставьте не менее трёх пар контрольных точек (инструмент «Контрольные точки») '
                        f'или выберите автоматическую регистрацию. Сейчас пар: {n}.')
        else:
            text = ('Результат готов: переключайте виды (наложение, шторка, изменения), отмечайте области интереса и заметки, '
                    'смотрите объекты и статистику в нижней панели, экспортируйте результат.')
        self.hint.setText(text)

    def refresh_status(self) -> None:
        """Строка состояния: только реальные данные проекта."""
        p = self.project
        ref = p.layer_by_role('reference')
        crs = '—'
        if ref is not None and ref.kind == 'raster' and ref.exists():
            try:
                geo = p.georef_of(ref.id)
                crs = parse_crs(geo.crs).to_string() if geo is not None and geo.crs else 'нет геопривязки'
            except (ProjectError, GeoError):
                crs = 'нет геопривязки'
        self.crs_label.setText(f'CRS: {crs}' if ref is not None else '')
        eng = self.registration.engine.currentData() if hasattr(self, 'registration') else p.params.engine
        self.engine_label.setText(f'Движок: {"QGIS/GDAL" if eng == "qgis" else "Native"}')
        names = {'single': 'одна карта', 'side': 'две карты', 'overlay': 'наложение', 'slider': 'шторка',
                 'changes': 'изменения', 'points': 'точки'}
        self.mode_label.setText(f'Вид: {names.get(self.view_mode, "")}' +
                                ('  ·  синхр.' if self.act_sync.isChecked() and self.view_mode in ('side', 'points') else ''))
        if ref is not None and self.view_ref.has_image():
            self.scale_label.setText(f'Масштаб: {self.view_ref.transform().m11() * 100:.0f}%')
        else:
            self.scale_label.setText('')
        if not self.coord_label.text():
            self.coord_label.setText('')

    def _set_state(self, text: str, busy: bool = False) -> None:
        self.state_label.setText(text)
        self.progress.setVisible(busy)
        if busy:
            self.progress.setRange(0, 0)

    # ---- рабочие пространства, режимы вида, журнал --------------------------
    PAGE_FOR_NAV = {0: None, 1: 2, 2: 3, 3: 4, 4: 5, 5: 6, 6: 7, 7: 8}

    def _nav_changed(self, index: int) -> None:
        # Research Studio занимает всё рабочее поле: боковые панели и сводка скрываются, затем возвращаются
        full = index >= 2
        if full and not getattr(self, '_docks_saved', None):
            self._docks_saved = [(d, d.isVisible()) for d in (*self._docks, self.bottom_dock)]
            for d, _vis in self._docks_saved:
                d.hide()
        elif not full and getattr(self, '_docks_saved', None):
            for d, vis in self._docks_saved:
                d.setVisible(vis)
            self._docks_saved = None
        self.hint.setVisible(index == 0)
        if index == 0:
            self.tabs.setCurrentIndex(0 if self.view_mode in ('single', 'side', 'points') else 1)
        else:
            self.tabs.setCurrentIndex(self.PAGE_FOR_NAV[index])

    def set_view_mode(self, mode: str) -> None:
        """Режимы Concept D: одна карта, две карты, наложение, шторка, изменения, точки. Проект не пересоздаётся."""
        if mode not in self.mode_actions:
            return
        self.view_mode = mode
        for k, act in self.mode_actions.items():
            act.blockSignals(True)
            act.setChecked(k == mode)
            act.blockSignals(False)
        if mode in ('single', 'side', 'points'):
            self.map_boxes[1].setVisible(mode != 'single')
            self.tabs.setCurrentIndex(0)
            if mode == 'points':
                self._docks[1].show()
                self.side_tabs.setCurrentIndex(0)
        else:
            self.res_mode.blockSignals(True)
            self.res_mode.setCurrentIndex(self.res_mode.findData({'overlay': 'blend', 'slider': 'swipe',
                                                                  'changes': 'overlay'}[mode]))
            self.res_mode.blockSignals(False)
            self.tabs.setCurrentIndex(1)
            self.update_result_view()
            if self.project.last_result is None:
                self.log('info', 'Режим требует результата анализа: выполните «Сравнить карты»')
        self.refresh_status()
        QTimer.singleShot(0, self.fit_all)

    def log(self, level: str, text: str) -> None:
        """Сообщение в нижней панели и в файловом журнале (без ключей и содержимого карт)."""
        import logging
        self.bottom.messages.add(level, text)
        logging.getLogger('cartalyze').log({'err': 40, 'warn': 30}.get(level, 20), text)

    def refresh_objects(self) -> None:
        from ..objects import analyze_objects
        res = self.project.last_result
        if res is None:
            self.bottom.objects.set_objects([], False, False)
            return
        items = analyze_objects(res.changes, res.georef, self.project.annotations, limit=500)
        self.bottom.objects.set_objects(items, True, res.georef is not None and bool(res.georef.crs))
        self._objects = items

    def export_objects_clicked(self) -> None:
        from ..objects import export_objects_csv
        items = getattr(self, '_objects', [])
        if not items:
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Экспорт областей', 'objects.csv', 'CSV (*.csv)')
        if not path:
            return
        try:
            export_objects_csv(items, path)
        except OSError as exc:
            QMessageBox.critical(self, 'Экспорт', str(exc))
            return
        self.log('ok', f'Области различий экспортированы: {Path(path).name}')

    def refresh_project_info(self) -> None:
        p = self.project
        ref = p.layer_by_role('reference')
        crs = 'нет геопривязки'
        if ref is not None and ref.kind == 'raster' and ref.exists():
            try:
                geo = p.georef_of(ref.id)
                crs = parse_crs(geo.crs).to_string() if geo is not None and geo.crs else 'нет геопривязки'
            except (ProjectError, GeoError):
                pass
        self.project_info.setText(f'{p.name}\nCRS эталона: {crs}\nСлоёв: {len(p.layers)}   Запусков: {len(p.runs)}')

    def _engine_selected(self, engine: str) -> None:
        self.registration.engine.setCurrentIndex(max(0, self.registration.engine.findData(engine)))
        self.refresh_status()

    def _timeline_changed(self) -> None:
        self._mark()
        self.refresh_project_info()
        self.layers.refresh()

    def close_project_to_start(self) -> None:
        if self.confirm_discard():
            self.project = Project()
            self._rebuild_project_state()
            self._leave_workspace()

    # ---- тема / состояние -------------------------------------------
    def apply_theme(self, name: str) -> None:
        name = name if name in ('dark', 'light') else 'dark'
        QApplication.instance().setStyleSheet(stylesheet(name))
        self.settings.setValue('theme', name)
        pal = PALETTES[name]
        self.theme_name = name
        for act, key in self._icon_actions:
            act.setIcon(icon(key, pal['text'], 20))
        self.logo_label.setPixmap(logo_pixmap(pal['accent'], pal['text'], 44))
        self.theme_button.setText('Светлая тема' if name == 'dark' else 'Тёмная тема')
        LayerPanel.icon_color = pal['muted']
        self.layers.refresh()
        self.bottom.set_theme(name)
        self.research.chart.theme = name
        self.research.chart.update()
        self.epochs_studio.chart.theme = name
        self.epochs_studio.chart.update()
        for v in (self.view_ref, self.view_mov, self.view_res):
            v.setBackgroundBrush(QColor(pal['map_bg']))

    def _rebuild_project_state(self) -> None:
        self.layers.project = self.registration.project = self.comparison.project = self.project
        self.annotations.project = self.project
        self.layers.refresh()
        self.registration.load_from_project()
        self.annotations.refresh()
        self.comparison.refresh_history()
        self.comparison.threshold.setValue(self.project.params.threshold)
        for combo, value in ((self.comparison.method, self.project.params.method),
                             (self.registration.mode, self.project.params.registration),
                             (self.registration.engine, self.project.params.engine),
                             (self.comparison.photometric, self.project.params.photometric)):
            combo.setCurrentIndex(max(0, combo.findData(value)))
        self._enter_workspace() if (self.project.layers or self.project.path) else self._leave_workspace()
        self.bottom.timeline.project = self.project
        self.bottom.timeline.refresh()
        if self.project.last_result is not None:
            self.bottom.results.show_result(self.project.last_result)
        else:
            self.bottom.results.clear()
        self.refresh_objects()
        self.refresh_project_info()
        self.engines.refresh(self.project.params.engine)
        self.refresh_views()
        for page in (self.objects_studio, self.epochs_studio, self.stats_studio, self.ai_center):
            page.set_project(self.project)
        if not self._restoring:
            self.undo_stack.clear()
        self._snap = snapshot(self.project)
        self._sync_undo()
        self.update_title()

    # ---- 2.0: Undo/Redo, автосохранение, архив, восстановление, импорт векторов, сеть ---------
    def _record(self, label: str) -> None:
        if self._restoring or self._snap is None:
            return
        self.undo_stack.push(label, self._snap)
        self._snap = snapshot(self.project)
        self._sync_undo()

    def _sync_undo(self) -> None:
        if hasattr(self, 'act_undo'):
            self.act_undo.setEnabled(self.undo_stack.can_undo())
            self.act_redo.setEnabled(self.undo_stack.can_redo())
            self.act_undo.setText('Отменить: ' + self.undo_stack.undo_label() if self.undo_stack.can_undo() else 'Отменить')
            self.act_redo.setText('Повторить: ' + self.undo_stack.redo_label() if self.undo_stack.can_redo() else 'Повторить')

    def undo_clicked(self) -> None:
        if not self.undo_stack.can_undo():
            return
        label = self.undo_stack.undo(self.project)
        self._after_restore(f'Отменено: {label}')

    def redo_clicked(self) -> None:
        if not self.undo_stack.can_redo():
            return
        label = self.undo_stack.redo(self.project)
        self._after_restore(f'Повторено: {label}')

    def _after_restore(self, text: str) -> None:
        self._restoring = True
        try:
            self._rebuild_project_state()
        finally:
            self._restoring = False
        self._snap = snapshot(self.project)
        self._sync_undo()
        self.log('info', text)

    def _autosave_dir(self) -> Path:
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation) or str(Path.home())
        return Path(base) / 'autosave'

    def _autosave(self) -> None:
        if not self.project.dirty or not self.project.layers:
            return
        try:
            path = autosave(self.project, self._autosave_dir())
            if path is not None:
                self.state_label.setText(f'Автосохранение: {path.name}')
        except (OSError, ValueError) as exc:
            self.log('warn', f'Автосохранение не выполнено: {exc}')

    def export_archive_clicked(self) -> None:
        if self.project.path is None and not self.save_project_as():
            return
        path, _ = QFileDialog.getSaveFileName(self, 'Переносимый архив', self.project.path.stem + '.czpkg',
                                              'Архив Cartalyze (*.czpkg)')
        if not path:
            return
        try:
            out = export_archive(self.project, path, overwrite=Path(path).exists())
        except (ProjectError, OSError) as exc:
            QMessageBox.warning(self, 'Архив', str(exc))
            return
        self.log('info', f'Переносимый архив сохранён: {out.name}')

    def import_archive_clicked(self) -> None:
        if not self.confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, 'Открыть архив', '', 'Архив Cartalyze (*.czpkg)')
        if not path:
            return
        dest = QFileDialog.getExistingDirectory(self, 'Пустой каталог для распаковки')
        if not dest:
            return
        try:
            proj = import_archive(path, Path(dest) / Path(path).stem)
        except (ProjectError, OSError) as exc:
            QMessageBox.warning(self, 'Архив', str(exc))
            return
        self.project = proj
        self._remember(proj.path)
        self._rebuild_project_state()
        self._enter_workspace()

    def recover_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, 'Проект для восстановления', '',
                                              f'Проект Cartalyze (*{PROJECT_SUFFIX})')
        if not path:
            return
        cand = recovery_candidates(path)
        try:
            proj = load_recovered(path)
        except ProjectError as exc:
            QMessageBox.warning(self, 'Восстановление', str(exc))
            return
        self.project = proj
        self._rebuild_project_state()
        self._enter_workspace()
        src = 'исходный файл' if cand['project_ok'] else ('автосохранение' if cand['autosave'] else 'резервная копия')
        QMessageBox.information(self, 'Восстановление', f'Проект открыт ({src}). Проверьте данные и сохраните его.')

    def _ai_changed_project(self) -> None:
        self.comparison.refresh_history()
        self.annotations.refresh()
        self.refresh_shapes()
        self.update_title()

    def import_vector_any(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, 'Импорт векторных данных', '',
                                              'Векторы (*.geojson *.json *.shp *.gpkg *.kml *.csv)')
        if not path:
            return
        p = Path(path)
        if p.suffix.lower() in ('.geojson', '.json'):
            self._import(path)
            return
        from ..io_adapters import load_vector, save_vector
        try:
            fs = load_vector(p)
            base = (self.project.path.parent / (self.project.path.stem + '_data') if self.project.path
                    else self._autosave_dir().parent / 'converted')
            base.mkdir(parents=True, exist_ok=True)
            out = base / (p.stem + '.converted.geojson')
            warn = save_vector(out, fs, overwrite=True)
        except Exception as exc:  # noqa: BLE001 — ошибка формата показывается пользователю
            QMessageBox.warning(self, 'Импорт', str(exc))
            return
        layer = self.project.add_layer(out, p.stem, 'other')
        layer.info['converted_from'] = {'name': p.name, 'format': p.suffix.lower().lstrip('.')}
        if warn:
            self.log('warn', 'Импорт векторов: ' + '; '.join(map(str, warn))[:300])
        if fs.crs is None:
            self.log('warn', f'{p.name}: CRS не задана — измерения только в условных единицах')
        self.log('info', f'Импортирован {p.name} → GeoJSON-копия (исходный файл не изменён)')
        self.layers.refresh()
        self._layers_changed()

    def network_map_clicked(self) -> None:
        dlg = TileSourceDialog(self)
        if not dlg.exec():
            return
        from ..tiles import TileClient, TileError, TileSource
        try:
            v = dlg.values()
            src = TileSource(name='Сетевая карта', kind=v['kind'], url_template=v['url'],
                             attribution=v['attribution'], license=v['license'], allowed_cache=v['cache'],
                             layer=v['layer'])
            client = TileClient(src, cache_dir=self._autosave_dir().parent / 'tile_cache' if v['cache'] else None)
        except (TileError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, 'Сетевая карта', f'Источник отклонён: {exc}')
            return

        def job(token, progress):
            progress(0.1, 'Загрузка тайлов')
            return client.mosaic(*v['bbox'], v['zoom'], cancel=token)

        def done(mosaic: dict) -> None:
            from ..io_raster import save_geotiff
            img = mosaic['image']
            minx, miny, maxx, maxy = mosaic['bounds']
            geo = GeoRef.from_bounds(minx, miny, maxx, maxy, img.shape[1], img.shape[0], mosaic['crs'])
            base = (self.project.path.parent / (self.project.path.stem + '_data') if self.project.path
                    else self._autosave_dir().parent / 'tiles')
            base.mkdir(parents=True, exist_ok=True)
            out = base / f'network_map_z{mosaic["zoom"]}.tif'
            save_geotiff(out, img, geo)
            layer = self.project.add_layer(out, f'Сетевая карта · {v["attribution"][:40]}', 'other')
            layer.info['attribution'] = v['attribution']
            layer.info['license'] = v['license']
            layer.info['network'] = mosaic['metadata']
            if mosaic['errors']:
                self.log('warn', f'Сетевая карта: ошибок тайлов {len(mosaic["errors"])}')
            self.log('info', f'Сетевая карта загружена: тайлов {mosaic["tiles"]}; атрибуция: {v["attribution"]}')
            self.layers.refresh()
            self._layers_changed()

        self.net_thread = TaskThread(job, self)
        self.net_thread.succeeded.connect(done)
        self.net_thread.failed.connect(lambda m: QMessageBox.warning(
            self, 'Сетевая карта', f'Загрузка не выполнена: {m}. Остальные функции работают без сети.'))
        self.net_thread.start()

    def update_title(self) -> None:
        name = self.project.path.name if self.project.path else self.project.name
        self.setWindowTitle(f'{"*" if self.project.dirty else ""}{name} — Cartalyze {__version__}')

    def _mark(self) -> None:
        self.project.dirty = True
        self.update_title()

    def _layers_changed(self) -> None:
        self._record('Слои')
        self._enter_workspace()
        self.refresh_views()
        self.update_title()

    def _points_changed(self) -> None:
        self._record('Контрольные точки')
        self.refresh_markers()
        self.update_title()

    # ---- карты ---------------------------------------------------------
    def _rgb_for_role(self, role: str):
        layer = self.project.layer_by_role(role)
        if layer is None or layer.kind != 'raster':
            return None, None
        try:
            data = self.project.get_data(layer.id)
        except ProjectError as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return layer, None
        return layer, to_rgb_u8(data)

    def refresh_views(self) -> None:
        for role, view in (('reference', self.view_ref), ('moving', self.view_mov)):
            layer, rgb = self._rgb_for_role(role)
            view.set_image(rgb)
            if layer is not None:
                view.set_opacity(layer.opacity if layer.visible else 0.0)
        self.refresh_markers()
        self.update_result_view()

    def refresh_markers(self) -> None:
        reg = self.project.registration
        self.view_mov.set_markers(reg['source'] + reg['validation_source'],
                                  [str(i + 1) for i in range(len(reg['source']) + len(reg['validation_source']))])
        self.view_ref.set_markers(reg['target'] + reg['validation_target'], color='#4cc9f0')
        self.refresh_shapes()

    def _pick_toggled(self, on: bool, target: str) -> None:
        """Режим кликов: регистрация (обе карты), область интереса или заметка (эталон)."""
        panels = {'registration': self.registration.pick, 'roi': self.annotations.roi_btn,
                  'note': self.annotations.note_btn}
        self._measure_first = None
        if on and target != 'measure' and self.pick_target == 'measure':
            self.pick_target = ''
        if on:
            for name, btn in panels.items():
                if name != target and btn.isChecked():
                    btn.blockSignals(True)
                    btn.setChecked(False)
                    btn.blockSignals(False)
            self.pick_target = target
        elif self.pick_target == target:
            self.pick_target = ''
        self._roi_first = None
        active = bool(self.pick_target)
        if hasattr(self, 'tool_actions'):
            self._sync_tool_actions()
            self.update_hint()
        self.view_ref.pick_mode = active
        self.view_mov.pick_mode = active and self.pick_target == 'registration'
        if not on and target == 'registration':
            self.registration.cancel_pending()

    def _ref_clicked(self, x: float, y: float) -> None:
        if self.pick_target == 'registration':
            self.registration.on_reference_click(x, y)
        elif self.pick_target == 'measure':
            self._measure(x, y)
        elif self.pick_target == 'note':
            self.project.add_annotation('note', (x + 0.5, y + 0.5, 0, 0), self.annotations.text.text())
            self._annotations_changed()
        elif self.pick_target == 'roi':
            if self._roi_first is None:
                self._roi_first = (x, y)
                self.statusBar().showMessage('Область интереса: отметьте противоположный угол', 6000)
                return
            (x0, y0), self._roi_first = self._roi_first, None
            try:
                self.project.add_annotation('roi', (min(x, x0) + 0.5, min(y, y0) + 0.5, abs(x - x0), abs(y - y0)),
                                            self.annotations.text.text())
            except ProjectError as exc:
                self.statusBar().showMessage(str(exc), 6000)
                return
            self._annotations_changed()

    def _measure(self, x: float, y: float) -> None:
        """Расстояние между двумя точками эталона: метры только при реальной геопривязке."""
        if self._measure_first is None:
            self._measure_first = (x, y)
            self.statusBar().showMessage('Измерение: отметьте вторую точку', 6000)
            return
        (x0, y0), self._measure_first = self._measure_first, None
        px = float(np.hypot(x - x0, y - y0))
        text = f'Расстояние: {px:.1f} пикс.'
        layer = self.project.layer_by_role('reference')
        try:
            geo = self.project.georef_of(layer.id) if layer is not None else None
            if geo is not None and geo.crs:
                p0, p1 = geo.pixel_to_xy([[x0, y0], [x, y]])
                m = distance_m(p0, p1, geo.crs)
                text = f'Расстояние: {m:,.1f} м ({px:.1f} пикс.)'.replace(',', ' ')
            else:
                text += ' — без геопривязки метры не вычисляются'
        except (ProjectError, GeoError) as exc:
            text += f' — метры недоступны: {exc}'
        self.statusBar().showMessage(text, 15000)

    def _annotations_changed(self) -> None:
        self._record('Аннотации')
        self.refresh_objects()
        self.annotations.refresh()
        self.refresh_shapes()
        self.update_title()

    def refresh_shapes(self) -> None:
        rois = [tuple(a['rect']) for a in self.project.annotations if a['kind'] == 'roi']
        notes = [a for a in self.project.annotations if a['kind'] == 'note']
        self.view_ref.set_shapes(rois)
        self.view_ref.set_markers([(a['rect'][0] - 0.5, a['rect'][1] - 0.5) for a in notes],
                                  [a['text'] or 'заметка' for a in notes], '#ff9f1c', notes=True)
        self.view_res.set_shapes(rois)

    def export_rois_clicked(self, fmt: str) -> None:
        path, _ = QFileDialog.getSaveFileName(self, 'Экспорт областей интереса', f'cartalyze_roi.{fmt}')
        if not path:
            return
        try:
            info = export_rois(self.project, self.project.last_result, fmt, path)
        except (ExportError, GeoError, ProjectError) as exc:
            QMessageBox.warning(self, 'Экспорт областей', str(exc))
            return
        self.statusBar().showMessage(f'Областей экспортировано: {info["rois"]} ({info["path"]})', 8000)

    def open_run(self, run_id: str) -> None:
        try:
            result = self.project.load_result(run_id)
        except ProjectError as exc:
            QMessageBox.warning(self, 'История', str(exc))
            return
        self.project.last_result = result
        self.comparison.show_result(result)
        self.update_result_view()
        self.tabs.setCurrentIndex(1)

    def repeat_run(self, run_id: str) -> None:
        rec = next((r for r in self.project.runs if r.id == run_id), None)
        if rec is None:
            return
        p = AnalysisParams.from_dict(rec.params)
        for combo, value in ((self.comparison.method, p.method), (self.registration.mode, p.registration),
                             (self.registration.engine, p.engine)):
            combo.setCurrentIndex(max(0, combo.findData(value)))
        self.comparison.threshold.setValue(p.threshold)
        self.run_analysis_clicked()

    def _sync_views(self, source: MapView) -> None:
        if not self.act_sync.isChecked() or self._syncing:
            return
        other = self.view_mov if source is self.view_ref else self.view_ref
        if not (source.has_image() and other.has_image()):
            return
        self._syncing = True
        try:
            other.apply_state(*source.center_state())
        finally:
            self._syncing = False

    def _tab_changed(self, index: int) -> None:
        self.nav.blockSignals(True)
        page_to_nav = {v: k for k, v in self.PAGE_FOR_NAV.items() if v is not None}   # страницы 0/1 — «Карта»
        self.nav.setCurrentIndex(page_to_nav.get(index, 0))
        self.nav.blockSignals(False)
        if self.tabs.widget(index) is self.preview3d:
            self.update_3d()

    def update_3d(self) -> None:
        _, ref = self._rgb_for_role('reference')
        dem_layer = self.project.layer_by_role('dem')
        dem = None
        if dem_layer is not None and dem_layer.exists():
            try:
                data = self.project.get_data(dem_layer.id)
                dem = data.array if data.array.ndim == 2 else data.array[:, :, 0]
            except ProjectError as exc:
                self.statusBar().showMessage(str(exc), 8000)
        res = self.project.last_result
        self.preview3d.set_data(ref, None if res is None else res.changes, dem)

    def fit_all(self) -> None:
        for v in (self.view_ref, self.view_mov, self.view_res):
            v._user_zoomed = False
            v.fit()

    def _show_coords(self, view: MapView, x: float, y: float) -> None:
        text = f'x, y = ({x:.1f}, {y:.1f}) пикс.'
        layer = self.project.layer_by_role('reference') if view is not self.view_mov else \
            self.project.layer_by_role('moving')
        if layer is not None and layer.kind == 'raster' and layer.exists():
            try:
                geo = self.project.georef_of(layer.id)
                if geo is not None and geo.crs:
                    gx, gy = geo.pixel_to_xy([[x, y]])[0]
                    text += f'   |   ({gx:.6f}, {gy:.6f})'
            except (ProjectError, GeoError):
                pass
        self.coord_label.setText(text)

    def update_result_view(self, *_a) -> None:
        res = self.project.last_result
        _, ref = self._rgb_for_role('reference')
        if res is None or ref is None:
            self.view_res.set_image(None)
            return
        mode, t = self.res_mode.currentData(), self.res_slider.value() / 100
        if mode == 'overlay':
            self.view_res.set_image(ref, fit=not self.view_res.has_image())
            self.view_res.set_overlay(res.changes, t)
        elif mode == 'mask':
            self.view_res.set_image((res.changes * 255).astype(np.uint8), fit=not self.view_res.has_image())
        elif mode == 'registered':
            self.view_res.set_image(res.registered, fit=not self.view_res.has_image())
        elif mode == 'blend':
            comp = (ref.astype(np.float32) * (1 - t) + res.registered.astype(np.float32) * t).astype(np.uint8)
            self.view_res.set_image(comp, fit=not self.view_res.has_image())
        else:
            x = int(ref.shape[1] * t)
            comp = ref.copy()
            comp[:, x:] = res.registered[:, x:]
            comp[:, max(0, x - 1):x + 1] = (255, 204, 0)
            self.view_res.set_image(comp, fit=not self.view_res.has_image())
        self.view_res.set_shapes([tuple(a['rect']) for a in self.project.annotations if a['kind'] == 'roi'])

    # ---- проекты --------------------------------------------------------
    def confirm_discard(self) -> bool:
        if not self.project.dirty:
            return True
        r = QMessageBox.question(self, 'Несохранённые изменения', 'Сохранить изменения проекта?',
                                 QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                 QMessageBox.StandardButton.Cancel)
        if r == QMessageBox.StandardButton.Cancel:
            return False
        if r == QMessageBox.StandardButton.Save:
            return self.save_project()
        return True

    def new_project(self) -> None:
        if self.confirm_discard():
            self.project = Project()
            self._enter_workspace()
            self._rebuild_project_state()
            self._enter_workspace()

    def open_project(self, path: str | None = None) -> None:
        if not self.confirm_discard():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, 'Открыть проект', '', f'Проект Cartalyze (*{PROJECT_SUFFIX})')
        if not path:
            return
        try:
            proj = Project.load(path)
        except ProjectError as exc:
            QMessageBox.critical(self, 'Открытие проекта', str(exc))
            return
        self.project = proj
        self._remember(proj.path)
        self._rebuild_project_state()
        self._enter_workspace()
        self._handle_missing()

    def _handle_missing(self) -> None:
        for layer in self.project.missing_files():
            r = QMessageBox.question(self, 'Файл не найден',
                                     f'Файл слоя «{layer.name}» отсутствует:\n{layer.path}\n\nУказать новое расположение?')
            if r == QMessageBox.StandardButton.Yes:
                new, _ = QFileDialog.getOpenFileName(self, f'Найти {Path(layer.path).name}')
                if new:
                    try:
                        self.project.relink(layer.id, new)
                    except ProjectError as exc:
                        QMessageBox.warning(self, 'Слой', str(exc))
        changed = self.project.modified_files()
        if changed:
            QMessageBox.information(self, 'Файлы изменены', 'После импорта изменены файлы: ' +
                                    ', '.join(x.name for x in changed) + '. Результаты могут не соответствовать им.')
        self._rebuild_project_state()

    def save_project(self) -> bool:
        if self.project.path is None:
            return self.save_project_as()
        return self._save(self.project.path)

    def save_project_as(self, consolidate: bool = False) -> bool:
        path, _ = QFileDialog.getSaveFileName(self, 'Сохранить проект', self.project.name + PROJECT_SUFFIX,
                                              f'Проект Cartalyze (*{PROJECT_SUFFIX})')
        return bool(path) and self._save(Path(path), consolidate)

    def _save(self, path: Path, consolidate: bool = False) -> bool:
        try:
            save_with_backup(self.project, path, consolidate)
        except (ProjectError, OSError) as exc:
            QMessageBox.critical(self, 'Сохранение', str(exc))
            return False
        self._remember(self.project.path)
        self.update_title()
        return True

    def _remember(self, path: Path) -> None:
        recent = [str(path)] + [p for p in self.settings.value('recent', []) or [] if p != str(path)]
        self.settings.setValue('recent', recent[:8])
        self._fill_recent()

    def closeEvent(self, event) -> None:
        for t in (self.thread, self.assist_thread, self.research_thread):
            if t is not None and t.isRunning():
                t.cancel()
                t.wait(3000)
        event.accept() if self.confirm_discard() else event.ignore()

    def _import(self, path: str, role: str = 'other') -> None:
        try:
            layer = self.project.add_layer(path, role=role)
        except ProjectError as exc:
            QMessageBox.warning(self, 'Импорт', str(exc))
            return
        if layer.kind == 'raster' and role == 'other':
            if self.project.layer_by_role('reference') is None:
                self.project.set_role(layer.id, 'reference')
            elif self.project.layer_by_role('moving') is None:
                self.project.set_role(layer.id, 'moving')
        self.layers.refresh()
        self._layers_changed()

    def import_raster(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, 'Импорт карты', '',
                                                'Растры (*.png *.jpg *.jpeg *.tif *.tiff)')
        for p in paths:
            self._import(p)

    def import_vector(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, 'Импорт GeoJSON', '', 'GeoJSON (*.geojson *.json)')
        if p:
            self._import(p)

    def make_demo(self) -> None:
        """Демонстрационный проект 2.0: три эпохи (1950/1975/2000), DEM, векторы, эталоны — СИНТЕТИКА."""
        if not self.confirm_discard():
            return
        from ..demo_project import build_demo_project
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation) or str(Path.home())
        try:
            proj = build_demo_project(Path(base) / 'Cartalyze Demo 2.0')
        except (OSError, ProjectError, ValueError) as exc:
            QMessageBox.critical(self, 'Демонстрационный проект', f'Не удалось создать проект: {exc}')
            return
        self.project = proj
        self._remember(proj.path)
        self._rebuild_project_state()
        self._enter_workspace()
        self.log('info', 'Открыт демонстрационный проект (синтетические данные, см. LICENSE_DATA.txt)')

    # ---- анализ ---------------------------------------------------------
    def current_params(self) -> AnalysisParams:
        return AnalysisParams(registration=self.registration.mode.currentData(),
                              method=self.comparison.method.currentData(),
                              threshold=self.comparison.threshold.value(),
                              engine=self.registration.engine.currentData(),
                              seed=self.project.params.seed,
                              photometric=self.comparison.photometric.currentData())

    def run_analysis_clicked(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            return
        try:
            params = self.current_params()
            params.validate()
            ref, mov = self.project.layer_by_role('reference'), self.project.layer_by_role('moving')
            if ref is None or mov is None:
                raise ValueError('Назначьте слоям роли «Эталон» и «Совмещаемая»')
            main_s, main_t, val_s, val_t = self.registration.collect()
            if params.registration == 'manual' and len(main_s) < 3:
                raise ValueError('Для ручной регистрации нужно не менее трёх основных пар точек')
        except ValueError as exc:
            QMessageBox.warning(self, 'Анализ', str(exc))
            return
        self.project.set_params(params)
        project = self.project
        validation = (val_s, val_t) if val_s else None

        def job(token, progress):
            progress(0.02, 'Загрузка карт')
            r, m = project.get_data(ref.id), project.get_data(mov.id)
            if not isinstance(r, RasterData) or not isinstance(m, RasterData):
                raise ValueError('Для анализа нужны растровые слои')
            return run_analysis(to_rgb_u8(r), to_rgb_u8(m), params, main_s or None, main_t or None,
                                validation, r.geo, token, progress)

        self.thread = TaskThread(job, self)
        self.thread.progress.connect(self.comparison.set_progress)
        self.thread.progress.connect(self._progress)
        self.thread.succeeded.connect(self._analysis_done)
        self.thread.failed.connect(self._analysis_failed)
        self.thread.cancelled.connect(lambda: self._analysis_ended('Анализ отменён; исходные файлы не изменены.'))
        self.comparison.set_running(True)
        self._set_state('Анализ выполняется', True)
        self._task_row = self.bottom.tasks.start(f'Анализ: {params.registration}/{params.method} ({params.engine})')
        self.thread.progress.connect(lambda f, _t='': self.bottom.tasks.progress(self._task_row, f))
        self.log('info', f'Анализ запущен: регистрация {params.registration}, метод {params.method}, движок {params.engine}')
        self.thread.start()

    def _progress(self, fraction: float, text: str = '') -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(int(max(0.0, min(1.0, fraction)) * 100))
        if text:
            self.state_label.setText(text)

    def _analysis_done(self, result) -> None:
        self._set_state('Анализ завершён')
        self.project.last_result = result
        self.bottom.tasks.finish(getattr(self, '_task_row', -1), 'готово')
        self.bottom.results.show_result(result)
        self.refresh_objects()
        if result.params.registration == 'manual':
            self.registration.show_residuals(result.matrix)
        for w in result.warnings:
            self.log('warn', w)
        self.log('ok', f'Анализ завершён за {result.statistics["wall_seconds"]:.2f} с: различий {result.statistics["changed_pixels"]} пикс.')
        self.update_hint()
        self.comparison.set_running(False)
        self.comparison.show_result(result)
        try:
            self.project.store_result(result)
        except (ProjectError, OSError) as exc:
            self.statusBar().showMessage(f'Результат не сохранён в проект: {exc}', 8000)
        self.comparison.refresh_history()
        self.refresh_project_info()
        self.update_title()
        self.update_result_view()
        self.tabs.setCurrentIndex(1)

    def _analysis_failed(self, message: str) -> None:
        self._analysis_ended(f'Ошибка анализа: {message}')

    def _analysis_ended(self, text: str) -> None:
        self._set_state(text.split(';')[0])
        self.bottom.tasks.finish(getattr(self, '_task_row', -1), 'отменено' if 'отмен' in text else 'ошибка')
        self.log('warn' if 'отмен' in text else 'err', text)
        self.comparison.set_running(False)
        self.comparison.set_idle(text)

    def cancel_analysis(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            self.thread.cancel()

    def export_clicked(self, fmt: str) -> None:
        res = self.project.last_result
        if res is None:
            QMessageBox.information(self, 'Экспорт', 'Нет результата для экспорта')
            return
        _, ref = self._rgb_for_role('reference')
        path, _ = QFileDialog.getSaveFileName(self, f'Экспорт {fmt.upper()}', f'cartalyze_result.{EXPORT_EXT[fmt]}')
        if not path:
            return
        try:
            info = export_result(res, ref, fmt, path)
        except Exception as exc:
            QMessageBox.critical(self, 'Экспорт', str(exc))
            return
        self.statusBar().showMessage(f'Экспортировано и проверено чтением: {info["path"]}', 8000)

    # ---- исследования -----------------------------------------------------
    def run_research(self, key: str) -> None:
        if self.research_thread is not None and self.research_thread.isRunning():
            return
        repeats = int(self.research.repeats.value())
        from ..research import run_experiment

        def job(token, _progress):
            return run_experiment(key, repeats, token)

        self.research_thread = TaskThread(job, self)
        self.research_thread.succeeded.connect(self._research_done)
        self.research_thread.failed.connect(lambda m: self._research_end(f'Ошибка: {m}'))
        self.research_thread.cancelled.connect(lambda: self._research_end('Эксперимент отменён'))
        self.research.set_running(True)
        self.research_thread.start()

    def _research_done(self, result) -> None:
        self.research.set_running(False)
        self.research.show_result(result)

    def _research_end(self, text: str) -> None:
        self.research.set_running(False)
        self.research.show_message(text)

    def cancel_research(self) -> None:
        if self.research_thread is not None and self.research_thread.isRunning():
            self.research_thread.cancel()

    def export_research_clicked(self, fmt: str) -> None:
        if self.research.result is None:
            return
        from ..research import export_research
        path, _ = QFileDialog.getSaveFileName(self, 'Экспорт результата эксперимента',
                                              f'{self.research.result.spec.key}.{fmt}')
        if path:
            try:
                export_research(self.research.result, path, fmt)
            except (OSError, ValueError, AssertionError) as exc:
                QMessageBox.warning(self, 'Экспорт', str(exc))
                return
            self.statusBar().showMessage(f'Результат сохранён: {path}', 8000)

    # ---- помощник -----------------------------------------------------------
    def refresh_assistant_state(self) -> None:
        """Понятное состояние помощника: готов или что нужно настроить."""
        provider = str(self.settings.value('assistant/provider', 'mistral'))
        ready, text = readiness(self.settings, provider)
        self.assistant_panel.status.setText(('Готов: ' if ready else '') + text)
        self.assistant_panel.set_configured(ready)

    def assistant_settings(self) -> None:
        dlg = AssistantSettingsDialog(self.settings, self)
        if dlg.exec():
            self.config = dlg.config
            self.assistant = None
            self.refresh_assistant_state()

    def ask_assistant(self, text: str) -> None:
        if self.assist_thread is not None and self.assist_thread.isRunning():
            return
        provider = self.config.provider
        ready, why = readiness(self.settings, provider)
        if not ready:
            self.assistant_panel.append('Система', why)
            return
        ctx = Context(self.project, confirm=self.confirm_bridge.ask)
        try:
            if getattr(self, 'assistant', None) is None:
                self.assistant = Assistant(MistralClient(self.config), ctx)
            self.assistant.context = ctx
        except AssistantError as exc:
            self.assistant_panel.append('Система', str(exc))
            return
        assistant = self.assistant

        def job(token, _progress):
            ctx.cancel = token
            return assistant.ask(text, token)

        self.assist_thread = TaskThread(job, self)
        self.assist_thread.succeeded.connect(self._assistant_done)
        self.assist_thread.failed.connect(lambda m: self._assistant_end('Система', m))
        self.assist_thread.cancelled.connect(lambda: self._assistant_end('Система', 'Запрос отменён'))
        self.assistant_panel.set_busy(True)
        self.assistant_panel.status.setText('Запрос выполняется…')
        self.assist_thread.start()

    def _assistant_done(self, answer: str) -> None:
        self._assistant_end('Помощник', answer)
        self.layers.refresh()
        self.refresh_views()

    def _assistant_end(self, who: str, text: str) -> None:
        self.assistant_panel.set_busy(False)
        self.refresh_assistant_state()
        self.assistant_panel.append(who, text)

    def cancel_assistant(self) -> None:
        if self.assist_thread is not None and self.assist_thread.isRunning():
            self.assist_thread.cancel()
