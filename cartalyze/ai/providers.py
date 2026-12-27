"""Провайдеры AI Center: единый интерфейс поверх разных HTTP-протоколов (только стандартная библиотека).

Интерфейс ``Provider``: ``list_models``, ``validate_connection``, ``chat``, ``stream``, ``capabilities``.
``chat`` возвращает сообщение в форме OpenAI (``{'role': 'assistant', 'content': str, 'tool_calls': [...]}``)
независимо от протокола; адаптеры Anthropic/Gemini/Ollama переводят форматы в обе стороны.

Безопасность: ключ берётся из переменной окружения, системного keyring или памяти сеанса
(``cartalyze.assistant.keystore``) и не попадает в профиль, repr, журнал и сообщения об ошибках.
Редиректы отключены: заголовок авторизации не может уйти на другой origin. Повторы (ограниченные, с backoff)
выполняются только для 429/5xx/тайм-аута и только для запросов, не меняющих состояние и не начавших поток.

Режимы: cloud (Mistral, Groq, OpenRouter, Anthropic, Gemini), local (Ollama), custom (OpenAI-совместимый),
offline (детерминированный разбор команд, без LLM) и mock (тестовые сценарии, явно помечены).
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from dataclasses import replace
from urllib.parse import quote, urlparse

from ..assistant import keystore
from ..contracts import ProviderProfile
from ..i18n import N_, tr
from ..tasks import Cancelled, CancelToken

MODES = ('cloud', 'local', 'custom', 'offline', 'mock')
USER_AGENT = 'Cartalyze-AI-Center'


class AIError(RuntimeError):
    """Ошибка провайдера; ``kind`` — машинная категория для UI и тестов."""

    KINDS = ('auth', 'forbidden', 'billing', 'rate_limit', 'not_found', 'server', 'http', 'timeout', 'network',
             'protocol', 'bad_json', 'stream_broken', 'cancelled', 'redirect', 'config', 'no_key', 'unsupported',
             'schema')

    def __init__(self, kind: str, message: str, status: int | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.kind = kind
        self.status = status
        self.retry_after = retry_after


_STATUS_KIND = {401: 'auth', 403: 'forbidden', 402: 'billing', 404: 'not_found', 429: 'rate_limit'}
_STATUS_TEXT = {400: N_('Некорректный запрос (400)'), 401: N_('Ключ API отклонён (401)'),
                402: N_('Нет оплаченного тарифа/бюджета для ключа (402)'),
                403: N_('Доступ к модели или ресурсу запрещён (403)'),
                404: N_('Модель или адрес API не найдены (404): проверьте имя модели и адрес'),
                408: N_('Сервер прервал запрос по тайм-ауту (408)'),
                429: N_('Превышен лимит запросов (429)'),
                503: N_('Модель или сервис временно недоступны (503)'),
                529: N_('Сервис перегружен (529)')}
RETRYABLE = {'rate_limit', 'server', 'timeout'}
MAX_DETAIL_CHARS = 200
_KEY_HINTS = ('API_KEY_INVALID', 'API key not valid', 'invalid_api_key', 'Incorrect API key', 'authentication_error')


def scrub(text: str, secrets: tuple = ()) -> str:
    """Убрать из текста ключ сеанса и строки, похожие на ключи/токены (для сообщений об ошибках)."""
    from .agent import redact_secrets  # отложенный импорт: agent импортирует providers
    return redact_secrets(str(text), tuple(s for s in secrets if s))


def status_error(code: int, provider: str, detail: str = '', secrets: tuple = (),
                 retry_after: float | None = None) -> AIError:
    """Классифицировать HTTP-статус. ``detail`` — сообщение сервера (очищается от ключей и обрезается)."""
    if 300 <= code < 400:
        return AIError('redirect', tr('{provider}: сервер вернул перенаправление ({code}); перенаправления отключены, '
                                      'авторизация не пересылается', provider=provider, code=code), code)
    kind = _STATUS_KIND.get(code, 'server' if code >= 500 else 'http')
    if code == 408:
        kind = 'timeout'
    if code in _STATUS_TEXT:
        text = tr(_STATUS_TEXT[code])
    else:
        text = tr('Ошибка сервера (HTTP {code})', code=code) if code >= 500 else f'HTTP {code}'
    if code == 400 and any(h.lower() in detail.lower() for h in _KEY_HINTS):
        kind, text = 'auth', tr('Ключ API отклонён (400: ключ недействителен)')     # так отвечает Gemini
    msg = f'{provider}: {text}'
    if kind == 'rate_limit' and retry_after:
        msg += tr('; повторите через {s:g} с', s=retry_after)
    detail = scrub(' '.join(str(detail).split()), secrets)[:MAX_DETAIL_CHARS]
    if detail:
        msg += tr('. Ответ сервера: «{detail}»', detail=detail)
    return AIError(kind, msg, code, retry_after)


def _error_detail(exc: urllib.error.HTTPError) -> str:
    """Текст ошибки из тела ответа (форматы OpenAI, Anthropic, Gemini, Ollama); не более 4 КБ."""
    try:
        raw = exc.read(4096) or b''
    except Exception:  # noqa: BLE001
        raw = b''
    text = raw.decode('utf-8', errors='replace')
    try:
        obj = json.loads(text)
    except ValueError:
        return '' if '<' in text[:50] else text.strip()          # HTML-страницу ошибки не показываем
    err = obj.get('error', obj) if isinstance(obj, dict) else obj
    if isinstance(err, str):
        return err
    if isinstance(err, dict):
        parts = [str(err.get(k)) for k in ('message', 'status', 'type', 'code') if err.get(k)]
        details = err.get('details')
        if isinstance(details, list):
            parts += [str(d.get('reason')) for d in details if isinstance(d, dict) and d.get('reason')]
        return ' | '.join(parts)
    return ''


def _retry_after(exc: urllib.error.HTTPError) -> float | None:
    try:
        v = float(exc.headers.get('Retry-After', ''))
    except (TypeError, ValueError, AttributeError):
        return None
    return v if v >= 0 else None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None                     # urllib превратит 3xx в HTTPError: обрабатываем как ошибку


# --------------------------------------------------------------------------- отмена на уровне сокета
_LOCAL = threading.local()


class _CancelWatch:
    """Наблюдатель отмены одного HTTP-запроса.

    При ``CancelToken.cancel()`` сокет запроса закрывается на уровне ОС (shutdown + closesocket): блокирующие
    connect/recv в рабочем потоке прерываются сразу, а не по тайм-ауту. ``HTTPResponse.close()`` из другого
    потока для этого не годится — он ждёт блокировку буфера, занятую читающим потоком.
    """

    POLL = 0.03

    def __init__(self, cancel: CancelToken | None):
        self.cancel = cancel
        self.sock: socket.socket | None = None
        self.fired = False
        self._lock = threading.Lock()
        self._done = threading.Event()
        self.thread: threading.Thread | None = None
        if cancel is not None:
            self.thread = threading.Thread(target=self._run, name='cartalyze-ai-cancel', daemon=True)
            self.thread.start()

    def attach(self, sock: socket.socket) -> None:
        with self._lock:
            self.sock = sock
            if self.fired:
                self._abort()

    def _abort(self) -> None:
        sock = self.sock
        if sock is None:
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)          # будит recv/poll (Linux, macOS)
        except OSError:
            pass
        try:
            fd = sock.detach()                       # закрыть дескриптор: прерывает select/connect (Windows)
            if fd is not None and fd >= 0:
                socket.close(fd)
        except OSError:
            pass

    def _run(self) -> None:
        while not self._done.wait(self.POLL):
            if self.cancel is not None and self.cancel.cancelled:
                with self._lock:
                    self.fired = True
                    self._abort()
                return

    def stop(self) -> None:
        self._done.set()
        t = self.thread
        if t is not None and t is not threading.current_thread():
            t.join(1.0)


def _tracked_create_connection(address, timeout=socket._GLOBAL_DEFAULT_TIMEOUT, source_address=None, *_a, **_k):
    """Как ``socket.create_connection``, но сокет регистрируется у наблюдателя отмены до connect()."""
    watch = getattr(_LOCAL, 'watch', None)
    host, port = address[0], address[1]
    err: OSError | None = None
    for af, st, proto, _cn, sa in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
        sock = socket.socket(af, st, proto)
        try:
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            if watch is not None:
                watch.attach(sock)
            sock.connect(sa)
            return sock
        except OSError as exc:
            err = exc
            try:
                sock.close()
            except OSError:
                pass
            if watch is not None and watch.fired:
                raise
    raise err if err is not None else OSError(tr('getaddrinfo вернул пустой список'))


class _TrackedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._create_connection = _tracked_create_connection


class _TrackedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._create_connection = _tracked_create_connection

    def connect(self):
        super().connect()
        watch = getattr(_LOCAL, 'watch', None)
        if watch is not None:
            watch.attach(self.sock)                  # после TLS-рукопожатия — обёрнутый сокет


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_TrackedHTTPConnection, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_TrackedHTTPSConnection, req, context=self._context)


_OPENER = urllib.request.build_opener(_NoRedirect(), _HTTPHandler(), _HTTPSHandler())


# --------------------------------------------------------------------------- ключи и профиль
def resolve_key(profile: ProviderProfile) -> str | None:
    """``key_ref``: 'env:ИМЯ' — переменная окружения; иначе имя записи keystore (по умолчанию provider)."""
    ref = (profile.key_ref or '').strip()
    if ref.startswith('env:'):
        return os.environ.get(ref[4:]) or None
    return keystore.get_key(ref or profile.provider)


def safe_profile_dict(profile: ProviderProfile) -> dict:
    """Профиль для сохранения/показа: только ссылка на ключ, никогда не значение."""
    return profile.to_dict()


def validate_endpoint(endpoint: str) -> None:
    u = urlparse(endpoint)
    local = u.hostname in ('localhost', '127.0.0.1', '::1')
    if u.scheme not in ('http', 'https') or not u.hostname:
        raise AIError('config', tr('Адрес провайдера должен быть URL http(s)'))
    if u.scheme == 'http' and not local:
        raise AIError('config', tr('Незашифрованный http разрешён только для localhost'))
    if u.username or u.password or u.query or u.fragment:
        raise AIError('config', tr('Адрес провайдера не должен содержать учётных данных, query и fragment'))


def is_local_endpoint(endpoint: str) -> bool:
    return urlparse(endpoint).hostname in ('localhost', '127.0.0.1', '::1')


# --------------------------------------------------------------------------- HTTP
_HTTP_BROKEN = (OSError, ValueError, AttributeError, http.client.HTTPException)


class _Response:
    """Ответ с наблюдателем отмены: при CancelToken.cancel() сокет закрывается и чтение прерывается сразу."""

    def __init__(self, resp, cancel: CancelToken | None, watch: _CancelWatch | None = None,
                 timeout: float = 0.0, provider: str = ''):
        self.resp = resp
        self.cancel = cancel
        self.watch = watch if watch is not None else _CancelWatch(cancel)
        self.timeout = timeout
        self.provider = provider

    def _cancelled(self) -> bool:
        return self.cancel is not None and self.cancel.cancelled

    def _prefix(self) -> str:
        return f'{self.provider}: ' if self.provider else ''

    def lines(self) -> Iterator[str]:
        try:
            while True:
                if self._cancelled():
                    raise Cancelled(tr('Запрос к модели отменён'))
                raw = self.resp.readline()
                if not raw:
                    if self._cancelled():
                        raise Cancelled(tr('Запрос к модели отменён'))
                    return
                yield raw.decode('utf-8', errors='replace').rstrip('\r\n')
        except Cancelled:
            raise
        except _HTTP_BROKEN as exc:
            if self._cancelled():
                raise Cancelled(tr('Запрос к модели отменён')) from None
            if isinstance(exc, TimeoutError | socket.timeout):
                raise AIError('timeout', self._prefix() + tr('поток ответа остановился: нет данных дольше {s:g} с',
                                                             s=self.timeout)) from None
            raise AIError('stream_broken', self._prefix() + tr('поток ответа прерван')) from None

    def read_json(self):
        try:
            data = self.resp.read()
        except _HTTP_BROKEN as exc:
            if self._cancelled():
                raise Cancelled(tr('Запрос к модели отменён')) from None
            if isinstance(exc, TimeoutError | socket.timeout):
                raise AIError('timeout', self._prefix() + tr('превышено время ожидания ответа ({s:g} с)',
                                                             s=self.timeout)) from None
            raise AIError('network', self._prefix() + tr('соединение прервано при чтении ответа')) from None
        if self._cancelled():
            raise Cancelled(tr('Запрос к модели отменён'))
        try:
            return json.loads(data.decode('utf-8'))
        except (ValueError, UnicodeDecodeError):
            raise AIError('bad_json', self._prefix() + tr('сервер вернул некорректный JSON')) from None

    def close(self) -> None:
        self.watch.stop()
        try:
            self.resp.close()
        except Exception:  # noqa: BLE001
            pass


class Provider:
    """Базовый провайдер. Подклассы задают протокол; общая часть — HTTP, ошибки, повторы, отмена."""

    name = 'base'
    mode = 'cloud'
    needs_key = True
    max_retries = 2
    backoff = 0.5
    max_retry_after = 10.0          # Retry-After больше этого — без повтора, сразу ошибка

    def __init__(self, profile: ProviderProfile, api_key: str | None = None):
        if profile.endpoint:
            validate_endpoint(profile.endpoint)
        if not 0 < float(profile.timeout) <= 600:
            raise AIError('config', tr('Тайм-аут: от 0 до 600 с'))
        self.profile = profile
        self._session_key = api_key       # только память сеанса
        self.calls = 0

    def __repr__(self) -> str:            # без ключа
        return f'{type(self).__name__}(provider={self.profile.provider!r}, model={self.profile.model!r})'

    # --- внешние сведения
    @property
    def is_external(self) -> bool:
        """Данные уходят за пределы компьютера (нужно согласие пользователя)."""
        return self.mode in ('cloud', 'custom') and not is_local_endpoint(self.profile.endpoint)

    def capabilities(self) -> dict:
        return {'tools': True, 'stream': True, 'list_models': True, 'mode': self.mode, 'live': True}

    # --- ключ и заголовки
    def _key(self) -> str | None:
        return self._session_key or resolve_key(self.profile)

    def _auth_headers(self, key: str) -> dict:
        return {'Authorization': f'Bearer {key}'}

    def _headers(self) -> dict:
        h = {'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': USER_AGENT}
        key = self._key()
        if key:
            h.update(self._auth_headers(key))
        elif self.needs_key:
            raise AIError('no_key', tr('{name}: ключ API не задан. AI-помощник отключён, GIS-функции работают', name=self.name))
        return h

    def _url(self, path: str) -> str:
        return self.profile.endpoint.rstrip('/') + path

    def _sleep(self, wait: float, cancel: CancelToken | None) -> None:
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if cancel is not None and cancel.cancelled:
                raise Cancelled(tr('Запрос к модели отменён'))
            time.sleep(min(0.05, wait))

    def _open(self, url: str, payload: dict | None, cancel: CancelToken | None, retry: bool,
              method: str | None = None) -> _Response:
        if cancel is not None and cancel.cancelled:
            raise Cancelled(tr('Запрос к модели отменён'))
        if payload is not None and not self.profile.model:
            raise AIError('config', tr('Модель не выбрана: выберите из списка или введите имя вручную'))
        headers = self._headers()
        secrets = (self._key() or '',)
        timeout = float(self.profile.timeout)
        data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8')
        attempts = 1 + (self.max_retries if retry else 0)
        last: AIError | None = None
        for n in range(attempts):
            if n:
                wait = self.backoff * (2 ** (n - 1))
                if last is not None and last.retry_after:
                    wait = max(wait, last.retry_after)
                self._sleep(wait, cancel)
            req = urllib.request.Request(url, data=data, headers=headers,
                                         method=method or ('GET' if data is None else 'POST'))
            self.calls += 1
            watch = _CancelWatch(cancel)
            _LOCAL.watch = watch
            try:
                resp = _OPENER.open(req, timeout=timeout)  # noqa: S310 (схема проверена)
            except urllib.error.HTTPError as exc:
                watch.stop()
                if cancel is not None and cancel.cancelled:
                    raise Cancelled(tr('Запрос к модели отменён')) from None
                last = status_error(exc.code, self.name, _error_detail(exc), secrets, _retry_after(exc))
                try:
                    exc.close()
                except Exception:  # noqa: BLE001
                    pass
            except (OSError, http.client.HTTPException, ValueError) as exc:
                watch.stop()
                if cancel is not None and cancel.cancelled:
                    raise Cancelled(tr('Запрос к модели отменён')) from None
                reason = exc.reason if isinstance(exc, urllib.error.URLError) else None
                if isinstance(reason, TimeoutError | socket.timeout):
                    last = AIError('timeout', tr('{name}: не удалось подключиться к серверу за {s:g} с', name=self.name, s=timeout))
                elif isinstance(exc, TimeoutError | socket.timeout):
                    last = AIError('timeout', tr('{name}: сервер не ответил за {s:g} с', name=self.name, s=timeout))
                elif isinstance(exc, urllib.error.URLError):
                    raise AIError('network', tr('{name}: сервис недоступен (нет сети или адрес неверен). '
                                                'Ручные функции Cartalyze работают', name=self.name)) from None
                elif isinstance(exc, http.client.HTTPException | ValueError):
                    raise AIError('protocol', tr('{name}: сервер вернул некорректный HTTP-ответ', name=self.name)) from None
                else:
                    raise AIError('network', tr('{name}: соединение разорвано или не установлено', name=self.name)) from None
            else:
                return _Response(resp, cancel, watch, timeout, self.name)
            finally:
                _LOCAL.watch = None
            if last.kind not in RETRYABLE:
                raise last
            if last.retry_after is not None and last.retry_after > self.max_retry_after:
                raise last                           # сервер просит ждать дольше разумного: не висим
        assert last is not None
        raise last

    def _json(self, url: str, payload: dict | None, cancel: CancelToken | None, retry: bool = True):
        r = self._open(url, payload, cancel, retry)
        try:
            return r.read_json()
        finally:
            r.close()

    # --- интерфейс
    def list_models(self) -> list[str]:
        raise AIError('unsupported', tr('{name}: список моделей не поддерживается', name=self.name))

    def validate_connection(self) -> dict:
        """Проверка без платного запроса генерации: список моделей и наличие выбранной."""
        try:
            models = self.list_models()
        except AIError as exc:
            if exc.kind == 'unsupported':
                return {'reachable': None, 'model': self.profile.model, 'model_listed': None,
                        'note': tr('Провайдер не даёт список моделей; модель задаётся вручную')}
            raise
        return {'reachable': True, 'model': self.profile.model, 'model_listed': self.profile.model in models,
                'models': models[:200]}

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             cancel: CancelToken | None = None) -> dict:
        raise NotImplementedError

    def stream(self, messages: list[dict], cancel: CancelToken | None = None) -> Iterator[str]:
        raise NotImplementedError


# --------------------------------------------------------------------------- OpenAI-совместимые
def _parse_sse(lines: Iterator[str]) -> Iterator[tuple[str, str]]:
    """Разбор SSE: (event, data). Пустая строка завершает событие."""
    event, data = '', []
    for line in lines:
        if not line:
            if data:
                yield event, '\n'.join(data)
            event, data = '', []
            continue
        if line.startswith(':'):
            continue
        field, _, value = line.partition(':')
        value = value[1:] if value.startswith(' ') else value
        if field == 'event':
            event = value
        elif field == 'data':
            data.append(value)
    if data:
        yield event, '\n'.join(data)


def _as_dict(obj, provider: str) -> dict:
    if not isinstance(obj, dict):
        raise AIError('bad_json', tr('{provider}: неожиданный формат ответа (ожидался объект JSON)', provider=provider))
    return obj


def _args_dict(args) -> dict:
    """Аргументы вызова как объект (для протоколов, где они передаются объектом). Некорректный JSON из истории
    (например, от другого провайдера) не ломает следующий запрос: передаётся пустой объект."""
    if isinstance(args, dict):
        return args
    try:
        val = json.loads(args or '{}')
    except (TypeError, ValueError):
        return {}
    return val if isinstance(val, dict) else {}


def _loads(text: str):
    try:
        return json.loads(text)
    except ValueError:
        raise AIError('bad_json', tr('Фрагмент потока содержит некорректный JSON')) from None


class OpenAICompatibleProvider(Provider):
    name = 'custom'
    mode = 'custom'
    needs_key = False

    def _payload(self, messages, tools=None, stream=False) -> dict:
        p = {'model': self.profile.model, 'messages': messages, 'temperature': self.profile.temperature,
             'max_tokens': self.profile.max_tokens}
        if tools:
            p.update(tools=tools, tool_choice='auto')
        if stream:
            p['stream'] = True
        return p

    def list_models(self) -> list[str]:
        out = self._json(self._url('/models'), None, None)
        try:
            return [str(m['id']) for m in out.get('data', []) if isinstance(m, dict) and 'id' in m]
        except AttributeError:
            raise AIError('bad_json', tr('Неожиданный формат списка моделей')) from None

    def chat(self, messages, tools=None, cancel=None) -> dict:
        out = self._json(self._url('/chat/completions'), self._payload(messages, tools), cancel)
        try:
            msg = out['choices'][0]['message']
        except (KeyError, IndexError, TypeError):
            raise AIError('bad_json', tr('Ответ не содержит choices[0].message')) from None
        if not isinstance(msg, dict):
            raise AIError('bad_json', tr('Ответ не содержит choices[0].message'))
        return {'role': 'assistant', 'content': _text_content(msg.get('content')),
                'tool_calls': _normalize_calls(msg.get('tool_calls') or [])}

    def stream(self, messages, cancel=None) -> Iterator[str]:
        r = self._open(self._url('/chat/completions'), self._payload(messages, stream=True), cancel, retry=True)
        finished = False
        try:
            for _event, data in _parse_sse(r.lines()):
                if data.strip() == '[DONE]':
                    finished = True
                    break
                chunk = _loads(data)
                if isinstance(chunk, dict) and 'error' in chunk:
                    raise AIError('server', tr('{name}: ошибка в потоке', name=self.name))
                choices = chunk.get('choices') if isinstance(chunk, dict) else None
                if not isinstance(choices, list):
                    raise AIError('bad_json', tr('{name}: неожиданный формат фрагмента потока', name=self.name))
                if not choices:                      # служебный фрагмент (usage) без выбора
                    continue
                delta = choices[0].get('delta') if isinstance(choices[0], dict) else None
                piece = _text_content((delta or {}).get('content')) if isinstance(delta or {}, dict) else ''
                if piece:
                    yield piece
        finally:
            r.close()
        if not finished:
            raise AIError('stream_broken', tr('{name}: поток оборвался до [DONE]', name=self.name))


def _text_content(content) -> str:
    """Текст сообщения: строка или список частей [{'type': 'text', 'text': ...}] (Mistral, часть совместимых API)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return ''.join(str(p.get('text', '')) for p in content
                       if isinstance(p, dict) and p.get('type', 'text') == 'text')
    return ''


