"""Простой режим 2.1: стартовый экран, мастер «Сравнить две карты» и пошаговая работа 1–5.

Простой режим — оболочка над тем же окном и тем же ядром: шаги вызывают методы MainWindow (импорт, анализ,
виды результата, экспорт), поэтому результаты, проект и история совпадают с режимом эксперта. Переключение
режимов ничего не пересчитывает и не теряет.
"""
from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..i18n import N_, tr
from .layouts import responsive_row

# (ключ, подпись, что делает шаг) — порядок шагов фиксирован
STEPS = (('maps', N_('Карты'), N_('Выберите старую карту (A) и новую (B)')),
         ('align', N_('Совмещение'), N_('Наложите карты одна на другую')),
         ('compare', N_('Сравнение'), N_('Настройте поиск и найдите изменения')),
         ('changes', N_('Изменения'), N_('Посмотрите, что и где изменилось')),
         ('report', N_('Отчёт'), N_('Сохраните отчёт и результаты')))
STEP_WS = ('data', 'reg', 'cmp', 'chg', 'chg')        # рабочее пространство эксперта под каждым шагом

# чувствительность 1..5 → порог различия (0–255); 3 — значение по умолчанию ядра (20)
SENSITIVITY = {1: 40.0, 2: 30.0, 3: 20.0, 4: 14.0, 5: 10.0}
SENS_TITLES = {1: N_('очень низкая'), 2: N_('низкая'), 3: N_('средняя'), 4: N_('высокая'), 5: N_('очень высокая')}
# тип карт → (метод сравнения, выравнивание яркости)
MAP_KINDS = {'same': ('refined', 'none'), 'different': ('robust', 'histogram')}
VIEWS = (('overlay', N_('Изменения')), ('heatmap', N_('Плотность')), ('swipe', N_('Шторка')), ('blink', N_('Мигание')))
RASTER_FILTER = N_('Карты и снимки (*.tif *.tiff *.png *.jpg *.jpeg);;Все файлы (*)')


def _label(text: str = '', name: str | None = None, wrap: bool = True) -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    return lab


def _indented(widget: QWidget, left: int = 26, bottom: int = 4) -> QWidget:
    """Отступ пояснения под переключателем — полями контейнера, а не самого QLabel (у QLabel с полями и переносом
    высота строк считалась без полей: последняя строка обрезалась при 125–200 %)."""
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(left, 0, 0, bottom)
    lay.addWidget(widget)
    return box


def _button(text: str, primary: bool = False, tip: str = '') -> QPushButton:
    b = QPushButton(text)
    if primary:
        b.setProperty('primary', True)
    if tip:
        b.setToolTip(tip)
    return b


def _card(margin: int = 14) -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName('gcard')
    lay = QVBoxLayout(f)
    lay.setContentsMargins(margin, 10, margin, 10)
    lay.setSpacing(6)
    return f, lay


def guess_year(name: str) -> str:
    from .dialogs2 import _guess_year
    return _guess_year(name)


# ============================================================================== верхняя полоса шагов
class StepRail(QWidget):
    """Полоса шагов 1–5 и общие действия простого режима."""

    step_selected = Signal(int)
    home_requested = Signal()
    save_requested = Signal()
    help_requested = Signal()
    expert_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName('steprail')
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 6, 12, 6)
        lay.setSpacing(6)
        self.home = QPushButton('Cartalyze')
        self.home.setObjectName('gbrand')
        self.home.setToolTip(tr('На стартовый экран'))
        self.home.clicked.connect(self.home_requested)
        lay.addWidget(self.home)
        lay.addSpacing(10)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons: list[QPushButton] = []
        for i, (_key, title, tip) in enumerate(STEPS):
            b = QPushButton(f'{i + 1}  {tr(title)}')
            b.setObjectName('gstep')
            b.setCheckable(True)
            b.setToolTip(tr(tip))
            self.group.addButton(b, i)
            self.buttons.append(b)
            lay.addWidget(b)
            if i < len(STEPS) - 1:
                arrow = QLabel('›')
                arrow.setObjectName('garrow')
                lay.addWidget(arrow)
        self.group.idClicked.connect(self.step_selected)
        lay.addStretch(1)
        self.save = _button(tr('Сохранить'), tip=tr('Сохранить проект · Ctrl+S'))
        self.save.clicked.connect(self.save_requested)
        self.help = _button(tr('Справка'), tip=tr('Руководство пользователя · F1'))
        self.help.clicked.connect(self.help_requested)
        self.expert = _button(tr('Режим эксперта'), tip=tr('Все инструменты и параметры (Concept D) · Ctrl+Shift+E'))
        self.expert.clicked.connect(self.expert_requested)
        for b in (self.save, self.help, self.expert):
            lay.addWidget(b)
        self.done: set[int] = set()

    def set_current(self, index: int) -> None:
        self.buttons[index].setChecked(True)

    def set_done(self, done: set[int]) -> None:
        self.done = set(done)
        for i, (_k, title, _t) in enumerate(STEPS):
            self.buttons[i].setText(f'{"✓" if i in self.done else i + 1}  {tr(title)}')


# ============================================================================== стартовый экран
class ActionCard(QPushButton):
    """Крупная кнопка-карточка: заголовок и пояснение с переносом строк."""

    def __init__(self, title: str, text: str, primary: bool = False) -> None:
        super().__init__()
        self.setObjectName('gaction')
        self.setProperty('primary', primary)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(title)
        self.setToolTip(text)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 12, 16, 12)
        lay.setSpacing(4)
        self.title_label = _label(title, "gactiontitle")
        self.text_label = _label(text, "gactiontext")
        for w in (self.title_label, self.text_label):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            lay.addWidget(w)
        lay.addStretch(1)
        self.setMinimumHeight(96)

    def sizeHint(self):  # noqa: N802 — по содержимому, не по пустому тексту кнопки
        return self.layout().sizeHint()

    def minimumSizeHint(self):  # noqa: N802
        return self.layout().minimumSize()


