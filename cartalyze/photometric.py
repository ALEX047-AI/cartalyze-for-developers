"""Фотометрическая нормализация совмещаемой карты к эталону (CT-13: яркость, контраст, оформление).

Режимы:
  none      — без изменений (по умолчанию: результаты прежних версий воспроизводятся);
  robust    — поканальное аффинное выравнивание: медиана и робастный масштаб (1.4826·MAD, при MAD=0 — СКО);
  histogram — поканальное сопоставление гистограмм (CDF matching).

Нормализация устраняет глобальные различия яркости/контраста/палитры, но НЕ различия оформления
(другие знаки, шрифты, штриховки) и не отличает реальные изменения от изменения символики.
"""
from __future__ import annotations

import numpy as np

from .i18n import tr

MODES = ('none', 'robust', 'histogram')


def _scale(x: np.ndarray) -> float:
    med = float(np.median(x))
    mad = float(np.median(np.abs(x - med))) * 1.4826
    return mad if mad > 1.0 else float(x.std())


def normalize_to_reference(moving: np.ndarray, reference: np.ndarray, mode: str = 'robust') -> np.ndarray:
    """Вернуть копию `moving` (uint8 HxWx3) с яркостью/контрастом, выровненными по `reference`."""
    if mode not in MODES:
        raise ValueError(tr('Нормализация: {modes}', modes=MODES))
    if mode == 'none':
        return moving
    out = np.empty_like(moving)
    for c in range(moving.shape[2]):
        m = moving[..., c].astype(np.float32)
        r = reference[..., c].astype(np.float32)
        if mode == 'robust':
            sm, sr = _scale(m), _scale(r)
            k = (sr / sm) if sm > 1e-6 else 1.0
            k = float(np.clip(k, 0.25, 4.0))
            out[..., c] = np.clip((m - np.median(m)) * k + np.median(r), 0, 255).astype(np.uint8)
        else:
            mh = np.bincount(moving[..., c].ravel(), minlength=256).astype(np.float64)
            rh = np.bincount(reference[..., c].ravel(), minlength=256).astype(np.float64)
            mc, rc = np.cumsum(mh) / mh.sum(), np.cumsum(rh) / rh.sum()
            lut = np.searchsorted(rc, mc, side='left').clip(0, 255).astype(np.uint8)
            out[..., c] = lut[moving[..., c]]
    return out