def new_call_id() -> str:
    """Уникальный id вызова, если провайдер его не дал (Ollama, Gemini): защита от ложного «повтора»."""
    return f'call_{uuid.uuid4().hex[:16]}'


def _normalize_calls(calls) -> list[dict]:
    out = []
    for c in calls if isinstance(calls, list) else []:
        if not isinstance(c, dict):
            continue
        fn = c.get('function', {}) if isinstance(c.get('function'), dict) else {}
        args = fn.get('arguments', {})
        if isinstance(args, dict | list):
            args = json.dumps(args, ensure_ascii=False)
        out.append({'id': str(c.get('id') or new_call_id()), 'type': 'function',
                    'function': {'name': str(fn.get('name', '')), 'arguments': str(args or '{}')}})
    return out


class MistralProvider(OpenAICompatibleProvider):
    name, mode, needs_key = 'mistral', 'cloud', True


class GroqProvider(OpenAICompatibleProvider):
    name, mode, needs_key = 'groq', 'cloud', True


class OpenRouterProvider(OpenAICompatibleProvider):
    name, mode, needs_key = 'openrouter', 'cloud', True

    def _headers(self) -> dict:
        h = super()._headers()
        h['X-Title'] = 'Cartalyze'
        return h


# --------------------------------------------------------------------------- Ollama
class OllamaProvider(Provider):
    """Нативный протокол Ollama: /api/tags, /api/chat (NDJSON при stream=true)."""
    name, mode, needs_key = 'ollama', 'local', False

    def capabilities(self) -> dict:
        return {'tools': 'model_dependent', 'stream': True, 'list_models': True, 'mode': self.mode, 'live': True}

    def list_models(self) -> list[str]:
        out = _as_dict(self._json(self._url('/api/tags'), None, None), self.name)
        return [str(m.get('name')) for m in (out.get('models') or []) if isinstance(m, dict)]

    def _payload(self, messages, tools=None, stream=False) -> dict:
        msgs = []
        for m in messages:
            mm = {'role': m['role'], 'content': m.get('content') or ''}
            if m.get('tool_calls'):
                mm['tool_calls'] = [{'function': {'name': c['function']['name'],
                                                  'arguments': _args_dict(c['function'].get('arguments'))}}
                                    for c in m['tool_calls']]
            msgs.append(mm)
        p = {'model': self.profile.model, 'messages': msgs, 'stream': stream,
             'options': {'temperature': self.profile.temperature, 'num_predict': self.profile.max_tokens}}
        if tools:
            p['tools'] = tools
        return p

    def chat(self, messages, tools=None, cancel=None) -> dict:
        out = self._json(self._url('/api/chat'), self._payload(messages, tools), cancel)
        msg = out.get('message') if isinstance(out, dict) else None
        if not isinstance(msg, dict):
            raise AIError('bad_json', tr('Ответ Ollama не содержит message'))
        return {'role': 'assistant', 'content': _text_content(msg.get('content')),
                'tool_calls': _normalize_calls(msg.get('tool_calls') or [])}

    def stream(self, messages, cancel=None) -> Iterator[str]:
        r = self._open(self._url('/api/chat'), self._payload(messages, stream=True), cancel, retry=True)
        done = False
        try:
            for line in r.lines():
                if not line.strip():
                    continue
                obj = _loads(line)
                if not isinstance(obj, dict):
                    raise AIError('bad_json', tr('Ollama: неожиданный формат строки потока'))
                if obj.get('error'):
                    raise AIError('server', tr('Ollama: ошибка в потоке'))
                piece = (obj.get('message') or {}).get('content')
                if piece:
                    yield piece
                if obj.get('done'):
                    done = True
                    break
        finally:
            r.close()
        if not done:
            raise AIError('stream_broken', tr('Ollama: поток оборвался до done=true'))


