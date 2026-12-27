"""Привести словарь модуля к ключам его tr()/plural()/N_(): добавить недостающие (пустой перевод),
убрать неиспользуемые. Пустые значения затем заполняются переводом.

    python tools/i18n/sync.py cartalyze/report.py [ещё модули...]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.i18n_scan import PKG, analyse, catalog_name  # noqa: E402

CAT = PKG / 'locale' / 'en'


def sync(path: Path) -> tuple[int, int, int]:
    _, keys = analyse(path)
    f = CAT / catalog_name(path)
    old = json.loads(f.read_text(encoding='utf-8')) if f.is_file() else {}
    order = list(dict.fromkeys(k for _, _, k in sorted(keys)))
    new = {k: old.get(k, '') for k in order}
    if new:
        CAT.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(new, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    elif f.is_file():
        f.unlink()
    return len(new), sum(1 for v in new.values() if not v), len(set(old) - set(new))


def main(argv: list[str]) -> int:
    for a in argv:
        n, empty, removed = sync(Path(a).resolve())
        print(f'{a}: ключей {n}, без перевода {empty}, удалено устаревших {removed}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
