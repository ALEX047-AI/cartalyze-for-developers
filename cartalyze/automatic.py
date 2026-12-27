"""Автоматическая affine-регистрация SIFT/ORB + ratio test + RANSAC."""
from dataclasses import dataclass

import cv2
import numpy as np

from .i18n import tr


@dataclass(frozen=True)
class AutoRegistration:
    matrix: np.ndarray
    source_points: np.ndarray
    target_points: np.ndarray
    inliers: np.ndarray
    method: str
    matches: int
    inlier_rmse_px: float
    validation_rmse_px: float | None

def _gray(image):
    image=np.asarray(image)
    if not image.size: raise ValueError(tr('Пустое изображение'))
    if image.ndim==2: return image.astype(np.uint8)
    if image.ndim==3 and image.shape[2]==3:
        return cv2.cvtColor(image.astype(np.uint8),cv2.COLOR_RGB2GRAY)
    raise ValueError(tr('Ожидается grayscale или RGB изображение'))

MIN_INLIERS = 8            # аффинное преобразование по 3–7 точкам подгоняется почти точно — RMSE ничего не доказывает
MIN_SPREAD = 0.01          # выпуклая оболочка инлайеров — не меньше 1 % площади совмещаемого изображения
SCALE_RANGE = (0.2, 5.0)   # допустимые сингулярные числа линейной части
MAX_ANISOTROPY = 4.0
MIN_OVERLAP = 0.05         # доля опорного изображения, покрываемая совмещённым


def check_plausible(matrix, inlier_source, moving_shape, reference_shape):
    """Отклонить вырожденную оценку RANSAC (найдено полевыми испытаниями: 3 инлайера, RMSE 1e-13, сдвиг на десятки км).

    Порог — физическая правдоподобность преобразования, а не точность: ValueError с причиной, чтобы вызывающий код
    сообщил пользователю и предложил ручные опорные точки."""
    n = len(inlier_source)
    if n < MIN_INLIERS:
        raise ValueError(tr('Автоматическая регистрация ненадёжна: {n} инлайеров RANSAC (нужно не менее {m}); '
                         'используйте ручные опорные точки', n=n, m=MIN_INLIERS))
    hm, wm = moving_shape[:2]
    hull = cv2.convexHull(np.float32(inlier_source)).reshape(-1, 2)
    area = abs(float(cv2.contourArea(hull))) if len(hull) >= 3 else 0.0
    if area < MIN_SPREAD * hm * wm:
        raise ValueError(tr('Автоматическая регистрация ненадёжна: инлайеры сосредоточены на малом участке ({p:.2%} площади); '
                            'используйте ручные опорные точки', p=area / (hm * wm)))
    lin = np.asarray(matrix, float)[:2, :2]
    sv = np.linalg.svd(lin, compute_uv=False)
    if np.linalg.det(lin) <= 0 or sv.min() < SCALE_RANGE[0] or sv.max() > SCALE_RANGE[1] or sv.max() / sv.min() > MAX_ANISOTROPY:
        raise ValueError(tr('Автоматическая регистрация дала неправдоподобное преобразование (масштабы {a:.3g}/{b:.3g}, '
                            'det {d:.3g}); используйте ручные опорные точки', a=sv.max(), b=sv.min(), d=np.linalg.det(lin)))
    hr, wr = reference_shape[:2]
    corners = np.float64([[0, 0], [wm, 0], [wm, hm], [0, hm]])
    warped = corners @ lin.T + np.asarray(matrix, float)[:2, 2]
    ref_rect = np.float32([[0, 0], [wr, 0], [wr, hr], [0, hr]])
    inter, _ = cv2.intersectConvexConvex(np.float32(warped), ref_rect)
    if inter < MIN_OVERLAP * wr * hr:
        raise ValueError(tr('Автоматическая регистрация: совмещённое изображение почти не перекрывает опорное ({p:.1%}); '
                            'используйте ручные опорные точки', p=inter / (wr * hr)))


TILE_CORE = 2048          # признаки крупных листов ищутся по фрагментам полного разрешения
TILE_MARGIN = 64          # перекрытие фрагментов (окрестность дескриптора); точки берутся только из ядра фрагмента
TILED_ABOVE_PX = 8_000_000


def _detector(method, n):
    return cv2.ORB_create(nfeatures=int(n)) if method == 'ORB' else cv2.SIFT_create(nfeatures=int(n))