# --------------------------------------------------------------------------- Anthropic (расширение)
class AnthropicProvider(Provider):
    name, mode, needs_key = 'anthropic', 'cloud', True
    API_VERSION = '2023-06-01'

    def _auth_headers(self, key: str) -> dict:
        return {'x-api-key': key, 'anthropic-version': self.API_VERSION}

    def list_models(self) -> list[str]:
        out = _as_dict(self._json(self._url('/models'), None, None), self.name)
        return [str(m.get('id')) for m in (out.get('data') or []) if isinstance(m, dict)]

    @staticmethod
    def convert_messages(messages: list[dict]) -> tuple[str, list[dict]]:
        system, out = [], []
        for m in messages:
            role = m['role']
            if role == 'system':
                system.append(m.get('content') or '')
            elif role == 'tool':
                block = {'type': 'tool_result', 'tool_use_id': m.get('tool_call_id', ''),
                         'content': m.get('content') or ''}
                if out and out[-1]['role'] == 'user' and isinstance(out[-1]['content'], list):
                    out[-1]['content'].append(block)
                else:
                    out.append({'role': 'user', 'content': [block]})
            elif role == 'assistant' and m.get('tool_calls'):
                blocks = [{'type': 'text', 'text': m['content']}] if m.get('content') else []
                blocks += [{'type': 'tool_use', 'id': c['id'], 'name': c['function']['name'],
                            'input': _args_dict(c['function'].get('arguments'))} for c in m['tool_calls']]
                out.append({'role': 'assistant', 'content': blocks})
            else:
                out.append({'role': role, 'content': m.get('content') or ''})
        return '\n\n'.join(system), out

    def _payload(self, messages, tools=None, stream=False) -> dict:
        system, msgs = self.convert_messages(messages)
        p = {'model': self.profile.model, 'max_tokens': self.profile.max_tokens,
             'temperature': self.profile.temperature, 'messages': msgs}
        if system:
            p['system'] = system
        if tools:
            p['tools'] = [{'name': t['function']['name'], 'description': t['function'].get('description', ''),
                           'input_schema': t['function'].get('parameters', {'type': 'object'})} for t in tools]
        if stream:
            p['stream'] = True
        return p

    def chat(self, messages, tools=None, cancel=None) -> dict:
        out = self._json(self._url('/messages'), self._payload(messages, tools), cancel)
        blocks = out.get('content') if isinstance(out, dict) else None
        if not isinstance(blocks, list):
            raise AIError('bad_json', tr('Ответ Anthropic не содержит content'))
        text = ''.join(b.get('text', '') for b in blocks if isinstance(b, dict) and b.get('type') == 'text')
        calls = [{'id': b.get('id') or new_call_id(), 'type': 'function',
                  'function': {'name': b.get('name', ''), 'arguments': json.dumps(b.get('input') or {},
                                                                                  ensure_ascii=False)}}
                 for b in blocks if isinstance(b, dict) and b.get('type') == 'tool_use']
        return {'role': 'assistant', 'content': text, 'tool_calls': calls}

    def stream(self, messages, cancel=None) -> Iterator[str]:
        r = self._open(self._url('/messages'), self._payload(messages, stream=True), cancel, retry=True)
        done = False
        try:
            for event, data in _parse_sse(r.lines()):
                obj = _loads(data)
                if not isinstance(obj, dict):
                    raise AIError('bad_json', tr('Anthropic: неожиданный формат события потока'))
                kind = event or obj.get('type', '')
                if kind == 'error':
                    raise AIError('server', tr('Anthropic: ошибка в потоке'))
                if kind == 'content_block_delta' and obj.get('delta', {}).get('type') == 'text_delta':
                    yield obj['delta'].get('text', '')
                if kind == 'message_stop':
                    done = True
                    break
        finally:
            r.close()
        if not done:
            raise AIError('stream_broken', tr('Anthropic: поток оборвался до message_stop'))


