"""Операции над проектом Cartalyze 2.0: Undo/Redo, автосохранение, восстановление, переносимый архив, relink.

Все функции работают поверх ``Project.to_dict``/``Project.load`` (миграции формата — в ``project.migrate_data``).

Undo/Redo — снимковые: снимок хранит редактируемые сущности, параметры анализа, эпохи, extra и ПОЛНЫЕ записи
слоёв, поэтому отмена добавления слоя удаляет его, а отмена удаления — возвращает слой с прежними свойствами.
Исходные файлы и сохранённые результаты анализа Undo не затрагивает.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import stat
import tempfile
import time
import zipfile
from dataclasses import fields
from pathlib import Path

from .analysis import AnalysisParams
from .i18n import N_, tr
from .project import PROJECT_SUFFIX, Layer, Project, ProjectError, _publish, _sha256

AUTOSAVE_SUFFIX = '.autosave'
BACKUP_SUFFIX = '.bak'
ARCHIVE_SUFFIX = '.czpkg'
MAX_ARCHIVE_BYTES = 4 * 2**30
MAX_ARCHIVE_MEMBERS = 20000

# Редактируемые сущности, охватываемые Undo/Redo (исходные файлы и результаты анализа не входят).
_EDITABLE = ('name', 'registration', 'annotations', 'rois', 'epochs')
_LAYER_FIELDS = tuple(f.name for f in fields(Layer) if f.name != 'id')


def snapshot(project: Project) -> dict:
    return _snapshot(project)


def _snapshot(project: Project) -> dict:
    state = {k: copy.deepcopy(getattr(project, k)) for k in _EDITABLE}
    state['params'] = project.params.to_dict()
    state['layers'] = [(x.id, copy.deepcopy({f: getattr(x, f) for f in _LAYER_FIELDS})) for x in project.layers]
    state['extra'] = copy.deepcopy(getattr(project, 'extra', {}))
    return state


def _restore(project: Project, state: dict) -> None:
    """Вернуть проект к снимку: свойства слоёв, их состав и порядок, параметры, эпохи, extra."""
    for k in _EDITABLE:
        setattr(project, k, copy.deepcopy(state[k]))
    project.params = AnalysisParams.from_dict(state['params'])
    by_id = {x.id: x for x in project.layers}
    order, added = [], []
    for lid, props in state['layers']:
        layer = by_id.pop(lid, None)
        if layer is None:
            if not {'name', 'kind', 'path'} <= set(props):
                continue                        # неполный снимок старого формата: слой не воссоздать
            layer = Layer(lid, **{k: copy.deepcopy(v) for k, v in props.items() if k in _LAYER_FIELDS})
            added.append(lid)
        else:
            if props.get('path', layer.path) != layer.path:
                project._cache.pop(lid, None)
            for f, v in props.items():
                if f in _LAYER_FIELDS:
                    setattr(layer, f, copy.deepcopy(v))
        order.append(layer)
    removed = list(by_id)                       # слои, добавленные после снимка, отменяются
    for lid in removed:
        project._cache.pop(lid, None)
    project.layers = order
    ids = {x.id for x in order}
    project.epochs = {k: (v if v in ids else None) for k, v in dict(project.epochs).items()}
    project.extra = copy.deepcopy(state.get('extra', {}))
    project.invalidate_result()
    project.dirty = True
    for lid in removed:
        _publish('layer.removed', project=project, layer_id=lid)
    for lid in added:
        _publish('layer.added', project=project, layer_id=lid)
    _publish('project.changed', project=project, reason='undo')


class UndoStack:
    """Снимковый Undo/Redo для редактируемых сущностей проекта.

    Использование: ``stack.record(project, 'Переименование')`` ПЕРЕД изменением, затем изменить проект.
    """

    def __init__(self, limit: int = 100) -> None:
        self.limit = max(1, int(limit))
        self._undo: list[tuple[str, dict]] = []
        self._redo: list[tuple[str, dict]] = []

    def record(self, project: Project, label: str) -> None:
        self.push(label, _snapshot(project))

    def apply(self, project: Project, label: str, fn, *args, **kwargs):
        """Выполнить ``fn(*args, **kwargs)`` как одну отменяемую операцию; при ошибке проект возвращается
        к состоянию до вызова, а запись Undo не создаётся. Возвращает результат ``fn``."""
        state = _snapshot(project)
        try:
            value = fn(*args, **kwargs)
        except BaseException:
            if _snapshot(project) != state:     # частично выполненная операция откатывается
                _restore(project, state)
            raise
        self.push(label, state)
        return value

    def add_layer(self, project: Project, path, name: str | None = None, role: str = 'other') -> Layer:
        return self.apply(project, N_('Добавление слоя'), project.add_layer, path, name, role)

    def remove_layer(self, project: Project, layer_id: str) -> None:
        return self.apply(project, N_('Удаление слоя'), project.remove_layer, layer_id)

    def set_params(self, project: Project, params: AnalysisParams) -> None:
        return self.apply(project, N_('Параметры анализа'), project.set_params, params)

    def set_epochs(self, project: Project, a: str | None, b: str | None) -> None:
        return self.apply(project, N_('Эпохи'), project.set_epochs, a, b)

    def push(self, label: str, state: dict) -> None:
        """Положить готовый снимок состояния ДО изменения (для GUI, где сигнал приходит после правки)."""
        self._undo.append((label, state))
        del self._undo[:-self.limit]
        self._redo.clear()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo_label(self) -> str:
        return tr(self._undo[-1][0]) if self._undo else ''

    def redo_label(self) -> str:
        return tr(self._redo[-1][0]) if self._redo else ''

    def undo(self, project: Project) -> str:
        if not self._undo:
            raise ProjectError(tr('Нечего отменять'))
        label, state = self._undo.pop()
        self._redo.append((label, _snapshot(project)))
        _restore(project, state)
        return tr(label)

    def redo(self, project: Project) -> str:
        if not self._redo:
            raise ProjectError(tr('Нечего повторять'))
        label, state = self._redo.pop()
        self._undo.append((label, _snapshot(project)))
        _restore(project, state)
        return tr(label)

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()


# ---- сохранение с резервной копией и восстановление ------------------------------------------

def save_with_backup(project: Project, path: str | Path | None = None, consolidate: bool = False) -> Path:
    """Сохранить проект, сохранив предыдущую версию файла как ``*.czproj.bak``."""
    target = Path(path) if path else project.path
    if target is not None:
        target = Path(target).expanduser().resolve()
        if target.suffix.lower() != PROJECT_SUFFIX:
            target = target.with_suffix(PROJECT_SUFFIX)
        if target.is_file():
            shutil.copy2(target, target.with_name(target.name + BACKUP_SUFFIX))
    saved = project.save(target, consolidate=consolidate)
    autosave_path(saved).unlink(missing_ok=True)
    return saved


def autosave_path(project_path: str | Path) -> Path:
    p = Path(project_path)
    return p.with_name(p.name + AUTOSAVE_SUFFIX)


def autosave(project: Project, fallback_dir: str | Path | None = None) -> Path | None:
    """Записать снимок проекта рядом с файлом (или в fallback_dir для несохранённого). Атомарно."""
    if project.path is not None:
        target = autosave_path(project.path)
        base = project.path.parent
    elif fallback_dir is not None:
        d = Path(fallback_dir)
        d.mkdir(parents=True, exist_ok=True)
        target = d / ('untitled' + PROJECT_SUFFIX + AUTOSAVE_SUFFIX)
        base = d
    else:
        return None
    data = project.to_dict(base)
    data['autosave'] = {'time': time.strftime('%Y-%m-%dT%H:%M:%S'), 'original': str(project.path or '')}
    text = json.dumps(data, ensure_ascii=False, indent=1, allow_nan=False)
    fd, tmp = tempfile.mkstemp(prefix='.autosave-', dir=target.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(text)
        os.replace(tmp, target)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return target


def recovery_candidates(project_path: str | Path) -> dict:
    """Что можно восстановить после сбоя: автосохранение новее файла, резервная копия, обрывок .tmp."""
    p = Path(project_path)
    out: dict = {'project_ok': False, 'autosave': None, 'backup': None, 'interrupted_tmp': None}
    try:
        Project.load(p)
        out['project_ok'] = True
    except ProjectError as exc:
        out['project_error'] = str(exc)
    a = autosave_path(p)
    if a.is_file() and (not out['project_ok'] or a.stat().st_mtime >= p.stat().st_mtime):
        out['autosave'] = str(a)
    b = p.with_name(p.name + BACKUP_SUFFIX)
    if b.is_file():
        out['backup'] = str(b)
    t = p.with_name(p.name + '.tmp')
    if t.is_file():
        out['interrupted_tmp'] = str(t)
    return out


def load_recovered(project_path: str | Path, source: str = 'auto') -> Project:
    """Открыть проект с восстановлением: source = auto | autosave | backup.

    auto: автосохранение, если оно НОВЕЕ исправного файла проекта (несохранённые правки после сбоя);
    иначе исправный проект; если он повреждён — автосохранение, затем резервная копия.
    Восстановленный проект помечается dirty и сохраняется пользователем явно; источник — в ``recovered_from``.
    """
    p = Path(project_path).expanduser().resolve()
    if source not in ('auto', 'autosave', 'backup'):
        raise ProjectError(tr("Источник восстановления: 'auto', 'autosave' или 'backup'"))
    cand = recovery_candidates(p)
    order = {'auto': ['project', 'autosave', 'backup'], 'autosave': ['autosave'], 'backup': ['backup']}[source]
    if source == 'auto' and cand['project_ok'] and cand['autosave'] and _newer(Path(cand['autosave']), p):
        order = ['autosave', 'project', 'backup']
    errors = []
    for kind in order:
        try:
            if kind == 'project':
                if cand['project_ok']:
                    proj = Project.load(p)
                    proj.recovered_from = 'project'
                    return proj
                continue
            src = cand.get(kind)
            if not src:
                continue
            # копия во временный файл рядом с проектом: относительные пути слоёв остаются верными
            tmp = p.with_name(f'.recover-{os.getpid()}{PROJECT_SUFFIX}')
            shutil.copyfile(src, tmp)
            try:
                proj = Project.load(tmp)
            finally:
                tmp.unlink(missing_ok=True)
            proj.path = p
            proj.dirty = True
            proj.recovered_from = kind
            return proj
        except ProjectError as exc:
            errors.append(f'{kind}: {exc}')
    raise ProjectError(tr('Восстановить проект не удалось: ') + ('; '.join(errors) or tr('нет копий')))


def _newer(a: Path, b: Path) -> bool:
    try:
        return a.stat().st_mtime > b.stat().st_mtime
    except OSError:
        return False


def default_autosave_dirs() -> list[Path]:
    """Каталоги автосохранений несохранённых проектов: данные приложения (как в GUI) и QStandardPaths."""
    dirs: list[Path] = []
    try:
        from .appcore import user_data_dir
        dirs.append(user_data_dir() / 'autosave')
    except Exception:  # noqa: BLE001
        pass
    try:
        from PySide6.QtCore import QCoreApplication, QStandardPaths
        if QCoreApplication.instance() is not None:
            base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
            if base:
                dirs.append(Path(base) / 'autosave')
    except Exception:  # noqa: BLE001
        pass
    out: list[Path] = []
    for d in dirs:
        if d not in out:
            out.append(d)
    return out


def _entry(project_path: Path | None, autosave_file: Path) -> dict:
    return {'project_path': str(project_path) if project_path else None, 'autosave_path': str(autosave_file),
            'autosave_mtime': autosave_file.stat().st_mtime,
            'project_mtime': project_path.stat().st_mtime if project_path and project_path.is_file() else None,
            'untitled': project_path is None}


def find_recoverable(paths: list[Path] | None = None, autosave_dirs: list[Path] | None = None) -> list[dict]:
    """Найти несохранённую работу после сбоя.

    ``paths`` — файлы проектов (например, недавние) или каталоги с ними: для каждого проекта, у которого
    автосохранение новее файла (или файл отсутствует/повреждён), возвращается запись. Дополнительно
    просматриваются каталоги автосохранений несохранённых проектов (``autosave_dirs``; по умолчанию —
    :func:`default_autosave_dirs`). Запись: {project_path, autosave_path, autosave_mtime, project_mtime,
    untitled}; список отсортирован от новых к старым.
    """
    out: list[dict] = []
    seen: set[str] = set()
    projects: list[Path] = []
    for raw in paths or []:
        p = Path(raw).expanduser()
        if p.is_dir():
            projects += [f.with_name(f.name[:-len(AUTOSAVE_SUFFIX)])
                         for f in sorted(p.glob('*' + PROJECT_SUFFIX + AUTOSAVE_SUFFIX))]
        else:
            if p.name.endswith(AUTOSAVE_SUFFIX):
                p = p.with_name(p.name[:-len(AUTOSAVE_SUFFIX)])
            projects.append(p)
    for p in projects:
        p = p.resolve()
        a = autosave_path(p)
        if str(a) in seen or not a.is_file():
            continue
        broken = not p.is_file()
        if not broken:
            try:
                Project.load(p)
            except ProjectError:
                broken = True
        if broken or _newer(a, p):
            seen.add(str(a))
            out.append(_entry(p, a))
    for d in (default_autosave_dirs() if autosave_dirs is None else autosave_dirs):
        d = Path(d)
        if not d.is_dir():
            continue
        for a in sorted(d.glob('untitled*' + PROJECT_SUFFIX + AUTOSAVE_SUFFIX)):
            if str(a.resolve()) in seen or not a.is_file():
                continue
            seen.add(str(a.resolve()))
            out.append(_entry(None, a.resolve()))
    out.sort(key=lambda e: e['autosave_mtime'], reverse=True)
    return out


def recover(entry: dict) -> Project:
    """Открыть запись :func:`find_recoverable`. Проект помечен dirty; несохранённый остаётся без пути
    (пользователь выбирает «Сохранить как»). Файл автосохранения не удаляется до явного сохранения."""
    a = Path(entry['autosave_path'])
    if not a.is_file():
        raise ProjectError(tr('Автосохранение не найдено: {name}', name=a.name))
    if entry.get('untitled') or not entry.get('project_path'):
        proj = Project.load(a)                 # относительные пути — от каталога автосохранения
        proj.path = None
        proj.dirty = True
        proj.recovered_from = 'autosave'
        proj.recovered_autosave = str(a)
        return proj
    proj = load_recovered(entry['project_path'], 'autosave')
    proj.recovered_autosave = str(a)
    return proj


def discard_recoverable(entry: dict) -> None:
    """Отказаться от восстановления: удалить файл автосохранения записи."""
    Path(entry['autosave_path']).unlink(missing_ok=True)


# ---- переносимый архив ----------------------------------------------------------------------

def export_archive(project: Project, archive: str | Path, overwrite: bool = False) -> Path:
    """Собрать переносимый архив .czpkg: проект, копии исходных файлов, сохранённые результаты."""
    if project.path is None:
        raise ProjectError(tr('Сначала сохраните проект'))
    archive = Path(archive).expanduser().resolve()
    if archive.suffix.lower() != ARCHIVE_SUFFIX:
        archive = archive.with_suffix(ARCHIVE_SUFFIX)
    if archive.exists() and not overwrite:
        raise ProjectError(tr('Файл уже существует: {name}', name=archive.name))
    missing = project.missing_files()
    if missing:
        raise ProjectError(tr('Отсутствуют файлы слоёв: ') + ', '.join(x.name for x in missing))
    with tempfile.TemporaryDirectory(prefix='czpkg-') as td:
        work = Path(td) / 'project'
        clone = Project.load(project.path)
        # перенос текущих несохранённых правок
        clone.name, clone.registration, clone.params = project.name, project.registration, project.params
        clone.annotations, clone.rois, clone.epochs = project.annotations, project.rois, project.epochs
        if hasattr(project, 'extra'):
            clone.extra = project.extra
        stem = project.path.stem
        saved = clone.save(work / (stem + PROJECT_SUFFIX), consolidate=True)
        res = project.path.with_name(stem + '_results')
        if res.is_dir():
            shutil.copytree(res, saved.with_name(stem + '_results'))
        manifest = {'format': 'cartalyze-archive', 'version': 1, 'project': saved.name,
                    'files': {}}
        for f in sorted(work.rglob('*')):
            if f.is_file():
                manifest['files'][f.relative_to(work).as_posix()] = _sha256(f)
        (work / 'archive_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                                                    encoding='utf-8')
        tmp = archive.with_name(archive.name + '.tmp')
        with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED) as z:
            for f in sorted(work.rglob('*')):
                if f.is_file():
                    z.write(f, f.relative_to(work).as_posix())
        os.replace(tmp, archive)
    return archive


def import_archive(archive: str | Path, dest_dir: str | Path) -> Project:
    """Безопасно распаковать .czpkg (traversal, ссылки, лимиты) и проверить хеши файлов."""
    archive = Path(archive).expanduser().resolve()
    dest = Path(dest_dir).expanduser().resolve()
    if not archive.is_file():
        raise ProjectError(tr('Архив не найден: {name}', name=archive.name))
    try:
        zf = zipfile.ZipFile(archive)
    except zipfile.BadZipFile as exc:
        raise ProjectError(tr('Архив повреждён: {exc}', exc=exc)) from exc
    with zf as z:
        infos = z.infolist()
        if len(infos) > MAX_ARCHIVE_MEMBERS:
            raise ProjectError(tr('Слишком много файлов в архиве'))
        if sum(i.file_size for i in infos) > MAX_ARCHIVE_BYTES:
            raise ProjectError(tr('Архив превышает допустимый размер'))
        dest.mkdir(parents=True, exist_ok=True)
        if any(dest.iterdir()):
            raise ProjectError(tr('Каталог назначения не пуст'))
        for i in infos:
            name = i.filename
            if stat.S_ISLNK(i.external_attr >> 16):
                raise ProjectError(tr('Архив содержит ссылку: {name}', name=name))
            target = (dest / name).resolve()
            if name.startswith(('/', '\\')) or ':' in name or dest not in target.parents and target != dest:
                raise ProjectError(tr('Недопустимый путь в архиве: {name}', name=name))
        try:
            z.extractall(dest)
        except (zipfile.BadZipFile, OSError) as exc:
            raise ProjectError(tr('Архив повреждён: {exc}', exc=exc)) from exc
    man_path = dest / 'archive_manifest.json'
    try:
        manifest = json.loads(man_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ProjectError(tr('В архиве нет корректного archive_manifest.json')) from exc
    bad = [n for n, h in manifest.get('files', {}).items()
           if not (dest / n).is_file() or _sha256(dest / n) != h]
    if bad:
        raise ProjectError(tr('Контрольные суммы не совпадают: ') + ', '.join(bad[:5]))
    return Project.load(dest / manifest['project'])


# ---- relink по хешу -------------------------------------------------------------------------

def find_relink_candidates(project: Project, search_dir: str | Path, max_files: int = 5000) -> dict[str, str]:
    """Для отсутствующих слоёв найти в каталоге файлы с тем же SHA-256 (слои не удаляются)."""
    missing = {x.sha256: x.id for x in project.missing_files() if x.sha256}
    found: dict[str, str] = {}
    if not missing:
        return found
    sizes = {x.size for x in project.missing_files()}
    for n, f in enumerate(Path(search_dir).rglob('*')):
        if n > max_files:
            break
        try:
            if f.is_file() and f.stat().st_size in sizes:
                h = _sha256(f)
                if h in missing and missing[h] not in found:
                    found[missing[h]] = str(f)
        except OSError:
            continue
    return found


def relink_checked(project: Project, layer_id: str, new_path: str | Path, allow_different: bool = False) -> bool:
    """relink с проверкой хеша. Возвращает True, если хеш совпал; при несовпадении — ошибка,
    если явно не разрешено (тогда слой помечается изменённым источником)."""
    layer = project.layer(layer_id)
    expected = layer.sha256
    actual = _sha256(Path(new_path))
    if expected and actual != expected and not allow_different:
        raise ProjectError(tr('Файл отличается от исходного (SHA-256 не совпадает): {name}',
                              name=Path(new_path).name))
    project.relink(layer_id, new_path)
    return not expected or actual == expected
