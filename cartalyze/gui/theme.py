"""Визуальная система Cartalyze (Concept D Final): плотный инженерный стиль, токены из утверждённого прототипа.

Токены перенесены из `src/index.css` дизайн-архива (--cz-*): bg, bg2, panel, panel2, raised, hover, line, line2,
text, dim, mute, accent, accent2, onaccent, warn, err, ok, blue, violet. Старые имена (field, border, muted…) —
псевдонимы для остального кода.
"""


def _mix(a: str, b: str, k: float) -> str:
    """Смесь цветов a·k + b·(1−k) в hex — для полупрозрачных заливок Concept D (accent/15 и т. п.)."""
    pa = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    pb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(x * k + y * (1 - k)):02x}' for x, y in zip(pa, pb))


_DARK = dict(bg='#15181d', bg2='#1a1d23', panel='#20242b', panel2='#262b33', raised='#2c323b', hover='#343b46',
             line='#2c323b', line2='#3c4450', text='#e3e7ed', dim='#929ca9', mute='#69727e', accent='#36b5a5',
             accent2='#2a8f83', onaccent='#0d1214', warn='#e5ad54', err='#db6268', ok='#63b87a', blue='#5b8fd6',
             violet='#8e86d8')
_LIGHT = dict(bg='#eef0f3', bg2='#f6f7f9', panel='#ffffff', panel2='#f8f9fb', raised='#eceff3', hover='#e4e8ee',
              line='#d4d9e0', line2='#c2c9d2', text='#1c2128', dim='#58616c', mute='#808994', accent='#188c7e',
              accent2='#127468', onaccent='#ffffff', warn='#ac781c', err='#bc3e46', ok='#24844a', blue='#2c6ab2',
              violet='#645ab4')


def _palette(t: dict) -> dict:
    p = dict(t)
    p.update(field=t['bg2'], border=t['line2'], muted=t['dim'], accent_hover=t['accent2'], accent_text=t['onaccent'],
             accent_soft=_mix(t['accent'], t['panel'], 0.15), sel=_mix(t['accent'], t['panel'], 0.12),
             danger=t['err'], map_bg=t['bg2'] if t is _LIGHT else '#101317')
    return p


PALETTES = {'dark': _palette(_DARK), 'light': _palette(_LIGHT)}
FONT = '"Segoe UI", "Inter", "Noto Sans", "DejaVu Sans", sans-serif'

