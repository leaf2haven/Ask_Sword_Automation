"""OpenCV 模板匹配与图像读写工具（支持中文路径，不依赖 Qt GUI 插件）。"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


@dataclass(frozen=True)
class MatchResult:
    x: int
    y: int
    w: int
    h: int
    score: float

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.w // 2, self.y + self.h // 2)


def imread_unicode(path: str | Path) -> np.ndarray:
    """中文/特殊字符路径安全读图。"""
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"模板图片不存在: {p}")
    data = np.fromfile(str(p), dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError(f"无法解析图片文件: {p.name}")
    return img


def imwrite_unicode(path: str | Path, img: np.ndarray) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError(f"图像编码失败: {p.name}")
    buf.tofile(str(p))


def crop_with_margin(img: np.ndarray, cx: int, cy: int, half_w: int = 48, half_h: int = 32) -> np.ndarray:
    h, w = img.shape[:2]
    x1 = max(0, int(cx) - half_w)
    y1 = max(0, int(cy) - half_h)
    x2 = min(w, int(cx) + half_w)
    y2 = min(h, int(cy) + half_h)
    return img[y1:y2, x1:x2].copy()


def match_template(
    screenshot_bgr: np.ndarray,
    template_bgr: np.ndarray,
    threshold: float = 0.85,
    max_results: int = 10,
    roi: tuple[int, int, int, int] | None = None,
) -> list[MatchResult]:
    """在 screenshot_bgr 中查找 template_bgr，返回按分数降序的结果（坐标基于整张 screenshot）。

    roi 格式为 (x, y, w, h)，用于限定搜索范围（如找图纠偏时只在录制坐标附近搜索）。
    """
    if screenshot_bgr is None or template_bgr is None:
        return []
    sh, sw = screenshot_bgr.shape[:2]
    ox, oy = 0, 0
    search = screenshot_bgr
    if roi is not None:
        rx, ry, rw, rh = roi
        ox = max(0, int(rx))
        oy = max(0, int(ry))
        x2 = min(sw, int(rx) + max(1, int(rw)))
        y2 = min(sh, int(ry) + max(1, int(rh)))
        if ox >= x2 or oy >= y2:
            return []
        search = screenshot_bgr[oy:y2, ox:x2]

    th, tw = template_bgr.shape[:2]
    if tw > search.shape[1] or th > search.shape[0]:
        return []
    if tw < 4 or th < 4:
        return []

    res = cv2.matchTemplate(search, template_bgr, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.where(res >= float(threshold))
    if len(xs) == 0:
        return []

    candidates = [(float(res[y, x]), int(x) + ox, int(y) + oy) for x, y in zip(xs, ys)]
    candidates.sort(key=lambda c: c[0], reverse=True)

    # 简单非极大值抑制（NMS）去掉重叠框
    kept: list[MatchResult] = []
    for score, x, y in candidates:
        overlap = False
        for k in kept:
            dx = abs(x - k.x)
            dy = abs(y - k.y)
            if dx < tw * 0.5 and dy < th * 0.5:
                overlap = True
                break
        if not overlap:
            kept.append(MatchResult(x=x, y=y, w=tw, h=th, score=round(score, 4)))
            if len(kept) >= max_results:
                break
    return kept


def find_best_in_client(
    screenshot_bgr: np.ndarray,
    template_bgr: np.ndarray,
    expected_x: float,
    expected_y: float,
    radius: int = 180,
    threshold: float = 0.85,
) -> MatchResult | None:
    """以期望坐标为中心做半径搜索（radius<=0 时搜索整个客户区），取最高分结果。"""
    h, w = screenshot_bgr.shape[:2]
    if radius and radius > 0:
        r = int(radius)
        roi = (int(expected_x) - r, int(expected_y) - r, r * 2, r * 2)
    else:
        roi = (0, 0, w, h)
    found = match_template(screenshot_bgr, template_bgr, threshold=threshold, max_results=1, roi=roi)
    return found[0] if found else None
