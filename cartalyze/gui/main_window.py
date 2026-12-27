"""Главное окно Cartalyze (оболочка Concept D).

Верхняя панель: продукт, проект («Сохранено hh:mm» / «Не сохранено»), рабочие пространства Данные / Регистрация /
Сравнение / Изменения / Статистика / 3D / Исследования (+ «Ещё»: Объекты, Эпохи, AI Center, Пакет), «Вычислить» (F5)
с контекстным действием, История, Экспорт, Помощник, Настройки, тема, «Меню» со всеми командами.
Строка инструментов: Выбор, Панорама и контекстные инструменты; режимы сравнения; переключатели панелей F2/F3/F4.
Слева — слои, справа — контекстная панель пространства; под картой — шкала эпох; снизу — «Журнал» (F3).
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QPointF, QSettings, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QDesktopServices,
    QKeySequence,
    QPainterPath,
    QPalette,
    QTransform,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QTabWidget,
    QToolTip,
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
from ..i18n import N_, language, set_language, tr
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
from .bottom import BottomPanel, ObjectsTab
from .dialogs import AboutDialog
from .icons import icon, mark_pixmap
from .layouts import ElidedLabel, PageScroll, enable_header_tips, set_available
from .mapheader import MapHeader, format_scale, scale_denominator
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
from .shell import (
    COMPACT_WIDTH,
    EpochStrip,
    HeaderBar,
    LayerInfoPanel,
    Rail,
    ResearchSidePanel,
    Scene3DPanel,
    SidePanel,
    StartScreen,
    ToolRow,
    recent_info,
)
from .studios import BatchStudio, EpochsStudio, ObjectsStudio, SourceCatalogDialog, StatsStudio, TileSourceDialog
from .theme import PALETTES, stylesheet
from .viewer import MapView, contours_path, geometry_to_path, heat_rgba
from .workers import TaskThread

REPO_URL = 'https://github.com/ALEX047-AI/Cartalyze'

# Рабочие пространства Concept D: ключ, название, иконка, подсказка
WORKSPACES = [
    ('data', N_('Данные'), 'db', N_('Данные проекта: слои, свойства, источники · Ctrl+1')),
    ('reg', N_('Регистрация'), 'target', N_('Регистрация: контрольные точки или SIFT/ORB · Ctrl+2')),
    ('cmp', N_('Сравнение'), 'swipe', N_('Сравнение карт: наложение, шторка, мерцание · Ctrl+3')),
    ('chg', N_('Изменения'), 'changes2', N_('Различия пикселей, области изменений и их проверка · Ctrl+4')),
    ('stat', N_('Статистика'), 'chart', N_('Статистика по областям интереса и кластеры · Ctrl+5')),
    ('3d', '3D', 'cube', N_('3D Preview: карта на рельефе DEM · Ctrl+6')),
    ('res', N_('Исследования'), 'flask', N_('Исследования: эксперименты и научный отчёт · Ctrl+7')),
]
MORE_WORKSPACES = [
    ('objects', N_('Объекты'), 'box', N_('Распознавание объектов и редактор разметки')),
    ('epochs', N_('Эпохи'), 'epochs', N_('Эпохи и трекинг объектов')),
    ('ai', 'AI Center', 'chat', N_('AI Center — необязательный помощник · Ctrl+J')),
    ('batch', N_('Пакет'), 'batch', N_('Пакетная обработка пар карт')),
]
MAP_WS = ('data', 'reg', 'cmp', 'chg')
FULL_WS = ('objects', 'epochs', 'ai', 'batch')            # занимают всё рабочее поле
WS_TOOLS = {'data': ('select', 'pan', 'measure', 'area', 'note'),
            'reg': ('select', 'pan', 'register', 'measure'),
            'cmp': ('select', 'pan', 'measure', 'roi'),
            'chg': ('select', 'pan', 'roi', 'measure', 'area'),
            'stat': ('select', 'pan', 'roi', 'measure', 'area', 'note')}
WS_REC = {'data': 'single', 'reg': 'side', 'cmp': 'slider', 'chg': 'changes', 'stat': 'single'}
WS_PANEL = {'data': 'data', 'reg': 'reg', 'cmp': 'cmp', 'chg': 'chg', 'stat': 'stat', '3d': '3d', 'res': 'res'}
WS_ACT = {'data': N_('Импорт данных'), 'reg': N_('Применить привязку: регистрация и сравнение'),
          'cmp': N_('Сравнить карты'), 'chg': N_('Найти изменения'), 'stat': N_('Рассчитать статистику'),
          '3d': N_('Построить сцену'), 'res': N_('Запустить испытание'), 'objects': N_('Распознать объекты'),
          'epochs': N_('Отследить объекты по эпохам'), 'batch': N_('Запустить пакет')}
NAV_WS = {1: '3d', 2: 'res', 3: 'objects', 4: 'epochs', 5: 'stat', 6: 'ai', 7: 'batch'}
WS_NAV = {v: k for k, v in NAV_WS.items()}
MODE_TITLES = {'single': N_('одна карта'), 'side': N_('две карты'), 'overlay': N_('наложение'), 'slider': N_('шторка'),
               'changes': N_('изменения'), 'blink': N_('мерцание'), 'points': N_('точки')}
RESULT_MODES = (('overlay', N_('Маска поверх эталона')), ('swipe', N_('Шторка A | B')), ('blend', N_('Наложение B на A')),
                ('blink', N_('Мерцание A / B')), ('mask', N_('Маска различий')), ('difference', N_('Карта различий |A−B|')),
                ('heatmap', N_('Плотность изменений')), ('registered', N_('Совмещённая карта B')))
VECTOR_COLORS = ('c_accr', 'c_built', 'c_road', 'c_drain', 'c_eros')


def _shown(workspaces) -> list[tuple]:
    """Пространства с названиями и подсказками на текущем языке (для верхней панели)."""
    return [(key, tr(title), ic, tr(tip)) for key, title, ic, tip in workspaces]


def _grouped(text: str) -> str:
    """Разделитель тысяч в числе, отформатированном с ',': по-русски пробел, по-английски запятая."""
    return text.replace(',', ' ') if language() == 'ru' else text


def docs_file() -> Path | None:
    """Руководство пользователя внутри пакета/сборки; None, если файла нет."""
    roots = [Path(getattr(sys, '_MEIPASS', '')) / 'docs', Path(__file__).resolve().parents[2] / 'docs']
    for r in roots:
        if (r / 'USER_GUIDE.md').is_file():
            return r / 'USER_GUIDE.md'
    return None


def _opt(module: str, name: str):
    """Ленивая загрузка API другого пакета работ; None, если модуля/имени ещё нет."""
    import importlib
    try:
        return getattr(importlib.import_module(module, __package__), name, None)
    except ImportError:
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
        box.setWindowTitle(tr('Подтверждение действия помощника'))
        box.setText(tr('Помощник просит выполнить:\n{message}', message=message))
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        self._answer = box.exec() == QMessageBox.StandardButton.Yes
        self._event.set()

    def ask(self, message: str) -> bool:
        self._event.clear()
        self.request.emit(message)
        self._event.wait(timeout=300)
        return self._answer


_ACTIVE: list = []          # текущее главное окно (после смены языка окно пересоздаётся)


def active_window():
    """Текущее главное окно программы или None."""
    return _ACTIVE[-1] if _ACTIVE else None


class MainWindow(QMainWindow):
    def __init__(self, project: Project | None = None, settings: QSettings | None = None) -> None:
        super().__init__()
        _ACTIVE[:] = [self]
        self._handed_over = False
        self.settings = settings or QSettings('Cartalyze', 'Cartalyze')
        use_store = _opt('..settings', 'use_store')
        if use_store is not None and settings is not None:
            use_store(self.settings)                 # настройки окна — единое хранилище cartalyze.settings
        self.project = project or Project()
        self.thread: TaskThread | None = None
        self.assist_thread: TaskThread | None = None
        self.research_thread: TaskThread | None = None
        self.config = load_profile(self.settings, str(self.settings.value('assistant/provider', 'mistral')))
        self._syncing = False
        self._saved_at: str | None = None
        self.ws = 'data'
        self._last_map_ws = 'data'
        self._ws_guard = False
        self._stat_view = 'tables'
        self.nav_tool = 'select'
        self._measure_kind = 'distance'
        self._measure_pts: list[tuple[float, float]] = []
        self._measure_done: list[tuple[list, bool]] = []
        self._measure_first = None
        self._rgb_cache: dict[str, np.ndarray] = {}
        self._vec_cache: dict = {}
        self._selected_feature: tuple | None = None
        self._blink_state = True
        self.theme_name = 'dark'
        self.resize(1366, 768)
        self.setMinimumSize(1000, 600)
        self._build()
        self.apply_theme(self.settings.value('theme', 'light' if str(self.settings.value('ui/mode', 'simple')) != 'expert' else 'dark'))
        self._rebuild_project_state()
        self.refresh_assistant_state()
        enable_header_tips(self)                 # полный текст сокращённых заголовков таблиц — в подсказке

    # =========================================================================== построение
    def _build(self) -> None:
        self.layers = LayerPanel(self.project)
        if hasattr(self.layers, 'set_details_visible'):
            self.layers.set_details_visible(False)      # свойства слоя — в правой панели «Данные»
        self.registration = RegistrationPanel(self.project)
        self.comparison = ComparisonPanel(self.project)
        self.research = ResearchPanel()
        self.annotations = AnnotationPanel(self.project)
        self.engines = EnginesPanel()
        self.pick_target = ''
        self._roi_first: tuple[float, float] | None = None
        self.assistant_panel = AssistantPanel()        # совместимость 1.x; в интерфейсе помощник — AI Center
        self.view_ref, self.view_mov, self.view_res = MapView(), MapView(), MapView()
        self.view_ref.set_empty_text(tr('Эпоха A: назначьте слою роль «Эталон» или выберите эпохи A/B'))
        self.view_mov.set_empty_text(tr('Эпоха B: назначьте слою роль «Совмещаемая»'))
        self.view_res.set_empty_text(tr('Результата нет: нажмите «Вычислить» (F5)'))
        self.undo_stack = UndoStack()
        self._snap = None
        self._restoring = False
        self.view_mode = 'side'
        self.bottom = BottomPanel(self.project)
        self.confirm_bridge = ConfirmBridge(self)

        # ---- страницы центра (индексы как в 1.x: 0 карты, 1 результат, 2 3D, 3 исследования, 4.. студии)
        maps = QSplitter(Qt.Orientation.Horizontal)
        maps.setHandleWidth(1)
        self.maps_splitter = maps
        self.map_boxes = []
        self.map_headers: list[MapHeader] = []
        for v in (self.view_ref, self.view_mov):
            box = QWidget()
            lay = QVBoxLayout(box)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(0)
            head = MapHeader()
            lay.addWidget(head)
            lay.addWidget(v, 1)
            maps.addWidget(box)
            self.map_boxes.append(box)
            self.map_headers.append(head)
        maps.setStretchFactor(0, 1)
        maps.setStretchFactor(1, 1)

        result_box = QWidget()
        rl = QVBoxLayout(result_box)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        self.res_header = MapHeader()
        self.res_mode = QComboBox()
        for key, title in RESULT_MODES:
            self.res_mode.addItem(tr(title), key)
        self.res_mode.setToolTip(tr('Способ показа результата'))
        self.res_mode.currentIndexChanged.connect(self._res_mode_changed)
        self.res_slider_label = ElidedLabel(tr('Прозрачность'), min_chars=0)     # при нехватке места — в подсказке
        self.res_slider_label.setObjectName('muted')
        self.res_slider = QSlider(Qt.Orientation.Horizontal)
        self.res_slider.setRange(0, 100)
        self.res_slider.setValue(50)
        self.res_slider.setMinimumWidth(56)
        self.res_slider.setMaximumWidth(110)
        self.res_slider.valueChanged.connect(self._res_slider_changed)
        self.blink_interval = QSpinBox()
        self.blink_interval.setRange(150, 3000)
        self.blink_interval.setSingleStep(50)
        self.blink_interval.setValue(int(self.settings.value('ui/blink_ms', 600)))
        self.blink_interval.setSuffix(tr(' мс'))
        self.blink_interval.setToolTip(tr('Период мерцания A/B'))
        self.blink_interval.valueChanged.connect(self._blink_interval_changed)
        for w in (self.res_mode, self.res_slider_label, self.res_slider, self.blink_interval):
            self.res_header.add_extra(w)
        self.res_header.sync.hide()
        rl.addWidget(self.res_header)
        rl.addWidget(self.view_res, 1)
        self.blink_timer = QTimer(self)
        self.blink_timer.setInterval(self.blink_interval.value())
        self.blink_timer.timeout.connect(self._blink_tick)

        self.tabs = QTabWidget()
        self.tabs.addTab(maps, tr('Карты и регистрация'))
        self.tabs.addTab(result_box, tr('Результат'))
        self.preview3d = Preview3DWidget()
        self.tabs.addTab(self.preview3d, '3D')
        self.tabs.addTab(self.research, tr('Исследования'))
        self.objects_studio = ObjectsStudio(self.project)
        self.epochs_studio = EpochsStudio(self.project)
        self.stats_studio = StatsStudio(self.project)
        self.ai_center = AICenter(self.project, self.settings, confirm=lambda m: self.confirm_bridge.ask(m))
        self.batch_studio = BatchStudio()
        for page, title in ((self.objects_studio, tr('Объекты')), (self.epochs_studio, tr('Эпохи')),
                            (self.stats_studio, tr('Статистика')), (self.ai_center, 'AI Center'),
                            (self.batch_studio, tr('Пакет'))):
            # AI Center (пакет E6) — в вертикальной прокрутке: при 125–200 % на 768 строках колонка настроек
            # иначе сжимается по высоте и поля накладываются
            self.tabs.addTab(PageScroll(page) if page is self.ai_center else page, title)
            page.log.connect(self.log)
        self.tabs.tabBar().hide()
        self.tabs.setDocumentMode(True)
        self.tabs.currentChanged.connect(self._tab_changed)
        for studio, label in ((self.objects_studio, tr('Объекты')), (self.epochs_studio, tr('Эпохи')),
                              (self.batch_studio, tr('Пакет'))):
            studio.installEventFilter(self)
            studio.setProperty('cz_job_label', label)
        self.objects_studio.changed.connect(self._mark)
        self.epochs_studio.changed.connect(self._mark)
        self.epochs_studio.changed.connect(lambda: self.layers.refresh())
        if hasattr(self.stats_studio, 'refresh_classes'):
            self.epochs_studio.changed.connect(self.stats_studio.refresh_classes)
        self.ai_center.project_changed.connect(self._ai_changed_project)
        self.autosave_timer = QTimer(self)
        self.autosave_timer.setInterval(120_000)
        self.autosave_timer.timeout.connect(self._autosave)
        self.autosave_timer.start()
        self.session_ending = False          # завершение сеанса Windows / закрытие установщиком

        # совместимость 1.x: навигация по 8 разделам (скрыта; видимая навигация — вкладки верхней панели)
        self.nav = QTabBar()
        for title in (tr('Карта'), '3D Studio', 'Research Studio', tr('Объекты'), tr('Эпохи'), tr('Статистика'), 'AI Center',
                      tr('Пакет')):
            self.nav.addTab(title)
        self.nav.currentChanged.connect(self._nav_changed)
        self.nav.hide()

        # ---- центр: карта, шкала эпох, журнал
        self.epoch_strip = EpochStrip()
        center_top = QWidget()
        ct = QVBoxLayout(center_top)
        ct.setContentsMargins(0, 0, 0, 0)
        ct.setSpacing(0)
        ct.addWidget(self.tabs, 1)
        ct.addWidget(self.epoch_strip)
        self.log_drawer = QWidget()
        self.log_drawer.setObjectName('logdrawer')
        dl = QVBoxLayout(self.log_drawer)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.addWidget(self.bottom)
        self.bottom_dock = self.log_drawer                 # совместимость с 1.x
        self.vsplit = QSplitter(Qt.Orientation.Vertical)
        self.vsplit.setHandleWidth(1)
        self.vsplit.addWidget(center_top)
        self.vsplit.addWidget(self.log_drawer)
        self.vsplit.setStretchFactor(0, 1)
        self.vsplit.setCollapsible(0, False)
        self.vsplit.splitterMoved.connect(lambda *_: self._save_sizes())

        # ---- левая панель: слои
        self.project_info = QLabel('')
        self.project_info.setObjectName('mono')
        self.project_info.setWordWrap(True)
        self.project_info.setContentsMargins(12, 6, 12, 8)
        left_box = QWidget()
        ll = QVBoxLayout(left_box)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        ll.addWidget(self.layers, 1)
        ll.addWidget(self.project_info)
        self.left_panel = SidePanel('left', tr('Свернуть панель слоёв · F2'))
        self.left_panel.add_page('layers', left_box, tr('Слои'), 'layers')

        # ---- правая панель: контекст рабочего пространства
        self.right_panel = SidePanel('right', tr('Свернуть панель параметров · F4'))
        self.layer_info = LayerInfoPanel()
        self.layer_info.changed.connect(self._layer_props_changed)
        self.data_tabs = QTabWidget()
        self.data_tabs.setDocumentMode(True)
        self.data_tabs.addTab(self.layer_info, tr('Свойства'))
        self.data_tabs.addTab(self.engines, tr('Движки'))
        self.right_panel.add_page('data', self.data_tabs, tr('Свойства слоя'), 'layers')
        self.right_panel.add_page('reg', self.registration, tr('Регистрация'), 'target')
        self.right_panel.add_page('cmp', self.comparison, tr('Сравнение карт'), 'swipe')
        self.changes_panel = None
        ChangesPanel = _opt('.changes_panel', 'ChangesPanel')
        if ChangesPanel is not None:
            try:
                self.changes_panel = ChangesPanel(self.project)
            except Exception:  # noqa: BLE001 — панель пакета B2 не должна ломать окно
                self.changes_panel = None
        if self.changes_panel is not None:
            self.right_panel.add_page('chg', self.changes_panel, tr('Изменения'), 'changes2')
        else:
            self.changes_fallback = ObjectsTab()
            self.changes_fallback.export_requested.connect(self.export_objects_clicked)
            self.right_panel.add_page('chg', self.changes_fallback, tr('Изменения'), 'changes2')
        self.right_panel.add_page('stat', self.annotations, tr('Области интереса и заметки'), 'chart')
        self.measure_panel = None
        MeasurePanel = _opt('.measure_panel', 'MeasurePanel')
        if MeasurePanel is not None:
            try:
                self.measure_panel = MeasurePanel(self.project)
                self.right_panel.add_page('measure', self.measure_panel, tr('Измерение'), 'ruler')
            except Exception:  # noqa: BLE001
                self.measure_panel = None
        self.scene_panel = Scene3DPanel()
        self.scene_panel.rebuild.connect(self.update_3d)
        self.right_panel.add_page('3d', self.scene_panel, '3D Preview', 'cube')
        self.research_side = ResearchSidePanel()
        self.research_side.save_requested.connect(self.save_research_to_project)
        self.research_side.report_requested.connect(self.export_research_report)
        self.right_panel.add_page('res', self.research_side, tr('Исследования'), 'flask')
        self.right_panel.set_page('data')

        self.left_rail = Rail(tr('Слои'), tr('Показать панель слоёв · F2'), 'left')
        self.right_rail = Rail(tr('Параметры'), tr('Показать панель параметров · F4'), 'right')
        self.hsplit = QSplitter(Qt.Orientation.Horizontal)
        self.hsplit.setHandleWidth(1)
        center = QWidget()
        cl = QVBoxLayout(center)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(self.vsplit)
        center.setMinimumWidth(360)            # иначе минимальный размер страниц студий не даёт раскрыть панели
        self.hsplit.addWidget(self.left_panel)
        self.hsplit.addWidget(center)
        self.hsplit.addWidget(self.right_panel)
        self.hsplit.setStretchFactor(1, 1)
        self.hsplit.setCollapsible(1, False)
        self.hsplit.setCollapsible(0, False)
        self.hsplit.setCollapsible(2, False)
        self.hsplit.splitterMoved.connect(lambda *_: self._save_sizes())
        self.left_panel.setMinimumWidth(200)
        self.right_panel.setMinimumWidth(280)
        workspace = QWidget()
        wl = QHBoxLayout(workspace)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(0)
        wl.addWidget(self.left_rail)
        wl.addWidget(self.hsplit, 1)
        wl.addWidget(self.right_rail)
        self.workspace = workspace
        self._docks = (self.left_panel, self.right_panel)
        self._sizes_restored = False
        for panel, rail in ((self.left_panel, self.left_rail), (self.right_panel, self.right_rail)):
            panel.collapse_requested.connect(lambda p=panel: self._set_panel(p, False))
            rail.show_requested.connect(lambda p=panel: self._set_panel(p, True))
            panel.visibility_changed.connect(lambda _v, p=panel, r=rail: self._panel_visibility(p, r))
        self.left_rail.hide()
        self.right_rail.hide()

        # ---- старт и общий каркас
        self.header = HeaderBar(_shown(WORKSPACES), _shown(MORE_WORKSPACES))
        self.header.ws_selected.connect(self.set_workspace)
        self.toolbar = ToolRow()
        self.start_screen = StartScreen([
            ('new', tr('Новый проект'), tr('Пустой проект: имя, папка, система координат · Ctrl+N'), self.new_project_dialog,
             True),
            ('open', tr('Открыть проект…'), tr('Файл .czproj с диска · Ctrl+O'), self.open_project, False),
            ('demo', tr('Открыть демо-проект'), tr('Синтетические карты 1950/1975/2000 с привязкой и DEM'), self.make_demo, False),
            ('settings', tr('Настройки'), tr('Интерфейс, вычисления, помощник ИИ, пути данных · Ctrl+,'), self.open_settings,
             False),
            ('docs', tr('Документация'), tr('Руководство пользователя и сочетания клавиш · F1'), self.open_docs, False)],
            __version__)
        self.start = self.start_screen
        self.start_buttons = self.start_screen.buttons
        self.recent_box = self.start_screen.recent_box
        self.start_screen.open_requested.connect(self.open_project)
        self.start_screen.reveal_requested.connect(self._reveal)
        self.logo_label = self.header.mark
        self.theme_button = self.header.icon_buttons['theme']
        self.theme_button.clicked.connect(lambda: self.apply_theme('light' if self.theme_name == 'dark' else 'dark'))
        self.stack = QStackedWidget()
        self.stack.addWidget(self.start)
        self.stack.addWidget(self.workspace)
        # ---- простой режим 2.1: шаги 1–5, стартовый экран и мастер поверх того же окна
        from .guided import GuidedController
        self.ui_mode = 'simple' if str(self.settings.value('ui/mode', 'simple')) != 'expert' else 'expert'
        self.guided = GuidedController(self)
        self.step_rail = self.guided.rail
        self.welcome = self.guided.welcome
        self.stack.addWidget(self.welcome)
        self.right_panel.add_page('guide', self.guided.panel, tr('Шаги'), 'target', scroll=False)
        root = QWidget()
        rlay = QVBoxLayout(root)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.setSpacing(0)
        rlay.addWidget(self.step_rail)
        rlay.addWidget(self.header)
        rlay.addWidget(self.toolbar)
        rlay.addWidget(self.stack, 1)
        self.setCentralWidget(root)

        # ---- строка состояния
        self.engine_label = QLabel('')
        # при 150–200 % строка состояния переполняется: координаты, CRS и состояние сокращаются (полный текст —
        # в подсказке), масштаб карты не сокращается никогда
        self.coord_label = ElidedLabel('', min_chars=8)
        self.crs_label = ElidedLabel('', min_chars=6)
        self.scale_label = QLabel('')
        self.hint = ElidedLabel('', min_chars=0)          # длинная подсказка сокращается, полный текст — в подсказке
        self.hint.setObjectName('hint')
        self.mode_label = QLabel('')
        self.state_label = ElidedLabel(tr('Готово'), min_chars=8)
        self.progress = QProgressBar()
        self.progress.setFixedWidth(64)
        self.progress.setTextVisible(False)
        self.progress.hide()
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        for w in (self.engine_label, self.coord_label, self.crs_label, self.scale_label):
            sb.addWidget(w)
        sb.addWidget(self.hint, 1)
        for w in (self.state_label, self.progress, self.mode_label):
            sb.addPermanentWidget(w)

        self.tool_actions: dict[str, QAction] = {}
        self._icon_actions: list[tuple[QAction, str]] = []
        self._shortcuts()
        self._menus()
        self._toolbar()
        self._connect()
        self._leave_workspace()

    # ---- задания студий в «Задачах» ------------------------------------------
    def eventFilter(self, obj, event) -> bool:
        """Фоновые расчёты студий (TaskThread с родителем-студией) регистрируются в «Задачах» с отменой."""
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.Type.ChildAdded and obj.property('cz_job_label'):
            QTimer.singleShot(0, lambda o=obj: self._adopt_studio_threads(o))
        return super().eventFilter(obj, event)

    def _adopt_studio_threads(self, studio) -> None:
        try:
            threads = studio.findChildren(TaskThread)
        except RuntimeError:
            return
        for th in threads:
            if th.property('cz_adopted') or not (th.isRunning() or th.isFinished()):
                continue
            th.setProperty('cz_adopted', True)
            label = tr('{studio}: расчёт', studio=studio.property('cz_job_label'))
            row = self.bottom.tasks.start(label, 'studio', cancel_token=getattr(th, 'token', None))
            if th.isFinished():
                self.bottom.tasks.finish(row, 'готово')  # i18n: skip
                continue
            th.progress.connect(lambda f, t='', r=row: self.bottom.tasks.progress(r, f, t or None))
            th.succeeded.connect(lambda _res, r=row: self.bottom.tasks.finish(r, 'готово'))  # i18n: skip
            th.failed.connect(lambda _m, r=row: self.bottom.tasks.finish(r, 'ошибка'))  # i18n: skip
            th.cancelled.connect(lambda r=row: self.bottom.tasks.finish(r, 'отменено'))  # i18n: skip

    # ---- размеры панелей ---------------------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._sizes_restored:
            QTimer.singleShot(0, self._restore_sizes)
        QTimer.singleShot(0, self._equalize_maps)

    def _restore_sizes(self) -> None:
        """Запомненные ширины панелей и высота журнала (QSettings ui/*); только когда рабочее поле на экране."""
        if self._sizes_restored or not self.hsplit.isVisible() or self.hsplit.width() < 600:
            return
        self._sizes_restored = True
        total = self.hsplit.width()
        compact = self.width() < COMPACT_WIDTH
        lw = int(self.settings.value('ui/left_width', 248 if compact else 272))
        rw = int(self.settings.value('ui/right_width', 330 if compact else 380))
        self.hsplit.setSizes([lw, max(300, total - lw - rw), rw])
        lh = int(self.settings.value('ui/log_height', 170))
        vt = max(400, self.vsplit.height() or self.height() - 120)
        self.vsplit.setSizes([vt - lh, lh])

    def _save_sizes(self) -> None:
        s = self.hsplit.sizes()
        if self.left_panel.isVisible() and s[0] > 0:
            self.settings.setValue('ui/left_width', s[0])
        if self.right_panel.isVisible() and s[2] > 0:
            self.settings.setValue('ui/right_width', s[2])
        v = self.vsplit.sizes()
        if self.log_drawer.isVisible() and len(v) > 1 and v[1] > 0:
            self.settings.setValue('ui/log_height', v[1])

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        compact = self.width() < COMPACT_WIDTH
        self.header.set_compact(compact)
        self.toolbar.set_compact(compact)
        self.start_screen.set_compact(compact)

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

    def _set_panel(self, panel: SidePanel, visible: bool) -> None:
        panel.setVisible(visible)
        if visible and panel is self.right_panel and self.ws in FULL_WS:
            self._docks_saved = None

    def _panel_visibility(self, panel: SidePanel, rail: Rail) -> None:
        in_ws = self.stack.currentWidget() is self.workspace
        full = self.ws in FULL_WS
        rail.setVisible(in_ws and not full and panel.isHidden())
        key = 'ui/left_collapsed' if panel is self.left_panel else 'ui/right_collapsed'
        if in_ws and not full and not self._ws_guard:
            self.settings.setValue(key, panel.isHidden())
        self._sync_panel_toggles()

    def _sync_panel_toggles(self) -> None:
        if not hasattr(self, 'panel_actions'):
            return
        for key, w in (('layers', self.left_panel), ('params', self.right_panel), ('log', self.log_drawer)):
            act = self.panel_actions[key]
            act.blockSignals(True)
            act.setChecked(not w.isHidden())
            act.blockSignals(False)

    # ---- стартовый экран ------------------------------------------------------
    def _start_page(self) -> QWidget:            # совместимость: страница создаётся в _build
        return self.start_screen

    def _fill_start_engines(self) -> None:
        from ..analysis import engine_status
        st = engine_status()
        qgis = st['qgis']
        rows = [('ok', 'Native Engine', tr('готов'), tr('OpenCV + NumPy, работает без QGIS')),
                ('ok' if qgis['available'] else 'off', 'QGIS / GDAL', tr('доступен') if qgis['available'] else tr('недоступен'),
                 tr('QGIS не обязателен') if qgis['available'] else str(qgis.get('reason', tr('не найден')))[:200])]
        provider = str(self.settings.value('assistant/provider', 'mistral'))
        try:
            ready, why = readiness(self.settings, provider)
        except Exception as exc:  # noqa: BLE001
            ready, why = False, str(exc)
        rows.append(('ok' if ready else 'off', tr('Помощник ИИ'), tr('готов') if ready else tr('не настроен'), why))
        mem = self._memory_limit()
        rows.append(('ok', tr('Лимит памяти'), tr('{v} ГиБ', v=f'{mem / 2 ** 30:.1f}'), tr('Настройки → Вычисления')))
        self.start_screen.set_env(rows)
        self.start_engines = self.start_screen         # совместимость: сведения о движках на стартовом экране

    def _fill_recent(self) -> None:
        while self.recent_box.count():
            w = self.recent_box.takeAt(0).widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        recent = [p for p in self.settings.value('recent', []) or [] if Path(p).is_file()][:20]
        items = []
        for p in recent:
            try:
                items.append(recent_info(p))
            except OSError:
                continue
        self.start_screen.set_recent(items)
        if not items:
            lab = QLabel(tr('Пока пусто — создайте проект или откройте демонстрационный.'))
            lab.setObjectName('muted')
            self.recent_box.addWidget(lab)

    def _reveal(self, path: str) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))

    # =========================================================================== команды
    def _act(self, menu, title, fn, shortcut=None, icon_key: str | None = None) -> QAction:
        act = QAction(title, self)
        if shortcut:
            act.setShortcut(shortcut)
            act.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        act.triggered.connect(lambda _=False: fn())
        if menu is not None:
            menu.addAction(act)
        self.addAction(act)
        if icon_key:
            self._icon_actions.append((act, icon_key))
        return act

    def _shortcuts(self) -> None:
        """Сочетания из макета: Ctrl+1..7 пространства, F5 вычислить, Ctrl+H/E/J/, — история, экспорт,
        помощник, настройки; Esc — отмена, только пока выполняется анализ."""
        for i, (key, *_r) in enumerate(WORKSPACES, 1):
            self._act(None, tr('Пространство {n}', n=i), lambda k=key: self.set_workspace(k), f'Ctrl+{i}')
        self.act_compute = self._act(None, tr('Вычислить'), self.compute_clicked, 'F5')
        self.act_history = self._act(None, tr('История анализов…'), self.open_history, 'Ctrl+H', 'history')
        self.act_export = self._act(None, tr('Экспорт результатов…'), self.open_export, 'Ctrl+E', 'exportI')
        self.act_assistant = self._act(None, tr('Помощник (AI Center)'), lambda: self.set_workspace('ai'), 'Ctrl+J', 'chat')
        self.act_settings = self._act(None, tr('Настройки…'), self.open_settings, 'Ctrl+,', 'gear')
        self.act_cancel = self._act(None, tr('Отменить анализ'), self.cancel_analysis, 'Esc')
        self.act_cancel.setEnabled(False)                 # Esc действует только во время анализа
        self.act_cancel.setToolTip(tr('Доступно только во время выполнения анализа'))
        self.act_start = self._act(None, tr('К списку проектов'), self.close_project_to_start, 'Ctrl+Shift+O')
        h = self.header
        h.compute.clicked.connect(self.compute_clicked)
        h.icon_buttons['history'].clicked.connect(self.open_history)
        h.icon_buttons['export'].clicked.connect(self.open_export)
        h.icon_buttons['assistant'].clicked.connect(lambda: self.set_workspace('ai'))
        h.icon_buttons['settings'].clicked.connect(self.open_settings)
        h.project.clicked.connect(self._project_menu)
        self.export_button = h.icon_buttons['export']

    def _menus(self) -> None:
        """Все команды 1.x собраны в компактном «Меню» (кнопка ☰ верхней панели) — ничего не потеряно."""
        mb = self.main_menu = QMenu(self)
        f = mb.addMenu(tr('Файл'))
        self._act(f, tr('Новый проект…'), self.new_project_dialog, QKeySequence.StandardKey.New)
        self._act(f, tr('Открыть проект…'), self.open_project, QKeySequence.StandardKey.Open)
        self.act_save = self._act(f, tr('Сохранить'), self.save_project, QKeySequence.StandardKey.Save)
        self._act(f, tr('Сохранить как…'), self.save_project_as, QKeySequence('Ctrl+Shift+S'))
        self._act(f, tr('Сохранить с копиями данных…'), lambda: self.save_project_as(True))
        self._act(f, tr('Экспорт переносимого архива (.czpkg)…'), self.export_archive_clicked)
        self._act(f, tr('Открыть переносимый архив…'), self.import_archive_clicked)
        self._act(f, tr('Восстановить после сбоя…'), self.recover_clicked)
        f.addSeparator()
        self._act(f, tr('Импорт данных…'), self.import_data_dialog, QKeySequence('Ctrl+I'))
        self._act(f, tr('Импорт карты (растр)…'), self.import_raster)
        self._act(f, tr('Импорт GeoJSON…'), self.import_vector)
        self._act(f, tr('Импорт векторов (SHP, GPKG, KML, CSV)…'), self.import_vector_any)
        self.export_menu = f.addMenu(tr('Экспорт результата'))
        self._fill_export_menu(self.export_menu)
        f.addAction(self.act_export)
        f.addSeparator()
        f.addAction(self.act_start)
        self._act(f, tr('Выход'), self.close, QKeySequence.StandardKey.Quit)
        e = mb.addMenu(tr('Правка'))
        self.act_undo = self._act(e, tr('Отменить'), self.undo_clicked, QKeySequence.StandardKey.Undo)
        self.act_redo = self._act(e, tr('Повторить'), self.redo_clicked, QKeySequence.StandardKey.Redo)
        e.addSeparator()
        self._act(e, tr('Сохранить последнее измерение как заметку'), self.save_measurement_annotation)
        self._act(e, tr('Очистить измерения на карте'), self.clear_measurements)
        v = mb.addMenu(tr('Вид'))
        self.act_ui_mode = self._act(v, tr('Простой режим') if self.ui_mode == 'expert' else tr('Режим эксперта'),
                                     self.toggle_ui_mode, QKeySequence('Ctrl+Shift+E'))
        self._act(v, tr('Тёмная тема'), lambda: self.apply_theme('dark'))
        self._act(v, tr('Светлая тема'), lambda: self.apply_theme('light'))
        v.addSeparator()
        self.act_sync = QAction(tr('Синхронные карты'), self, checkable=True, checked=True)
        self.act_sync.toggled.connect(self._sync_toggled)
        v.addAction(self.act_sync)
        self._act(v, tr('Переключить 2D/3D'), lambda: self.toggle_3d())
        self._act(v, tr('Вписать карты в окно'), lambda: self.fit_all(), QKeySequence('Home'))
        self._act(v, tr('Увеличить'), lambda: self._zoom(1.25), QKeySequence('+'))
        self._act(v, tr('Уменьшить'), lambda: self._zoom(0.8), QKeySequence('-'))
        v.addSeparator()
        self._act(v, tr('Панель слоёв'), lambda: self._toggle_dock(self.left_panel))
        self._act(v, tr('Панель параметров'), lambda: self._toggle_dock(self.right_panel))
        self._act(v, tr('Журнал'), lambda: self._toggle_dock(self.log_drawer))
        ws = v.addMenu(tr('Рабочее пространство'))
        for key, title, *_r in (*WORKSPACES, *MORE_WORKSPACES):
            ws.addAction(tr(title), lambda k=key: self.set_workspace(k))
        d = mb.addMenu(tr('Данные'))
        self._act(d, tr('Импорт данных…'), self.import_data_dialog)
        self._act(d, tr('Импорт векторов (GeoJSON, SHP, GPKG, KML, CSV)…'), self.import_vector_any)
        self._act(d, tr('Каталог источников…'), lambda: SourceCatalogDialog(self.project, self).exec())
        self._act(d, tr('Сетевая карта (XYZ/WMS/WMTS)…'), self.network_map_clicked)
        self._act(d, tr('Поменять эпохи A и B'), self.swap_epochs)
        m = mb.addMenu(tr('Карты'))
        self._act(m, tr('Ручная регистрация'), lambda: self._open_side('reg'))
        self._act(m, tr('Автоматическая регистрация (ORB/SIFT)'), lambda: self._open_side('reg', 'orb'))
        self._act(m, tr('Показать контрольные точки'), lambda: self.set_view_mode('points'))
        m.addSeparator()
        self._act(m, tr('Привязать скан по опорным точкам…'), self.georeference_dialog, QKeySequence('Ctrl+Shift+G'))
        a = mb.addMenu(tr('Анализ'))
        self._act(a, tr('Выполнить анализ'), self.run_analysis_clicked, QKeySequence('Ctrl+R'))
        a.addAction(self.act_cancel)
        self._act(a, tr('Параметры сравнения'), lambda: self._open_side('cmp'))
        self._act(a, tr('Области интереса и заметки'), lambda: self._open_side('stat'))
        a.addAction(self.act_history)
        self._act(a, tr('Оценка точности по эталону…'), self.accuracy_dialog)
        self._act(a, 'Research Studio', lambda: self.set_workspace('res'))
        self._act(a, tr('Объекты и редактор разметки'), lambda: self.set_workspace('objects'))
        self._act(a, tr('Эпохи и трекинг'), lambda: self.set_workspace('epochs'))
        self._act(a, tr('Статистика'), lambda: self.set_workspace('stat'))
        self._act(a, tr('Пакетная обработка'), lambda: self.set_workspace('batch'))
        t = mb.addMenu(tr('Инструменты'))
        self._act(t, tr('Движки Native / QGIS'), lambda: (self.set_workspace('data'), self._open_side('data'),
                                                       self.data_tabs.setCurrentWidget(self.engines)))
        self._act(t, tr('Временная шкала'), lambda: self._open_bottom(BottomPanel.TAB_TIMELINE))
        t.addAction(self.act_assistant)
        self._act(t, tr('Подключение помощника ИИ…'), self.assistant_settings)
        t.addAction(self.act_settings)
        h = mb.addMenu(tr('Справка'))
        self._act(h, tr('Документация'), self.open_docs, QKeySequence('F1'))
        self._act(h, tr('О программе'), lambda: AboutDialog(self).exec())
        self.header.icon_buttons['menu'].setMenu(mb)
        for menu in [mb, *mb.findChildren(QMenu)]:
            menu.setToolTipsVisible(True)             # причины недоступных пунктов видны в подсказке

    def _fill_export_menu(self, menu: QMenu) -> None:
        from .. import export as exp
        formats = getattr(exp, 'EXPORT_FORMATS', tuple(EXPORT_EXT))
        labels = getattr(exp, 'EXPORT_LABELS', {})
        for fmt in formats:
            menu.addAction(tr(labels[fmt]) if fmt in labels else fmt.upper(), lambda fm=fmt: self.export_clicked(fm))

    def _open_side(self, key: str, registration: str | None = None) -> None:
        if key in ('reg', 'cmp', 'stat', 'data') and self.ws != key and key in WS_PANEL:
            self.set_workspace(key)
        self.right_panel.show()
        self.right_panel.set_page(key)
        if registration:
            self.registration.mode.setCurrentIndex(max(0, self.registration.mode.findData(registration)))

    def _open_bottom(self, index: int) -> None:
        self.log_drawer.show()
        self.bottom.setCurrentIndex(index)

    def _connect(self) -> None:
        self.layers.changed.connect(self._layers_changed)
        self.layers.add_raster.connect(self.import_data_dialog)
        self.layers.add_vector.connect(self.import_vector)
        tree = getattr(self.layers, 'tree', None)
        if tree is not None and hasattr(tree, 'itemSelectionChanged'):
            tree.itemSelectionChanged.connect(self._layer_selected)
        self.registration.points_changed.connect(self._points_changed)
        self.registration.pick_toggled.connect(lambda on: self._pick_toggled(on, 'registration'))
        self.annotations.roi_requested.connect(lambda on: self._pick_toggled(on, 'roi'))
        self.annotations.note_requested.connect(lambda on: self._pick_toggled(on, 'note'))
        self.annotations.changed.connect(self._annotations_changed)
        self.annotations.export_requested.connect(self.export_rois_clicked)
        self.comparison.open_requested.connect(self.open_run)
        self.comparison.repeat_requested.connect(self.repeat_run)
        self.view_mov.clicked.connect(self._mov_clicked)
        self.view_ref.clicked.connect(self._ref_clicked)
        self.view_res.clicked.connect(self._ref_clicked)
        for v in (self.view_ref, self.view_res):
            v.double_clicked.connect(lambda _x, _y: self._measure_finish())
        for v in (self.view_ref, self.view_mov):
            v.view_changed.connect(lambda v=v: self._sync_views(v))
            v.view_changed.connect(self.refresh_status)
            v.cursor_moved.connect(lambda x, y, v=v: self._show_coords(v, x, y))
        self.view_res.view_changed.connect(self.refresh_status)
        self.view_res.cursor_moved.connect(lambda x, y: self._show_coords(self.view_ref, x, y))
        self.view_res.swipe_moved.connect(self._swipe_dragged)
        for head, view in ((self.map_headers[0], self.view_ref), (self.map_headers[1], self.view_mov),
                           (self.res_header, self.view_res)):
            head.zoom_in.connect(lambda v=view: self._zoom_view(v, 1.25))
            head.zoom_out.connect(lambda v=view: self._zoom_view(v, 0.8))
            head.fit.connect(lambda v=view: (setattr(v, '_user_zoomed', False), v.fit()))
            head.sync_toggled.connect(self.act_sync.setChecked)
        self.comparison.run_requested.connect(self.run_analysis_clicked)
        self.comparison.cancel_requested.connect(self.cancel_analysis)
        self.comparison.export_requested.connect(self.export_clicked)
        self.research.run_requested.connect(self.run_research)
        self.research.cancel_requested.connect(self.cancel_research)
        self.research.export_requested.connect(self.export_research_clicked)
        self.engines.engine_selected.connect(self._engine_selected)
        self.registration.engine.currentIndexChanged.connect(
            lambda _i: self.engines.refresh(self.registration.engine.currentData()))
        self.bottom.timeline.changed.connect(self._timeline_changed)
        self.bottom.objects.export_requested.connect(self.export_objects_clicked)
        self.assistant_panel.send_requested.connect(self.ask_assistant)
        self.assistant_panel.cancel_requested.connect(self.cancel_assistant)
        self.assistant_panel.settings_requested.connect(self.assistant_settings)
        self.epoch_strip.swap_requested.connect(self.swap_epochs)
        self.epoch_strip.add_requested.connect(self.import_data_dialog)
        self.epoch_strip.epoch_chosen.connect(self._epoch_chosen)
        self.right_panel.page_changed.connect(self._right_page_changed)
        if self.changes_panel is not None:
            for sig, fn in (('select_change', self._change_selected), ('zoom_requested', self._zoom_to_bbox),
                            ('changed', self._mark)):
                s = getattr(self.changes_panel, sig, None)
                if s is not None:
                    s.connect(fn)
        if self.measure_panel is not None:
            req = getattr(self.measure_panel, 'request_tool', None)
            if req is not None:
                req.connect(self._measure_tool_requested)
            sv = getattr(self.measure_panel, 'save_as_annotation', None)
            if sv is not None:
                sv.connect(lambda *_a: (self.annotations.refresh(), self.refresh_shapes(), self._mark()))

    # =========================================================================== строка инструментов
    def _tool_action(self, key: str, title: str, tip: str, fn, shortcut=None, checkable=False,
                     icon_key: str | None = None) -> QAction:
        act = QAction(title, self)
        act.setCheckable(checkable)
        keys = ''
        if shortcut:
            act.setShortcut(QKeySequence(shortcut))
            keys = f' · {act.shortcut().toString(QKeySequence.SequenceFormat.NativeText)}'
        act.setToolTip(f'{title}{keys}\n{tip}' if tip else f'{title}{keys}')
        act.setStatusTip(tip or title)
        if checkable:
            act.toggled.connect(lambda on, k=key: fn(on))
        else:
            act.triggered.connect(lambda _=False: fn())
        self.addAction(act)
        self._icon_actions.append((act, icon_key or key))
        self.tool_actions[key] = act
        return act

    def _toolbar(self) -> None:
        tb = self.toolbar
        A = self._tool_action
        group = QActionGroup(self)
        group.setExclusive(False)
        for key, title, tip, sc, ic in (
                ('select', tr('Выбор'), tr('Щелчок — объект слоя или область изменений; перетаскивание — сдвиг'), 'V', 'cursor'),
                ('pan', tr('Панорама'), tr('Перетаскивание — сдвиг · колесо — масштаб'), 'H', 'hand'),
                ('register', tr('Точки привязки'), tr('Щелчок на B (совмещаемой), затем тот же объект на A'), 'G', 'gcp'),
                ('measure', tr('Измерение'), tr('Расстояние: щелчок — вершина · двойной щелчок — завершить'), 'M', 'ruler'),
                ('area', tr('Площадь'), tr('Площадь многоугольника: щелчки — вершины · двойной щелчок — завершить'),
                 'Shift+M', 'area'),
                ('roi', tr('Область'), tr('Область интереса: два противоположных угла на карте A'), 'R', 'roi2'),
                ('note', tr('Заметка'), tr('Щелчок на карте A; текст — в панели «Области интереса и заметки»'), 'N', 'note')):
            act = A(key, title, tip, lambda on, k=key: self._set_tool(k, on), sc, True, ic)
            group.addAction(act)
            tb.add_tool(key, act)
        self.tool_actions['select'].setChecked(True)
        modes = QActionGroup(self)
        self.mode_actions = {}
        for key, title, tip, sc, ic in (
                ('single', tr('Одна'), tr('Одна карта (эпоха A) со всеми видимыми слоями'), '1', 'single'),
                ('side', tr('Две'), tr('Эпохи A и B рядом, синхронный сдвиг и масштаб'), '2', 'side'),
                ('overlay', tr('Наложение'), tr('Совмещённая B поверх A с регулируемой прозрачностью (нужен результат)'), '3',
                 'overlay'),
                ('slider', tr('Шторка'), tr('Шторка A | B, ручку можно перетаскивать по карте (нужен результат)'), '4', 'swipe'),
                ('changes', tr('Изменения'), tr('Маска различий и контуры областей поверх A (нужен результат)'), '5',
                 'changes2'),
                ('blink', tr('Мерцание'), tr('Попеременный показ A и совмещённой B (нужен результат)'), '6', 'blink'),
                ('points', tr('Точки'), tr('Контрольные точки на обеих картах и панель регистрации'), None, 'points')):
            act = A('mode_' + key, title, tip, lambda on, k=key: on and self.set_view_mode(k), sc, True, ic)
            modes.addAction(act)
            self.mode_actions[key] = act
            if key != 'points':
                tb.add_mode(key, act)
        self.mode_actions['side'].setChecked(True)
        views = QActionGroup(self)
        self.stat_view_actions = {}
        for key, title, tip, ic in (('tables', tr('Таблицы'), tr('Статистика ОИ и кластеры'), 'chart'),
                                    ('map', tr('Карта'), tr('Карта A для разметки областей интереса'), 'single')):
            act = A('view_' + key, title, tip, lambda on, k=key: on and self._set_stat_view(k), None, True, ic)
            views.addAction(act)
            tb.add_view(key, act)
            self.stat_view_actions[key] = act
        self.stat_view_actions['tables'].setChecked(True)
        cams = QActionGroup(self)
        self.camera_actions = {}
        for key, title, tip, sc in (('perspective', tr('Перспектива'), tr('Перспективная камера 3D-сцены'), 'P'),
                                    ('top', tr('Сверху'), tr('Ортогональный вид сверху'), 'T'),
                                    ('low', tr('Низкий угол'), tr('Низкий угол обзора'), 'L')):
            act = A('cam_' + key, title, tip, lambda on, k=key: on and self._set_camera(k), sc, True, 'cube')
            cams.addAction(act)
            tb.add_camera(key, act)
            self.camera_actions[key] = act
        self.camera_actions['perspective'].setChecked(True)
        self.panel_actions = {}
        for key, title, tip, sc, ic, target in (
                ('layers', tr('Слои'), tr('Панель слоёв'), 'F2', 'panelL', lambda: self.left_panel),
                ('log', tr('Журнал'), tr('Журнал: сообщения и задачи'), 'F3', 'panelB', lambda: self.log_drawer),
                ('params', tr('Параметры'), tr('Панель параметров'), 'F4', 'panelR', lambda: self.right_panel)):
            act = A(key, title, tip, lambda _on, t=target: self._toggle_dock(t()), sc, True, ic)
            tb.add_panel_toggle(key, act)
            self.panel_actions[key] = act
        self.zoom_in_action = self.tool_actions.get('zoom_in')

    def _toggle_dock(self, w: QWidget) -> None:
        w.setVisible(w.isHidden())
        if w is self.log_drawer and w.isVisible():
            lh = int(self.settings.value('ui/log_height', 170))
            total = sum(self.vsplit.sizes())
            if self.vsplit.sizes()[1] < 60:
                self.vsplit.setSizes([max(200, total - lh), lh])
        if w is self.log_drawer:
            self.settings.setValue('ui/log_visible', w.isVisible())
        self._sync_panel_toggles()

    def _zoom_view(self, view: MapView, factor: float) -> None:
        view.zoom(factor)

    def _zoom(self, factor: float) -> None:
        """«+»/«−»: при синхронных картах масштабируется эталон, вторая карта следует за ним (раньше масштаб
        применялся к обеим и через синхронизацию удваивался: +25 % давало +56 %)."""
        if self.tabs.currentIndex() == 1:
            views = (self.view_res,)
        elif self.act_sync.isChecked() and self.view_ref.has_image() and self.view_mov.has_image():
            views = (self.view_ref,)
        else:
            views = tuple(v for v in (self.view_ref, self.view_mov) if v.isVisible()) or (self.view_ref,)
        for v in views:
            v.zoom(factor)

    def _set_camera(self, key: str) -> None:
        """Камера 3D-сцены из строки инструментов (P/T/L); вне пространства 3D переключает в него."""
        if self.ws != '3d':
            self.set_workspace('3d')
        self.preview3d.apply_preset(key)

    def toggle_3d(self) -> None:
        self.tabs.setCurrentIndex(0 if self.tabs.currentIndex() == 2 else 2)

    def _set_tool(self, name: str, on: bool) -> None:
        mapping = {'register': self.registration.pick, 'roi': self.annotations.roi_btn, 'note': self.annotations.note_btn}
        if on and name not in ('pan', 'select'):
            if name == 'register':
                if self.view_mode not in ('side', 'points'):
                    self.set_view_mode('side')
            elif self.tabs.currentIndex() not in (0, 1):
                if self.ws == 'stat':
                    self.stat_view_actions['map'].setChecked(True)
                else:
                    self.tabs.setCurrentIndex(0)
        if name in mapping:
            mapping[name].setChecked(on)
        elif name in ('measure', 'area'):
            if on:
                self._measure_kind = 'distance' if name == 'measure' else 'area'
                self._measure_azimuth = False
            self._pick_toggled(on, 'measure')
            if on and self.measure_panel is not None and self.ws != 'reg':
                self._show_measure_panel(True)
        else:                                           # выбор/панорама: сбросить все режимы кликов
            if on:
                self.nav_tool = name
            for b in mapping.values():
                if b.isChecked():
                    b.setChecked(False)
            if self.pick_target == 'measure':
                self._pick_toggled(False, 'measure')
            self._apply_pick()
        self._sync_tool_actions()
        self.update_hint()

    def _sync_tool_actions(self) -> None:
        current = self.pick_target or self.nav_tool
        key = {'registration': 'register'}.get(current, current)
        if key == 'measure' and self._measure_kind == 'area':
            key = 'area'
        for k in ('select', 'pan', 'register', 'measure', 'area', 'roi', 'note'):
            act = self.tool_actions[k]
            act.blockSignals(True)
            act.setChecked(k == key)
            act.blockSignals(False)

    def _apply_pick(self) -> None:
        active = bool(self.pick_target) or self.nav_tool == 'select'
        self.view_ref.pick_mode = active
        self.view_res.pick_mode = active and self.pick_target != 'registration'
        self.view_mov.pick_mode = self.pick_target == 'registration'

    # =========================================================================== рабочие пространства
    def _enter_workspace(self) -> None:
        first = self.stack.currentWidget() is not self.workspace
        self.stack.setCurrentWidget(self.workspace)
        self.header.set_start_mode(False)
        self.toolbar.show()
        self.statusBar().show()
        if first:                               # панели, свёрнутые пользователем, повторно не раскрываются
            self._ws_guard = True
            self.left_panel.setVisible(self.settings.value('ui/left_collapsed', False) not in (True, 'true'))
            self.right_panel.setVisible(self.settings.value('ui/right_collapsed', False) not in (True, 'true'))
            self.log_drawer.setVisible(self.settings.value('ui/log_visible', False) in (True, 'true'))
            self._ws_guard = False
            self._docks_saved = None
            self.set_workspace(self._initial_ws(), force=True)
            self._panel_visibility(self.left_panel, self.left_rail)
            self._panel_visibility(self.right_panel, self.right_rail)
            QTimer.singleShot(0, self._restore_sizes)
        QTimer.singleShot(0, self._equalize_maps)
        self.update_hint()
        self.refresh_status()
        self._apply_ui_layout()
        if first and self.ui_mode == 'simple':
            self.guided.go(self._initial_step())

    def _initial_ws(self) -> str:
        p = self.project
        if p.last_result is not None:
            return 'chg'
        if p.layer_by_role('reference') is not None and p.layer_by_role('moving') is not None:
            return 'reg'
        return 'data'

    def _leave_workspace(self) -> None:
        self.blink_timer.stop()
        self._docks_saved = None
        self.stack.setCurrentWidget(self.start)
        self.header.set_start_mode(True)
        self.toolbar.hide()
        self.statusBar().hide()
        self._ws_guard = True
        for d in (self.left_panel, self.right_panel, self.log_drawer, self.left_rail, self.right_rail):
            d.hide()
        self._ws_guard = False
        self.hint.setText('')
        self._fill_start_engines()
        self._fill_recent()
        self.refresh_status()
        self._apply_ui_layout()

    def set_workspace(self, key: str, force: bool = False, apply_rec: bool = True) -> None:
        """Переключить рабочее пространство: страница центра, контекстная панель, инструменты, «Вычислить»."""
        if key not in dict.fromkeys([w[0] for w in WORKSPACES + MORE_WORKSPACES]):
            return
        if self._ws_guard and not force:
            return
        if key == self.ws and not force and self.stack.currentWidget() is self.workspace:
            self._show_ws_page(apply_rec=False)
            return
        self._ws_guard = True
        try:
            prev = self.ws
            self.ws = key
            if prev != key:
                self.statusBar().clearMessage()
            if key in MAP_WS:
                self._last_map_ws = key
            self.header.set_current(key)
            self.nav.blockSignals(True)
            self.nav.setCurrentIndex(WS_NAV.get(key, 0))
            self.nav.blockSignals(False)
            # полноэкранные студии: боковые панели скрываются и возвращаются при выходе
            full = key in FULL_WS
            if full and not getattr(self, '_docks_saved', None):
                self._docks_saved = [(d, d.isVisible()) for d in (self.left_panel, self.right_panel, self.log_drawer)]
                for d, _vis in self._docks_saved:
                    d.hide()
            elif not full and getattr(self, '_docks_saved', None):
                for d, vis in self._docks_saved:
                    d.setVisible(vis)
                self._docks_saved = None
            for p, r in ((self.left_panel, self.left_rail), (self.right_panel, self.right_rail)):
                r.setVisible(not full and p.isHidden() and self.stack.currentWidget() is self.workspace)
            if key in WS_PANEL:
                self.right_panel.set_page(WS_PANEL[key])
            tools = WS_TOOLS.get(key, ())
            self.toolbar.set_tools_visible(tools)
            if (self.pick_target or self.nav_tool) not in (*tools, 'registration', '') or not tools:
                self._drop_tool_for(tools)
            elif self.pick_target == 'registration' and 'register' not in tools:
                self._drop_tool_for(tools)
            self.toolbar.set_modes_visible(key in MAP_WS)
            self.toolbar.view_seg.setVisible(key == 'stat')
            self.toolbar.cam_seg.setVisible(key == '3d')
            self.toolbar.caption.setText(tr(dict((w[0], w[1]) for w in WORKSPACES + MORE_WORKSPACES)[key]).upper())
            act = WS_ACT.get(key)
            act = tr(act) if act else None
            self.header.compute.setEnabled(act is not None)
            self.header.compute.setText(tr('Импорт') if key == 'data' else tr('Вычислить'))
            self.toolbar._adapt()            # подписи/иконки по ширине (масштаб 125–200 %)
            self.header._adapt()
            self.header.compute.setToolTip(f'{act} · F5' if act else tr('В этом пространстве нечего вычислять'))
            self.act_compute.setEnabled(act is not None)
            self._show_ws_page(apply_rec=apply_rec and (prev != key or force))
            self._update_rec_marks()
        finally:
            self._ws_guard = False
        self._sync_panel_toggles()
        self.update_hint()
        self.refresh_status()
        self._apply_ui_layout()

    # =========================================================================== простой режим / эксперт
    def _initial_step(self) -> int:
        p = self.project
        if p.last_result is not None:
            return 3
        if p.layer_by_role('reference') is not None and p.layer_by_role('moving') is not None:
            return 1
        return 0

    def set_ui_mode(self, mode: str) -> None:
        """«Простой» (шаги 1–5) или «Эксперт» (Concept D, все инструменты). Проект и результаты не меняются."""
        mode = 'expert' if mode == 'expert' else 'simple'
        prev = self.ui_mode
        self.ui_mode = mode
        self.settings.setValue('ui/mode', mode)
        if hasattr(self, 'act_ui_mode'):
            self.act_ui_mode.setText(tr('Простой режим') if mode == 'expert' else tr('Режим эксперта'))
        in_ws = self.stack.currentWidget() is self.workspace
        if mode == 'expert':
            self.stack.setCurrentWidget(self.workspace if in_ws else self.start)
            if in_ws:
                self._ws_guard = True
                self.left_panel.setVisible(self.settings.value('ui/left_collapsed', False) not in (True, 'true'))
                self._ws_guard = False
                self.toolbar.show()
                self.set_workspace(self.ws, force=True)
                if self.right_panel.current_key() == 'guide':
                    self.right_panel.set_page(WS_PANEL.get(self.ws, 'data'))
            else:
                self._fill_recent()
        self._apply_ui_layout()
        if mode == 'simple' and in_ws and prev != mode:
            self.guided.go(self._initial_step() if self.ws not in ('data', 'reg', 'cmp', 'chg') else
                           {'data': 0, 'reg': 1, 'cmp': 2, 'chg': 3}[self.ws])
        self.log('info', tr('Включён режим эксперта') if mode == 'expert' else tr('Включён простой режим (шаги 1–5)'))

    # =========================================================================== инструменты 2.1
    def georeference_dialog(self, path: str | None = None):
        from .pro_tools import GeoreferenceDialog
        dlg = GeoreferenceDialog(self, path)
        dlg.added.connect(self._add_georeferenced)
        dlg.exec()
        return dlg

    def _add_georeferenced(self, path: str) -> None:
        free = [r for r in ('reference', 'moving') if self.project.layer_by_role(r) is None]
        if self.ui_mode == 'simple' and free:
            self.guided.add_map(free[0], path)          # в простом режиме — в первую свободную ячейку A/B
        else:
            self._import(path)
        self.log('ok', tr('Привязанный скан добавлен в проект: {path}', path=path))

    def accuracy_dialog(self):
        from .pro_tools import AccuracyDialog
        res = self.project.last_result
        dlg = AccuracyDialog(self, res, getattr(res, 'georef', None) if res is not None else None)
        dlg.exec()
        return dlg

    def toggle_ui_mode(self) -> None:
        self.set_ui_mode('simple' if self.ui_mode == 'expert' else 'expert')

    def _apply_ui_layout(self) -> None:
        """Видимость частей окна по режиму: в простом — полоса шагов и панель шага, без панелей эксперта."""
        if not hasattr(self, 'guided'):
            return
        simple = self.ui_mode == 'simple'
        in_ws = self.stack.currentWidget() is self.workspace
        self.step_rail.setVisible(simple and in_ws)
        self.header.setVisible(not simple)
        if simple:
            if not in_ws and self.stack.currentWidget() is not self.welcome:
                self.stack.setCurrentWidget(self.welcome)
            if self.stack.currentWidget() is self.welcome:
                self.welcome.set_recent([p for p in (self.settings.value('recent', []) or []) if p])
            self.toolbar.hide()
            self._ws_guard = True
            for w in (self.left_panel, self.left_rail, self.right_rail):
                w.hide()
            self.epoch_strip.hide()
            if in_ws and self.ws not in FULL_WS:
                self.right_panel.show()
                self.right_panel.set_page('guide')
            self._ws_guard = False
            self.right_panel.collapse.hide()
            self.right_panel.setMinimumWidth(400)
        else:
            if self.stack.currentWidget() is self.welcome:
                self.stack.setCurrentWidget(self.start)
            self.epoch_strip.show()
            self.right_panel.collapse.show()
            self.right_panel.setMinimumWidth(280)
            if in_ws:
                self.toolbar.show()
                self.left_rail.setVisible(self.left_panel.isHidden() and self.ws not in FULL_WS)
                self.right_rail.setVisible(self.right_panel.isHidden() and self.ws not in FULL_WS)

    def _drop_tool_for(self, tools) -> None:
        for b in (self.registration.pick, self.annotations.roi_btn, self.annotations.note_btn):
            if b.isChecked():
                b.setChecked(False)
        if self.pick_target == 'measure' and 'measure' not in tools and 'area' not in tools:
            self._pick_toggled(False, 'measure')
        if self.nav_tool not in tools:
            self.nav_tool = 'select'
        self._apply_pick()
        self._sync_tool_actions()

    def _show_ws_page(self, apply_rec: bool) -> None:
        key = self.ws
        strip = key in MAP_WS or (key == 'stat' and self._stat_view == 'map')
        self.epoch_strip.setVisible(strip)
        if key in MAP_WS:
            if apply_rec:
                rec = WS_REC.get(key, 'side')
                if rec in ('overlay', 'slider', 'changes', 'blink') and self.project.last_result is None:
                    rec = 'side'
                self.set_view_mode(rec, from_ws=True)
            else:
                self.tabs.setCurrentIndex(0 if self.view_mode in ('single', 'side', 'points') else 1)
        elif key == 'stat':
            if self._stat_view == 'map':
                self.set_view_mode('single', from_ws=True)
            else:
                self.tabs.setCurrentIndex(6)
        else:
            self.blink_timer.stop()
            self.tabs.setCurrentIndex({'3d': 2, 'res': 3, 'objects': 4, 'epochs': 5, 'ai': 7, 'batch': 8}[key])
        if key == 'res':
            self.refresh_research_side()

    def _set_stat_view(self, view: str) -> None:
        self._stat_view = view
        if self.ws == 'stat':
            self._show_ws_page(apply_rec=False)

    def _update_rec_marks(self) -> None:
        rec = WS_REC.get(self.ws)
        for k, b in self.toolbar.mode_buttons.items():
            base = self.mode_actions[k].toolTip().split('\n★')[0]
            b.setToolTip(base + ('\n' + tr('★ рекомендуемый режим для этого пространства') if k == rec else ''))

    def _right_page_changed(self, key: str) -> None:
        if key == 'data':
            self._layer_selected()

    def _nav_changed(self, index: int) -> None:
        """Совместимость 1.x: раздел «Карта» (0) и студии 1..7."""
        if self._ws_guard:
            return
        self.set_workspace(NAV_WS.get(index, self._last_map_ws if self.ws not in MAP_WS else self.ws))

    def _tab_changed(self, index: int) -> None:
        """Прямое переключение страницы (2D/3D и т. п.) синхронизирует навигацию и подсветку пространства."""
        if self.tabs.widget(index) is self.preview3d:
            self.update_3d()
        if self._ws_guard:
            return
        page_ws = {2: '3d', 3: 'res', 4: 'objects', 5: 'epochs', 6: 'stat', 7: 'ai', 8: 'batch'}.get(index)
        if page_ws is None:                           # страницы карты
            if self.ws in MAP_WS or (self.ws == 'stat' and self._stat_view == 'map'):
                return
            page_ws = self._last_map_ws
        if page_ws != self.ws:
            self._ws_guard = True
            try:
                self.ws = page_ws
                self.header.set_current(page_ws)
                self.nav.blockSignals(True)
                self.nav.setCurrentIndex(WS_NAV.get(page_ws, 0))
                self.nav.blockSignals(False)
                if page_ws in WS_PANEL:
                    self.right_panel.set_page(WS_PANEL[page_ws])
                self.toolbar.set_tools_visible(WS_TOOLS.get(page_ws, ()))
                self.toolbar.set_modes_visible(page_ws in MAP_WS)
                self.toolbar.view_seg.setVisible(page_ws == 'stat')
                self.toolbar.cam_seg.setVisible(page_ws == '3d')
                self.toolbar._adapt()
                self.epoch_strip.setVisible(page_ws in MAP_WS)
            finally:
                self._ws_guard = False

    def compute_clicked(self) -> None:
        """«Вычислить» (F5): контекстное действие текущего пространства."""
        ws = self.ws
        if self.stack.currentWidget() is not self.workspace:
            return
        if ws == 'data':
            self.import_data_dialog()
        elif ws in ('reg', 'cmp', 'chg'):
            self.run_analysis_clicked()
        elif ws == 'stat':
            if self.project.last_result is None:
                QMessageBox.information(self, tr('Статистика'), tr('Нет результата анализа: сначала «Найти изменения».'))
                return
            self.stat_view_actions['tables'].setChecked(True)
            self.stats_studio.compute()
        elif ws == '3d':
            self.update_3d()
        elif ws == 'res':
            self.run_research(self.research.which.currentData())
        elif ws == 'objects':
            self.objects_studio.run()
        elif ws == 'epochs':
            self.epochs_studio.track()
        elif ws == 'batch':
            run = getattr(self.batch_studio, 'run', None)
            if callable(run):
                run()

    def _project_menu(self) -> None:
        m = QMenu(self)
        m.addAction(self.act_save)
        m.addAction(tr('Сохранить как…'), self.save_project_as)
        m.addAction(tr('Открыть проект…'), self.open_project)
        m.addSeparator()
        m.addAction(self.act_start)
        m.popup(self.header.project.mapToGlobal(self.header.project.rect().bottomLeft()))

    # =========================================================================== подсказки и состояние
    def update_hint(self) -> None:
        """Подсказка «что делать дальше» — только по реальному состоянию проекта."""
        p = self.project
        ref, mov = p.layer_by_role('reference'), p.layer_by_role('moving')
        tool = self.pick_target
        if ref is None or mov is None:
            text = (tr('Шаг 1. Импортируйте две карты (Ctrl+I или «+» в панели слоёв) — эпохи A и B; '
                       'назначьте роли «Эталон» и «Совмещаемая».'))
        elif tool == 'measure':
            text = (tr('Площадь: щелчки — вершины, двойной щелчок — завершить.') if self._measure_kind == 'area' else
                    tr('Измерение: щелчок — вершина · двойной щелчок — завершить. Метры — только при геопривязке.'))
        elif tool == 'roi':
            text = tr('Область интереса: отметьте два противоположных угла на карте A.')
        elif tool == 'note':
            text = tr('Заметка: введите текст в панели «Области интереса и заметки» и щёлкните по карте A.')
        elif tool == 'registration':
            text = tr('Точки привязки: щелчок на карте B, затем тот же объект на A · Del — удалить пару.')
        elif p.last_result is None:
            n = len(p.registration['source'])
            if n >= 3:
                text = tr('Шаг 2 выполнен: пар контрольных точек — {n}. Нажмите «Вычислить» (F5).', n=n)
            else:
                text = tr('Шаг 2. Поставьте не менее трёх пар контрольных точек (инструмент «Точки привязки», G) '
                          'или выберите автоматическую регистрацию. Сейчас пар: {n}.', n=n)
        elif self.nav_tool == 'select':
            text = tr('Выберите слой в списке или объект на карте · режимы сравнения 1–6 · Журнал — F3.')
        else:
            text = tr('Перетаскивание — сдвиг · колесо — масштаб.')
        self.hint.setText(text)
        self.hint.setToolTip(text)

    def _crs_text(self, layer) -> str:
        if layer is None or layer.kind != 'raster' or not layer.exists():
            return ''
        try:
            geo = self.project.georef_of(layer.id)
            return parse_crs(geo.crs).to_string() if geo is not None and geo.crs else tr('нет геопривязки')
        except (ProjectError, GeoError):
            return tr('нет геопривязки')

    def _pixel_m(self, layer) -> float | None:
        if layer is None or layer.kind != 'raster' or not layer.exists():
            return None
        try:
            geo = self.project.georef_of(layer.id)
            if geo is None or not geo.crs:
                return None
            crs = parse_crs(geo.crs)
            if not crs.is_projected:
                return None
            factor = crs.axis_info[0].unit_conversion_factor if crs.axis_info else 1.0
            ps = geo.pixel_size() if callable(geo.pixel_size) else geo.pixel_size
            return abs(float(ps[0])) * factor
        except (ProjectError, GeoError, AttributeError, IndexError):
            return None

    def refresh_status(self) -> None:
        """Строка состояния и масштабы в заголовках карт: только реальные данные проекта."""
        p = self.project
        ref = p.layer_by_role('reference')
        crs = self._crs_text(ref) or '—'
        self.crs_label.setText(crs if ref is not None else '')
        eng = self.registration.engine.currentData() if hasattr(self, 'registration') else p.params.engine
        busy = self.thread is not None and self.thread.isRunning()
        self.engine_label.setText(f'● {"QGIS/GDAL" if eng == "qgis" else "Native"} Engine · '
                                  f'{tr("выполняется") if busy else tr("готов")}')
        view_title = MODE_TITLES.get(self.view_mode, '')
        self.mode_label.setText(tr('Вид: {mode}', mode=tr(view_title) if view_title else '') +
                                (tr('  ·  синхр.') if self.act_sync.isChecked() and self.view_mode in ('side', 'points')
                                 else ''))
        view = self.view_res if self.tabs.currentIndex() == 1 else self.view_ref
        if ref is not None and view.has_image():
            pm = self._pixel_m(ref)
            text = format_scale(scale_denominator(pm, view.transform().m11()))
            self.scale_label.setText(text or f'{view.transform().m11() * 100:.0f} %')
        else:
            self.scale_label.setText('')
        for head, v, layer in ((self.map_headers[0], self.view_ref, ref),
                               (self.map_headers[1], self.view_mov, p.layer_by_role('moving')),
                               (self.res_header, self.view_res, ref)):
            pm = self._pixel_m(layer)
            head.set_scale_text(format_scale(scale_denominator(pm, v.transform().m11())) if v.has_image() else '')

    def _set_state(self, text: str, busy: bool = False) -> None:
        self.state_label.setText(text)
        self.progress.setVisible(busy)
        if busy:
            self.progress.setRange(0, 0)

    # =========================================================================== режимы вида
    def set_view_mode(self, mode: str, from_ws: bool = False) -> None:
        """Режимы Concept D: одна, две, наложение, шторка, изменения, мерцание (+ точки). Проект не пересоздаётся."""
        if mode not in self.mode_actions:
            return
        if self.view_mode == 'blink' and mode != 'blink':
            self.blink_timer.stop()
        self.view_mode = mode
        for k, act in self.mode_actions.items():
            act.blockSignals(True)
            act.setChecked(k == mode)
            act.blockSignals(False)
        if mode == 'points' and not from_ws and self.ws != 'reg':
            self.set_workspace('reg', apply_rec=False)
        if mode in ('single', 'side', 'points'):
            self.map_boxes[1].setVisible(mode != 'single')
            for h in self.map_headers:
                h.sync.setVisible(mode != 'single')
            self.tabs.setCurrentIndex(0)
            if mode == 'points':
                self.right_panel.show()
                self.right_panel.set_page('guide' if self.ui_mode == 'simple' else 'reg')
            self.refresh_views(fit=False)
        else:
            res_key = {'overlay': 'blend', 'slider': 'swipe', 'changes': 'overlay', 'blink': 'blink'}[mode]
            self.res_mode.blockSignals(True)
            self.res_mode.setCurrentIndex(self.res_mode.findData(res_key))
            self.res_mode.blockSignals(False)
            self.tabs.setCurrentIndex(1)
            self.update_result_view()
            if self.project.last_result is None:
                self.log('info', tr('Режим требует результата анализа: нажмите «Вычислить» (F5)'))
        self.refresh_status()
        QTimer.singleShot(0, self.fit_all)

    def _res_mode_changed(self, *_a) -> None:
        key = self.res_mode.currentData()
        back = {'blend': 'overlay', 'swipe': 'slider', 'overlay': 'changes', 'blink': 'blink'}.get(key)
        if back and back != self.view_mode:
            self.view_mode = back
            for k, act in self.mode_actions.items():
                act.blockSignals(True)
                act.setChecked(k == back)
                act.blockSignals(False)
        self.update_result_view()
        self.refresh_status()

    def _res_slider_changed(self, value: int) -> None:
        key = self.res_mode.currentData()
        if key in ('blend', 'swipe'):
            self.view_res.set_top_param(value / 100)
        elif key == 'overlay' and self.view_res.has_overlay():
            self.update_result_view()

    def _swipe_dragged(self, t: float) -> None:
        self.res_slider.blockSignals(True)
        self.res_slider.setValue(int(round(t * 100)))
        self.res_slider.blockSignals(False)

    def _blink_interval_changed(self, ms: int) -> None:
        self.blink_timer.setInterval(ms)
        self.settings.setValue('ui/blink_ms', ms)

    def _blink_tick(self) -> None:
        if self.res_mode.currentData() != 'blink' or self.tabs.currentIndex() != 1:
            self.blink_timer.stop()
            return
        self._blink_state = not self._blink_state
        self.view_res.set_top_visible(self._blink_state)
        self.res_header.set_info(*self._blink_info())

    def _blink_info(self) -> tuple[str, str, str]:
        a, b = self._epoch_years()
        if self._blink_state:
            self.res_header.set_epoch('B', 'b')
            return b, tr('Совмещённая карта B (мерцание)'), ''
        self.res_header.set_epoch('A', 'a')
        return a, tr('Карта A (мерцание)'), ''

    # =========================================================================== журнал, объекты
    def log(self, level: str, text: str) -> None:
        """Сообщение в «Журнале» и в файловом журнале (без ключей и содержимого карт)."""
        import logging
        self.bottom.messages.add(level, text)
        logging.getLogger('cartalyze').log({'err': 40, 'warn': 30}.get(level, 20), text)

    def refresh_objects(self) -> None:
        from ..objects import analyze_objects
        res = self.project.last_result
        fallback = getattr(self, 'changes_fallback', None)
        if res is None:
            self.bottom.objects.set_objects([], False, False)
            if fallback is not None:
                fallback.set_objects([], False, False)
            if self.changes_panel is not None:
                try:
                    self.changes_panel.set_result(self.project, None)
                except Exception:  # noqa: BLE001
                    pass
            return
        items = analyze_objects(res.changes, res.georef, self.project.annotations, limit=500)
        has_geo = res.georef is not None and bool(res.georef.crs)
        self.bottom.objects.set_objects(items, True, has_geo)
        if fallback is not None:
            fallback.set_objects(items, True, has_geo)
        if self.changes_panel is not None:
            _, ref = self._rgb_for_role('reference')
            try:
                self.changes_panel.set_result(self.project, res, ref)
            except TypeError:
                self.changes_panel.set_result(self.project, res)
            except Exception as exc:  # noqa: BLE001
                self.log('warn', tr('Панель изменений: {error}', error=exc))
        self._objects = items

    def export_objects_clicked(self) -> None:
        from ..objects import export_objects_csv
        items = getattr(self, '_objects', [])
        if not items:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr('Экспорт областей'), 'objects.csv', 'CSV (*.csv)')
        if not path:
            return
        try:
            export_objects_csv(items, path)
        except OSError as exc:
            QMessageBox.critical(self, tr('Экспорт'), str(exc))
            return
        self.log('ok', tr('Области различий экспортированы: {name}', name=Path(path).name))

    def refresh_project_info(self) -> None:
        p = self.project
        ref = p.layer_by_role('reference')
        crs = self._crs_text(ref) or tr('нет геопривязки')
        self.project_info.setText(tr('Система координат  {crs}\nСлоёв  {layers}   Запусков  {runs}',
                                     crs=crs, layers=len(p.layers), runs=len(p.runs)))
        self.header.project.set_project(p.path.stem if p.path else p.name, self._saved_at, p.dirty)

    def _engine_selected(self, engine: str) -> None:
        self.registration.engine.setCurrentIndex(max(0, self.registration.engine.findData(engine)))
        self.refresh_status()

    def _timeline_changed(self) -> None:
        self._mark()
        self._sync_roles_from_epochs()
        self.refresh_project_info()
        self.layers.refresh()
        self.refresh_epochs()

    def close_project_to_start(self) -> None:
        if self.confirm_discard():
            self.project = Project()
            self._rebuild_project_state()
            self._leave_workspace()

    # =========================================================================== тема
    def apply_theme(self, name: str) -> None:
        name = name if name in ('dark', 'light') else 'dark'
        app = QApplication.instance()
        css = stylesheet(name)
        # Таблица стилей — на окне, а не на приложении: смена таблицы приложения перерисовывает каждый виджет
        # всех окон процесса и занимала 10–20 с (замер 2.1: 1534 виджета); на окне — 1,5–2 с. Диалоги и меню
        # создаются с родителем-окном и наследуют её; подсказки (QToolTip) — верхнего уровня, им задаётся палитра.
        if app.styleSheet():
            app.setStyleSheet('')
        if self.styleSheet() != css:
            self.setStyleSheet(css)
        pal = PALETTES[name]
        tip = QToolTip.palette()
        tip.setColor(QPalette.ColorRole.ToolTipBase, QColor(pal['panel']))
        tip.setColor(QPalette.ColorRole.ToolTipText, QColor(pal['text']))
        QToolTip.setPalette(tip)
        self.settings.setValue('theme', name)
        self.theme_name = name
        for act, key in self._icon_actions:
            act.setIcon(icon(key, pal['dim'], 18))
        self.header.set_theme(name)
        self.logo_label.setPixmap(mark_pixmap(pal['accent'], pal['onaccent'], 24))
        self.theme_button.setToolTip(tr('Светлая тема') if name == 'dark' else tr('Тёмная тема'))
        for w in (self.left_panel, self.right_panel, self.left_rail, self.right_rail):
            w.set_theme(pal)
        for h in (*self.map_headers, self.res_header):
            h.set_theme(pal)
        self.epoch_strip.set_theme(pal)
        LayerPanel.icon_color = pal['muted']
        self.layers.refresh()
        self.bottom.set_theme(name)
        if hasattr(self.registration, 'bars'):
            self.registration.bars.theme = name
            self.registration.bars.update()
        self.research.chart.theme = name
        self.research.chart.update()
        self.epochs_studio.chart.theme = name
        self.epochs_studio.chart.update()
        for v in (self.view_ref, self.view_mov, self.view_res):
            v.setBackgroundBrush(QColor(pal['map_bg']))
            v.accent = pal['accent']
            v.viewport().update()
        self.refresh_epochs()
        if self.stack.currentWidget() is self.workspace:
            self.refresh_markers()

    # =========================================================================== состояние проекта
    def _rebuild_project_state(self) -> None:
        self.layers.project = self.registration.project = self.comparison.project = self.project
        self.annotations.project = self.project
        if self.measure_panel is not None:
            if hasattr(self.measure_panel, 'set_project'):
                self.measure_panel.set_project(self.project)
            else:
                self.measure_panel.project = self.project
        if self.changes_panel is not None:
            self.changes_panel.project = self.project
        self._rgb_cache.clear()
        self._vec_cache.clear()
        self._selected_feature = None
        self._measure_pts, self._measure_done = [], []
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
        if hasattr(self.comparison, 'load_from_project'):
            self.comparison.load_from_project()
        if hasattr(self.research, 'set_project'):
            self.research.set_project(self.project)
        if not self.project.dirty and self.project.path is not None and self.project.path.exists():
            self._saved_at = time.strftime('%H:%M', time.localtime(self.project.path.stat().st_mtime))
        else:
            self._saved_at = None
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
        self.refresh_epochs()
        self._layer_selected()
        for page in (self.objects_studio, self.epochs_studio, self.stats_studio, self.ai_center):
            page.set_project(self.project)
        if not self._restoring:
            self.undo_stack.clear()
        self._snap = snapshot(self.project)
        self._sync_undo()
        self.update_title()
        if hasattr(self, 'guided') and not self._restoring:
            self.guided.last_report = None
            if self.ui_mode == 'simple' and self.stack.currentWidget() is self.workspace:
                self.guided.go(self._initial_step())
            else:
                self.guided.refresh()

    # ---- Undo/Redo, автосохранение, архив, восстановление ---------------------------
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
            self.act_undo.setText(tr('Отменить: {label}', label=self.undo_stack.undo_label())
                                  if self.undo_stack.can_undo() else tr('Отменить'))
            self.act_redo.setText(tr('Повторить: {label}', label=self.undo_stack.redo_label())
                                  if self.undo_stack.can_redo() else tr('Повторить'))
            self.act_undo.setToolTip('' if self.undo_stack.can_undo() else tr('Нечего отменять: изменений проекта ещё не было'))
            self.act_redo.setToolTip('' if self.undo_stack.can_redo() else tr('Нечего повторять: отменённых действий нет'))

    def undo_clicked(self) -> None:
        if not self.undo_stack.can_undo():
            return
        label = self.undo_stack.undo(self.project)
        self._after_restore(tr('Отменено: {label}', label=label))

    def redo_clicked(self) -> None:
        if not self.undo_stack.can_redo():
            return
        label = self.undo_stack.redo(self.project)
        self._after_restore(tr('Повторено: {label}', label=label))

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
                self.state_label.setText(tr('Автосохранение: {name}', name=path.name))
        except (OSError, ValueError) as exc:
            self.log('warn', tr('Автосохранение не выполнено: {error}', error=exc))

    def on_session_end(self, _manager=None) -> None:
        """Завершение сеанса Windows или закрытие программы установщиком (Restart Manager, WM_QUERYENDSESSION).

        Вопросы в модальных окнах здесь задать некому: несохранённая работа уходит в автосохранение (её предложат
        восстановить при следующем запуске), открытые диалоги закрываются отменой, окно закрывается. Раньше
        открытое окно «Восстановление после сбоя» не давало установщику закрыть программу при обновлении."""
        if self.session_ending:
            return
        self.session_ending = True
        self.log('info', tr('Завершение сеанса: несохранённая работа — в автосохранение, программа закрывается'))
        self._autosave()
        for w in QApplication.topLevelWidgets():
            if isinstance(w, QDialog) and w.isVisible():
                w.reject()
        QTimer.singleShot(0, self.close)

    def nativeEvent(self, event_type, message):
        """Windows: WM_QUERYENDSESSION приходит при выходе из системы и от Restart Manager установщика (Inno/MSI
        при обновлении). Сигнал Qt ``commitDataRequest`` в сборке PySide6 на это сообщение не приходит
        (проверено), поэтому сообщение разбирается здесь."""
        if sys.platform == 'win32' and bytes(event_type) == b'windows_generic_MSG' and not self.session_ending:
            try:
                import ctypes.wintypes
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if msg.message == 0x0011 or (msg.message == 0x0016 and msg.wParam):   # QUERYENDSESSION / ENDSESSION
                    QTimer.singleShot(0, self.on_session_end)
            except (ValueError, TypeError, OSError):
                pass
        return super().nativeEvent(event_type, message)

    def export_archive_clicked(self) -> None:
        if self.project.path is None and not self.save_project_as():
            return
        path, _ = QFileDialog.getSaveFileName(self, tr('Переносимый архив'), self.project.path.stem + '.czpkg',
                                              tr('Архив Cartalyze (*.czpkg)'))
        if not path:
            return
        try:
            out = export_archive(self.project, path, overwrite=Path(path).exists())
        except (ProjectError, OSError) as exc:
            QMessageBox.warning(self, tr('Архив'), str(exc))
            return
        self.log('info', tr('Переносимый архив сохранён: {name}', name=out.name))

    def import_archive_clicked(self) -> None:
        if not self.confirm_discard():
            return
        path, _ = QFileDialog.getOpenFileName(self, tr('Открыть архив'), '', tr('Архив Cartalyze (*.czpkg)'))
        if not path:
            return
        dest = QFileDialog.getExistingDirectory(self, tr('Пустой каталог для распаковки'))
        if not dest:
            return
        try:
            proj = import_archive(path, Path(dest) / Path(path).stem)
        except (ProjectError, OSError) as exc:
            QMessageBox.warning(self, tr('Архив'), str(exc))
            return
        self.project = proj
        self._remember(proj.path)
        self._rebuild_project_state()
        self._enter_workspace()

    def recover_clicked(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr('Проект для восстановления'), '',
                                              tr('Проект Cartalyze (*{suffix})', suffix=PROJECT_SUFFIX))
        if not path:
            return
        cand = recovery_candidates(path)
        try:
            proj = load_recovered(path)
        except ProjectError as exc:
            QMessageBox.warning(self, tr('Восстановление'), str(exc))
            return
        self.project = proj
        self._rebuild_project_state()
        self._enter_workspace()
        src = tr('исходный файл') if cand['project_ok'] else (tr('автосохранение') if cand['autosave'] else tr('резервная копия'))
        QMessageBox.information(self, tr('Восстановление'),
                                tr('Проект открыт ({src}). Проверьте данные и сохраните его.', src=src))

    def check_recovery(self, ask=None) -> bool:
        """При запуске: найти несохранённую работу после сбоя (project_ops.find_recoverable) и предложить
        восстановить. ``ask(text) -> 'recover'|'discard'|'later'`` подменяется в тестах. True — проект открыт."""
        find = _opt('..project_ops', 'find_recoverable')
        recover = _opt('..project_ops', 'recover')
        if find is None or recover is None:
            return False
        recent = [Path(p) for p in self.settings.value('recent', []) or []]
        try:
            entries = find(recent)
        except Exception as exc:  # noqa: BLE001 — поиск не должен мешать запуску
            self.log('warn', tr('Проверка автосохранений не выполнена: {error}', error=exc))
            return False
        if not entries:
            return False
        e = entries[0]
        name = Path(e.get('project_path') or e['autosave_path']).name if not e.get('untitled') else tr('новый проект')
        when = time.strftime('%d.%m.%Y %H:%M', time.localtime(float(e.get('autosave_mtime') or 0)))
        text = tr('Найдена несохранённая работа: «{name}» (автосохранение {when}).\n'
                  'Всего записей: {n}. Восстановить?', name=name, when=when, n=len(entries))
        if ask is None:
            box = QMessageBox(self)
            box.setWindowTitle(tr('Восстановление после сбоя'))
            box.setText(text)
            b_rec = box.addButton(tr('Восстановить'), QMessageBox.ButtonRole.AcceptRole)
            b_dis = box.addButton(tr('Удалить автосохранение'), QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(tr('Позже'), QMessageBox.ButtonRole.RejectRole)
            box.exec()
            choice = 'recover' if box.clickedButton() is b_rec else 'discard' if box.clickedButton() is b_dis else 'later'
        else:
            choice = ask(text)
        if choice == 'discard':
            discard = _opt('..project_ops', 'discard_recoverable')
            if discard is not None:
                discard(e)
            return False
        if choice != 'recover':
            return False
        try:
            proj = recover(e)
        except (ProjectError, OSError) as exc:
            QMessageBox.warning(self, tr('Восстановление'), str(exc))
            return False
        self.project = proj
        self._rebuild_project_state()
        self._enter_workspace()
        self.log('info', tr('Проект восстановлен из автосохранения ({when}); проверьте данные и сохраните его.',
                            when=when))
        return True

    def _ai_changed_project(self) -> None:
        self.comparison.refresh_history()
        self.annotations.refresh()
        self.refresh_shapes()
        self.update_title()

    def import_vector_any(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, tr('Импорт векторных данных'), '',
                                              tr('Векторы (*.geojson *.json *.shp *.gpkg *.kml *.csv)'))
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
            QMessageBox.warning(self, tr('Импорт'), str(exc))
            return
        layer = self.project.add_layer(out, p.stem, 'other')
        layer.info['converted_from'] = {'name': p.name, 'format': p.suffix.lower().lstrip('.')}
        if warn:
            self.log('warn', tr('Импорт векторов: {warnings}', warnings='; '.join(map(str, warn))[:300]))
        if fs.crs is None:
            self.log('warn', tr('{name}: CRS не задана — измерения только в условных единицах', name=p.name))
        self.log('info', tr('Импортирован {name} → GeoJSON-копия (исходный файл не изменён)', name=p.name))
        self.layers.refresh()
        self._layers_changed()

    def network_map_clicked(self) -> None:
        dlg = TileSourceDialog(self)
        if not dlg.exec():
            return
        from ..tiles import TileClient, TileError, TileSource
        try:
            v = dlg.values()
            src = TileSource(name=tr('Сетевая карта'), kind=v['kind'], url_template=v['url'],
                             attribution=v['attribution'], license=v['license'], allowed_cache=v['cache'],
                             layer=v['layer'])
            client = TileClient(src, cache_dir=self._autosave_dir().parent / 'tile_cache' if v['cache'] else None)
        except (TileError, ValueError, TypeError) as exc:
            QMessageBox.warning(self, tr('Сетевая карта'), tr('Источник отклонён: {error}', error=exc))
            return

        def job(token, progress):
            progress(0.1, tr('Загрузка тайлов'))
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
            layer = self.project.add_layer(out, tr('Сетевая карта · {attribution}', attribution=v['attribution'][:40]), 'other')
            layer.info['attribution'] = v['attribution']
            layer.info['license'] = v['license']
            layer.info['network'] = mosaic['metadata']
            if mosaic['errors']:
                self.log('warn', tr('Сетевая карта: ошибок тайлов {n}', n=len(mosaic['errors'])))
            self.log('info', tr('Сетевая карта загружена: тайлов {n}; атрибуция: {attribution}',
                                n=mosaic['tiles'], attribution=v['attribution']))
            self.layers.refresh()
            self._layers_changed()

        self.net_thread = TaskThread(job, self)
        self.net_thread.succeeded.connect(done)
        self.net_thread.failed.connect(lambda m: QMessageBox.warning(
            self, tr('Сетевая карта'), tr('Загрузка не выполнена: {error}. Остальные функции работают без сети.',
                                          error=m)))
        self.net_thread.start()

    def update_title(self) -> None:
        name = self.project.path.name if self.project.path else self.project.name
        self.setWindowTitle(f'{"*" if self.project.dirty else ""}{name} — Cartalyze {__version__}')
        self.header.project.set_project(self.project.path.stem if self.project.path else self.project.name,
                                        self._saved_at, self.project.dirty)

    def _mark(self) -> None:
        self.project.dirty = True
        self.update_title()

    def _layers_changed(self) -> None:
        self._record(tr('Слои'))
        self._rgb_cache.clear()
        self._vec_cache.clear()
        self._enter_workspace()
        self.refresh_views()
        self.refresh_epochs()
        self._layer_selected()
        self.update_title()

    def _layer_props_changed(self) -> None:
        self._record(tr('Свойства слоя'))
        self.layers.refresh()
        self.refresh_views(fit=False)
        self.update_title()

    def _layer_selected(self) -> None:
        lid = None
        try:
            lid = self.layers.selected_id()
        except Exception:  # noqa: BLE001
            lid = None
        self.layer_info.set_layer(self.project, lid)
        if self.stack.currentWidget() is self.workspace and self.view_ref.has_image():
            self._apply_vectors()

    def _points_changed(self) -> None:
        self._record(tr('Контрольные точки'))
        self.refresh_markers()
        self.update_title()

    # =========================================================================== эпохи A/B
    def _epoch_years(self) -> tuple[str, str]:
        out = []
        for role in ('reference', 'moving'):
            layer = self.project.layer_by_role(role)
            out.append((layer.date or '')[:4] if layer is not None else '')
        return out[0], out[1]

    def refresh_epochs(self) -> None:
        from ..project import parse_date
        p = self.project
        entries, names = [], {}
        for layer in p.layers:
            if layer.kind != 'raster':
                continue
            names[layer.id] = layer.name
            d = parse_date(layer.date) if layer.date else None
            if d is None:
                continue
            ep = 'a' if p.epochs.get('a') == layer.id else 'b' if p.epochs.get('b') == layer.id else ''
            entries.append({'year': d.year + (d.timetuple().tm_yday - 1) / 366, 'label': f'{layer.date[:4]} {layer.name}',
                            'layer_id': layer.id, 'ep': ep})
        a, b = p.epochs.get('a'), p.epochs.get('b')
        ya = (p.layer(a).date or '?')[:4] if a else '—'
        yb = (p.layer(b).date or '?')[:4] if b else '—'
        ref, mov = p.layer_by_role('reference'), p.layer_by_role('moving')
        self.epoch_strip.set_data(entries, f'A {ya} · B {yb}', ref is not None and mov is not None, names)
        self._update_map_headers()

    def _update_map_headers(self) -> None:
        p = self.project
        for head, role, letter in ((self.map_headers[0], 'reference', 'a'), (self.map_headers[1], 'moving', 'b')):
            layer = p.layer_by_role(role)
            head.set_epoch(letter.upper(), letter)
            if layer is None:
                head.set_info('', tr('эталон не назначен') if role == 'reference' else tr('совмещаемая не назначена'), '')
            else:
                head.set_info((layer.date or '')[:4], layer.name, self._crs_text(layer))
        self._update_res_header()

    def _update_res_header(self) -> None:
        a, b = self._epoch_years()
        key = self.res_mode.currentData()
        title = dict(RESULT_MODES).get(key, '')
        title = tr(title) if title else ''
        self.res_header.set_epoch('A', 'a')
        self.res_header.set_info(a, f'→ B {b}' if b else '', '')
        self.res_header.setToolTip(title)
        slider_on = key in ('overlay', 'blend', 'swipe')
        self.res_slider.setEnabled(slider_on and self.project.last_result is not None)
        self.res_slider_label.setText({'overlay': tr('Прозрачность маски'), 'blend': tr('Прозрачность B'),
                                       'swipe': tr('Шторка')}.get(key, tr('Ползунок')))
        self.res_slider.setToolTip('' if slider_on else tr('В этом режиме ползунок ничего не меняет'))
        for w in (self.res_slider_label, self.res_slider):
            w.setVisible(slider_on)
        self.blink_interval.setVisible(key == 'blink')

    def _sync_roles_from_epochs(self) -> None:
        """Пара эпох A/B задаёт анализ: A — эталон, B — совмещаемая (если выбраны обе растровые эпохи)."""
        p = self.project
        a, b = p.epochs.get('a'), p.epochs.get('b')
        if not a or not b or a == b:
            return
        try:
            la, lb = p.layer(a), p.layer(b)
        except ProjectError:
            return
        if la.kind != 'raster' or lb.kind != 'raster':
            return
        changed = False
        if la.role != 'reference':
            p.set_role(a, 'reference')
            changed = True
        if lb.role != 'moving':
            p.set_role(b, 'moving')
            changed = True
        if changed:
            self.log('info', tr('Роли назначены по эпохам: A «{a}» — эталон, B «{b}» — совмещаемая. '
                                'Проверьте контрольные точки.', a=la.name, b=lb.name))
            self._rgb_cache.clear()
            self._vec_cache.clear()
            self.refresh_views()

    def _epoch_chosen(self, which: str, layer_id: str) -> None:
        p = self.project
        a, b = p.epochs.get('a'), p.epochs.get('b')
        if which == 'a':
            a = layer_id
            if b == layer_id:
                b = None
        else:
            b = layer_id
            if a == layer_id:
                a = None
        p.set_epochs(a, b)
        self._record(tr('Эпохи A/B'))
        self._timeline_changed()
        self.bottom.timeline.refresh()

    def swap_epochs(self) -> None:
        """A⇄B: эпохи, роли эталона/совмещаемой и пары контрольных точек меняются местами."""
        p = self.project
        ref, mov = p.layer_by_role('reference'), p.layer_by_role('moving')
        if ref is None or mov is None:
            QMessageBox.information(self, tr('Эпохи'), tr('Для обмена нужны обе карты: эталон и совмещаемая.'))
            return
        reg = p.registration
        src, tgt = [list(x) for x in reg['source']], [list(x) for x in reg['target']]
        vs, vt = [list(x) for x in reg['validation_source']], [list(x) for x in reg['validation_target']]
        p.set_role(mov.id, 'reference')
        p.set_role(ref.id, 'moving')
        p.set_points(tgt, src, vt, vs)
        a, b = p.epochs.get('a'), p.epochs.get('b')
        if a or b:
            p.set_epochs(b, a)
        else:
            p.set_epochs(mov.id, ref.id)
        p.invalidate_result()
        self._record('A⇄B')
        self._rgb_cache.clear()
        self._vec_cache.clear()
        self.registration.load_from_project()
        self.layers.refresh()
        self.bottom.timeline.refresh()
        self.refresh_views()
        self.refresh_epochs()
        self.refresh_objects()
        self.log('info', tr('Эпохи поменяны местами: A — «{a}», B — «{b}». Результат нужно пересчитать.',
                            a=mov.name, b=ref.name))
        self._mark()

    # =========================================================================== карты
    def _rgb_for_role(self, role: str):
        layer = self.project.layer_by_role(role)
        if layer is None or layer.kind != 'raster':
            return None, None
        return layer, self._rgb_of(layer)

    def _rgb_of(self, layer):
        if layer.id in self._rgb_cache:
            return self._rgb_cache[layer.id]
        try:
            data = self.project.get_data(layer.id)
        except ProjectError as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return None
        rgb = to_rgb_u8(data)
        self._rgb_cache[layer.id] = rgb
        return rgb

    def _layer_to_ref_transform(self, layer, ref) -> QTransform | None:
        """Аффинное преобразование пикселей слоя в пиксели эталона по геопривязкам (с перепроецированием CRS)."""
        try:
            g_l, g_r = self.project.georef_of(layer.id), self.project.georef_of(ref.id)
        except (ProjectError, GeoError):
            return None
        if g_l is None or g_r is None or not g_l.crs or not g_r.crs:
            return None
        info = layer.info or {}
        w, h = float(info.get('width', 1000)), float(info.get('height', 1000))
        src = np.array([[0.0, 0.0], [w, 0.0], [0.0, h]])
        try:
            world = g_l.pixel_to_xy(src)
            if parse_crs(g_l.crs) != parse_crs(g_r.crs):
                from ..geo import transform_coords
                world = transform_coords(world, g_l.crs, g_r.crs)
            dst = np.asarray(g_r.xy_to_pixel(world), float)
        except (GeoError, ValueError):
            return None
        (x0, y0), (x1, y1), (x2, y2) = dst
        return QTransform((x1 - x0) / w, (y1 - y0) / w, (x2 - x0) / h, (y2 - y0) / h, x0, y0)

    def _composite_extras(self, ref) -> list:
        """«Одна карта»: все видимые растровые слои с привязкой в порядке списка (верх списка — сверху)."""
        out = []
        layers = self.project.layers
        try:
            base_idx = layers.index(ref)
        except ValueError:
            return out
        for i, layer in enumerate(layers):
            if layer is ref or layer.kind != 'raster' or not layer.visible or not layer.exists():
                continue
            xf = self._layer_to_ref_transform(layer, ref)
            if xf is None:
                continue
            rgb = self._rgb_of(layer)
            if rgb is not None:
                out.append((rgb, xf, layer.opacity, (base_idx - i) * 0.001))
        return out

    def _vector_items(self, base_layer) -> list[dict]:
        """Видимые векторные слои в пикселях карты base_layer (нужна геопривязка); выбранный слой подсвечен."""
        if base_layer is None:
            return []
        try:
            geo = self.project.georef_of(base_layer.id)
        except (ProjectError, GeoError):
            return []
        if geo is None or not geo.crs:
            return []
        pal = PALETTES[self.theme_name]
        try:
            selected = self.layers.selected_id()
        except Exception:  # noqa: BLE001
            selected = None
        items = []
        vectors = [x for x in self.project.layers if x.kind == 'vector']
        for n, layer in enumerate(vectors):
            if not layer.visible or not layer.exists():
                continue
            key = (layer.id, base_layer.id)
            if key not in self._vec_cache:
                try:
                    fs = self.project.get_data(layer.id)
                    crs = fs.crs or (layer.info or {}).get('crs_assigned')
                    if not crs:
                        self._vec_cache[key] = None
                        continue
                    same = parse_crs(crs) == parse_crs(geo.crs)

                    def to_px(arr, crs=crs, same=same):
                        if not same:
                            from ..geo import transform_coords
                            arr = transform_coords(arr, crs, geo.crs)
                        return geo.xy_to_pixel(arr)
                    path, pts = QPainterPath(), []
                    feats = []
                    for f in fs.features:
                        p, q = geometry_to_path(f.geometry, to_px)
                        path.addPath(p)
                        pts += q
                        feats.append((f, p, q))
                    self._vec_cache[key] = (path, pts, feats, crs)
                except (ProjectError, GeoError, ValueError) as exc:
                    self._vec_cache[key] = None
                    self.log('warn', tr('Векторный слой «{name}» не показан: {error}', name=layer.name, error=exc))
            cached = self._vec_cache.get(key)
            if not cached:
                continue
            color = pal[VECTOR_COLORS[n % len(VECTOR_COLORS)]]
            items.append({'path': cached[0], 'points': cached[1], 'color': color, 'opacity': layer.opacity,
                          'selected': layer.id == selected, 'name': layer.name})
        return items

    def _apply_vectors(self) -> None:
        self.view_ref.set_vectors(self._vector_items(self.project.layer_by_role('reference')))
        self.view_mov.set_vectors(self._vector_items(self.project.layer_by_role('moving')))
        if self.view_res.has_image():
            self.view_res.set_vectors(self._vector_items(self.project.layer_by_role('reference')))

    def refresh_views(self, fit: bool = True) -> None:
        for role, view in (('reference', self.view_ref), ('moving', self.view_mov)):
            layer, rgb = self._rgb_for_role(role)
            refit = fit or not view.has_image()
            view.set_image(rgb, fit=refit)
            if layer is not None:
                view.set_opacity(layer.opacity if layer.visible else 0.0)
        ref = self.project.layer_by_role('reference')
        if ref is not None and self.view_ref.has_image() and self.view_mode == 'single':
            self.view_ref.set_extra_rasters(self._composite_extras(ref))
        self._apply_vectors()
        self.refresh_markers()
        self.update_result_view()
        self._update_map_headers()

    def refresh_markers(self) -> None:
        reg = self.project.registration
        n_main = len(reg['source'])
        labels = [f'{i + 1:02d}' for i in range(n_main)] + [tr('К{n}', n=i + 1) for i in range(len(reg['validation_source']))]
        res = self.project.last_result
        inl = getattr(res, 'gcp_inliers', None) if res is not None else None
        bad = [not bool(x) for x in inl] if inl is not None and len(inl) == n_main else None
        pal = PALETTES[self.theme_name]
        self.view_mov.set_markers(reg['source'] + reg['validation_source'], labels, pal['gcp'], bad=bad)
        self.view_ref.set_markers(reg['target'] + reg['validation_target'], labels, pal['gcp'], bad=bad)
        self.view_ref.set_residuals(self._residual_vectors())
        self.refresh_shapes()
        self._redraw_measure()

    RESIDUAL_SCALE = 10.0

    def _residual_vectors(self) -> list:
        """Векторы невязок основных пар (образ точки B минус точка A), увеличенные ×10 для наглядности."""
        res = self.project.last_result
        reg = self.project.registration
        if res is None or res.matrix is None or not reg['source'] or res.params.registration not in ('manual', 'saved'):
            return []
        try:
            from ..analysis import map_points
            pred = np.asarray(map_points(np.asarray(reg['source'], float), res.matrix), float)
        except Exception:  # noqa: BLE001
            m = np.asarray(res.matrix, float)
            src = np.asarray(reg['source'], float)
            if m.shape == (2, 3):
                pred = src @ m[:, :2].T + m[:, 2]
            else:
                return []
        tgt = np.asarray(reg['target'], float)
        if pred.shape != tgt.shape:
            return []
        inl = getattr(res, 'gcp_inliers', None)
        out = []
        k = self.RESIDUAL_SCALE
        for i, ((px, py), (tx, ty)) in enumerate(zip(pred, tgt, strict=True)):
            bad = inl is not None and i < len(inl) and not inl[i]
            out.append((tx + 0.5, ty + 0.5, tx + 0.5 + (px - tx) * k, ty + 0.5 + (py - ty) * k, bad))
        return out

    def _pick_toggled(self, on: bool, target: str) -> None:
        """Режим кликов: регистрация (обе карты), измерение, область интереса или заметка (эталон)."""
        panels = {'registration': self.registration.pick, 'roi': self.annotations.roi_btn,
                  'note': self.annotations.note_btn}
        self._measure_first = None
        if on and target != 'measure' and self.pick_target == 'measure':
            self._measure_finish(quiet=True)
            self.pick_target = ''
        if on:
            for name, btn in panels.items():
                if name != target and btn.isChecked():
                    btn.blockSignals(True)
                    btn.setChecked(False)
                    btn.blockSignals(False)
            self.pick_target = target
        elif self.pick_target == target:
            if target == 'measure':
                self._measure_finish(quiet=True)
            self.pick_target = ''
        self._roi_first = None
        if target == 'measure' and not on and self.measure_panel is not None:
            self._show_measure_panel(False)
        if hasattr(self, 'tool_actions'):
            self._sync_tool_actions()
            self.update_hint()
        self._apply_pick()
        if not on and target == 'registration':
            self.registration.cancel_pending()

    def _mov_clicked(self, x: float, y: float) -> None:
        if self.pick_target == 'registration':
            self.registration.on_moving_click(x, y)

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
                self.statusBar().showMessage(tr('Область интереса: отметьте противоположный угол'), 6000)
                return
            (x0, y0), self._roi_first = self._roi_first, None
            rect = (min(x, x0) + 0.5, min(y, y0) + 0.5, abs(x - x0), abs(y - y0))
            try:
                self.project.add_annotation('roi', rect, self.annotations.text.text())
            except ProjectError as exc:
                self.statusBar().showMessage(str(exc), 6000)
                return
            if hasattr(self.comparison, 'set_roi') and rect[2] > 0 and rect[3] > 0:
                self.comparison.set_roi([rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3]])
            self._annotations_changed()
        elif self.nav_tool == 'select':
            self._select_at(x, y)

    # ---- выбор объекта ------------------------------------------------------
    def _select_at(self, x: float, y: float) -> None:
        """Выбор: объект видимого векторного слоя под курсором, иначе область изменений результата."""
        ref = self.project.layer_by_role('reference')
        k = self.view_ref.transform().m11() or 1.0
        tol = 5.0 / k                                     # 5 экранных пикселей в пикселях карты
        if ref is not None:
            from PySide6.QtCore import QRectF
            probe = QPainterPath()
            probe.addEllipse(QPointF(x + 0.5, y + 0.5), tol, tol)
            for layer in reversed([v for v in self.project.layers if v.kind == 'vector' and v.visible]):
                cached = self._vec_cache.get((layer.id, ref.id))
                if not cached:
                    continue
                for f, path, pts in cached[2]:
                    hit = path.intersects(probe) or any(abs(px - x - 0.5) <= tol and abs(py - y - 0.5) <= tol
                                                        for px, py in pts)
                    if hit:
                        sel = QPainterPath(path)
                        for px, py in pts:
                            sel.addEllipse(QRectF(px - tol, py - tol, 2 * tol, 2 * tol))
                        self._show_selection(sel)
                        props = ', '.join(f'{k_}={v}' for k_, v in list((f.properties or {}).items())[:4])
                        self.statusBar().showMessage(tr('«{name}»: объект {id} {props}', name=layer.name,
                                                        id=f.id if f.id is not None else '',
                                                        props=props).strip(), 12000)
                        return
        res = self.project.last_result
        if res is not None:
            for i, reg in enumerate(res.regions):
                bx, by, bw, bh = reg['bbox_px']
                if bx <= x <= bx + bw and by <= y <= by + bh and res.changes[int(y), int(x)] if (
                        0 <= int(y) < res.changes.shape[0] and 0 <= int(x) < res.changes.shape[1]) else False:
                    self._highlight_region(reg)
                    if self.changes_panel is not None and hasattr(self.changes_panel, 'select'):
                        try:
                            self.changes_panel.select(i)
                        except Exception:  # noqa: BLE001
                            pass
                    area = reg.get('area_m2')
                    self.statusBar().showMessage(
                        tr('Область различий № {id}: {n} пикс.', id=reg['id'], n=reg['pixels'])
                        + (', ' + tr('{v} м²', v=_grouped(f'{area:,.0f}')) if area is not None else ''), 12000)
                    return
        self._show_selection(None)

    def _show_selection(self, path: QPainterPath | None) -> None:
        for v in (self.view_ref, self.view_res):
            v.set_selection(path)

    def _highlight_region(self, reg: dict) -> None:
        bx, by, bw, bh = reg['bbox_px']
        path = QPainterPath()
        path.addRect(bx - 1, by - 1, bw + 2, bh + 2)
        self._show_selection(path)

    def _change_selected(self, index: int) -> None:
        res = self.project.last_result
        if res is None:
            return
        reg = None
        if self.changes_panel is not None and hasattr(self.changes_panel, 'region'):
            try:
                reg = self.changes_panel.region(index)
            except Exception:  # noqa: BLE001
                reg = None
        if reg is None and 0 <= index < len(res.regions):
            reg = res.regions[index]
        if reg is None:
            return
        if 'bbox_px' not in reg and 'bbox' in reg:
            reg = {**reg, 'bbox_px': reg['bbox']}
        self._highlight_region(reg)

    def _zoom_to_bbox(self, bbox) -> None:
        from PySide6.QtCore import QRectF
        x, y, w, h = (float(v) for v in bbox)
        pad = max(w, h) * 0.6 + 10
        view = self.view_res if self.tabs.currentIndex() == 1 else self.view_ref
        if view.has_image():
            view._user_zoomed = True
            view.fitInView(QRectF(x - pad, y - pad, w + 2 * pad, h + 2 * pad), Qt.AspectRatioMode.KeepAspectRatio)
            view.view_changed.emit()

    # ---- измерения ------------------------------------------------------------
    def _measure_tool_requested(self, kind) -> None:
        if kind is None:
            if self.pick_target == 'measure':
                self._pick_toggled(False, 'measure')
            return
        self._measure_kind = 'area' if kind == 'area' else 'distance'
        if kind == 'azimuth':
            self.log('info', tr('Азимут: отметьте две точки; значение рассчитывается панелью «Измерение».'))
        self._measure_azimuth = kind == 'azimuth'
        self._pick_toggled(True, 'measure')

    def _show_measure_panel(self, on: bool) -> None:
        if on:
            self._panel_before_measure = self.right_panel.current_key()
            self.right_panel.show()
            self.right_panel.set_page('measure')
            if hasattr(self.measure_panel, 'tool_buttons'):
                for k, b in self.measure_panel.tool_buttons.items():
                    b.blockSignals(True)
                    b.setChecked(k == self._measure_kind)
                    b.blockSignals(False)
        elif self.right_panel.current_key() == 'measure':
            back = getattr(self, '_panel_before_measure', None) or WS_PANEL.get(self.ws, 'data')
            self.right_panel.set_page(back)

    def _ref_georef(self):
        layer = self.project.layer_by_role('reference')
        try:
            return self.project.georef_of(layer.id) if layer is not None else None
        except (ProjectError, GeoError):
            return None

    def _measure_value(self, pts: list, kind: str) -> tuple[str, float, str, str]:
        """(текст, значение, единица, метод) для ломаной/полигона в пикселях эталона."""
        arr = np.asarray(pts, float)
        if kind == 'area':
            x, y = arr[:, 0], arr[:, 1]
            px2 = 0.5 * abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))
            text = tr('Площадь: {v} пикс.²', v=_grouped(f'{px2:,.1f}'))
            value, unit, method = px2, 'px2', tr('пиксели')
            try:
                geo = self._ref_georef()
                if geo is not None and geo.crs:
                    from shapely.geometry import Polygon

                    from ..geo import area_m2
                    m2 = area_m2(Polygon(geo.pixel_to_xy(arr)), geo.crs)
                    text = tr('Площадь: {m2} м² ({px2} пикс.²)', m2=_grouped(f'{m2:,.1f}'), px2=_grouped(f'{px2:,.1f}'))
                    value, unit, method = m2, 'm2', tr('геодезически')
                else:
                    text += tr(' — без геопривязки м² не вычисляются')
            except (GeoError, ValueError) as exc:
                text += tr(' — м² недоступны: {error}', error=exc)
            return text, value, unit, method
        px = float(np.sum(np.hypot(np.diff(arr[:, 0]), np.diff(arr[:, 1]))))
        text = tr('Расстояние: {v} пикс.', v=f'{px:.1f}')
        value, unit, method = px, 'px', tr('пиксели')
        try:
            geo = self._ref_georef()
            if geo is not None and geo.crs:
                w = geo.pixel_to_xy(arr)
                m = sum(distance_m(w[i], w[i + 1], geo.crs) for i in range(len(w) - 1))
                text = tr('Расстояние: {m} м ({px} пикс.)', m=_grouped(f'{m:,.1f}'), px=f'{px:.1f}')
                value, unit, method = m, 'm', tr('геодезически')
            else:
                text += tr(' — без геопривязки метры не вычисляются')
        except (GeoError, ValueError) as exc:
            text += tr(' — метры недоступны: {error}', error=exc)
        return text, value, unit, method

    def _measure(self, x: float, y: float) -> None:
        """Вершина измерения: ломаная (расстояние) или многоугольник (площадь); двойной щелчок — завершить."""
        self._measure_pts.append((x, y))
        n = len(self._measure_pts)
        if getattr(self, '_measure_azimuth', False) and n >= 2:
            self._measure_finish(quiet=False)
            return
        need = 3 if self._measure_kind == 'area' else 2
        if n < need:
            self.statusBar().showMessage(
                tr('Измерение: отметьте следующую точку') if self._measure_kind == 'distance'
                else tr('Площадь: отметьте ещё {n} вершины', n=need - n), 6000)
        else:
            text, *_ = self._measure_value(self._measure_pts, self._measure_kind)
            self.statusBar().showMessage(text + tr('  ·  двойной щелчок — завершить'), 15000)
            self._last_measure_text = text
        self._redraw_measure()

    def _measure_finish(self, quiet: bool = False) -> None:
        if self.pick_target != 'measure' and not quiet:
            return
        pts, kind = self._measure_pts, self._measure_kind
        need = 3 if kind == 'area' else 2
        self._measure_pts = []
        if len(pts) >= need and getattr(self, '_measure_azimuth', False) and self.measure_panel is not None:
            try:
                rec = self.measure_panel.measure_points('azimuth', [list(p) for p in pts[:2]], self._ref_georef())
                text = tr('Азимут: {value}', value=self.measure_panel.value_text(rec))
            except Exception as exc:  # noqa: BLE001
                text = tr('Азимут не вычислен: {error}', error=exc)
            self._measure_done = (self._measure_done + [(list(pts[:2]), False)])[-10:]
            self._last_measure = ('azimuth', list(pts[:2]), text)
            self.statusBar().showMessage(text, 20000)
            self.log('info', text)
            self._redraw_measure()
            return
        if len(pts) >= need:
            text, value, unit, method = self._measure_value(pts, kind)
            self._measure_done = (self._measure_done + [(list(pts), kind == 'area')])[-10:]
            self._last_measure = (kind, list(pts), text)
            if self.measure_panel is not None and hasattr(self.measure_panel, 'add_measurement'):
                try:
                    if hasattr(self.measure_panel, 'measure_points'):
                        self.measure_panel.measure_points(kind, [list(p) for p in pts], self._ref_georef())
                    else:
                        self.measure_panel.add_measurement(kind, [list(p) for p in pts], value, unit, method)
                except Exception as exc:  # noqa: BLE001
                    self.log('warn', tr('Панель «Измерение»: {error}', error=exc))
            if not quiet:
                self.statusBar().showMessage(text, 20000)
            self.log('info', text)
        self._redraw_measure()

    def _redraw_measure(self) -> None:
        closed = self._measure_kind == 'area'
        for v in (self.view_ref, self.view_res):
            if v.has_image():
                v.set_measure(self._measure_pts, closed, done=self._measure_done)

    def clear_measurements(self) -> None:
        self._measure_pts, self._measure_done = [], []
        self._redraw_measure()

    def save_measurement_annotation(self) -> None:
        """Последнее завершённое измерение — заметка проекта в первой вершине (текст — результат)."""
        last = getattr(self, '_last_measure', None)
        if last is None:
            QMessageBox.information(self, tr('Измерение'), tr('Нет завершённого измерения (двойной щелчок завершает).'))
            return
        _kind, pts, text = last
        self.project.add_annotation('note', (pts[0][0] + 0.5, pts[0][1] + 0.5, 0, 0), text)
        self._annotations_changed()
        self.log('ok', tr('Измерение сохранено как заметка: {result}', result=text))

    def _annotations_changed(self) -> None:
        self._record(tr('Аннотации'))
        self.refresh_objects()
        self.annotations.refresh()
        self.refresh_shapes()
        self.update_title()

    def refresh_shapes(self) -> None:
        rois = [tuple(a['rect']) for a in self.project.annotations if a['kind'] == 'roi']
        notes = [a for a in self.project.annotations if a['kind'] == 'note']
        self.view_ref.set_shapes(rois)
        self.view_ref.set_markers([(a['rect'][0] - 0.5, a['rect'][1] - 0.5) for a in notes],
                                  [a['text'] or tr('заметка') for a in notes], '#ff9f1c', notes=True)
        self.view_res.set_shapes(rois)

    def export_rois_clicked(self, fmt: str) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr('Экспорт областей интереса'), f'cartalyze_roi.{fmt}')
        if not path:
            return
        try:
            info = export_rois(self.project, self.project.last_result, fmt, path)
        except (ExportError, GeoError, ProjectError) as exc:
            QMessageBox.warning(self, tr('Экспорт областей'), str(exc))
            return
        self.statusBar().showMessage(tr('Областей экспортировано: {n} ({path})', n=info['rois'], path=info['path']), 8000)

    def open_run(self, run_id: str) -> None:
        try:
            result = self.project.load_result(run_id)
        except ProjectError as exc:
            QMessageBox.warning(self, tr('История'), str(exc))
            return
        self.project.last_result = result
        self.comparison.show_result(result)
        self.refresh_objects()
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
        self.project.set_params(p)
        for panel in (self.registration, self.comparison):
            if panel is self.comparison and hasattr(panel, 'load_from_project'):
                panel.load_from_project()
        reg = self.registration
        if hasattr(reg, 'transform_model'):
            reg.transform_model.setCurrentIndex(max(0, reg.transform_model.findData(getattr(p, 'transform_model',
                                                                                             'affine'))))
            reg.robust.setChecked(bool(getattr(p, 'manual_robust', False)))
            reg.robust_threshold.setValue(float(getattr(p, 'robust_threshold', 3.0)))
        self.run_analysis_clicked()

    def _sync_toggled(self, on: bool) -> None:
        for h in self.map_headers:
            h.sync.blockSignals(True)
            h.sync.setChecked(on)
            h.sync.blockSignals(False)
        self.refresh_status()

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

    def update_3d(self) -> None:
        _, ref = self._rgb_for_role('reference')
        dem_layer = self.project.layer_by_role('dem')
        dem = None
        if dem_layer is not None and dem_layer.exists():
            try:
                data = self.project.get_data(dem_layer.id)
                dem = data.array if data.array.ndim == 2 else data.array[:, :, 0]
                if data.nodata is not None:                 # NoData DEM — в NaN, иначе рельеф сплющивается
                    dem = np.where(data.valid_mask(), dem.astype(np.float64), np.nan)
            except ProjectError as exc:
                self.statusBar().showMessage(str(exc), 8000)
        res = self.project.last_result
        mask = None if res is None else res.changes
        try:
            self.preview3d.set_data(ref, mask, dem, dem_source=Path(dem_layer.path).name if dem is not None else None,
                                    dem_units=None)
        except TypeError:
            self.preview3d.set_data(ref, mask, dem)
        ref_layer = self.project.layer_by_role('reference')
        self.scene_panel.set_state(ref_layer.name if ref_layer is not None else tr('нет эталона'),
                                   dem_layer.name if dem is not None else tr('нет DEM — плоская карта'),
                                   tr('показана') if res is not None else tr('нет результата'))

    def fit_all(self) -> None:
        for v in (self.view_ref, self.view_mov, self.view_res):
            v._user_zoomed = False
            v.fit()

    def _show_coords(self, view: MapView, x: float, y: float) -> None:
        text = tr('X {x}  Y {y} пикс', x=f'{x:.1f}', y=f'{y:.1f}')
        layer = self.project.layer_by_role('reference') if view is not self.view_mov else \
            self.project.layer_by_role('moving')
        if layer is not None and layer.kind == 'raster' and layer.exists():
            try:
                geo = self.project.georef_of(layer.id)
                if geo is not None and geo.crs:
                    gx, gy = geo.pixel_to_xy([[x, y]])[0]
                    text = _grouped(f'X {gx:,.1f}  Y {gy:,.1f}') if abs(gx) > 400 else \
                        f'X {gx:.6f}  Y {gy:.6f}'
            except (ProjectError, GeoError):
                pass
        self.coord_label.setText(text)

    def _difference_image(self, res, ref) -> np.ndarray:
        diff = getattr(res, 'difference', None)
        if diff is None:                                     # до A1: |A − B| по совмещённой карте
            a = ref.astype(np.int16).mean(axis=2) if ref.ndim == 3 else ref.astype(np.int16)
            reg = res.registered
            b = reg.astype(np.int16).mean(axis=2) if reg.ndim == 3 else reg.astype(np.int16)
            diff = np.abs(a - b).astype(np.uint8)
            diff[~res.overlap.astype(bool)] = 0
        return np.ascontiguousarray(diff.astype(np.uint8))

    def _heatmap(self, res) -> np.ndarray:
        cached = getattr(res, '_cz_heat', None)
        if cached is not None:
            return cached
        fn = _opt('..analysis', 'change_heatmap')
        if fn is not None:
            heat = fn(res.changes)
        else:
            import cv2
            heat = cv2.GaussianBlur(res.changes.astype(np.float32), (0, 0), 15.0)
            heat = heat / max(1e-6, float(heat.max()))
        try:
            res._cz_heat = heat
        except AttributeError:
            pass
        return heat

    def update_result_view(self, *_a) -> None:
        res = self.project.last_result
        _, ref = self._rgb_for_role('reference')
        mode = self.res_mode.currentData()
        self._update_res_header()
        if mode != 'blink':
            self.blink_timer.stop()
        if res is None or ref is None:
            self.view_res.set_image(None)
            self.view_res.set_legend(None)
            return
        pal = PALETTES[self.theme_name]
        t = self.res_slider.value() / 100
        fit = not self.view_res.has_image()
        legend, title, grad = None, '', False
        if mode in ('difference', 'mask'):
            img = self._difference_image(res, ref) if mode == 'difference' else (res.changes * 255).astype(np.uint8)
            self.view_res.set_image(img, fit=fit)
            if mode == 'difference':
                legend, title, grad = [('#000000', '0'), ('#ffffff', '255')], tr('Модуль различия |A−B|'), True
            else:
                legend, title = [('#ffffff', tr('различие')), ('#000000', tr('нет различия / вне перекрытия'))], tr('Маска')
        elif mode == 'registered':
            self.view_res.set_image(res.registered, fit=fit)
        else:
            self.view_res.set_image(ref, fit=fit)
            if mode == 'overlay':
                self.view_res.set_overlay(res.changes, max(0.15, t))
                self.view_res.set_contours(contours_path(res.changes), pal['c_built'])
                legend, title = [('#e62828', tr('различие пикселей')), (pal['c_built'], tr('контур области'))], tr('Изменения A → B')
            elif mode == 'heatmap':
                self.view_res.set_overlay_rgba(heat_rgba(self._heatmap(res)))
                legend = [('#ffe65a', tr('низкая')), ('#ff8c28', ''), ('#dc1e28', tr('высокая'))]
                title, grad = tr('Доля изменённых пикселей (сглажено, не вероятность)'), True
            elif mode in ('blend', 'swipe'):
                self.view_res.set_top(res.registered, mode, t)
                legend = [(pal['ep_a'], tr('A — эталон')), (pal['ep_b'], tr('B — совмещённая'))]
            elif mode == 'blink':
                self.view_res.set_top(res.registered, 'blink', 1.0)
                self._blink_state = True
                self.blink_timer.start()
                legend = [(pal['ep_a'], tr('A — эталон')), (pal['ep_b'], tr('B — совмещённая'))]
        self.view_res.set_legend(legend, title, grad)
        self.view_res.set_shapes([tuple(a['rect']) for a in self.project.annotations if a['kind'] == 'roi'])
        if mode not in ('registered',):
            self.view_res.set_vectors(self._vector_items(self.project.layer_by_role('reference')))
        self._redraw_measure()

    # =========================================================================== проекты
    def confirm_discard(self) -> bool:
        if not self.project.dirty or self.session_ending:     # при завершении сеанса — автосохранение
            return True
        r = QMessageBox.question(self, tr('Несохранённые изменения'), tr('Сохранить изменения проекта?'),
                                 QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
                                 QMessageBox.StandardButton.Cancel)
        if self.session_ending:
            return True
        if r == QMessageBox.StandardButton.Cancel:
            return False
        if r == QMessageBox.StandardButton.Save:
            return self.save_project()
        return True

    def _engine_default(self) -> str:
        fn = _opt('..settings', 'engine_default')
        value = fn() if fn is not None else str(self.settings.value('engine_default', 'native'))
        return value if value in ('native', 'qgis') else 'native'

    @staticmethod
    def _apply_tiled_default(project: Project) -> None:
        fn = _opt('..settings', 'tiled_default')
        if fn is not None and hasattr(project.params, 'tiled'):
            import dataclasses
            try:
                project.params = dataclasses.replace(project.params, tiled=fn())
            except Exception:  # noqa: BLE001
                pass

    def _memory_limit(self) -> int:
        fn = _opt('..settings', 'memory_limit_bytes')
        if fn is not None:
            try:
                return int(fn())
            except (TypeError, ValueError):
                pass
        try:
            return int(float(self.settings.value('memory_limit_gib', 4.0)) * 2 ** 30)
        except (TypeError, ValueError):
            return 4 * 2 ** 30

    def new_project(self) -> None:
        if self.confirm_discard():
            self.project = Project()
            engine = self._engine_default()
            from ..analysis import engine_status
            if engine == 'qgis' and not engine_status()['qgis']['available']:
                engine = 'native'
            import dataclasses
            self.project.params = dataclasses.replace(self.project.params, engine=engine)
            self._apply_tiled_default(self.project)
            self._enter_workspace()
            self._rebuild_project_state()
            self._enter_workspace()

    def new_project_dialog(self) -> None:
        """«Новый проект»: диалог (имя, папка, CRS, описание), если он есть; иначе пустой проект."""
        Dialog = _opt('.dialogs2', 'NewProjectDialog')
        create = _opt('.dialogs2', 'create_project')
        if Dialog is None or create is None or not hasattr(Dialog, 'ask'):
            self.new_project()
            return
        if not self.confirm_discard():
            return
        spec = Dialog.ask(self)
        if not spec:
            return
        try:
            proj = create(spec)
        except (ProjectError, OSError, KeyError) as exc:
            QMessageBox.warning(self, tr('Новый проект'), str(exc))
            return
        import dataclasses
        proj.params = dataclasses.replace(proj.params, engine=self._engine_default())
        self._apply_tiled_default(proj)
        self.project = proj
        if proj.path is not None:
            self._remember(proj.path)
        self._rebuild_project_state()
        self._enter_workspace()
        self.log('info', tr('Создан проект «{name}»', name=proj.name))
        if spec.get('add_data'):
            self.import_data_dialog()

    def import_data_dialog(self) -> None:
        """Импорт данных (Ctrl+I, «+ Эпоха»): диалог с типом, эпохой, ролью и CRS, если есть; иначе выбор файлов."""
        Dialog = _opt('.dialogs2', 'ImportDialog')
        apply = _opt('.dialogs2', 'apply_import')
        if Dialog is None or apply is None or not hasattr(Dialog, 'ask'):
            self.import_raster()
            return
        specs = Dialog.ask(self, self.project)
        if not specs:
            return
        errors = apply(self.project, specs)
        for e in errors:
            self.log('err', tr('Импорт: {error}', error=e))
        if errors:
            QMessageBox.warning(self, tr('Импорт'),
                                tr('Часть файлов не импортирована:\n{errors}', errors='\n'.join(errors[:8])))
        self.log('info', tr('Импортировано файлов: {n}', n=len(specs) - len(errors)))
        self.layers.refresh()
        self.bottom.timeline.refresh()
        self._sync_roles_from_epochs()
        self._layers_changed()

    def open_project(self, path: str | None = None) -> None:
        if not self.confirm_discard():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, tr('Открыть проект'), '', tr('Проект Cartalyze (*{suffix})', suffix=PROJECT_SUFFIX))
        if not path:
            return
        try:
            proj = Project.load(path)
        except ProjectError as exc:
            QMessageBox.critical(self, tr('Открытие проекта'), str(exc))
            return
        self.project = proj
        self._remember(proj.path)
        self._rebuild_project_state()
        self._enter_workspace()
        self._handle_missing()

    def _handle_missing(self) -> None:
        for layer in self.project.missing_files():
            r = QMessageBox.question(self, tr('Файл не найден'),
                                     tr('Файл слоя «{name}» отсутствует:\n{path}\n\nУказать новое расположение?',
                                        name=layer.name, path=layer.path))
            if r == QMessageBox.StandardButton.Yes:
                new, _ = QFileDialog.getOpenFileName(self, tr('Найти {name}', name=Path(layer.path).name))
                if new:
                    try:
                        self.project.relink(layer.id, new)
                    except ProjectError as exc:
                        QMessageBox.warning(self, tr('Слой'), str(exc))
        changed = self.project.modified_files()
        if changed:
            QMessageBox.information(self, tr('Файлы изменены'),
                                    tr('После импорта изменены файлы: {names}. Результаты могут не соответствовать им.',
                                       names=', '.join(x.name for x in changed)))
        self._rebuild_project_state()

    def save_project(self) -> bool:
        if self.project.path is None:
            return self.save_project_as()
        return self._save(self.project.path)

    def save_project_as(self, consolidate: bool = False) -> bool:
        path, _ = QFileDialog.getSaveFileName(self, tr('Сохранить проект'), self.project.name + PROJECT_SUFFIX,
                                              tr('Проект Cartalyze (*{suffix})', suffix=PROJECT_SUFFIX))
        return bool(path) and self._save(Path(path), consolidate)

    def _save(self, path: Path, consolidate: bool = False) -> bool:
        try:
            save_with_backup(self.project, path, consolidate)
        except (ProjectError, OSError) as exc:
            QMessageBox.critical(self, tr('Сохранение'), str(exc))
            return False
        self._saved_at = time.strftime('%H:%M')
        self._remember(self.project.path)
        self.update_title()
        return True

    def _remember(self, path: Path) -> None:
        recent = [str(path)] + [p for p in self.settings.value('recent', []) or [] if p != str(path)]
        self.settings.setValue('recent', recent[:12])
        self._fill_recent()

    def closeEvent(self, event) -> None:
        if self._handed_over:                   # окно заменено новым (смена языка): проект продолжает жить там
            self.blink_timer.stop()
            self.bottom.tasks.detach()
            event.accept()
            return
        for t in (self.thread, self.assist_thread, self.research_thread):
            if t is not None and t.isRunning():
                t.cancel()
                t.wait(3000)
        if self.confirm_discard():
            self.blink_timer.stop()
            self._save_sizes()
            self.bottom.tasks.detach()
            event.accept()
        else:
            event.ignore()

    def _import(self, path: str, role: str = 'other') -> None:
        try:
            layer = self.project.add_layer(path, role=role)
        except ProjectError as exc:
            QMessageBox.warning(self, tr('Импорт'), str(exc))
            return
        if layer.kind == 'raster' and role == 'other':
            if self.project.layer_by_role('reference') is None:
                self.project.set_role(layer.id, 'reference')
            elif self.project.layer_by_role('moving') is None:
                self.project.set_role(layer.id, 'moving')
        self.layers.refresh()
        self._layers_changed()

    def import_raster(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, tr('Импорт карты'), '',
                                                tr('Растры (*.png *.jpg *.jpeg *.tif *.tiff)'))
        for p in paths:
            self._import(p)

    def import_vector(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, tr('Импорт GeoJSON'), '', 'GeoJSON (*.geojson *.json)')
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
            QMessageBox.critical(self, tr('Демонстрационный проект'), tr('Не удалось создать проект: {error}', error=exc))
            return
        self.project = proj
        self._remember(proj.path)
        self._rebuild_project_state()
        self._enter_workspace()
        self.log('info', tr('Открыт демонстрационный проект (синтетические данные, см. LICENSE_DATA.txt)'))

    # =========================================================================== анализ
    def current_params(self) -> AnalysisParams:
        """Параметры панелей: AnalysisParams неизменяемы — панели возвращают новые значения."""
        p = AnalysisParams(registration=self.registration.mode.currentData(),
                           method=self.comparison.method.currentData(),
                           threshold=self.comparison.threshold.value(),
                           engine=self.registration.engine.currentData(),
                           seed=self.project.params.seed,
                           photometric=self.comparison.photometric.currentData())
        for panel in (self.registration, self.comparison):
            fn = getattr(panel, 'apply_to_params', None)
            if callable(fn):
                p = fn(p)
        return p

    def run_analysis_clicked(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            return
        try:
            params = self.current_params()
            params.validate()
            self._sync_roles_from_epochs()
            ref, mov = self.project.layer_by_role('reference'), self.project.layer_by_role('moving')
            if ref is None or mov is None:
                raise ValueError(tr('Назначьте слоям роли «Эталон» и «Совмещаемая» (или выберите эпохи A и B)'))
            main_s, main_t, val_s, val_t = self.registration.collect()
            if params.registration == 'manual' and len(main_s) < 3:
                raise ValueError(tr('Для ручной регистрации нужно не менее трёх основных пар точек'))
        except ValueError as exc:
            QMessageBox.warning(self, tr('Анализ'), str(exc))
            return
        self.project.set_params(params)
        project = self.project
        validation = (val_s, val_t) if val_s else None
        memory_limit = self._memory_limit()
        saved = None
        if params.registration == 'saved':
            getter = getattr(self.registration, 'saved_matrix', None)
            saved = getter() if callable(getter) else None
            if saved is None:
                QMessageBox.warning(self, tr('Анализ'), tr('В проекте нет сохранённого преобразования: выполните '
                                                        'регистрацию и нажмите «Сохранить преобразование».'))
                return

        def job(token, progress):
            progress(0.02, tr('Загрузка карт'))
            r, m = project.get_data(ref.id), project.get_data(mov.id)
            if not isinstance(r, RasterData) or not isinstance(m, RasterData):
                raise ValueError(tr('Для анализа нужны растровые слои'))
            kw = {'memory_limit': memory_limit}
            if saved is not None:
                kw['saved_matrix'] = saved
            if getattr(params, 'use_nodata', False):
                for name, d in (('reference_valid', r), ('moving_valid', m)):
                    vm = getattr(d, 'valid_mask', None)
                    if callable(vm):
                        kw[name] = vm()
            return run_analysis(to_rgb_u8(r), to_rgb_u8(m), params, main_s or None, main_t or None,
                                validation, r.geo, token, progress, moving_geo=m.geo, **kw)

        self.thread = TaskThread(job, self)
        self.thread.progress.connect(self.comparison.set_progress)
        self.thread.progress.connect(self._progress)
        self.thread.succeeded.connect(self._analysis_done)
        self.thread.failed.connect(self._analysis_failed)
        self.thread.cancelled.connect(
            lambda: self._analysis_ended(tr('Анализ отменён; исходные файлы не изменены.'), cancelled=True))
        self.comparison.set_running(True)
        self.act_cancel.setEnabled(True)
        self._set_state(tr('Анализ выполняется'), True)
        self._task_row = self.bottom.tasks.start(tr('Анализ: {registration}/{method} ({engine})', registration=params.registration,
                                                    method=params.method, engine=params.engine),
                                                 'analysis', cancel_token=self.thread.token)
        self.thread.progress.connect(lambda f, t='': self.bottom.tasks.progress(self._task_row, f, t or None))
        self.log('info', tr('Анализ запущен: регистрация {registration}, метод {method}, движок {engine}',
                            registration=params.registration, method=params.method, engine=params.engine))
        self.thread.start()
        self.refresh_status()

    def _progress(self, fraction: float, text: str = '') -> None:
        self.progress.setRange(0, 100)
        self.progress.setValue(int(max(0.0, min(1.0, fraction)) * 100))
        if text:
            self.state_label.setText(text)

    def _analysis_done(self, result) -> None:
        self.act_cancel.setEnabled(False)
        self._set_state(tr('Анализ завершён'))
        self.project.last_result = result
        self.bottom.tasks.finish(getattr(self, '_task_row', -1), 'готово')  # i18n: skip
        self.bottom.results.show_result(result)
        self.refresh_objects()
        show = getattr(self.registration, 'show_result', None)
        if callable(show):
            show(result)
        elif result.params.registration == 'manual':
            self.registration.show_residuals(result.matrix)
        for w in result.warnings:
            self.log('warn', w)
        self.log('ok', tr('Анализ завершён за {seconds:.2f} с: различий {n} пикс.',
                          seconds=result.statistics['wall_seconds'], n=result.statistics['changed_pixels']))
        self.update_hint()
        self.comparison.set_running(False)
        self.comparison.show_result(result)
        try:
            self.project.store_result(result, background=True)
        except (ProjectError, OSError) as exc:
            self.statusBar().showMessage(tr('Результат не сохранён в проект: {error}', error=exc), 8000)
        self.comparison.refresh_history()
        self.refresh_project_info()
        self.update_title()
        self.refresh_markers()
        if self.ws in ('data', 'reg'):
            self.set_workspace('chg')
        elif self.ws in ('cmp', 'chg') and self.view_mode in ('single', 'side', 'points'):
            self.set_view_mode(WS_REC[self.ws])
        else:
            self.update_result_view()
            if self.ws in MAP_WS:
                self.tabs.setCurrentIndex(1)
        if self.view_mode in ('single', 'side', 'points'):
            self.update_result_view()             # режимы результата обновляют вид сами — без повторной отрисовки
        self.refresh_status()
        self.guided.refresh()

    def _analysis_failed(self, message: str) -> None:
        self._analysis_ended(tr('Ошибка анализа: {error}', error=message), cancelled=False)

    def _analysis_ended(self, text: str, cancelled: bool | None = None) -> None:
        if cancelled is None:                        # вызов без признака отмены — по русскому тексту
            cancelled = 'отмен' in text  # i18n: skip
        self.act_cancel.setEnabled(False)
        self._set_state(text.split(';')[0])
        status = 'отменено' if cancelled else 'ошибка'  # i18n: skip
        self.bottom.tasks.finish(getattr(self, '_task_row', -1), status)
        self.log('warn' if cancelled else 'err', text)
        self.comparison.set_running(False)
        self.comparison.set_idle(text)
        self.refresh_status()

    def cancel_analysis(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            self.thread.cancel()

    def export_clicked(self, fmt: str) -> None:
        res = self.project.last_result
        if res is None:
            QMessageBox.information(self, tr('Экспорт'), tr('Нет результата для экспорта'))
            return
        _, ref = self._rgb_for_role('reference')
        path, _ = QFileDialog.getSaveFileName(self, tr('Экспорт {format}', format=fmt.upper()), f'cartalyze_result.{EXPORT_EXT[fmt]}')
        if not path:
            return
        try:
            info = export_result(res, ref, fmt, path)
        except Exception as exc:
            QMessageBox.critical(self, tr('Экспорт'), str(exc))
            return
        self.statusBar().showMessage(tr('Экспортировано и проверено чтением: {path}', path=info['path']), 8000)

    def open_export(self) -> None:
        """Экспорт (Ctrl+E): диалог экспорта, если он есть; иначе меню форматов результата."""
        Dialog = _opt('.dialogs2', 'ExportDialog')
        if Dialog is not None:
            roi = None
            rois = [a['rect'] for a in self.project.annotations if a['kind'] == 'roi']
            if rois:
                x, y, w, h = rois[-1]
                roi = [x, y, x + w, y + h]
            _, ref = self._rgb_for_role('reference') if self.project.last_result is not None else (None, None)
            try:
                dlg = Dialog(self, self.project.last_result, roi, reference_rgb=ref)
            except TypeError:
                dlg = Dialog(self, self.project.last_result, roi)
            exported = getattr(dlg, 'exported', None)
            if exported is not None:
                exported.connect(lambda files: self.log('ok', tr('Экспортировано файлов: {n}', n=len(files))))
            dlg.exec()
            return
        m = QMenu(self)
        self._fill_export_menu(m)
        btn = self.header.icon_buttons['export']
        m.popup(btn.mapToGlobal(btn.rect().bottomLeft()))

    def open_history(self) -> None:
        """История (Ctrl+H): диалог истории анализов, если он есть; иначе список запусков панели «Сравнение»."""
        Dialog = _opt('.dialogs2', 'HistoryDialog')
        if Dialog is not None:
            dlg = Dialog(self)
            for sig, fn in (('open_run', self._history_open), ('repeat_run', self._history_repeat)):
                s_ = getattr(dlg, sig, None)
                if s_ is not None:
                    s_.connect(lambda rid, fn=fn, d=dlg: (d.accept(), fn(rid)))
            dlg.exec()
            return
        self.set_workspace('cmp')
        self._open_side('cmp')
        self.comparison.history.setFocus()

    def _history_open(self, run_id: str) -> None:
        if self.ws not in ('cmp', 'chg'):
            self.set_workspace('chg')
        self.open_run(run_id)

    def _history_repeat(self, run_id: str) -> None:
        self.repeat_run(run_id)

    def open_settings(self, section: str | None = None) -> None:
        """Настройки (Ctrl+,): 7 разделов; значения записывает сам диалог (cartalyze.settings)."""
        from .dialogs import SettingsDialog
        try:
            dlg = SettingsDialog(self.settings, self.theme_name, self, section=section)
        except TypeError:
            dlg = SettingsDialog(self.settings, self.theme_name, self)
        if dlg.exec():
            theme = getattr(dlg, 'theme', None)
            self.apply_theme(theme() if callable(theme) else self.settings.value('theme', self.theme_name))
            lang = str(self.settings.value('language', 'ru'))
            if lang != language():
                self.switch_language(lang)
                return
            cfg = getattr(dlg, 'assistant_config', None)
            if cfg is not None:
                self.config = cfg
                self.assistant = None
            if self.project.last_result is None and not self.project.runs:
                eng = self._engine_default()
                self.registration.engine.setCurrentIndex(max(0, self.registration.engine.findData(eng)))
            self._fill_start_engines()
            self.refresh_assistant_state()
            refresh = getattr(self.ai_center, 'refresh_state', None)
            if callable(refresh):
                refresh()

    def switch_language(self, lang: str):
        """Сменить язык без перезапуска: строится новое окно с тем же проектом (несохранённые изменения не
        теряются — передаётся сам объект проекта), старое закрывается без вопроса о сохранении. Пока идёт расчёт,
        окно не пересоздаётся: язык применится после перезапуска. Возвращает новое окно или None."""
        busy = any(t is not None and t.isRunning() for t in (self.thread, self.assist_thread, self.research_thread))
        set_language(lang)
        if busy:
            self.log('info', tr('Язык интерфейса применится после завершения расчёта и перезапуска программы.'))
            return None
        in_ws = self.stack.currentWidget() is self.workspace
        self._save_sizes()
        new = MainWindow(self.project, self.settings)
        new.setGeometry(self.geometry())
        if self.isMaximized():
            new.showMaximized()
        else:
            new.show()
        if in_ws:
            new._enter_workspace()
        app = QApplication.instance()
        if app is not None:
            import warnings
            with warnings.catch_warnings():             # окно могло быть не подключено (тесты)
                warnings.simplefilter('ignore', RuntimeWarning)
                try:
                    app.commitDataRequest.disconnect(self.on_session_end)
                except (RuntimeError, TypeError):
                    pass
            app.commitDataRequest.connect(new.on_session_end)
        self._handed_over = True
        self.close()
        return new

    def open_docs(self) -> None:
        f = docs_file()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(f)) if f else QUrl(REPO_URL))

    # =========================================================================== исследования
    def run_research(self, key: str) -> None:
        if self.research_thread is not None and self.research_thread.isRunning():
            return
        make = getattr(self.research, 'make_job', None)
        if callable(make):
            job = make(key)
        else:
            repeats = int(self.research.repeats.value())
            from ..research import run_experiment

            def job(token, _progress):
                return run_experiment(key, repeats, token)

        self.research_thread = TaskThread(job, self)
        self.research_thread.succeeded.connect(self._research_done)
        self.research_thread.failed.connect(
            lambda m: self._research_end(tr('Ошибка: {error}', error=m), cancelled=False))
        self.research_thread.cancelled.connect(
            lambda: self._research_end(tr('Эксперимент отменён'), cancelled=True))
        self.research.set_running(True)
        self._research_row = self.bottom.tasks.start(tr('Эксперимент: {key}', key=key), 'research',
                                                     cancel_token=self.research_thread.token)
        self.research_thread.start()

    def _research_done(self, result) -> None:
        self.research.set_running(False)
        self.research.show_result(result)
        self.bottom.tasks.finish(getattr(self, '_research_row', -1), 'готово')  # i18n: skip
        self.refresh_research_side()

    def _research_end(self, text: str, cancelled: bool) -> None:
        self.research.set_running(False)
        self.research.show_message(text)
        status = 'отменено' if cancelled else 'ошибка'  # i18n: skip
        self.bottom.tasks.finish(getattr(self, '_research_row', -1), status)

    def cancel_research(self) -> None:
        if self.research_thread is not None and self.research_thread.isRunning():
            self.research_thread.cancel()

    def export_research_clicked(self, fmt: str) -> None:
        if self.research.result is None:
            self.research.show_message(
                tr('Нет результата для экспорта в {format}: сначала запустите эксперимент.', format=fmt.upper()))
            self.statusBar().showMessage(
                tr('Экспорт {format} недоступен: нет результата эксперимента', format=fmt.upper()), 6000)
            return
        from ..research import export_research
        path, _ = QFileDialog.getSaveFileName(self, tr('Экспорт результата эксперимента'),
                                              f'{self.research.result.spec.key}.{fmt}')
        if path:
            try:
                export_research(self.research.result, path, fmt)
            except (OSError, ValueError, AssertionError) as exc:
                QMessageBox.warning(self, tr('Экспорт'), str(exc))
                return
            self.statusBar().showMessage(tr('Результат сохранён: {path}', path=path), 8000)

    def refresh_research_side(self) -> None:
        lister = _opt('..research', 'list_results')
        if lister is None:
            self.research_side.set_records([], False, tr('Сохранение результатов в проект недоступно в этой сборке.'))
            return
        try:
            recs = lister(self.project)
        except Exception as exc:  # noqa: BLE001
            self.research_side.set_records([], False, tr('Список результатов не прочитан: {error}', error=exc))
            return
        self.research_side.set_records(recs, True)
        set_available(self.research_side.save, self.research.result is not None,
                      tr('Нет результата: запустите эксперимент в Research Studio'))

    def save_research_to_project(self) -> None:
        saver = _opt('..research', 'save_result')
        if saver is None or self.research.result is None:
            QMessageBox.information(self, tr('Исследования'), tr('Нет результата эксперимента для сохранения.'))
            return
        try:
            rid = saver(self.project, self.research.result)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, tr('Исследования'), str(exc))
            return
        self._mark()
        self.log('ok', tr('Результат эксперимента сохранён в проект: {id}', id=rid))
        self.refresh_research_side()

    def export_research_report(self, ids: list) -> None:
        lister = _opt('..research', 'list_results')
        report = _opt('..research', 'export_report_html')
        if lister is None or report is None:
            return
        recs = lister(self.project)
        chosen = [r for r in recs if not ids or r.get('id') in ids]
        if not chosen:
            return
        path, _ = QFileDialog.getSaveFileName(self, tr('Научный отчёт'), 'cartalyze_research.html', 'HTML (*.html)')
        if not path:
            return
        try:
            out = report(chosen, path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, tr('Научный отчёт'), str(exc))
            return
        self.log('ok', tr('Научный отчёт сохранён: {name}', name=Path(out).name))

    # =========================================================================== помощник
    def refresh_assistant_state(self) -> None:
        """Понятное состояние помощника: готов или что нужно настроить."""
        provider = str(self.settings.value('assistant/provider', 'mistral'))
        ready, text = readiness(self.settings, provider)
        self.assistant_panel.status.setText(tr('Готов: {status}', status=text) if ready else text)
        self.assistant_panel.set_configured(ready)

    def assistant_settings(self) -> None:
        """Подключение помощника — раздел «Помощник ИИ» общих настроек."""
        self.open_settings('Помощник ИИ')  # i18n: skip

    def ask_assistant(self, text: str) -> None:
        if self.assist_thread is not None and self.assist_thread.isRunning():
            return
        provider = self.config.provider
        ready, why = readiness(self.settings, provider)
        if not ready:
            self.assistant_panel.append(tr('Система'), why)
            return
        ctx = Context(self.project, confirm=self.confirm_bridge.ask)
        try:
            if getattr(self, 'assistant', None) is None:
                self.assistant = Assistant(MistralClient(self.config), ctx)
            self.assistant.context = ctx
        except AssistantError as exc:
            self.assistant_panel.append(tr('Система'), str(exc))
            return
        assistant = self.assistant

        def job(token, _progress):
            ctx.cancel = token
            return assistant.ask(text, token)

        self.assist_thread = TaskThread(job, self)
        self.assist_thread.succeeded.connect(self._assistant_done)
        self.assist_thread.failed.connect(lambda m: self._assistant_end(tr('Система'), m))
        self.assist_thread.cancelled.connect(lambda: self._assistant_end(tr('Система'), tr('Запрос отменён')))
        self.assistant_panel.set_busy(True)
        self.assistant_panel.status.setText(tr('Запрос выполняется…'))
        self.assist_thread.start()

    def _assistant_done(self, answer: str) -> None:
        self._assistant_end(tr('Помощник'), answer)
        self.layers.refresh()
        self.refresh_views()

    def _assistant_end(self, who: str, text: str) -> None:
        self.assistant_panel.set_busy(False)
        self.refresh_assistant_state()
        self.assistant_panel.append(who, text)

    def cancel_assistant(self) -> None:
        if self.assist_thread is not None and self.assist_thread.isRunning():
            self.assist_thread.cancel()
