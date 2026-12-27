"""Семантические объекты карты: классы из атрибутов векторов и выделение объектов на растре.

Два метода растрового распознавания (поле ``method`` каждой записи):

* ``'heuristic-color'`` (classic) — исходная эвристика: фиксированные пороги HSV + морфология + связные
  компоненты. Рассчитана на одну палитру (синяя вода, зелёный лес, СЕРЫЕ здания, ОРАНЖЕВЫЕ дороги) и
  не переносится на другую символику (на демо-карте 1950 здания и дороги — IoU 0, см. docs/CV_METHODS.md).
* ``'cv-pipeline'`` — конвейер компьютерного зрения (модули cartalyze/cv_*.py): адаптивная оценка бумаги
  и переднего плана, кластеризация цветовых слоёв в Lab, морфологическое разложение «блок/линия»,
  геометрические дескрипторы формы и классификатор (случайный лес на NumPy, обучен на отдельном
  синтетическом генераторе), осевые линии дорог. Это НЕ универсальная модель: результат требует проверки.

Связные области маски ИЗМЕНЕНИЙ анализирует модуль :mod:`cartalyze.objects` — это геометрия различий,
а не семантика. Эти две задачи намеренно разделены.

Метрики: пиксельный протокол (precision/recall/F1/IoU по классу) и объектный протокол (однозначное
сопоставление по IoU ≥ 0.5). mAP не вычисляется: для него нужны ранжированные по confidence детекции и
протокол усреднения по порогам, который здесь не реализован.
"""
from __future__ import annotations

from collections.abc import Iterable

import cv2
import numpy as np

from .i18n import N_, tr

CLASSES = ('building', 'road', 'water', 'forest')
METHOD_CLASSIC = 'heuristic-color'
METHOD_PIPELINE = 'cv-pipeline'
# Метод по умолчанию выбран по независимой оценке (Tests/cv/CV_EVAL.md), а не по демо-набору.
DEFAULT_METHOD = METHOD_PIPELINE
METHOD = DEFAULT_METHOD
_METHOD_ALIASES = {'classic': METHOD_CLASSIC, METHOD_CLASSIC: METHOD_CLASSIC,
                   'pipeline': METHOD_PIPELINE, METHOD_PIPELINE: METHOD_PIPELINE}
METHODS = {
    METHOD_PIPELINE: N_('Конвейер CV: цветовые слои Lab, морфология, форма объектов и классификатор (случайный лес)'),
    METHOD_CLASSIC: N_('Эвристика по цвету: фиксированные пороги HSV (одна палитра)'),
}


def resolve_method(method: str | None) -> str:
    """Каноническое имя метода ('classic'/'pipeline' и полные имена); None — метод по умолчанию."""
    if method is None:
        return DEFAULT_METHOD
    try:
        return _METHOD_ALIASES[str(method).strip().lower()]
    except KeyError:
        raise ValueError(tr('Неизвестный метод распознавания: {method}; доступны classic, pipeline', method=method)) from None
ATTRIBUTE_FIELDS = ('class', 'type', 'landuse', 'building', 'highway', 'natural', 'waterway', 'категория')  # i18n: skip

# Нормализация значений атрибутов (OSM-подобные теги и русские названия) к классам Cartalyze.
_VALUE_MAP = {
    'building': 'building', 'house': 'building', 'yes': None, 'здание': 'building', 'дом': 'building',  # i18n: skip
    'road': 'road', 'highway': 'road', 'primary': 'road', 'secondary': 'road', 'tertiary': 'road',
    'residential': 'road', 'track': 'road', 'дорога': 'road', 'улица': 'road',  # i18n: skip
    'water': 'water', 'river': 'water', 'lake': 'water', 'riverbank': 'water', 'stream': 'water',
    'вода': 'water', 'река': 'water', 'озеро': 'water',  # i18n: skip
    'forest': 'forest', 'wood': 'forest', 'лес': 'forest',  # i18n: skip
}


