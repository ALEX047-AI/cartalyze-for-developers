"""Генерация packaging/cartalyze.ico из логотипа приложения (gui/icons.LOGO_SVG)."""
import io
import os
import sys
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image  # noqa: E402
from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from cartalyze.gui.icons import logo_pixmap  # noqa: E402

pm = logo_pixmap('#36b5a5', '#e3e7ed', 256)
buf = QBuffer()
buf.open(QIODevice.WriteOnly)
pm.save(buf, 'PNG')
img = Image.open(io.BytesIO(bytes(buf.data()))).convert('RGBA')
out = Path(__file__).resolve().parents[1] / 'packaging' / 'cartalyze.ico'
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print(out, out.stat().st_size)
