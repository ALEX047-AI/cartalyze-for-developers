import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BAT = ('install_windows.bat', 'start_windows.bat', 'build_windows.bat')
SH = ('install_linux.sh', 'start_linux.sh', 'build_linux.sh')


class LauncherTests(unittest.TestCase):
    def test_all_launchers_exist(self):
        for name in BAT + SH + ('cartalyze.spec', 'run_cartalyze.py', '.env.example'):
            self.assertTrue((ROOT / name).is_file(), name)

    @unittest.skipUnless(shutil.which('bash'), 'нет bash')
    def test_shell_scripts_syntax_and_relative_paths(self):
        for name in SH:
            text = (ROOT / name).read_text(encoding='utf-8')
            self.assertTrue(text.startswith('#!/usr/bin/env bash'), name)
            self.assertIn('cd "$(dirname "$0")"', text)      # пути с пробелами и кириллицей
            subprocess.run(['bash', '-n', str(ROOT / name)], check=True)

    def test_bat_files_quote_paths_and_use_utf8(self):
        for name in BAT:
            text = (ROOT / name).read_text(encoding='utf-8')
            self.assertIn('chcp 65001', text, name)
            self.assertIn('cd /d "%~dp0"', text, name)

    def test_env_example_has_no_secret(self):
        for line in (ROOT / '.env.example').read_text(encoding='utf-8').splitlines():
            if line.startswith('MISTRAL_API_KEY'):
                self.assertEqual(line.strip(), 'MISTRAL_API_KEY=')

    def test_selftest_runs(self):
        from cartalyze.selftest import run
        out = run(gui=False)
        self.assertTrue(any('экспорт' in x for x in out))


if __name__ == '__main__':
    unittest.main()