def classes_from_attributes(fs, field_candidates: Iterable[str] = ATTRIBUTE_FIELDS) -> list[dict]:
    """Классы векторных объектов из атрибутов (без распознавания).

    fs — :class:`cartalyze.io_vector.FeatureSet`. Для каждого объекта возвращается класс из первого
    подходящего поля; значение ``yes`` в поле ``building``/``highway`` трактуется по имени поля.
    Объекты без распознаваемого атрибута получают класс ``None`` и ``reason``.
    """
    fields = [str(f) for f in field_candidates]
    out = []
    for idx, feat in enumerate(fs.features):
        props = {str(k).lower(): v for k, v in (feat.properties or {}).items()}
        cls = None
        used = None
        for name in fields:
            raw = props.get(name.lower())
            if raw is None or raw == '':
                continue
            value = str(raw).strip().lower()
            mapped = _VALUE_MAP.get(value, value if value in CLASSES else None)
            if mapped is None and name.lower() in ('building', 'highway', 'waterway', 'natural'):
                mapped = {'building': 'building', 'highway': 'road', 'waterway': 'water'}.get(name.lower())
                if name.lower() == 'natural' and value in ('wood', 'water'):
                    mapped = 'forest' if value == 'wood' else 'water'
            if mapped is not None:
                cls, used = mapped, name
                break
        item = {'index': idx, 'id': feat.id if feat.id is not None else idx, 'class': cls,
                'field': used, 'method': 'attribute'}
        if cls is None:
            item['reason'] = tr('нет распознаваемого атрибута класса')
        out.append(item)
    return out


# ---- растровая эвристика ------------------------------------------------------------------
def _class_masks(rgb: np.ndarray) -> dict[str, np.ndarray]:
    """Маски кандидатов по HSV (OpenCV: H 0..180, S,V 0..255) и «степень уверенности» пикселя 0..1."""
    # медианный фильтр 3x3 подавляет шум сканирования и однопиксельные штрихи подписей
    rgb = cv2.medianBlur(rgb, 3)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    chroma = rgb.max(axis=2).astype(np.int16) - rgb.min(axis=2).astype(np.int16)
    h = hsv[..., 0].astype(np.int16)
    s = hsv[..., 1].astype(np.float32)
    v = hsv[..., 2].astype(np.float32)
    out = {
        'water': (h >= 90) & (h <= 130) & (s >= 60) & (v >= 60),
        'forest': (h >= 35) & (h <= 85) & (s >= 50) & (v >= 40),
        'road': (h >= 8) & (h <= 32) & (s >= 110) & (v >= 150),
        'building': (chroma <= 30) & (v >= 50) & (v <= 165),
    }
    return out


def _soft_score(cls: str, rgb_pixels: np.ndarray) -> float:
    """Средняя близость цвета компоненты к прототипу класса (0..1). Это мера согласованности цвета,
    не калиброванная вероятность."""
    proto = {'water': (70, 130, 200), 'forest': (60, 140, 60), 'road': (240, 160, 40),
             'building': (110, 110, 110)}[cls]
    if not len(rgb_pixels):
        return 0.0
    d = np.linalg.norm(rgb_pixels.astype(np.float32) - np.asarray(proto, np.float32), axis=1)
    return float(np.clip(1.0 - d.mean() / 160.0, 0.0, 1.0))


def detect_objects(rgb: np.ndarray, classes: list[str] | None = None, min_pixels: int = 20,
                   valid: np.ndarray | None = None, method: str | None = None) -> list[dict]:
    """Выделение объектов классов building/road/water/forest на RGB uint8 HxWx3.

    Возвращает записи {'id','class','bbox':[x,y,w,h],'pixels','confidence','geometry','method'}; геометрия —
    GeoJSON Polygon в пиксельных координатах (x — столбец, y — строка), у метода cv-pipeline — с дырами;
    дороги cv-pipeline дополнительно имеют 'centerline' (GeoJSON MultiLineString осевых линий).
    ``valid`` исключает NoData/неперекрытие. ``method``: 'pipeline' (cv-pipeline, по умолчанию) или
    'classic' (heuristic-color). confidence — согласованность (доля голосов леса / близость цвета к
    прототипу), а не калиброванная вероятность.
    """
    img = np.asarray(rgb)
    if img.ndim != 3 or img.shape[2] != 3 or img.dtype != np.uint8 or not img.size:
        raise ValueError(tr('Ожидается RGB uint8 HxWx3'))
    wanted = list(classes) if classes else list(CLASSES)
    bad = [c for c in wanted if c not in CLASSES]
    if bad:
        raise ValueError(tr('Неизвестные классы: {bad}; доступны {classes}', bad=bad, classes=CLASSES))
    if valid is not None:
        valid = np.asarray(valid, dtype=bool)
        if valid.shape != img.shape[:2]:
            raise ValueError(tr('Маска valid не совпадает по размеру с изображением'))
    meth = resolve_method(method)
    if meth == METHOD_PIPELINE:
        from .cv_classify import detect as _cv_detect
        items = _cv_detect(img, wanted, int(min_pixels), valid)
    else:
        items = _detect_classic(img, wanted, int(min_pixels), valid)
    items.sort(key=lambda d: (CLASSES.index(d['class']), -d['pixels']))
    for k, it in enumerate(items, 1):
        it['id'] = k
    return items


