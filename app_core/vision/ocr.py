"""RapidOCR 懒加载封装：只有用户主动使用 OCR 时才加载模型，不拖慢软件启动与日常运行。"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class OcrItem:
    text: str
    score: float
    box: list[tuple[int, int]]  # 4 个角点，基于输入图像（或 ROI 偏移后）的坐标
    center_x: int
    center_y: int

    @property
    def bbox_xywh(self) -> tuple[int, int, int, int]:
        xs = [p[0] for p in self.box]
        ys = [p[1] for p in self.box]
        x1, x2 = min(xs), max(xs)
        y1, y2 = min(ys), max(ys)
        return (x1, y1, x2 - x1, y2 - y1)


class OcrService:
    """线程安全单例封装，兼容 RapidOCR v3 (RapidOCROutput) 与旧版列表返回格式。"""

    def __init__(self) -> None:
        self._engine = None
        self._lock = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._engine is not None

    def _ensure_engine(self):
        if self._engine is not None:
            return self._engine
        with self._lock:
            if self._engine is None:
                logging.getLogger("RapidOCR").setLevel(logging.ERROR)
                from rapidocr import RapidOCR  # 延迟导入，避免启动卡顿

                # 性能关键优化（实测小 ROI 从 ~1.5s 降至 ~0.03s）：
                # 默认 limit_type='min' + limit_side_len=736 会把 95px 高的窄长条 ROI 放大成数千像素宽的巨图；
                # 改为 max=960 只对超大图缩小、绝不放大窄 ROI；同时关闭文字方向分类 use_cls（游戏文字均为正向横排）。
                self._engine = RapidOCR(params={
                    "Det.limit_side_len": 960,
                    "Det.limit_type": "max",
                    "Global.use_cls": False,
                    "Global.log_level": "error",
                })
        return self._engine

    def recognize(
        self,
        bgr_img: np.ndarray,
        roi: tuple[int, int, int, int] | None = None,
    ) -> list[OcrItem]:
        """识别整张图或 ROI (x, y, w, h) 内的文字，返回基于整图坐标的结果。"""
        ox, oy = 0, 0
        target = bgr_img
        if roi is not None:
            rx, ry, rw, rh = [int(v) for v in roi]
            ox, oy = max(0, rx), max(0, ry)
            x2 = min(bgr_img.shape[1], rx + max(1, rw))
            y2 = min(bgr_img.shape[0], ry + max(1, rh))
            if ox >= x2 or oy >= y2:
                return []
            target = bgr_img[oy:y2, ox:x2]

        if target.size == 0:
            return []

        engine = self._ensure_engine()
        try:
            res = engine(target, use_cls=False)
        except TypeError:
            res = engine(target)

        # 新版返回 RapidOCROutput(txts, scores, boxes)
        if hasattr(res, "txts") and res.txts is not None:
            txts = list(res.txts)
            scores = list(res.scores) if res.scores is not None else [1.0] * len(txts)
            boxes = list(res.boxes) if res.boxes is not None else []
            out: list[OcrItem] = []
            for txt, sc, box in zip(txts, scores, boxes):
                pts = [(int(p[0]) + ox, int(p[1]) + oy) for p in box]
                if len(pts) < 4:
                    continue
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                cx = (min(xs) + max(xs)) // 2
                cy = (min(ys) + max(ys)) // 2
                out.append(OcrItem(str(txt), float(sc), pts, cx, cy))
            return out

        # 兼容旧版 [(box, text, score), ...]
        out = []
        for row in (res or []):
            try:
                box, txt, sc = row[0], row[1], row[2]
                pts = [(int(p[0]) + ox, int(p[1]) + oy) for p in box]
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                out.append(OcrItem(str(txt), float(sc), pts, (min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2))
            except Exception:
                continue
        return out

    @staticmethod
    def find_keyword(items: list[OcrItem], keyword: str) -> list[OcrItem]:
        kw = (keyword or "").strip()
        if not kw:
            return []
        return [it for it in items if kw in it.text]


OCR_SERVICE = OcrService()
