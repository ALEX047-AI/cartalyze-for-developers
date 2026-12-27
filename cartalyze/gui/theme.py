"""Визуальная система Cartalyze (Concept D): плотный инженерный стиль, токены утверждённого макета.

Токены перенесены из шаблона макетов S01–S13 (`--bg0…--bg3`, `--line`, `--tx…--tx3`, `--acc`, `--ep-a/b`, `--gcp`,
классы изменений `--c-*`). Старые имена (bg, panel, field, border, muted, dim, mute…) — псевдонимы для остального кода.
"""


def _mix(a: str, b: str, k: float) -> str:
    """Смесь цветов a·k + b·(1−k) в hex — для полупрозрачных заливок Concept D (accent/14 и т. п.)."""
    pa = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    pb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return '#' + ''.join(f'{round(x * k + y * (1 - k)):02x}' for x, y in zip(pa, pb, strict=True))


# bg0 — верхняя панель и строка состояния; bg (=bg1) — панели; bg2 — поля и сегменты; raised/hover (=bg3).
_DARK = dict(bg0='#0d0f12', bg='#14171b', bg2='#1b1f24', panel='#14171b', panel2='#1b1f24', raised='#252a31',
             hover='#252a31', line='#262b31', line2='#343b43', text='#e8eaed', dim='#b0b8c0', mute='#8c96a0',
             accent='#2cc9ad', accent2='#24a993', onaccent='#03241e', warn='#f0bb4a', err='#ff6b7a', ok='#45d19a',
             blue='#4cb2ff', violet='#bb98ff', vp='#0b0d0f', field='#1b1f24', ep_a='#d6ad6f', ep_b='#2cc9ad',
             on_ep_a='#1d1407', gcp='#ffb547', c_built='#ff8c42', c_drain='#e2c84f', c_accr='#4cb2ff',
             c_eros='#ff5b96', c_road='#bb98ff', seg_on='#252a31')
_LIGHT = dict(bg0='#ffffff', bg='#fbfbfc', bg2='#f1f3f5', panel='#fbfbfc', panel2='#f1f3f5', raised='#e7eaee',
              hover='#e7eaee', line='#e2e6ea', line2='#cfd5db', text='#13171b', dim='#434d57', mute='#5a656f',
              accent='#08806d', accent2='#066a5a', onaccent='#ffffff', warn='#956300', err='#c9283d', ok='#127f4b',
              blue='#1a73c9', violet='#6f43d8', vp='#e7eaed', field='#ffffff', ep_a='#8f5f1c', ep_b='#08806d',
              on_ep_a='#ffffff', gcp='#b45f00', c_built='#de5f17', c_drain='#9a8110', c_accr='#1a73c9',
              c_eros='#cb2b63', c_road='#6f43d8', seg_on='#ffffff')


def _palette(t: dict) -> dict:
    p = dict(t)
    base = t['panel']
    p.update(border=t['line2'], muted=t['dim'], accent_hover=t['accent2'], accent_text=t['onaccent'],
             accent_soft=_mix(t['accent'], base, 0.14), accent_line=_mix(t['accent'], base, 0.5),
             sel=_mix(t['accent'], base, 0.12), danger=t['err'], map_bg=t['vp'],
             warn_soft=_mix(t['warn'], base, 0.15), ok_soft=_mix(t['ok'], base, 0.15))
    return p


PALETTES = {'dark': _palette(_DARK), 'light': _palette(_LIGHT)}
FONT = '"Golos Text", "Segoe UI", "Inter", "Noto Sans", "DejaVu Sans", sans-serif'
MONO = '"JetBrains Mono", Consolas, "DejaVu Sans Mono", monospace'

# Цвета классов/легенд на карте (ключи палитры)
CHANGE_COLORS = ('c_built', 'c_drain', 'c_accr', 'c_eros', 'c_road')

