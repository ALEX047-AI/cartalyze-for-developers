# PyInstaller onedir. Сборка: pyinstaller --noconfirm cartalyze.spec
# Исключены тяжёлые модули Qt, которые приложение не использует.
from pathlib import Path

import sys

STRIP = sys.platform != "win32"   # strip на Windows не поддерживается
block_cipher = None
EXCLUDES = [
    'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets', 'PySide6.QtWebEngineQuick', 'PySide6.QtQml',
    'PySide6.QtQuick', 'PySide6.Qt3DCore', 'PySide6.QtMultimedia', 'PySide6.QtPdf', 'PySide6.QtCharts',
    'PySide6.QtDataVisualization', 'PySide6.QtSql', 'PySide6.QtTest', 'PySide6.QtNetwork',
    'PySide6.QtBluetooth', 'PySide6.QtSensors', 'PySide6.QtOpenGL',
    'tkinter', 'matplotlib', 'scipy', 'pandas', 'IPython', 'pytest', 'unittest.mock',
    'docx', 'pptx', 'lxml', 'PyInstaller',
]

DATAS = [('docs/USER_GUIDE.md', 'docs'), ('THIRD_PARTY_NOTICES.md', '.'), ('cartalyze/locale', 'cartalyze/locale')]
if Path('docs/AI_ASSISTANT.md').is_file():
    DATAS.append(('docs/AI_ASSISTANT.md', 'docs'))
# 2.0: вторая точка входа — консольная cartalyze-cli.exe (selftest, demo, analyze, batch, replay).
a = Analysis(['run_cartalyze.py', 'run_cli.py'], pathex=['.'], binaries=[], datas=DATAS,
             hiddenimports=['cartalyze.cli', 'cartalyze.batch', 'cartalyze.manifest', 'keyring.backends.Windows',
                            'cartalyze.reconstruction', 'cartalyze.cv_classify', 'cartalyze.cv_segment',
                            'cartalyze.cv_features', 'cartalyze.cv_model_data', 'cartalyze.events', 'cartalyze.jobs', 'cartalyze.settings',
                            'cartalyze.registration2', 'cartalyze.gui.dialogs2', 'cartalyze.gui.changes_panel',
                            'cartalyze.gui.measure_panel', 'cartalyze.gui.shell', 'cartalyze.gui.mapheader'],
             hookspath=[], runtime_hooks=[],
             excludes=EXCLUDES, cipher=block_cipher, noarchive=False)
# Убираем проверенно ненужное: переводы Qt и библиотеку Qt6Pdf (QtPdf не импортируется).
_DROP = (
    'translations/', 'libQt6Pdf',
    # 2.0: видео-кодеки OpenCV и программный OpenGL Qt не используются (3D-просмотр рисуется QPainter)
    'opencv_videoio_ffmpeg', 'opengl32sw',
    # встраиваемые платформы Qt и тема GTK3 с её системными библиотеками (на десктопе нужны xcb/wayland/offscreen)
    'libqeglfs', 'libqlinuxfb', 'libqminimal', 'libqvkkhr', 'libqvnc', 'egldeviceintegrations', 'libQt6EglFS',
    'platformthemes/libqgtk3', 'libgtk-3', 'libgdk-3', 'libatk', 'libcairo', 'libepoxy', 'libgdk_pixbuf',
    # форматы изображений, не используемые приложением
    'libqpdf', 'libqicns', 'libqwbmp', 'libqtga', 'libqico',
    # тестовые модули NumPy
    '_multiarray_tests', '_umath_tests', '_rational_tests', '_struct_ufunc_tests', '_operand_flag_tests',
)
a.datas = [d for d in a.datas if not any(x in d[0].replace('\\', '/') for x in _DROP)]
a.binaries = [b for b in a.binaries if not any(x in b[0].replace('\\', '/') for x in _DROP)]
pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
ICON = 'packaging/cartalyze.ico' if Path('packaging/cartalyze.ico').is_file() else None
gui_scripts = [s for s in a.scripts if s[0] != 'run_cli']
cli_scripts = [s for s in a.scripts if s[0] != 'run_cartalyze']
exe = EXE(pyz, gui_scripts, [], exclude_binaries=True, name='Cartalyze', debug=False, strip=STRIP,
          upx=False, console=False, icon=ICON)
exe_cli = EXE(pyz, cli_scripts, [], exclude_binaries=True, name='cartalyze-cli', debug=False, strip=STRIP,
              upx=False, console=True, icon=ICON)
coll = COLLECT(exe, exe_cli, a.binaries, a.zipfiles, a.datas, strip=STRIP, upx=False, name='Cartalyze')
