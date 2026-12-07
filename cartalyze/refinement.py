"""Optional post-registration comparison; baseline remains unchanged."""
import cv2
import numpy as np

from .comparison import difference_mask


def refined_mask(reference, registered, overlap, threshold=20, radius=1, min_area=9):
    """Suppress small residuals using symmetric local color matching.

    Only neighborhoods entirely inside overlap are evaluated; boundary pixels
    retain the baseline result. Small connected components are removed.
    """
    baseline = difference_mask(reference, registered, overlap, threshold)
    a, b = np.asarray(reference), np.asarray(registered)
    valid = np.asarray(overlap, dtype=bool)
    if a.dtype != np.uint8 or b.dtype != np.uint8 or not a.size:
        raise ValueError('Expected nonempty uint8 images')
    if not isinstance(radius, int) or not 0 <= radius <= 5 or not isinstance(min_area, int) or min_area < 1:
        raise ValueError('Invalid radius or minimum area')
    if a.ndim == 2:
        a, b = a[..., None], b[..., None]
    h, w = valid.shape
    k = 2 * radius + 1
    interior = cv2.erode(valid.astype(np.uint8), np.ones((k,k), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)
    def residual(x, y):
        x = x.astype(np.int16)
        padded = np.pad(y.astype(np.int16), ((radius,radius),(radius,radius),(0,0)), mode='edge')
        best = np.full((h,w), 255, dtype=np.int16)
        for dy in range(k):
            for dx in range(k):
                delta = np.max(np.abs(x - padded[dy:dy+h,dx:dx+w]), axis=2)
                np.minimum(best, delta, out=best)
        return best
    # Median filtering reduces isolated noise without mixing invalid pixels into the interior.
    aa = cv2.medianBlur(a, 3).reshape(a.shape)
    bb = cv2.medianBlur(b, 3).reshape(b.shape)
    interior = cv2.erode(interior.astype(np.uint8), np.ones((3,3), np.uint8), borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)
    changed = baseline.copy()
    changed[interior] = (np.maximum(residual(aa,bb), residual(bb,aa)) > threshold)[interior]
    count, labels, stats, _ = cv2.connectedComponentsWithStats(changed.astype(np.uint8), connectivity=8)
    keep = stats[:, cv2.CC_STAT_AREA] >= min_area
    keep[0] = False
    return keep[labels] & valid
