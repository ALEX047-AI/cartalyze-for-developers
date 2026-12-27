"""Состояние перевода: по модулям — русских строк вне tr(), ключей без перевода.

    python tools/i18n/status.py                 # сводка по всем модулям
    python tools/i18n/status.py cartalyze/report.py   # подробно: непереведённые строки и ключи без перевода
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.i18n_scan import PKG, analyse, catalog_name, modules  # noqa: E402

CAT = PKG / 'locale' / 'en'


def load(path: Path) -> dict:
    f = CAT / catalog_name(path)
    return json.loads(f.read_text(encoding='utf-8')) if f.is_file() else {}


def main(argv: list[str]) -> int:
    targets = [Path(a).resolve() for a in argv] or modules()
    tot_bad = tot_miss = 0
    for p in targets:
        bad, keys = analyse(p)
        cat = load(p)
        miss = sorted({k for _, f, k in keys if k not in cat})
        tot_bad += len(bad)
        tot_miss += len(miss)
        if argv:
            print(f'== {p.relative_to(ROOT)}: вне tr() {len(bad)}, без перевода {len(miss)}')
            for ln, t in bad:
                print(f'  {ln}: {t!r}')
            for k in miss:
                print(f'  [нет перевода] {k!r}')
        elif bad or miss:
            print(f'{len(bad):5d} {len(miss):5d}  {p.relative_to(ROOT)}')
    print(f'итого: вне tr() {tot_bad}, без перевода {tot_miss}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
