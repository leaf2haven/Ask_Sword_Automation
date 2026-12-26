"""指定窗口独立截图驱动。

核心原则（严格满足用户要求）：
1. 绑定具体窗口时，通过 Win32 PrintWindow(PW_RENDERFULLCONTENT) 让【该窗口自身】渲染到独立内存位图，
   不截取屏幕合成区域像素，因此任何叠压在它上面的其他窗口内容都【绝不会混入】画面。
2. 返回图像严格裁为【纯客户区】（扣除系统标题栏和外边框），与客户区坐标 1:1 对应。
3. 窗口最小化时 Windows 停止渲染画面，因此用 SW_SHOWNOACTIVATE 恢复窗口至桌面后台
   （不置顶、不抢键盘鼠标焦点，可被其他窗口盖住），恢复后再抓取该窗口自身画面。
4. 若目标窗口暂时无法渲染出有效画面，明确报错提示，绝不退化为截取屏幕上叠加的其他窗口画面。
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

import numpy as np

from .win32 import ClientRect, get_client_rect, is_minimized, is_window, restore_window_no_activate, user32

gdi32 = ctypes.windll.gdi32

PW_RENDERFULLCONTENT = 0x00000002
DIB_RGB_COLORS = 0
BI_RGB = 0


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def _print_window_bgr(hwnd: int, width: int, height: int, flag: int = PW_RENDERFULLCONTENT) -> np.ndarray | None:
    """把指定窗口完整外框渲染到内存 DC 并取出 BGR 数组。全程释放 GDI 句柄，防止句柄泄漏。"""
    hdc_screen = user32.GetDC(0)
    if not hdc_screen:
        return None
    hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
    if not hdc_mem:
        user32.ReleaseDC(0, hdc_screen)
        return None
    hbm = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
    if not hbm:
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(0, hdc_screen)
        return None

    old_obj = gdi32.SelectObject(hdc_mem, hbm)
    try:
        ok = user32.PrintWindow(wintypes.HWND(hwnd), hdc_mem, flag)
        if not ok:
            return None
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # 负数表示自顶向下排列
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB

        buf = np.zeros((height, width, 4), dtype=np.uint8)
        lines = gdi32.GetDIBits(
            hdc_mem, hbm, 0, height, buf.ctypes.data_as(ctypes.c_void_p), ctypes.byref(bmi), DIB_RGB_COLORS
        )
        if lines != height:
            return None
        return buf[:, :, :3].copy()
    finally:
        gdi32.SelectObject(hdc_mem, old_obj)
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(0, hdc_screen)


class ScreenCapture:
    """窗口画面采集器：grab_client(hwnd) 仅返回指定窗口自身客户区画面，不包含叠加窗口。"""

    def __init__(self) -> None:
        # 记录最近一次 grab_client 是否因最小化而自动恢复窗口（供 UI 提示）
        self.last_restored_from_min = False

    def grab_client(
        self, hwnd: int, restore_minimized: bool = True
    ) -> tuple[np.ndarray, ClientRect]:
        self.last_restored_from_min = False
        if not is_window(hwnd):
            raise RuntimeError("指定的目标窗口句柄无效或窗口已关闭")

        # 最小化窗口被 Windows 停止渲染，先以「不抢焦点、不置前」方式恢复
        if is_minimized(hwnd):
            if not restore_minimized:
                raise RuntimeError("目标窗口处于最小化状态（最小化时系统不渲染画面），无法直接截取")
            restore_window_no_activate(hwnd)
            self.last_restored_from_min = True
            time.sleep(0.5)  # 给 DWM 留出窗口恢复与重绘时间

        last_err = "窗口未返回画面"
        for attempt in range(3):
            if not is_window(hwnd):
                raise RuntimeError("目标窗口在抓取过程中被关闭")
            if is_minimized(hwnd):
                restore_window_no_activate(hwnd)
                time.sleep(0.3)
                continue

            wr = wintypes.RECT()
            if not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(wr)):
                last_err = "无法读取窗口外框尺寸"
                break
            ow = int(wr.right - wr.left)
            oh = int(wr.bottom - wr.top)

            cr = wintypes.RECT()
            if not user32.GetClientRect(wintypes.HWND(hwnd), ctypes.byref(cr)):
                last_err = "无法读取客户区尺寸"
                break
            cw = max(1, int(cr.right - cr.left))
            ch = max(1, int(cr.bottom - cr.top))

            pt = wintypes.POINT(0, 0)
            user32.ClientToScreen(wintypes.HWND(hwnd), ctypes.byref(pt))
            dx = int(pt.x - wr.left)
            dy = int(pt.y - wr.top)

            if ow < cw or oh < ch:
                last_err = f"窗口正在调整尺寸 ({ow}×{oh})，请稍后重试"
                time.sleep(0.3)
                continue

            bgr_full = _print_window_bgr(hwnd, ow, oh, PW_RENDERFULLCONTENT)
            if bgr_full is not None:
                # 严格裁切到客户区范围，丢弃窗口标题栏与边框
                x1 = max(0, dx)
                y1 = max(0, dy)
                x2 = min(ow, x1 + cw)
                y2 = min(oh, y1 + ch)
                client_img = bgr_full[y1:y2, x1:x2]
                # 校验图像有效：不是全黑未渲染位图
                if client_img.shape[:2] == (y2 - y1, x2 - x1) and float(client_img.mean()) > 2.0:
                    info = ClientRect(int(hwnd), int(pt.x), int(pt.y), int(x2 - x1), int(y2 - y1), False)
                    return client_img.copy(), info
                last_err = "PrintWindow 返回黑屏（窗口可能尚未完成重绘）"
            else:
                last_err = "PrintWindow 调用失败"
            time.sleep(0.35)

        raise RuntimeError(
            f"无法获取指定窗口（句柄 {hwnd}）的独立画面：{last_err}。"
            "（本程序只获取该窗口自身像素，不会用屏幕上叠加的其他窗口画面替代）"
        )

    def grab_screen(self) -> tuple[np.ndarray, ClientRect]:
        """仅当用户在界面显式选择「全屏测试模式」时使用（普通模式绝不调用）。"""
        left = 0
        top = 0
        w = int(user32.GetSystemMetrics(0))
        h = int(user32.GetSystemMetrics(1))
        import mss

        sct = mss.mss()
        shot = sct.grab({"left": left, "top": top, "width": w, "height": h})
        arr = np.asarray(shot, dtype=np.uint8)
        bgr = arr[:, :, :3].copy()
        cr = ClientRect(0, left, top, w, h, False)
        return bgr, cr
