"""Диалоги: «О программе» и настройки помощника."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from .. import __version__
from ..assistant import keystore
from ..assistant.mistral import AssistantError, MistralClient, MistralConfig
from ..assistant.profiles import PRESETS, consent_given, load_profile, preset, save_profile, set_consent

TEAM = ['Александр Сухарев', 'Егор Заводчиков', 'Даниил Кулаков']


def about_text() -> str:
    return (f'<h2>Cartalyze {__version__}</h2>'
            '<p>Настольное приложение для регистрации и сравнения исторических и современных карт: '
            'контрольные точки, ORB/SIFT, поиск различий, области интереса, статистика, базовый 3D-просмотр, '
            'эксперименты. Независимые движки: Native (OpenCV) и QGIS/GDAL (если установлен).</p>'
            f'<p><b>Команда:</b> {", ".join(TEAM)}.</p>'
            '<p>ИИ-помощник — экспериментальный необязательный модуль: он работает только с настроенным '
            'поставщиком и сетью, основное приложение полностью работает без него и без интернета. '
            'Результаты сравнения — различия пикселей, а не подтверждённые изменения местности.</p>'
            '<p>Сторонние компоненты и их лицензии: файл THIRD_PARTY_NOTICES.md.</p>')


class AboutDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle('О программе')
        lay = QVBoxLayout(self)
        label = QLabel(about_text())
        label.setWordWrap(True)
        label.setMinimumWidth(460)
        lay.addWidget(label)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        lay.addWidget(box)


class AssistantSettingsDialog(QDialog):
    """Профили подключения к OpenAI-совместимым API: поставщик, адрес, модель, ключ, тайм-аут, согласие."""

    def __init__(self, settings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle('Подключение ИИ-помощника')
        self.settings = settings
        self.setMinimumWidth(520)
        self.provider = QComboBox()
        for pid, p in PRESETS.items():
            self.provider.addItem(p.title, pid)
        self.model = QLineEdit()
        self.url = QLineEdit()
        self.timeout = QDoubleSpinBox()
        self.timeout.setRange(1, 600)
        self.timeout.setSuffix(' с')
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.persist = QCheckBox('Сохранить ключ в системном хранилище (если доступно)')
        self.consent = QCheckBox('Разрешаю передавать запросы этому провайдеру')
        self.consent_note = QLabel('Передаются тексты запросов и результаты инструментов (статистика, метаданные). '
                                   'Изображения карт не передаются.')
        self.consent_note.setObjectName('muted')
        self.consent_note.setWordWrap(True)
        self.key_state = QLabel('')
        self.state = QLabel('')
        self.state.setWordWrap(True)
        self.test = QPushButton('Проверить связь')
        self.test.clicked.connect(self._test)
        self.note = QLabel('Профили — заготовка для OpenAI-совместимых API. Реальная работа проверена только '
                           'для списка моделей Mistral; Groq, OpenRouter, Ollama и Custom не проверялись.')
        self.note.setObjectName('muted')
        self.note.setWordWrap(True)
        form = QFormLayout()
        form.addRow('Поставщик', self.provider)
        form.addRow('Адрес API', self.url)
        form.addRow('Модель', self.model)
        form.addRow('Тайм-аут', self.timeout)
        form.addRow('Ключ API', self.key)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.key_state)
        lay.addWidget(self.persist)
        lay.addWidget(self.consent)
        lay.addWidget(self.consent_note)
        lay.addWidget(self.test)
        lay.addWidget(self.state)
        lay.addWidget(self.note)
        lay.addWidget(QLabel('Ключ не записывается в проект, файлы настроек и журналы.'))
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self._accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self.provider.currentIndexChanged.connect(self._load)
        current = str(settings.value('assistant/provider', 'mistral'))
        self.provider.setCurrentIndex(max(0, self.provider.findData(current)))
        self._load()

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
        self.key.setPlaceholderText('Ключ не требуется' if not p.needs_key else 'Оставьте пустым, чтобы не менять')
        self.key_state.setText('Ключ: не нужен для локального сервера' if not p.needs_key
                               else f'Источник текущего ключа: {keystore.key_source(pid)}')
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
                self.state.setText('Для проверки связи нужно согласие на передачу запросов провайдеру.')
                return
            self._apply_key()
            info = MistralClient(cfg).check_connection()
            self.state.setText('Связь есть. ' + ('Модель найдена.' if info['model_listed']
                                                  else 'Модель в списке не найдена.'))
        except (AssistantError, ValueError) as exc:
            self.state.setText(str(exc))

    def _accept(self) -> None:
        try:
            cfg = self._config()
            self._apply_key()
        except (AssistantError, ValueError) as exc:
            QMessageBox.warning(self, 'Настройки', str(exc))
            return
        save_profile(self.settings, cfg)
        set_consent(self.settings, cfg.provider, self.consent.isChecked())
        self.config = cfg
        self.accept()


class SettingsDialog(QDialog):
    """Настройки приложения: тема, движок по умолчанию, переход к подключению помощника."""

    def __init__(self, settings, theme: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle('Настройки')
        self.assistant_requested = False
        self._theme = QComboBox()
        self._theme.addItem('Тёмная', 'dark')
        self._theme.addItem('Светлая', 'light')
        self._theme.setCurrentIndex(max(0, self._theme.findData(theme)))
        self._engine = QComboBox()
        self._engine.addItem('Native (OpenCV)', 'native')
        self._engine.addItem('QGIS/GDAL (если доступен)', 'qgis')
        self._engine.setCurrentIndex(max(0, self._engine.findData(str(settings.value('engine_default', 'native')))))
        ai = QPushButton('Подключение ИИ-помощника…')
        ai.clicked.connect(self._ai)
        form = QFormLayout()
        form.addRow('Тема', self._theme)
        form.addRow('Движок по умолчанию', self._engine)
        note = QLabel('Язык интерфейса — русский. Настройки хранятся в профиле пользователя; ключи API в проекты и журналы не попадают.')
        note.setWordWrap(True)
        note.setObjectName('muted')
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(ai)
        lay.addWidget(note)
        lay.addWidget(box)
        self.setMinimumWidth(420)

    def _ai(self) -> None:
        self.assistant_requested = True
        self.accept()

    def theme(self) -> str:
        return str(self._theme.currentData())

    def engine(self) -> str:
        return str(self._engine.currentData())
