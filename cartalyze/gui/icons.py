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

# Concept D: контуры из утверждённого макета (атрибут d пути SVG, 24×24)
D_PATHS = {
    'cursor': 'M5.5 3.5l13 7.6-5.6 1.4-2.6 5.6z',
    'hand': 'M8 12.5V6a1.5 1.5 0 013 0v5 M11 10.5V4.5a1.5 1.5 0 013 0V11 M14 10.5V6.5a1.5 1.5 0 013 0V14a6.5 6.5 0 01-6.5 6.5H10a6 6 0 01-4.9-2.6L3.3 15a1.5 1.5 0 012.4-1.8L8 15.5',
    'zin': 'M10.5 4a6.5 6.5 0 100 13 6.5 6.5 0 000-13z M20 20l-4.8-4.8 M10.5 7.5v6 M7.5 10.5h6',
    'zout': 'M10.5 4a6.5 6.5 0 100 13 6.5 6.5 0 000-13z M20 20l-4.8-4.8 M7.5 10.5h6',
    'gcp': 'M12 2.5v4 M12 17.5v4 M2.5 12h4 M17.5 12h4 M12 6.5a5.5 5.5 0 100 11 5.5 5.5 0 000-11z M12 11a1 1 0 100 2 1 1 0 000-2z',
    'ruler': 'M3 16.5L16.5 3 21 7.5 7.5 21z M7 12.5l2 2 M10 9.5l2 2 M13 6.5l2 2',
    'area': 'M5 18l2-11 8-3 4 9-6 7z M5 18h.01 M7 7h.01 M15 4h.01',
    'roi2': 'M4 7V4h3 M10 4h4 M17 4h3v3 M20 10v4 M20 17v3h-3 M14 20h-4 M7 20H4v-3 M4 14v-4',
    'swipe': 'M4 5h16v14H4z M12 2.5v19 M8.5 10L6.5 12l2 2 M15.5 10l2 2-2 2',
    'changes2': 'M4 4h7v7H4z M13 13h7v7h-7z M14 6.5h2.5A3.5 3.5 0 0120 10v.5 M10 17.5H7.5A3.5 3.5 0 014 14v-.5',
    'blink': 'M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z M12 9.2a2.8 2.8 0 100 5.6 2.8 2.8 0 000-5.6z M3 3l2 2 M21 3l-2 2',
    'link': 'M10 14a4 4 0 005.66 0l3-3a4 4 0 00-5.66-5.66l-1 1 M14 10a4 4 0 00-5.66 0l-3 3a4 4 0 005.66 5.66l1-1',
    'gear': 'M12 9a3 3 0 100 6 3 3 0 000-6z M19.4 13.1a7.7 7.7 0 000-2.2l2-1.5-2-3.5-2.4 1a7.4 7.4 0 00-1.9-1.1L14.8 3h-4l-.3 2.8a7.4 7.4 0 00-1.9 1.1l-2.4-1-2 3.5 2 1.5a7.7 7.7 0 000 2.2l-2 1.5 2 3.5 2.4-1a7.4 7.4 0 001.9 1.1l.3 2.8h4l.3-2.8a7.4 7.4 0 001.9-1.1l2.4 1 2-3.5z',
    'cube': 'M12 2.8l8 4.5v9.4l-8 4.5-8-4.5V7.3z M4 7.3l8 4.5 8-4.5 M12 11.8v9.4',
    'flask': 'M9 3h6 M10 3v6.2L4.6 18.4A1.7 1.7 0 006.1 21h11.8a1.7 1.7 0 001.5-2.6L14 9.2V3 M7.3 15h9.4',
    'chat': 'M4 5h16v11h-9.5L6 20v-4H4z M8 9h8 M8 12h5',
    'exportI': 'M12 14.5V3.5 M7.5 8L12 3.5 16.5 8 M5 12.5V20h14v-7.5',
    'importI': 'M12 3.5v11 M7.5 10L12 14.5 16.5 10 M5 12.5V20h14v-7.5',
    'play': 'M7.5 5v14l11-7z',
    'search': 'M10.5 4a6.5 6.5 0 100 13 6.5 6.5 0 000-13z M20 20l-4.8-4.8',
    'chevD': 'M6.5 9.5l5.5 5.5 5.5-5.5',
    'chevR': 'M9.5 6.5l5.5 5.5-5.5 5.5',
    'chevL': 'M14.5 6.5L9 12l5.5 5.5',
    'more': 'M6 12h.01 M12 12h.01 M18 12h.01',
    'menu': 'M4 6.5h16 M4 12h16 M4 17.5h16',
    'panelL': 'M4 5h16v14H4z M9.5 5v14',
    'panelR': 'M4 5h16v14H4z M14.5 5v14',
    'panelB': 'M4 5h16v14H4z M4 14.5h16',
    'sun': 'M12 8a4 4 0 100 8 4 4 0 000-8z M12 2.5v2 M12 19.5v2 M5.3 5.3l1.4 1.4 M17.3 17.3l1.4 1.4 M2.5 12h2 M19.5 12h2 M5.3 18.7l1.4-1.4 M17.3 6.7l1.4-1.4',
    'moon': 'M19.5 14.5A8 8 0 019.5 4.5a8 8 0 1010 10z',
    'folderD': 'M3 7a1.5 1.5 0 011.5-1.5H9l2 2h8.5A1.5 1.5 0 0121 9v8.5a1.5 1.5 0 01-1.5 1.5h-15A1.5 1.5 0 013 17.5z',
    'chart': 'M4 4v16h16 M8.5 16v-5 M12.5 16V8 M16.5 16v-3',
    'plus': 'M12 5v14 M5 12h14',
    'check': 'M5 12.5l4.5 4.5L19 7.5',
    'x': 'M6.5 6.5l11 11 M17.5 6.5l-11 11',
    'target': 'M12 4a8 8 0 100 16 8 8 0 000-16z M12 1.5v5 M12 17.5v5 M1.5 12h5 M17.5 12h5',
    'history': 'M3.5 12a8.5 8.5 0 102.5-6 M3.5 4v4h4 M12 8v4l3 2',
    'db': 'M12 3.5c4.4 0 8 1.3 8 3s-3.6 3-8 3-8-1.3-8-3 3.6-3 8-3z M4 6.5v11c0 1.7 3.6 3 8 3s8-1.3 8-3v-11 M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3',
    'swap': 'M7 7h12 M15.5 3.5L19 7l-3.5 3.5 M17 17H5 M8.5 13.5L5 17l3.5 3.5',
    'box': 'M4 7.5L12 3l8 4.5v9L12 21l-8-4.5z M12 12l8-4.5 M12 12v9 M12 12L4 7.5',
    'epochs': 'M3 12h18 M7 8v8 M12 6v12 M17 9v6',
    'batch': 'M4 5h11v11H4z M8 9h11v11H8z',
    'listD': 'M8 6h12 M8 12h12 M8 18h12 M4 6h.01 M4 12h.01 M4 18h.01',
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
    if name in D_PATHS:
        return QIcon(_render(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
                             f'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">'
                             f'<path d="{D_PATHS[name]}"/></svg>', size))
    body = PATHS[name]
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
           f'stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">{body}</svg>')
    return QIcon(_render(svg, size))


def mark_pixmap(accent: str, on_accent: str, size: int = 24) -> QPixmap:
    """Знак продукта Concept D: скруглённый квадрат цвета акцента с двумя совмещёнными рамками."""
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><rect width="24" height="24" rx="6" fill="{accent}"/>'
           f'<g transform="translate(4 4) scale(0.6667)" fill="none" stroke="{on_accent}" stroke-width="2">'
           '<rect x="3.5" y="3.5" width="11" height="11" rx="1.6"/><rect x="9.5" y="9.5" width="11" height="11" rx="1.6"/>'
           f'<rect x="9.5" y="9.5" width="5" height="5" fill="{on_accent}" stroke="none"/></g></svg>')
    return _render(svg, size)


def logo_pixmap(accent: str, text: str, size: int = 72) -> QPixmap:
    return _render(LOGO_SVG.format(a=accent, t=text), size)
