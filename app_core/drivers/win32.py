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


# ---------- 游戏窗口防遮挡自动归位（物理像素） ----------
class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _raw_win32_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """直接走原生 GetWindowRect 读取外框矩形（物理像素）；句柄不存在或已销毁时返回 None。"""
    try:
        fn = user32.GetWindowRect
        fn.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        fn.restype = wintypes.BOOL
        rc = wintypes.RECT()
        if not fn(wintypes.HWND(int(hwnd)), ctypes.byref(rc)):
            return None
        if rc.right - rc.left < 50 or rc.bottom - rc.top < 40:
            return None
        return (int(rc.left), int(rc.top), int(rc.right), int(rc.bottom))
    except Exception:
        return None


def get_monitor_work_area(hwnd: int) -> tuple[int, int, int, int] | None:
    """返回窗口所在显示器的工作区（已扣除任务栏，物理像素）：(left, top, right, bottom)。"""
    try:
        u = user32
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.MonitorFromWindow.restype = wintypes.HMONITOR
        u.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.c_void_p]
        u.GetMonitorInfoW.restype = wintypes.BOOL
        mon = u.MonitorFromWindow(wintypes.HWND(int(hwnd)), 2)  # MONITOR_DEFAULTTONEAREST
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not u.GetMonitorInfoW(mon, ctypes.byref(mi)):
            return None
        return (int(mi.rcWork.left), int(mi.rcWork.top), int(mi.rcWork.right), int(mi.rcWork.bottom))
    except Exception:
        return None


def client_fully_in_workarea(cr: ClientRect, wa: tuple[int, int, int, int], tol: int = 6) -> bool:
    """客户区（真正发生鼠标点击的区域）是否完整落在显示器工作区内。"""
    return (
        cr.left >= wa[0] - tol
        and cr.top >= wa[1] - tol
        and cr.left + cr.width <= wa[2] + tol
        and cr.top + cr.height <= wa[3] + tol
    )


def _calc_target_outer_pos(left: int, top: int, right: int, bottom: int, wa: tuple[int, int, int, int]) -> tuple[int, int]:
    """计算让外框尽量完整落入工作区的目标外框左上角坐标（保持窗口尺寸不变）。"""
    ow, oh = right - left, bottom - top
    avail_w, avail_h = wa[2] - wa[0], wa[3] - wa[1]
    tx = max(wa[0], min(left, wa[2] - ow)) if ow <= avail_w else wa[0]
    ty = max(wa[1], min(top, wa[3] - oh)) if oh <= avail_h else wa[1]
    return int(tx), int(ty)


def _mouse_drag_window_title_slowly(
    hwnd: int,
    grab_x: int,
    grab_y: int,
    end_x: int,
    end_y: int,
    move_steps: int = 36,
    step_sleep_s: float = 0.03,
) -> None:
    """慢速、平滑地用鼠标左键按住标题栏把窗口拖到目标位置（对性能较差、响应慢的设备更稳）。"""
    import time

    u = user32
    u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    u.SetCursorPos.restype = wintypes.BOOL
    u.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_ulong, ctypes.c_void_p]
    u.mouse_event.restype = None

    # 先把光标平滑移到标题栏抓取点（避免瞬移吓到用户或触发其它悬停逻辑）
    class _PT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    u.GetCursorPos.argtypes = [ctypes.POINTER(_PT)]
    cur_pt = _PT()
    u.GetCursorPos(ctypes.byref(cur_pt))
    sx0, sy0 = int(cur_pt.x), int(cur_pt.y)
    for i in range(1, 13):
        t = i / 12.0
        u.SetCursorPos(int(round(sx0 + (grab_x - sx0) * t)), int(round(sy0 + (grab_y - sy0) * t)))
        time.sleep(0.02)
    time.sleep(0.10)

    u.mouse_event(0x0002, 0, 0, 0, None)  # MOUSEEVENTF_LEFTDOWN
    try:
        time.sleep(0.15)
        for i in range(1, move_steps + 1):
            s = i / float(move_steps)
            ease = s * s * (3.0 - 2.0 * s)  # smoothstep 缓入缓出，拖动更丝滑
            px = int(round(grab_x + (end_x - grab_x) * ease))
            py = int(round(grab_y + (end_y - grab_y) * ease))
            u.SetCursorPos(px, py)
            time.sleep(step_sleep_s)
            # 每 8 步多歇一小会，给低性能电脑上的窗口移动循环留出处理时间
            if i % 8 == 0:
                time.sleep(0.05)
        time.sleep(0.2)
    finally:
        u.mouse_event(0x0004, 0, 0, 0, None)  # MOUSEEVENTF_LEFTUP（确保任何情况下都松开左键）
    time.sleep(0.45)


