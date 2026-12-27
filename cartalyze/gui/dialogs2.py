"""Диалоги Cartalyze 2.0 (Concept D): новый проект, импорт данных, история анализов, экспорт результатов.

Диалоги не меняют главное окно: они возвращают значения или испускают сигналы, а действия выполняют
существующие функции ядра (Project, io_adapters, export, objects, statistics). Для импорта есть
``apply_import(project, specs)``, для экспорта — ``perform_export(project, plan)`` (вызывается в фоне).
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import time
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..i18n import N_, tr
from ..project import Project, ProjectError, parse_date
from .layouts import enable_header_tips

VECTOR_SAVE_FORMATS = {'geojson': ('GeoJSON', '.geojson'), 'shp': ('Shapefile (SHP)', '.shp'),
                       'gpkg': ('GeoPackage', '.gpkg'), 'kml': ('KML', '.kml'), 'csv': ('CSV (WKT)', '.csv')}
RESULT_FORMAT_LABELS = {'png': N_('PNG (наложение)'), 'jpeg': N_('JPEG (наложение)'), 'geotiff': N_('GeoTIFF (маска)'),
                        'geojson': N_('GeoJSON (контуры)'), 'csv': N_('CSV (области)'), 'json': N_('JSON (метаданные)'),
                        'html': N_('HTML-отчёт'), 'difference': N_('PNG (модуль различия)'),
                        'heatmap': N_('PNG (тепловая карта)')}
SOURCE_TYPES = {'scan': N_('Скан карты'), 'raster': N_('Растр с привязкой'), 'vector': N_('Вектор'), 'dem': N_('Рельеф (DEM)')}
IMPORT_ROLES = {'reference': N_('Эталон (A)'), 'moving': N_('Совмещаемая (B)'), 'other': N_('Прочее')}
STATUS_TITLES = (N_('Готово'), N_('Требует проверки'), N_('Отменено'))


def _muted(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName('muted')
    lab.setWordWrap(True)
    return lab


def _head(text: str, sub: str = '') -> QWidget:
    w = QWidget()
    v = QVBoxLayout(w)
    v.setContentsMargins(0, 0, 0, 4)
    t = QLabel(text)
    t.setObjectName('h2')
    v.addWidget(t)
    if sub:
        v.addWidget(_muted(sub))
    return w


def _ro(text) -> QTableWidgetItem:
    it = QTableWidgetItem('' if text is None else str(text))
    it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return it


def _split_win(obj, parent=None):
    """Принять либо Project, либо главное окно (с атрибутом project). -> (project, win|None, parent)."""
    if isinstance(obj, Project) or obj is None:
        return obj, None, parent
    if hasattr(obj, 'project'):
        return obj.project, obj, parent if parent is not None else (obj if isinstance(obj, QWidget) else None)
    raise TypeError(tr('Ожидается Project или главное окно'))


def project_crs(project: Project) -> str | None:
    """CRS проекта: заданная при создании (extra['crs']), иначе CRS привязки эталона, иначе None."""
    crs = (project.extra or {}).get('crs') if isinstance(getattr(project, 'extra', None), dict) else None
    if crs:
        return str(crs)
    ref = project.layer_by_role('reference')
    if ref is not None and ref.kind == 'raster' and ref.exists():
        try:
            geo = project.georef_of(ref.id)
            return geo.crs if geo is not None else None
        except Exception:  # noqa: BLE001
            return None
    return None


def _fmt_size(n) -> str:
    if n is None:
        return '—'
    n = float(n)
    for unit in (N_('Б'), N_('КБ'), N_('МБ'), N_('ГБ')):
        if n < 1024 or unit == N_('ГБ'):
            return f'{n:.0f} {tr(unit)}' if unit == N_('Б') else f'{n:.1f} {tr(unit)}'
        n /= 1024
    return f'{n:.1f} {tr("ГБ")}'


def _safe_name(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .')
    return s or 'project'


# ================================================================================================ новый проект

class NewProjectDialog(QDialog):
    """Новый проект: имя, папка, CRS (проверка pyproj), описание. Результат — ``values()`` / ``result_dict``."""

    def __init__(self, parent=None, default_folder: str | Path | None = None, default_crs: str | None = None) -> None:
        super().__init__(parent)
        from .. import settings as cz
        self.setWindowTitle(tr('Новый проект'))
        self.setMinimumWidth(560)
        self.result_dict: dict | None = None
        self.name = QLineEdit(tr('Новый проект'))
        self.folder = QLineEdit(str(default_folder or cz.projects_dir()))
        browse = QPushButton(tr('Обзор…'))
        browse.clicked.connect(self._browse)
        frow = QHBoxLayout()
        frow.addWidget(self.folder, 1)
        frow.addWidget(browse)
        self.crs = QLineEdit(default_crs or cz.default_crs())
        self.crs.setPlaceholderText('EPSG:4326, EPSG:32637 …')
        self.no_crs = QCheckBox(tr('Без геопривязки (пиксельные координаты, метры не выводятся)'))
        self.crs_state = _muted('')
        self.description = QPlainTextEdit()
        self.description.setPlaceholderText(tr('Цель исследования, территория, источники…'))
        self.description.setFixedHeight(80)
        self.error = QLabel('')
        self.error.setObjectName('err')
        self.error.setWordWrap(True)
        form = QFormLayout()
        form.addRow(tr('Название'), self.name)
        form.addRow(tr('Папка проекта'), frow)
        form.addRow(tr('CRS проекта'), self.crs)
        form.addRow('', self.crs_state)
        form.addRow('', self.no_crs)
        form.addRow(tr('Описание'), self.description)
        lay = QVBoxLayout(self)
        lay.addWidget(_head(tr('Новый проект'), tr('Исследовательский проект: источники, привязка, история вычислений')))
        lay.addLayout(form)
        lay.addWidget(_muted(tr('Источники добавляются на следующем шаге. Проект хранит ссылки на файлы и их '
                                'контрольные суммы; исходные файлы не изменяются.')))
        lay.addWidget(self.error)
        row = QHBoxLayout()
        row.addStretch(1)
        cancel = QPushButton(tr('Отмена'))
        cancel.clicked.connect(self.reject)
        self.create_btn = QPushButton(tr('Создать'))
        self.create_btn.clicked.connect(lambda: self._finish(False))
        self.create_add_btn = QPushButton(tr('Создать и добавить данные'))
        self.create_add_btn.setProperty('primary', True)
        self.create_add_btn.setDefault(True)
        self.create_add_btn.clicked.connect(lambda: self._finish(True))
        for b in (cancel, self.create_btn, self.create_add_btn):
            row.addWidget(b)
        lay.addLayout(row)
        self.crs.textChanged.connect(self._check_crs)
        self.no_crs.toggled.connect(self._check_crs)
        self.name.textChanged.connect(lambda _t: self.error.setText(''))
        self._check_crs()

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, tr('Папка проекта'), self.folder.text())
        if d:
            self.folder.setText(d)

    def _check_crs(self) -> str | None:
        """None — CRS верна (или не нужна); иначе текст ошибки."""
        self.crs.setEnabled(not self.no_crs.isChecked())
        if self.no_crs.isChecked():
            self.crs_state.setText(tr('Проект без CRS: измерения только в пикселях'))
            return None
        from ..geo import parse_crs
        try:
            crs = parse_crs(self.crs.text().strip())
        except Exception as exc:  # noqa: BLE001
            self.crs_state.setText(tr('CRS не распознана: {error}', error=exc))
            return tr('Укажите корректную CRS (например, EPSG:4326) или отметьте «Без геопривязки»')
        epsg = crs.to_epsg()
        self.crs_state.setText(crs.name + (f' · EPSG:{epsg}' if epsg else ''))
        return None

    def values(self, add_data: bool = False) -> dict:
        name = self.name.text().strip()
        folder = Path(self.folder.text().strip()).expanduser()
        crs = None
        if not self.no_crs.isChecked():
            from ..geo import parse_crs
            try:
                c = parse_crs(self.crs.text().strip())
                crs = f'EPSG:{c.to_epsg()}' if c.to_epsg() else c.to_string()
            except Exception:  # noqa: BLE001
                crs = self.crs.text().strip()
        return {'name': name, 'folder': str(folder), 'path': str(folder / (_safe_name(name) + '.czproj')),
                'crs': crs, 'description': self.description.toPlainText().strip(), 'add_data': bool(add_data)}

    def validate(self) -> str | None:
        if not self.name.text().strip():
            return tr('Введите название проекта')
        if not self.folder.text().strip():
            return tr('Выберите папку проекта')
        err = self._check_crs()
        if err:
            return err
        if Path(self.values()['path']).exists():
            return tr('В этой папке уже есть проект с таким названием')
        return None

    def _finish(self, add_data: bool) -> None:
        err = self.validate()
        if err:
            self.error.setText(err)
            return
        self.result_dict = self.values(add_data)
        self.accept()

    @classmethod
    def ask(cls, parent=None, **kw) -> dict | None:
        dlg = cls(parent, **kw)
        return dlg.result_dict if dlg.exec() else None


def create_project(spec: dict) -> Project:
    """Создать и сохранить проект по результату NewProjectDialog (папка создаётся при необходимости)."""
    path = Path(spec['path'])
    if path.exists():
        raise ProjectError(tr('Проект с таким именем уже существует'))
    path.parent.mkdir(parents=True, exist_ok=True)
    project = Project(spec.get('name') or path.stem)
    if spec.get('crs'):
        project.extra['crs'] = spec['crs']
    if spec.get('description'):
        project.extra['description'] = spec['description']
    project.save(path)
    return project


# ================================================================================================ импорт

def _guess_year(name: str) -> str:
    m = re.search(r'(?<!\d)(1[5-9]\d\d|20\d\d)(?!\d)', name)
    return m.group(1) if m else ''


def inspect_file(path: str | Path, project: Project | None = None, memory_limit: int | None = None) -> dict:
    """Описание файла для импорта + список проверок [(название, 'ok'|'warn'|'err', пояснение)]."""
    from .. import settings as cz
    from ..io_adapters import MAX_VECTOR_BYTES, describe_source
    p = Path(path)
    info = describe_source(p)
    limit = int(memory_limit or cz.memory_limit_bytes())
    checks: list[tuple[str, str, str]] = []
    if info['errors']:
        checks.append((tr('Файл читается'), 'err', '; '.join(map(str, info['errors']))[:200]))
    else:
        checks.append((tr('Файл читается'), 'ok', f'{info["format"]}, {_fmt_size(info["size"])}'))
    pcrs = project_crs(project) if project is not None else None
    if info['crs']:
        checks.append((tr('CRS известна'), 'ok', str(info['crs'])))
    elif info['type'] == 'raster':
        checks.append((tr('CRS известна'), 'warn', tr('Растр без геопривязки: потребуется регистрация по точкам')))
    elif info['type'] == 'vector':
        checks.append((tr('CRS известна'), 'warn',
                       tr('CRS в файле нет — будет использована CRS проекта ({crs})', crs=pcrs) if pcrs
                       else tr('CRS в файле нет и у проекта не задана')))
    if info['type'] == 'raster' and info['width']:
        need = int(info['width']) * int(info['height']) * max(3, int(info['bands'] or 1)) * 4
        checks.append((tr('Размер в пределах лимита памяти'), 'ok' if need <= limit else 'warn',
                       tr('≈{need} при обработке, лимит {limit}', need=_fmt_size(need), limit=_fmt_size(limit))
                       + ('' if need <= limit else tr(' — будет использована блочная обработка'))))
    elif info['type'] == 'vector' and info['size'] is not None:
        ok = info['size'] <= MAX_VECTOR_BYTES
        checks.append((tr('Размер в пределах лимита памяти'), 'ok' if ok else 'err',
                       tr('{size}, лимит {limit}', size=_fmt_size(info['size']), limit=_fmt_size(MAX_VECTOR_BYTES))))
    for w in info.get('warnings', [])[:3]:
        # предупреждение о растре без геопривязки уже есть в проверке CRS (на любом языке интерфейса)
        if 'без геопривязки' not in str(w) and str(w) != tr('Растр без геопривязки: измерения только в пикселях'):  # i18n: skip
            checks.append((tr('Предупреждение'), 'warn', str(w)[:200]))
    info['checks'] = checks
    info['state'] = 'err' if any(s == 'err' for _, s, _ in checks) else (
        'warn' if any(s == 'warn' for _, s, _ in checks) else 'ok')
    low = p.stem.lower()
    if info['type'] == 'vector':
        info['source_type'] = 'vector'
    elif any(k in low for k in ('dem', 'dtm', 'srtm', 'рельеф', 'высот')):  # i18n: skip
        info['source_type'] = 'dem'
    else:
        info['source_type'] = 'raster' if info['crs'] else 'scan'
    info['year'] = _guess_year(p.stem)
    return info


class ImportDialog(QDialog):
    """Импорт нескольких файлов: таблица (формат, размер, состояние, тип, дата, роль, CRS) и проверки.

    ``specs()`` — список словарей {path, name, type, date, year, epoch, role, crs, format, state};
    импорт выполняет ``apply_import(project, specs)``.
    """

    COLS = [N_('Файл'), N_('Формат'), N_('Размер'), N_('Состояние'), N_('Тип источника'), N_('Дата / год'), N_('Роль'),
            'CRS']

    def __init__(self, project=None, parent=None, files=None) -> None:
        if isinstance(project, QWidget) and isinstance(parent, Project):   # порядок (parent, project) из контракта
            project, parent = parent, project
        project, _win, parent = _split_win(project, parent)
        super().__init__(parent)
        self.project = project
        self.setWindowTitle(tr('Импорт данных'))
        self.setMinimumSize(900, 520)
        self.setAcceptDrops(True)
        self.infos: list[dict] = []
        self.result_specs: list[dict] | None = None
        self.table = QTableWidget(0, len(self.COLS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in self.COLS])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._show_checks)
        self.checks = QListWidget()
        self.checks.setMaximumWidth(330)
        add = QPushButton(tr('Добавить файлы…'))
        add.clicked.connect(self._browse)
        self.remove_btn = QPushButton(tr('Убрать из списка'))
        self.remove_btn.clicked.connect(self.remove_selected)
        self.drop_hint = _muted(tr('Перетащите файлы сюда или нажмите «Добавить файлы…». Поддерживаются PNG, JPEG, '
                                   'TIFF/GeoTIFF, GeoJSON, Shapefile, GeoPackage, KML, CSV.'))
        self.summary = _muted('')
        self.import_btn = QPushButton(tr('Импортировать'))
        self.import_btn.setProperty('primary', True)
        self.import_btn.clicked.connect(self._accept)
        cancel = QPushButton(tr('Отмена'))
        cancel.clicked.connect(self.reject)
        top = QHBoxLayout()
        top.addWidget(add)
        top.addWidget(self.remove_btn)
        top.addStretch(1)
        split = QSplitter()
        split.addWidget(self.table)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        h = QLabel(tr('ПРОВЕРКИ'))
        h.setObjectName('panelhead')
        rv.addWidget(h)
        rv.addWidget(self.checks, 1)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(self.summary, 1)
        bottom.addWidget(cancel)
        bottom.addWidget(self.import_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(_head(tr('Импорт данных'), tr('Проверка формата, CRS, геометрии и размера; исходные файлы не '
                                                     'изменяются')))
        lay.addLayout(top)
        lay.addWidget(self.drop_hint)
        lay.addWidget(split, 1)
        lay.addLayout(bottom)
        self._update_summary()
        if files:
            self.add_files(files)
        enable_header_tips(self)          # полный текст заголовков столбцов — в подсказке

    # ---- файлы ----------------------------------------------------------------------------------

    def _browse(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, tr('Добавить файлы'), '',
            tr('Данные (*.png *.jpg *.jpeg *.tif *.tiff *.geojson *.json *.shp *.gpkg *.kml *.csv);;Все файлы (*)'))
        if files:
            self.add_files(files)

    def dragEnterEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e) -> None:  # noqa: N802
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e) -> None:  # noqa: N802
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.add_files(paths)
            e.acceptProposedAction()

    def add_files(self, paths) -> int:
        """Добавить файлы (дубликаты пропускаются). Возвращает число добавленных."""
        known = {str(Path(i['path']).resolve()) for i in self.infos}
        added = 0
        for path in paths:
            p = Path(path)
            if str(p.resolve()) in known or p.is_dir():
                continue
            info = inspect_file(p, self.project)
            info['path'] = str(p.resolve())
            known.add(info['path'])
            self.infos.append(info)
            self._add_row(info)
            added += 1
        if added and not self.table.selectedItems():
            self.table.selectRow(self.table.rowCount() - added)
        self._update_summary()
        return added

    def _default_role(self, info: dict) -> str:
        if info['type'] != 'raster' or info['source_type'] == 'dem':
            return 'other'
        taken = {self._cell_data(r, 6) for r in range(self.table.rowCount())}
        if self.project is not None:
            taken |= {x.role for x in self.project.layers}
        for role in ('reference', 'moving'):
            if role not in taken:
                return role
        return 'other'

    def _add_row(self, info: dict) -> None:
        r = self.table.rowCount()
        self.table.insertRow(r)
        self.table.setItem(r, 0, _ro(info['name']))
        self.table.item(r, 0).setToolTip(info['path'])
        self.table.setItem(r, 1, _ro(info['format'] or '?'))
        self.table.setItem(r, 2, _ro(_fmt_size(info['size'])))
        self.table.setItem(r, 3, _ro({'ok': tr('Готов'), 'warn': tr('Предупреждение'), 'err': tr('Ошибка')}[info['state']]))
        typ = QComboBox()
        for k, t in SOURCE_TYPES.items():
            typ.addItem(tr(t), k)
        if info['type'] == 'vector':
            for i in range(typ.count()):
                if typ.itemData(i) != 'vector':
                    typ.model().item(i).setEnabled(False)
        else:
            typ.model().item(typ.findData('vector')).setEnabled(False)
        typ.setCurrentIndex(max(0, typ.findData(info['source_type'])))
        self.table.setCellWidget(r, 4, typ)
        date = QLineEdit(info['year'])
        date.setPlaceholderText(tr('ГГГГ[-ММ[-ДД]]'))
        date.textChanged.connect(lambda _t: self._show_checks())
        self.table.setCellWidget(r, 5, date)
        role = QComboBox()
        for k, t in IMPORT_ROLES.items():
            role.addItem(tr(t), k)
        role.setCurrentIndex(max(0, role.findData(self._default_role(info))))
        role.setEnabled(info['type'] == 'raster' and info['source_type'] != 'dem')
        self.table.setCellWidget(r, 6, role)
        crs = QLineEdit(str(info['crs'] or (project_crs(self.project) if self.project and info['type'] == 'vector'
                                            else '') or ''))
        crs.setPlaceholderText(tr('нет (пиксели)'))
        crs.setReadOnly(bool(info['crs']))
        crs.setToolTip(tr('CRS прочитана из файла') if info['crs'] else
                       tr('CRS в файле нет: для вектора укажите CRS данных; растр без привязки регистрируется по точкам'))
        self.table.setCellWidget(r, 7, crs)
        typ.currentIndexChanged.connect(lambda _i, c=role, t=typ: self._type_changed(t, c))

    def _type_changed(self, typ: QComboBox, role: QComboBox) -> None:
        dem = typ.currentData() == 'dem'
        if dem:
            role.setCurrentIndex(role.findData('other'))
        role.setEnabled(not dem and typ.currentData() != 'vector')

    def _cell_data(self, row: int, col: int):
        w = self.table.cellWidget(row, col)
        if isinstance(w, QComboBox):
            return w.currentData()
        if isinstance(w, QLineEdit):
            return w.text().strip()
        return None

    def remove_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedItems()}, reverse=True)
        for r in rows:
            self.table.removeRow(r)
            del self.infos[r]
        self._show_checks()
        self._update_summary()

    def _row_checks(self, r: int) -> list[tuple[str, str, str]]:
        info = self.infos[r]
        checks = list(info['checks'])
        date = self._cell_data(r, 5) or ''
        if date and parse_date(date) is None:
            checks.append((tr('Дата'), 'err', tr('Формат даты: ГГГГ, ГГГГ-ММ или ГГГГ-ММ-ДД')))
        elif date:
            checks.append((tr('Дата'), 'ok', tr('Эпоха {year}', year=date[:4])))
        else:
            checks.append((tr('Дата'), 'warn', tr('Дата не указана — источник не попадёт на шкалу эпох')))
        crs = self._cell_data(r, 7) or ''
        if crs and not info['crs']:
            from ..geo import parse_crs
            try:
                parse_crs(crs)
            except Exception:  # noqa: BLE001
                checks.append(('CRS', 'err', tr('CRS не распознана: {error}', error=crs)))
        return checks

    def _show_checks(self) -> None:
        self.checks.clear()
        rows = {i.row() for i in self.table.selectedItems()}
        if not rows:
            return
        icon = {'ok': '✓', 'warn': '!', 'err': '✗'}
        for title, st, text in self._row_checks(min(rows)):
            item = QListWidgetItem(f'{icon[st]} {title}: {text}')
            item.setToolTip(text)
            self.checks.addItem(item)
        self._update_summary()

    def _update_summary(self) -> None:
        bad = sum(1 for r in range(self.table.rowCount()) if any(s == 'err' for _, s, _ in self._row_checks(r)))
        ok = self.table.rowCount() - bad
        self.import_btn.setText(tr('Импортировать {n}', n=ok) if ok else tr('Импортировать'))
        self.import_btn.setEnabled(ok > 0)
        self.remove_btn.setEnabled(self.table.rowCount() > 0)
        self.summary.setText(tr('Файлов: {n}', n=self.table.rowCount())
                             + (tr('; с ошибками (не будут импортированы): {n}', n=bad) if bad else ''))

    def specs(self, include_errors: bool = False) -> list[dict]:
        out = []
        for r, info in enumerate(self.infos):
            checks = self._row_checks(r)
            err = any(s == 'err' for _, s, _ in checks)
            if err and not include_errors:
                continue
            date = self._cell_data(r, 5) or ''
            year = int(date[:4]) if date and parse_date(date) is not None else None
            out.append({'path': info['path'], 'name': Path(info['path']).stem, 'type': self._cell_data(r, 4),
                        'kind': info['type'], 'date': date if year else '', 'year': year,
                        'epoch': f'E{year}' if year else None, 'role': self._cell_data(r, 6) or 'other',
                        'crs': self._cell_data(r, 7) or None, 'crs_from_file': bool(info['crs']),
                        'format': info['format'], 'size': info['size'], 'sha256': info['sha256'],
                        'state': 'err' if err else info['state'], 'checks': checks})
        return out

    def _accept(self) -> None:
        specs = self.specs()
        if not specs:
            QMessageBox.information(self, tr('Импорт'), tr('Нет файлов без ошибок для импорта.'))
            return
        roles = [s['role'] for s in specs if s['role'] in ('reference', 'moving')]
        if len(roles) != len(set(roles)):
            QMessageBox.warning(self, tr('Импорт'), tr('Роль «Эталон» или «Совмещаемая» назначена нескольким файлам.'))
            return
        self.result_specs = specs
        self.accept()

    @classmethod
    def ask(cls, parent=None, project=None, files=None) -> list[dict] | None:
        dlg = cls(project, parent, files=files)
        return dlg.result_specs if dlg.exec() else None


def _converted_dir(project: Project) -> Path:
    if project.path is not None:
        return project.path.parent / (project.path.stem + '_data')
    from .. import settings as cz
    return cz.data_paths()['cache'] / 'converted'


def apply_import(project: Project, specs: list[dict], converted_dir: str | Path | None = None) -> list[str]:
    """Импортировать файлы по спецификациям ImportDialog. Возвращает список ошибок (пустой — всё успешно).

    Векторы не-GeoJSON конвертируются в GeoJSON-копию (исходник не меняется), как в «Импорт векторов».
    Дата задаётся слою и добавляется в project.extra['epochs']; эпохи A/B назначаются, если не заданы.
    """
    from ..io_adapters import load_vector, save_vector
    errors: list[str] = []
    for spec in specs:
        p = Path(spec['path'])
        name = spec.get('name') or p.stem
        try:
            kind = spec.get('kind') or ('vector' if spec.get('type') == 'vector' else 'raster')
            path = p
            converted = False
            if kind == 'vector' and p.suffix.lower() not in ('.geojson', '.json'):
                fs = load_vector(p, crs=spec.get('crs') or None)
                out_dir = Path(converted_dir) if converted_dir else _converted_dir(project)
                out_dir.mkdir(parents=True, exist_ok=True)
                path = out_dir / (p.stem + '.converted.geojson')
                save_vector(path, fs, overwrite=True)
                converted = True
            role = 'dem' if spec.get('type') == 'dem' and kind == 'raster' else spec.get('role') or 'other'
            if kind != 'raster' and role != 'other':
                role = 'other'
            layer = project.add_layer(path, name, role)
            if converted:
                layer.info['converted_from'] = {'name': p.name, 'format': p.suffix.lower().lstrip('.')}
            layer.info['source_type'] = spec.get('type') or kind
            if spec.get('crs') and not spec.get('crs_from_file'):
                layer.info['crs_assigned'] = spec['crs']
            if spec.get('date'):
                project.set_date(layer.id, spec['date'])
                epochs = project.extra.setdefault('epochs', [])
                if isinstance(epochs, list):
                    epochs.append({'id': spec.get('epoch') or f'E{spec["date"][:4]}', 'layer_id': layer.id,
                                   'date': spec['date'], 'source': 'import'})
        except Exception as exc:  # noqa: BLE001 — ошибка одного файла не прерывает импорт остальных
            errors.append(f'{p.name}: {exc}')
    ref, mov = project.layer_by_role('reference'), project.layer_by_role('moving')
    if ref is not None and mov is not None and not (project.epochs.get('a') or project.epochs.get('b')):
        try:
            project.set_epochs(ref.id, mov.id)
        except Exception as exc:  # noqa: BLE001
            errors.append(tr('Эпохи A/B: {error}', error=exc))
    project.dirty = True
    return errors


# ================================================================================================ история

def _run_meta(project: Project, rec) -> dict:
    """meta.json запуска (метаданные, предупреждения, RMSE) без загрузки массивов."""
    pending = getattr(project, '_pending', {}) or {}
    if rec.id in pending:
        r = pending[rec.id]
        return {'metadata': r.metadata, 'warnings': r.warnings, 'fit_rmse_px': r.fit_rmse_px,
                'validation_rmse_px': r.validation_rmse_px}
    try:
        f = project.results_dir() / rec.directory / 'meta.json'
        return json.loads(f.read_text(encoding='utf-8'))
    except (OSError, ValueError, ProjectError):
        return {}


def run_status(rec, meta: dict) -> str:
    """Статус запуска — ключ перевода (по нему идёт отбор); для показа — ``tr(статус)``."""
    st = str((rec.statistics or {}).get('status', '')).lower()
    if st in ('cancelled', 'canceled', 'отменено'):  # i18n: skip
        return N_('Отменено')
    if meta.get('warnings'):
        return N_('Требует проверки')
    return N_('Готово')


def _layer_name(project: Project, lid) -> str:
    if not lid:
        return '—'
    try:
        return project.layer(lid).name
    except ProjectError:
        return tr('(удалён: {id})', id=lid)


def _flat(d: dict, prefix: str = '') -> dict:
    out = {}
    for k, v in (d or {}).items():
        if k in ('diagnostics', 'method_note', 'memory_note'):
            continue
        key = f'{prefix}{k}'
        if isinstance(v, dict):
            out.update(_flat(v, key + '.'))
        elif isinstance(v, list):
            out[key] = json.dumps(v, ensure_ascii=False)[:80]
        else:
            out[key] = v
    return out


def compare_runs(project: Project, prev, cur) -> list[dict]:
    """Строки сравнения двух запусков: раздел, ключ, предыдущий, текущий, разница (для чисел), изменено."""
    rows = []
    pm, cm = _run_meta(project, prev), _run_meta(project, cur)
    sections = ((tr('Параметры'), _flat(prev.params), _flat(cur.params)),
                (tr('Метрики'), {**_flat(prev.statistics), 'fit_rmse_px': pm.get('fit_rmse_px'),
                             'validation_rmse_px': pm.get('validation_rmse_px')},
                 {**_flat(cur.statistics), 'fit_rmse_px': cm.get('fit_rmse_px'),
                  'validation_rmse_px': cm.get('validation_rmse_px')}))
    for title, a, b in sections:
        for k in sorted(set(a) | set(b)):
            va, vb = a.get(k), b.get(k)
            delta = None
            if isinstance(va, int | float) and isinstance(vb, int | float) and not isinstance(va, bool) \
                    and not isinstance(vb, bool):
                delta = vb - va
            rows.append({'section': title, 'key': k, 'previous': va, 'current': vb, 'delta': delta,
                         'changed': va != vb})
    return rows


def _fmt_val(v) -> str:
    if v is None:
        return '—'
    if isinstance(v, float):
        return f'{v:.6g}'
    return str(v)


class HistoryDialog(QDialog):
    """История анализов: таблица запусков с поиском и фильтром, сведения, сравнение с предыдущим, Undo-стек."""

    open_run = Signal(str)
    repeat_run = Signal(str)

    def __init__(self, project, parent=None, undo_stack=None) -> None:
        project, win, parent = _split_win(project, parent)
        super().__init__(parent)
        if undo_stack is None and win is not None:
            undo_stack = getattr(win, 'undo_stack', None)
        self.project = project
        self.undo_stack = undo_stack
        self.setWindowTitle(tr('История анализов'))
        self.setMinimumSize(980, 560)
        self._meta = {r.id: _run_meta(project, r) for r in project.runs}

        self.search = QLineEdit()
        self.search.setPlaceholderText(tr('Поиск по задачам: идентификатор, слой, метод…'))
        self.status = QComboBox()
        self.status.addItem(tr('Все'), '')
        counts = {s: 0 for s in STATUS_TITLES}
        for r in project.runs:
            counts[run_status(r, self._meta[r.id])] += 1
        for s in STATUS_TITLES:
            self.status.addItem(f'{tr(s)} ({counts[s]})', s)
            if not counts[s]:
                self.status.model().item(self.status.count() - 1).setEnabled(False)
        self.count = _muted('')
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([tr('Запуск'), tr('Дата'), tr('Эталон → Совмещаемая'), tr('Метод'),
                                              tr('Изменения'), tr('Статус')])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().setVisible(False)
        # по содержимому (идентификатор, дата, пара слоёв видны целиком), остаток — последнему столбцу
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.details = QTextBrowser()
        self.diff = QTableWidget(0, 5)
        self.diff.setHorizontalHeaderLabels([tr('Раздел'), tr('Параметр / метрика'), tr('Предыдущий'), tr('Текущий'), tr('Разница')])
        self.diff.verticalHeader().setVisible(False)
        self.diff.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.diff_note = _muted(tr('Выберите запуск и нажмите «Сравнить с предыдущим».'))
        diffw = QWidget()
        dv = QVBoxLayout(diffw)
        dv.setContentsMargins(0, 0, 0, 0)
        dv.addWidget(self.diff_note)
        dv.addWidget(self.diff, 1)
        self.right = QTabWidget()
        self.right.addTab(self.details, tr('Сведения'))
        self.right.addTab(diffw, tr('Сравнение'))
        self.open_btn = QPushButton(tr('Открыть результат'))
        self.open_btn.setProperty('primary', True)
        self.repeat_btn = QPushButton(tr('Повторить с теми же параметрами'))
        self.compare_btn = QPushButton(tr('Сравнить с предыдущим'))
        self.open_btn.clicked.connect(self._open)
        self.repeat_btn.clicked.connect(self._repeat)
        self.compare_btn.clicked.connect(self.compare_with_previous)

        runs_page = QWidget()
        rl = QVBoxLayout(runs_page)
        filt = QHBoxLayout()
        filt.addWidget(self.search, 1)
        filt.addWidget(self.status)
        filt.addWidget(self.count)
        rl.addLayout(filt)
        split = QSplitter()
        split.addWidget(self.table)
        split.addWidget(self.right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        rl.addWidget(split, 1)
        btns = QHBoxLayout()
        btns.addWidget(_muted(tr('Новый запуск сохраняется отдельно и не подменяет предыдущий результат')), 1)
        btns.addWidget(self.compare_btn)
        btns.addWidget(self.repeat_btn)
        btns.addWidget(self.open_btn)
        rl.addLayout(btns)

        undo_page = QWidget()
        ul = QVBoxLayout(undo_page)
        self.undo_list = QListWidget()
        ul.addWidget(_muted(tr('Действия, которые можно отменить (Ctrl+Z) и вернуть (Ctrl+Y) в главном окне. '
                               'Последнее действие — вверху. Исходные файлы и результаты анализа в отмену не входят.')))
        ul.addWidget(self.undo_list, 1)

        self.tabs = QTabWidget()
        self.tabs.addTab(runs_page, tr('Запуски'))
        self.tabs.addTab(undo_page, tr('Отмена действий'))
        close = QPushButton(tr('Закрыть'))
        close.clicked.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(_head(tr('История анализов'), tr('Каждая задача хранит входные данные, параметры, версии '
                                                        'алгоритмов, метрики и предупреждения')))
        lay.addWidget(self.tabs, 1)
        crow = QHBoxLayout()
        crow.addStretch(1)
        crow.addWidget(close)
        lay.addLayout(crow)

        self.search.textChanged.connect(self.refresh)
        self.status.currentIndexChanged.connect(self.refresh)
        self.table.itemSelectionChanged.connect(self._selected)
        self.refresh()
        self.refresh_undo()
        enable_header_tips(self)          # полный текст заголовков столбцов — в подсказке

    # ---- данные ---------------------------------------------------------------------------------

    def _row_texts(self, rec) -> list[str]:
        st = rec.statistics or {}
        frac = st.get('changed_fraction_of_overlap')
        p = rec.params or {}
        return [rec.id, rec.created.replace('T', ' '),
                f'{_layer_name(self.project, rec.reference_layer)} → {_layer_name(self.project, rec.moving_layer)}',
                f'{p.get("registration", "—")} · {p.get("method", "—")}',
                f'{frac * 100:.2f} %' if isinstance(frac, int | float) else '—',
                tr(run_status(rec, self._meta.get(rec.id, {})))]

    def visible_run_ids(self) -> list[str]:
        return [self.table.item(r, 0).text() for r in range(self.table.rowCount())]

    def refresh(self) -> None:
        q = self.search.text().strip().lower()
        want = self.status.currentData()
        self.table.setRowCount(0)
        for rec in reversed(self.project.runs):
            texts = self._row_texts(rec)
            if want and run_status(rec, self._meta.get(rec.id, {})) != want:
                continue
            if q and q not in ' '.join(texts).lower() and q not in json.dumps(rec.params, ensure_ascii=False).lower():
                continue
            r = self.table.rowCount()
            self.table.insertRow(r)
            for c, t in enumerate(texts):
                self.table.setItem(r, c, _ro(t))
        self.count.setText(tr('{shown} из {total}', shown=self.table.rowCount(), total=len(self.project.runs)))
        if self.table.rowCount():
            self.table.selectRow(0)
        else:
            empty = (tr('Запусков нет. Выполните сравнение — каждый запуск сохраняется в историю.')
                     if not self.project.runs else tr('Нет запусков, подходящих под условия.'))
            self.details.setHtml(f'<p>{empty}</p>')
        self._selected()

    def refresh_undo(self) -> None:
        self.undo_list.clear()
        st = self.undo_stack
        if st is None:
            self.undo_list.addItem(tr('История отмены недоступна для этого окна.'))
            return
        undo = [lab for lab, _ in getattr(st, '_undo', [])]
        redo = [lab for lab, _ in getattr(st, '_redo', [])]
        if hasattr(st, 'labels'):
            try:
                undo = list(st.labels())
            except Exception:  # noqa: BLE001
                pass
        for lab in reversed(redo):
            self.undo_list.addItem(tr('↷ {label} (отменено, можно вернуть)', label=lab))
        for lab in reversed(undo):
            self.undo_list.addItem(f'↶ {lab}')
        if not undo and not redo:
            self.undo_list.addItem(tr('Нет действий для отмены.'))

    def current_run_id(self) -> str | None:
        rows = {i.row() for i in self.table.selectedItems()}
        return self.table.item(min(rows), 0).text() if rows else None

    def _rec(self, run_id):
        return next((r for r in self.project.runs if r.id == run_id), None)

    def _selected(self) -> None:
        rid = self.current_run_id()
        rec = self._rec(rid)
        for b in (self.open_btn, self.repeat_btn):
            b.setEnabled(rec is not None)
        idx = self.project.runs.index(rec) if rec is not None else -1
        self.compare_btn.setEnabled(idx > 0)
        self.compare_btn.setToolTip('' if idx > 0 else tr('Нет более раннего запуска'))
        if rec is None:
            return
        self.details.setHtml(self._details_html(rec))

    def _details_html(self, rec) -> str:
        import html as h
        meta = self._meta.get(rec.id, {})
        md = meta.get('metadata') or {}
        ctx = md.get('project_context') or {}

        def table(pairs) -> str:
            return '<table cellpadding="2">' + ''.join(
                f'<tr><td style="color:gray">{h.escape(str(k))}</td><td>{h.escape(_fmt_val(v))}</td></tr>'
                for k, v in pairs) + '</table>'
        inputs = []
        for role, key, lid in ((tr('Эталон'), 'reference', rec.reference_layer),
                               (tr('Совмещаемая'), 'moving', rec.moving_layer)):
            c = ctx.get(key) or {}
            inputs.append((role, f'{_layer_name(self.project, lid)}'
                                 + (f' · {c.get("date")}' if c.get('date') else '')
                                 + (f' · sha256 {str(c.get("sha256"))[:12]}…' if c.get('sha256') else '')))
        metrics = [(k, v) for k, v in _flat(rec.statistics).items()]
        metrics += [(tr('RMSE подгонки, пикс.'), meta.get('fit_rmse_px')),
                    (tr('RMSE на контрольных точках, пикс.'), meta.get('validation_rmse_px'))]
        versions = [('Cartalyze', md.get('cartalyze_version')), (tr('Движок'), md.get('engine')),
                    (tr('SHA-256 маски'), md.get('changes_sha256'))]
        warns = meta.get('warnings') or []
        wl = ''.join(f'<li>{h.escape(str(w))}</li>' for w in warns) or f'<li>{h.escape(tr("Без предупреждений"))}</li>'
        def h4(title: str) -> str:
            return f'<h4>{h.escape(title)}</h4>'
        missing = ''
        if not meta:
            note = tr('Файлы результата не найдены: показаны сведения из проекта.')
            missing = f'<p style="color:gray">{h.escape(note)}</p>'
        return (f'<h3>{h.escape(rec.id)}</h3><p>{h.escape(tr(run_status(rec, meta)))} · '
                f'{h.escape(rec.created.replace("T", " "))}</p>'
                f'{h4(tr("Входные данные"))}{table(inputs)}{h4(tr("Параметры"))}{table(_flat(rec.params).items())}'
                f'{h4(tr("Метрики"))}{table(metrics)}{h4(tr("Версии"))}{table(versions)}'
                f'{h4(tr("Предупреждения"))}<ul>{wl}</ul>' + missing)

    # ---- действия -------------------------------------------------------------------------------
    def _open(self) -> None:
        rid = self.current_run_id()
        if rid:
            self.open_run.emit(rid)
            self.accept()

    def _repeat(self) -> None:
        rid = self.current_run_id()
        if rid:
            self.repeat_run.emit(rid)
            self.accept()

    def compare_with_previous(self) -> list[dict]:
        rec = self._rec(self.current_run_id())
        if rec is None:
            return []
        idx = self.project.runs.index(rec)
        if idx <= 0:
            self.diff_note.setText(tr('Это первый запуск: сравнивать не с чем.'))
            self.diff.setRowCount(0)
            self.right.setCurrentIndex(1)
            return []
        prev = self.project.runs[idx - 1]
        rows = compare_runs(self.project, prev, rec)
        self.diff.setRowCount(0)
        changed = 0
        for row in rows:
            r = self.diff.rowCount()
            self.diff.insertRow(r)
            vals = [row['section'], row['key'], _fmt_val(row['previous']), _fmt_val(row['current']),
                    '' if row['delta'] is None else f'{row["delta"]:+.6g}']
            for c, v in enumerate(vals):
                it = _ro(v)
                if row['changed']:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                self.diff.setItem(r, c, it)
            changed += row['changed']
        self.diff_note.setText(tr('{previous} → {current}: различаются {changed} из {total} значений (выделены жирным).',
                                  previous=prev.id, current=rec.id, changed=changed, total=len(rows)))
        self.right.setCurrentIndex(1)
        return rows


# ================================================================================================ экспорт

def _shift_georef(geo, x0: int, y0: int):
    if geo is None:
        return None
    from ..geo import GeoRef
    a, b, c, d, e, f = geo.transform
    return GeoRef((a, b, a * x0 + b * y0 + c, d, e, d * x0 + e * y0 + f), geo.crs)


def _refresh_result(res, note: dict):
    """Пересчитать области, статистику и контрольную сумму после обрезки/перепроецирования."""
    from ..analysis import find_regions
    from ..geo import pixel_area_m2
    changes = np.asarray(res.changes, bool) & np.asarray(res.overlap, bool)
    ov = int(np.asarray(res.overlap, bool).sum())
    ch = int(changes.sum())
    stats = {**res.statistics, 'overlap_pixels': ov, 'changed_pixels': ch,
             'changed_fraction_of_overlap': (ch / ov) if ov else None}
    regions = find_regions(changes, res.georef)
    stats['regions'] = getattr(regions, 'total', len(regions))
    area = pixel_area_m2(res.georef, ch) if res.georef is not None else None
    if area is not None:
        stats['changed_area_m2'] = area
    else:
        stats.pop('changed_area_m2', None)
    meta = {**res.metadata, 'changes_sha256': hashlib.sha256(changes.tobytes()).hexdigest(),
            'export_transform': note}
    return dataclasses.replace(res, changes=changes, statistics=stats, regions=regions, metadata=meta)


def area_rect(res, area) -> tuple[int, int, int, int] | None:
    """Прямоугольник (x0, y0, x1, y1) области экспорта в пикселях результата; None — весь лист."""
    h, w = res.changes.shape[:2]
    if area in (None, 'whole'):
        return None
    if area == 'overlap':
        ys, xs = np.nonzero(np.asarray(res.overlap, bool))
        if not len(xs):
            raise ValueError(tr('Перекрытие A∩B пусто'))
        return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
    if isinstance(area, list | tuple) and len(area) == 4:
        x0, y0, x1, y1 = (int(round(float(v))) for v in area)
        x0, x1 = sorted((max(0, min(w, x0)), max(0, min(w, x1))))
        y0, y1 = sorted((max(0, min(h, y0)), max(0, min(h, y1))))
        if x1 - x0 < 1 or y1 - y0 < 1:
            raise ValueError(tr('Область интереса вне растра результата'))
        return x0, y0, x1, y1
    raise ValueError(tr('Неизвестная область экспорта: {area}', area=repr(area)))


def _grids(res) -> dict:
    """Растровые поля результата в сетке эталона (changes, overlap, registered, difference …)."""
    shape = np.asarray(res.changes).shape[:2]
    out = {}
    for f in dataclasses.fields(res):
        v = getattr(res, f.name)
        if f.name != 'matrix' and isinstance(v, np.ndarray) and v.ndim >= 2 and v.shape[:2] == shape:
            out[f.name] = v
    return out


def apply_area(res, rgb, area):
    rect = area_rect(res, area)
    if rect is None:
        return res, rgb
    x0, y0, x1, y1 = rect
    out = dataclasses.replace(res, georef=_shift_georef(res.georef, x0, y0),
                              **{k: v[y0:y1, x0:x1] for k, v in _grids(res).items()})
    out = _refresh_result(out, {'area_px': [x0, y0, x1, y1]})
    return out, (rgb[y0:y1, x0:x1] if rgb is not None else None)


def reprojection_available() -> bool:
    from .. import geo
    return hasattr(geo, 'reproject_raster')


def apply_crs(res, rgb, dst_crs: str | None):
    """Перепроецировать результат (только при наличии geo.reproject_raster и геопривязки)."""
    if not dst_crs or res.georef is None or not res.georef.crs:
        return res, rgb
    from ..geo import parse_crs
    if parse_crs(dst_crs) == parse_crs(res.georef.crs):
        return res, rgb
    if not reprojection_available():
        raise ValueError(tr('Перепроецирование растров в этой сборке недоступно'))
    from ..geo import reproject_raster
    geo = res.georef

    def rp(a, mask=False):
        a = np.asarray(a)
        src = a.astype(np.uint8) if a.dtype == bool else a
        try:
            out, g = reproject_raster(src, geo, dst_crs, interpolation='nearest' if mask else 'bilinear')
        except TypeError:                                   # старая сигнатура без interpolation
            out, g = reproject_raster(src, geo, dst_crs)
        out = np.asarray(out)
        return (np.nan_to_num(out) > 0.5 if a.dtype == bool else out), g
    changed: dict = {}
    g2 = None
    for k, v in _grids(res).items():
        changed[k], g = rp(v, mask=np.asarray(v).dtype == bool)
        g2 = g2 or g
    rgb2 = rp(rgb)[0] if rgb is not None else None
    out = dataclasses.replace(res, georef=g2, **changed)
    return _refresh_result(out, {'reprojected_from': geo.crs, 'crs': dst_crs}), rgb2


def _vector_path(base: Path, fmt: str) -> Path:
    return base.with_suffix(VECTOR_SAVE_FORMATS[fmt][1])


def _written(path: Path) -> list[Path]:
    if path.suffix.lower() == '.shp':
        return [p for p in (path.with_suffix(s) for s in ('.shp', '.shx', '.dbf', '.prj', '.cpg')) if p.is_file()]
    return [path] if path.is_file() else []


def planned_names(prefix: str, key: str, fmt: str) -> list[str]:
    """Имена файлов, которые будут записаны для элемента (без папки)."""
    from ..export import EXPORT_EXT
    stem = f'{prefix}_{key.replace(":", "_")}'
    if key == 'result' or key.startswith('run:'):
        return [f'{stem}.{EXPORT_EXT.get(fmt, fmt)}']
    if fmt in VECTOR_SAVE_FORMATS:
        ext = VECTOR_SAVE_FORMATS[fmt][1]
        if fmt == 'shp':
            return [f'{stem}{s}' for s in ('.shp', '.shx', '.dbf', '.prj', '.cpg')]
        return [f'{stem}{ext}']
    if key.startswith('research:'):
        return [f'{stem}.html']
    return [f'{stem}.{fmt}']


def _rgb_for(project: Project, layer_id, shape):
    from ..io_raster import to_rgb_u8
    if layer_id:
        try:
            rgb = to_rgb_u8(project.get_data(layer_id))
            if rgb.shape[:2] == tuple(shape[:2]):
                return rgb
        except Exception:  # noqa: BLE001
            pass
    return None


def _load_source(project: Project, source, current_result):
    """(result, reference_rgb, run_id|None) для 'current' или идентификатора запуска."""
    if source == 'current':
        res = current_result if current_result is not None else project.last_result
        if res is None:
            raise ValueError(tr('Нет текущего результата'))
        ref = project.layer_by_role('reference')
        rgb = _rgb_for(project, ref.id if ref else None, res.changes.shape)
        return res, rgb, None
    rec = next((r for r in project.runs if r.id == source), None)
    if rec is None:
        raise ValueError(tr('Запуск не найден: {id}', id=source))
    res = project.load_result(rec.id)
    return res, _rgb_for(project, rec.reference_layer, res.changes.shape), rec.id


def _fallback_rgb(res):
    from ..io_raster import to_rgb_u8
    try:
        rgb = to_rgb_u8(np.asarray(res.registered))
        if rgb.shape[:2] == res.changes.shape[:2]:
            return rgb
    except Exception:  # noqa: BLE001
        pass
    return np.zeros((*res.changes.shape[:2], 3), np.uint8)


def _export_vector(res, kind: str, fmt: str, path: Path, project: Project) -> tuple[Path, list[str]]:
    from shapely.geometry import box

    from ..export import changes_polygons
    from ..io_adapters import save_vector
    from ..io_vector import Feature, FeatureSet
    if res.georef is None or not res.georef.crs:
        raise ValueError(tr('Эталон не геореферирован: векторный экспорт в координатах невозможен'))
    if kind == 'contours':
        feats = [Feature(g, {'id': i + 1, 'note': tr('контур области различий')}, i + 1)
                 for i, g in enumerate(changes_polygons(res))]
    else:
        from ..objects import analyze_objects
        feats = []
        for it in analyze_objects(res.changes, res.georef, project.annotations):
            x, y, w, h = it['bbox']
            xy = res.georef.pixel_to_xy([[x - 0.5, y - 0.5], [x + w - 0.5, y + h - 0.5]])
            props = {k: it[k] for k in ('id', 'pixels', 'area_m2', 'perimeter_px', 'compactness', 'elongation',
                                        'solidity', 'nearest_neighbour', 'nearest_unit')}
            props['roi_ids'] = ','.join(map(str, it['roi_ids']))
            feats.append(Feature(box(*xy.min(axis=0), *xy.max(axis=0)), props, it['id']))
    out = _vector_path(path, fmt)
    warnings = save_vector(out, FeatureSet(feats, res.georef.crs), overwrite=True)
    return out, list(warnings)


def perform_export(project: Project, plan: dict, current_result=None, progress=None, cancel=None) -> dict:
    """Записать выбранные элементы. plan = {folder, prefix, items: [(key, fmt)], area, crs, metadata: bool}.

    key: 'result' | 'run:<id>' | 'contours' | 'objects' | 'statistics' | 'rois' | 'research:<id>'.
    Источник для contours/objects/statistics — plan['primary'] ('current' или id запуска).
    Возвращает {'files': [пути], 'errors': [тексты], 'warnings': [...], 'metadata': путь|None}.
    """
    from .. import __version__
    from ..export import export_result, export_rois
    progress = progress or (lambda _f, _m: None)
    folder = Path(plan['folder'])
    folder.mkdir(parents=True, exist_ok=True)
    prefix = plan.get('prefix') or 'cartalyze'
    files: list[Path] = []
    errors: list[str] = []
    warnings: list[str] = []
    record: list[dict] = []
    cache: dict = {}

    def prepared(source):
        if source not in cache:
            res, rgb, rid = _load_source(project, source, current_result)
            res, rgb = apply_area(res, rgb, plan.get('area'))
            res, rgb = apply_crs(res, rgb, plan.get('crs'))
            cache[source] = (res, rgb, rid)
        return cache[source]

    items = list(plan.get('items', []))
    for n, (key, fmt) in enumerate(items):
        if cancel is not None:
            cancel.check()
        progress(n / max(1, len(items)), tr('Экспорт: {item} ({format})', item=key, format=fmt))
        base = folder / f'{prefix}_{key.replace(":", "_")}'
        try:
            written: list[Path] = []
            entry: dict = {'item': key, 'format': fmt}
            if key == 'result' or key.startswith('run:'):
                source = 'current' if key == 'result' else key.split(':', 1)[1]
                res, rgb, rid = prepared(source)
                from ..export import EXPORT_EXT
                info = export_result(res, rgb if rgb is not None else _fallback_rgb(res), fmt,
                                     base.with_suffix('.' + EXPORT_EXT.get(fmt, fmt)))
                written = [Path(info['path'])]
                entry.update(run_id=rid, params=res.params.to_dict(), check=info.get('check'),
                             changes_sha256=res.metadata.get('changes_sha256'))
            elif key in ('contours', 'objects'):
                res, _rgb, rid = prepared(plan.get('primary', 'current'))
                entry['run_id'] = rid
                if key == 'objects' and fmt == 'csv':
                    from ..objects import analyze_objects, export_objects_csv
                    written = [export_objects_csv(analyze_objects(res.changes, res.georef, project.annotations),
                                                  base.with_suffix('.csv'))]
                else:
                    out, warn = _export_vector(res, key, fmt, base, project)
                    written = _written(out)
                    warnings += [f'{out.name}: {w}' for w in warn]
            elif key == 'statistics':
                res, _rgb, rid = prepared(plan.get('primary', 'current'))
                entry['run_id'] = rid
                stats = {k: v for k, v in _flat(res.statistics).items()}
                rois = project.roi_statistics(res) if any(a.get('kind') == 'roi' for a in project.annotations) else []
                if fmt == 'csv':
                    from ..statistics import export_statistics_csv
                    rows = [{'metric': k, 'value': v} for k, v in stats.items()]
                    rows += [{'metric': f'roi:{r.get("id")}:{k}', 'value': v} for r in rois for k, v in r.items()
                             if k != 'id']
                    written = [export_statistics_csv(rows, base.with_suffix('.csv'))]
                else:
                    p = base.with_suffix('.json')
                    p.write_text(json.dumps({'statistics': stats, 'roi_statistics': rois, 'run_id': rid},
                                            ensure_ascii=False, indent=2, default=str), encoding='utf-8')
                    json.loads(p.read_text(encoding='utf-8'))
                    written = [p]
            elif key == 'rois':
                res = None
                try:
                    res = prepared(plan.get('primary', 'current'))[0] if plan.get('area') in (None, 'whole') \
                        and not plan.get('crs_changed') else None
                except Exception:  # noqa: BLE001 — области экспортируются и без результата
                    res = None
                info = export_rois(project, res, fmt, base.with_suffix('.' + fmt))
                written = [Path(info['path'])]
            elif key.startswith('research:'):
                from .. import research
                rid = key.split(':', 1)[1]
                results = [r for r in research.list_results(project) if str(r.get('id')) == rid]
                if not results:
                    raise ValueError(tr('Результат исследования не найден: {id}', id=rid))
                written = [Path(research.export_report_html(results, base.with_suffix('.html')))]
            else:
                raise ValueError(tr('Неизвестный элемент экспорта: {item}', item=key))
            entry['files'] = [{'name': p.name, 'bytes': p.stat().st_size, 'sha256': _sha(p)} for p in written]
            record.append(entry)
            files += written
        except Exception as exc:  # noqa: BLE001 — ошибка одного элемента не прерывает остальные
            from ..tasks import Cancelled
            if isinstance(exc, Cancelled):
                raise
            errors.append(f'{key} ({fmt}): {exc}')
    meta_path = None
    if plan.get('metadata'):
        try:
            from ..contracts import environment_info
            env = environment_info()
        except Exception:  # noqa: BLE001
            env = {'app_version': __version__}
        inputs = [{'name': x.name, 'role': x.role, 'kind': x.kind, 'date': x.date, 'sha256': x.sha256,
                   'file': Path(x.path).name} for x in project.layers]
        meta = {'format': 'cartalyze-export-metadata', 'version': 1, 'created': time.strftime('%Y-%m-%dT%H:%M:%S'),
                'cartalyze_version': __version__, 'environment': env,
                'project': {'name': project.name, 'file': Path(project.path).name if project.path else None,
                            'crs': project_crs(project)},
                'area': plan.get('area') or 'whole', 'output_crs': plan.get('crs') or project_crs(project),
                'inputs': inputs, 'items': record, 'errors': errors,
                'note': tr('Различия пикселей не равны подтверждённым изменениям территории.')}
        meta_path = folder / f'{prefix}_metadata.json'
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
        json.loads(meta_path.read_text(encoding='utf-8'))
        files.append(meta_path)
    progress(1.0, tr('Экспорт завершён'))
    return {'files': [str(p) for p in files], 'errors': errors, 'warnings': warnings,
            'metadata': str(meta_path) if meta_path else None}


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


class ExportDialog(QDialog):
    """Экспорт результатов проекта: список элементов с форматом, область, CRS, папка, метаданные,
    предварительный список файлов; запись — в фоне с прогрессом. Сигнал ``exported(list[str])``."""

    exported = Signal(list)
    COLS = ['', N_('Задача'), N_('Формат'), N_('Примечание')]

    def __init__(self, project, current_result=None, roi=None, parent=None, reference_rgb=None) -> None:
        project, win, parent = _split_win(project, parent)
        super().__init__(parent)
        self.project = project
        self.current_result = current_result if current_result is not None else project.last_result
        self.roi = list(roi) if roi is not None else None
        self.thread = None
        self.last_report: dict | None = None
        self.setWindowTitle(tr('Экспорт результатов'))
        self.setMinimumSize(900, 600)

        self.items_table = QTableWidget(0, len(self.COLS))
        self.items_table.setHorizontalHeaderLabels([tr(c) for c in self.COLS])
        self.items_table.verticalHeader().setVisible(False)
        self.items_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.items_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.items_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._keys: list[str] = []
        self._build_items()
        # столбец «Формат» — по ширине самого длинного списка форматов (иначе 59 пикс. и «Изобра…» без подсказки)
        self.items_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

        self.area = QComboBox()
        self.area.addItem(tr('Весь лист'), 'whole')
        self.area.addItem(tr('Перекрытие A∩B'), 'overlap')
        if self.roi is not None:
            self.area.addItem(tr('Выбранная область интереса'), self.roi)
        for a in project.annotations:
            if a.get('kind') == 'roi' and len(a.get('rect', [])) == 4:
                x, y, w, h = a['rect']
                self.area.addItem(tr('ОИ: {name}', name=a.get('text') or a.get('id')), [x, y, x + w, y + h])
        if self._primary_source() is None:
            self.area.setEnabled(False)
        if self.roi is None and self.area.count() == 2:
            self.area.setToolTip(tr('Области интереса не заданы: нарисуйте ОИ инструментом «Область интереса»'))

        self.src_crs = project_crs(project) or self._primary_crs()
        self.crs = QComboBox()
        self.crs.setEditable(False)
        self.crs.addItem(tr('Как в проекте ({crs})', crs=self.src_crs) if self.src_crs else tr('Как в проекте (без CRS)'), '')
        if reprojection_available() and self.src_crs:
            from .. import settings as cz
            for c in dict.fromkeys([cz.default_crs(), 'EPSG:4326', 'EPSG:3857']):
                if c != self.src_crs:
                    self.crs.addItem(c, c)
        else:
            self.crs.setEnabled(False)
            self.crs.setToolTip(tr('Перепроецирование растров в этой сборке не поддерживается: результат '
                                   'записывается в CRS проекта') if self.src_crs else
                                tr('У результата нет геопривязки: перепроецирование невозможно'))
        default_folder = (project.path.parent / 'export' / time.strftime('%Y-%m-%d') if project.path else
                          _default_export_root() / time.strftime('%Y-%m-%d'))
        self.folder = QLineEdit(str(default_folder))
        browse = QPushButton(tr('Обзор…'))
        browse.clicked.connect(self._browse)
        self.prefix = QLineEdit(_safe_name(project.name).replace(' ', '_')[:40] or 'cartalyze')
        self.metadata = QCheckBox(tr('Метаданные воспроизводимости'))
        self.metadata.setChecked(True)
        self.metadata.setToolTip(tr('JSON-файл: параметры, идентификаторы запусков, версии, контрольные суммы '
                                    'источников и записанных файлов'))
        self.planned = QListWidget()
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedWidth(180)
        self.state = _muted(tr('Выполняется как задача в фоне; окно можно не закрывать.'))
        self.report = QListWidget()
        self.report.setVisible(False)

        form = QFormLayout()
        form.addRow(tr('Область экспорта'), self.area)
        form.addRow(tr('CRS результата'), self.crs)
        frow = QHBoxLayout()
        frow.addWidget(self.folder, 1)
        frow.addWidget(browse)
        form.addRow(tr('Папка'), frow)
        form.addRow(tr('Префикс имён'), self.prefix)
        form.addRow('', self.metadata)
        form.addRow('', _muted(tr('manifest: параметры, версии алгоритмов, контрольные суммы источников')))
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(0, 0, 0, 0)
        lv.addWidget(self.items_table, 1)
        lv.addLayout(form)
        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(0, 0, 0, 0)
        h = QLabel(tr('БУДЕТ ЗАПИСАНО'))
        h.setObjectName('panelhead')
        rv.addWidget(h)
        rv.addWidget(self.planned, 1)
        h2 = QLabel(tr('ЗАПИСАНО'))
        h2.setObjectName('panelhead')
        self.report_head = h2
        h2.setVisible(False)
        rv.addWidget(h2)
        rv.addWidget(self.report, 1)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        self.run_btn = QPushButton(tr('Экспортировать'))
        self.run_btn.setProperty('primary', True)
        self.run_btn.clicked.connect(self.start)
        self.cancel_btn = QPushButton(tr('Закрыть'))
        self.cancel_btn.clicked.connect(self._cancel_or_close)
        bottom = QHBoxLayout()
        bottom.addWidget(self.state, 1)
        bottom.addWidget(self.progress)
        bottom.addWidget(self.cancel_btn)
        bottom.addWidget(self.run_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(_head(tr('Экспорт результатов'), tr('Результаты сохраняются вместе с метаданными для повторения '
                                                           'исследования')))
        lay.addWidget(split, 1)
        lay.addLayout(bottom)
        for sig in (self.area.currentIndexChanged, self.crs.currentIndexChanged, self.metadata.toggled):
            sig.connect(self.update_planned)
        self.prefix.textChanged.connect(self.update_planned)
        self.folder.textChanged.connect(self.update_planned)
        self.update_planned()
        enable_header_tips(self)          # полный текст заголовков столбцов — в подсказке

    # ---- элементы -------------------------------------------------------------------------------

    def _primary_source(self):
        if self.current_result is not None:
            return 'current'
        return self.project.runs[-1].id if self.project.runs else None

    def _primary_crs(self) -> str | None:
        if self.current_result is not None:
            g = self.current_result.georef
            return g.crs if g is not None else None
        if self.project.runs:
            rec = self.project.runs[-1]
            if rec.reference_layer:
                try:
                    g = self.project.georef_of(rec.reference_layer)
                    return g.crs if g is not None else None
                except Exception:  # noqa: BLE001
                    return None
        return None

    def _add_item(self, key: str, title: str, formats: list[tuple[str, str]], checked: bool,
                  reason: str = '', note: str = '') -> None:
        r = self.items_table.rowCount()
        self.items_table.insertRow(r)
        self._keys.append(key)
        cb = QTableWidgetItem()
        cb.setFlags(Qt.ItemFlag.ItemIsUserCheckable | (Qt.ItemFlag.ItemIsEnabled if not reason
                                                         else Qt.ItemFlag.NoItemFlags))
        cb.setCheckState(Qt.CheckState.Checked if checked and not reason else Qt.CheckState.Unchecked)
        self.items_table.setItem(r, 0, cb)
        t = _ro(title)
        if reason:
            t.setFlags(Qt.ItemFlag.NoItemFlags)
            t.setToolTip(reason)
        self.items_table.setItem(r, 1, t)
        combo = QComboBox()
        for label, fmt in formats:
            combo.addItem(label, fmt)
        combo.setEnabled(not reason and len(formats) > 0)
        combo.currentIndexChanged.connect(self.update_planned)
        # полное название формата — в подсказке (на 125–200 % длинные названия могут не помещаться в столбец)
        combo.setToolTip(combo.currentText())
        combo.currentTextChanged.connect(combo.setToolTip)
        self.items_table.setCellWidget(r, 2, combo)
        self.items_table.setItem(r, 3, _ro(reason or note))
        if reason:
            self.items_table.item(r, 3).setToolTip(reason)

    def _build_items(self) -> None:
        from .. import export as export_mod
        EXPORT_FORMATS = export_mod.EXPORT_FORMATS
        primary = self._primary_source()
        georef = self._primary_crs() is not None
        no_result = tr('Нет результата анализа: выполните сравнение')
        labels = {**RESULT_FORMAT_LABELS, **getattr(export_mod, 'EXPORT_LABELS', {})}
        res_formats = [(tr(labels.get(f, f.upper())), f) for f in EXPORT_FORMATS
                       if georef or f != 'geojson']
        vec = [(VECTOR_SAVE_FORMATS[f][0], f) for f in VECTOR_SAVE_FORMATS]
        if self.current_result is not None:
            self._add_item('result', tr('Текущий результат сравнения'), res_formats, True)
        for i, rec in enumerate(reversed(self.project.runs)):
            self._add_item(f'run:{rec.id}', tr('Запуск {id} · {created}', id=rec.id, created=rec.created.replace('T', ' ')), res_formats,
                           i == 0 and self.current_result is None)
        if primary is None:
            self._add_item('result', tr('Результат сравнения'), [], False, no_result)
        src_note = (tr('по текущему результату') if primary == 'current'
                    else (tr('по запуску {id}', id=primary) if primary else ''))
        self._add_item('contours', tr('Контуры изменений (вектор)'), vec, False,
                       no_result if primary is None else ('' if georef else
                                                          tr('Нужна геопривязка эталона с CRS')), src_note)
        obj_formats = [(tr('CSV (таблица объектов)'), 'csv')] + ([(VECTOR_SAVE_FORMATS[f][0] + tr(' (рамки)'), f)
                                                             for f in ('geojson', 'shp', 'gpkg', 'kml')]
                                                            if georef else [])
        self._add_item('objects', tr('Объекты (связные области изменений)'), obj_formats, False,
                       no_result if primary is None else '', src_note)
        self._add_item('statistics', tr('Статистика'), [('CSV', 'csv'), ('JSON', 'json')], primary is not None,
                       no_result if primary is None else '', src_note)
        has_roi = any(a.get('kind') == 'roi' for a in self.project.annotations)
        self._add_item('rois', tr('Области интереса'), [('CSV', 'csv')] + ([('GeoJSON', 'geojson')] if georef else []),
                       False, '' if has_roi else tr('В проекте нет областей интереса'))
        try:
            from .. import research
            results = research.list_results(self.project) if hasattr(research, 'list_results') and                 hasattr(research, 'export_report_html') else []
        except Exception:  # noqa: BLE001 — исследования необязательны
            results = []
        for r in results or []:
            if isinstance(r, dict):
                rid = str(r.get('id'))
                self._add_item(f'research:{rid}', tr('Исследование: {title}', title=tr(str(r.get('title') or r.get('experiment') or rid))),
                               [(tr('HTML-отчёт'), 'html')], False)

    def item_keys(self) -> list[str]:
        return list(self._keys)

    def set_checked(self, key: str, on: bool, fmt: str | None = None) -> None:
        r = self._keys.index(key)
        it = self.items_table.item(r, 0)
        if not (it.flags() & Qt.ItemFlag.ItemIsEnabled):
            raise ValueError(tr('Элемент недоступен: {reason}', reason=self.items_table.item(r, 3).text()))
        it.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
        if fmt is not None:
            combo = self.items_table.cellWidget(r, 2)
            i = combo.findData(fmt)
            if i < 0:
                raise ValueError(tr('Формат {format} недоступен для {item}', format=fmt, item=key))
            combo.setCurrentIndex(i)
        self.update_planned()

    def selected_items(self) -> list[tuple[str, str]]:
        out = []
        for r, key in enumerate(self._keys):
            it = self.items_table.item(r, 0)
            combo = self.items_table.cellWidget(r, 2)
            if it.checkState() == Qt.CheckState.Checked and combo.currentData():
                out.append((key, str(combo.currentData())))
        return out

    def plan(self) -> dict:
        area = self.area.currentData()
        return {'folder': self.folder.text().strip(), 'prefix': self.prefix.text().strip() or 'cartalyze',
                'items': self.selected_items(), 'area': area, 'crs': self.crs.currentData() or None,
                'crs_changed': bool(self.crs.currentData()), 'metadata': self.metadata.isChecked(),
                'primary': self._primary_source() or 'current'}

    def planned_files(self) -> list[str]:
        p = self.plan()
        names = [n for key, fmt in p['items'] for n in planned_names(p['prefix'], key, fmt)]
        if p['metadata'] and p['items']:
            names.append(f'{p["prefix"]}_metadata.json')
        return names

    def update_planned(self, *_a) -> None:
        self.planned.clear()
        names = self.planned_files()
        folder = Path(self.folder.text().strip() or '.')
        for n in names:
            item = QListWidgetItem(n + (tr('  (будет перезаписан)') if (folder / n).exists() else ''))
            self.planned.addItem(item)
        if not names:
            self.planned.addItem(tr('Ничего не выбрано'))
        if self.thread is None or not self.thread.isRunning():
            self.run_btn.setEnabled(bool(names))

    # ---- запуск ---------------------------------------------------------------------------------
    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, tr('Папка экспорта'), self.folder.text())
        if d:
            self.folder.setText(d)

    def start(self) -> None:
        from .workers import TaskThread
        plan = self.plan()
        if not plan['items']:
            self.state.setText(tr('Выберите хотя бы один элемент.'))
            return
        if not plan['folder']:
            self.state.setText(tr('Укажите папку экспорта.'))
            return
        project, current = self.project, self.current_result
        self.thread = TaskThread(lambda token, progress: perform_export(project, plan, current, progress, token),
                                 self)
        self.thread.progress.connect(self._progress)
        self.thread.succeeded.connect(self._done)
        self.thread.failed.connect(lambda m: self._ended(tr('Ошибка экспорта: {error}', error=m)))
        self.thread.cancelled.connect(lambda: self._ended(tr('Экспорт отменён')))
        self.run_btn.setEnabled(False)
        self.cancel_btn.setText(tr('Отменить'))
        self.progress.setValue(0)
        self.state.setText(tr('Экспорт выполняется…'))
        self.thread.start()

    def _progress(self, frac: float, msg: str) -> None:
        self.progress.setValue(int(max(0.0, min(1.0, frac)) * 100))
        self.state.setText(msg)

    def _ended(self, text: str) -> None:
        self.state.setText(text)
        self.run_btn.setEnabled(True)
        self.cancel_btn.setText(tr('Закрыть'))

    def _done(self, report: dict) -> None:
        self.last_report = report
        self.report.clear()
        for f in report['files']:
            self.report.addItem('✓ ' + Path(f).name)
        for e in report['errors']:
            item = QListWidgetItem('✗ ' + e)
            item.setToolTip(e)
            self.report.addItem(item)
        for w in report['warnings']:
            self.report.addItem('! ' + w)
        self.report.setVisible(True)
        self.report_head.setVisible(True)
        self.progress.setValue(100)
        n = len(report['files'])
        self._ended(tr('Записано файлов: {n} в {folder}', n=n, folder=Path(self.plan()['folder']))
                    + (tr('; ошибок: {n}', n=len(report['errors'])) if report['errors'] else ''))
        self.update_planned()
        self.exported.emit(list(report['files']))

    def _cancel_or_close(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            self.thread.cancel()
            return
        self.reject()

    def reject(self) -> None:
        if self.thread is not None and self.thread.isRunning():
            self.thread.cancel()
            self.thread.wait(5000)
        super().reject()


def _default_export_root() -> Path:
    from .. import settings as cz
    return cz.projects_dir() / 'export'
