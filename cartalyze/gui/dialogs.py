"""Диалоги: «О программе», подключение ИИ-помощника и настройки приложения (7 разделов)."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..assistant import keystore
from ..assistant.mistral import AssistantError, MistralClient, MistralConfig
from ..assistant.profiles import PRESETS, consent_given, load_profile, preset, save_profile, set_consent
from ..i18n import LANGUAGES, N_, tr
from .layouts import enable_header_tips

TEAM = [N_('Александр Сухарев'), N_('Егор Заводчиков'), N_('Даниил Кулаков')]

KEY_SOURCE_TEXT = {'environment': N_('переменная окружения'), 'session': N_('память сеанса (до закрытия программы)'),
                   'keyring': N_('системное хранилище'), 'none': N_('не задан')}


def about_text() -> str:
    about = tr('Русскоязычная настольная GIS-среда для картографических исследований: проекты и переносимые '
               'архивы, импорт растров и векторов (GeoTIFF, GeoJSON, Shapefile, GeoPackage, KML, CSV), регистрация '
               '(GCP, ORB/SIFT, affine/homography, независимый контроль), сравнение и поиск изменений (в т. ч. '
               'устойчивый метод robust), блочная обработка больших растров, объекты и редактор разметки, '
               'эпохи и трекинг, статистика, Research Studio, пакетная обработка, сетевые карты, AI Center. '
               'Независимые движки: Native (OpenCV) и QGIS/GDAL (если установлен).')
    team = ', '.join(tr(name) for name in TEAM)
    ai = tr('AI Center — необязательный модуль: облачные режимы работают только с ключом и согласием пользователя, '
            'режим Offline — без сети и LLM; основное приложение полностью работает без AI и без интернета. '
            'Результаты сравнения — различия пикселей, а не подтверждённые изменения местности.')
    licenses = tr('PySide6/Qt — LGPLv3; NumPy, Shapely, pyproj — BSD/MIT; '
                  'OpenCV — Apache 2.0; Pillow — MIT-CMU (HPND); tifffile — BSD; PROJ — MIT; keyring — MIT. '
                  'Полный перечень — THIRD_PARTY_NOTICES.md. Лицензия самого продукта владельцем не назначена.')
    return (f'<h2>Cartalyze {__version__}</h2>'
            f'<p>{about}</p>'
            f'<p><b>{tr("Команда:")}</b> {team}.</p>'
            f'<p>{ai}</p>'
            f'<p><b>{tr("Лицензии зависимостей:")}</b> {licenses}</p>')


def third_party_notices() -> Path | None:
    """Файл THIRD_PARTY_NOTICES.md рядом с программой (исходники или собранный пакет), если он есть."""
    roots = [Path(__file__).resolve().parents[2]]
    if getattr(sys, '_MEIPASS', None):
        roots.insert(0, Path(sys._MEIPASS))
    roots.append(Path(sys.executable).resolve().parent)
    for r in roots:
        f = r / 'THIRD_PARTY_NOTICES.md'
        if f.is_file():
            return f
    return None


class AboutDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr('О программе'))
        lay = QVBoxLayout(self)
        label = QLabel(about_text())
        label.setWordWrap(True)
        label.setMinimumWidth(460)
        lay.addWidget(label)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        lay.addWidget(box)


class AssistantSettingsPanel(QWidget):
    """Профиль подключения ИИ-помощника к OpenAI-совместимому API: поставщик, адрес, модель, ключ, тайм-аут,
    согласие. Используется в отдельном окне и в разделе «Помощник ИИ» настроек."""

    def __init__(self, settings, parent=None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.touched = False
        self.config: MistralConfig | None = None
        self.provider = QComboBox()
        for pid, p in PRESETS.items():
            self.provider.addItem(tr(p.title), pid)
        self.model = QLineEdit()
        self.url = QLineEdit()
        self.timeout = QDoubleSpinBox()
        self.timeout.setRange(1, 600)
        self.timeout.setSuffix(tr(' с'))
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.persist = QCheckBox(tr('Сохранить ключ в системном хранилище (если доступно)'))
        self.consent = QCheckBox(tr('Разрешаю передавать запросы этому провайдеру'))
        self.consent_note = QLabel(tr('Передаются тексты запросов и результаты инструментов (статистика, метаданные). '
                                      'Изображения карт не передаются.'))
        self.consent_note.setObjectName('muted')
        self.consent_note.setWordWrap(True)
        self.key_state = QLabel('')
        self.state = QLabel('')
        self.state.setWordWrap(True)
        self.test = QPushButton(tr('Проверить связь'))
        self.test.clicked.connect(self._test)
        self.note = QLabel(tr('Проверка связи с реальным ключом выполнялась только для списка моделей Mistral; '
                              'подключения Groq, OpenRouter, Ollama и произвольного API не проверялись.'))
        self.note.setObjectName('muted')
        self.note.setWordWrap(True)
        form = QFormLayout()
        form.addRow(tr('Поставщик'), self.provider)
        form.addRow(tr('Адрес API'), self.url)
        form.addRow(tr('Модель'), self.model)
        form.addRow(tr('Тайм-аут'), self.timeout)
        form.addRow(tr('Ключ API'), self.key)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(form)
        lay.addWidget(self.key_state)
        lay.addWidget(self.persist)
        lay.addWidget(self.consent)
        lay.addWidget(self.consent_note)
        lay.addWidget(self.test)
        lay.addWidget(self.state)
        lay.addWidget(self.note)
        secure = QLabel(tr('Ключ не записывается в проект, файлы настроек и журналы.'))
        secure.setObjectName('muted')
        lay.addWidget(secure)
        self.provider.currentIndexChanged.connect(self._load)
        current = str(settings.value('assistant/provider', 'mistral'))
        self.provider.setCurrentIndex(max(0, self.provider.findData(current)))
        self._load()
        for w in (self.model, self.url, self.key):
            w.textEdited.connect(self._touch)
        self.timeout.valueChanged.connect(self._touch)
        self.consent.toggled.connect(self._touch)
        self.provider.currentIndexChanged.connect(self._touch)

    def _touch(self, *_a) -> None:
        self.touched = True

    @property
    def provider_id(self) -> str:
        return self.provider.currentData()

    def _load(self) -> None:
        pid = self.provider_id
        cfg = load_profile(self.settings, pid)
        self.url.setText(cfg.base_url)
        self.model.setText(cfg.model)
        self.timeout.setValue(cfg.timeout)
        self.key.clear()
        p = preset(pid)
        self.key.setEnabled(p.needs_key)
        self.key.setPlaceholderText(tr('Ключ не требуется') if not p.needs_key else tr('Оставьте пустым, чтобы не менять'))
        source = keystore.key_source(pid)
        self.key_state.setText(tr('Ключ: не нужен для локального сервера') if not p.needs_key
                               else tr('Источник текущего ключа: {source}',
                                       source=tr(KEY_SOURCE_TEXT.get(source, source))))
        self.consent.setChecked(consent_given(self.settings, pid))
        self.consent.setEnabled(not p.local)
        self.state.setText('')

    def _config(self) -> MistralConfig:
        cfg = MistralConfig(self.url.text().strip(), self.model.text().strip(), self.timeout.value(),
                            700, self.provider_id)
        cfg.validate()
        return cfg

    def _apply_key(self) -> None:
        if self.key.text().strip() and preset(self.provider_id).needs_key:
            keystore.set_key(self.key.text(), self.persist.isChecked(), self.provider_id)
            self.key.clear()

    def _test(self) -> None:
        try:
            cfg = self._config()
            if not self.consent.isChecked() and not preset(cfg.provider).local:
                self.state.setText(tr('Для проверки связи нужно согласие на передачу запросов провайдеру.'))
                return
            self._apply_key()
            info = MistralClient(cfg).check_connection()
            self.state.setText(tr('Связь есть. Модель найдена.') if info['model_listed']
                               else tr('Связь есть. Модель в списке не найдена.'))
        except (AssistantError, ValueError) as exc:
            self.state.setText(str(exc))

    def apply(self) -> MistralConfig:
        """Проверить и сохранить профиль (без ключа) и согласие; ключ — в keystore. Ошибки — ValueError/AssistantError."""
        cfg = self._config()
        self._apply_key()
        save_profile(self.settings, cfg)
        set_consent(self.settings, cfg.provider, self.consent.isChecked())
        self.config = cfg
        self.touched = False
        return cfg


class AssistantSettingsDialog(QDialog):
    """Отдельное окно подключения ИИ-помощника (те же поля, что в разделе «Помощник ИИ» настроек)."""

    def __init__(self, settings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr('Подключение ИИ-помощника'))
        self.settings = settings
        self.setMinimumWidth(520)
        self.panel = AssistantSettingsPanel(settings, self)
        for name in ('provider', 'model', 'url', 'timeout', 'key', 'persist', 'consent', 'consent_note',
                     'key_state', 'state', 'test', 'note'):
            setattr(self, name, getattr(self.panel, name))
        lay = QVBoxLayout(self)
        lay.addWidget(self.panel)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self._accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    @property
    def provider_id(self) -> str:
        return self.panel.provider_id

    def _test(self) -> None:
        self.panel._test()

    def _accept(self) -> None:
        try:
            self.config = self.panel.apply()
        except (AssistantError, ValueError) as exc:
            QMessageBox.warning(self, tr('Настройки'), str(exc))
            return
        self.accept()


# ------------------------------------------------------------------------------------------------- настройки

SECTIONS = (N_('Интерфейс'), N_('Карта и координаты'), N_('Вычисления'), N_('Модели CV'), N_('Помощник ИИ'), N_('Пути данных'),
            N_('О программе'))
PATH_TITLES = {'projects': N_('Папка проектов'), 'data': N_('Данные программы'), 'autosave': N_('Автосохранение'),
               'cache': N_('Промежуточные данные (кэш)'), 'logs': N_('Журналы')}


def _muted(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName('muted')
    lab.setWordWrap(True)
    return lab


def _head(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName('h2')
    return lab


def cv_models() -> list[dict]:
    """Фактически доступные в программе методы выделения объектов (обученных моделей в поставке нет)."""
    rows = []
    try:
        from ..semantics import CLASSES, DEFAULT_METHOD, METHOD_DESCRIPTIONS, METHODS
    except ImportError:
        CLASSES, METHODS, METHOD_DESCRIPTIONS, DEFAULT_METHOD = (), {}, {}, ''
    classes = ', '.join({'building': tr('здания'), 'road': tr('дороги'), 'water': tr('вода'), 'forest': tr('лес')}.get(c, c)
                        for c in CLASSES)
    for key, desc in METHODS.items():                  # одна строка на каждый метод ядра — без устаревших записей
        name = tr('Распознавание объектов ({key})', key=key)
        if key == DEFAULT_METHOD:
            name = tr('{name} · по умолчанию', name=name)
        rows.append({'name': name, 'purpose': tr('Выделение объектов карты (здания, дороги, вода, лес)'),
                     'kind': tr(METHOD_DESCRIPTIONS.get(key, desc)), 'classes': classes})
    rows.append({'name': tr('Связные области маски различий'), 'purpose': tr('Объекты изменений: площадь, форма, соседство'),
                 'kind': tr('Геометрический анализ маски, без распознавания'), 'classes': '—'})
    rows.append({'name': tr('Классы из атрибутов векторов'), 'purpose': tr('Классы объектов по полям class/type/landuse'),
                 'kind': tr('Правила по атрибутам'), 'classes': tr('по данным слоя')})
    return rows


def diagnostics(check_qgis: bool = False) -> dict:
    """Сведения для диагностики (без ключей API, текстов запросов и содержимого карт)."""
    import platform

    import numpy
    import PySide6
    info: dict = {'cartalyze': __version__, 'python': platform.python_version(), 'platform': platform.platform(),
                  'pyside6': PySide6.__version__, 'numpy': numpy.__version__,
                  'created': time.strftime('%Y-%m-%dT%H:%M:%S')}
    try:
        import cv2
        info['opencv'] = cv2.__version__
    except ImportError:
        info['opencv'] = tr('не установлен')
    try:
        import pyproj
        info['pyproj'] = pyproj.__version__
        info['proj'] = pyproj.proj_version_str
    except ImportError:
        pass
    try:
        import keyring  # noqa: F401
        info['keyring'] = tr('доступен')
    except ImportError:
        info['keyring'] = tr('не установлен — ключи хранятся только в памяти сеанса')
    from .. import settings as cz
    info['settings'] = cz.as_dict()
    info['paths'] = {k: str(v) for k, v in cz.data_paths().items()}
    if check_qgis:
        try:
            from ..qgis_runner import detect
            q = detect(timeout=10.0)
            info['qgis'] = (tr('найден ({root}) {versions}', root=q.root, versions=q.versions) if q.available
                            else tr('недоступен — {reason}', reason=q.reason[:200]))
        except Exception as exc:  # noqa: BLE001 — диагностика не должна ломать окно настроек
            info['qgis'] = tr('проверка не выполнена ({error})', error=exc)
    return info


class SettingsDialog(QDialog):
    """Настройки приложения: 7 разделов с навигацией слева. Значения пишутся в переданный QSettings
    (в программе — QSettings('Cartalyze', 'Cartalyze')) и читаются через ``cartalyze.settings``."""

    def __init__(self, settings, theme: str | None = None, parent=None, section: str | int | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr('Настройки'))
        self.settings = settings
        self.assistant_requested = False          # совместимость: подключение помощника теперь встроено
        self.assistant_config: MistralConfig | None = None
        self.setMinimumSize(760, 520)
        val = lambda k, d: settings.value(k, d)   # noqa: E731

        self.nav = QListWidget()
        self.nav.setObjectName('settingsnav')
        self.nav.setFixedWidth(210)
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.nav.addItems([tr(s) for s in SECTIONS])
        self.pages = QStackedWidget()

        # 1. Интерфейс
        self._theme = QComboBox()
        self._theme.addItem(tr('Тёмная'), 'dark')
        self._theme.addItem(tr('Светлая'), 'light')
        self._theme.setCurrentIndex(max(0, self._theme.findData(theme or str(val('theme', 'dark')))))
        self._language = QComboBox()
        for code, title in LANGUAGES.items():          # названия языков — на самих языках, без перевода
            self._language.addItem(title, code)
        self._language.setCurrentIndex(max(0, self._language.findData(str(val('language', 'ru')))))
        self._scale = QComboBox()
        for title, key in ((tr('Как в системе'), 'auto'), ('100 %', '1.0'), ('125 %', '1.25'), ('150 %', '1.5')):
            self._scale.addItem(title, key)
        self._scale.setCurrentIndex(max(0, self._scale.findData(str(val('ui_scale', 'auto')))))
        f1 = QFormLayout()
        f1.addRow(tr('Тема'), self._theme)
        f1.addRow(tr('Язык'), self._language)
        f1.addRow('', _muted(tr('Язык меняется сразу: окно перестраивается, открытый проект сохраняется. '
                                'Отчёты HTML и PDF создаются на языке интерфейса.')))
        f1.addRow(tr('Масштаб интерфейса'), self._scale)
        f1.addRow('', _muted(tr('Масштаб применяется при следующем запуске программы.')))
        self._add_page(SECTIONS[0], tr('Применяется ко всем проектам этого пользователя'), f1)

        # 2. Карта и координаты
        self._crs = QLineEdit(str(val('default_crs', 'EPSG:4326')))
        self._crs.setPlaceholderText(tr('Например, EPSG:4326 или EPSG:32637'))
        self._crs_state = _muted('')
        self._crs.textChanged.connect(self._check_crs)
        self._coord = QComboBox()
        for title, key in ((tr('Десятичные градусы (55.7512°)'), 'decimal'), (tr('Градусы, минуты, секунды (55°45′04″)'), 'dms'),
                           (tr('Единицы CRS проекта (метры)'), 'projected')):
            self._coord.addItem(title, key)
        self._coord.setCurrentIndex(max(0, self._coord.findData(str(val('coord_format', 'decimal')))))
        f2 = QFormLayout()
        f2.addRow(tr('CRS новых проектов'), self._crs)
        f2.addRow('', self._crs_state)
        f2.addRow(tr('Формат координат'), self._coord)
        f2.addRow('', _muted(tr('Растры без геопривязки показываются в пиксельных координатах; метры для них '
                                'не выводятся.')))
        self._add_page(SECTIONS[1], tr('Системы координат и отображение'), f2)
        self._check_crs()

        # 3. Вычисления
        self._engine = QComboBox()
        self._engine.addItem('Native (OpenCV)', 'native')
        self._engine.addItem('QGIS/GDAL', 'qgis')
        self._qgis_reason = ''
        try:
            from ..analysis import engine_status
            st = engine_status()['qgis']
            if not st.get('available'):
                self._qgis_reason = str(st.get('reason') or tr('QGIS не найден'))
        except Exception as exc:  # noqa: BLE001
            self._qgis_reason = str(exc)
        if self._qgis_reason:
            item = self._engine.model().item(1)
            item.setEnabled(False)
            self._engine.setItemText(1, tr('QGIS/GDAL — недоступен'))
            self._engine.setItemData(1, self._qgis_reason[:300], Qt.ItemDataRole.ToolTipRole)
        eng = str(val('engine_default', 'native'))
        self._engine.setCurrentIndex(max(0, self._engine.findData(eng)))
        self._memory = QDoubleSpinBox()
        self._memory.setRange(0.25, 64.0)
        self._memory.setSingleStep(0.25)
        self._memory.setSuffix(tr(' ГиБ'))
        try:
            self._memory.setValue(float(val('memory_limit_gib', 4.0)))
        except (TypeError, ValueError):
            self._memory.setValue(4.0)
        self._tiled = QComboBox()
        for title, key in ((tr('Автоматически (по лимиту памяти)'), 'auto'), (tr('Всегда целиком'), 'off'),
                           (tr('Всегда блоками'), 'on')):
            self._tiled.addItem(title, key)
        self._tiled.setCurrentIndex(max(0, self._tiled.findData(str(val('tiled_default', 'auto')))))
        f3 = QFormLayout()
        f3.addRow(tr('Движок по умолчанию'), self._engine)
        if self._qgis_reason:
            f3.addRow('', _muted(tr('QGIS недоступен: {reason}', reason=self._qgis_reason[:200])))
        f3.addRow(tr('Лимит памяти анализа'), self._memory)
        f3.addRow(tr('Крупные растры'), self._tiled)
        f3.addRow('', _muted(tr('Блочная обработка снижает расход памяти для больших карт; режим можно изменить '
                                'для каждого сравнения.')))
        self._add_page(SECTIONS[2], tr('Движок и ресурсы'), f3)

        # 4. Модели CV
        models = cv_models()
        self.models_table = QTableWidget(len(models), 4)
        self.models_table.setHorizontalHeaderLabels([tr('Метод'), tr('Назначение'), tr('Тип'), tr('Классы')])
        for r, m in enumerate(models):
            for c, k in enumerate(('name', 'purpose', 'kind', 'classes')):
                it = QTableWidgetItem(m[k])
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.models_table.setItem(r, c, it)
        self.models_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.models_table.verticalHeader().setVisible(False)
        w4 = QVBoxLayout()
        w4.addWidget(self.models_table)
        w4.addWidget(_muted(tr('Обученные нейросетевые модели распознавания в поставку не входят, подключение внешних '
                               'моделей не реализовано. Все методы выше работают на CPU и записывают название метода '
                               'в результаты.')))
        self._add_page(SECTIONS[3], tr('Методы выделения объектов'), w4)

        # 5. Помощник ИИ
        self.assistant = AssistantSettingsPanel(settings, self)
        w5 = QVBoxLayout()
        w5.addWidget(self.assistant)
        w5.addWidget(_muted(tr('Профили AI Center (Offline, облачные и локальные) настраиваются в самом AI Center. '
                               'Помощник формирует только команды из реестра операций; код не генерируется и '
                               'не исполняется.')))
        w5.addStretch(1)
        self._add_page(SECTIONS[4], tr('Подключение к OpenAI-совместимому API'), w5)

        # 6. Пути данных
        from .. import settings as cz
        paths = cz.data_paths()
        self.path_edits: dict[str, QLineEdit] = {}
        f6 = QFormLayout()
        for key, title in PATH_TITLES.items():
            edit = QLineEdit(str(paths[key]))
            edit.setReadOnly(key != 'projects')
            self.path_edits[key] = edit
            row = QHBoxLayout()
            row.addWidget(edit, 1)
            if key == 'projects':
                b = QPushButton(tr('Обзор…'))
                b.clicked.connect(self._browse_projects)
                row.addWidget(b)
            ob = QPushButton(tr('Открыть папку'))
            ob.clicked.connect(lambda _c=False, k=key: self.open_folder(k))
            row.addWidget(ob)
            f6.addRow(tr(title), row)
        f6.addRow('', _muted(tr('Папка проектов предлагается при создании нового проекта. Остальные каталоги '
                                'определяются системой; временные файлы удаляются после задачи.')))
        self._add_page(SECTIONS[5], tr('Где программа хранит данные'), f6)

        # 7. О программе
        about = QLabel(about_text())
        about.setWordWrap(True)
        self._notices = third_party_notices()
        b_lic = QPushButton(tr('Сторонние компоненты и лицензии'))
        b_lic.setEnabled(self._notices is not None)
        b_lic.setToolTip(str(self._notices) if self._notices else tr('Файл THIRD_PARTY_NOTICES.md не найден рядом с программой'))
        b_lic.clicked.connect(self.open_notices)
        b_diag = QPushButton(tr('Экспорт диагностики…'))
        b_diag.clicked.connect(self._export_diagnostics_clicked)
        d = diagnostics()
        self.diag = QLabel(f'Cartalyze {d["cartalyze"]}; Python {d["python"]}; {d["platform"]}<br>'
                           f'PySide6 {d["pyside6"]}; NumPy {d["numpy"]}; OpenCV {d["opencv"]}')
        self.diag.setObjectName('mono')
        self.diag.setWordWrap(True)
        self.diag.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        w7 = QVBoxLayout()
        w7.addWidget(about)
        w7.addWidget(self.diag)
        row7 = QHBoxLayout()
        row7.addWidget(b_lic)
        row7.addWidget(b_diag)
        row7.addStretch(1)
        w7.addLayout(row7)
        w7.addWidget(_muted(tr('Файл диагностики содержит версии, настройки и пути; ключи API и содержимое карт '
                               'в него не попадают.')))
        self._add_page(SECTIONS[6], tr('Версия {version}', version=__version__), w7)

        self.nav.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.nav.setCurrentRow(0)
        if section is not None:
            self.show_section(section)

        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText(tr('Применить'))
        box.button(QDialogButtonBox.StandardButton.Ok).setProperty('primary', True)
        box.button(QDialogButtonBox.StandardButton.Cancel).setText(tr('Отмена'))
        box.accepted.connect(self._accept)
        box.rejected.connect(self.reject)
        body = QHBoxLayout()
        body.addWidget(self.nav)
        body.addWidget(self.pages, 1)
        lay = QVBoxLayout(self)
        lay.addLayout(body, 1)
        lay.addWidget(_muted(tr('Настройки хранятся в профиле пользователя; ключи API в проекты, настройки и журналы '
                                'не попадают.')))
        lay.addWidget(box)
        enable_header_tips(self)          # полный текст заголовков столбцов — в подсказке

    # ---- построение -------------------------------------------------------------------------------

    def _add_page(self, title: str, subtitle: str, content) -> None:
        page = QWidget()
        v = QVBoxLayout(page)
        v.addWidget(_head(tr(title)))
        v.addWidget(_muted(subtitle))
        if isinstance(content, QFormLayout | QVBoxLayout | QHBoxLayout):
            v.addLayout(content)
        else:
            v.addWidget(content)
        v.addStretch(1)
        self.pages.addWidget(page)

    def show_section(self, section: str | int) -> None:
        idx = section if isinstance(section, int) else (SECTIONS.index(section) if section in SECTIONS else 0)
        self.nav.setCurrentRow(idx)

    # ---- действия ---------------------------------------------------------------------------------
    def _check_crs(self) -> bool:
        text = self._crs.text().strip()
        try:
            from ..geo import parse_crs
            crs = parse_crs(text)
        except Exception as exc:  # noqa: BLE001
            self._crs_state.setText(tr('Не распознано: {error}', error=exc))
            self._crs_state.setObjectName('err')
            self._crs_state.style().polish(self._crs_state)
            return False
        epsg = crs.to_epsg()
        self._crs_state.setText(f'{crs.name}' + (f' · EPSG:{epsg}' if epsg else ''))
        self._crs_state.setObjectName('muted')
        self._crs_state.style().polish(self._crs_state)
        return True

    def _browse_projects(self) -> None:
        d = QFileDialog.getExistingDirectory(self, tr('Папка проектов'), self.path_edits['projects'].text())
        if d:
            self.path_edits['projects'].setText(d)

    def open_folder(self, key: str) -> bool:
        p = Path(self.path_edits[key].text())
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, tr('Пути данных'), tr('Каталог недоступен: {error}', error=exc))
            return False
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def open_notices(self) -> bool:
        if self._notices is None:
            return False
        return QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._notices)))

    def export_diagnostics(self, path: str | Path, check_qgis: bool = True) -> Path:
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(diagnostics(check_qgis), ensure_ascii=False, indent=2, default=str), encoding='utf-8')
        return p

    def _export_diagnostics_clicked(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, tr('Экспорт диагностики'), 'cartalyze_diagnostics.json',
                                              'JSON (*.json)')
        if not path:
            return
        try:
            p = self.export_diagnostics(path)
        except OSError as exc:
            QMessageBox.warning(self, tr('Диагностика'), str(exc))
            return
        QMessageBox.information(self, tr('Диагностика'), tr('Записано: {path}', path=p))

    def save(self) -> bool:
        """Проверить и записать все значения. False — есть ошибка (показан нужный раздел)."""
        if not self._check_crs():
            self.show_section(N_('Карта и координаты'))
            return False
        if self.assistant.touched or self.assistant.key.text().strip():
            try:
                self.assistant_config = self.assistant.apply()
            except (AssistantError, ValueError) as exc:
                self.show_section(N_('Помощник ИИ'))
                self.assistant.state.setText(str(exc))
                return False
        s = self.settings
        s.setValue('theme', self.theme())
        s.setValue('language', self.language())
        s.setValue('ui_scale', str(self._scale.currentData()))
        s.setValue('default_crs', self._crs.text().strip())
        s.setValue('coord_format', str(self._coord.currentData()))
        s.setValue('engine_default', self.engine())
        s.setValue('memory_limit_gib', self.memory_limit_gib())
        s.setValue('tiled_default', str(self._tiled.currentData()))
        s.setValue('paths/projects', self.path_edits['projects'].text().strip())
        if hasattr(s, 'sync'):
            s.sync()
        return True

    def _accept(self) -> None:
        if self.save():
            self.accept()

    def memory_limit_gib(self) -> float:
        return float(self._memory.value())

    def theme(self) -> str:
        return str(self._theme.currentData())

    def language(self) -> str:
        return str(self._language.currentData() or 'ru')

    def engine(self) -> str:
        return str(self._engine.currentData())

    def tiled(self) -> str:
        return str(self._tiled.currentData())