class WelcomeScreen(QWidget):
    """Стартовый экран простого режима: три крупных действия и недавние проекты."""

    compare_requested = Signal()
    open_requested = Signal(str)
    demo_requested = Signal()
    expert_requested = Signal()
    help_requested = Signal()

    def __init__(self, version: str) -> None:
        super().__init__()
        self.setObjectName('guide')
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        body.setObjectName('welcome')
        scroll.setWidget(body)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        center = QHBoxLayout(body)
        center.setContentsMargins(32, 28, 32, 20)
        inner = QWidget()
        inner.setMaximumWidth(1100)
        center.addWidget(inner, 1)
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(14)
        col.addWidget(_label('Cartalyze', 'gtitle'))
        col.addWidget(_label(tr('Сравнение карт разных лет: программа совмещает две карты и показывает, '
                             'что изменилось на местности.'), 'glead'))
        grid = QGridLayout()
        grid.setSpacing(14)
        self.actions: dict[str, QPushButton] = {}
        items = (('compare', tr('Сравнить две карты'),
                  tr('Выберите старую и новую карту — программа совместит их и покажет изменения.'), True),
                 ('open', tr('Открыть проект'), tr('Продолжить сохранённую работу (файл .czproj).'), False),
                 ('demo', tr('Посмотреть пример'), tr('Готовые учебные карты 1950–2000 годов (синтетические).'), False))
        for i, (key, title, text, primary) in enumerate(items):
            b = ActionCard(title, text, primary)
            self.actions[key] = b
            grid.addWidget(b, 0, i)
        for i in range(3):
            grid.setColumnStretch(i, 1)
        col.addLayout(grid)
        self.actions['compare'].clicked.connect(self.compare_requested)
        self.actions['open'].clicked.connect(lambda: self.open_requested.emit(''))
        self.actions['demo'].clicked.connect(self.demo_requested)
        col.addWidget(_label(tr('Недавние проекты'), 'gsection'))
        self.recent = QListWidget()
        self.recent.setObjectName('grecent')
        self.recent.setMinimumHeight(90)
        self.recent.setMaximumHeight(220)
        self.recent.itemActivated.connect(lambda it: self.open_requested.emit(it.data(Qt.ItemDataRole.UserRole)))
        col.addWidget(self.recent)
        self.recent_empty = _label(tr('Пока пусто: сохранённые проекты появятся здесь.'), 'gmuted')
        col.addWidget(self.recent_empty)
        col.addStretch(1)
        row = QHBoxLayout()
        self.how = _label(tr('Как это работает: 1 Карты → 2 Совмещение → 3 Сравнение → 4 Изменения → 5 Отчёт'), 'gmuted')
        row.addWidget(self.how, 1)
        help_b = _button(tr('Справка'))
        help_b.clicked.connect(self.help_requested)
        expert = _button(tr('Режим эксперта'))
        expert.setToolTip(tr('Полный интерфейс со всеми инструментами и параметрами'))
        expert.clicked.connect(self.expert_requested)
        row.addWidget(help_b)
        row.addWidget(expert)
        col.addLayout(row)
        col.addWidget(_label(tr('Версия {version} · данные обрабатываются на этом компьютере', version=version), 'gmuted'))

    def set_recent(self, paths: list[str]) -> None:
        self.recent.clear()
        for p in paths:
            it = QListWidgetItem(f'{Path(p).stem}  —  {p}')
            it.setData(Qt.ItemDataRole.UserRole, p)
            it.setToolTip(p)
            self.recent.addItem(it)
        self.recent.setVisible(bool(paths))
        self.recent_empty.setVisible(not paths)


