"""PySide6 通用工具：BGR 图像转 QPixmap、后台一次性任务线程、卡片容器。"""
from __future__ import annotations

from typing import Callable

import cv2
import numpy as np
from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import QFrame, QVBoxLayout


def bgr_to_qpixmap(bgr: np.ndarray) -> QPixmap:
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    img = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()
    return QPixmap.fromImage(img)


class FunctionThread(QThread):
    """在后台线程执行任意函数，完成后通过信号把结果交回 GUI 线程（避免界面卡死）。"""

    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn: Callable[[], object], parent=None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:
        try:
            result = self._fn()
            self.done.emit(result)
        except Exception as e:
            self.failed.emit(str(e))


class Card(QFrame):
    """统一圆角卡片容器。"""

    def __init__(self, parent=None, alt: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(14, 12, 14, 12)
        self.layout_.setSpacing(10)


class MacroRunnerThread(QThread):
    """后台执行线程：支持批量顺序执行队列（batch 模式）。"""

    finished_summary = Signal(dict)

    def __init__(self, batch_items, hwnd, settings, capture, dry_run: bool = False,
                 loop_count: int = 1, between_delay_s: float = 1.0, continue_on_error: bool = True,
                 groups: list | None = None, builtin_key: str | None = None, params_override: dict | None = None) -> None:
        super().__init__(None)
        from ..drivers.mouse import HumanMouse
        from ..engine.models import find_macro_by_name
        from ..engine.runner import MacroExecutor
        from ..logger import LOG_BUS
        from ..vision.ocr import OCR_SERVICE
        from ..drivers.win32 import activate_window, get_client_rect

        self._items = batch_items
        self._groups = groups
        self._builtin_key = builtin_key
        self._hwnd = hwnd
        self._settings = dict(settings)
        # 单任务参数覆盖（鼠标移动时长、按住时长、抖动、间隔倍率等）
        if params_override:
            for k in ("move_duration", "hold_ms", "click_jitter_px", "jitter_ratio", "interval_scale"):
                if k in params_override and params_override[k] is not None:
                    self._settings[k] = params_override[k]
        self._settings["task_params"] = dict(params_override or {})
        self._dry_run = dry_run
        self._loop_count = loop_count
        self._between_delay = between_delay_s
        self._continue_on_error = continue_on_error

        mouse = HumanMouse(
            move_duration=self._settings.get("move_duration", 0.18),
            hold_ms=self._settings.get("hold_ms", 60),
            jitter_px=self._settings.get("click_jitter_px", 2),
        )
        self.executor = MacroExecutor(
            capture=capture,
            mouse=mouse,
            log_fn=LOG_BUS.log,
            get_client_rect_fn=get_client_rect,
            activate_fn=activate_window,
            press_key_fn=mouse.press_key,
            ocr_fn=lambda img, roi=None: OCR_SERVICE.recognize(img, roi=roi),
            macro_loader=find_macro_by_name,
        )
        # 鼠标轨迹移动过程中也实时响应 F9 / 停止按钮
        mouse.abort_check = self.executor.is_stop_requested

    def run(self) -> None:
        if self._builtin_key is not None:
            import traceback

            from ..engine.builtin_tasks import run_builtin_task
            from ..engine.runner import MacroAbort

            try:
                summary = run_builtin_task(
                    self._builtin_key, self.executor, self._hwnd, self._settings, dry_run=self._dry_run
                )
            except MacroAbort:
                LOG_BUS.log("WARN", "内置任务已被用户手动停止（F9 / 停止按钮）")
                summary = {"done": 0, "failed": 0, "executed": 0, "aborted": True}
            except Exception as e:
                LOG_BUS.log("ERROR", f"内置任务执行失败：{e}\n{traceback.format_exc(limit=8)}")
                summary = {"done": 0, "failed": 1, "executed": 1}
            self.finished_summary.emit(summary)
            return

        if self._groups is not None:
            summary = self.executor.run_groups(
                self._groups, self._hwnd, self._settings, dry_run=self._dry_run,
                loop_count=self._loop_count, between_delay_s=self._between_delay,
                continue_on_error=self._continue_on_error,
            )
        else:
            summary = self.executor.run_batch(
                self._items, self._hwnd, self._settings, dry_run=self._dry_run,
                loop_count=self._loop_count, between_delay_s=self._between_delay,
                continue_on_error=self._continue_on_error,
            )
        self.finished_summary.emit(summary)