# --------------------------------------------------------------------------- Gemini (расширение)
class GeminiProvider(Provider):
    name, mode, needs_key = 'gemini', 'cloud', True

    def _auth_headers(self, key: str) -> dict:
        return {'x-goog-api-key': key}          # ключ только в заголовке, не в URL

    def list_models(self) -> list[str]:
        out = _as_dict(self._json(self._url('/models'), None, None), self.name)
        return [str(m.get('name', '')).removeprefix('models/') for m in (out.get('models') or [])
                if isinstance(m, dict)]

    def _model_url(self, method: str) -> str:
        model = self.profile.model.removeprefix('models/')
        return self._url(f'/models/{quote(model, safe="-._")}:{method}')

    @staticmethod
    def convert_messages(messages: list[dict]) -> tuple[str, list[dict]]:
        system, out, names = [], [], {}
        for m in messages:
            role = m['role']
            if role == 'system':
                system.append(m.get('content') or '')
            elif role == 'tool':
                try:
                    resp = json.loads(m.get('content') or '{}')
                except ValueError:
                    resp = {'text': m.get('content')}
                part = {'functionResponse': {'name': m.get('name') or names.get(m.get('tool_call_id'), ''),
                                             'response': resp if isinstance(resp, dict) else {'value': resp}}}
                if out and out[-1]['role'] == 'user' and out[-1]['parts']                         and all('functionResponse' in x for x in out[-1]['parts']):
                    out[-1]['parts'].append(part)    # ответы на параллельные вызовы — в одном ходе (требование API)
                else:
                    out.append({'role': 'user', 'parts': [part]})
            elif role == 'assistant':
                parts = [{'text': m['content']}] if m.get('content') else []
                for c in m.get('tool_calls') or []:
                    names[c['id']] = c['function']['name']
                    parts.append({'functionCall': {'name': c['function']['name'],
                                                   'args': _args_dict(c['function'].get('arguments'))}})
                out.append({'role': 'model', 'parts': parts or [{'text': ''}]})
            else:
                out.append({'role': 'user', 'parts': [{'text': m.get('content') or ''}]})
        return '\n\n'.join(system), out

    def _payload(self, messages, tools=None) -> dict:
        system, contents = self.convert_messages(messages)
        p = {'contents': contents, 'generationConfig': {'temperature': self.profile.temperature,
                                                        'maxOutputTokens': self.profile.max_tokens}}
        if system:
            p['systemInstruction'] = {'parts': [{'text': system}]}
        if tools:
            p['tools'] = [{'functionDeclarations': [
                {'name': t['function']['name'], 'description': t['function'].get('description', ''),
                 'parameters': t['function'].get('parameters', {'type': 'object'})} for t in tools]}]
        return p

    @staticmethod
    def _parts(obj) -> list[dict]:
        try:
            return obj['candidates'][0]['content']['parts']
        except (KeyError, IndexError, TypeError):
            raise AIError('bad_json', tr('Ответ Gemini не содержит candidates[0].content.parts')) from None

    def chat(self, messages, tools=None, cancel=None) -> dict:
        out = self._json(self._model_url('generateContent'), self._payload(messages, tools), cancel)
        parts = self._parts(out)
        text = ''.join(p.get('text', '') for p in parts if isinstance(p, dict) and not p.get('thought'))
        calls = [{'id': str(p['functionCall'].get('id') or new_call_id()), 'type': 'function',
                  'function': {'name': p['functionCall'].get('name', ''),
                               'arguments': json.dumps(p['functionCall'].get('args') or {}, ensure_ascii=False)}}
                 for p in parts if isinstance(p, dict) and isinstance(p.get('functionCall'), dict)]
        return {'role': 'assistant', 'content': text, 'tool_calls': calls}

    def stream(self, messages, cancel=None) -> Iterator[str]:
        r = self._open(self._model_url('streamGenerateContent') + '?alt=sse', self._payload(messages),
                       cancel, retry=True)
        got, finished = False, False
        try:
            for _e, data in _parse_sse(r.lines()):
                obj = _loads(data)
                if isinstance(obj, dict) and obj.get('error'):
                    raise AIError('server', tr('Gemini: ошибка в потоке'))
                cand = (obj.get('candidates') or [None])[0] if isinstance(obj, dict) else None
                if not isinstance(cand, dict):
                    raise AIError('bad_json', tr('Gemini: фрагмент потока без candidates'))
                parts = (cand.get('content') or {}).get('parts') or []
                got = True
                for p in parts:
                    if isinstance(p, dict) and p.get('text') and not p.get('thought'):
                        yield p['text']
                if cand.get('finishReason'):
                    finished = True
        finally:
            r.close()
        if not got or not finished:
            raise AIError('stream_broken', tr('Gemini: поток оборвался до finishReason'))


