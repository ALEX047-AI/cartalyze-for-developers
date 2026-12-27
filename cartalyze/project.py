"""Проект Cartalyze: слои, регистрация, параметры, история анализов.

Файл проекта — JSON (``*.czproj``). Пути слоёв хранятся относительно файла
проекта, поэтому папку проекта можно переносить целиком. Исходные файлы
карт проект не изменяет; при желании их копии помещаются в ``<имя>_data``.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from . import __version__
from .analysis import AnalysisParams, AnalysisResult
from .geo import GeoRef
from .i18n import tr
from .io_raster import RASTER_EXTENSIONS, RasterData, RasterError, load_raster, raster_info
from .io_vector import FeatureSet, VectorError, load_geojson

PROJECT_FORMAT = 'cartalyze-project'
PROJECT_VERSION = 3          # 2: даты слоёв и эпохи; 3: группы слоёв. Старые версии мигрируют при загрузке
PROJECT_SUFFIX = '.czproj'
MAX_PROJECT_BYTES = 64 * 2**20
VECTOR_EXTENSIONS = {'.geojson', '.json'}
ROLES = ("reference", "moving", "truth", "dem", "other")


def parse_date(text: str):
    """ГГГГ[-ММ[-ДД]] -> datetime.date (неполные даты — начало периода); иначе None."""
    import datetime
    import re
    m = re.fullmatch(r'(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?', str(text).strip())
    if not m:
        return None
    try:
        return datetime.date(int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1))
    except ValueError:
        return None


class ProjectError(ValueError):
    """Ошибка файла или операции проекта."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _publish(topic: str, **payload) -> None:
    """Событие в общую шину (cartalyze.events); сбой шины не влияет на операции проекта."""
    try:
        from .events import publish
        publish(topic, **payload)
    except Exception:  # noqa: BLE001
        pass


def _migrate_1_to_2(data: dict) -> str:
    data.setdefault('epochs', {'a': None, 'b': None})
    data.setdefault('extra', {})
    for raw in data.get('layers', []):
        if isinstance(raw, dict):
            raw.setdefault('date', '')
    return tr('добавлены даты слоёв (пусто), эпохи A/B (не выбраны) и раздел extra')


def _migrate_2_to_3(data: dict) -> str:
    for raw in data.get('layers', []):
        if isinstance(raw, dict):
            raw.setdefault('group', '')
    return tr('добавлено поле group слоёв (пусто — без группы)')


# Явные шаги миграции формата: (из версии, в версию, функция). Шаги аддитивны и не теряют данных.
MIGRATIONS = ((1, 2, _migrate_1_to_2), (2, 3, _migrate_2_to_3))


def migrate_data(data: dict) -> tuple[dict, list[dict]]:
    """Привести словарь проекта к PROJECT_VERSION. Возвращает (данные, список применённых шагов).

    Шаг: {'from': int, 'to': int, 'changes': str, 'time': ISO}. Исходный словарь не изменяется.
    """
    import copy
    out = copy.deepcopy(data)
    version = int(out.get('version', 1) or 1)
    applied = []
    for src, dst, fn in MIGRATIONS:
        if version == src:
            applied.append({'from': src, 'to': dst, 'changes': fn(out),
                            'time': time.strftime('%Y-%m-%dT%H:%M:%S'), 'app_version': __version__})
            version = dst
    out['version'] = version
    return out, applied


