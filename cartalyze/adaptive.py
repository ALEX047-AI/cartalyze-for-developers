"""Experimental adaptive comparison for uint8 maps with known bilinear resampling."""
import cv2
import numpy as np

from .comparison import difference_mask
from .interpolation import matched_mask


def adaptive_mask(reference, registered, overlap, matrix, moving_shape, threshold=20, noise_trigger=3.0):
    """Return mask and diagnostics; selection uses no ground truth.

    Estimate residual noise on locally flat reference regions. Increase the
    threshold only when sufficient flat samples indicate elevated noise.
    """
    a, b = np.asarray(reference), np.asarray(registered)
    valid = np.asarray(overlap, dtype=bool)
    if a.dtype != np.uint8 or b.dtype != np.uint8 or not a.size:
        raise ValueError('Expected nonempty uint8 images')
    if not np.isfinite(noise_trigger) or noise_trigger < 0:
        raise ValueError('Invalid noise trigger')
    # Validate shapes and threshold before estimating residual noise.
    difference_mask(a, b, valid, threshold)
    kernel = np.ones((5, 5), np.uint8)
    flat = cv2.dilate(a, kernel).astype(float) - cv2.erode(a, kernel)
    if flat.ndim == 3:
        flat = flat.max(axis=2)
    interior = cv2.erode(valid.astype(np.uint8), kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0).astype(bool)
    samples = (b.astype(float) - a.astype(float))[interior & (flat <= 2)]
    sigma = float(1.4826 * np.median(np.abs(samples - np.median(samples)))) if samples.size >= 256 else None
    effective = float(threshold)
    if sigma is not None and sigma > noise_trigger:
        effective = max(effective, 4.5 * sigma)
    mask = matched_mask(a, b, valid, matrix, moving_shape, effective)
    return mask, {'noise_sigma': sigma, 'flat_samples': int(samples.size), 'effective_threshold': effective, 'method': 'matched_adaptive_threshold' if effective > threshold else 'matched'}