def detect_features(gray, method, max_features):
    """Точки (N,2) и дескрипторы. Для изображений больше ``TILED_ABOVE_PX`` — по фрагментам полного разрешения
    (масштаб не уменьшается, точность сохраняется): пирамида SIFT на целом листе 26 Мпикс занимала 6,4 ГБ —
    дефект 11 полевых испытаний. Квота признаков делится пропорционально площади фрагментов."""
    h, w = gray.shape[:2]
    if h * w <= TILED_ABOVE_PX:
        kp, desc = _detector(method, max_features).detectAndCompute(gray, None)
        return np.float64([k.pt for k in kp]).reshape(-1, 2), desc
    pts, descs = [], []
    for y0 in range(0, h, TILE_CORE):
        for x0 in range(0, w, TILE_CORE):
            y1, x1 = min(h, y0 + TILE_CORE), min(w, x0 + TILE_CORE)
            ya, xa = max(0, y0 - TILE_MARGIN), max(0, x0 - TILE_MARGIN)
            yb, xb = min(h, y1 + TILE_MARGIN), min(w, x1 + TILE_MARGIN)
            quota = max(50, round(max_features * (y1 - y0) * (x1 - x0) / (h * w)))
            kp, desc = _detector(method, quota).detectAndCompute(np.ascontiguousarray(gray[ya:yb, xa:xb]), None)
            if desc is None or not kp:
                continue
            p = np.float64([k.pt for k in kp]) + (xa, ya)
            core = (p[:, 0] >= x0) & (p[:, 0] < x1) & (p[:, 1] >= y0) & (p[:, 1] < y1)
            if core.any():
                pts.append(p[core])
                descs.append(desc[core])
    if not pts:
        return np.zeros((0, 2)), None
    return np.vstack(pts), np.vstack(descs)


def automatic_affine(reference, moving, method='ORB', max_features=3500,
                     ratio=0.75, reprojection_threshold=3.0,
                     validation=None, seed=17):
    """Возвращает преобразование moving -> reference. Валидация независима от matching."""
    method=method.upper()
    if method not in ('ORB','SIFT'): raise ValueError(tr('Метод должен быть ORB или SIFT'))
    if max_features<20 or not (0<ratio<1) or reprojection_threshold<=0:
        raise ValueError(tr('Некорректные параметры регистрации'))
    moving_gray=_gray(moving); reference_gray=_gray(reference)
    kp_src,desc_src=detect_features(moving_gray,method,max_features)
    kp_dst,desc_dst=detect_features(reference_gray,method,max_features)
    if desc_src is None or desc_dst is None or len(kp_src)<3 or len(kp_dst)<3:
        raise ValueError(tr('Недостаточно признаков для автоматической регистрации'))
    norm=cv2.NORM_HAMMING if method=='ORB' else cv2.NORM_L2
    pairs=cv2.BFMatcher(norm).knnMatch(desc_src,desc_dst,k=2)
    good=[first for pair in pairs if len(pair)==2 for first,second in [pair]
          if first.distance < ratio*second.distance]
    if len(good)<3: raise ValueError(tr('Недостаточно надёжных соответствий'))
    source=np.float64([kp_src[m.queryIdx] for m in good])
    target=np.float64([kp_dst[m.trainIdx] for m in good])
    cv2.setRNGSeed(seed)
    matrix,mask=cv2.estimateAffine2D(source,target,method=cv2.RANSAC,
        ransacReprojThreshold=reprojection_threshold,maxIters=5000,confidence=0.995,
        refineIters=15)
    if matrix is None or mask is None or int(mask.sum())<3:
        raise ValueError(tr('RANSAC не смог оценить преобразование'))
    inliers=mask.reshape(-1).astype(bool)
    check_plausible(matrix, source[inliers], moving_gray.shape, reference_gray.shape)
    predicted=cv2.transform(source[inliers][None,:,:],matrix)[0]
    rmse=float(np.sqrt(np.mean(np.sum((predicted-target[inliers])**2,axis=1))))
    validation_rmse=None
    if validation is not None:
        src,dst=(np.asarray(x,dtype=np.float64) for x in validation)
        if src.shape!=dst.shape or src.ndim!=2 or src.shape[1]!=2 or not len(src) or not np.isfinite(src).all() or not np.isfinite(dst).all():
            raise ValueError(tr('Неверные независимые контрольные точки'))
        pred=cv2.transform(src[None,:,:],matrix)[0]
        validation_rmse=float(np.sqrt(np.mean(np.sum((pred-dst)**2,axis=1))))
    return AutoRegistration(matrix,source,target,inliers,method,len(good),rmse,validation_rmse)