def layer_kind_for(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in RASTER_EXTENSIONS:
        return 'raster'
    if ext in VECTOR_EXTENSIONS:
        return 'vector'
    raise ProjectError(tr('Неподдерживаемый формат файла: {ext}', ext=ext or tr('(без расширения)')))


@dataclass
class Layer:
    id: str
    name: str
    kind: str                      # raster | vector
    path: str                      # абсолютный путь; в файле хранится относительный
    role: str = 'other'
    visible: bool = True
    opacity: float = 1.0
    sha256: str = ''
    size: int = 0
    info: dict = field(default_factory=dict)
    date: str = ''                 # дата источника: ГГГГ, ГГГГ-ММ или ГГГГ-ММ-ДД; пусто — не указана
    group: str = ''                # группа слоя в панели слоёв (формат 3); пусто — без группы

    def exists(self) -> bool:
        return Path(self.path).is_file()


@dataclass
class RunRecord:
    id: str
    created: str
    params: dict
    statistics: dict
    reference_layer: str | None
    moving_layer: str | None
    directory: str


class Project:
    def __init__(self, name: str | None = None) -> None:
        self.name = tr('Новый проект') if name is None else name
        self.path: Path | None = None
        self.layers: list[Layer] = []
        self.registration: dict = {'source': [], 'target': [], 'validation_source': [],
                                   'validation_target': []}
        self.params = AnalysisParams()
        self.runs: list[RunRecord] = []
        self.annotations: list[dict] = []
        self.rois: list[dict] = []
        self.epochs: dict = {'a': None, 'b': None}   # идентификаторы слоёв эпох A и B
        # 2.0: расширения формата 2 (аддитивно, старые версии их игнорируют): эпохи с метаданными,
        # слои предсказаний и правок, эксперименты, профили отображения.
        self.extra: dict = {}
        self.created = time.strftime('%Y-%m-%dT%H:%M:%S')
        self.dirty = False
        self.last_result: AnalysisResult | None = None
        self._cache: dict[str, RasterData | FeatureSet] = {}
        self._pending: dict[str, AnalysisResult] = {}   # результаты ещё не сохранённого проекта
        self._io_lock = threading.RLock()                # запись результатов (в т.ч. фоновая) и сохранение
        self._writers: list[threading.Thread] = []
        # миграции формата, применённые при загрузке; записываются в extra['migrations'] при сохранении
        self.applied_migrations: list[dict] = []
        self.loaded_version: int = PROJECT_VERSION

    # ---- слои -------------------------------------------------------
    def layer(self, layer_id: str) -> Layer:
        for item in self.layers:
            if item.id == layer_id:
                return item
        raise ProjectError(tr('Слой не найден: {layer_id}', layer_id=layer_id))

    def layer_by_role(self, role: str) -> Layer | None:
        return next((layer for layer in self.layers if layer.role == role), None)

    def add_layer(self, path: str | Path, name: str | None = None, role: str = 'other') -> Layer:
        p = Path(path).expanduser().resolve()
        if not p.is_file():
            raise ProjectError(tr('Файл не найден: {name}', name=p.name))
        if role not in ROLES:
            raise ProjectError(tr('Роль слоя: {roles}', roles=ROLES))
        kind = layer_kind_for(p)
        if kind == 'raster':
            try:
                info = raster_info(p)
            except Exception as exc:
                raise ProjectError(tr('Файл повреждён или не является растром: {name}', name=p.name)) from exc
            data_info = {'width': info['width'], 'height': info['height'], 'bands': info['bands']}
        else:
            try:
                fs = load_geojson(p)
            except VectorError as exc:
                raise ProjectError(str(exc)) from exc
            data_info = {'features': len(fs.features), 'crs': fs.crs,
                         'attributes': fs.attribute_names()}
        if role in ('reference', 'moving', 'truth', 'dem') and kind == 'raster':
            for other in self.layers:
                if other.role == role:
                    other.role = 'other'
        layer = Layer(uuid.uuid4().hex[:8], name or p.stem, kind, str(p), role,
                      sha256=_sha256(p), size=p.stat().st_size, info=data_info)
        self.layers.append(layer)
        self.dirty = True
        _publish('layer.added', project=self, layer_id=layer.id)
        _publish('project.changed', project=self, reason='layer.added')
        return layer

    def remove_layer(self, layer_id: str) -> None:
        layer = self.layer(layer_id)  # проверка существования
        self.layers.remove(layer)
        self._cache.pop(layer_id, None)
        self.dirty = True
        _publish('layer.removed', project=self, layer_id=layer_id)
        _publish('project.changed', project=self, reason='layer.removed')

    def move_layer(self, layer_id: str, new_index: int) -> None:
        layer = self.layer(layer_id)
        self.layers.remove(layer)
        self.layers.insert(max(0, min(new_index, len(self.layers))), layer)
        self.dirty = True

    def set_visible(self, layer_id: str, visible: bool) -> None:
        self.layer(layer_id).visible = bool(visible)
        self.dirty = True

    def set_opacity(self, layer_id: str, opacity: float) -> None:
        if not 0.0 <= opacity <= 1.0:
            raise ProjectError(tr('Прозрачность должна быть в диапазоне 0..1'))
        self.layer(layer_id).opacity = float(opacity)
        self.dirty = True

    def rename_layer(self, layer_id: str, name: str) -> None:
        name = str(name).strip()
        if not name or len(name) > 120:
            raise ProjectError(tr('Имя слоя: от 1 до 120 символов'))
        self.layer(layer_id).name = name
        self.dirty = True

    def set_group(self, layer_id: str, group: str) -> None:
        """Группа слоя (до 80 символов); пустая строка — без группы."""
        group = str(group).strip()
        if len(group) > 80:
            raise ProjectError(tr('Имя группы: не более 80 символов'))
        self.layer(layer_id).group = group
        self.dirty = True

    def set_date(self, layer_id: str, date: str) -> None:
        """Дата источника (ГГГГ[-ММ[-ДД]]); пустая строка снимает дату."""
        date = str(date).strip()
        if date and parse_date(date) is None:
            raise ProjectError(tr('Дата: ГГГГ, ГГГГ-ММ или ГГГГ-ММ-ДД'))
        self.layer(layer_id).date = date
        self.dirty = True

    def set_epochs(self, a: str | None, b: str | None) -> None:
        for lid in (a, b):
            if lid is not None:
                self.layer(lid)
        self.epochs = {'a': a, 'b': b}
        self.dirty = True

    def epoch_interval_years(self) -> float | None:
        """Интервал между эпохами B и A в годах; None, если у одной из дат нет значения."""
        a, b = self.epochs.get('a'), self.epochs.get('b')
        if not a or not b:
            return None
        da, db = parse_date(self.layer(a).date), parse_date(self.layer(b).date)
        if da is None or db is None:
            return None
        return (db - da).days / 365.2425

    def set_role(self, layer_id: str, role: str) -> None:
        if role not in ROLES:
            raise ProjectError(tr('Роль слоя: {roles}', roles=ROLES))
        layer = self.layer(layer_id)
        if role != 'other':
            for other in self.layers:
                if other.role == role:
                    other.role = 'other'
        layer.role = role
        self.invalidate_result()
        self.dirty = True

    def relink(self, layer_id: str, new_path: str | Path) -> None:
        """Указать новое расположение отсутствующего файла (контрольная сумма сверяется)."""
        layer = self.layer(layer_id)
        p = Path(new_path).expanduser().resolve()
        if not p.is_file():
            raise ProjectError(tr('Файл не найден: {name}', name=p.name))
        if layer_kind_for(p) != layer.kind:
            raise ProjectError(tr('Тип файла не совпадает с типом слоя'))
        layer.path = str(p)
        layer.sha256 = _sha256(p)
        layer.size = p.stat().st_size
        self._cache.pop(layer_id, None)
        self.invalidate_result()
        self.dirty = True

    def missing_files(self) -> list[Layer]:
        return [layer for layer in self.layers if not layer.exists()]

    def modified_files(self) -> list[Layer]:
        """Слои, у которых файл существует, но изменился после импорта."""
        return [layer for layer in self.layers
                if layer.exists() and layer.sha256 and _sha256(Path(layer.path)) != layer.sha256]

    def get_data(self, layer_id: str):
        layer = self.layer(layer_id)
        if not layer.exists():
            raise ProjectError(tr('Файл слоя «{name}» отсутствует: {file}',
                                  name=layer.name, file=Path(layer.path).name))
        if layer_id not in self._cache:
            try:
                self._cache[layer_id] = (load_raster(layer.path) if layer.kind == 'raster'
                                         else load_geojson(layer.path))
            except (RasterError, VectorError) as exc:
                raise ProjectError(str(exc)) from exc
        return self._cache[layer_id]

    def georef_of(self, layer_id: str) -> GeoRef | None:
        data = self.get_data(layer_id)
        return data.geo if isinstance(data, RasterData) else None

    # ---- регистрация и параметры -----------------------------------
    def invalidate_result(self) -> None:
        self.last_result = None

    def set_params(self, params: AnalysisParams) -> None:
        params.validate()
        self.params = params
        self.invalidate_result()
        self.dirty = True

    def set_points(self, source, target, validation_source=(), validation_target=()) -> None:
        for name, a, b in ((tr('основные'), source, target),
                           (tr('контрольные'), validation_source, validation_target)):
            if len(a) != len(b):
                raise ProjectError(tr('Число {name} точек на картах не совпадает', name=name))
        self.registration = {'source': [list(map(float, p)) for p in source],
                             'target': [list(map(float, p)) for p in target],
                             'validation_source': [list(map(float, p)) for p in validation_source],
                             'validation_target': [list(map(float, p)) for p in validation_target]}
        self.invalidate_result()
        self.dirty = True

    # ---- сохранение -------------------------------------------------
    def _rel(self, layer_path: str, base: Path) -> str:
        try:
            return Path(os.path.relpath(layer_path, base)).as_posix()
        except ValueError:      # другой диск в Windows
            return Path(layer_path).as_posix()

    def to_dict(self, base: Path) -> dict:
        return {'format': PROJECT_FORMAT, 'version': PROJECT_VERSION, 'app_version': __version__,
                'name': self.name, 'created': self.created,
                'modified': time.strftime('%Y-%m-%dT%H:%M:%S'),
                'layers': [{'id': x.id, 'name': x.name, 'kind': x.kind, 'role': x.role,
                            'path': self._rel(x.path, base), 'visible': x.visible,
                            'opacity': x.opacity, 'sha256': x.sha256, 'size': x.size,
                            'info': x.info, 'date': x.date, 'group': x.group} for x in self.layers],
                'registration': self.registration, 'params': self.params.to_dict(),
                'runs': [r.__dict__ for r in self.runs], 'annotations': self.annotations,
                'rois': self.rois, 'epochs': self.epochs, 'extra': self._extra_for_save()}

    def _extra_for_save(self) -> dict:
        if not self.applied_migrations:
            return self.extra
        out = dict(self.extra)
        history = out.get('migrations')
        out['migrations'] = (list(history) if isinstance(history, list) else []) + list(self.applied_migrations)
        return out

    def save(self, path: str | Path | None = None, consolidate: bool = False) -> Path:
        target = Path(path) if path else self.path
        if target is None:
            raise ProjectError(tr('Не указан файл проекта'))
        target = target.expanduser().resolve()
        if target.suffix.lower() != PROJECT_SUFFIX:
            target = target.with_suffix(PROJECT_SUFFIX)
        target.parent.mkdir(parents=True, exist_ok=True)
        if consolidate:
            data_dir = target.with_name(target.stem + '_data')
            data_dir.mkdir(exist_ok=True)
            for layer in self.layers:
                src = Path(layer.path)
                if not src.is_file():
                    raise ProjectError(tr('Нельзя собрать проект: файл «{name}» отсутствует', name=layer.name))
                dst = data_dir / src.name
                if dst.resolve() != src.resolve():
                    shutil.copy2(src, dst)
                layer.path = str(dst.resolve())
        text = json.dumps(self.to_dict(target.parent), ensure_ascii=False, indent=2, allow_nan=False)
        tmp = target.with_name(target.name + '.tmp')
        tmp.write_text(text, encoding='utf-8')
        os.replace(tmp, target)          # атомарная замена: сбой не портит прежний файл
        self.path = target
        if self.applied_migrations:      # миграция зафиксирована в файле (формат поднят до текущего)
            self.extra = self._extra_for_save()
            self.applied_migrations = []
            self.loaded_version = PROJECT_VERSION
        self._flush_pending()
        self.dirty = False
        _publish('project.changed', project=self, reason='saved')
        return target

    @classmethod
    def load(cls, path: str | Path) -> Project:
        p = Path(path).expanduser().resolve()
        if not p.is_file():
            raise ProjectError(tr('Файл проекта не найден: {name}', name=p.name))
        if p.stat().st_size > MAX_PROJECT_BYTES:
            raise ProjectError(tr('Файл проекта слишком велик для проекта Cartalyze'))
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            raise ProjectError(tr('Файл проекта повреждён: {exc}', exc=exc)) from exc
        if not isinstance(data, dict) or data.get('format') != PROJECT_FORMAT:
            raise ProjectError(tr('Файл не является проектом Cartalyze'))
        try:
            version = int(data.get('version', 1))
        except (TypeError, ValueError) as exc:
            raise ProjectError(tr('Структура проекта некорректна: версия формата')) from exc
        if version > PROJECT_VERSION:
            raise ProjectError(tr('Проект создан более новой версией Cartalyze'))
        data, migrations = migrate_data(data)
        try:
            proj = cls(str(data['name']))
            proj.path = p
            proj.created = data.get('created', proj.created)
            for raw in data['layers']:
                rel = Path(raw['path'])
                abs_path = rel if rel.is_absolute() else (p.parent / rel).resolve()
                proj.layers.append(Layer(raw['id'], raw['name'], raw['kind'], str(abs_path),
                                         raw.get('role', 'other'), raw.get('visible', True),
                                         float(raw.get('opacity', 1.0)), raw.get('sha256', ''),
                                         int(raw.get('size', 0)), raw.get('info', {}), str(raw.get('date', '')),
                                         str(raw.get('group', '') or '')))
            proj.registration = data.get('registration', proj.registration)
            proj.params = AnalysisParams.from_dict(data.get('params', {}))
            proj.runs = [RunRecord(**r) for r in data.get('runs', [])]
            proj.annotations = data.get('annotations', [])
            proj.rois = data.get('rois', [])
            ep = data.get('epochs') or {}
            ids = {x.id for x in proj.layers}
            proj.epochs = {k: (ep.get(k) if ep.get(k) in ids else None) for k in ('a', 'b')}
            extra = data.get('extra', {})
            proj.extra = extra if isinstance(extra, dict) else {}
        except (KeyError, TypeError, ValueError) as exc:
            raise ProjectError(tr('Структура проекта некорректна: {exc}', exc=exc)) from exc
        proj.loaded_version = version
        proj.applied_migrations = migrations
        proj.dirty = False
        return proj

    # ---- области интереса и заметки ---------------------------------
    def add_annotation(self, kind: str, rect, text: str = '') -> dict:
        """kind: 'roi' (x, y, w, h) или 'note' (x, y, 0, 0); координаты — пиксели эталона."""
        if kind not in ('roi', 'note'):
            raise ProjectError(tr("Тип аннотации: 'roi' или 'note'"))
        r = [float(v) for v in rect]
        if len(r) != 4 or not all(np.isfinite(r)):
            raise ProjectError(tr('Некорректные координаты области'))
        if kind == 'roi' and (r[2] <= 0 or r[3] <= 0):
            raise ProjectError(tr('Область интереса должна иметь ненулевой размер'))
        ann = {'id': max((a['id'] for a in self.annotations), default=0) + 1, 'kind': kind,
               'rect': r, 'text': str(text)[:200]}
        self.annotations.append(ann)
        self.dirty = True
        return ann

    def remove_annotation(self, ann_id: int) -> None:
        before = len(self.annotations)
        self.annotations = [a for a in self.annotations if a['id'] != ann_id]
        if len(self.annotations) == before:
            raise ProjectError(tr('Аннотация не найдена: {ann_id}', ann_id=ann_id))
        self.dirty = True

    def roi_statistics(self, result: AnalysisResult | None = None) -> list[dict]:
        """По каждой области интереса: размер и число пикселей различий (если есть результат)."""
        out = []
        for a in self.annotations:
            if a['kind'] != 'roi':
                continue
            x, y, w, h = a['rect']
            row = {'id': a['id'], 'text': a['text'], 'x': x, 'y': y, 'w': w, 'h': h, 'pixels': None,
                   'changed_pixels': None, 'changed_fraction': None}
            if result is not None:
                H, W = result.changes.shape
                x0, y0 = max(0, int(round(x))), max(0, int(round(y)))
                x1, y1 = min(W, int(round(x + w))), min(H, int(round(y + h)))
                if x1 > x0 and y1 > y0:
                    ov = result.overlap[y0:y1, x0:x1]
                    ch = result.changes[y0:y1, x0:x1]
                    row.update(pixels=int(ov.sum()), changed_pixels=int(ch.sum()),
                               changed_fraction=float(ch.sum() / ov.sum()) if ov.sum() else None)
            out.append(row)
        return out

    # ---- результаты -------------------------------------------------
    def results_dir(self) -> Path:
        if self.path is None:
            raise ProjectError(tr('Сначала сохраните проект'))
        return self.path.with_name(self.path.stem + '_results')

    def _write_result(self, rec: RunRecord, result: AnalysisResult) -> None:
        folder = self.results_dir() / rec.directory
        folder.mkdir(parents=True, exist_ok=True)
        arrays = {'registered': result.registered, 'overlap': result.overlap, 'changes': result.changes,
                  'matrix': result.matrix}
        difference = getattr(result, 'difference', None)
        if difference is not None:
            arrays['difference'] = np.asarray(difference)
        np.savez_compressed(folder / 'result.npz', **arrays)
        inliers = getattr(result, 'gcp_inliers', None)
        roi = getattr(result, 'roi', None)
        (folder / 'meta.json').write_text(json.dumps(
            {'metadata': result.metadata, 'statistics': result.statistics,
             'warnings': result.warnings, 'fit_rmse_px': result.fit_rmse_px,
             'validation_rmse_px': result.validation_rmse_px, 'regions': result.regions,
             'gcp_inliers': None if inliers is None else [bool(x) for x in inliers],
             'used_tiled': bool(getattr(result, 'used_tiled', False)),
             'transform_model': str(getattr(result, 'transform_model', 'affine')),
             'roi': None if roi is None else [float(v) for v in roi]},
            ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')

    def store_result(self, result: AnalysisResult, background: bool = False) -> RunRecord:
        """Добавить запуск в историю; файлы пишутся сразу, если проект сохранён, иначе при сохранении.

        ``background=True`` — файлы сохранённого проекта пишутся в отдельном потоке (сжатие массивов листа 26 Мпикс
        занимало ~6 с и останавливало интерфейс); до окончания записи результат доступен из памяти."""
        run_id = time.strftime('%Y%m%d-%H%M%S-') + uuid.uuid4().hex[:4]
        ref, mov = self.layer_by_role('reference'), self.layer_by_role('moving')
        rec = RunRecord(run_id, time.strftime('%Y-%m-%dT%H:%M:%S'), result.params.to_dict(),
                        {k: v for k, v in result.statistics.items() if k != 'diagnostics'},
                        ref.id if ref else None, mov.id if mov else None, run_id)
        result.metadata['project_context'] = {          # воспроизводимость: что именно сравнивалось
            'reference': None if ref is None else {'name': ref.name, 'sha256': ref.sha256, 'date': ref.date},
            'moving': None if mov is None else {'name': mov.name, 'sha256': mov.sha256, 'date': mov.date},
            'epoch_interval_years': self.epoch_interval_years(),
            'rois': [dict(a) for a in self.annotations if a.get('kind') == 'roi'],
            'validation_points': len(self.registration.get('validation_source', []))}
        if self.path is not None and background:
            with self._io_lock:
                self._pending[run_id] = result
            t = threading.Thread(target=self._write_pending_one, args=(rec,), name=f'result-{run_id}')
            self._writers.append(t)
            t.start()                                    # не daemon: запись завершается и при выходе
        elif self.path is not None:
            self._write_result(rec, result)
        else:
            self._pending[run_id] = result
        self.runs.append(rec)
        self.dirty = True
        _publish('run.finished', project=self, run_id=run_id)
        _publish('project.changed', project=self, reason='run.finished')
        return rec

    def _write_pending_one(self, rec: RunRecord) -> None:
        with self._io_lock:
            res = self._pending.get(rec.id)
            if res is None or self.path is None:
                return
            try:
                self._write_result(rec, res)
            except OSError:
                return                                   # останется в памяти и будет записан при сохранении
            self._pending.pop(rec.id, None)

    def wait_background_writes(self, timeout: float | None = None) -> bool:
        """Дождаться фоновой записи результатов; True — всё записано."""
        for t in list(self._writers):
            t.join(timeout)
        self._writers = [t for t in self._writers if t.is_alive()]
        return not self._writers

    def _flush_pending(self) -> None:
        with self._io_lock:
            for rec in self.runs:
                if rec.id in self._pending:
                    self._write_result(rec, self._pending.pop(rec.id))

    def load_result(self, run_id: str) -> AnalysisResult:
        """Восстановить сохранённый результат вместе с параметрами запуска."""
        rec = next((r for r in self.runs if r.id == run_id), None)
        if rec is None:
            raise ProjectError(tr('Запуск не найден: {run_id}', run_id=run_id))
        if run_id in self._pending:
            return self._pending[run_id]
        folder = self.results_dir() / rec.directory
        try:
            arrays = np.load(folder / 'result.npz')
            meta = json.loads((folder / 'meta.json').read_text(encoding='utf-8'))
        except (OSError, ValueError, KeyError) as exc:
            raise ProjectError(tr('Результат запуска повреждён или отсутствует: {exc}', exc=exc)) from exc
        geo = self.georef_of(rec.reference_layer) if rec.reference_layer and \
            self.layer(rec.reference_layer).exists() else None
        res = AnalysisResult(AnalysisParams.from_dict(rec.params), arrays['matrix'],
                             arrays['registered'], arrays['overlap'], arrays['changes'],
                             meta['fit_rmse_px'], meta['validation_rmse_px'], meta['statistics'],
                             meta['metadata'], geo, meta['warnings'], meta.get('regions', []))
        # поля A1 (2.0): в старых результатах отсутствуют — остаются значения по умолчанию
        extra = {'difference': arrays['difference'] if 'difference' in arrays.files else None,
                 'gcp_inliers': meta.get('gcp_inliers'), 'used_tiled': bool(meta.get('used_tiled', False)),
                 'transform_model': meta.get('transform_model') or 'affine', 'roi': meta.get('roi')}
        for k, v in extra.items():
            if hasattr(res, k):
                setattr(res, k, v)
        return res

    def summary(self) -> dict:
        return {'name': self.name, 'file': str(self.path) if self.path else None,
                'layers': len(self.layers), 'runs': len(self.runs), 'dirty': self.dirty,
                'has_result': self.last_result is not None,
                'missing_files': [x.name for x in self.missing_files()]}
