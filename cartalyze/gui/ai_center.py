"""AI Center (GUI): профиль и модель, статус соединения, чат, поток текста, остановка, карточки инструментов,
подтверждения изменений, источники чисел (result_id) и предупреждения.

Ключ API не сохраняется в проекте и журнале: системное хранилище (keyring), переменная окружения или память
сеанса. Режим Mock явно помечен и не выдаётся за живую модель; Offline работает без LLM.
"""
from __future__ import annotations

import html
import json

from PySide6.QtCore import QObject, QSettings, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..project import Project
from .workers import TaskThread

PROVIDER_TITLES = {
    'offline': 'Offline — без LLM (правила, инструменты GIS)',
    'mock': 'Mock / Test — тестовый, НЕ живая модель',
    'mistral': 'Cloud · Mistral', 'groq': 'Cloud · Groq', 'openrouter': 'Cloud · OpenRouter',
    'ollama': 'Local · Ollama', 'custom': 'Custom · OpenAI-совместимый',
    'anthropic': 'Cloud · Anthropic (расширение)', 'gemini': 'Cloud · Gemini (расширение)',
}


class _EventBridge(QObject):
    event = Signal(str, object)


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
        self.bridge = _EventBridge()
        self.bridge.event.connect(self._on_event)

        left = QWidget()
        ll = QVBoxLayout(left)
        head = QLabel('ПРОФИЛЬ')
        head.setObjectName('panelhead')
        ll.addWidget(head)
        form = QFormLayout()
        self.provider = QComboBox()
        for k, t in PROVIDER_TITLES.items():
            self.provider.addItem(t, k)
        self.endpoint = QLineEdit()
        self.model = QComboBox()
        self.model.setEditable(True)
        self.key_status = QLabel('')
        self.key_status.setObjectName('muted')
        self.key_status.setWordWrap(True)
        form.addRow('Провайдер', self.provider)
        form.addRow('Адрес API', self.endpoint)
        form.addRow('Модель', self.model)
        form.addRow('Ключ', self.key_status)
        ll.addLayout(form)
        b_key, b_models, b_check = QPushButton('Ключ на сеанс…'), QPushButton('Список моделей'), \
            QPushButton('Проверить соединение')
        b_key.clicked.connect(self.ask_key)
        b_models.clicked.connect(self.load_models)
        b_check.clicked.connect(self.check_connection)
        for b in (b_key, b_models, b_check):
            ll.addWidget(b)
        self.consent = QCheckBox('Разрешаю передавать внешнему API сведения проекта\n(имена слоёв, координаты, результаты)')
        self.consent.toggled.connect(self._consent_changed)
        ll.addWidget(self.consent)
        self.conn = QLabel('Соединение не проверялось')
        self.conn.setObjectName('muted')
        self.conn.setWordWrap(True)
        ll.addWidget(self.conn)
        self.caps = QLabel('')
        self.caps.setObjectName('muted')
        self.caps.setWordWrap(True)
        ll.addWidget(self.caps)
        head2 = QLabel('КАРТОЧКИ ИНСТРУМЕНТОВ')
        head2.setObjectName('panelhead')
        ll.addWidget(head2)
        self.cards = QListWidget()
        ll.addWidget(self.cards, 1)

        right = QWidget()
        rl = QVBoxLayout(right)
        head3 = QLabel('ЧАТ · числа берутся только из инструментов Cartalyze (result_id)')
        head3.setObjectName('panelhead')
        rl.addWidget(head3)
        self.chat = QTextBrowser()
        self.chat.setOpenExternalLinks(False)
        rl.addWidget(self.chat, 1)
        self.warn = QLabel('')
        self.warn.setObjectName('warn')
        self.warn.setWordWrap(True)
        rl.addWidget(self.warn)
        row = QHBoxLayout()
        self.input = QLineEdit()
        self.input.setPlaceholderText('Например: «покажи слои», «качество регистрации», «сравни карты»')
        self.input.returnPressed.connect(self.send)
        self.send_btn = QPushButton('Отправить')
        self.send_btn.setProperty('primary', True)
        self.send_btn.clicked.connect(self.send)
        self.stop_btn = QPushButton('Стоп')
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.stop)
        row.addWidget(self.input, 1)
        row.addWidget(self.send_btn)
        row.addWidget(self.stop_btn)
        rl.addLayout(row)

        split = QSplitter()
        left.setMinimumWidth(300)
        left.setMaximumWidth(400)
        split.addWidget(left)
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
        self._append('system', 'AI Center готов. Режим Offline работает без сети и ключа: он вызывает те же '
                               'инструменты GIS по ключевым словам. Облачные режимы требуют ключ и согласие '
                               'на передачу данных.')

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
        self.conn.setText('Соединение не проверялось')
        try:
            prov = self._provider()
            caps = prov.capabilities()
            self.caps.setText('Возможности: ' + ', '.join(f'{k}={v}' for k, v in caps.items()))
        except Exception as exc:  # noqa: BLE001
            self.caps.setText(f'Профиль: {exc}')

    def _refresh_key_status(self) -> None:
        p = self.provider_key()
        if p in ('offline', 'mock', 'ollama'):
            self.key_status.setText('не требуется' if p != 'ollama' else 'не требуется (локальный сервер)')
            return
        if p in self._session_keys:
            self.key_status.setText('задан на сеанс (в памяти, не сохраняется)')
            return
        from ..ai.providers import resolve_key
        try:
            src = 'найден (переменная окружения или системное хранилище)' if resolve_key(self._profile()) else \
                'НЕ задан — облачный режим недоступен (live validation: BLOCKED)'
        except Exception as exc:  # noqa: BLE001
            src = f'не определён: {exc}'
        self.key_status.setText(src)

    def ask_key(self) -> None:
        p = self.provider_key()
        if p in ('offline', 'mock'):
            return
        key, ok = QInputDialog.getText(self, 'Ключ API', f'Ключ {p} (хранится только в памяти до закрытия программы):',
                                       QLineEdit.EchoMode.Password)
        if ok and key.strip():
            self._session_keys[p] = key.strip()
            self.session = None
            self._refresh_key_status()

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

    # ---- проверки ------------------------------------------------------------------------------
    def _run(self, func, done, label: str) -> None:
        if self.thread is not None and self.thread.isRunning():
            return
        self.thread = TaskThread(lambda token, _p: func(token), self)
        self.thread.succeeded.connect(done)
        self.thread.failed.connect(lambda m: self._finish(f'{label}: {m}', error=True))
        self.thread.cancelled.connect(lambda: self._finish(f'{label}: отменено'))
        self.send_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.thread.start()

    def _finish(self, text: str, error: bool = False) -> None:
        self.send_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        if text:
            self.conn.setText(text)
            if error:
                self._append('error', text)

    def load_models(self) -> None:
        self._save_profile()

        def done(models):
            self._finish(f'Моделей: {len(models)}')
            cur = self.model.currentText()
            self.model.clear()
            self.model.addItems(models or ([cur] if cur else []))
            if not models:
                self.conn.setText('Провайдер не вернул список: укажите модель вручную')
        self._run(lambda _t: self._provider().list_models(), done, 'Список моделей')

    def check_connection(self) -> None:
        self._save_profile()

        def done(info):
            self._finish('Соединение: ' + json.dumps(info, ensure_ascii=False, default=str)[:300])
        self._run(lambda _t: self._provider().validate_connection(), done, 'Проверка соединения')

    # ---- чат -----------------------------------------------------------------------------------
    def set_project(self, project: Project) -> None:
        self.project = project
        self.session = None

    def _session(self):
        if self.session is None:
            from ..ai import AgentSession, ToolContext
            ctx = ToolContext(project=self.project)
            self.session = AgentSession(self._provider(), ctx,
                                        on_event=lambda k, d: self.bridge.event.emit(k, d),
                                        confirm=self.confirm, consent_external=self.consent.isChecked())
        return self.session

    def send(self) -> None:
        text = self.input.text().strip()
        if not text or (self.thread is not None and self.thread.isRunning()):
            return
        self._save_profile()
        try:
            sess = self._session()
        except Exception as exc:  # noqa: BLE001 — неверный профиль показывается, а не роняет окно
            self._append('error', f'Профиль: {exc}')
            return
        if sess.provider.is_external and not sess.consent_external:
            self.warn.setText('Без согласия внешнему API уходит только текст запроса и сводка без координат и путей.')
        self.input.clear()
        self._append('user', text)
        self.warn.setText('')

        def done(answer):
            self._finish('')
            self.project_changed.emit()
        self._run(lambda token: sess.ask(text, token), done, 'Запрос')
        self.log.emit('info', f'AI Center: запрос ({self.provider_key()})')

    def stop(self) -> None:
        if self.thread is not None:
            self.thread.cancel()

    def _on_event(self, kind: str, data: dict) -> None:
        if kind == 'done':
            self._append('assistant', data.get('text', ''), data.get('result_ids'))
        elif kind == 'tool_card':
            st = data.get('status')
            tool = data.get('tool')
            if st == 'started':
                self.cards.addItem(f'▶ {tool} {str(data.get("args"))[:80]}')
            else:
                res = f'result_id={data.get("result_id")}' if data.get('result_id') else (data.get('error') or '')
                self.cards.addItem(f'{"✓" if data.get("ok") else "✗"} {tool} {res}'[:200])
            self.cards.scrollToBottom()
        elif kind == 'warning':
            self.warn.setText(str(data.get('text', ''))[:400])
        elif kind == 'confirm_result':
            self.cards.addItem(('✓ подтверждено: ' if data.get('approved') else '✗ отклонено: ')
                               + str(data.get('message', ''))[:120])
        elif kind == 'error':
            self._append('error', f'{data.get("kind")}: {data.get("text")}')

    def _append(self, who: str, text: str, result_ids=None) -> None:
        names = {'user': 'Вы', 'assistant': 'Помощник', 'system': 'Cartalyze', 'error': 'Ошибка'}
        color = {'error': '#db6268', 'system': '#929ca9'}.get(who, '')
        body = html.escape(str(text)).replace('\n', '<br>')
        src = f'<br><small>Источники чисел: {", ".join(map(html.escape, result_ids))}</small>' if result_ids else ''
        style = f' style="color:{color}"' if color else ''
        self.chat.append(f'<p{style}><b>{names.get(who, who)}:</b> {body}{src}</p>')
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key.Key_Escape:
            self.stop()
        super().keyPressEvent(e)
