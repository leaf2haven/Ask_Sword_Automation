"""自绘预览画布：支持内置十字光标拖动、连续打点、矩形框选模板、匹配结果画框标注。

所有鼠标位置都实时换算为“目标客户区像素坐标”，与窗口在屏幕上的位置解耦。
"""
from __future__ import annotations

import time

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from .qt_utils import bgr_to_qpixmap


class PreviewCanvas(QWidget):
    crosshairChanged = Signal(float, float)            # 十字光标位置（客户区坐标）
    rapidClicked = Signal(float, float, float)         # 连续打点 (x, y, 距上次点击间隔秒)
    regionSelected = Signal(int, int, int, int)        # 框选完成 (x, y, w, h)
    hoverMoved = Signal(int, int)                      # 悬停客户区坐标

    def __init__(self, parent=None, min_height: int = 280) -> None:
        super().__init__(parent)
        self.setMinimumHeight(min_height)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        self.mode = "point"  # point / rapid / roi
        self._frame_bgr: np.ndarray | None = None
        self._pixmap: QPixmap | None = None
        self._scaled: QPixmap | None = None
        self._geom = (0.0, 0.0, 1.0, 1.0, 1.0)  # ox, oy, disp_w, disp_h, scale

        self.crosshair: tuple[float, float] | None = None
        self._drag_cross = False
        self._roi_start: tuple[float, float] | None = None
        self._roi_cur: tuple[float, float] | None = None

        self.overlays: list[dict] = []  # [{rect:(x,y,w,h), color:(r,g,b), label:str, thick:int}]
        self._last_rapid_t: float | None = None

    # ---------- 数据接口 ----------
    def set_frame(self, bgr: np.ndarray | None) -> None:
        self._frame_bgr = bgr
        self._pixmap = bgr_to_qpixmap(bgr) if bgr is not None and bgr.size > 0 else None
        self._rebuild_scaled()
        self.update()

    def set_mode(self, mode: str) -> None:
        self.mode = mode
        self._roi_start = None
        self._roi_cur = None
        self._last_rapid_t = None
        if mode == "point" and self.crosshair is None:
            w, h = self.frame_size
            self.crosshair = (w / 2, h / 2)
        self.update()

    def set_crosshair(self, x: float, y: float) -> None:
        self.crosshair = (float(x), float(y))
        self.update()

    def clear_overlays(self) -> None:
        self.overlays = []
        self.update()

    @property
    def frame_bgr(self) -> np.ndarray | None:
        return self._frame_bgr

    @property
    def frame_size(self) -> tuple[int, int]:
        if self._frame_bgr is not None:
            h, w = self._frame_bgr.shape[:2]
            return w, h
        return (1725, 1008)

    # ---------- 坐标换算 ----------
    def _rebuild_scaled(self) -> None:
        if self._pixmap is None:
            self._scaled = None
            return
        avail_w = max(50, self.width() - 12)
        avail_h = max(50, self.height() - 12)
        pw, ph = self._pixmap.width(), self._pixmap.height()
        scale = min(avail_w / pw, avail_h / ph)
        dw, dh = max(1, int(pw * scale)), max(1, int(ph * scale))
        ox = (self.width() - dw) / 2.0
        oy = (self.height() - dh) / 2.0
        self._geom = (ox, oy, dw, dh, scale)
        self._scaled = self._pixmap.scaled(
            dw, dh, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
        )

    def _to_client(self, pos: QPointF) -> tuple[float, float]:
        ox, oy, dw, dh, scale = self._geom
        cx = (pos.x() - ox) / scale
        cy = (pos.y() - oy) / scale
        fw, fh = self.frame_size
        return max(0.0, min(fw - 1.0, cx)), max(0.0, min(fh - 1.0, cy))

    def _to_widget(self, cx: float, cy: float) -> QPointF:
        ox, oy, dw, dh, scale = self._geom
        return QPointF(ox + cx * scale, oy + cy * scale)

    # ---------- Qt 事件 ----------
    def resizeEvent(self, event) -> None:
        self._rebuild_scaled()
        super().resizeEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        cx, cy = self._to_client(event.position())
        if self.mode == "point":
            self._drag_cross = True
            self.crosshair = (cx, cy)
            self.crosshairChanged.emit(cx, cy)
            self.update()
        elif self.mode == "rapid":
            now = time.monotonic()
            dt = now - self._last_rapid_t if self._last_rapid_t is not None else -1.0
            self._last_rapid_t = now
            self.crosshair = (cx, cy)
            self.rapidClicked.emit(cx, cy, dt)
            self.update()
        elif self.mode == "roi":
            self._roi_start = (cx, cy)
            self._roi_cur = (cx, cy)
            self.update()

    def mouseMoveEvent(self, event) -> None:
        cx, cy = self._to_client(event.position())
        self.hoverMoved.emit(int(cx), int(cy))
        if self._drag_cross and self.mode == "point":
            self.crosshair = (cx, cy)
            self.crosshairChanged.emit(cx, cy)
            self.update()
        elif self._roi_start is not None and self.mode == "roi":
            self._roi_cur = (cx, cy)
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.mode == "point" and self._drag_cross:
            self._drag_cross = False
            if self.crosshair is not None:
                self.crosshairChanged.emit(*self.crosshair)
            self.update()
        elif self.mode == "roi" and self._roi_start is not None and self._roi_cur is not None:
            x1, y1 = self._roi_start
            x2, y2 = self._roi_cur
            self._roi_start = None
            self._roi_cur = None
            x = int(min(x1, x2))
            y = int(min(y1, y2))
            w = int(abs(x2 - x1))
            h = int(abs(y2 - y1))
            self.update()
            if w >= 6 and h >= 6:
                self.regionSelected.emit(x, y, w, h)

    # ---------- 绘制 ----------
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#0d1526"))

        if self._scaled is None:
            p.setPen(QColor("#94a3b8"))
            p.setFont(QFont("Microsoft YaHei", 11))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "暂无画面\n请点击左下角「绑定游戏」后点「刷新画面」")
            p.end()
            return

        self._rebuild_scaled() if False else None  # 仅在尺寸或图像变化时重建缩放图
        ox, oy, dw, dh, scale = self._geom
        p.drawPixmap(int(ox), int(oy), self._scaled)
        p.setPen(QPen(QColor("#334155"), 1))
        p.drawRect(QRectF(ox, oy, dw, dh))

        # 绘制覆盖框（找图结果、OCR 区域等）
        for ov in self.overlays:
            rx, ry, rw, rh = ov.get("rect", (0, 0, 0, 0))
            r, g, b = ov.get("color", (34, 197, 94))
            thick = ov.get("thick", 2)
            top_left = self._to_widget(rx, ry)
            bot_right = self._to_widget(rx + rw, ry + rh)
            qr = QRectF(top_left.x(), top_left.y(), bot_right.x() - top_left.x(), bot_right.y() - top_left.y())
            p.setPen(QPen(QColor(r, g, b), thick))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(qr)
            label = ov.get("label", "")
            if label:
                p.setFont(QFont("Microsoft YaHei", 9, QFont.Weight.Bold))
                fm = p.fontMetrics()
                tw = fm.horizontalAdvance(label) + 10
                chip_y = qr.top() - 22 if qr.top() > oy + 24 else qr.bottom() + 2
                chip = QRectF(qr.left(), chip_y, tw, 20)
                p.fillRect(chip, QColor(15, 23, 42, 215))
                p.setPen(QColor(r, g, b))
                p.drawText(chip.adjusted(5, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)

        # 绘制矩形框选草稿
        if self._roi_start is not None and self._roi_cur is not None:
            a = self._to_widget(*self._roi_start)
            b = self._to_widget(*self._roi_cur)
            qr = QRectF(a.x(), a.y(), b.x() - a.x(), b.y() - a.y()).normalized()
            p.setPen(QPen(QColor(56, 189, 248), 2, Qt.PenStyle.DashLine))
            p.setBrush(QColor(56, 189, 248, 45))
            p.drawRect(qr)
            p.setPen(QColor("#38bdf8"))
            p.drawText(qr.bottomLeft() + QPointF(0, 15), f"{int(abs(self._roi_cur[0]-self._roi_start[0]))}×{int(abs(self._roi_cur[1]-self._roi_start[1]))}")

        # 绘制内置十字光标（琥珀色高对比）
        if self.crosshair is not None:
            c = self._to_widget(*self.crosshair)
            p.setPen(QPen(QColor(15, 23, 42, 180), 4))
            p.drawLine(c + QPointF(-24, 0), c + QPointF(24, 0))
            p.drawLine(c + QPointF(0, -24), c + QPointF(0, 24))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(c, 12, 12)
            pen = QPen(QColor(245, 158, 11), 2)
            p.setPen(pen)
            p.drawLine(c + QPointF(-24, 0), c + QPointF(24, 0))
            p.drawLine(c + QPointF(0, -24), c + QPointF(0, 24))
            p.drawEllipse(c, 12, 12)
            p.setBrush(QColor(245, 158, 11))
            p.drawEllipse(c, 3, 3)

            cx, cy = int(self.crosshair[0]), int(self.crosshair[1])
            label = f"内置光标 ({cx}, {cy})"
            p.setFont(QFont("Microsoft YaHei", 9, QFont.Weight.Bold))
            tw = p.fontMetrics().horizontalAdvance(label) + 12
            chip = QRectF(c.x() - tw / 2, max(oy + 4, c.y() - 46), tw, 22)
            p.setBrush(QColor(15, 23, 42, 220))
            p.setPen(QPen(QColor(245, 158, 11), 1))
            p.drawRoundedRect(chip, 4, 4)
            p.setPen(QColor(245, 158, 11))
            p.drawText(chip, Qt.AlignmentFlag.AlignCenter, label)

        p.end()
