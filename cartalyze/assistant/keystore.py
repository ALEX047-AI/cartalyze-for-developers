"""Хранение ключей API по провайдерам. Ключ никогда не пишется в файлы проекта, настройки, логи и Git.

Приоритет: переменная окружения (MISTRAL_API_KEY для Mistral, CARTALYZE_API_KEY_<ПРОВАЙДЕР> для остальных)
-> ключ на время сеанса (введённый в окне) -> системное хранилище (пакет keyring, если установлен).
"""
from __future__ import annotations

import os

from ..i18n import tr

SERVICE = 'Cartalyze'
_session_keys: dict[str, str] = {}


def env_name(provider: str) -> str:
    return 'MISTRAL_API_KEY' if provider == 'mistral' else f'CARTALYZE_API_KEY_{provider.upper()}'


def _account(provider: str) -> str:
    return f'{provider}-api-key'


def _keyring():
    try:
        import keyring
        return keyring
    except ImportError:
        return None


def get_key(provider: str = 'mistral') -> str | None:
    key = os.environ.get(env_name(provider)) or _session_keys.get(provider)
    if key:
        return key
    kr = _keyring()
    if kr is not None:
        try:
            return kr.get_password(SERVICE, _account(provider))
        except Exception:
            return None
    return None


def key_source(provider: str = 'mistral') -> str:
    """Откуда взят ключ (без раскрытия значения): environment, session, keyring или none."""
    if os.environ.get(env_name(provider)):
        return 'environment'
    if _session_keys.get(provider):
        return 'session'
    return 'keyring' if get_key(provider) else 'none'


def set_key(key: str, persist: bool = False, provider: str = 'mistral') -> str:
    """Запомнить ключ на сеанс или в системном хранилище. Возвращает, где сохранён."""
    key = key.strip()
    if not key or any(c.isspace() for c in key):
        raise ValueError(tr('Ключ пуст или содержит пробелы'))
    if persist:
        kr = _keyring()
        if kr is not None:
            kr.set_password(SERVICE, _account(provider), key)
            return 'keyring'
    _session_keys[provider] = key
    return 'session'


def clear_key(provider: str = 'mistral') -> None:
    _session_keys.pop(provider, None)
    kr = _keyring()
    if kr is not None:
        try:
            kr.delete_password(SERVICE, _account(provider))
        except Exception:
            pass
