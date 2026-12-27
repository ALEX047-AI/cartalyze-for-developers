"""Профили подключения к OpenAI-совместимым API. Вычислительное ядро от профиля не зависит.

Профили — архитектурная заготовка: реальные подключения Groq, OpenRouter, Ollama и Custom не проверялись.
Хранятся только несекретные поля; ключи — в `keystore`.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..i18n import N_, tr
from . import keystore
from .mistral import MistralConfig


@dataclass(frozen=True)
class Preset:
    id: str
    title: str
    base_url: str
    model: str
    needs_key: bool = True
    local: bool = False


PRESETS: dict[str, Preset] = {p.id: p for p in (
    Preset('mistral', 'Mistral', 'https://api.mistral.ai/v1', 'mistral-small-latest'),
    Preset('groq', 'Groq', 'https://api.groq.com/openai/v1', 'llama-3.3-70b-versatile'),
    Preset('openrouter', 'OpenRouter', 'https://openrouter.ai/api/v1', 'meta-llama/llama-3.3-70b-instruct'),
    Preset('ollama', N_('Ollama (локально)'), 'http://localhost:11434/v1', 'llama3.1', needs_key=False, local=True),
    Preset('custom', 'Custom API', 'https://', '', needs_key=True),
)}


def preset(provider: str) -> Preset:
    if provider not in PRESETS:
        raise ValueError(tr('Неизвестный провайдер: {provider}', provider=provider))
    return PRESETS[provider]


def default_config(provider: str) -> MistralConfig:
    p = preset(provider)
    return MistralConfig(p.base_url, p.model, 30.0, 700, provider)


def load_profile(settings, provider: str) -> MistralConfig:
    """Прочитать сохранённые несекретные поля профиля (settings — QSettings или словарь-подобный объект)."""
    d = default_config(provider)
    g = lambda k, default: settings.value(f'assistant/{provider}/{k}', default)   # noqa: E731
    return MistralConfig(str(g('base_url', d.base_url)), str(g('model', d.model)),
                         float(g('timeout', d.timeout)), d.max_tokens, provider)


def save_profile(settings, cfg: MistralConfig) -> None:
    for k, v in (('base_url', cfg.base_url), ('model', cfg.model), ('timeout', cfg.timeout)):
        settings.setValue(f'assistant/{cfg.provider}/{k}', v)
    settings.setValue('assistant/provider', cfg.provider)


def consent_given(settings, provider: str) -> bool:
    """Согласие на передачу провайдеру текстов запросов и результатов инструментов (карты не передаются)."""
    if preset(provider).local:
        return True
    return str(settings.value(f'assistant/{provider}/consent', 'false')).lower() in ('true', '1')


def set_consent(settings, provider: str, value: bool) -> None:
    settings.setValue(f'assistant/{provider}/consent', bool(value))


def readiness(settings, provider: str) -> tuple[bool, str]:
    """(готов ли помощник, понятное пояснение для интерфейса)."""
    p = preset(provider)
    if p.needs_key and keystore.key_source(provider) == 'none':
        return False, tr('ИИ не настроен: нет ключа API для «{title}». Карты и анализ работают без него.', title=tr(p.title))
    if not consent_given(settings, provider):
        return False, tr('Нужно согласие на передачу запросов провайдеру «{title}» (настройки). '
                         'Изображения карт не передаются.', title=tr(p.title))
    cfg = load_profile(settings, provider)
    if not cfg.model:
        return False, tr('Не указана модель')
    return True, tr('{title} · {model} · ключ: {source}', title=tr(p.title), model=cfg.model,
                    source=keystore.key_source(provider) if p.needs_key else tr('не нужен'))
