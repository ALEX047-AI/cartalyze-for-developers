"""Визуальная система Cartalyze: плоский инженерный стиль, одна палитра на тему, без градиентов."""
PALETTES = {
    'dark': dict(bg='#14171c', panel='#1b1f26', field='#232831', border='#323945', text='#e6e9ee', muted='#8b95a3',
                 accent='#2fb7a4', accent_hover='#3ccbb7', accent_text='#06201c', accent_soft='#1d3b38',
                 hover='#2a303a', sel='#25423f', danger='#e5534b', warn='#d9a441', map_bg='#101317'),
    'light': dict(bg='#eef1f4', panel='#ffffff', field='#f6f8fa', border='#cdd4dc', text='#1b2128', muted='#5f6b78',
                  accent='#0b8a7a', accent_hover='#0a7466', accent_text='#ffffff', accent_soft='#d5efeb',
                  hover='#e2e7ec', sel='#cfeae6', danger='#c93c35', warn='#a8700d', map_bg='#e4e8ec'),
}
FONT = '"Segoe UI", "Inter", "Noto Sans", "DejaVu Sans", sans-serif'

_TEMPLATE = """
* {{ font-family: {font}; font-size: 13px; }}
QWidget {{ background-color: {bg}; color: {text}; }}
QMainWindow, QDialog {{ background-color: {bg}; }}
QLabel {{ background: transparent; }}
QLabel#muted {{ color: {muted}; }}
QLabel#title {{ font-size: 26px; font-weight: 600; }}
QLabel#h2 {{ font-size: 15px; font-weight: 600; }}
QLabel#hint {{ background-color: {accent_soft}; color: {text}; padding: 6px 10px; border-left: 3px solid {accent}; }}
QLabel#badge {{ color: {muted}; border: 1px solid {border}; padding: 1px 6px; }}
QPushButton {{ background-color: {field}; border: 1px solid {border}; border-radius: 3px; padding: 5px 12px; min-height: 20px; }}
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
    padding: 4px 8px; min-height: 20px; selection-background-color: {accent}; selection-color: {accent_text}; }}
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
QToolBar {{ background-color: {panel}; border: 0; border-bottom: 1px solid {border}; spacing: 2px; padding: 3px 6px; }}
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
QDockWidget::title {{ background-color: {panel}; border-bottom: 1px solid {border}; padding: 6px 10px; font-weight: 600; }}
QTabWidget::pane {{ border: 0; border-top: 1px solid {border}; }}
QTabBar::tab {{ background: transparent; color: {muted}; padding: 7px 14px; border: 0; border-bottom: 2px solid transparent; }}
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
