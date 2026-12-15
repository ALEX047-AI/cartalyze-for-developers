"""Операции над проектом Cartalyze 2.0: Undo/Redo, автосохранение, восстановление, переносимый архив, relink.

Формат проекта не меняется (версия 2): все функции работают поверх ``Project.to_dict``/``Project.load``.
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
from pathlib import Path

from .analysis import AnalysisParams
from .project import PROJECT_SUFFIX, Project, ProjectError, _sha256

AUTOSAVE_SUFFIX = '.autosave'
BACKUP_SUFFIX = '.bak'
ARCHIVE_SUFFIX = '.czpkg'
MAX_ARCHIVE_BYTES = 4 * 2**30
MAX_ARCHIVE_MEMBERS = 20000

# Редактируемые сущности, охватываемые Undo/Redo (исходные файлы и результаты анализа не входят).
_EDITABLE = ('name', 'registration', 'annotations', 'rois', 'epochs')
_LAYER_FIELDS = ('name', 'role', 'visible', 'opacity', 'date')


def snapshot(project: Project) -> dict:
    return _snapshot(project)


def _snapshot(project: Project) -> dict:
    state = {k: copy.deepcopy(getattr(project, k)) for k in _EDITABLE}
    state['params'] = project.params.to_dict()
    state['layers'] = [(x.id, {f: getattr(x, f) for f in _LAYER_FIELDS}) for x in project.layers]
    state['extra'] = copy.deepcopy(getattr(project, 'extra', {}))
    return state


def _restore(project: Project, state: dict) -> None:
    for k in _EDITABLE:
        setattr(project, k, copy.deepcopy(state[k]))
    project.params = AnalysisParams.from_dict(state['params'])
    by_id = {x.id: x for x in project.layers}
    order = []
    for lid, props in state['layers']:
        if lid in by_id:
            for f, v in props.items():
                setattr(by_id[lid], f, v)
            order.append(by_id.pop(lid))
    project.layers = order + list(by_id.values())   # слой, добавленный после снимка, не теряется
    project.extra = copy.deepcopy(state.get('extra', {}))
    project.invalidate_result()
    project.dirty = True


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
        return self._undo[-1][0] if self._undo else ''

    def redo_label(self) -> str:
        return self._redo[-1][0] if self._redo else ''

    def undo(self, project: Project) -> str:
        if not self._undo:
            raise ProjectError('Нечего отменять')
        label, state = self._undo.pop()
        self._redo.append((label, _snapshot(project)))
        _restore(project, state)
        return label

    def redo(self, project: Project) -> str:
        if not self._redo:
            raise ProjectError('Нечего повторять')
        label, state = self._redo.pop()
        self._undo.append((label, _snapshot(project)))
        _restore(project, state)
        return label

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

    auto: исправный проект; если он повреждён — автосохранение, затем резервная копия.
    Восстановленный проект помечается dirty и сохраняется пользователем явно.
    """
    p = Path(project_path).expanduser().resolve()
    cand = recovery_candidates(p)
    order = {'auto': ['project', 'autosave', 'backup'], 'autosave': ['autosave'], 'backup': ['backup']}[source]
    errors = []
    for kind in order:
        try:
            if kind == 'project':
                if cand['project_ok']:
                    return Project.load(p)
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
            return proj
        except ProjectError as exc:
            errors.append(f'{kind}: {exc}')
    raise ProjectError('Восстановить проект не удалось: ' + ('; '.join(errors) or 'нет копий'))


# ---- переносимый архив ----------------------------------------------------------------------

def export_archive(project: Project, archive: str | Path, overwrite: bool = False) -> Path:
    """Собрать переносимый архив .czpkg: проект, копии исходных файлов, сохранённые результаты."""
    if project.path is None:
        raise ProjectError('Сначала сохраните проект')
    archive = Path(archive).expanduser().resolve()
    if archive.suffix.lower() != ARCHIVE_SUFFIX:
        archive = archive.with_suffix(ARCHIVE_SUFFIX)
    if archive.exists() and not overwrite:
        raise ProjectError(f'Файл уже существует: {archive.name}')
    missing = project.missing_files()
    if missing:
        raise ProjectError('Отсутствуют файлы слоёв: ' + ', '.join(x.name for x in missing))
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
        raise ProjectError(f'Архив не найден: {archive.name}')
    try:
        zf = zipfile.ZipFile(archive)
    except zipfile.BadZipFile as exc:
        raise ProjectError(f'Архив повреждён: {exc}') from exc
    with zf as z:
        infos = z.infolist()
        if len(infos) > MAX_ARCHIVE_MEMBERS:
            raise ProjectError('Слишком много файлов в архиве')
        if sum(i.file_size for i in infos) > MAX_ARCHIVE_BYTES:
            raise ProjectError('Архив превышает допустимый размер')
        dest.mkdir(parents=True, exist_ok=True)
        if any(dest.iterdir()):
            raise ProjectError('Каталог назначения не пуст')
        for i in infos:
            name = i.filename
            if stat.S_ISLNK(i.external_attr >> 16):
                raise ProjectError(f'Архив содержит ссылку: {name}')
            target = (dest / name).resolve()
            if name.startswith(('/', '\\')) or ':' in name or dest not in target.parents and target != dest:
                raise ProjectError(f'Недопустимый путь в архиве: {name}')
        try:
            z.extractall(dest)
        except (zipfile.BadZipFile, OSError) as exc:
            raise ProjectError(f'Архив повреждён: {exc}') from exc
    man_path = dest / 'archive_manifest.json'
    try:
        manifest = json.loads(man_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ProjectError('В архиве нет корректного archive_manifest.json') from exc
    bad = [n for n, h in manifest.get('files', {}).items()
           if not (dest / n).is_file() or _sha256(dest / n) != h]
    if bad:
        raise ProjectError('Контрольные суммы не совпадают: ' + ', '.join(bad[:5]))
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
        raise ProjectError(f'Файл отличается от исходного (SHA-256 не совпадает): {Path(new_path).name}')
    project.relink(layer_id, new_path)
    return not expected or actual == expected
