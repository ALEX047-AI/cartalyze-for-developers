"""CT-19/CT-24 (§10 ТЗ): блочная обработка против монолитного эталона на больших СИНТЕТИЧЕСКИХ растрах.

Каждый прогон выполняется в отдельном процессе; пиковое потребление памяти — пиковый рабочий набор
процесса (psutil: peak_wset на Windows, иначе максимум RSS по опросу). Входы создаются на диске как
.npy-memmap по полосам, поэтому генерация не держит весь растр в памяти; блочный режим читает их
полосами, монолитный — загружает целиком (так и задумано для эталона).

Запуск: python tools/bench_tiled.py [--out DIR] [--sizes 5000x5000,8000x8000] [--budget-mb 256]
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MONO_MAX_BYTES_PER_PIXEL = 120     # консервативная оценка пика монолитного robust; используется для пропуска


def generate(d: Path, h: int, w: int, seed: int = 7) -> None:
    import cv2
    rng = np.random.default_rng(seed)
    a = np.lib.format.open_memmap(d / 'a.npy', 'w+', np.uint8, (h, w, 3))
    b = np.lib.format.open_memmap(d / 'b.npy', 'w+', np.uint8, (h, w, 3))
    v = np.lib.format.open_memmap(d / 'valid.npy', 'w+', bool, (h, w))
    step = 512
    for y0 in range(0, h, step):
        y1 = min(h, y0 + step)
        blk = np.full((y1 - y0, w, 3), 238, np.uint8)
        for _ in range(w // 40):
            x, y = int(rng.integers(0, w - 30)), int(rng.integers(0, y1 - y0))
            cv2.rectangle(blk, (x, y), (x + 25, y + 18), tuple(int(c) for c in rng.integers(0, 200, 3)), -1)
        a[y0:y1] = blk
        bb = blk.copy()
        for _ in range(w // 400):                             # «изменения»
            x, y = int(rng.integers(0, w - 60)), int(rng.integers(0, y1 - y0))
            cv2.rectangle(bb, (x, y), (x + 50, y + 40), (30, 30, 170), -1)
        bb = np.clip(bb.astype(np.int16) + rng.integers(-6, 7, bb.shape, dtype=np.int16), 0, 255).astype(np.uint8)
        b[y0:y1] = bb
        vv = np.ones((y1 - y0, w), bool)
        vv[:, : w // 50] = False                              # полоса NoData слева
        v[y0:y1] = vv
    for m in (a, b, v):
        m.flush()
    del a, b, v


def child(mode: str, d: Path, method: str, budget: int) -> None:
    from cartalyze.tiled import monolithic_difference, tiled_difference
    t0 = time.perf_counter()
    if mode == 'tiled':
        a = np.load(d / 'a.npy', mmap_mode='r')
        b = np.load(d / 'b.npy', mmap_mode='r')
        v = np.load(d / 'valid.npy', mmap_mode='r')
        r = tiled_difference(a, b, v, method, budget_bytes=budget, out_path=d / f'tiled_{method}.npy', temp_dir=d)
        info = {'strip_rows': r.strip_rows, 'strips': r.strips, 'halo': r.halo, 'threshold': r.threshold}
        del r
    else:
        a, b, v = (np.load(d / n) for n in ('a.npy', 'b.npy', 'valid.npy'))
        m = monolithic_difference(a, b, v, method)
        np.save(d / f'mono_{method}.npy', m)
        info = {}
    info['seconds'] = time.perf_counter() - t0
    import psutil
    mi = psutil.Process().memory_info()
    info['peak_wset_bytes'] = getattr(mi, 'peak_wset', None)
    print('RESULT ' + json.dumps(info))


def run_child(mode, d, method, budget) -> dict:
    import psutil
    p = subprocess.Popen([sys.executable, __file__, '--child', mode, '--dir', str(d), '--method', method,
                          '--budget', str(budget)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
    peak = [0]

    def poll():
        try:
            proc = psutil.Process(p.pid)
            while p.poll() is None:
                peak[0] = max(peak[0], proc.memory_info().rss)
                time.sleep(0.05)
        except psutil.Error:
            pass
    th = threading.Thread(target=poll, daemon=True)
    th.start()
    out, err = p.communicate()
    th.join()
    line = next((x for x in out.splitlines() if x.startswith('RESULT ')), None)
    if p.returncode != 0 or line is None:
        return {'error': (err or out)[-2000:], 'returncode': p.returncode}
    info = json.loads(line[7:])
    info['peak_rss_polled_bytes'] = peak[0]
    return info


def compare(d: Path, method: str) -> dict:
    t = np.load(d / f'tiled_{method}.npy', mmap_mode='r')
    m = np.load(d / f'mono_{method}.npy', mmap_mode='r')
    v = np.load(d / 'valid.npy', mmap_mode='r')
    diff = 0
    nodata_leak = 0
    for y0 in range(0, t.shape[0], 1024):
        y1 = min(t.shape[0], y0 + 1024)
        tt, mm = np.asarray(t[y0:y1]), np.asarray(m[y0:y1])
        diff += int((tt != mm).sum())
        nodata_leak += int((tt & ~np.asarray(v[y0:y1])).sum())
    return {'differing_pixels': diff, 'nodata_pixels_marked': nodata_leak,
            'tiled_changed_pixels': int(sum(np.asarray(t[y:y + 1024]).sum() for y in range(0, t.shape[0], 1024)))}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default='C:/Engineering/Cartalyze/Tests/tiled_bench')
    ap.add_argument('--sizes', default='5000x5000,8000x8000')
    ap.add_argument('--budget-mb', type=int, default=256)
    ap.add_argument('--methods', default='baseline,robust')
    ap.add_argument('--child')
    ap.add_argument('--dir')
    ap.add_argument('--method')
    ap.add_argument('--budget', type=int)
    args = ap.parse_args(argv)
    if args.child:
        child(args.child, Path(args.dir), args.method, args.budget)
        return 0
    import psutil
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    budget = args.budget_mb * 2**20
    report = {'synthetic': True, 'budget_bytes': budget, 'host': {'platform': platform.platform(),
              'cpu_count': os.cpu_count(), 'ram_total_bytes': psutil.virtual_memory().total}, 'runs': []}
    for size in args.sizes.split(','):
        h, w = (int(x) for x in size.split('x'))
        d = out / f'data_{h}x{w}'
        d.mkdir(exist_ok=True)
        t0 = time.perf_counter()
        generate(d, h, w)
        gen_s = time.perf_counter() - t0
        for method in args.methods.split(','):
            entry = {'size': f'{h}x{w}', 'megapixels': h * w / 1e6, 'method': method, 'generate_seconds': gen_s}
            entry['tiled'] = run_child('tiled', d, method, budget)
            avail = psutil.virtual_memory().available
            need = h * w * MONO_MAX_BYTES_PER_PIXEL
            if need < 0.6 * avail:
                entry['mono'] = run_child('mono', d, method, budget)
                if 'error' not in entry['mono'] and 'error' not in entry['tiled']:
                    entry['comparison'] = compare(d, method)
            else:
                entry['mono'] = {'skipped': f'оценка {need / 2**30:.1f} ГиБ > 60 % доступной памяти'}
            report['runs'].append(entry)
            print(json.dumps(entry, ensure_ascii=False))
        for f in d.glob('*.npy'):                      # данные синтетические и большие — не храним
            f.unlink()
        d.rmdir()
    (out / 'tiled_bench.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# CT-19 / CT-24 — блочная обработка против монолитного эталона (СИНТЕТИКА)', '',
             f"Бюджет блочного режима: {args.budget_mb} МиБ. Хост: {report['host']['platform']}, "
             f"{report['host']['cpu_count']} потоков, ОЗУ {report['host']['ram_total_bytes'] / 2**30:.1f} ГиБ.", '',
             '| Размер | Мпикс | Метод | Режим | Время, с | Пик памяти, МиБ | Полос×строк | Расхождение, пикс | NoData помечено |',
             '|---|---|---|---|---|---|---|---|---|']
    for e in report['runs']:
        for mode in ('tiled', 'mono'):
            r = e[mode]
            if 'skipped' in r or 'error' in r:
                lines.append(f"| {e['size']} | {e['megapixels']:.0f} | {e['method']} | {mode} | — | — | — | "
                             f"{r.get('skipped') or 'ошибка'} | — |")
                continue
            peak = r.get('peak_wset_bytes') or r.get('peak_rss_polled_bytes')
            cmp = e.get('comparison', {})
            lines.append(f"| {e['size']} | {e['megapixels']:.0f} | {e['method']} | {mode} | {r['seconds']:.1f} | "
                         f"{peak / 2**20:.0f} | {str(r.get('strips', '—')) + '×' + str(r.get('strip_rows', '')) if mode == 'tiled' else '—'} | "
                         f"{cmp.get('differing_pixels', '—')} | {cmp.get('nodata_pixels_marked', '—') if mode == 'tiled' else '—'} |")
    lines += ['', 'Пик памяти — пиковый рабочий набор процесса: включает интерпретатор Python, NumPy и OpenCV',
              '(~100–150 МиБ) и страницы memmap-файлов, отображённые в память (их ОС может вытеснить). Поэтому',
              'пик блочного режима выше бюджета рабочих буферов; рост с размером растра в основном из-за отображённых',
              'страниц входа/выхода. Данные синтетические.']
    (out / 'tiled_bench.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