# ============================================================================== мастер
class CompareWizard(QDialog):
    """«Сравнить две карты»: два файла (A — старая, B — новая), годы, запуск с рекомендуемыми настройками."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName('guide')
        self.setWindowTitle(tr('Сравнить две карты'))
        self.setMinimumWidth(620)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addWidget(_label(tr('Сравнить две карты'), 'gh1'))
        lay.addWidget(_label(tr('Выберите две карты одной и той же местности. Исходные файлы не изменяются.'), 'gmuted'))
        self.paths: list[QLineEdit] = []
        self.years: list[QLineEdit] = []
        self.infos: list[QLabel] = []
        for title in (tr('Старая карта (A)'), tr('Новая карта (B)')):
            box, bl = _card()
            bl.addWidget(_label(title, 'gh2'))
            row = QHBoxLayout()
            path = QLineEdit()
            path.setPlaceholderText(tr('Файл PNG, JPEG или GeoTIFF'))
            browse = _button(tr('Выбрать…'))
            browse.clicked.connect(lambda _c=False, e=path: self._browse(e))
            year = QLineEdit()
            year.setPlaceholderText(tr('год'))
            year.setMaximumWidth(80)
            year.setToolTip(tr('Год карты (необязательно): подписи и отчёт'))
            row.addWidget(path, 1)
            row.addWidget(year)
            row.addWidget(browse)
            bl.addLayout(row)
            info = _label('', 'gmuted')
            bl.addWidget(info)
            index = len(self.paths)
            path.textChanged.connect(lambda _t, i=index: self._inspect(i))
            self.paths.append(path)
            self.years.append(year)
            self.infos.append(info)
            lay.addWidget(box)
        self.run_now = QCheckBox(tr('Сразу найти изменения с рекомендуемыми настройками'))
        self.run_now.setChecked(True)
        lay.addWidget(self.run_now)
        self.error = _label('', 'err')
        lay.addWidget(self.error)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = _button(tr('Отмена'))
        cancel.clicked.connect(self.reject)
        self.ok = _button(tr('Сравнить'), primary=True)
        self.ok.clicked.connect(self._accept)
        row.addWidget(cancel)
        row.addWidget(self.ok)
        lay.addLayout(row)
        self.georef = [False, False]

    def _browse(self, edit: QLineEdit) -> None:
        p, _ = QFileDialog.getOpenFileName(self, tr('Выбрать карту'), str(Path(edit.text()).parent) if edit.text() else '',
                                           tr(RASTER_FILTER))
        if p:
            edit.setText(p)

    def _inspect(self, i: int) -> None:
        p = self.paths[i].text().strip()
        if not p or not Path(p).is_file():
            self.infos[i].setText('')
            self.georef[i] = False
            return
        from ..io_adapters import describe_source
        info = describe_source(p)
        if info['errors']:
            self.infos[i].setText(tr('Не читается: {errors}', errors='; '.join(map(str, info['errors'])))[:160])
            self.georef[i] = False
            return
        self.georef[i] = info['crs'] is not None
        geo = tr('есть привязка к местности') if self.georef[i] else tr('без привязки к местности')
        self.infos[i].setText(tr('{width}×{height} пикс · {geo}', width=info["width"], height=info["height"], geo=geo))
        if not self.years[i].text():
            self.years[i].setText(guess_year(Path(p).name))

    def _accept(self) -> None:
        paths = [e.text().strip() for e in self.paths]
        if not all(paths):
            self.error.setText(tr('Выберите обе карты.'))
            return
        for p in paths:
            if not Path(p).is_file():
                self.error.setText(tr('Файл не найден: {p}', p=p))
                return
        if Path(paths[0]).resolve() == Path(paths[1]).resolve():
            self.error.setText(tr('Выбран один и тот же файл: нужны две разные карты.'))
            return
        for y in self.years:
            t = y.text().strip()
            if t and not (t.isdigit() and len(t) == 4):
                self.error.setText(tr('Год — четыре цифры, например 1975.'))
                return
        self.accept()

    def spec(self) -> dict:
        return {'a': self.paths[0].text().strip(), 'b': self.paths[1].text().strip(),
                'year_a': self.years[0].text().strip(), 'year_b': self.years[1].text().strip(),
                'run_now': self.run_now.isChecked()}


# ============================================================================== страницы шагов
class _Page(QWidget):
    def __init__(self, number: int) -> None:
        super().__init__()
        key, title, text = STEPS[number]
        self.key = key
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(16, 14, 16, 14)
        self.lay.setSpacing(10)
        self.lay.addWidget(_label(tr('Шаг {number} из {total}', number=number + 1, total=len(STEPS)), 'gmuted'))
        self.lay.addWidget(_label(tr(title), 'gh1'))
        self.lay.addWidget(_label(tr(text), 'glead'))


class MapsPage(_Page):
    def __init__(self) -> None:
        super().__init__(0)
        self.cards: list[dict] = []
        for letter, title in (('A', tr('Карта A — старая')), ('B', tr('Карта B — новая'))):
            box, bl = _card()
            bl.addWidget(_label(title, 'gh2'))
            name = _label(tr('не выбрана'), 'gvalue')
            info = _label('', 'gmuted')
            row = QHBoxLayout()
            choose = _button(tr('Выбрать файл…'), primary=False)
            year = QLineEdit()
            year.setPlaceholderText(tr('год'))
            year.setMaximumWidth(80)
            year.setToolTip(tr('Год карты: используется в подписях и отчёте'))
            row.addWidget(choose)
            row.addStretch(1)
            row.addWidget(QLabel(tr('Год')))
            row.addWidget(year)
            bl.addWidget(name)
            bl.addWidget(info)
            bl.addLayout(row)
            self.cards.append({'letter': letter, 'name': name, 'info': info, 'choose': choose, 'year': year})
            self.lay.addWidget(box)
        self.swap = _button(tr('⇄  Поменять A и B местами'))
        self.lay.addWidget(self.swap)
        self.lay.addWidget(_label(tr('Подходят PNG, JPEG и TIFF/GeoTIFF. Если у карт есть привязка к местности '
                                  '(GeoTIFF), программа совместит их сама и посчитает площади в гектарах.'), 'gmuted'))
        self.georef = _button(tr('Привязать скан к местности…'), primary=False)
        self.georef.setToolTip(tr('Скан без координат: отметьте 4–10 точек с известными координатами (углы рамки, '
                               'перекрестия сетки) — получится GeoTIFF, площади будут в гектарах'))
        self.lay.addWidget(self.georef)
        self.lay.addStretch(1)


class AlignPage(_Page):
    def __init__(self) -> None:
        super().__init__(1)
        self.group = QButtonGroup(self)
        self.options: dict[str, QRadioButton] = {}
        self.notes: dict[str, QLabel] = {}
        for key, title, text in (
                ('georef', tr('По координатам'), tr('Карты уже привязаны к местности (GeoTIFF). Самый точный и быстрый способ.')),
                ('orb', tr('Автоматически'), tr('Программа сама найдёт одинаковые места на обеих картах. Подходит, если '
                                         'карты похожи по виду.')),
                ('manual', tr('По точкам вручную'), tr('Вы отмечаете одно и то же место на карте A и на карте B — '
                                                'не меньше трёх пар, лучше 6–10 по всей карте.'))):
            rb = QRadioButton(title)
            rb.setObjectName('gopt')
            self.group.addButton(rb)
            self.options[key] = rb
            note = _label(text, 'gmuted')
            self.notes[key] = note
            self.lay.addWidget(rb)
            self.lay.addWidget(_indented(note))
        self.manual_box, ml = _card()
        self.pick = _button(tr('Ставить точки'))
        self.pick.setCheckable(True)
        self.pick.setToolTip(tr('Щёлкните место на карте A, затем то же место на карте B'))
        self.count = _label(tr('Пар точек: 0'), 'gvalue')
        row = QHBoxLayout()
        row.addWidget(self.pick)
        row.addWidget(self.count, 1)
        ml.addLayout(row)
        ml.addWidget(_label(tr('Выбирайте чёткие места: перекрёстки, углы зданий, мосты, изгибы рек.'), 'gmuted'))
        self.undo_point = _button(tr('Удалить последнюю пару'))
        self.clear_points = _button(tr('Удалить все'))
        # ряд с переносом: со шрифтами Linux две кнопки в ряд шире страницы при 125–150 %
        ml.addLayout(responsive_row(self.undo_point, self.clear_points))
        self.lay.addWidget(self.manual_box)
        self.recommend = _label('', 'gnote')
        self.lay.addWidget(self.recommend)
        self.lay.addStretch(1)


class ComparePage(_Page):
    def __init__(self) -> None:
        super().__init__(2)
        self.lay.addWidget(_label(tr('Какие у вас карты?'), 'gh2'))
        self.kind_group = QButtonGroup(self)
        self.kinds: dict[str, QRadioButton] = {}
        for key, title, text in (
                ('same', tr('Одного издания'), tr('Тот же стиль, цвета и условные знаки (например, два снимка или две '
                                           'карты одной серии).')),
                ('different', tr('Разных изданий или сканы'), tr('Отличаются цвет печати, яркость, оформление. Программа '
                                                          'сравнит форму объектов, а не цвет.'))):
            rb = QRadioButton(title)
            rb.setObjectName('gopt')
            self.kind_group.addButton(rb)
            self.kinds[key] = rb
            note = _label(text, 'gmuted')
            self.lay.addWidget(rb)
            self.lay.addWidget(_indented(note))
        self.lay.addWidget(_label(tr('Чувствительность'), 'gh2'))
        row = QHBoxLayout()
        row.addWidget(QLabel(tr('меньше')))
        self.sens = QSlider(Qt.Orientation.Horizontal)
        self.sens.setRange(1, 5)
        self.sens.setPageStep(1)
        self.sens.setTickPosition(QSlider.TickPosition.TicksBelow)
        self.sens.setValue(3)
        row.addWidget(self.sens, 1)
        row.addWidget(QLabel(tr('больше')))
        self.lay.addLayout(row)
        self.sens_text = _label('', 'gmuted')
        self.lay.addWidget(self.sens_text)
        self.run = _button(tr('Найти изменения'), primary=True)
        self.run.setObjectName('gbig')
        self.run.setMinimumHeight(44)
        self.lay.addWidget(self.run)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.hide()
        self.status = _label('', 'gmuted')
        self.cancel = _button(tr('Остановить'))
        self.cancel.hide()
        prow = QHBoxLayout()
        prow.addWidget(self.progress, 1)
        prow.addWidget(self.cancel)
        self.lay.addLayout(prow)
        self.lay.addWidget(self.status)
        self.lay.addWidget(_label(tr('Посмотреть карты до поиска:'), 'gmuted'))
        vrow = QHBoxLayout()
        self.view_buttons: dict[str, QPushButton] = {}
        for key, title in (('side', tr('Рядом')), ('slider', tr('Шторка')), ('blink', tr('Мигание'))):
            b = _button(title)
            self.view_buttons[key] = b
            vrow.addWidget(b)
        vrow.addStretch(1)
        self.lay.addLayout(vrow)
        self.lay.addStretch(1)


class ChangesPage(_Page):
    def __init__(self) -> None:
        super().__init__(3)
        self.empty = _label(tr('Изменения ещё не искали: вернитесь к шагу 3 и нажмите «Найти изменения».'), 'gnote')
        self.lay.addWidget(self.empty)
        self.body = QWidget()
        bl = QVBoxLayout(self.body)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(8)
        self.headline = _label('', 'gvalue')
        bl.addWidget(self.headline)
        grid = QGridLayout()
        grid.setSpacing(8)
        self.big: dict[str, QLabel] = {}
        for i, (key, cap) in enumerate((('fraction', tr('площади')), ('area', tr('изменилось')), ('regions', tr('областей')))):
            box, cl = _card(10)
            v = _label('—', 'gbignum', wrap=False)
            self.big[key] = v
            cl.addWidget(v)
            cl.addWidget(_label(cap, 'gmuted'))
            grid.addWidget(box, 0, i)
        bl.addLayout(grid)
        self.quality = _label('', 'gnote')
        bl.addWidget(self.quality)
        self.tips = _label('', 'gmuted')
        bl.addWidget(self.tips)
        bl.addWidget(_label(tr('Показать на карте'), 'gh2'))
        self.view_group = QButtonGroup(self)
        self.view_buttons: dict[str, QPushButton] = {}
        vgrid = QGridLayout()
        vgrid.setSpacing(6)
        for i, (key, title) in enumerate(VIEWS):
            b = _button(tr(title))
            b.setCheckable(True)
            self.view_group.addButton(b)
            self.view_buttons[key] = b
            vgrid.addWidget(b, i // 2, i % 2)
        bl.addLayout(vgrid)
        bl.addWidget(_label(tr('Крупнейшие области — щёлкните строку, чтобы показать область на карте'), 'gh2'))
        self.regions = QListWidget()
        self.regions.setToolTip(tr('Щёлкните строку, чтобы показать область на карте'))
        self.regions.setMinimumHeight(120)
        bl.addWidget(self.regions, 1)
        bl.addWidget(_label(tr('Различие пикселей — ещё не изменение местности: проверьте крупные области глазами.'),
                            'gmuted'))
        self.lay.addWidget(self.body, 1)


class ReportPage(_Page):
    def __init__(self) -> None:
        super().__init__(4)
        self.empty = _label(tr('Отчёт строится по результату сравнения: сначала выполните шаг 3.'), 'gnote')
        self.lay.addWidget(self.empty)
        self.html = _button(tr('Сохранить отчёт (HTML)'), primary=True,
                            tip=tr('Одна страница с картами, цифрами и выводами; открывается в любом браузере'))
        self.pdf = _button(tr('Сохранить отчёт (PDF)'), tip=tr('Тот же отчёт для печати'))
        self.open_last = _button(tr('Открыть сохранённый отчёт'))
        self.open_last.setEnabled(False)
        for b in (self.html, self.pdf, self.open_last):
            b.setMinimumHeight(36)
            self.lay.addWidget(b)
        self.saved = _label('', 'gmuted')
        self.lay.addWidget(self.saved)
        self.lay.addWidget(_label(tr('Для ГИС и таблиц'), 'gh2'))
        self.more = _button(tr('Другие форматы: GeoTIFF, GeoJSON, CSV, PNG…'))
        self.lay.addWidget(self.more)
        self.lay.addWidget(_label(tr('Проект'), 'gh2'))
        self.save = _button(tr('Сохранить проект…'), tip=tr('Карты, точки, настройки и результаты — в одном файле .czproj'))
        self.lay.addWidget(self.save)
        self.lay.addStretch(1)


class GuidePanel(QWidget):
    """Правая панель простого режима: страница текущего шага и кнопки «Назад» / «Далее»."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName('guide')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.stack = QStackedWidget()
        self.maps, self.align, self.compare = MapsPage(), AlignPage(), ComparePage()
        self.changes, self.report = ChangesPage(), ReportPage()
        self.pages = (self.maps, self.align, self.compare, self.changes, self.report)
        for p in self.pages:
            sc = QScrollArea()
            sc.setWidgetResizable(True)
            sc.setFrameShape(QFrame.Shape.NoFrame)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            sc.setWidget(p)
            self.stack.addWidget(sc)
        lay.addWidget(self.stack, 1)
        nav = QHBoxLayout()
        nav.setContentsMargins(16, 8, 16, 12)
        self.back = _button(tr('← Назад'))
        self.next = _button(tr('Далее →'), primary=True)
        nav.addWidget(self.back)
        nav.addStretch(1)
        nav.addWidget(self.next)
        lay.addLayout(nav)