_TEMPLATE = """
* {{ font-family: {font}; font-size: 12px; }}
QWidget {{ background-color: {bg}; color: {text}; }}
QMainWindow, QDialog {{ background-color: {bg}; }}
QFrame#panel, QWidget#panel {{ background-color: {panel}; }}
QLabel#panelhead {{ background-color: {panel2}; color: {mute}; font-size: 10px; font-weight: 600; padding: 4px 8px; border-bottom: 1px solid {line}; }}
QLabel#kv, QLabel#cap {{ color: {mute}; font-size: 10px; font-weight: 600; letter-spacing: 1px; }}
QFrame#card {{ background-color: {panel}; border: 1px solid {line2}; border-radius: 2px; }}
QFrame#hline {{ background-color: {line}; border: 0; }}
QFrame#vline {{ background-color: {line2}; border: 0; }}
QPushButton[startaction="true"] {{ text-align: left; padding: 6px 12px; border-color: {line2}; background-color: {bg2}; min-height: 22px; }}
QPushButton[startaction="true"]:hover {{ border-color: {accent}; background-color: {hover}; }}
QPushButton[primary="true"][startaction="true"] {{ background-color: {accent}; color: {onaccent}; border-color: {accent}; }}
QLabel#ok {{ color: {ok}; }}
QLabel#warn {{ color: {warn}; }}
QLabel#err {{ color: {err}; }}
QLabel#mono {{ font-family: {mono}; }}
QLabel {{ background: transparent; }}
QLabel#muted {{ color: {mute}; }}
QLabel#title {{ font-size: 16px; font-weight: 600; letter-spacing: 2px; }}
QLabel#h2 {{ font-size: 14px; font-weight: 600; }}
QLabel#hint {{ background: transparent; color: {mute}; padding: 0 10px; }}
QLabel#badge, QLabel#tag {{ color: {dim}; background-color: {bg2}; border: 1px solid {line}; border-radius: 3px; padding: 0 6px; font-family: {mono}; font-size: 10px; }}
QPushButton {{ background-color: {bg2}; border: 1px solid {line2}; border-radius: 5px; padding: 3px 10px; min-height: 20px; }}
QPushButton:hover {{ background-color: {hover}; }}
QPushButton:pressed {{ background-color: {sel}; }}
QPushButton:checked {{ background-color: {accent_soft}; border-color: {accent}; color: {text}; }}
QPushButton:focus {{ border-color: {accent}; }}
QPushButton:disabled {{ color: {mute}; background-color: {bg}; }}
QPushButton[primary="true"] {{ background-color: {accent}; border-color: {accent}; color: {accent_text}; font-weight: 600; }}
QPushButton[primary="true"]:hover {{ background-color: {accent_hover}; }}
QPushButton[primary="true"]:disabled {{ background-color: {line2}; border-color: {line2}; color: {mute}; }}
QPushButton[flat="true"] {{ background: transparent; border-color: transparent; text-align: left; padding: 6px 8px; }}
QPushButton[flat="true"]:hover {{ background-color: {hover}; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ background-color: {field}; border: 1px solid {line2}; border-radius: 4px;
    padding: 2px 6px; min-height: 18px; selection-background-color: {accent}; selection-color: {accent_text}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {accent}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {mute}; }}
QComboBox::drop-down {{ border: 0; width: 20px; }}
QComboBox QAbstractItemView {{ background-color: {panel}; border: 1px solid {line2}; selection-background-color: {sel}; selection-color: {text}; }}
QCheckBox {{ spacing: 6px; background: transparent; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1px solid {line2}; border-radius: 3px; background: {field}; }}
QCheckBox::indicator:checked {{ background: {accent}; border-color: {accent}; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {line2}; border-radius: 8px; background: {field}; }}
QRadioButton::indicator:checked {{ background: {accent}; border: 4px solid {field}; outline: 1px solid {accent}; }}
QRadioButton::indicator:disabled {{ background: {bg2}; }}
QAbstractItemView, QTextEdit, QPlainTextEdit {{ background-color: {panel}; alternate-background-color: {bg2};
    border: 1px solid {line}; selection-background-color: {sel}; selection-color: {text}; outline: 0; }}
QTableView {{ gridline-color: {line}; }}
QTableView::item {{ padding: 0 4px; }}
QHeaderView::section {{ background-color: {bg2}; color: {mute}; border: 0; border-bottom: 1px solid {line};
    padding: 4px 8px; font-weight: 600; font-size: 10px; }}
QListWidget::item {{ padding: 5px 8px; }}
QListWidget::item:hover {{ background-color: {hover}; }}
QTreeWidget::item {{ padding: 3px 4px; }}
QMenuBar {{ background-color: {bg0}; border-bottom: 1px solid {line}; }}
QMenuBar::item {{ padding: 4px 10px; background: transparent; }}
QMenuBar::item:selected {{ background-color: {hover}; }}
QMenu {{ background-color: {panel}; border: 1px solid {line2}; padding: 4px 0; }}
QMenu::item {{ padding: 5px 24px 5px 14px; }}
QMenu::item:selected {{ background-color: {sel}; }}
QMenu::item:disabled {{ color: {mute}; }}
QMenu::separator {{ height: 1px; background: {line2}; margin: 4px 0; }}
QToolBar {{ background-color: {panel}; border: 0; border-bottom: 1px solid {line}; spacing: 2px; padding: 2px 6px; }}
QToolBar::separator {{ width: 1px; background: {line2}; margin: 4px 6px; }}
QToolButton {{ background: transparent; border: 1px solid transparent; border-radius: 5px; padding: 4px; color: {text}; }}
QToolButton:hover {{ background-color: {hover}; }}
QToolButton:checked {{ background-color: {accent_soft}; border-color: {accent_line}; }}
QToolButton:disabled {{ color: {mute}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QStatusBar {{ background-color: {bg0}; border-top: 1px solid {line}; color: {text}; min-height: 24px; }}
QStatusBar QLabel {{ color: {text}; padding: 0 8px; font-family: {mono}; font-size: 11px; border-right: 1px solid {line}; }}
QStatusBar QLabel#hint {{ font-family: {font}; color: {mute}; border: 0; }}
QStatusBar::item {{ border: 0; }}
QDockWidget {{ titlebar-close-icon: none; }}
QDockWidget::title {{ background-color: {panel2}; border-bottom: 1px solid {line}; padding: 4px 8px; font-size: 10px; font-weight: 600; }}
QTabWidget::pane {{ border: 0; border-top: 1px solid {line}; }}
QTabBar::tab {{ background: transparent; color: {mute}; padding: 6px 10px; border: 0; border-bottom: 2px solid transparent; font-weight: 600; }}
QTabBar::tab:hover {{ color: {text}; }}
QTabBar::tab:selected {{ color: {text}; border-bottom: 2px solid {accent}; }}
QSplitter::handle {{ background-color: {line}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QSplitter::handle:hover {{ background-color: {accent}; }}
QGraphicsView {{ background-color: {map_bg}; border: 0; }}
QProgressBar {{ background-color: {raised}; border: 0; border-radius: 2px; text-align: center; min-height: 4px; max-height: 6px; }}
QProgressBar::chunk {{ background-color: {accent}; border-radius: 2px; }}
QProgressBar#labeled {{ min-height: 16px; max-height: 18px; font-size: 11px; color: {text}; }}
QSlider::groove:horizontal {{ height: 3px; background: {line2}; }}
QSlider::sub-page:horizontal {{ background: {accent}; height: 3px; }}
QSlider::handle:horizontal {{ background: {accent}; width: 12px; margin: -5px 0; border-radius: 6px; }}
QSlider::handle:horizontal:disabled {{ background: {line2}; }}
QSlider::sub-page:horizontal:disabled {{ background: {line2}; }}
QScrollBar:vertical {{ width: 10px; background: transparent; }}
QScrollBar::handle:vertical {{ background: {line2}; min-height: 24px; border-radius: 4px; }}
QScrollBar:horizontal {{ height: 10px; background: transparent; }}
QScrollBar::handle:horizontal {{ background: {line2}; min-width: 24px; border-radius: 4px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QToolTip {{ background-color: {panel}; color: {text}; border: 1px solid {line2}; padding: 4px 6px; }}

/* ── Concept D: оболочка ── */
QWidget#topbar {{ background-color: {bg0}; border-bottom: 1px solid {line}; }}
QWidget#topbar QLabel, QWidget#topbar QToolButton {{ background: transparent; }}
QLabel#brand {{ font-weight: 700; font-size: 13px; padding: 0 6px 0 2px; }}
QLabel#crumb {{ color: {dim}; font-weight: 600; font-size: 12px; padding: 0 14px; border-left: 1px solid {line}; }}
QToolButton#projbtn {{ border: 0; border-radius: 0; border-left: 1px solid {line}; border-right: 1px solid {line}; padding: 0 12px; text-align: left; }}
QToolButton#projbtn:hover {{ background-color: {bg2}; }}
QToolButton#wstab {{ border: 0; border-radius: 0; color: {dim}; font-size: 12px; font-weight: 500; padding: 0 10px;
    border-bottom: 2px solid transparent; }}
QToolButton#wstab:hover {{ color: {text}; background-color: {bg2}; }}
QToolButton#wstab:checked {{ color: {text}; font-weight: 600; background-color: {accent_soft}; border-bottom: 2px solid {accent}; }}
QToolButton#wstab:disabled {{ color: {mute}; }}
QWidget#topbar QToolButton#compute {{ background-color: {accent}; color: {onaccent}; font-weight: 600; border-radius: 5px; padding: 4px 12px; border: 0; }}
QWidget#topbar QToolButton#compute:hover {{ background-color: {accent_hover}; }}
QWidget#topbar QToolButton#compute:disabled {{ background-color: {line2}; color: {mute}; }}
QToolButton#iconbtn {{ border: 0; border-radius: 5px; padding: 5px; }}
QToolButton#iconbtn:hover {{ background-color: {raised}; }}
QToolButton#iconbtn:checked {{ background-color: {accent_soft}; }}
QWidget#toolrow {{ background-color: {bg}; border-bottom: 1px solid {line}; }}
QWidget#toolrow QToolButton {{ background: transparent; }}
QToolButton#tool {{ border: 1px solid transparent; border-radius: 5px; padding: 4px 9px 4px 7px; font-size: 12px; font-weight: 500; }}
QToolButton#tool:hover {{ background-color: {raised}; }}
QToolButton#tool:checked {{ background-color: {accent_soft}; border: 1px solid {accent_line}; }}
QFrame#seg {{ background-color: {bg2}; border: 1px solid {line}; border-radius: 6px; }}
QFrame#seg QToolButton {{ border: 1px solid transparent; border-radius: 4px; padding: 3px 8px 3px 6px; font-size: 12px; font-weight: 500; }}
QFrame#seg QToolButton:hover {{ background-color: {raised}; }}
QFrame#seg QToolButton:checked {{ background-color: {seg_on}; border: 1px solid {line2}; border-bottom: 2px solid {accent}; }}
QToolButton#paneltoggle {{ border: 1px solid transparent; border-radius: 5px; padding: 4px 8px; font-size: 12px; }}
QToolButton#paneltoggle:checked {{ background-color: {accent_soft}; border: 1px solid {accent_line}; }}
QLabel#wscap {{ color: {accent}; font-size: 10px; font-weight: 700; letter-spacing: 1px; padding: 0 12px; }}
QWidget#sidepanel {{ background-color: {bg}; }}
QWidget#phd {{ background-color: {bg}; border-bottom: 1px solid {line}; }}
QLabel#phdtitle {{ font-weight: 600; font-size: 13px; }}
QWidget#rail {{ background-color: {bg}; }}
QToolButton#railbtn {{ border: 0; border-radius: 5px; padding: 5px; }}
QToolButton#railbtn:hover {{ background-color: {raised}; }}
QLabel#railtext {{ color: {mute}; font-size: 11px; font-weight: 600; }}
QWidget#pbar {{ background-color: {bg}; border-bottom: 1px solid {line}; }}
QWidget#pbar QLabel, QWidget#pbar QToolButton {{ background: transparent; }}
QLabel#epA {{ background-color: {ep_a}; color: {on_ep_a}; font-family: {mono}; font-weight: 700; font-size: 10px; border-radius: 3px; padding: 1px 5px; }}
QLabel#epB {{ background-color: {ep_b}; color: {onaccent}; font-family: {mono}; font-weight: 700; font-size: 10px; border-radius: 3px; padding: 1px 5px; }}
QLabel#epR {{ background-color: {raised}; color: {text}; font-family: {mono}; font-weight: 700; font-size: 10px; border-radius: 3px; padding: 1px 5px; }}
QLabel#crs {{ color: {mute}; font-family: {mono}; font-size: 10px; }}
QLabel#scale {{ color: {dim}; font-family: {mono}; font-size: 11px; padding: 0 4px; }}
QToolButton#chip {{ border: 0; border-radius: 4px; padding: 2px 8px; color: {mute}; font-size: 11px; font-weight: 500; }}
QToolButton#chip:checked {{ color: {accent}; background-color: {accent_soft}; }}
QToolButton#zoombtn {{ border: 0; border-radius: 4px; padding: 3px; }}
QToolButton#zoombtn:hover {{ background-color: {raised}; }}
QWidget#epochstrip {{ background-color: {bg}; border-top: 1px solid {line}; }}
QWidget#epochstrip QLabel {{ background: transparent; }}
QFrame#epcard {{ background-color: {bg2}; border: 1px solid {line2}; border-radius: 4px; }}
QFrame#epcard QLabel {{ background: transparent; }}
QLabel#delta {{ color: {dim}; font-family: {mono}; font-weight: 600; font-size: 11px; }}
QPushButton#sbtn {{ min-height: 20px; padding: 2px 10px; border-radius: 5px; }}
QWidget#logdrawer {{ background-color: {bg}; border-top: 1px solid {line}; }}

/* ── стартовый экран ── */
QWidget#sxl, QWidget#sxr {{ background-color: {bg}; }}
QWidget#sxc {{ background-color: {sxc}; }}
QWidget#sxc QLabel {{ background: transparent; }}
QWidget#flowstep {{ background: transparent; border-top: 2px solid {line2}; }}
QWidget#flowstep[first="true"] {{ border-top: 2px solid {accent}; }}
QLabel#flownum {{ color: {dim}; font-family: {mono}; font-size: 10px; }}
QLabel#preview {{ background-color: {vp}; border-bottom: 1px solid {line}; color: {mute}; }}
QLabel#envdot {{ border-radius: 3px; min-width: 7px; max-width: 7px; min-height: 7px; max-height: 7px; background-color: {ok}; }}
QLabel#envdot[off="true"] {{ background-color: {mute}; }}
QLabel#envdot[warn="true"] {{ background-color: {warn}; }}
QTableWidget#recent {{ border: 0; background-color: {sxc}; }}
QTableWidget#recent::item {{ padding: 4px 6px; border-bottom: 1px solid {line}; }}
QTableWidget#recent::item:selected {{ background-color: {accent_soft}; color: {text}; }}
/* ---- простой режим 2.1: крупнее шрифт, понятные карточки ---- */
QWidget#steprail {{ background-color: {panel}; border-bottom: 1px solid {line2}; }}
QWidget#steprail QPushButton {{ font-size: 13px; min-height: 26px; padding: 4px 12px; }}
QPushButton#gbrand {{ font-size: 16px; font-weight: 700; color: {accent}; background: transparent; border: 0; }}
QPushButton#gstep {{ font-size: 14px; background: transparent; border: 1px solid transparent; border-radius: 14px; padding: 4px 14px; color: {dim}; }}
QPushButton#gstep:hover {{ background-color: {hover}; }}
QPushButton#gstep:checked {{ background-color: {accent}; color: {onaccent}; font-weight: 600; }}
QLabel#garrow {{ color: {mute}; font-size: 16px; }}
QWidget#guide QLabel {{ font-size: 14px; }}
QWidget#guide QPushButton {{ font-size: 14px; min-height: 28px; padding: 4px 14px; }}
QWidget#guide QRadioButton, QWidget#guide QCheckBox {{ font-size: 14px; }}
QWidget#guide QLineEdit, QWidget#guide QListWidget {{ font-size: 14px; }}
QWidget#guide QRadioButton#gopt {{ font-weight: 600; }}
QWidget#guide QLabel#gtitle {{ font-size: 30px; font-weight: 700; color: {accent}; }}
QWidget#guide QLabel#glead {{ font-size: 15px; color: {dim}; }}
QWidget#guide QLabel#gh1 {{ font-size: 20px; font-weight: 700; }}
QWidget#guide QLabel#gh2 {{ font-size: 15px; font-weight: 600; }}
QWidget#guide QLabel#gsection {{ font-size: 15px; font-weight: 600; }}
QWidget#guide QLabel#gmuted {{ font-size: 13px; color: {mute}; }}
QWidget#guide QLabel#gvalue {{ font-size: 15px; font-weight: 600; }}
QWidget#guide QLabel#gbignum {{ font-size: 21px; font-weight: 700; color: {accent}; }}
QWidget#guide QLabel#gnote {{ font-size: 13px; background-color: {accent_soft}; border-radius: 6px; padding: 8px 10px; }}
QWidget#guide QLabel#gnote[level="poor"] {{ background-color: {warn_soft}; }}
QWidget#guide QLabel#err {{ color: {err}; }}
QWidget#guide QFrame#gcard {{ background-color: {panel}; border: 1px solid {line2}; border-radius: 10px; }}
QWidget#guide QPushButton#gaction {{ text-align: left; font-size: 14px; padding: 12px 16px; border-radius: 10px; background-color: {panel}; border: 1px solid {line2}; }}
QWidget#guide QPushButton#gaction:hover {{ border-color: {accent}; }}
QWidget#guide QPushButton#gaction[primary="true"] {{ background-color: {accent}; color: {onaccent}; border-color: {accent}; font-weight: 600; }}
QWidget#guide QPushButton#gbig {{ font-size: 16px; font-weight: 700; }}
QWidget#guide QLabel#gactiontitle {{ font-size: 17px; font-weight: 700; background: transparent; }}
QWidget#guide QLabel#gactiontext {{ font-size: 13px; background: transparent; }}
QWidget#guide QPushButton#gaction[primary="true"] QLabel {{ color: {onaccent}; }}
"""  # i18n: skip


def stylesheet(name: str) -> str:
    pal = PALETTES[name]
    return _TEMPLATE.format(font=FONT, mono=MONO, sxc=pal['bg0'] if name == 'light' else pal['bg'], **pal)
