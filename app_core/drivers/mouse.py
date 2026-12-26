"""鼠标键盘模拟驱动：仅通过系统标准 SendInput 事件与 SetCursorPos 发送输入。

不使用第三方鼠标驱动、不注入输入到指定进程句柄、不读取任何内存。
"""
from __future__ import annotations

import ctypes
import math
import random
import time
from ctypes import wintypes

user32 = ctypes.windll.user32

# Win32 常量
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
KEYEVENTF_KEYUP = 0x0002

VK_MAP: dict[str, int] = {
    "esc": 0x1B,
    "enter": 0x0D,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("union", _INPUTUNION)]


def _send_mouse(flags: int) -> None:
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.union.mi = MOUSEINPUT(0, 0, 0, flags, 0, 0)
    sent = user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))
    if sent != 1:
        raise RuntimeError("SendInput 发送鼠标事件失败")


def _send_key(vk: int) -> None:
    down = INPUT()
    down.type = INPUT_KEYBOARD
    down.union.ki = KEYBDINPUT(vk, 0, 0, 0, 0)
    up = INPUT()
    up.type = INPUT_KEYBOARD
    up.union.ki = KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, 0)
    arr = (INPUT * 2)(down, up)
    user32.SendInput(2, arr, ctypes.sizeof(INPUT))


class HumanMouse:
    """拟人化鼠标：贝塞尔曲线轨迹、落点微抖动、随机按下保持时长。

    abort_check：可选可调用对象，返回 True 时立即中止后续移动/点击（用于 F9/停止按钮即时生效）。
    """

    def __init__(self, move_duration: float = 0.18, hold_ms: int = 60, jitter_px: int = 2, abort_check=None) -> None:
        self.move_duration = float(move_duration)
        self.hold_ms = int(hold_ms)
        self.jitter_px = int(jitter_px)
        self.abort_check = abort_check

    def _abort_if_requested(self) -> None:
        if callable(self.abort_check) and self.abort_check():
            from ..engine.runner import MacroAbort

            raise MacroAbort()

    def position(self) -> tuple[int, int]:
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)

    def move_to(self, x: float, y: float, duration: float | None = None) -> None:
        self._abort_if_requested()
        dur = self.move_duration if duration is None else duration
        tx, ty = int(round(x)), int(round(y))
        sx, sy = self.position()
        if dur <= 0.02 or math.hypot(tx - sx, ty - sy) < 2:
            user32.SetCursorPos(tx, ty)
            return

        # 控制点添加轻微弧度偏移，避免机械直线瞬移
        dist = math.hypot(tx - sx, ty - sy)
        offset = min(dist * 0.2, 60.0) * random.uniform(-1, 1)
        cx = (sx + tx) / 2.0
        cy = (sy + ty) / 2.0 + offset

        steps = max(10, int(dur * 90))
        for i in range(1, steps + 1):
            self._abort_if_requested()
            t = i / steps
            # ease-out 缓动 + 二次贝塞尔插值
            t_eased = 1 - (1 - t) ** 1.5
            px = (1 - t_eased) ** 2 * sx + 2 * (1 - t_eased) * t_eased * cx + t_eased ** 2 * tx
            py = (1 - t_eased) ** 2 * sy + 2 * (1 - t_eased) * t_eased * cy + t_eased ** 2 * ty
            user32.SetCursorPos(int(round(px)), int(round(py)))
            time.sleep(dur / steps)
        self._abort_if_requested()
        user32.SetCursorPos(tx, ty)

    def click_screen(self, sx: int, sy: int, jitter_px: int | None = None) -> tuple[int, int]:
        self._abort_if_requested()
        j = self.jitter_px if jitter_px is None else jitter_px
        rx = int(sx) + (random.randint(-j, j) if j > 0 else 0)
        ry = int(sy) + (random.randint(-j, j) if j > 0 else 0)
        self.move_to(rx, ry)
        # 移动结束后、按下鼠标前再次检查停止标志，保证按下停止后绝不再点出这一击
        self._abort_if_requested()
        _send_mouse(MOUSEEVENTF_LEFTDOWN)
        try:
            hold = max(20, self.hold_ms) + random.uniform(-15, 15)
            deadline = time.monotonic() + max(0.02, hold / 1000.0)
            while True:
                remain = deadline - time.monotonic()
                if remain <= 0:
                    break
                time.sleep(min(0.02, remain))
                # 按住期间若收到停止，立即松开按键退出（finally 保底释放）
                self._abort_if_requested()
        finally:
            _send_mouse(MOUSEEVENTF_LEFTUP)
        return rx, ry

    def drag_path(self, points: list[tuple[float, float]], speed_px_s: float = 2400.0) -> None:
        """按住左键沿折线路径连续滑动：相邻点之间按约 12px 步长插值，绝不跳步瞬移。

        全程检查急停标志；无论正常结束还是被停止中断，finally 都保证松开鼠标左键。
        """
        if not points or len(points) < 2:
            return
        self._abort_if_requested()
        x0, y0 = int(round(points[0][0])), int(round(points[0][1]))
        self.move_to(x0, y0, duration=min(0.16, max(0.05, self.move_duration)))
        self._abort_if_requested()
        _send_mouse(MOUSEEVENTF_LEFTDOWN)
        try:
            for (x1, y1), (x2, y2) in zip(points, points[1:]):
                self._abort_if_requested()
                ix1, iy1, ix2, iy2 = int(round(x1)), int(round(y1)), int(round(x2)), int(round(y2))
                dist = math.hypot(ix2 - ix1, iy2 - iy1)
                n = max(1, int(dist / 12.0))
                dt = max(0.001, dist / max(200.0, float(speed_px_s)) / n)
                for i in range(1, n + 1):
                    if i % 4 == 1:
                        self._abort_if_requested()
                    px = int(round(ix1 + (ix2 - ix1) * i / n))
                    py = int(round(iy1 + (iy2 - iy1) * i / n))
                    user32.SetCursorPos(px, py)
                    time.sleep(dt)
        finally:
            _send_mouse(MOUSEEVENTF_LEFTUP)

    def press_key(self, key_name: str) -> None:
        name = (key_name or "esc").lower().strip()
        vk = VK_MAP.get(name)
        if vk is None:
            raise ValueError(f"不支持的按键名称: {key_name}（支持 esc/enter/tab/space/backspace）")
        _send_key(vk)
