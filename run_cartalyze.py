"""Точка входа для сборки PyInstaller и запуска из исходников."""
import sys

from cartalyze.gui.app import main

if __name__ == '__main__':
    sys.exit(main())
