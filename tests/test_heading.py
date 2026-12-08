"""小地图中心玩家箭头朝向估计测试（含云游戏低饱和尖端与多背景旋转稳定性）。"""
import unittest

import cv2
import numpy as np

from bsm.heading import estimate_heading
from bsm.locator import CENTER


def _make_arrow_frame(bg_bgr, *, tip_bgr=(165, 225, 245), body_bgr=(105, 210, 245)):
    frame = np.full((290, 310, 3), bg_bgr, dtype=np.uint8)
    x, y = CENTER
    patch = frame[y - 14:y + 15, x - 14:x + 15]
    # 模拟真实游戏箭头：朝北（0°），底部偏宽带褐色尾点，尖端较淡（云游戏压缩场景）
    body = np.array([(14, 5), (20, 21), (14, 18), (8, 21)], dtype=np.int32)
    cv2.fillPoly(patch, [body], body_bgr)
    tip = np.array([(14, 5), (17, 13), (11, 13)], dtype=np.int32)
    cv2.fillPoly(patch, [tip], tip_bgr)
    cv2.circle(patch, (14, 17), 2, (95, 130, 165), -1)  # 尾部暗褐点
    return frame


class HeadingTests(unittest.TestCase):
    def test_desaturated_cloud_tip_does_not_flip_180(self):
        for bg in ((30, 70, 30), (95, 165, 120), (235, 235, 235)):
            frame = _make_arrow_frame(bg)
            base = estimate_heading(frame)
            self.assertIsNotNone(base)
            self.assertLess(abs(((base + 180) % 360) - 180), 10)
            x, y = CENTER
            patch = frame[y - 14:y + 15, x - 14:x + 15].copy()
            for rotation in (90, 180, 270):
                rotated = frame.copy()
                matrix = cv2.getRotationMatrix2D((14, 14), rotation, 1)
                rotated[y - 14:y + 15, x - 14:x + 15] = cv2.warpAffine(
                    patch, matrix, (29, 29), borderMode=cv2.BORDER_REPLICATE)
                heading = estimate_heading(rotated)
                self.assertIsNotNone(heading)
                err = abs(((heading - base + rotation + 180) % 360) - 180)
                self.assertLess(err, 5)

    def test_empty_and_symmetric_shapes_return_none(self):
        self.assertIsNone(estimate_heading(np.zeros((290, 310, 3), dtype=np.uint8)))
        frame = np.zeros((290, 310, 3), dtype=np.uint8)
        cv2.circle(frame, CENTER, 6, (105, 210, 245), -1)
        self.assertIsNone(estimate_heading(frame))


if __name__ == "__main__":
    unittest.main()
