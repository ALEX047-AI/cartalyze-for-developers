"""Снимок параметров выполненной регистрации для воспроизводимого экспорта."""
def capture_metadata(threshold, source, target, auto=None):
    if auto is not None:
        source = auto.source_points[auto.inliers]
        target = auto.target_points[auto.inliers]
    return {"threshold": int(threshold),
            "registration_mode": "automatic" if auto is not None else "manual",
            "source_points": [[float(x), float(y)] for x,y in source],
            "target_points": [[float(x), float(y)] for x,y in target]}
