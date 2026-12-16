"""Вспомогательный декодер TIFF для окружения venv_data (tifffile + imagecodecs).

Нужен для файлов, которые tifffile без imagecodecs не декодирует (например, Copernicus DEM:
DEFLATE + floating-point predictor 3). Читает первую страницу (или окно строк/столбцов) и пишет
.npy и JSON с тегами привязки. Запуск:
    venv_data/Scripts/python.exe -I tools/dataset/decode_tiff.py IN.tif OUT.npy [r0 r1 c0 c1]
"""
import json
import sys

import numpy as np
import tifffile


def main(argv):
    src, out = argv[0], argv[1]
    win = [int(v) for v in argv[2:6]] if len(argv) >= 6 else None
    with tifffile.TiffFile(src) as tf:
        page = tf.pages[0]
        arr = page.asarray()
        tags = {str(k): list(page.tags[k].value) if hasattr(page.tags[k].value, '__len__')
                and not isinstance(page.tags[k].value, str) else page.tags[k].value
                for k in (33550, 33922, 34264, 34735, 34736, 34737, 42113) if k in page.tags}
    if win:
        r0, r1, c0, c1 = win
        arr = arr[r0:r1, c0:c1]
    np.save(out, np.ascontiguousarray(arr))
    with open(out + '.json', 'w', encoding='utf-8') as f:
        json.dump({'shape': list(arr.shape), 'dtype': str(arr.dtype), 'window': win, 'tags': tags}, f, default=str)


if __name__ == '__main__':
    main(sys.argv[1:])