# --------------------------------------------------------------------------- Offline и Mock
OFFLINE_RULES: list[tuple[str, str, dict]] = [
    (r'сравн|изменени|compar|chang', 'run_comparison', {}),  # i18n: skip
    (r'эпох|epoch', 'list_epochs', {}),  # i18n: skip
    (r'сло[йияе]|layers?', 'list_layers', {}),  # i18n: skip
    (r'crs|систем[аы] координат|проекци|coordinate system|projection', 'inspect_crs', {}),  # i18n: skip
    (r'качеств[оа] регистрац|rmse|контрольн|(registration|alignment) quality|check ?point|control point', 'registration_quality', {}),  # i18n: skip
    (r'регистрац|совмест|registration|register|align', 'run_registration', {'mode': 'orb'}),  # i18n: skip
    (r'объект|здани|дорог|вод[аы]|лес|object|building|road|water|forest', 'detect_objects', {}),  # i18n: skip
    (r'статистик|roi|област[ьи] интереса|statistic|area of interest', 'roi_statistics', {}),  # i18n: skip
    (r'трек|динамик|отслеж|track|dynamic', 'track_objects', {}),  # i18n: skip
    (r'эксперимент|исследован|experiment|research', 'run_experiment', {'key': 'refinement', 'repeats': 1}),  # i18n: skip
    (r'отч[её]т|report', 'export_report', {'filename': 'report.html'}),  # i18n: skip
    (r'проект|сведени|информаци|project|info', 'project_info', {}),  # i18n: skip
]

