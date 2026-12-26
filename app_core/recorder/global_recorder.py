"""全局真实鼠标点击录制器（基于 pynput 低级监听，仅记录屏幕点击坐标与时刻，不读取窗口内部）。"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from ..config import TEMPLATE_DIR
from ..drivers.capture import ScreenCapture
from ..drivers.win32 import get_client_rect
from ..engine.models import Step
from ..vision.matcher import crop_with_margin, imwrite_unicode


@dataclass
class _RawClick:
    x: int
    y: int
    t: float
    patch: object  # BGR ndarray or None


class GlobalMouseRecorder:
    """录制用户在目标窗口客户区内点击的左键位置；自动过滤落在窗口外的点击（如误点桌面/任务栏）。"""

    def __init__(self, hwnd: int, capture: ScreenCapture, save_anchors: bool = True) -> None:
        self.hwnd = hwnd
        self.capture = capture
        self.save_anchors = save_anchors
        self._clicks: list[_RawClick] = []
        self._listener = None
        self._lock = threading.Lock()
        self._recording = False

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._clicks)

    def start(self) -> None:
        if self._recording:
            return
        from pynput import mouse

        self._recording = True
        self._clicks.clear()

        def _on_click(x, y, button, pressed):
            if not pressed or button != mouse.Button.left or not self._recording:
                return
            try:
                cr = get_client_rect(self.hwnd)
                if cr is None or not cr.contains_screen_point(x, y):
                    return  # 点在目标窗口外，忽略（防止把停止按钮/桌面点击录进去）
                lx, ly = int(x - cr.left), int(y - cr.top)
                patch = None
                if self.save_anchors:
                    try:
                        full, _ = self.capture.grab_client(self.hwnd)
                        patch = crop_with_margin(full, lx, ly, half_w=48, half_h=30)
                    except Exception:
                        patch = None
                with self._lock:
                    self._clicks.append(_RawClick(lx, ly, time.monotonic(), patch))
            except Exception:
                # 回调线程绝不允许异常导致监听中断
                return

        self._listener = mouse.Listener(on_click=_on_click)
        self._listener.daemon = True
        self._listener.start()

    def stop_and_build_steps(self, base_interval: float = 0.8) -> list[Step]:
        self._recording = False
        if self._listener is not None:
            try:
                self._listener.stop()
            except Exception:
                pass
            self._listener = None

        cr = get_client_rect(self.hwnd)
        bw, bh = (cr.width, cr.height) if cr else (0, 0)

        with self._lock:
            raw = list(self._clicks)
            self._clicks.clear()

        steps: list[Step] = []
        ts_tag = time.strftime("%H%M%S")
        for i, rc in enumerate(raw):
            step = Step(
                type="click",
                x=rc.x,
                y=rc.y,
                base_w=bw,
                base_h=bh,
                interval=base_interval,
            )
            # 保存该点击瞬间周围的小图作为找图锚点（默认启用“纠偏但允许坐标兜底”，避免锚点被背景干扰导致卡死）
            if self.save_anchors and rc.patch is not None and rc.patch.size > 0:
                fname = f"rec_{ts_tag}_{i + 1:02d}.png"
                try:
                    imwrite_unicode(TEMPLATE_DIR / fname, rc.patch)
                    step.template = fname
                    step.use_template = True
                    step.require_template = False
                    step.search_radius = 120
                except Exception:
                    pass

            # 根据真实点击间隔还原节奏：小于 2.5s 的间隔直接作为点击后延迟；长间隔拆成独立 wait 步骤便于修改
            gap = None
            if i + 1 < len(raw):
                gap = max(0.15, raw[i + 1].t - rc.t - 0.15)
            if gap is not None:
                if gap <= 2.5:
                    step.interval = round(gap, 2)
                else:
                    step.interval = 2.5
                    steps.append(step)
                    steps.append(Step(type="wait", interval=round(gap - 2.5, 2), base_w=bw, base_h=bh))
                    continue
            steps.append(step)
        return steps