# ============================================================================== контроллер
class GuidedController:
    """Связывает простой режим с MainWindow: шаги, мастер, отчёт. Состояние хранится в проекте окна."""

    def __init__(self, win) -> None:
        self.win = win
        self.step = 0
        self.rail = StepRail()
        self.panel = GuidePanel()
        self.welcome = WelcomeScreen(_version())
        self.last_report: Path | None = None
        self._pending_step: int | None = None
        r, g = self.rail, self.panel
        r.step_selected.connect(self.go)
        r.home_requested.connect(self.home)
        r.save_requested.connect(win.save_project)
        r.help_requested.connect(win.open_docs)
        r.expert_requested.connect(lambda: win.set_ui_mode('expert'))
        w = self.welcome
        w.compare_requested.connect(self.compare_wizard)
        w.open_requested.connect(lambda p: win.open_project(p or None))
        w.demo_requested.connect(win.make_demo)
        w.expert_requested.connect(lambda: win.set_ui_mode('expert'))
        w.help_requested.connect(win.open_docs)
        g.back.clicked.connect(lambda: self.go(self.step - 1))
        g.next.clicked.connect(lambda: self.go(self.step + 1))
        # шаг 1
        for i, c in enumerate(g.maps.cards):
            role = 'reference' if i == 0 else 'moving'
            c['choose'].clicked.connect(lambda _c=False, rl=role: self.choose_map(rl))
            c['year'].editingFinished.connect(lambda rl=role, e=c['year']: self._set_year(rl, e.text()))
        g.maps.swap.clicked.connect(self._swap)
        g.maps.georef.clicked.connect(lambda: self.win.georeference_dialog())
        # шаг 2
        for key, rb in g.align.options.items():
            rb.toggled.connect(lambda on, k=key: on and self._set_registration(k))
        g.align.pick.toggled.connect(self._pick_toggled)
        g.align.undo_point.clicked.connect(self._undo_point)
        g.align.clear_points.clicked.connect(self._clear_points)
        win.registration.points_changed.connect(self._update_points)
        win.registration.pick_toggled.connect(self._sync_pick)
        # шаг 3
        for key, rb in g.compare.kinds.items():
            rb.toggled.connect(lambda on, k=key: on and self._set_kind(k))
        g.compare.sens.valueChanged.connect(self._set_sensitivity)
        g.compare.run.clicked.connect(self.run)
        g.compare.cancel.clicked.connect(win.cancel_analysis)
        for key, b in g.compare.view_buttons.items():
            b.clicked.connect(lambda _c=False, k=key: self._preview(k))
        # шаг 4
        for key, b in g.changes.view_buttons.items():
            b.clicked.connect(lambda _c=False, k=key: self.show_view(k))
        g.changes.regions.itemClicked.connect(self._focus_region)
        # шаг 5
        g.report.html.clicked.connect(lambda: self.save_report('html'))
        g.report.pdf.clicked.connect(lambda: self.save_report('pdf'))
        g.report.open_last.clicked.connect(self._open_last)
        g.report.more.clicked.connect(win.open_export)
        g.report.save.clicked.connect(win.save_project)
        self._set_sensitivity(g.compare.sens.value())

    # ---- навигация --------------------------------------------------------
    def go(self, index: int) -> None:
        index = max(0, min(len(STEPS) - 1, int(index)))
        win = self.win
        if self.panel.align.pick.isChecked() and index != 1:
            self.panel.align.pick.setChecked(False)
        self.step = index
        win.set_workspace(STEP_WS[index], force=True)
        self.rail.set_current(index)
        self.panel.stack.setCurrentIndex(index)
        self.panel.back.setEnabled(index > 0)
        self.panel.next.setVisible(index < len(STEPS) - 1)
        self.refresh()
        if index == 0:
            win.set_view_mode('side')
        elif index == 1:
            win.set_view_mode('points' if self.panel.align.options['manual'].isChecked() else 'side', from_ws=True)
        elif index == 2:
            if win.view_mode not in ('side', 'slider', 'blink'):
                win.set_view_mode('side')
        elif win.project.last_result is not None:
            self.show_view(self._current_view())
        win.right_panel.set_page('guide')

    def home(self) -> None:
        if self.win.confirm_discard():
            from ..project import Project
            self.win.project = Project()
            self.win._rebuild_project_state()
            self.win._leave_workspace()

    def refresh(self) -> None:
        """Обновить все страницы по состоянию проекта (вызывается окном после импорта, анализа, открытия)."""
        self._refresh_maps()
        self._refresh_align()
        self._refresh_compare()
        self._refresh_changes()
        self._refresh_report()
        p = self.win.project
        done = set()
        if p.layer_by_role('reference') is not None and p.layer_by_role('moving') is not None:
            done.add(0)
        if p.last_result is not None:
            done |= {1, 2}
        if self.last_report is not None:
            done |= {3, 4}
        self.rail.set_done(done)

    # ---- шаг 1 ------------------------------------------------------------
    def _refresh_maps(self) -> None:
        p = self.win.project
        for c, role in zip(self.panel.maps.cards, ('reference', 'moving')):
            layer = p.layer_by_role(role)
            if layer is None:
                c['name'].setText(tr('не выбрана'))
                c['info'].setText('')
                c['year'].setText('')
                c['choose'].setText(tr('Выбрать файл…'))
                continue
            c['name'].setText(layer.name)
            info = layer.info or {}
            size = tr('{width}×{height} пикс', width=info.get('width', '?'), height=info.get('height', '?'))
            geo = self._geo(layer.id)
            c['info'].setText(f'{size} · {tr("есть привязка к местности") if geo is not None else tr("без привязки")}')
            c['year'].setText((layer.date or '')[:4])
            c['choose'].setText(tr('Заменить…'))
        both = p.layer_by_role('reference') is not None and p.layer_by_role('moving') is not None
        self.panel.maps.swap.setEnabled(both)

    def _geo(self, layer_id: str):
        try:
            data = self.win.project.get_data(layer_id)
        except Exception:  # noqa: BLE001 — недоступный файл показывается как «без привязки»
            return None
        return getattr(data, 'geo', None)

    def choose_map(self, role: str, path: str | None = None) -> bool:
        if not path:
            path, _ = QFileDialog.getOpenFileName(self.win, tr('Карта A (старая)') if role == 'reference'
                                                  else tr('Карта B (новая)'), '', tr(RASTER_FILTER))
        if not path:
            return False
        return self.add_map(role, path)

    def add_map(self, role: str, path: str, year: str = '') -> bool:
        from ..project import ProjectError
        win = self.win
        p = win.project
        try:
            layer = p.add_layer(path)
            if layer.kind != 'raster':
                p.remove_layer(layer.id)
                raise ProjectError(tr('Нужна растровая карта или снимок (PNG, JPEG, TIFF)'))
            p.set_role(layer.id, role)
            y = year or guess_year(Path(path).name)
            if y:
                p.set_date(layer.id, y)
            ref, mov = p.layer_by_role('reference'), p.layer_by_role('moving')
            p.set_epochs(ref.id if ref else None, mov.id if mov else None)
        except (ProjectError, OSError) as exc:
            QMessageBox.warning(win, tr('Карта'), str(exc))
            return False
        win.layers.refresh()
        win._layers_changed()
        win.log('info', tr('Карта {letter}: «{name}»', letter='A' if role == 'reference' else 'B', name=layer.name))
        self._auto_registration()
        self.refresh()
        return True

    def _set_year(self, role: str, text: str) -> None:
        layer = self.win.project.layer_by_role(role)
        text = text.strip()
        if layer is None or text == (layer.date or '')[:4]:
            return
        from ..project import ProjectError
        try:
            self.win.project.set_date(layer.id, text)
        except ProjectError as exc:
            QMessageBox.warning(self.win, tr('Год карты'), str(exc))
            return
        self.win.refresh_epochs()
        self.win.update_title()

    def _swap(self) -> None:
        self.win.swap_epochs()
        self.refresh()

    # ---- шаг 2 ------------------------------------------------------------
    def georef_available(self) -> bool:
        p = self.win.project
        ref, mov = p.layer_by_role('reference'), p.layer_by_role('moving')
        if ref is None or mov is None:
            return False
        a, b = self._geo(ref.id), self._geo(mov.id)
        return a is not None and b is not None and (a.crs is None) == (b.crs is None)

    def _auto_registration(self) -> None:
        """Рекомендация: по координатам, если у обеих карт есть привязка; иначе — автоматически."""
        mode = self.win.registration.mode.currentData()
        geo = self.georef_available()
        if geo and mode in ('orb', 'sift', 'manual') and not self._has_points():
            self._set_registration('georef')
        elif not geo and (mode == 'georef' or (mode == 'manual' and not self._has_points())):
            self._set_registration('orb')

    def _has_points(self) -> bool:
        try:
            return bool(self.win.registration.collect()[0])
        except ValueError:
            return True

    def _set_registration(self, key: str) -> None:
        reg = self.win.registration
        if key == 'orb' and reg.mode.currentData() == 'sift':
            key = 'sift'                       # выбор эксперта (SIFT) сохраняется
        if reg.mode.currentData() != key:
            reg._set_mode(key)
        manual = key == 'manual'
        if not manual and self.panel.align.pick.isChecked():
            self.panel.align.pick.setChecked(False)
        if self.step == 1:
            self.win.set_view_mode('points' if manual else 'side', from_ws=True)
            self.win.right_panel.set_page('guide')
        self._refresh_align()

    def _refresh_align(self) -> None:
        a = self.panel.align
        geo = self.georef_available()
        mode = self.win.registration.mode.currentData()
        a.options['georef'].setEnabled(geo)
        a.notes['georef'].setEnabled(geo)
        key = {'sift': 'orb', 'saved': 'manual'}.get(mode, mode)
        for k, rb in a.options.items():
            rb.blockSignals(True)
            rb.setChecked(k == key)
            rb.blockSignals(False)
        a.manual_box.setVisible(key == 'manual')
        if mode == 'saved':
            a.recommend.setText(tr('Используется сохранённое совмещение из режима эксперта.'))
        elif geo and key == 'georef':
            a.recommend.setText(tr('Выбрано «По координатам»: у обеих карт есть привязка к местности — это самый '
                                'точный способ.'))
        elif geo:
            a.recommend.setText(tr('У обеих карт есть привязка к местности: «По координатам» обычно точнее и быстрее '
                                'выбранного способа.'))
        else:
            a.recommend.setText(tr('У карт нет привязки к местности: попробуйте «Автоматически». Если результат '
                                'на шаге 4 покажет плохое совмещение — поставьте точки вручную.'))
        self._update_points()

    def _pick_toggled(self, on: bool) -> None:
        reg = self.win.registration
        if reg.pick.isChecked() != on:
            reg.pick.setChecked(on)
        self.panel.align.pick.setText(tr('Готово') if on else tr('Ставить точки'))
        if on:
            self.win.set_view_mode('points', from_ws=True)
            self.win.right_panel.set_page('guide')

    def _sync_pick(self, on: bool) -> None:
        b = self.panel.align.pick
        if b.isChecked() != on:
            b.blockSignals(True)
            b.setChecked(on)
            b.blockSignals(False)
            b.setText(tr('Готово') if on else tr('Ставить точки'))

    def _update_points(self) -> None:
        try:
            main_s, _t, val_s, _vt = self.win.registration.collect()
        except ValueError:
            main_s, val_s = [], []
        n = len(main_s)
        extra = tr(' (+ {n} контрольных)', n=len(val_s)) if val_s else ''
        need = '' if n >= 3 else tr(' — нужно ещё {n}', n=3 - n)
        self.panel.align.count.setText(tr('Пар точек: {n}{extra}{need}', n=n, extra=extra, need=need))
        self.panel.align.undo_point.setEnabled(n + len(val_s) > 0)
        self.panel.align.clear_points.setEnabled(n + len(val_s) > 0)

    def _undo_point(self) -> None:
        t = self.win.registration.table
        if t.rowCount():
            t.selectRow(t.rowCount() - 1)
            self.win.registration.delete_selected()

    def _clear_points(self) -> None:
        if QMessageBox.question(self.win, tr('Точки'), tr('Удалить все пары точек?')) == QMessageBox.StandardButton.Yes:
            self.win.registration.clear_btn.click()

    # ---- шаг 3 ------------------------------------------------------------
    def _refresh_compare(self) -> None:
        c = self.panel.compare
        method = self.win.comparison.method.currentData()
        photo = self.win.comparison.photometric.currentData()
        kind = 'different' if method == 'robust' or photo != 'none' else 'same'
        for k, rb in c.kinds.items():
            rb.blockSignals(True)
            rb.setChecked(k == kind)
            rb.blockSignals(False)
        thr = float(self.win.comparison.threshold.value())
        level = min(SENSITIVITY, key=lambda s: abs(SENSITIVITY[s] - thr))
        c.sens.blockSignals(True)
        c.sens.setValue(level)
        c.sens.blockSignals(False)
        self._sens_text(level, thr)
        p = self.win.project
        ready = p.layer_by_role('reference') is not None and p.layer_by_role('moving') is not None
        running = self.win.thread is not None and self.win.thread.isRunning()
        c.run.setEnabled(ready and not running)
        if not ready:
            c.status.setText(tr('Сначала выберите две карты (шаг 1).'))
        elif c.status.text() == tr('Сначала выберите две карты (шаг 1).'):
            c.status.setText('')                        # карты уже выбраны: прежняя подсказка устарела

    def _set_kind(self, key: str) -> None:
        method, photo = MAP_KINDS[key]
        cmp = self.win.comparison
        cmp.method.setCurrentIndex(max(0, cmp.method.findData(method)))
        cmp.photometric.setCurrentIndex(max(0, cmp.photometric.findData(photo)))

    def _set_sensitivity(self, level: int) -> None:
        thr = SENSITIVITY[int(level)]
        self.win.comparison.threshold.setValue(thr)
        self._sens_text(int(level), thr)

    def _sens_text(self, level: int, thr: float) -> None:
        self.panel.compare.sens_text.setText(tr('Чувствительность: {name} (порог различия {thr:g} из 255). '
                                                'Выше — находит слабые изменения, но и больше ложных.',
                                                name=tr(SENS_TITLES[level]), thr=thr))

    def _preview(self, mode: str) -> None:
        self.win.set_view_mode(mode)
        self.win.right_panel.set_page('guide')

    def run(self) -> None:
        """«Найти изменения»: тот же анализ, что F5 в режиме эксперта, с прогрессом на странице."""
        win = self.win
        c = self.panel.compare
        win.run_analysis_clicked()
        th = win.thread
        if th is None or not th.isRunning():
            return
        c.run.setEnabled(False)
        c.progress.setValue(0)
        c.progress.show()
        c.cancel.show()
        c.status.setText(tr('Идёт поиск изменений…'))
        th.progress.connect(self._progress)
        th.succeeded.connect(lambda _r: self._finished(True))
        th.failed.connect(lambda msg: self._finished(False, msg))
        th.cancelled.connect(lambda: self._finished(False, tr('Поиск остановлен.')))

    def _progress(self, fraction: float, text: str = '') -> None:
        c = self.panel.compare
        c.progress.setValue(int(max(0.0, min(1.0, fraction)) * 100))
        if text:
            c.status.setText(text)

    def _finished(self, ok: bool, message: str = '') -> None:
        c = self.panel.compare
        c.progress.hide()
        c.cancel.hide()
        if ok:
            c.status.setText(tr('Готово.'))
            QTimer.singleShot(0, lambda: self.go(3))
        else:
            c.status.setText(_plain_error(message))
            self._refresh_compare()

    # ---- шаг 4 ------------------------------------------------------------
    def _current_view(self) -> str:
        for key, b in self.panel.changes.view_buttons.items():
            if b.isChecked():
                return key
        return 'overlay'

    def show_view(self, key: str) -> None:
        win = self.win
        self.panel.changes.view_buttons[key].setChecked(True)
        mode = {'overlay': 'changes', 'swipe': 'slider', 'blink': 'blink', 'heatmap': 'changes'}[key]
        win.set_view_mode(mode)
        if key == 'heatmap':
            win.res_mode.setCurrentIndex(win.res_mode.findData('heatmap'))
        win.right_panel.set_page('guide')

    def _refresh_changes(self) -> None:
        from ..report import fmt_area, plain_summary
        ch = self.panel.changes
        res = self.win.project.last_result
        ch.empty.setVisible(res is None)
        ch.body.setVisible(res is not None)
        if res is None:
            return
        s = plain_summary(res)
        ch.headline.setText(s['headline'])
        ch.big['fraction'].setText(s['fraction_text'])
        ch.big['area'].setText(s['area_text'])
        ch.big['regions'].setText(str(s['regions']))
        ch.quality.setText(s['quality_text'])
        ch.quality.setProperty('level', s['quality_level'])
        ch.quality.style().unpolish(ch.quality)
        ch.quality.style().polish(ch.quality)
        ch.tips.setText('\n'.join('• ' + t for t in s['tips']))
        ch.tips.setVisible(bool(s['tips']))
        ch.regions.clear()
        min_px = max(1, int(getattr(res.params, 'min_area', 1) or 1))
        for r in [r for r in res.regions if int(r.get('pixels', 0)) >= min_px][:50]:
            area = fmt_area(r.get('area_m2')) if r.get('area_m2') is not None else tr('{pixels} пикс', pixels=r["pixels"])
            it = QListWidgetItem(tr('№ {id}  —  {area}', id=r['id'], area=area))
            it.setData(Qt.ItemDataRole.UserRole, list(r['bbox_px']))
            it.setSizeHint(QSize(0, ch.regions.fontMetrics().height() + 10))   # компактные строки списка
            ch.regions.addItem(it)
        if not any(b.isChecked() for b in ch.view_buttons.values()):
            ch.view_buttons['overlay'].setChecked(True)

    def _focus_region(self, item: QListWidgetItem) -> None:
        x, y, w, h = item.data(Qt.ItemDataRole.UserRole)
        view = self.win.view_res
        if self.win.tabs.currentIndex() != 1:
            self.show_view('overlay')
        pad = max(w, h) * 1.5 + 20
        view.fitInView(QRectF(x - pad, y - pad, w + 2 * pad, h + 2 * pad), Qt.AspectRatioMode.KeepAspectRatio)
        view.set_shapes([(x, y, w, h)])

    # ---- шаг 5 ------------------------------------------------------------
    def _refresh_report(self) -> None:
        rp = self.panel.report
        has = self.win.project.last_result is not None
        rp.empty.setVisible(not has)
        for b in (rp.html, rp.pdf, rp.more):
            b.setEnabled(has)
        rp.open_last.setEnabled(self.last_report is not None and self.last_report.exists())

    def report_kwargs(self) -> dict:
        p = self.win.project
        ref, mov = p.layer_by_role('reference'), p.layer_by_role('moving')
        return {'names': (ref.name if ref else '', mov.name if mov else ''),
                'years': ((ref.date or '')[:4] if ref else '', (mov.date or '')[:4] if mov else ''),
                'project_name': p.name}

    def save_report(self, fmt: str, path: str | None = None) -> Path | None:
        win = self.win
        res = win.project.last_result
        if res is None:
            return None
        _, ref = win._rgb_for_role('reference')
        if ref is None:
            QMessageBox.warning(win, tr('Отчёт'), tr('Карта A недоступна: отчёт не построить.'))
            return None
        if not path:
            stem = tr('Отчёт Cartalyze {date}', date=time.strftime('%Y-%m-%d'))
            path, _ = QFileDialog.getSaveFileName(win, tr('Сохранить отчёт'), f'{stem}.{fmt}',
                                                  tr('Отчёт HTML (*.html)') if fmt == 'html' else tr('Отчёт PDF (*.pdf)'))
        if not path:
            return None
        try:
            if fmt == 'html':
                from ..report import save_report
                out = save_report(path, res, ref, **self.report_kwargs())
            else:
                out = save_pdf_report(path, res, ref, **self.report_kwargs())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.critical(win, tr('Отчёт'), tr('Отчёт не сохранён: {exc}', exc=exc))
            return None
        self.last_report = Path(out)
        self.panel.report.saved.setText(tr('Сохранено и проверено: {out}', out=out))
        win.log('ok', tr('Отчёт сохранён: {out}', out=out))
        self.refresh()
        return self.last_report

    def _open_last(self) -> None:
        if self.last_report is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.last_report)))

    # ---- мастер -----------------------------------------------------------
    def compare_wizard(self, spec: dict | None = None) -> bool:
        win = self.win
        if spec is None:
            if not win.confirm_discard():
                return False
            dlg = CompareWizard(win)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return False
            spec = dlg.spec()
        from ..project import Project
        win.project = Project(tr('Сравнение карт'))
        import dataclasses
        win.project.params = dataclasses.replace(win.project.params, engine='native')
        win._apply_tiled_default(win.project)
        win._rebuild_project_state()
        win._enter_workspace()
        if not (self.add_map('reference', spec['a'], spec.get('year_a', '')) and
                self.add_map('moving', spec['b'], spec.get('year_b', ''))):
            self.go(0)
            return False
        win.project.dirty = True
        self._set_kind('same' if self.georef_available() else 'different')
        self.refresh()
        if spec.get('run_now'):
            self.go(2)
            self.run()
        else:
            self.go(1)
        return True


