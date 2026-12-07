"""Воспроизводимые синтетические изображения и эталонная маска."""
import numpy as np


def make_pair():
    import cv2
    base = np.full((320, 480, 3), 245, dtype=np.uint8)
    cv2.rectangle(base, (65,60), (170,145), (30,90,170), -1)
    cv2.circle(base, (320,180), 45, (60,150,70), -1)
    cv2.line(base, (35,250), (440,255), (80,80,80), 7)
    moved = base.copy()
    cv2.rectangle(moved, (215,75), (275,125), (170,60,45), -1)
    points = np.array([[0,0],[479,0],[0,319],[479,319]], dtype=float)
    return base, moved, points, points.copy()


def make_dem(height: int, width: int):
    """Синтетическая модель высот (метры): холм и склон; только для демонстрации 3D."""
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
    hill = 40.0 * np.exp(-(((xx - width * 0.65) / (width * 0.18)) ** 2 + ((yy - height * 0.4) / (height * 0.25)) ** 2))
    slope = 15.0 * (xx / width)
    return (100.0 + hill + slope).astype(np.float32)
