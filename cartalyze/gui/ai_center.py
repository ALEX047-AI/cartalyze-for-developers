"""AI Center (GUI): именованные профили, модель, статус соединения, чат с потоковым ответом, остановка,
карточки инструментов, подтверждения изменений, таблица результатов инструментов (result_id), предупреждения
и сохраняемая в проекте история диалога.

Ключ API не сохраняется в проекте, настройках и журнале: системное хранилище (keyring, по флажку), переменная
окружения или память сеанса. Режим Mock явно помечен и не выдаётся за живую модель; Offline работает без LLM.
Запрос выполняется в рабочем потоке; фрагменты ответа приходят в окно сигналами, интерфейс не блокируется.
"""
from __future__ import annotations

import html
import inspect
import json

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..i18n import N_, tr
from ..project import Project
from .layouts import PageScroll, adaptive_form, responsive_row
from .workers import TaskThread

PROVIDER_TITLES = {
    'offline': N_('Offline — без LLM (правила, инструменты GIS)'),
    'mock': N_('Mock / Test — тестовый, НЕ живая модель'),
    'mistral': 'Cloud · Mistral', 'groq': 'Cloud · Groq', 'openrouter': 'Cloud · OpenRouter',
    'ollama': 'Local · Ollama', 'custom': N_('Custom · OpenAI-совместимый'),
    'anthropic': N_('Cloud · Anthropic (расширение)'), 'gemini': N_('Cloud · Gemini (расширение)'),
}
CAPS_TITLES = {'tools': N_('инструменты'), 'stream': N_('потоковый ответ'), 'list_models': N_('список моделей'),
               'live': N_('живая модель'), 'llm': N_('языковая модель')}
MODE_TITLES = {'offline': N_('офлайн'), 'mock': N_('тестовый'), 'cloud': N_('облачный'), 'local': N_('локальный'),
               'custom': N_('произвольный API')}
NO_PROFILE = N_('— без имени —')
PROFILES_KEY = 'ai/profiles'
CURRENT_PROFILE_KEY = 'ai/profile_current'


class _EventBridge(QObject):
    event = Signal(str, object)


def caps_text(caps: dict) -> str:
    parts = []
    if caps.get('mode'):
        parts.append(tr('режим: {mode}', mode=tr(MODE_TITLES.get(str(caps['mode']), str(caps['mode'])))))
    for k, title in CAPS_TITLES.items():
        if k in caps:
            parts.append(tr('{name}: да', name=tr(title)) if caps[k] else tr('{name}: нет', name=tr(title)))
    return tr('Возможности — {items}', items='; '.join(parts))


