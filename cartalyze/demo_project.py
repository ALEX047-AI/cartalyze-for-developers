"""Демонстрационный проект Cartalyze 2.0: три эпохи, DEM, вектор, эталонные маски.

Все данные СИНТЕТИЧЕСКИЕ (генерируются детерминированно, seed фиксирован) и так помечены в проекте,
файле LICENSE_DATA.txt и метаданных слоёв. Реальные исторические карты в комплект не входят:
лицензионно чистого набора в рабочих материалах не найдено.

Сюжет: 1950 -> 1975 -> 2000. Известные события (эталон для трекинга и сравнения):
  * 1975: появляется здание B2; дорога продлена на восток; озеро уменьшается.
  * 2000: здание B1 разделено на два (split); лес вырублен частично; здание B2 исчезает.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .i18n import N_, tr

SEED = 2026
W, H = 640, 448
PIXEL_M = 5.0
ORIGIN = (500000.0, 6200000.0)          # UTM 37N, условная привязка демонстрации
CRS = 'EPSG:32637'

PAPER = (238, 232, 214)
BUILDING = (150, 70, 60)
ROAD = (90, 90, 90)
WATER = (70, 120, 200)
FOREST = (60, 130, 70)

EVENTS = [
    {'epoch': '1975', 'event': 'appeared', 'object': 'B2', 'class': 'building'},
    {'epoch': '1975', 'event': 'area_changed', 'object': 'L1', 'class': 'water'},
    {'epoch': '1975', 'event': 'geometry_changed', 'object': 'R1', 'class': 'road'},
    {'epoch': '2000', 'event': 'split', 'object': 'B1', 'class': 'building'},
    {'epoch': '2000', 'event': 'disappeared', 'object': 'B2', 'class': 'building'},
    {'epoch': '2000', 'event': 'area_changed', 'object': 'F1', 'class': 'forest'},
]


def _objects(epoch: str) -> list[dict]:
    """Объекты эпохи в пикселях: id, class, polygon (список вершин)."""
    def rect(x, y, w, h):
        return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]
    objs = []
    if epoch == '2000':
        objs += [{'id': 'B1a', 'parent': 'B1', 'class': 'building', 'polygon': rect(80, 70, 50, 80)},
                 {'id': 'B1b', 'parent': 'B1', 'class': 'building', 'polygon': rect(140, 70, 50, 80)}]
    else:
        objs.append({'id': 'B1', 'class': 'building', 'polygon': rect(80, 70, 110, 80)})
    if epoch == '1975':
        objs.append({'id': 'B2', 'class': 'building', 'polygon': rect(300, 90, 60, 50)})
    lake_r = 70 if epoch == '1950' else 52
    cx, cy = 470, 300
    ang = np.linspace(0, 2 * np.pi, 40, endpoint=False)
    objs.append({'id': 'L1', 'class': 'water',
                 'polygon': [[float(cx + lake_r * np.cos(a)), float(cy + 0.7 * lake_r * np.sin(a))] for a in ang]})
    road_end = 420 if epoch == '1950' else 600
    objs.append({'id': 'R1', 'class': 'road', 'polygon': rect(30, 220, road_end - 30, 10)})
    forest_w = 160 if epoch != '2000' else 90
    objs.append({'id': 'F1', 'class': 'forest', 'polygon': rect(60, 290, forest_w, 110)})
    return objs


_COLORS = {'building': BUILDING, 'road': ROAD, 'water': WATER, 'forest': FOREST}


def render_epoch(epoch: str, rng: np.random.Generator | None = None) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Растр эпохи (RGB uint8) и эталонные маски классов."""
    import cv2
    rng = rng or np.random.default_rng(SEED + int(epoch))
    img = np.empty((H, W, 3), np.uint8)
    img[:] = PAPER
    masks = {c: np.zeros((H, W), np.uint8) for c in _COLORS}
    order = {'forest': 0, 'water': 1, 'road': 2, 'building': 3}
    for o in sorted(_objects(epoch), key=lambda o: order[o['class']]):
        pts = np.round(np.array(o['polygon'])).astype(np.int32)
        cv2.fillPoly(img, [pts], _COLORS[o['class']])
        cv2.fillPoly(masks[o['class']], [pts], 1)
        for c in masks:                                  # верхний слой перекрывает нижние
            if c != o['class']:
                cv2.fillPoly(masks[c], [pts], 0)
    # картографическая «бумага»: лёгкий шум и сетка (не меняют классы)
    noise = rng.normal(0, 3.0, img.shape)
    img = np.clip(img.astype(np.float32) + noise, 0, 255).astype(np.uint8)
    for x in range(0, W, 128):
        img[:, x] = (200, 195, 180)
    cv2.putText(img, f'DEMO {epoch} (synthetic)', (12, H - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (60, 60, 60), 1)
    return img, {k: v.astype(bool) for k, v in masks.items()}


def epoch_objects_geojson(epoch: str) -> dict:
    """Объекты эпохи как GeoJSON в CRS демонстрации (атрибут class — для semantics.classes_from_attributes)."""
    feats = []
    for o in _objects(epoch):
        ring = [[ORIGIN[0] + x * PIXEL_M, ORIGIN[1] + H * PIXEL_M - y * PIXEL_M] for x, y in o['polygon']]
        ring.append(ring[0])
        feats.append({'type': 'Feature', 'properties': {'id': o['id'], 'class': o['class'], 'epoch': epoch,
                                                        'source': 'synthetic'},
                      'geometry': {'type': 'Polygon', 'coordinates': [ring]}})
    return {'type': 'FeatureCollection', 'name': f'objects_{epoch}',
            'crs': {'type': 'name', 'properties': {'name': 'urn:ogc:def:crs:EPSG::32637'}}, 'features': feats}


LICENSE_TEXT = N_("""Демонстрационные данные Cartalyze 2.0 — СИНТЕТИЧЕСКИЕ.
Сгенерированы модулем cartalyze/demo_project.py (seed {seed}); не являются реальными картами,
не отражают реальную местность. Привязка EPSG:32637 условная. Свободны для любого использования
в составе демонстрации Cartalyze. Метрики, полученные на этих данных, — синтетическая проверка,
а не валидация на реальных картах.
""")


def build_demo_project(folder: str | Path, overwrite: bool = False):
    """Создать переносимый демонстрационный проект в каталоге. Возвращает Project (сохранённый)."""
    from .demo import make_dem
    from .geo import GeoRef
    from .io_raster import save_geotiff, save_png
    from .project import Project
    from .project_ops import save_with_backup

    out = Path(folder).expanduser().resolve()
    proj_file = out / 'Cartalyze_Demo.czproj'
    if proj_file.exists() and not overwrite:
        return Project.load(proj_file)
    data = out / 'data'
    truth = out / 'truth'
    data.mkdir(parents=True, exist_ok=True)
    truth.mkdir(exist_ok=True)
    geo = GeoRef.from_bounds(ORIGIN[0], ORIGIN[1], ORIGIN[0] + W * PIXEL_M, ORIGIN[1] + H * PIXEL_M, W, H, CRS)
    rng = np.random.default_rng(SEED)
    epochs = ['1950', '1975', '2000']
    for e in epochs:
        img, masks = render_epoch(e, np.random.default_rng(SEED + int(e)))
        if e == '1975':
            # 1975 отсканирована со сдвигом и поворотом: требуется регистрация (известное преобразование)
            import cv2
            m = cv2.getRotationMatrix2D((W / 2, H / 2), 2.0, 1.0)
            m[:, 2] += (6.0, -4.0)
            img = cv2.warpAffine(img, m, (W, H), borderValue=PAPER)
            (truth / 'transform_1975.json').write_text(json.dumps({'matrix_ref_to_scan': m.tolist()}), 'utf-8')
            save_png(data / f'map_{e}_scan.png', img)
        else:
            save_geotiff(data / f'map_{e}.tif', img, geo)
        for c, mk in masks.items():
            save_png(truth / f'{e}_{c}.png', (mk * 255).astype(np.uint8))
        (data / f'objects_{e}.geojson').write_text(json.dumps(epoch_objects_geojson(e), ensure_ascii=False),
                                                    'utf-8')
    save_geotiff(data / 'dem_synthetic.tif', make_dem(H, W), geo)
    _, m50 = render_epoch('1950')
    _, m00 = render_epoch('2000')
    change = np.zeros((H, W), bool)
    for c in m50:
        change |= m50[c] ^ m00[c]
    save_png(truth / 'change_1950_2000.png', (change * 255).astype(np.uint8))
    (out / 'LICENSE_DATA.txt').write_text(tr(LICENSE_TEXT, seed=SEED), 'utf-8')
    (truth / 'events.json').write_text(json.dumps(EVENTS, ensure_ascii=False, indent=1), 'utf-8')

    proj = Project(tr('Демонстрация Cartalyze 2.0 (синтетические данные)'))
    a = proj.add_layer(data / 'map_1950.tif', tr('Карта 1950 (синт.)'), 'reference')
    proj.set_date(a.id, '1950')
    b = proj.add_layer(data / 'map_1975_scan.png', tr('Скан 1975 (синт., без привязки)'), 'other')
    proj.set_date(b.id, '1975')
    c = proj.add_layer(data / 'map_2000.tif', tr('Карта 2000 (синт.)'), 'moving')
    proj.set_date(c.id, '2000')
    proj.add_layer(data / 'dem_synthetic.tif', tr('Модель высот (синт.)'), 'dem')
    for e in epochs:
        v = proj.add_layer(data / f'objects_{e}.geojson', tr('Объекты {e} (вектор, синт.)', e=e), 'other')
        proj.set_date(v.id, e)
    pts = [[20.0, 20.0], [620.0, 20.0], [20.0, 430.0], [620.0, 430.0], [320.0, 200.0]]
    # Карты 1950 и 2000 привязаны одинаково; смещения ±0.3–0.5 пикс имитируют погрешность ручного указания
    # точек оператором (иначе невязка была бы машинным нулём и выглядела бы неправдоподобно).
    click = [(0.4, -0.3), (-0.5, 0.2), (0.3, 0.4), (-0.2, -0.5), (0.35, -0.25)]
    tgt = [[x + dx, y + dy] for (x, y), (dx, dy) in zip(pts, click, strict=True)]
    proj.set_points(pts[:4], tgt[:4], [pts[4]], [tgt[4]])
    proj.set_epochs(a.id, c.id)
    proj.add_annotation('roi', (60, 50, 160, 120), tr('Квартал B1'))
    proj.add_annotation('note', (470, 300, 0, 0), tr('Озеро L1: площадь уменьшается'))
    proj.extra['demo'] = {'synthetic': True, 'seed': SEED, 'events': EVENTS, 'pixel_m': PIXEL_M,
                          'license': 'LICENSE_DATA.txt'}
    proj.extra['epochs'] = [{'id': f'E{e}', 'layer_id': lid, 'date': e, 'source': 'synthetic'}
                            for e, lid in zip(epochs, (a.id, b.id, c.id), strict=True)]
    save_with_backup(proj, proj_file)
    _ = rng
    return proj
