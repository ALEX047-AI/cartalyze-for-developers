import os
import unittest
from unittest import mock

from cartalyze.assistant import keystore
from cartalyze.assistant.mistral import AssistantError, MistralClient, MistralConfig
from cartalyze.assistant.profiles import (
    PRESETS,
    consent_given,
    default_config,
    load_profile,
    readiness,
    save_profile,
    set_consent,
)


class FakeSettings(dict):
    def value(self, k, default=None):
        return self.get(k, default)

    def setValue(self, k, v):
        self[k] = v


def clean_env():
    return mock.patch.dict(os.environ, {}, clear=True)


class ProfileTests(unittest.TestCase):
    def test_presets_cover_required_providers_and_are_valid(self):
        self.assertEqual(list(PRESETS), ['mistral', 'groq', 'openrouter', 'ollama', 'custom'])
        for pid in ('mistral', 'groq', 'openrouter', 'ollama'):
            default_config(pid).validate()
        self.assertEqual(default_config('mistral').base_url, 'https://api.mistral.ai/v1')
        self.assertFalse(PRESETS['ollama'].needs_key)

    def test_url_rules(self):
        MistralConfig('http://localhost:11434/v1', 'llama3.1', 30, 700, 'ollama').validate()
        MistralConfig('http://[::1]:11434/v1', 'm', 30, 700, 'custom').validate()
        for url in ('http://api.example.com/v1', 'https://user:pw@api.example.com', 'ftp://x'):
            with self.assertRaises(AssistantError, msg=url):
                MistralConfig(url, 'm', 30, 700, 'custom').validate()
        for t in (0, -1, 601):
            with self.assertRaises(AssistantError):
                MistralConfig('https://x.example/v1', 'm', t).validate()

    def test_profiles_persist_without_secrets(self):
        s = FakeSettings()
        cfg = MistralConfig('https://api.groq.com/openai/v1', 'llama-x', 55.0, 700, 'groq')
        save_profile(s, cfg)
        back = load_profile(s, 'groq')
        self.assertEqual((back.base_url, back.model, back.timeout, back.provider), (cfg.base_url, 'llama-x', 55.0, 'groq'))
        self.assertEqual(load_profile(s, 'mistral').model, 'mistral-small-latest')     # профили независимы
        self.assertFalse(any('key' in str(k).lower() for k in s))

    def test_keys_are_per_provider_and_ollama_needs_none(self):
        with clean_env(), mock.patch.object(keystore, '_keyring', return_value=None), \
                mock.patch.dict(keystore._session_keys, {}, clear=True):
            self.assertEqual(keystore.key_source('groq'), 'none')
            keystore.set_key('k-groq', provider='groq')
            self.assertEqual(keystore.get_key('groq'), 'k-groq')
            self.assertIsNone(keystore.get_key('mistral'))
            with mock.patch.dict(os.environ, {'CARTALYZE_API_KEY_OPENROUTER': 'env-key', 'MISTRAL_API_KEY': 'm'}):
                self.assertEqual(keystore.key_source('openrouter'), 'environment')
                self.assertEqual(keystore.get_key('mistral'), 'm')
            sent = []
            c = MistralClient(default_config('ollama'), lambda url, h, p, t: sent.append(h) or {'choices': [{'message': {'content': 'x'}}]})
            c.chat([{'role': 'user', 'content': 'x'}])
            self.assertNotIn('Authorization', sent[0])                  # локальный сервер: без ключа
            with self.assertRaises(AssistantError) as cm:
                MistralClient(MistralConfig('https://x.example/v1', 'm', 30, 700, 'custom'), lambda *a: {}).chat([])
            self.assertEqual(cm.exception.kind, 'no_key')

    def test_readiness_requires_key_and_consent(self):
        s = FakeSettings()
        with clean_env(), mock.patch.object(keystore, '_keyring', return_value=None), \
                mock.patch.dict(keystore._session_keys, {}, clear=True):
            ok, why = readiness(s, 'groq')
            self.assertFalse(ok)
            self.assertIn('нет ключа', why)
            keystore.set_key('abc', provider='groq')
            ok, why = readiness(s, 'groq')
            self.assertFalse(ok)
            self.assertIn('согласие', why)
            set_consent(s, 'groq', True)
            self.assertTrue(readiness(s, 'groq')[0])
            self.assertTrue(consent_given(s, 'ollama'))                 # локально — согласие не требуется
            self.assertTrue(readiness(s, 'ollama')[0])

    def test_core_does_not_import_assistant(self):
        """Вычислительное ядро не зависит от помощника и профилей."""
        import cartalyze.analysis as a
        import cartalyze.project as p
        src = open(a.__file__, encoding='utf-8').read() + open(p.__file__, encoding='utf-8').read()
        self.assertNotIn('assistant', src)


if __name__ == '__main__':
    unittest.main()
