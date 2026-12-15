"""AI Center Cartalyze 2.0: провайдеры (облачные, локальные, custom, offline, mock), реестр инструментов, агент.

Пакет не зависит от Qt. Старый пакет ``cartalyze.assistant`` (RC.4) сохранён для совместимости.
"""
from .agent import AgentSession, detect_injection, redact
from .providers import (
                        EXTENSION_ADAPTERS,
                        MODES,
                        PRESETS,
                        REQUIRED_ADAPTERS,
                        AIError,
                        MockProvider,
                        OfflineProvider,
                        Provider,
                        create_provider,
                        default_profile,
)
from .tools import REQUIRED_TOOLS, ToolContext, ToolRegistry

__all__ = ['AIError', 'AgentSession', 'EXTENSION_ADAPTERS', 'MODES', 'MockProvider', 'OfflineProvider', 'PRESETS',
           'Provider', 'REQUIRED_ADAPTERS', 'REQUIRED_TOOLS', 'ToolContext', 'ToolRegistry', 'create_provider',
           'default_profile', 'detect_injection', 'redact']
