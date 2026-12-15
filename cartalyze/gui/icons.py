"""Иконки интерфейса: оригинальные линейные SVG проекта (24×24, контур 1.8), перекрашиваются под тему.

Иконки нарисованы для Cartalyze и не заимствованы из сторонних наборов; условия распространения
определяются лицензией проекта (задаётся владельцем репозитория).
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

PATHS = {
    'new': '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M12 11v6M9 14h6"/>',
    'open': '<path d="M3 7h6l2 2h10v10H3z"/>',
    'save': '<path d="M5 3h12l3 3v15H5z"/><path d="M8 3v5h8V3M8 21v-7h8v7"/>',
    'import': '<path d="M12 4v10M8 10l4 4 4-4M4 19h16"/>',
    'export': '<path d="M12 15V5M8 9l4-4 4 4M4 19h16"/>',
    'pan': '<path d="M12 3v18M3 12h18M12 3l-3 3M12 3l3 3M12 21l-3-3M12 21l3-3M3 12l3-3M3 12l3 3M21 12l-3-3M21 12l-3 3"/>',
    'zoom_in': '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21M10.5 7.5v6M7.5 10.5h6"/>',
    'zoom_out': '<circle cx="10.5" cy="10.5" r="6.5"/><path d="M15.5 15.5L21 21M7.5 10.5h6"/>',
    'fit': '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    'measure': '<path d="M3 17L17 3l4 4L7 21z"/><path d="M7 13l2 2M10 10l2 2M13 7l2 2"/>',
    'register': '<circle cx="12" cy="12" r="3"/><path d="M12 3v4M12 17v4M3 12h4M17 12h4"/>',
    'compare': '<rect x="3" y="5" width="11" height="11"/><rect x="10" y="9" width="11" height="11"/>',
    'view3d': '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M12 12l8-4.5M12 12v9M12 12L4 7.5"/>',
    'layers': '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
    'roi': '<rect x="4" y="5" width="16" height="14" stroke-dasharray="3 2.5"/>',
    'note': '<path d="M5 4h14v11h-6l-4 4v-4H5z"/>',
    'settings': '<path d="M4 7h10M18 7h2M4 17h2M10 17h10"/><circle cx="16" cy="7" r="2"/><circle cx="8" cy="17" r="2"/>',
    'help': '<circle cx="12" cy="12" r="9"/><path d="M9.5 9.5a2.5 2.5 0 015 .5c0 1.7-2.5 2-2.5 3.5M12 17v.5"/>',
    'assistant': '<path d="M4 5h16v11h-7l-5 4v-4H4z"/><path d="M8 10h8M8 13h5"/>',
    'research': '<path d="M9 3v6l-5 9a2 2 0 002 3h12a2 2 0 002-3l-5-9V3M8 3h8M7 15h10"/>',
    'raster': '<rect x="4" y="4" width="16" height="16"/><path d="M4 14l5-5 4 4 3-3 4 4"/>',
    'vector': '<path d="M5 18L9 6l6 8 4-9"/><circle cx="5" cy="18" r="1.5"/><circle cx="9" cy="6" r="1.5"/><circle cx="15" cy="14" r="1.5"/><circle cx="19" cy="5" r="1.5"/>',
    'folder_recent': '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    'demo': '<path d="M8 5v14l11-7z"/>',
    'single': '<rect x="4" y="5" width="16" height="14"/>',
    'side': '<rect x="3" y="5" width="8" height="14"/><rect x="13" y="5" width="8" height="14"/>',
    'overlay': '<rect x="3" y="5" width="12" height="12"/><rect x="9" y="9" width="12" height="12"/>',
    'slider': '<rect x="4" y="5" width="16" height="14"/><path d="M12 3v18M9 10l-2 2 2 2M15 10l2 2-2 2"/>',
    'changes': '<rect x="4" y="5" width="16" height="14"/><path d="M8 9h4v4H8zM14 12l3 3"/>',
    'points': '<rect x="4" y="5" width="16" height="14"/><circle cx="9" cy="10" r="1.5"/><circle cx="15" cy="14" r="1.5"/><path d="M9 10l6 4"/>',
    'engines': '<rect x="6" y="6" width="12" height="12"/><path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/>',
    'timeline': '<path d="M3 12h18M7 8v8M12 6v12M17 9v6"/>',
    'results': '<path d="M4 5h16v14H4zM4 10h16M10 5v14"/>',
    'messages': '<path d="M4 5h16v11H9l-4 3v-3H4z"/>',
    'tasks': '<path d="M5 6l2 2 3-3M13 7h7M5 13l2 2 3-3M13 14h7M5 20h2M13 20h7"/>',
    'play': '<path d="M8 5v14l11-7z"/>',
    'docs': '<path d="M5 3h10l4 4v14H5z"/><path d="M9 11h6M9 15h6M9 7h3"/>',
}

LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<rect x="6" y="14" width="34" height="34" fill="none" stroke="{a}" stroke-width="3"/>'
    '<rect x="24" y="22" width="34" height="34" fill="{a}" fill-opacity="0.18" stroke="{a}" stroke-width="3"/>'
    '<path d="M24 22v20h-18" fill="none" stroke="{t}" stroke-width="3" stroke-linejoin="round" opacity="0.0"/>'
    '<path d="M30 46l8-9 6 6 8-10" fill="none" stroke="{t}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>'
    '</svg>')


def _render(svg: str, size: int) -> QPixmap:
    renderer = QSvgRenderer(QByteArray(svg.encode('utf-8')))
    pm = QPixmap(size * 2, size * 2)          # 2× для чёткости на HiDPI
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    renderer.render(p)
    p.end()
    pm.setDevicePixelRatio(2.0)
    return pm


def icon(name: str, color: str, size: int = 20) -> QIcon:
    """Иконка заданного цвета; для неактивного состояния QIcon строит затемнённый вариант."""
    body = PATHS[name]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    return QIcon(_render(svg, size))


def logo_pixmap(accent: str, text: str, size: int = 72) -> QPixmap:
    return _render(LOGO_SVG.format(a=accent, t=text), size)