class AICenter(QWidget):
    log = Signal(str, str)
    project_changed = Signal()

    def __init__(self, project: Project, settings: QSettings, confirm=None) -> None:
        super().__init__()
        self.project = project
        self.settings = settings
        self.confirm = confirm or (lambda _m: False)
        self.session = None
        self.thread: TaskThread | None = None
        self._session_keys: dict[str, str] = {}
        self._history: list = []
        self._applying_profile = False
        self._stream_start: int | None = None
        self._stream_text = ''
        self._turn_done = False
        self._turn_tools: list[dict] = []
        self._use_stream_turn = False
        self._error_shown = False          # ошибка хода уже показана событием сеанса (не дублировать)
        self.bridge = _EventBridge()
        self.bridge.event.connect(self._on_event)

        left = QWidget()
        ll = QVBoxLayout(left)
        head = QLabel(tr('ПРОФИЛЬ'))
        head.setObjectName('panelhead')
        ll.addWidget(head)
        prow = QHBoxLayout()
        self.profile = QComboBox()
        self.profile.setToolTip(tr('Именованные профили хранят провайдера, адрес и модель; ключи в них не хранятся'))
        b_new, b_ren, b_del = QPushButton(tr('Создать…')), QPushButton(tr('Переименовать…')), QPushButton(tr('Удалить'))
        b_new.clicked.connect(self._create_profile_clicked)
        b_ren.clicked.connect(self._rename_profile_clicked)
        b_del.clicked.connect(self._delete_profile_clicked)
        self.b_ren, self.b_del = b_ren, b_del
        prow.addWidget(self.profile, 1)
        ll.addLayout(prow)
        ll.addLayout(responsive_row(b_new, b_ren, b_del))     # при 125–200 % — перенос, а не обрезка
        form = adaptive_form()                               # поле уходит под подпись, если не помещается
        self.provider = QComboBox()
        for k, t in PROVIDER_TITLES.items():
            self.provider.addItem(tr(t), k)
        # длинные названия провайдеров: поле может быть уже текста, полное название — в подсказке
        self.provider.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.provider.setMinimumContentsLength(14)
        self.provider.currentTextChanged.connect(self.provider.setToolTip)
        self.provider.setToolTip(self.provider.currentText())
        self.endpoint = QLineEdit()
        self.model = QComboBox()
        self.model.setEditable(True)
        self.key_status = QLabel('')
        self.key_status.setObjectName('muted')
        self.key_status.setWordWrap(True)
        form.addRow(tr('Провайдер'), self.provider)
        form.addRow(tr('Адрес API'), self.endpoint)
        form.addRow(tr('Модель'), self.model)
        form.addRow(tr('Ключ'), self.key_status)
        ll.addLayout(form)
        self.persist_key = QCheckBox(tr('Сохранить ключ в системном хранилище'))
        self.persist_key.setToolTip(tr('Ключ записывается в хранилище учётных данных ОС (keyring); без флажка — '
                                    'только в памяти до закрытия программы. В проект и настройки ключ не попадает.'))
        ll.addWidget(self.persist_key)
        b_key, b_models, b_check = QPushButton(tr('Ввести ключ…')), QPushButton(tr('Список моделей')), \
            QPushButton(tr('Проверить соединение'))
        b_key.clicked.connect(self.ask_key)
        b_models.clicked.connect(self.load_models)
        b_check.clicked.connect(self.check_connection)
        self.b_key = b_key
        for b in (b_key, b_models, b_check):
            ll.addWidget(b)
        self.consent = QCheckBox(tr('Разрешаю передачу данных внешнему API'))
        self.consent.setToolTip(tr('Внешнему API передаются сведения проекта: имена слоёв, координаты, результаты'))
        self.consent.toggled.connect(self._consent_changed)
        ll.addWidget(self.consent)
        consent_note = QLabel(tr('Передаются сведения проекта: имена слоёв, координаты, результаты.'))
        consent_note.setObjectName('muted')
        consent_note.setWordWrap(True)                       # перенос вместо обрезки на узкой панели
        ll.addWidget(consent_note)
        self.conn = QLabel(tr('Соединение не проверялось'))
        self.conn.setObjectName('muted')
        self.conn.setWordWrap(True)
        ll.addWidget(self.conn)
        self.caps = QLabel('')
        self.caps.setObjectName('muted')
        self.caps.setWordWrap(True)
        ll.addWidget(self.caps)
        head2 = QLabel(tr('КАРТОЧКИ ИНСТРУМЕНТОВ'))
        head2.setObjectName('panelhead')
        ll.addWidget(head2)
        self.cards = QListWidget()
        ll.addWidget(self.cards, 1)

        right = QWidget()
        rl = QVBoxLayout(right)
        head3 = QLabel(tr('ЧАТ · числа берутся только из инструментов Cartalyze (result_id)'))
        head3.setObjectName('panelhead')
        head3.setWordWrap(True)
        rl.addWidget(head3)
        self.chat = QTextBrowser()
        self.chat.setOpenExternalLinks(False)
        rl.addWidget(self.chat, 1)
        self.warn = QLabel('')
        self.warn.setObjectName('warn')
        self.warn.setWordWrap(True)
        rl.addWidget(self.warn)
        self.input = QLineEdit()
        self.input.setPlaceholderText(tr('Например: «покажи слои», «качество регистрации», «сравни карты»'))
        self.input.returnPressed.connect(self.send)
        self.send_btn = QPushButton(tr('Отправить'))
        self.send_btn.setProperty('primary', True)
        self.send_btn.clicked.connect(self.send)
        self.stop_btn = QPushButton(tr('Стоп'))
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        self.clear_btn = QPushButton(tr('Очистить'))
        self.clear_btn.setToolTip(tr('Очистить чат и сохранённую в проекте историю диалога'))
        self.clear_btn.clicked.connect(self.clear_chat)
        rl.addWidget(self.input)
        rl.addLayout(responsive_row(self.send_btn, self.stop_btn, self.clear_btn))

        split = QSplitter()
        left.setMinimumWidth(280)
        # при 125–200 % на 768 строках колонка профиля выше окна: прокрутка, а не сжатие строк формы
        self.left_scroll = PageScroll(left)
        self.left_scroll.setMaximumWidth(400)
        split.addWidget(self.left_scroll)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

        self.provider.currentIndexChanged.connect(self._provider_changed)
        saved = str(self.settings.value('ai/provider', 'offline'))
        idx = self.provider.findData(saved)
        self.provider.setCurrentIndex(idx if idx >= 0 else 0)
        self._provider_changed()
        self._fill_profiles()
        cur = str(self.settings.value(CURRENT_PROFILE_KEY, '') or '')
        if cur and any(p['name'] == cur for p in self.profiles()):
            self.select_profile(cur)
        self.profile.currentIndexChanged.connect(self._profile_combo_changed)
        self._welcome()
        self._load_history()

    def _welcome(self) -> None:
        self._append('system', tr('AI Center готов. Режим Offline работает без сети и ключа: он вызывает те же '
                               'инструменты GIS по ключевым словам. Облачные режимы требуют ключ и согласие '
                               'на передачу данных.'))

    # ---- именованные профили -------------------------------------------------------------------
    def profiles(self) -> list[dict]:
        raw = self.settings.value(PROFILES_KEY, '[]')
        try:
            data = json.loads(raw) if isinstance(raw, str) else list(raw or [])
        except (TypeError, ValueError):
            return []
        return [p for p in data if isinstance(p, dict) and p.get('name')]

    def _store_profiles(self, items: list[dict]) -> None:
        clean = [{k: str(p.get(k, '')) for k in ('name', 'provider', 'endpoint', 'model')} for p in items]
        self.settings.setValue(PROFILES_KEY, json.dumps(clean, ensure_ascii=False))

    def current_profile_name(self) -> str:
        return str(self.profile.currentData() or '')

    def _fill_profiles(self, select: str = '') -> None:
        self.profile.blockSignals(True)
        self.profile.clear()
        self.profile.addItem(tr(NO_PROFILE), '')
        for p in self.profiles():
            self.profile.addItem(f'{p["name"]} · {tr(PROVIDER_TITLES.get(p["provider"], p["provider"])).split(" — ")[0]}',
                                 p['name'])
        self.profile.setCurrentIndex(max(0, self.profile.findData(select)))
        self.profile.blockSignals(False)
        named = bool(select)
        self.b_ren.setEnabled(named)
        self.b_del.setEnabled(named)

    def _fields(self) -> dict:
        return {'provider': self.provider_key(), 'endpoint': self.endpoint.text().strip(),
                'model': self.model.currentText().strip()}

    def create_profile(self, name: str) -> bool:
        name = name.strip()
        if not name or any(p['name'] == name for p in self.profiles()):
            return False
        self._store_profiles(self.profiles() + [{'name': name, **self._fields()}])
        self.settings.setValue(CURRENT_PROFILE_KEY, name)
        self._fill_profiles(name)
        return True

    def rename_profile(self, old: str, new: str) -> bool:
        new = new.strip()
        items = self.profiles()
        if not new or any(p['name'] == new for p in items) or not any(p['name'] == old for p in items):
            return False
        for p in items:
            if p['name'] == old:
                p['name'] = new
        self._store_profiles(items)
        if self.current_profile_name() == old:
            self.settings.setValue(CURRENT_PROFILE_KEY, new)
            self._fill_profiles(new)
        else:
            self._fill_profiles(self.current_profile_name())
        return True

    def delete_profile(self, name: str) -> bool:
        items = self.profiles()
        if not any(p['name'] == name for p in items):
            return False
        self._store_profiles([p for p in items if p['name'] != name])
        if self.current_profile_name() == name:
            self.settings.setValue(CURRENT_PROFILE_KEY, '')
            self._fill_profiles('')
        else:
            self._fill_profiles(self.current_profile_name())
        return True

    def select_profile(self, name: str) -> bool:
        prof = next((p for p in self.profiles() if p['name'] == name), None)
        if prof is None or prof.get('provider') not in PROVIDER_TITLES:
            return False
        self._applying_profile = True
        try:
            self.provider.setCurrentIndex(self.provider.findData(prof['provider']))
            self._provider_changed()
            if prof.get('endpoint') and self.endpoint.isEnabled():
                self.endpoint.setText(prof['endpoint'])
            if prof.get('model'):
                self.model.clear()
                self.model.addItem(prof['model'])
            self.session = None
        finally:
            self._applying_profile = False
        self.settings.setValue(CURRENT_PROFILE_KEY, name)
        self._fill_profiles(name)
        return True

    def _profile_combo_changed(self) -> None:
        name = self.current_profile_name()
        if name:
            self.select_profile(name)
        else:
            self.settings.setValue(CURRENT_PROFILE_KEY, '')
            self._fill_profiles('')

    def _create_profile_clicked(self) -> None:
        name, ok = QInputDialog.getText(self, tr('Новый профиль'), tr('Название профиля (текущие провайдер, адрес и модель):'))
        if ok and not self.create_profile(name):
            QMessageBox.warning(self, tr('Профиль'), tr('Название пустое или уже занято.'))

    def _rename_profile_clicked(self) -> None:
        old = self.current_profile_name()
        if not old:
            return
        new, ok = QInputDialog.getText(self, tr('Переименовать профиль'), tr('Новое название:'), text=old)
        if ok and new.strip() != old and not self.rename_profile(old, new):
            QMessageBox.warning(self, tr('Профиль'), tr('Название пустое или уже занято.'))

    def _delete_profile_clicked(self) -> None:
        name = self.current_profile_name()
        if name and QMessageBox.question(self, tr('Профиль'), tr('Удалить профиль «{name}»? Ключи не затрагиваются.', name=name)) \
                == QMessageBox.StandardButton.Yes:
            self.delete_profile(name)

    # ---- профиль -------------------------------------------------------------------------------
    def provider_key(self) -> str:
        return str(self.provider.currentData())

    def _profile(self):
        from ..ai import default_profile
        p = self.provider_key()
        prof = default_profile(p)
        ep = self.endpoint.text().strip()
        model = self.model.currentText().strip()
        return prof.__class__(**{**prof.to_dict(), 'endpoint': ep if ep else prof.endpoint, 'model': model})

    def _provider_changed(self) -> None:
        from ..ai import PRESETS
        p = self.provider_key()
        pr = PRESETS[p]
        self.endpoint.setText(str(self.settings.value(f'ai/{p}/endpoint', pr['endpoint'])))
        self.endpoint.setEnabled(p not in ('offline', 'mock'))
        self.model.clear()
        m = str(self.settings.value(f'ai/{p}/model', pr['model']))
        if m:
            self.model.addItem(m)
        self.settings.setValue('ai/provider', p)
        self.consent.setChecked(bool(self.settings.value(f'ai/{p}/consent', False, type=bool)))
        self._refresh_key_status()
        self.session = None
        self.conn.setText(tr('Соединение не проверялось'))
        needs_key = p not in ('offline', 'mock', 'ollama')
        self.b_key.setEnabled(needs_key)
        self.persist_key.setEnabled(needs_key)
        if not self._applying_profile and hasattr(self, 'profile') and self.current_profile_name():
            prof = next((x for x in self.profiles() if x['name'] == self.current_profile_name()), None)
            if prof is not None and prof.get('provider') != p:
                self.settings.setValue(CURRENT_PROFILE_KEY, '')
                self._fill_profiles('')
        try:
            prov = self._provider()
            self.caps.setText(caps_text(prov.capabilities()))
        except Exception as exc:  # noqa: BLE001
            self.caps.setText(tr('Профиль: {exc}', exc=exc))

    def _refresh_key_status(self) -> None:
        p = self.provider_key()
        if p in ('offline', 'mock', 'ollama'):
            self.key_status.setText(tr('не требуется') if p != 'ollama' else tr('не требуется (локальный сервер)'))
            return
        if p in self._session_keys:
            self.key_status.setText(tr('задан на сеанс (в памяти, не сохраняется)'))
            return
        from ..ai.providers import resolve_key
        from ..assistant import keystore
        try:
            if resolve_key(self._profile()):
                src = keystore.key_source(p)
                src = {'environment': tr('найден (переменная окружения)'), 'keyring': tr('найден (системное хранилище)'),
                       'session': tr('задан на сеанс (в памяти, не сохраняется)')}.get(
                    src, tr('найден (переменная окружения или системное хранилище)'))
            else:
                src = tr('не задан — облачный режим недоступен, пока не введён ключ. Проверка с реальным ключом ' \
                      'не выполнялась')
        except Exception as exc:  # noqa: BLE001
            src = tr('не определён: {exc}', exc=exc)
        self.key_status.setText(src)

    def set_api_key(self, key: str, persist: bool | None = None) -> str:
        """Задать ключ текущего провайдера. persist — в системное хранилище (keyring), иначе в память сеанса.
        Возвращает 'keyring' или 'session'. Ключ не пишется в проект, настройки и журнал."""
        p = self.provider_key()
        key = key.strip()
        if p in ('offline', 'mock') or not key:
            return ''
        persist = self.persist_key.isChecked() if persist is None else persist
        where = 'session'
        if persist:
            from ..assistant import keystore
            where = keystore.set_key(key, True, p)
        if where == 'keyring':
            self._session_keys.pop(p, None)
        else:
            self._session_keys[p] = key
        self.session = None
        self._refresh_key_status()
        if persist and where != 'keyring':
            self.key_status.setText(tr('Системное хранилище недоступно: ключ задан только на сеанс (в памяти)'))
        self.log.emit('info', tr('AI Center: ключ {provider} задан ({place})', provider=p,
                                   place=tr('системное хранилище') if where == 'keyring' else tr('сеанс')))
        return where

    def ask_key(self) -> None:
        p = self.provider_key()
        if p in ('offline', 'mock'):
            return
        where = (tr('в системном хранилище') if self.persist_key.isChecked()
                 else tr('только в памяти до закрытия программы'))
        key, ok = QInputDialog.getText(self, tr('Ключ API'), tr('Ключ {provider} (будет храниться {place}):', provider=p, place=where),
                                       QLineEdit.EchoMode.Password)
        if ok and key.strip():
            try:
                self.set_api_key(key)
            except Exception as exc:  # noqa: BLE001 — ошибка хранилища показывается без текста ключа
                QMessageBox.warning(self, tr('Ключ API'), tr('Ключ не сохранён: {error}', error=type(exc).__name__))

    def _consent_changed(self, on: bool) -> None:
        self.settings.setValue(f'ai/{self.provider_key()}/consent', bool(on))
        if self.session is not None:
            self.session.consent_external = bool(on)

    def _provider(self):
        from ..ai import create_provider
        return create_provider(self._profile(), self._session_keys.get(self.provider_key()))

    def _save_profile(self) -> None:
        p = self.provider_key()
        self.settings.setValue(f'ai/{p}/endpoint', self.endpoint.text().strip())
        self.settings.setValue(f'ai/{p}/model', self.model.currentText().strip())
        name = self.current_profile_name()
        if name:
            items = self.profiles()
            for it in items:
                if it['name'] == name:
                    it.update(self._fields())
            self._store_profiles(items)

    # ---- проверки ------------------------------------------------------------------------------
    def _run(self, func, done, label: str) -> None:
        if self.thread is not None and self.thread.isRunning():
            return
        self._error_shown = False
        self.thread = TaskThread(lambda token, _p: func(token), self)
        self.thread.succeeded.connect(done)
        self.thread.failed.connect(lambda m: self._finish(f'{label}: {m}', error=True))
        self.thread.cancelled.connect(lambda: self._finish(tr('{label}: отменено', label=label)))
        self.send_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.thread.start()

    def _finish(self, text: str, error: bool = False) -> None:
        self.send_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        if self._stream_start is not None and not self._turn_done:
            self._end_stream(self._stream_text + (tr('\n[ответ прерван]') if self._stream_text else ''), [])
        if text:
            self.conn.setText(text)
            if error and not self._error_shown:
                self._append('error', text)
        self._error_shown = False

    def load_models(self) -> None:
        self._save_profile()

        def done(models):
            self._finish(tr('Моделей: {n}', n=len(models)))
            cur = self.model.currentText()
            self.model.clear()
            self.model.addItems(models or ([cur] if cur else []))
            if not models:
                self.conn.setText(tr('Провайдер не вернул список: укажите модель вручную'))
        self._run(lambda _t: self._provider().list_models(), done, tr('Список моделей'))

    def check_connection(self) -> None:
        self._save_profile()

        def done(info):
            self._finish(tr('Соединение: {info}', info=json.dumps(info, ensure_ascii=False, default=str)[:300]))
        self._run(lambda _t: self._provider().validate_connection(), done, tr('Проверка соединения'))

    # ---- история -------------------------------------------------------------------------------
    def set_project(self, project: Project) -> None:
        self.project = project
        self.session = None
        self.chat.clear()
        self.cards.clear()
        self.warn.setText('')
        self._welcome()
        self._load_history()

    def _load_history(self) -> None:
        from ..ai import agent as agent_mod
        self._history = []
        if not hasattr(agent_mod, 'load_history'):
            return
        try:
            self._history = list(agent_mod.load_history(self.project) or [])
        except Exception as exc:  # noqa: BLE001 — повреждённая история не ломает AI Center
            self._append('error', tr('История диалога не загружена: {exc}', exc=exc))
            return
        shown = [m for m in self._history if isinstance(m, dict) and m.get('role') in ('user', 'assistant')
                 and (m.get('content') or m.get('text'))]
        if shown:
            self._append('system', tr('Восстановлена история диалога проекта: {n} сообщений.', n=len(shown)))
            for m in shown:
                self._append(m['role'], m.get('content') or m.get('text'))

    def _save_history(self) -> None:
        from ..ai import agent as agent_mod
        if self.session is None or not hasattr(agent_mod, 'save_history'):
            return
        try:
            agent_mod.save_history(self.project, self.session)
            if hasattr(self.session, 'history_to_list'):
                self._history = self.session.history_to_list()
        except Exception as exc:  # noqa: BLE001
            self.log.emit('warn', tr('AI Center: история не сохранена ({exc})', exc=exc))

    def clear_chat(self) -> None:
        """Очистить чат, карточки и историю диалога (в сеансе и в проекте)."""
        if self.thread is not None and self.thread.isRunning():
            return
        self.chat.clear()
        self.cards.clear()
        self.warn.setText('')
        self._history = []
        self._stream_start = None
        if self.session is not None:
            self.session.history.clear()
            self.session.transcript.clear()
        extra = getattr(self.project, 'extra', None)
        if isinstance(extra, dict) and 'ai_history' in extra:
            from ..ai import agent as agent_mod
            if self.session is not None and hasattr(agent_mod, 'save_history'):
                self._save_history()
            else:
                extra.pop('ai_history', None)
                self.project.dirty = True
            self.project_changed.emit()
        self._append('system', tr('Чат очищен.'))

    # ---- чат -----------------------------------------------------------------------------------
    def _session(self):
        if self.session is None:
            from ..ai import AgentSession, ToolContext
            ctx = ToolContext(project=self.project)
            self.session = AgentSession(self._provider(), ctx,
                                        on_event=lambda k, d: self.bridge.event.emit(k, d),
                                        confirm=self.confirm, consent_external=self.consent.isChecked())
            if self._history and hasattr(self.session, 'load_history'):
                try:
                    self.session.load_history(self._history)
                except Exception:  # noqa: BLE001
                    pass
        return self.session

    def send(self) -> None:
        text = self.input.text().strip()
        if not text or (self.thread is not None and self.thread.isRunning()):
            return
        self._save_profile()
        try:
            sess = self._session()
        except Exception as exc:  # noqa: BLE001 — неверный профиль показывается, а не роняет окно
            self._append('error', tr('Профиль: {exc}', exc=exc))
            return
        if sess.provider.is_external and not sess.consent_external:
            self.warn.setText(tr('Без согласия внешнему API уходит только текст запроса и сводка без координат и путей.'))
        self.input.clear()
        self._append('user', text)
        self.warn.setText('')
        self._turn_done = False
        self._turn_tools = []
        self._stream_start = None
        self._stream_text = ''
        stream_turn = getattr(sess, 'stream_turn', None)
        self._use_stream_turn = callable(stream_turn)

        def on_chunk(piece: str) -> None:            # рабочий поток -> сигнал в GUI-поток
            self.bridge.event.emit('chunk', {'text': piece})

        if self._use_stream_turn:
            takes_cancel = 'cancel' in inspect.signature(stream_turn).parameters

            def work(token):
                return stream_turn(text, on_chunk, token) if takes_cancel else stream_turn(text, on_chunk)
        else:
            def work(token):
                return sess.ask(text, token)

        def done(answer):
            if not self._turn_done:
                self._end_stream(str(answer if not isinstance(answer, dict) else answer.get('text', '')),
                                 [], answer if isinstance(answer, dict) else None)
            self._finish('')
            self._save_history()
            self.project_changed.emit()
        self._run(work, done, tr('Запрос'))
        self.log.emit('info', tr('AI Center: запрос ({provider})', provider=self.provider_key()))

    def stop(self) -> None:
        if self.thread is not None:
            self.thread.cancel()

    def _on_event(self, kind: str, data: dict) -> None:
        if kind == 'chunk':
            if not self._turn_done:
                self._stream_chunk(str(data.get('text', '')))
        elif kind == 'text_delta':
            if not self._use_stream_turn and not self._turn_done:
                self._stream_chunk(str(data.get('text', '')))
        elif kind == 'done':
            self._end_stream(data.get('text', ''), data.get('result_ids'), data)
        elif kind == 'tool_card':
            st = data.get('status')
            tool = data.get('tool')
            if st == 'started':
                self.cards.addItem(f'▶ {tool} {str(data.get("args"))[:80]}')
            else:
                self._turn_tools.append({'tool': tool, 'ok': bool(data.get('ok')),
                                         'result_id': data.get('result_id'), 'error': data.get('error')})
                res = f'result_id={data.get("result_id")}' if data.get('result_id') else (data.get('error') or '')
                self.cards.addItem(f'{"✓" if data.get("ok") else "✗"} {tool} {res}'[:200])
            self.cards.scrollToBottom()
        elif kind == 'warning':
            self.warn.setText(str(data.get('text', ''))[:400])
        elif kind == 'confirm_result':
            message = str(data.get('message', ''))[:120]
            self.cards.addItem(tr('✓ подтверждено: {message}', message=message) if data.get('approved')
                               else tr('✗ отклонено: {message}', message=message))
        elif kind == 'error':
            self._error_shown = True
            self._append('error', f'{data.get("kind")}: {data.get("text")}')

    # ---- отображение ---------------------------------------------------------------------------
    @staticmethod
    def _who_html(who: str) -> tuple[str, str]:
        names = {'user': tr('Вы'), 'assistant': tr('Помощник'), 'system': 'Cartalyze', 'error': tr('Ошибка')}
        color = {'error': '#db6268', 'system': '#929ca9'}.get(who, '')
        return names.get(who, who), (f' style="color:{color}"' if color else '')

    def _message_html(self, who: str, text: str, result_ids=None, tools=None) -> str:
        name, style = self._who_html(who)
        body = html.escape(str(text)).replace('\n', '<br>')
        src = '<br><small>' + tr('Источники чисел: {ids}', ids=', '.join(map(html.escape, map(str, result_ids)))) + '</small>' \
            if result_ids else ''
        return f'<p{style}><b>{name}:</b> {body}{src}</p>' + (self._tools_table(tools) if tools else '')

    @staticmethod
    def _tools_table(rows: list[dict]) -> str:
        cells = ''.join(
            f'<tr><td>{html.escape(str(r.get("tool") or ""))}</td>'
            f'<td>{tr("готово") if r.get("ok") else tr("ошибка")}</td>'
            f'<td>{html.escape(str(r.get("result_id") or "—"))}</td>'
            f'<td>{html.escape(str(r.get("error") or ""))[:160]}</td></tr>' for r in rows)
        return ('<table border="1" cellspacing="0" cellpadding="3">'
                f'<tr><th>{tr("Инструмент")}</th><th>{tr("Статус")}</th><th>result_id</th><th>{tr("Ошибка")}</th></tr>'
                f'{cells}</table>')

    def _structured_rows(self, result_ids, data: dict | None) -> list[dict]:
        rows = list(self._turn_tools)
        if isinstance(data, dict):
            for r in data.get('tool_results') or []:
                if isinstance(r, dict):
                    rows.append({'tool': r.get('tool') or r.get('name'), 'ok': r.get('ok', True),
                                 'result_id': r.get('result_id'), 'error': r.get('error')})
        known = {r.get('result_id') for r in rows}
        rows += [{'tool': '', 'ok': True, 'result_id': rid, 'error': ''} for rid in result_ids or []
                 if rid not in known]
        return rows

    def _stream_chunk(self, piece: str) -> None:
        if not piece:
            return
        doc = self.chat.document()
        if self._stream_start is None:
            self.chat.append('')
            self._stream_start = doc.lastBlock().position()
            self._stream_text = ''
        self._stream_text += piece
        self._replace_stream(self._message_html('assistant', self._stream_text + ' ▌'))

    def _replace_stream(self, html_text: str) -> None:
        cur = QTextCursor(self.chat.document())
        cur.setPosition(self._stream_start)
        cur.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        cur.removeSelectedText()
        cur.insertHtml(html_text)
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    def _end_stream(self, text: str, result_ids=None, data: dict | None = None) -> None:
        """Завершить ответ: текст, источники чисел и таблица результатов инструментов."""
        self._turn_done = True
        rows = self._structured_rows(result_ids, data)
        final = self._message_html('assistant', text or self._stream_text, result_ids, rows)
        if self._stream_start is not None:
            self._replace_stream(final)
        else:
            self.chat.append(final)
            self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())
        self._stream_start = None
        self._stream_text = ''

    def _append(self, who: str, text: str, result_ids=None) -> None:
        self.chat.append(self._message_html(who, text, result_ids))
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.stop()
        super().keyPressEvent(e)