_TEMPLATE = """
* {{ font-family: {font}; font-size: 12px; }}
QWidget {{ background-color: {bg}; color: {text}; }}
QMainWindow, QDialog {{ background-color: {bg}; }}
QFrame#panel, QWidget#panel {{ background-color: {panel}; }}
QLabel#panelhead {{ background-color: {panel2}; color: {dim}; font-size: 10px; font-weight: 600; padding: 4px 8px; border-bottom: 1px solid {line}; }}
QLabel#kv {{ color: {mute}; font-size: 10px; font-weight: 600; }}
QFrame#card {{ background-color: {panel}; border: 1px solid {line2}; border-radius: 2px; }}
QFrame#hline {{ background-color: {line}; border: 0; }}
QPushButton[startaction="true"] {{ text-align: left; padding: 6px 10px; border-color: {line}; background-color: {bg2}; }}
QPushButton[startaction="true"]:hover {{ border-color: {accent}; background-color: {hover}; }}
QPushButton[primary="true"][startaction="true"] {{ background-color: {accent}; color: {onaccent}; border-color: {accent}; }}
QLabel#ok {{ color: {ok}; }}
QLabel#warn {{ color: {warn}; }}
QLabel#err {{ color: {err}; }}
QLabel#mono {{ font-family: 'JetBrains Mono', 'DejaVu Sans Mono', Consolas, monospace; }}
QLabel {{ background: transparent; }}
QLabel#muted {{ color: {muted}; }}
QLabel#title {{ font-size: 16px; font-weight: 600; letter-spacing: 2px; }}
QLabel#h2 {{ font-size: 15px; font-weight: 600; }}
QLabel#hint {{ background-color: {accent_soft}; color: {text}; padding: 6px 10px; border-left: 3px solid {accent}; }}
QLabel#badge {{ color: {muted}; border: 1px solid {border}; padding: 1px 6px; }}
QPushButton {{ background-color: {panel2}; border: 1px solid {line2}; border-radius: 2px; padding: 3px 10px; min-height: 18px; }}
QPushButton:hover {{ background-color: {hover}; }}
QPushButton:pressed {{ background-color: {sel}; }}
QPushButton:checked {{ background-color: {accent_soft}; border-color: {accent}; color: {text}; }}
QPushButton:focus {{ border-color: {accent}; }}
QPushButton:disabled {{ color: {muted}; background-color: {bg}; }}
QPushButton[primary="true"] {{ background-color: {accent}; border-color: {accent}; color: {accent_text}; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background-color: {accent_hover}; }}
QPushButton[primary="true"]:disabled {{ background-color: {border}; border-color: {border}; color: {muted}; }}
QPushButton[flat="true"] {{ background: transparent; border-color: transparent; text-align: left; padding: 6px 8px; }}
QPushButton[flat="true"]:hover {{ background-color: {hover}; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ background-color: {field}; border: 1px solid {border}; border-radius: 3px;
    padding: 2px 6px; min-height: 18px; selection-background-color: {accent}; selection-color: {accent_text}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {accent}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {muted}; }}
QComboBox::drop-down {{ border: 0; width: 20px; }}
QComboBox QAbstractItemView {{ background-color: {panel}; border: 1px solid {border}; selection-background-color: {sel}; selection-color: {text}; }}
QCheckBox {{ spacing: 6px; background: transparent; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {border}; border-radius: 2px; background: {field}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
QAbstractItemView, QTextEdit, QPlainTextEdit {{ background-color: {panel}; alternate-background-color: {field};
    border: 1px solid {border}; selection-background-color: {sel}; selection-color: {text}; outline: 0; }}
QTableView {{ gridline-color: {border}; }}
QHeaderView::section {{ background-color: {field}; color: {muted}; border: 0; border-bottom: 1px solid {border};
    padding: 4px 8px; font-weight: 600; }}
QListWidget::item {{ padding: 5px 8px; }}
QListWidget::item:hover {{ background-color: {hover}; }}
QTreeWidget::item {{ padding: 3px 4px; }}
QMenuBar {{ background-color: {bg}; border-bottom: 1px solid {border}; }}
QMenuBar::item {{ padding: 4px 10px; background: transparent; }}
QMenuBar::item:selected {{ background-color: {hover}; }}
QMenu {{ background-color: {panel}; border: 1px solid {border}; padding: 4px 0; }}
QMenu::item {{ padding: 5px 24px 5px 14px; }}
QMenu::item:selected {{ background-color: {sel}; }}
QMenu::separator {{ height: 1px; background: {border}; margin: 4px 0; }}
QToolBar {{ background-color: {panel}; border: 0; border-bottom: 1px solid {line}; spacing: 2px; padding: 2px 6px; }}
QToolBar::separator {{ width: 1px; background: {border}; margin: 4px 6px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 3px; padding: 4px; }}
QToolButton:hover {{ background-color: {hover}; }}
QToolButton:checked {{ background-color: {accent_soft}; border-color: {accent}; }}
QToolButton:disabled {{ opacity: 0.4; }}
QToolButton::menu-indicator {{ image: none; }}
QStatusBar {{ background-color: {panel}; border-top: 1px solid {border}; color: {muted}; }}
QStatusBar QLabel {{ color: {muted}; padding: 0 8px; }}
QStatusBar::item {{ border: 0; }}
QDockWidget {{ titlebar-close-icon: none; }}
QDockWidget::title {{ background-color: {panel2}; border-bottom: 1px solid {line}; padding: 4px 8px; font-size: 10px; font-weight: 600; text-transform: uppercase; }}
QTabWidget::pane {{ border: 0; border-top: 1px solid {border}; }}
QTabBar::tab {{ background: transparent; color: {muted}; padding: 5px 10px; border: 0; border-bottom: 2px solid transparent; }}
QTabBar::tab:hover {{ color: {text}; }}
QTabBar::tab:selected {{ color: {text}; border-bottom: 2px solid {accent}; }}
QSplitter::handle {{ background-color: {border}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QGraphicsView {{ background-color: {map_bg}; border: 1px solid {border}; }}
QProgressBar {{ background-color: {field}; border: 1px solid {border}; border-radius: 2px; text-align: center; min-height: 14px; }}
QProgressBar::chunk {{ background-color: {accent}; }}
QSlider::groove:horizontal {{ height: 3px; background: {border}; }}
QSlider::handle:horizontal {{ background: {accent}; width: 12px; margin: -5px 0; border-radius: 6px; }}
QScrollBar:vertical {{ width: 10px; background: transparent; }}
QScrollBar::handle:vertical {{ background: {border}; min-height: 24px; border-radius: 4px; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; }}
QScrollBar::handle:horizontal {{ background: {border}; min-width: 24px; border-radius: 4px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QToolTip {{ background-color: {panel}; color: {text}; border: 1px solid {border}; padding: 4px 6px; }}
"""


def stylesheet(name: str) -> str:
    return _TEMPLATE.format(font=FONT, **PALETTES[name])
