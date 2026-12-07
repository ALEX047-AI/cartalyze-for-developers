"""Автоматическая affine-регистрация SIFT/ORB + ratio test + RANSAC."""
from dataclasses import dataclass

import cv2
import numpy as np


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
    if not image.size: raise ValueError('Пустое изображение')
    if image.ndim==2: return image.astype(np.uint8)
    if image.ndim==3 and image.shape[2]==3:
        return cv2.cvtColor(image.astype(np.uint8),cv2.COLOR_RGB2GRAY)
    raise ValueError('Ожидается grayscale или RGB изображение')

def automatic_affine(reference, moving, method='ORB', max_features=3500,
                     ratio=0.75, reprojection_threshold=3.0,
                     validation=None, seed=17):
    """Возвращает преобразование moving -> reference. Валидация независима от matching."""
    method=method.upper()
    if method not in ('ORB','SIFT'): raise ValueError('Метод должен быть ORB или SIFT')
    if max_features<20 or not (0<ratio<1) or reprojection_threshold<=0:
        raise ValueError('Некорректные параметры регистрации')
    detector=(cv2.ORB_create(nfeatures=max_features) if method=='ORB'
              else cv2.SIFT_create(nfeatures=max_features))
    moving_gray=_gray(moving); reference_gray=_gray(reference)
    kp_src,desc_src=detector.detectAndCompute(moving_gray,None)
    kp_dst,desc_dst=detector.detectAndCompute(reference_gray,None)
    if desc_src is None or desc_dst is None or len(kp_src)<3 or len(kp_dst)<3:
        raise ValueError('Недостаточно признаков для автоматической регистрации')
    norm=cv2.NORM_HAMMING if method=='ORB' else cv2.NORM_L2
    pairs=cv2.BFMatcher(norm).knnMatch(desc_src,desc_dst,k=2)
    good=[first for pair in pairs if len(pair)==2 for first,second in [pair]
          if first.distance < ratio*second.distance]
    if len(good)<3: raise ValueError('Недостаточно надёжных соответствий')
    source=np.float64([kp_src[m.queryIdx].pt for m in good])
    target=np.float64([kp_dst[m.trainIdx].pt for m in good])
    cv2.setRNGSeed(seed)
    matrix,mask=cv2.estimateAffine2D(source,target,method=cv2.RANSAC,
        ransacReprojThreshold=reprojection_threshold,maxIters=5000,confidence=0.995,
        refineIters=15)
    if matrix is None or mask is None or int(mask.sum())<3:
        raise ValueError('RANSAC не смог оценить преобразование')
    inliers=mask.reshape(-1).astype(bool)
    predicted=cv2.transform(source[inliers][None,:,:],matrix)[0]
    rmse=float(np.sqrt(np.mean(np.sum((predicted-target[inliers])**2,axis=1))))
    validation_rmse=None
    if validation is not None:
        src,dst=(np.asarray(x,dtype=np.float64) for x in validation)
        if src.shape!=dst.shape or src.ndim!=2 or src.shape[1]!=2 or not len(src) or not np.isfinite(src).all() or not np.isfinite(dst).all():
            raise ValueError('Неверные независимые контрольные точки')
        pred=cv2.transform(src[None,:,:],matrix)[0]
        validation_rmse=float(np.sqrt(np.mean(np.sum((pred-dst)**2,axis=1))))
    return AutoRegistration(matrix,source,target,inliers,method,len(good),rmse,validation_rmse)