def ensure_game_window_visible(
    hwnd: int,
    log_fn=None,
    use_maximize_trick: bool = True,
    use_drag_fallback: bool = True,
) -> bool:
    """确保游戏窗口客户区完整落在显示器工作区内（不被屏幕边缘/任务栏截断遮挡），防止点击落空。

    流程：
    1. 已在工作区内 → 立即返回，不做任何操作；
    2. 优先使用「最大化→自动还原/顶边对齐」技巧（实测游戏收到 SW_MAXIMIZE 后会自动跳到顶边对齐的竖向适配位置）；
    3. 若技巧后仍被遮挡，则用鼠标按住标题栏**慢速分步拖动**到工作区内（最多 3 次重试）；
    4. 若窗口物理尺寸大于屏幕工作区导致永远无法完全放入，则兜底把客户区左上角对齐到工作区左上角并告警。
    """
    import time

    def _log(level: str, msg: str) -> None:
        if callable(log_fn):
            try:
                log_fn(level, msg)
            except TypeError:
                try:
                    log_fn(msg)
                except Exception:
                    pass
            except Exception:
                pass

    try:
        if not hwnd or not is_window(hwnd):
            return False
        # 原生 API 校验窗口真实存在且可见（离线测试中的虚拟句柄会在这里安全返回 False，不触碰真实鼠标）
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        if not user32.IsWindowVisible(wintypes.HWND(int(hwnd))):
            return False

        if is_minimized(hwnd):
            restore_window_no_activate(hwnd)
            time.sleep(0.4)

        cr = get_client_rect(hwnd)
        wa = get_monitor_work_area(hwnd)
        if cr is None or wa is None or cr.is_minimized:
            return False
        if client_fully_in_workarea(cr, wa):
            return True

        _log(
            "WARN",
            f"检测到游戏窗口部分超出屏幕/被遮挡（客户区 {cr.left},{cr.top} 至 {cr.left + cr.width},{cr.top + cr.height}，"
            f"屏幕工作区 {wa}），点击被遮挡区域将无效，开始自动归位…",
        )

        # 1) 最大化按钮小技巧（等价于点右上角最大化按钮触发游戏内自适应顶边对齐）
        if use_maximize_trick:
            try:
                u = user32
                u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
                u.ShowWindow.restype = wintypes.BOOL
                u.IsZoomed.argtypes = [wintypes.HWND]
                u.IsZoomed.restype = wintypes.BOOL
                u.ShowWindow(wintypes.HWND(int(hwnd)), 3)  # SW_MAXIMIZE
                time.sleep(0.55)
                if u.IsZoomed(wintypes.HWND(int(hwnd))):
                    # 若某版本真的进入最大化状态，再发一次还原让窗口回到顶边对齐的正常尺寸
                    u.ShowWindow(wintypes.HWND(int(hwnd)), 9)  # SW_RESTORE
                    time.sleep(0.5)
                cr2 = get_client_rect(hwnd)
                wa2 = get_monitor_work_area(hwnd) or wa
                if cr2 is not None and not cr2.is_minimized and client_fully_in_workarea(cr2, wa2):
                    _log("SUCCESS", f"已通过最大化自适应技巧将游戏窗口归位（客户区左上角 {cr2.left},{cr2.top}，完整无遮挡）")
                    return True
            except Exception:
                pass

        # 2) 鼠标慢速拖动标题栏兜底
        if use_drag_fallback:
            u = user32
            u.SetWindowPos.argtypes = [
                wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, wintypes.UINT,
            ]
            u.SetWindowPos.restype = wintypes.BOOL
            for attempt in range(1, 4):
                cr_cur = get_client_rect(hwnd)
                outer = _raw_win32_window_rect(hwnd)
                wa = get_monitor_work_area(hwnd) or wa
                if cr_cur is None or outer is None:
                    break
                if client_fully_in_workarea(cr_cur, wa):
                    _log("SUCCESS", f"游戏窗口已归位到屏幕可见区内（客户区 {cr_cur.left},{cr_cur.top}，第 {attempt} 次拖动后确认）")
                    return True
                l, t, r, b = outer
                ow, oh = r - l, b - t
                target_ol, target_ot = _calc_target_outer_pos(l, t, r, b, wa)

                # 标题栏抓取点：偏左避开图标和右侧最小化/最大化/关闭按钮，纵向位于标题栏中部
                title_h_px = max(16, min(50, cr_cur.top - t))
                grab_x = int(l + min(280, max(70, ow * 0.22)))
                grab_y = int(t + max(10, title_h_px // 2))

                # 若标题栏当前在屏幕工作区外（窗口被拖得只剩边缘在屏幕里），先用 SetWindowPos 把标题栏移进工作区再抓
                if not (wa[0] + 20 <= grab_x <= wa[2] - 20 and wa[1] + 5 <= grab_y <= wa[3] - 20):
                    pre_l = int(wa[0] + 40)
                    pre_t = int(wa[1] + 4)
                    u.SetWindowPos(wintypes.HWND(int(hwnd)), None, pre_l, pre_t, 0, 0, 0x0001 | 0x0004 | 0x0010)
                    time.sleep(0.45)
                    outer = _raw_win32_window_rect(hwnd) or (pre_l, pre_t, pre_l + ow, pre_t + oh)
                    cr_cur = get_client_rect(hwnd) or cr_cur
                    l, t, r, b = outer
                    target_ol, target_ot = _calc_target_outer_pos(l, t, r, b, wa)
                    title_h_px = max(16, min(50, cr_cur.top - t))
                    grab_x = int(l + min(280, max(70, ow * 0.22)))
                    grab_y = int(t + max(10, title_h_px // 2))

                end_x = int(grab_x + (target_ol - l))
                end_y = int(grab_y + (target_ot - t))
                # 光标终点也不超出工作区边界，保证 Windows 拖拽追踪完整
                end_x = max(wa[0] + 10, min(end_x, wa[2] - 10))
                end_y = max(wa[1] + 5, min(end_y, wa[3] - 5))

                _log("INFO", f"最大化技巧后仍有遮挡，改用鼠标慢速拖动窗口标题栏归位（第 {attempt}/3 次，位移 → ({target_ol},{target_ot})）…")
                _mouse_drag_window_title_slowly(hwnd, grab_x, grab_y, end_x, end_y)

            cr_after = get_client_rect(hwnd)
            wa_after = get_monitor_work_area(hwnd) or wa
            if cr_after is not None and client_fully_in_workarea(cr_after, wa_after):
                _log("SUCCESS", f"游戏窗口已通过慢速拖动归位（客户区 {cr_after.left},{cr_after.top}，完整无遮挡）")
                return True

        # 3) 极端兜底：窗口本身比屏幕工作区还大时，SetWindowPos 把客户区左上角对齐工作区左上角，最大化保留可见点击区
        cr_end = get_client_rect(hwnd)
        wa_end = get_monitor_work_area(hwnd) or wa
        if cr_end is not None and wa_end is not None and not client_fully_in_workarea(cr_end, wa_end):
            outer_end = _raw_win32_window_rect(hwnd)
            dx_border = (cr_end.left - outer_end[0]) if outer_end else 9
            dy_title = (cr_end.top - outer_end[1]) if outer_end else 38
            user32.SetWindowPos.argtypes = [
                wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                ctypes.c_int, ctypes.c_int, wintypes.UINT,
            ]
            user32.SetWindowPos(
                wintypes.HWND(int(hwnd)), None,
                int(wa_end[0] + max(0, dx_border)), int(wa_end[1] + max(0, dy_title)), 0, 0,
                0x0001 | 0x0004 | 0x0010,
            )
            time.sleep(0.3)
            cr_final = get_client_rect(hwnd)
            if cr_final is not None and client_fully_in_workarea(cr_final, wa_end):
                _log("SUCCESS", f"游戏窗口已对齐到屏幕工作区左上角（客户区 {cr_final.left},{cr_final.top}）")
                return True
            _log("WARN", "游戏窗口尺寸大于当前显示器工作区，已尽量对齐左上角，部分边缘仍在屏幕外（建议调小游戏窗口或缩放比例）")
            return False
        return True
    except Exception as e:
        try:
            _log("WARN", f"游戏窗口自动归位过程中出现异常已忽略：{type(e).__name__}")
        except Exception:
            pass
        return False
