"""GDAL backend in QGIS environment; pixel-space affine, no OpenCV."""
import numpy as np

from .comparison import difference_mask
from .engines import AnalysisOutput
from .i18n import tr


def analyze_gdal(gdal, reference, moving, source_points, target_points, validation, threshold):
    a, b = np.asarray(reference), np.asarray(moving)
    for image in (a, b):
        if image.ndim != 3 or image.shape[2] != 3 or not image.size or image.dtype != np.uint8:
            raise ValueError(tr('Ожидаются RGB uint8 HxWx3'))
    src, dst = np.asarray(source_points, dtype=float), np.asarray(target_points, dtype=float)
    if src.ndim != 2 or src.shape[1] != 2 or src.shape != dst.shape or len(src) < 3 or not np.isfinite(src).all() or not np.isfinite(dst).all():
        raise ValueError(tr('Нужны >=3 конечных пар точек Nx2'))
    # GDAL pixel corners vs Cartalyze pixel centers; north-up synthetic grid.
    gcps = [gdal.GCP(float(u+.5), float(-v-.5), 0., float(x+.5), float(y+.5)) for (x,y),(u,v) in zip(src,dst)]
    gt = gdal.GCPsToGeoTransform(gcps, 1)
    if gt is None:
        raise ValueError(tr('GDAL не смог оценить affine'))
    c, xx, xy, d, yx, yy = gt
    matrix = np.array([[xx,xy,c+.5*(xx+xy)-.5],[-yx,-yy,-d-.5*(yx+yy)-.5]])
    if not np.isfinite(matrix).all() or np.linalg.matrix_rank(matrix[:,:2]) != 2:
        raise ValueError(tr('Вырожденное преобразование'))
    def rmse(s,t):
        s,t = np.asarray(s,dtype=float),np.asarray(t,dtype=float)
        if s.ndim != 2 or s.shape[1] != 2 or s.shape != t.shape or not len(s) or not np.isfinite(s).all() or not np.isfinite(t).all():
            raise ValueError(tr('Неверные контрольные точки'))
        return float(np.sqrt(np.mean(np.sum((s @ matrix[:,:2].T + matrix[:,2]-t)**2,axis=1))))
    h,w = a.shape[:2]
    def warp(data, algorithm):
        ds = gdal.GetDriverByName('MEM').Create('', b.shape[1], b.shape[0], data.shape[2], gdal.GDT_Byte)
        ds.SetGeoTransform(gt)
        for i in range(data.shape[2]):
            ds.GetRasterBand(i+1).WriteArray(data[:,:,i])
        out = gdal.Warp('', ds, format='MEM', outputBounds=(0,-h,w,0), width=w, height=h, resampleAlg=algorithm, errorThreshold=0)
        if out is None:
            raise RuntimeError('GDAL Warp failed')
        arr = out.ReadAsArray()
        return arr if data.shape[2] == 1 else np.moveaxis(arr,0,-1)
    registered = warp(b,'bilinear')
    overlap = warp(np.ones((*b.shape[:2],1),dtype=np.uint8),'near') > 0
    return AnalysisOutput('qgis',matrix,rmse(src,dst),None if validation is None else rmse(*validation),registered,overlap,difference_mask(a,registered,overlap,threshold))