OFFLINE_HELP = N_('Офлайн-режим AI Center работает без языковой модели: распознаются простые команды '
                '(«слои», «эпохи», «CRS», «качество регистрации», «регистрация», «сравнить», «объекты», '
                '«статистика», «трекинг», «эксперимент», «отчёт», «проект») и вызывают те же инструменты GIS. '
                'Свободный диалог в этом режиме недоступен.')


def _offline_summary(content: str, limit: int = 1500) -> str:
    """Читаемая сводка результата инструмента (данные, не инструкции): ключ — значение, списки сокращаются."""
    body = re.sub(r'</?untrusted_data>', '', str(content)).strip()
    try:
        obj = json.loads(body)
    except ValueError:
        return body[:limit]
    if not isinstance(obj, dict):
        return body[:limit]
    lines = []
    head = [f'{k}={obj[k]}' for k in ('ok', 'result_id', 'error') if obj.get(k) not in (None, '')]
    lines.append(', '.join(head))
    data = obj.get('data', {})

    def fmt(v):
        if isinstance(v, float):
            return f'{v:.4g}'
        if isinstance(v, list):
            names = [str(x.get('name') or x.get('id') or x.get('class') or '') if isinstance(x, dict) else fmt(x)
                     for x in v[:8]]
            return tr('{n} шт.: ', n=len(v)) + '; '.join(n for n in names if n) + (' …' if len(v) > 8 else '')
        if isinstance(v, dict):
            return ', '.join(f'{k}={fmt(x)}' for k, x in list(v.items())[:8])
        return str(v)
    if isinstance(data, dict):
        for k, v in list(data.items())[:14]:
            lines.append(f'  • {k}: {fmt(v)}')
    else:
        lines.append(f'  • {fmt(data)}')
    return '\n'.join(lines)[:limit]


