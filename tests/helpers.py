"""Общие вспомогательные функции тестов."""
import json
from pathlib import Path

import numpy as np
from PIL import Image

from cartalyze.demo import make_pair
from cartalyze.geo import GeoRef
from cartalyze.io_raster import save_geotiff

GEOJSON_OK = {'type': 'FeatureCollection', 'features': [
    {'type': 'Feature', 'id': 1, 'properties': {'name': 'Дом', 'floors': 5},
     'geometry': {'type': 'Polygon', 'coordinates': [[[0, 0], [0, 1], [1, 1], [1, 0], [0, 0]]]}},
    {'type': 'Feature', 'id': 2, 'properties': {'name': 'Дорога'},
     'geometry': {'type': 'LineString', 'coordinates': [[0, 0], [2, 2]]}}]}


def write_pair(folder: Path, georef: bool = False):
    ref, mov, src, dst = make_pair()
    folder.mkdir(parents=True, exist_ok=True)
    if georef:
        geo = GeoRef.from_bounds(30.0, 50.0, 30.48, 50.32, 480, 320, 'EPSG:4326')
        save_geotiff(folder / 'ref.tif', ref, geo)
    else:
        Image.fromarray(ref).save(folder / 'ref.png')
    Image.fromarray(mov).save(folder / 'mov.png')
    return folder / ('ref.tif' if georef else 'ref.png'), folder / 'mov.png', src, dst, ref, mov


def write_json(path: Path, data) -> Path:
    path.write_text(json.dumps(data), encoding='utf-8')
    return path


def noisy(image: np.ndarray, sigma: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return np.clip(image.astype(float) + rng.normal(0, sigma, image.shape), 0, 255).astype(np.uint8)
