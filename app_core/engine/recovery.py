"""异常恢复器：清理兜底弹窗、回主界面。所有动作均有界、可中断、绝不盲点未知按钮。"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..config import template_path
from ..vision.matcher import imread_unicode, match_template


class RecoveryManager:
    def __init__(self, capture, mouse, log_fn, sleep_fn, is_stopped_fn) -> None:
        self.capture = capture
        self.mouse = mouse
        self.log = log_fn
        self.sleep = sleep_fn  # 可中断睡眠函数 fn(seconds, dry_run=False)
        self.is_stopped = is_stopped_fn

    def try_close_popups(self, settings: dict, hwnd: int | None, dry_run: bool = False) -> int:
        """尝试匹配用户配置的“安全关闭/确定”模板。每轮最多点击一次并重新截图，避免旧坐标误点。"""
        names = settings.get("popup_close_templates", []) or []
        if not names:
            return 0
        templates: list[tuple[str, np.ndarray]] = []
        for name in names:
            p = template_path(name)
            if p is not None:
                try:
                    templates.append((name, imread_unicode(p)))
                except Exception as e:
                    self.log("WARN", f"加载兜底关闭模板失败 {name}: {e}")
        if not templates:
            return 0

        clicked = 0
        for _ in range(3):
            if self.is_stopped():
                break
            try:
                if hwnd:
                    img, cr = self.capture.grab_client(hwnd)
                else:
                    img, cr = self.capture.grab_screen()
            except Exception:
                break

            best = None
            best_name = ""
            for name, tmpl in templates:
                found = match_template(img, tmpl, threshold=0.88, max_results=1)
                if found and (best is None or found[0].score > best.score):
                    best = found[0]
                    best_name = name
            if best is None:
                break
            cx, cy = best.center
            self.log("INFO", f"兜底弹窗处理：命中模板 {best_name} (分数 {best.score:.3f})，{'模拟' if dry_run else ''}点击 ({cx},{cy})")
            if not dry_run:
                self.mouse.click_screen(cr.left + cx, cr.top + cy)
            clicked += 1
            self.sleep(0.6, dry_run=dry_run)
        return clicked

    def goto_main(self, settings: dict, hwnd: int | None, dry_run: bool = False) -> bool:
        """先清理一次兜底弹窗，再按配置的锚点方式回到主界面。"""
        self.log("WARN", "执行异常恢复：尝试回到主界面…")
        self.try_close_popups(settings, hwnd, dry_run=dry_run)

        mode = settings.get("main_anchor_type", "coord")
        if mode == "none":
            self.log("INFO", "回主界面方式设为不执行，仅完成弹窗清理")
            return True

        if hwnd:
            _, cr = self.capture.grab_client(hwnd)
        else:
            _, cr = self.capture.grab_screen()

        if mode == "template":
            tname = settings.get("main_anchor_template", "")
            p = template_path(tname) if tname else None
            if p is not None:
                try:
                    tmpl = imread_unicode(p)
                except Exception:
                    tmpl = None
                if tmpl is not None:
                    for _ in range(4):
                        if self.is_stopped():
                            return False
                        img, cr = self.capture.grab_client(hwnd) if hwnd else self.capture.grab_screen()
                        found = match_template(img, tmpl, threshold=0.85, max_results=1)
                        if found:
                            cx, cy = found.center
                            self.log("INFO", f"命中回主界面模板 {tname} (分数 {found[0].score:.3f})")
                            if not dry_run:
                                self.mouse.click_screen(cr.left + cx, cr.top + cy)
                            self.sleep(1.0, dry_run=dry_run)
                            return True
                        self.sleep(0.5, dry_run=dry_run)
                    self.log("WARN", "未找到回主界面锚点模板，尝试备用坐标")

        # 坐标方式（或模板找不到时的兜底）
        bw = float(settings.get("main_anchor_base_w", 0) or 0)
        bh = float(settings.get("main_anchor_base_h", 0) or 0)
        mx = float(settings.get("main_anchor_x", 0))
        my = float(settings.get("main_anchor_y", 0))
        if settings.get("scale_with_window", True) and bw > 0 and bh > 0:
            mx = mx * cr.width / bw
            my = my * cr.height / bh
        cx, cy = int(round(mx)), int(round(my))
        self.log("INFO", f"点击回主界面锚点坐标 客户区({cx},{cy})")
        if not dry_run:
            self.mouse.click_screen(cr.left + cx, cr.top + cy)
        self.sleep(1.0, dry_run=dry_run)
        return True