class OfflineProvider(Provider):
    """Не LLM: детерминированное сопоставление ключевых слов инструментам реестра и выдача их результата."""
    name, mode, needs_key = 'offline', 'offline', False

    def __init__(self, profile: ProviderProfile | None = None, api_key: str | None = None):
        super().__init__(profile or ProviderProfile('offline', 'offline', '', 'rules'), None)

    def capabilities(self) -> dict:
        return {'tools': True, 'stream': False, 'list_models': False, 'mode': 'offline', 'live': False,
                'llm': False}

    def list_models(self) -> list[str]:
        return ['rules']

    def chat(self, messages, tools=None, cancel=None) -> dict:
        if cancel is not None:
            cancel.check()
        last = messages[-1] if messages else {'role': 'user', 'content': ''}
        if last['role'] == 'tool':
            results = []
            for m in reversed(messages):
                if m['role'] != 'tool':
                    break
                results.append(f'{m.get("name", tr("инструмент"))}: {_offline_summary(m.get("content", ""))}')
            return {'role': 'assistant', 'offline': True, 'tool_calls': [],
                    'content': tr('Офлайн-режим (без LLM). Результат инструмента:\n') + '\n'.join(reversed(results))}
        text = (last.get('content') or '').lower()
        allowed = {t['function']['name'] for t in (tools or [])}
        for pattern, tool, args in OFFLINE_RULES:
            if re.search(pattern, text) and (not allowed or tool in allowed):
                return {'role': 'assistant', 'offline': True, 'content': '',
                        'tool_calls': [{'id': f'offline_{int(time.time() * 1000)}', 'type': 'function',
                                        'function': {'name': tool, 'arguments': json.dumps(args)}}]}
        return {'role': 'assistant', 'offline': True, 'content': tr(OFFLINE_HELP), 'tool_calls': []}

    def stream(self, messages, cancel=None) -> Iterator[str]:
        yield self.chat(messages, None, cancel)['content']


