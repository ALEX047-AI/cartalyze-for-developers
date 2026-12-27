"""Перевод интерфейса: единая система (cartalyze.i18n), полнота английского словаря."""
from __future__ import annotations

import json
import unittest

from cartalyze import i18n
from tests.i18n_scan import CYR, PKG, analyse, catalog_name, fields, modules

CAT = PKG / 'locale' / 'en'


class TranslateFunctionsTests(unittest.TestCase):
    def tearDown(self) -> None:
        i18n.set_language('ru')

    def test_russian_is_identity_and_formats(self) -> None:
        i18n.set_language('ru')
        self.assertEqual(i18n.tr('Открыть проект'), 'Открыть проект')
        self.assertEqual(i18n.tr('Точек: {n}', n=3), 'Точек: 3')

    def test_english_lookup_and_fallback(self) -> None:
        i18n.set_language('en')
        cat = i18n.catalog('en')
        self.assertTrue(cat, 'английский словарь пуст')
        key, value = next(iter(cat.items()))
        self.assertEqual(i18n.tr(key), value)
        self.assertEqual(i18n.tr('строки нет в словаре'), 'строки нет в словаре')

    def test_unknown_language_falls_back_to_russian(self) -> None:
        self.assertEqual(i18n.set_language('xx'), 'ru')
        self.assertEqual(i18n.language(), 'ru')

    def test_plural_and_numbers(self) -> None:
        i18n.set_language('ru')
        forms = ('область', 'области', 'областей')
        self.assertEqual([i18n.plural(n, *forms) for n in (1, 2, 5, 11, 21, 22)],
                         ['область', 'области', 'областей', 'областей', 'область', 'области'])
        self.assertEqual(i18n.num(2.5), '2,5')
        i18n.set_language('en')
        self.assertEqual(i18n.num(2.5), '2.5')
        cat = i18n.catalog('en')
        if 'область' in cat and 'областей' in cat:
            self.assertEqual(i18n.plural(1, *forms), cat['область'])
            self.assertEqual(i18n.plural(21, *forms), cat['областей'])

    def test_tr_lang_does_not_change_current_language(self) -> None:
        i18n.set_language('ru')
        cat = i18n.catalog('en')
        key, value = next(iter(cat.items()))
        self.assertEqual(i18n.tr_lang('en', key), value)
        self.assertEqual(i18n.language(), 'ru')


class CatalogCompletenessTests(unittest.TestCase):
    """Каждая русская строка интерфейса проходит через tr() и имеет английский перевод."""

    def test_no_russian_text_outside_tr(self) -> None:
        problems = []
        for p in modules():
            bad, _ = analyse(p)
            problems += [f'{p.relative_to(PKG).as_posix()}:{ln}: {t[:70]!r}' for ln, t in bad]
        self.assertFalse(problems, f'{len(problems)} русских строк вне tr():\n' + '\n'.join(problems[:40]))

    def test_every_key_translated_without_russian(self) -> None:
        problems = []
        for p in modules():
            _, keys = analyse(p)
            if not keys:
                continue
            f = CAT / catalog_name(p)
            cat = json.loads(f.read_text(encoding='utf-8')) if f.is_file() else {}
            for ln, _func, key in keys:
                where = f'{p.relative_to(PKG).as_posix()}:{ln}'
                en = cat.get(key)
                if not en or not en.strip():
                    problems.append(f'{where}: нет перевода {key[:60]!r}')
                elif CYR.search(en):
                    problems.append(f'{where}: в переводе кириллица {en[:60]!r}')
                elif fields(key) != fields(en):
                    problems.append(f'{where}: подстановки {sorted(fields(key))} ≠ {sorted(fields(en))}')
        self.assertFalse(problems, f'{len(problems)} проблем словаря:\n' + '\n'.join(problems[:40]))

    def test_catalog_files_are_valid_json_for_existing_modules(self) -> None:
        names = {catalog_name(p) for p in modules()}
        for f in sorted(CAT.glob('*.json')):
            with self.subTest(file=f.name):
                self.assertIn(f.name, names, 'словарь для несуществующего модуля')
                data = json.loads(f.read_text(encoding='utf-8'))
                self.assertIsInstance(data, dict)
                self.assertTrue(all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()))


if __name__ == '__main__':
    unittest.main()
