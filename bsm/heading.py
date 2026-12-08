"""根据小地图中心金色箭头估计顺时针航向。"""
import math

import cv2
import numpy as np

from .locator import CENTER, normalized


def estimate_heading(frame):
    frame = normalized(frame)
    x, y = CENTER
    crop = frame[y-14:y+15, x-14:x+15]
    if crop.shape[:2] != (29, 29):
        return None
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)

    # 1. 先在中心找高饱和度金色核心作为种子（严格限制色相 H∈[12,35]，避免误吞绿草地）。
    seed_mask = cv2.inRange(hsv, (12, 85, 175), (35, 255, 255))
    _, s_labels, s_stats, s_centroids = cv2.connectedComponentsWithStats(seed_mask)
    near = [i for i in np.unique(s_labels[10:19, 10:19])
            if i and 12 <= s_stats[i, cv2.CC_STAT_AREA] <= 260]
    if not near:
        seed_mask = cv2.inRange(hsv, (12, 65, 165), (35, 255, 255))
        _, s_labels, s_stats, s_centroids = cv2.connectedComponentsWithStats(seed_mask)
        near = [i for i in np.unique(s_labels[10:19, 10:19])
                if i and 12 <= s_stats[i, cv2.CC_STAT_AREA] <= 260]
    if not near:
        return None
    seed_id = min(near, key=lambda i: math.dist(s_centroids[i], (14, 14)))
    seed_bin = s_labels == seed_id
    seed_area = int(s_stats[seed_id, cv2.CC_STAT_AREA])

    # 2. 从金色核心向外生长到较淡的箭头尖端像素：
    #    云游戏视频压缩和亮草地抗锯齿会把细尖端的饱和度压到 50–95，仅用 S>=100 会截断尖端导致朝向反转 180°。
    grown_mask = cv2.inRange(hsv, (12, 48, 170), (33, 255, 255))
    _, g_labels, g_stats, _ = cv2.connectedComponentsWithStats(grown_mask)
    overlap = [int(i) for i in np.unique(g_labels[seed_bin]) if i]
    mask = seed_bin
    if overlap:
        grown_id = max(overlap, key=lambda i: int((g_labels[seed_bin] == i).sum()))
        grown_area = int(g_stats[grown_id, cv2.CC_STAT_AREA])
        max_grown = min(360, int(seed_area * 2.6) + 50)
        if 24 <= grown_area <= max_grown:
            mask = g_labels == grown_id

    if not (24 <= int(mask.sum()) <= 360):
        return None

    rows, columns = np.where(mask)
    points = np.column_stack((columns, rows)).astype(np.float32)
    centered = points - points.mean(axis=0)
    values, vectors = np.linalg.eigh(centered.T @ centered)
    if values[1] < 1.18 * values[0]:
        return None
    axis = vectors[:, 1]
    perp_axis = vectors[:, 0]
    projections = centered @ axis
    perp = centered @ perp_axis

    std = float(np.std(projections))
    if std < 1e-3:
        return None
    # 综合三阶偏度、两端极值、以及尖端更窄/尾部更宽三个形状线索判断尖端方向，避免单像素噪声引发 180° 翻转。
    skew = float(np.mean((projections / std) ** 3))
    extrema = float(projections.max() + projections.min()) / std
    hi = projections >= np.percentile(projections, 70)
    lo = projections <= np.percentile(projections, 30)
    width_diff = float(np.std(perp[lo]) - np.std(perp[hi])) / max(float(np.std(perp)), 1e-3)
    score = skew + 0.35 * extrema + 0.6 * width_diff
    if abs(score) < 0.12:
        return None
    if score < 0:
        axis = -axis
    return math.degrees(math.atan2(float(axis[0]), -float(axis[1]))) % 360