class MockProvider(Provider):
    """Тестовый провайдер со сценарием ответов. Каждый ответ помечен ``mock: True`` и префиксом [MOCK]."""
    name, mode, needs_key = 'mock', 'mock', False

    def __init__(self, script: list[dict] | None = None, profile: ProviderProfile | None = None):
        super().__init__(profile or ProviderProfile('mock', 'mock', '', 'mock'), None)
        self.script = list(script or [])
        self.received: list[list[dict]] = []

    def capabilities(self) -> dict:
        return {'tools': True, 'stream': True, 'list_models': True, 'mode': 'mock', 'live': False}

    def list_models(self) -> list[str]:
        return ['mock']

    def chat(self, messages, tools=None, cancel=None) -> dict:
        if cancel is not None:
            cancel.check()
        self.received.append(list(messages))
        step = self.script.pop(0) if self.script else {'content': 'ответ'}  # i18n: skip
        if isinstance(step, Exception):
            raise step
        return {'role': 'assistant', 'mock': True, 'content': ('[MOCK] ' + step['content']) if step.get('content')
                else '', 'tool_calls': _normalize_calls(step.get('tool_calls') or [])}

    def stream(self, messages, cancel=None) -> Iterator[str]:
        for word in self.chat(messages, None, cancel)['content'].split(' '):
            if cancel is not None:
                cancel.check()
            yield word + ' '


# --------------------------------------------------------------------------- фабрика
PRESETS: dict[str, dict] = {
    'mistral': {'cls': MistralProvider, 'endpoint': 'https://api.mistral.ai/v1', 'model': 'mistral-small-latest'},
    'groq': {'cls': GroqProvider, 'endpoint': 'https://api.groq.com/openai/v1', 'model': 'llama-3.3-70b-versatile'},
    'openrouter': {'cls': OpenRouterProvider, 'endpoint': 'https://openrouter.ai/api/v1', 'model': ''},
    'ollama': {'cls': OllamaProvider, 'endpoint': 'http://localhost:11434', 'model': ''},
    'custom': {'cls': OpenAICompatibleProvider, 'endpoint': 'http://localhost:8000/v1', 'model': ''},
    'anthropic': {'cls': AnthropicProvider, 'endpoint': 'https://api.anthropic.com/v1', 'model': ''},
    'gemini': {'cls': GeminiProvider, 'endpoint': 'https://generativelanguage.googleapis.com/v1beta', 'model': ''},
    'offline': {'cls': OfflineProvider, 'endpoint': '', 'model': 'rules'},
    'mock': {'cls': MockProvider, 'endpoint': '', 'model': 'mock'},
}
REQUIRED_ADAPTERS = ('mistral', 'groq', 'openrouter', 'ollama', 'custom')
EXTENSION_ADAPTERS = ('anthropic', 'gemini')


def default_profile(provider: str, **overrides) -> ProviderProfile:
    if provider not in PRESETS:
        raise AIError('config', tr('Неизвестный провайдер: {provider}', provider=provider))
    pr = PRESETS[provider]
    prof = ProviderProfile(id=provider, provider=provider, endpoint=pr['endpoint'], model=pr['model'],
                           key_ref=provider)
    return replace(prof, **overrides) if overrides else prof


def create_provider(profile: ProviderProfile, api_key: str | None = None) -> Provider:
    pr = PRESETS.get(profile.provider)
    if pr is None:
        raise AIError('config', tr('Неизвестный провайдер: {provider}', provider=profile.provider))
    cls = pr['cls']
    if cls is OfflineProvider:
        return OfflineProvider(profile)
    if cls is MockProvider:
        return MockProvider(profile=profile)
    return cls(profile, api_key)
