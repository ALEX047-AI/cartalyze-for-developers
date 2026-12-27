"""Клиент Mistral (chat completions + function calling) на стандартной библиотеке.

Приложение полностью работает офлайн; при ошибках сети/ключа клиент поднимает
AssistantError с понятной причиной, ключ не попадает в сообщения и логи.
"""
from __future__ import annotations

import http.client
import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlparse

from ..i18n import tr
from ..tasks import CancelToken
from . import keystore

DEFAULT_BASE_URL = 'https://api.mistral.ai/v1'
DEFAULT_MODEL = 'mistral-small-latest'


class AssistantError(RuntimeError):
    """Ошибка помощника; `kind` — категория для интерфейса и тестов."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass
class MistralConfig:
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    timeout: float = 30.0
    max_tokens: int = 700
    provider: str = 'mistral'

    @classmethod
    def from_env(cls) -> MistralConfig:
        cfg = cls(os.environ.get('MISTRAL_BASE_URL', DEFAULT_BASE_URL),
                  os.environ.get('MISTRAL_MODEL', DEFAULT_MODEL))
        cfg.validate()
        return cfg

    def validate(self) -> None:
        u = urlparse(self.base_url)
        local = u.hostname in ('localhost', '127.0.0.1', '::1')
        if u.scheme != 'https' and not (u.scheme == 'http' and local):
            raise AssistantError('config', tr('MISTRAL_BASE_URL должен использовать https'))
        if not u.hostname or u.username or u.password:
            raise AssistantError('config', tr('Некорректный MISTRAL_BASE_URL'))
        if not 0 < self.timeout <= 600:
            raise AssistantError('config', tr('Тайм-аут должен быть от 0 до 600 секунд'))
        if not self.model or len(self.model) > 120:
            raise AssistantError('config', tr('Некорректное имя модели'))


Transport = Callable[[str, dict, dict, float], dict]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Перенаправления не выполняются: иначе urllib перешлёт заголовок Authorization на другой адрес."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


_OPENER = urllib.request.build_opener(_NoRedirect())


def _http_transport(url: str, headers: dict, payload: dict, timeout: float) -> dict:
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method='GET' if data is None else 'POST')
    try:
        with _OPENER.open(req, timeout=timeout) as resp:      # noqa: S310 (https проверен)
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        exc.close()
        if 300 <= exc.code < 400:
            raise AssistantError('redirect', tr('Сервер вернул перенаправление ({code}); перенаправления отключены, ключ не пересылается',
                                             code=exc.code)) from None
        raise AssistantError(_status_kind(exc.code), _status_text(exc.code)) from None
    except TimeoutError:
        raise AssistantError('timeout', tr('Превышено время ожидания ответа Mistral')) from None
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise AssistantError('timeout', tr('Превышено время ожидания ответа Mistral')) from None
        raise AssistantError('network', tr('Сеть недоступна: помощник работает только онлайн')) from None
    except (ValueError, UnicodeDecodeError, http.client.HTTPException):
        raise AssistantError('server', tr('Некорректный ответ сервера')) from None
    except OSError:
        raise AssistantError('network', tr('Соединение разорвано: помощник работает только онлайн')) from None


def _status_kind(code: int) -> str:
    return {401: 'auth', 403: 'auth', 402: 'billing', 429: 'rate_limit'}.get(code, 'server' if code >= 500 else 'http')


def _status_text(code: int) -> str:
    return {401: tr('Ключ API отклонён (401). Проверьте MISTRAL_API_KEY'),
            404: tr('Модель или адрес API не найдены (404)'),
            402: tr('Для API-ключа не подключён тариф/бюджет Mistral (402)'),
            403: tr('Доступ запрещён (403) для этого ключа или модели'),
            429: tr('Превышен лимит запросов (429). Повторите позже')}.get(
        code, tr('Ошибка сервера Mistral (HTTP {code})', code=code))


class MistralClient:
    """Клиент OpenAI-совместимого chat/completions (имя сохранено для обратной совместимости)."""

    def __init__(self, config: MistralConfig | None = None, transport: Transport | None = None,
                 api_key: str | None = None):
        self.config = config or MistralConfig.from_env()
        self.config.validate()
        self._transport = transport or _http_transport
        self._api_key = api_key
        self.calls = 0
        self._billing_blocked = False

    def _headers(self) -> dict:
        key = self._api_key or keystore.get_key(self.config.provider)
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': 'Cartalyze'}
        if key:
            headers['Authorization'] = f'Bearer {key}'
        elif self._needs_key():
            raise AssistantError('no_key', tr('Ключ API не задан. Помощник отключён; остальные функции работают'))
        return headers

    def _needs_key(self) -> bool:
        return self.config.provider not in ('ollama',)

    def chat(self, messages: list[dict], tools: list[dict] | None = None,
             cancel: CancelToken | None = None) -> dict:
        if self._billing_blocked:       # не повторяем запросы при 402, пока не изменены настройки
            raise AssistantError('billing', _status_text(402))
        if cancel is not None:
            cancel.check()
        payload = {'model': self.config.model, 'messages': messages,
                   'max_tokens': self.config.max_tokens, 'temperature': 0.2}
        if tools:
            payload.update(tools=tools, tool_choice='auto')
        self.calls += 1
        try:
            out = self._transport(f'{self.config.base_url.rstrip("/")}/chat/completions',
                                  self._headers(), payload, self.config.timeout)
        except AssistantError as exc:
            self._billing_blocked = exc.kind == 'billing'
            raise
        if cancel is not None:
            cancel.check()
        try:
            return out['choices'][0]['message']
        except (KeyError, IndexError, TypeError):
            raise AssistantError('server', tr('Ответ Mistral имеет неожиданный формат')) from None

    def check_connection(self) -> dict:
        """Минимальная проверка: список моделей и наличие выбранной модели."""
        out = self._transport(f'{self.config.base_url.rstrip("/")}/models', self._headers(), None,
                              self.config.timeout)
        ids = [m.get('id') for m in out.get('data', []) if isinstance(m, dict)]
        return {'reachable': True, 'model': self.config.model, 'model_listed': self.config.model in ids}


OpenAICompatClient = MistralClient
