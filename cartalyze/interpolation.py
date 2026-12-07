"""Experimental resolution matching by simulating a round-trip resampling."""
import cv2
import numpy as np

from .comparison import difference_mask


def matched_mask(reference, registered, overlap, matrix, moving_shape, threshold=20):
    """Compare against reference resampled on the moving grid, then back.

    Assumes bilinear interpolation; outside full interpolation support retain
    baseline. Does not estimate unknown historical image acquisition blur.
    """
    baseline = difference_mask(reference, registered, overlap, threshold)
    m = np.asarray(matrix, dtype=float)
    if m.shape != (2, 3) or not np.isfinite(m).all() or abs(np.linalg.det(m[:, :2])) < 1e-12:
        raise ValueError('Invalid affine matrix')
    if len(moving_shape) != 2 or any(int(x) != x or x <= 0 for x in moving_shape):
        raise ValueError('Invalid moving shape')
    h, w = reference.shape[:2]
    mh, mw = map(int, moving_shape)
    inverse = cv2.invertAffineTransform(m)
    def roundtrip(image):
        intermediate = cv2.warpAffine(image, inverse, (mw, mh), flags=cv2.INTER_LINEAR)
        return cv2.warpAffine(intermediate, m, (w, h), flags=cv2.INTER_LINEAR)
    matched = roundtrip(np.asarray(reference))
    support = roundtrip(np.ones((h, w), np.float32)) >= 1 - 1e-6
    domain = support & np.asarray(overlap, dtype=bool)
    result = baseline.copy()
    result[domain] = difference_mask(matched, registered, domain, threshold)[domain]
    return result