def _detect_classic(img: np.ndarray, wanted: list[str], min_pixels: int, valid: np.ndarray | None) -> list[dict]:
    """Исходная эвристика heuristic-color (без изменений поведения)."""
    masks = _class_masks(img)
    kernel = np.ones((3, 3), np.uint8)
    items: list[dict] = []
    for cls in wanted:
        m = masks[cls]
        if valid is not None:
            m = m & valid
        m8 = m.astype(np.uint8)
        # открытие убирает шум и тонкие контуры символов; закрытие — разрывы внутри площадных объектов
        m8 = cv2.morphologyEx(m8, cv2.MORPH_OPEN, kernel)
        if cls != 'road':
            m8 = cv2.morphologyEx(m8, cv2.MORPH_CLOSE, kernel)
        n, labels, stats, _ = cv2.connectedComponentsWithStats(m8, connectivity=8)
        for i in range(1, n):
            x, y, w, hh, area = (int(v) for v in stats[i])
            if area < min_pixels:
                continue
            comp = (labels[y:y + hh, x:x + w] == i).astype(np.uint8)
            cnts, _ = cv2.findContours(comp, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if not cnts:
                continue
            cnt = max(cnts, key=cv2.contourArea)
            ring = [[float(px + x), float(py + y)] for px, py in cnt.reshape(-1, 2)]
            if len(ring) < 3:
                continue
            ring.append(ring[0])
            pix = img[y:y + hh, x:x + w][comp.astype(bool)]
            items.append({'class': cls, 'bbox': [x, y, w, hh], 'pixels': area,
                          'confidence': round(_soft_score(cls, pix), 4),
                          'geometry': {'type': 'Polygon', 'coordinates': [ring]}, 'method': METHOD_CLASSIC})
    return items


def rasterize(objects: list[dict], shape: tuple[int, int], cls: str | None = None) -> np.ndarray:
    """Растеризация полигонов (пиксельные координаты) в булеву маску."""
    out = np.zeros(shape[:2], np.uint8)
    for o in objects:
        if cls is not None and o.get('class') != cls:
            continue
        geom = o.get('geometry') or {}
        polys = [geom['coordinates']] if geom.get('type') == 'Polygon' else \
            geom.get('coordinates', []) if geom.get('type') == 'MultiPolygon' else []
        for poly in polys:
            if not poly:
                continue
            ext = np.round(np.asarray(poly[0], np.float64)).astype(np.int32)
            cv2.fillPoly(out, [ext], 1)
            for hole in poly[1:]:
                cv2.fillPoly(out, [np.round(np.asarray(hole)).astype(np.int32)], 0)
    return out.astype(bool)


def _prf(tp: int, fp: int, fn: int) -> dict:
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f1 = 2 * p * r / (p + r) if p is not None and r is not None and (p + r) else (0.0 if p == 0 or r == 0 else None)
    return {'tp': tp, 'fp': fp, 'fn': fn, 'precision': p, 'recall': r, 'f1': f1}


def evaluate_detection(pred: list[dict], truth_mask_by_class: dict[str, np.ndarray],
                       iou_match: float = 0.5) -> dict:
    """Оценка детекций против размеченных масок по классам.

    pixel: TP/FP/FN по пикселям, precision/recall/F1/IoU. object: эталонные объекты — связные компоненты
    маски класса; каждое предсказание сопоставляется не более чем с одним эталоном (жадно по IoU, IoU ≥ iou_match).
    """
    report: dict = {'protocol': {'pixel': tr('TP/FP/FN по пикселям'), 'object': tr('жадное 1:1, IoU>={v}', v=iou_match),
                                 'mAP': tr('не вычисляется: нет протокола ранжирования/усреднения')},
                    'classes': {}}
    for cls, truth in truth_mask_by_class.items():
        truth = np.asarray(truth, dtype=bool)
        cls_pred = [o for o in pred if o.get('class') == cls]
        pm = rasterize(cls_pred, truth.shape)
        tp = int((pm & truth).sum())
        fp = int((pm & ~truth).sum())
        fn = int((~pm & truth).sum())
        union = tp + fp + fn
        pixel = _prf(tp, fp, fn)
        pixel['iou'] = tp / union if union else None
        n, labels = cv2.connectedComponents(truth.astype(np.uint8), connectivity=8)
        truth_objs = [labels == i for i in range(1, n)]
        pred_masks = [rasterize([o], truth.shape) for o in cls_pred]
        pairs = []
        for pi, p in enumerate(pred_masks):
            for ti, t in enumerate(truth_objs):
                inter = int((p & t).sum())
                if inter:
                    iou = inter / int((p | t).sum())
                    if iou >= iou_match:
                        pairs.append((iou, pi, ti))
        pairs.sort(reverse=True)
        used_p: set[int] = set()
        used_t: set[int] = set()
        for _iou, pi, ti in pairs:
            if pi not in used_p and ti not in used_t:
                used_p.add(pi)
                used_t.add(ti)
        otp = len(used_p)
        obj = _prf(otp, len(pred_masks) - otp, len(truth_objs) - otp)
        obj.update(predicted=len(pred_masks), truth=len(truth_objs))
        report['classes'][cls] = {'pixel': pixel, 'object': obj}
    return report


def make_labeled_synthetic(seed: int = 7, size: int = 256, noise: float = 4.0, distractors: bool = False) -> dict:
    """Синтетическая размеченная карта (synthetic=True): фон «бумаги», здания, дороги, вода, лес и шум.

    Предназначена для проверки протокола и регрессии; НЕ является реальной валидацией распознавания.
    """
    rng = np.random.default_rng(seed)
    img = np.empty((size, size, 3), np.uint8)
    img[:] = (235, 225, 205)
    truth = {c: np.zeros((size, size), np.uint8) for c in CLASSES}

    def draw(cls, fn, color):
        layer = np.zeros((size, size), np.uint8)
        fn(layer)
        truth[cls] |= layer
        img[layer.astype(bool)] = color

    # вода — эллипс, лес — два многоугольника
    cx, cy = int(rng.integers(50, 80)), int(rng.integers(170, 200))
    draw('water', lambda m: cv2.ellipse(m, (cx, cy), (40, 25), 0, 0, 360, 1, -1), (70, 130, 200))
    for _ in range(2):
        x0, y0 = int(rng.integers(150, 200)), int(rng.integers(140, 200))
        pts = np.array([[x0, y0], [x0 + 40, y0 + 5], [x0 + 45, y0 + 40], [x0 + 5, y0 + 35]], np.int32)
        draw('forest', lambda m, p=pts: cv2.fillPoly(m, [p], 1), (60, 140, 60))
    # дороги — горизонталь и вертикаль
    ry = int(rng.integers(100, 120))
    draw('road', lambda m: cv2.line(m, (0, ry), (size - 1, ry), 1, 5), (240, 160, 40))
    rx = int(rng.integers(120, 135))
    draw('road', lambda m: cv2.line(m, (rx, 0), (rx, ry), 1, 5), (240, 160, 40))
    # здания — прямоугольники в верхней части, без пересечения с дорогами
    placed = 0
    while placed < 6:
        x, y = int(rng.integers(5, size - 30)), int(rng.integers(5, ry - 30))
        w, h = int(rng.integers(10, 22)), int(rng.integers(10, 22))
        if abs((x + w / 2) - rx) < w / 2 + 6:
            continue
        box = np.zeros((size, size), np.uint8)
        cv2.rectangle(box, (x, y), (x + w, y + h), 1, -1)
        if (box & truth['building']).any():
            continue
        draw('building', lambda m, b=box: np.copyto(m, m | b), (110, 110, 110))
        placed += 1
    if distractors:  # «подписи» и штрихи: тонкие тёмные линии и мелкие синие точки (не объекты эталона)
        for _ in range(12):
            x0, y0 = int(rng.integers(0, size)), int(rng.integers(0, size))
            cv2.line(img, (x0, y0), (x0 + int(rng.integers(5, 25)), y0), (80, 80, 80), 1)
        for _ in range(10):
            x0, y0 = int(rng.integers(0, size - 3)), int(rng.integers(0, size - 3))
            img[y0:y0 + 2, x0:x0 + 2] = (70, 130, 200)
        for c in truth:
            truth[c] &= ~np.all(img == (80, 80, 80), axis=2).astype(np.uint8)
    img = np.clip(img.astype(np.float64) + rng.normal(0, noise, img.shape), 0, 255).astype(np.uint8)
    # эталон должен соответствовать видимому цвету: пиксели, перекрашенные позже, исключаются
    order = ['water', 'forest', 'road', 'building']
    for i, c in enumerate(order):
        for later in order[i + 1:]:
            truth[c] &= ~truth[later]
    return {'image': img, 'truth': {c: m.astype(bool) for c, m in truth.items()}, 'synthetic': True,
            'seed': seed, 'noise': noise, 'distractors': distractors, 'note': tr('синтетика: проверка протокола, не реальная валидация')}


# ---- подписи, эталонная разметка и классы областей изменений ------------------------------------
CLASS_TITLES_RU = {'building': N_('Здания'), 'road': N_('Дороги'), 'water': N_('Вода'), 'forest': N_('Лес')}
METHOD_DESCRIPTIONS = {
    METHOD_PIPELINE: N_('Конвейер компьютерного зрения (cv-pipeline): цветовые слои, морфология, форма объектов и '
                      'классификатор, обученный на синтетических картах; результат требует проверки.'),
    METHOD_CLASSIC: N_('Эвристика по цвету (heuristic-color), не обученная модель: рассчитана на одну палитру '
                     '(серые здания, оранжевые дороги), результат требует проверки.'),
}
METHOD_DESCRIPTION = METHOD_DESCRIPTIONS[DEFAULT_METHOD]


def truth_masks(truth_dir, date: str, shape: tuple[int, int] | None = None) -> dict[str, np.ndarray]:
    """Эталонные маски классов `<truth_dir>/<дата>_<класс>.png` (как в демонстрационном проекте).

    Возвращает {класс: bool-маска}; маски другого размера, чем shape, пропускаются (не масштабируются).
    """
    from pathlib import Path

    from PIL import Image
    folder = Path(truth_dir)
    out: dict[str, np.ndarray] = {}
    if not date or not folder.is_dir():
        return out
    for cls in CLASSES:
        f = folder / f'{date}_{cls}.png'
        if not f.is_file():
            continue
        with Image.open(f) as im:
            m = np.asarray(im.convert('L')) > 127
        if shape is not None and m.shape != tuple(shape[:2]):
            continue
        out[cls] = m
    return out


def summarize_evaluation(report: dict) -> dict:
    """Средние по классам pixel-IoU и object-F1 (классы без значения пропускаются)."""
    ious = [c['pixel']['iou'] for c in report.get('classes', {}).values() if c['pixel'].get('iou') is not None]
    f1s = [c['object']['f1'] for c in report.get('classes', {}).values() if c['object'].get('f1') is not None]
    return {'classes': len(report.get('classes', {})), 'mean_pixel_iou': float(np.mean(ious)) if ious else None,
            'mean_object_f1': float(np.mean(f1s)) if f1s else None}


def region_classes(regions: list[dict], objects: list[dict], shape: tuple[int, int],
                   min_share: float = 0.3) -> list[str | None]:
    """Класс каждой области изменений по перекрытию с объектами семантики (в тех же пикселях).

    Для области берётся класс с наибольшей долей покрытия её полигона; при доле < min_share — None.
    """
    masks = {cls: rasterize(objects, shape, cls) for cls in sorted({str(o.get('class')) for o in objects})}
    out: list[str | None] = []
    for reg in regions:
        x, y, w, h = reg['bbox']
        local = np.zeros((h, w), np.uint8)
        poly = np.round(np.asarray(reg['polygon'], float) - [x, y]).astype(np.int32)
        cv2.fillPoly(local, [poly], 1)
        area = int(local.sum()) or 1
        best, share = None, 0.0
        for cls, m in masks.items():
            s = float((m[y:y + h, x:x + w] & local.astype(bool)).sum()) / area
            if s > share:
                best, share = cls, s
        out.append(best if share >= min_share else None)
    return out