def _version() -> str:
    from .. import __version__
    return __version__


def _plain_error(message: str) -> str:
    """Ошибка анализа простым языком + исходный текст."""
    m = message or ''
    low = m.lower()
    words = ('недостаточно', 'совпадений', 'matches', 'гомограф', 'homograph', 'features', 'correspondences')  # i18n: skip
    if any(w in low for w in words):
        hint = tr('Не удалось автоматически найти одинаковые места. Попробуйте «По точкам вручную» на шаге 2.')
    elif any(w in low for w in ('опорных точек', 'контрольные точки', 'control point', 'check point')):  # i18n: skip
        hint = tr('Не хватает пар точек: поставьте не меньше трёх на шаге 2.')
    elif 'памят' in low or 'memory' in low:  # i18n: skip
        hint = tr('Карты слишком большие для доступной памяти.')
    elif 'геопривяз' in low or 'georeferenc' in low or 'crs' in low:  # i18n: skip
        hint = tr('У карт нет общей привязки к местности: выберите другой способ совмещения на шаге 2.')
    else:
        hint = tr('Не получилось найти изменения.')
    return tr('{hint}\nПодробно: {m}', hint=hint, m=m) if m else hint


def save_pdf_report(path: str | Path, result, reference_rgb, **kw) -> Path:
    """PDF того же отчёта (QTextDocument → QPdfWriter, A4); проверяется сигнатурой %PDF и размером."""
    import numpy as np
    from PySide6.QtCore import QMarginsF, QSizeF
    from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPdfWriter, QTextDocument

    from ..report import build_report, report_images
    doc = QTextDocument()
    imgs = report_images(result, reference_rgb)
    keep = []
    for key, arr in imgs.items():
        a = np.ascontiguousarray(np.asarray(arr, np.uint8))
        h, w = a.shape[:2]
        k = min(1.0, 900 / max(h, w))
        qimg = QImage(a.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        if k < 1:
            qimg = qimg.scaledToWidth(int(w * k), Qt.TransformationMode.SmoothTransformation)
        keep.append(qimg)
        doc.addResource(QTextDocument.ResourceType.ImageResource, QUrl(f'cz:{key}'), qimg)
    doc.setHtml(build_report(result, reference_rgb, print_mode=True, **kw))
    p = Path(path)
    writer = QPdfWriter(str(p))
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4), QPageLayout.Orientation.Portrait,
                                     QMarginsF(15, 15, 15, 15), QPageLayout.Unit.Millimeter))
    writer.setResolution(110)
    writer.setTitle(tr('Отчёт Cartalyze'))
    doc.setPageSize(QSizeF(writer.width(), writer.height()))
    doc.print_(writer)
    del writer
    data = p.read_bytes()
    if not data.startswith(b'%PDF') or len(data) < 2000:
        raise OSError(tr('Проверка чтения PDF не пройдена'))
    return p
