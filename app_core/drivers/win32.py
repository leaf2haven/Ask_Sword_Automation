"""Win32 窗口管理与坐标换算（纯 ctypes 调用系统 API，不读取目标进程任何内存）。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

user32 = ctypes.windll.user32

# 常量
SW_RESTORE = 9
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2


@dataclass(frozen=True)
class ClientRect:
    """窗口客户区在屏幕物理像素坐标系中的位置和大小。"""
    hwnd: int
    left: int
    top: int
    width: int
    height: int
    is_minimized: bool = False

    def to_mss(self) -> dict[str, int]:
        return {"left": self.left, "top": self.top, "width": self.width, "height": self.height}

    def contains_screen_point(self, sx: int, sy: int) -> bool:
        return (self.left <= sx < self.left + self.width) and (self.top <= sy < self.top + self.height)


def enable_dpi_awareness() -> str:
    """开启 PerMonitorV2 DPI 感知，保证截图物理像素与鼠标点击坐标 1:1 一致。返回当前模式描述。"""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = (HANDLE)-4
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            return "PerMonitorV2 (已开启 DPI 物理像素对齐)"
    except Exception:
        pass
    try:
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        if ctypes.windll.shcore.SetProcessDpiAwareness(2) == 0:
            return "PerMonitor (已开启 DPI 物理像素对齐)"
    except Exception:
        pass
    try:
        user32.SetProcessDPIAware()
        return "System DPI Aware"
    except Exception:
        return "未开启（可能存在缩放偏移）"


DPI_STATUS = enable_dpi_awareness()


def is_window(hwnd: int) -> bool:
    return bool(hwnd) and bool(user32.IsWindow(wintypes.HWND(hwnd)))


def get_window_title(hwnd: int) -> str:
    n = user32.GetWindowTextLengthW(wintypes.HWND(hwnd))
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(wintypes.HWND(hwnd), buf, n + 1)
    return buf.value


def get_class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(wintypes.HWND(hwnd), buf, 256)
    return buf.value


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
        ("ptMinPosition", _POINT), ("ptMaxPosition", _POINT), ("rcNormalPosition", _RECT),
    ]


def is_minimized(hwnd: int) -> bool:
    return bool(hwnd) and bool(user32.IsIconic(wintypes.HWND(hwnd)))


def restore_window_no_activate(hwnd: int) -> bool:
    """将最小化窗口恢复至桌面（不置顶、不抢前台焦点），使其能被 DWM 正常渲染。"""
    if not is_window(hwnd):
        return False
    # SW_SHOWNOACTIVATE = 4
    user32.ShowWindow(wintypes.HWND(hwnd), 4)
    return True


def get_client_rect(hwnd: int) -> ClientRect | None:
    if not is_window(hwnd):
        return None
    if is_minimized(hwnd):
        # 最小化窗口坐标位于 -32000，GetClientRect 返回 0；改用其正常恢复位置计算客户区尺寸
        wp = _WINDOWPLACEMENT()
        wp.length = ctypes.sizeof(_WINDOWPLACEMENT)
        if user32.GetWindowPlacement(wintypes.HWND(hwnd), ctypes.byref(wp)):
            w = max(1, wp.rcNormalPosition.right - wp.rcNormalPosition.left - 18)
            h = max(1, wp.rcNormalPosition.bottom - wp.rcNormalPosition.top - 47)
            return ClientRect(int(hwnd), wp.rcNormalPosition.left + 9, wp.rcNormalPosition.top + 38, w, h, True)
        return ClientRect(int(hwnd), 0, 0, 1280, 720, True)
    rc = wintypes.RECT()
    if not user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(rc)):
        return None
    pt = wintypes.POINT(0, 0)
    if not user32.ClientToScreen(wintypes.HWND(hwnd), ctypes.byref(pt)):
        return None
    w = max(1, rc.right - rc.left)
    h = max(1, rc.bottom - rc.top)
    return ClientRect(int(hwnd), int(pt.x), int(pt.y), int(w), int(h), False)


def list_visible_windows() -> list[dict]:
    """枚举可绑定的顶层窗口：包含被最小化的可见窗口（不过滤最小化尺寸退化），排除隐藏辅助窗口。"""
    results: list[dict] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = get_window_title(hwnd)
        if not title or title in ("Program Manager", "Windows 输入体验"):
            return True
        if "剑行助手" in title or "剑行录制器" in title:
            return True
        # 过滤极小系统悬浮窗（但未最小化的正常窗口才检查，最小化窗口一律保留）
        if not is_minimized(hwnd):
            rc = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rc))
            if (rc.right - rc.left) < 80 or (rc.bottom - rc.top) < 40:
                return True
        cr = get_client_rect(hwnd)
        if cr is None:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        results.append({
            "hwnd": int(hwnd),
            "title": title,
            "class_name": get_class_name(hwnd),
            "pid": int(pid.value),
            "width": cr.width,
            "height": cr.height,
            "left": cr.left,
            "top": cr.top,
            "minimized": is_minimized(hwnd),
        })
        return True

    cb = WNDENUMPROC(_cb)
    user32.EnumWindows(cb, 0)
    # 优先显示 Unity 游戏窗口与含关键词窗口，再按标题排序
    results.sort(key=lambda x: (
        0 if x["class_name"] == "UnityWndClass" else (1 if "问剑长生" in x["title"] else 2),
        1 if x["minimized"] else 0,
        x["title"].lower(),
    ))
    return results


def find_window_by_keyword(keyword: str) -> dict | None:
    """按标题关键词查找窗口，优先返回 UnityWndClass 游戏主窗口（避免命中启动器同名隐藏 Qt 窗口）。"""
    keyword = (keyword or "").strip()
    if not keyword:
        return None
    wins = list_visible_windows()
    exact = [w for w in wins if w["title"] == keyword]
    partial = [w for w in wins if keyword in w["title"]]
    for pool in (exact, partial):
        for prefer_unity in (True, False):
            for w in pool:
                if (w["class_name"] == "UnityWndClass") == prefer_unity:
                    return w
    return None


def find_game_window() -> dict | None:
    """专门查找游戏主窗口（优先 UnityWndClass）。"""
    w = find_window_by_keyword("问剑长生")
    if w is not None:
        return w
    # 兜底：任何可见的 UnityWndClass 窗口
    for win in list_visible_windows():
        if win["class_name"] == "UnityWndClass":
            return win
    return None


def activate_window(hwnd: int) -> bool:
    """将目标窗口恢复到前台（外部系统窗口管理调用）。"""
    if not is_window(hwnd):
        return False
    try:
        user32.ShowWindow(wintypes.HWND(hwnd), SW_RESTORE)
        if user32.IsIconic(wintypes.HWND(hwnd)):
            user32.ShowWindow(wintypes.HWND(hwnd), SW_RESTORE)
        # 模拟一次无害的 ALT 键释放以解除 Windows 前台锁定限制
        VK_MENU = 0x12
        KEYEVENTF_KEYUP = 0x0002
        user32.keybd_event(VK_MENU, 0, 0, 0)
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
        user32.SetForegroundWindow(wintypes.HWND(hwnd))
        return True
    except Exception:
        return False


def ensure_foreground_if_minimized(hwnd: int) -> bool:
    """若目标窗口被最小化则立即恢复并切到前台（供运行期间定时守护调用）；未最小化不打扰。"""
    if not hwnd or not is_window(hwnd):
        return False
    if is_minimized(hwnd):
        return activate_window(hwnd)
    return False
