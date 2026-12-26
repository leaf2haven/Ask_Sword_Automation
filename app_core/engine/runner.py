"""宏任务与批量执行器（纯 Python，不依赖 Qt）。

兼容旧宏所有步骤类型与 on_error 策略；新增：
- if_else 步骤：OCR 识别关键词（如 灭星舟/修炼/功法）或图像模板判定，命中走 then_steps，否则走 else_steps；
  分支内可放任意原子步骤，也可放 run_macro 步骤直接调用已保存的宏。
- run_macro 步骤：按名称只读调用另一个已保存宏执行（限制最大嵌套深度防止循环调用死循环）。
- run_batch：按用户指定的顺序批量顺序执行多个宏（支持每个宏重复次数、整体循环、宏间间隔）。
"""
from __future__ import annotations

import dataclasses
import random
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np

from ..config import LOG_DIR, template_path
from ..vision.matcher import find_best_in_client, imread_unicode, imwrite_unicode, match_template
from .models import MacroTask, Step, find_macro_by_name
from .recovery import RecoveryManager

MAX_NEST_DEPTH = 6


class MacroAbort(Exception):
    """用户触发停止（F9 或停止按钮）。"""


class StepFailed(Exception):
    """单步执行失败。"""


class TaskFatal(Exception):
    """不可恢复或按策略停止整个运行。"""


class _PolicyFailure(Exception):
    """携带失败位置与策略信号，交给顶层恢复循环处理。"""

    def __init__(self, pos: int, message: str, policy: str) -> None:
        super().__init__(message)
        self.pos = pos
        self.message = message
        self.policy = policy


def jitter_sleep_value(value: float, ratio: float) -> float:
    r = max(0.0, min(1.0, float(ratio)))
    if r <= 0 or value <= 0:
        return max(0.0, value)
    return max(0.03, value * (1.0 + random.uniform(-r, r)))


def split_keywords(text: str) -> list[str]:
    """把「灭星舟,修炼、功法」之类的输入拆成干净的关键词列表。"""
    parts = re.split(r"[,，、;；|\s]+", (text or "").strip())
    return [p.strip() for p in parts if p.strip()]


class MacroExecutor:
    def __init__(
        self,
        capture,
        mouse,
        log_fn,
        get_client_rect_fn,
        activate_fn,
        press_key_fn,
        ocr_fn=None,
        macro_loader=None,
    ) -> None:
        self.capture = capture
        self.mouse = mouse
        self.log = log_fn
        self.get_client_rect_fn = get_client_rect_fn
        self.activate_fn = activate_fn
        self.press_key_fn = press_key_fn
        self.ocr_fn = ocr_fn
        self.macro_loader = macro_loader or find_macro_by_name

        self._stop_event = threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()

        self.recovery = RecoveryManager(
            capture=capture,
            mouse=mouse,
            log_fn=log_fn,
            sleep_fn=self.interruptible_sleep,
            is_stopped_fn=self.is_stop_requested,
        )
        self.stats = {"steps_done": 0, "retries": 0, "started_at": 0.0}
        self.progress_info = {"macro_name": "", "step_index": 0, "total_steps": 0, "detail": ""}

    # ---------- 控制接口 ----------
    def request_stop(self) -> None:
        self._stop_event.set()
        self._pause_event.set()

    def reset_controls(self) -> None:
        self._stop_event.clear()
        self._pause_event.set()

    def toggle_pause(self) -> bool:
        if self._pause_event.is_set():
            self._pause_event.clear()
            self.log("WARN", "已暂停运行（按 F12 或点继续恢复）")
            return True
        self._pause_event.set()
        self.log("INFO", "已恢复运行")
        return False

    @property
    def is_paused(self) -> bool:
        return not self._pause_event.is_set()

    def is_stop_requested(self) -> bool:
        return self._stop_event.is_set()

    def _interval_sleep(self, step: Step, settings: dict, dry_run: bool) -> None:
        """步骤间点击/动作间隔：支持任务级 interval_scale 缩放（默认 1.0 保持原样），并应用抖动比例。"""
        scale = float(settings.get("interval_scale", 1.0) or 1.0)
        val = max(0.02, float(step.interval) * scale)
        self.interruptible_sleep(jitter_sleep_value(val, settings.get("jitter_ratio", 0.2)), dry_run=dry_run)

    def interruptible_sleep(self, seconds: float, dry_run: bool = False) -> None:
        if self._stop_event.is_set():
            raise MacroAbort()
        if seconds <= 0:
            return
        dur = min(seconds, 0.05) if dry_run else seconds
        deadline = time.monotonic() + dur
        while True:
            if self._stop_event.is_set():
                raise MacroAbort()
            while not self._pause_event.is_set():
                if self._stop_event.is_set():
                    raise MacroAbort()
                time.sleep(0.05)
            remain = deadline - time.monotonic()
            if remain <= 0:
                break
            time.sleep(min(0.05, remain))

    # ---------- 模板缓存 ----------
    _tmpl_cache: dict[str, np.ndarray] = {}

    def _load_template(self, name: str) -> np.ndarray:
        name = Path(name).name if name else ""
        if not name:
            raise StepFailed("未选择模板图片")
        if name in self._tmpl_cache:
            return self._tmpl_cache[name]
        p = template_path(name)
        if p is None:
            raise StepFailed(f"模板图片不存在于 templates/ 目录: {name}")
        try:
            img = imread_unicode(p)
        except Exception as e:
            raise StepFailed(f"模板读取失败 {name}: {e}") from e
        if len(self._tmpl_cache) > 64:
            self._tmpl_cache.clear()
        self._tmpl_cache[name] = img
        return img

    # ---------- 工具 ----------
    def _scaled_point(self, step: Step, cur_w: int, cur_h: int, settings: dict) -> tuple[int, int]:
        x, y = float(step.x), float(step.y)
        if settings.get("scale_with_window", True) and step.base_w > 0 and step.base_h > 0:
            x = x * cur_w / step.base_w
            y = y * cur_h / step.base_h
        return int(round(x)), int(round(y))

    def _grab(self, hwnd: int | None) -> tuple[np.ndarray, object]:
        if hwnd:
            return self.capture.grab_client(hwnd)
        return self.capture.grab_screen()

    def _run_ocr(self, img: np.ndarray, roi: tuple[int, int, int, int] | None = None) -> list:
        if self.ocr_fn is None:
            raise StepFailed("OCR 服务未配置，无法使用 OCR 识别")
        try:
            return self.ocr_fn(img, roi=roi)
        except TypeError:
            # 兼容只接收一个参数的自定义 ocr 回调
            if roi:
                x, y, w, h = roi
                return self.ocr_fn(img[y : y + h, x : x + w])
            return self.ocr_fn(img)

    # ---------- OCR / 图像条件判定（供 IF 条件与测试共用）----------
    @staticmethod
    def _ocr_item_center_box(it) -> tuple[tuple[int, int], tuple[int, int, int, int]]:
        """取单个 OCR 框的中心点与 (x,y,w,h) 外框，兼容自定义测试对象只有部分属性。"""
        box = getattr(it, "box", None)
        if box and len(box) >= 3:
            xs = [int(p[0]) for p in box]
            ys = [int(p[1]) for p in box]
            x1, x2, y1, y2 = min(xs), max(xs), min(ys), max(ys)
            return ((x1 + x2) // 2, (y1 + y2) // 2), (x1, y1, max(1, x2 - x1), max(1, y2 - y1))
        cx = int(getattr(it, "center_x", 0))
        cy = int(getattr(it, "center_y", 0))
        return (cx, cy), (cx - 20, cy - 10, 40, 20)

    def _find_kw_targets(self, items: list, kw: str) -> tuple[list[tuple[int, int]], list[tuple[int, int, int, int]]]:
        """找出一个关键词对应的命中框中心点与外框（支持跨框拼接，如「灭星」+「舟」）。"""
        kw_c = re.sub(r"\s+", "", kw)
        if not kw_c:
            return [], []
        direct = [it for it in items if kw_c in re.sub(r"\s+", "", getattr(it, "text", ""))]
        if direct:
            pairs = [self._ocr_item_center_box(it) for it in direct]
            return [p[0] for p in pairs], [p[1] for p in pairs]
        # 跨相邻框拼接匹配（最多合并 6 个框）
        for i in range(len(items)):
            merged = ""
            chosen = []
            for j in range(i, min(len(items), i + 6)):
                merged += re.sub(r"\s+", "", getattr(items[j], "text", ""))
                chosen.append(items[j])
                if kw_c in merged:
                    cb = [self._ocr_item_center_box(it)[1] for it in chosen]
                    x1 = min(b[0] for b in cb)
                    y1 = min(b[1] for b in cb)
                    x2 = max(b[0] + b[2] for b in cb)
                    y2 = max(b[1] + b[3] for b in cb)
                    return [((x1 + x2) // 2, (y1 + y2) // 2)], [(x1, y1, max(1, x2 - x1), max(1, y2 - y1))]
                if len(merged) >= len(kw_c) + 4 and kw_c not in merged:
                    break
        return [], []

    def _scan_ocr_once(self, hwnd, roi_t, keywords, match_all, collect_points: bool):
        """单轮 OCR 识别与命中判断，返回 (ok, 画面摘要, points, boxes)。"""
        img, _ = self._grab(hwnd)
        items = self._run_ocr(img, roi=roi_t)
        all_text_raw = " ".join(it.text for it in items)
        all_compact = re.sub(r"\s+", "", all_text_raw)
        summary = all_compact[:120] if all_compact else "（未识别到文字）"

        hits = []
        all_pts, all_boxes = [], []
        for kw in keywords:
            kw_c = re.sub(r"\s+", "", kw)
            pts, boxes = self._find_kw_targets(items, kw) if collect_points else ([], [])
            found = bool(pts) if collect_points else (any(kw_c in re.sub(r"\s+", "", it.text) for it in items) or (kw_c in all_compact))
            if found:
                hits.append(kw)
                all_pts.extend(pts)
                all_boxes.extend(boxes)
        ok = (len(hits) == len(keywords)) if match_all else (len(hits) > 0)
        # 去重并保序
        uniq_pts, uniq_boxes, seen = [], [], set()
        for p, b in zip(all_pts, all_boxes):
            key = (p[0] // 6, p[1] // 6)
            if key not in seen:
                seen.add(key)
                uniq_pts.append(p)
                uniq_boxes.append(b)
        return ok, summary, hits, uniq_pts, uniq_boxes

    def check_ocr_keywords(
        self,
        keywords: list[str],
        timeout_s: float = 3.0,
        roi: list | tuple | None = None,
        match_all: bool = False,
        hwnd: int | None = None,
        dry_run: bool = False,
    ) -> tuple[bool, str]:
        """在给定等待时间窗内轮询 OCR，返回 (是否满足条件, 识别到的说明文字)。"""
        if not keywords:
            return False, "未设置关键词"
        roi_t = None
        if roi and len(roi) == 4 and int(roi[2]) > 0 and int(roi[3]) > 0:
            roi_t = (int(roi[0]), int(roi[1]), int(roi[2]), int(roi[3]))

        deadline = time.monotonic() + max(0.1, timeout_s)
        last_summary = ""
        while True:
            self.interruptible_sleep(0)
            ok, last_summary, hits, _pts, _boxes = self._scan_ocr_once(hwnd, roi_t, keywords, match_all, False)
            if ok:
                return True, f"识别到关键词 {hits}（画面文字：{last_summary[:50]}）"
            if time.monotonic() >= deadline:
                return False, f"超时未识别到目标词（实际画面文字：{last_summary[:60]}）"
            self.interruptible_sleep(0.35, dry_run=dry_run)

    def check_image_template(
        self, template_name: str, threshold: float, timeout_s: float, hwnd: int | None = None, dry_run: bool = False
    ) -> tuple[bool, str]:
        tmpl = self._load_template(template_name)
        deadline = time.monotonic() + max(0.1, timeout_s)
        while True:
            self.interruptible_sleep(0)
            img, _ = self._grab(hwnd)
            found = match_template(img, tmpl, threshold=threshold, max_results=1)
            if found:
                cx, cy = found[0].center
                return True, f"识别到模板 [{template_name}]（分数 {found[0].score:.3f}，坐标 {cx},{cy}）"
            if time.monotonic() >= deadline:
                return False, f"超时未匹配到模板 [{template_name}]"
            self.interruptible_sleep(0.35, dry_run=dry_run)

    def evaluate_condition(self, step: Step, hwnd: int | None, dry_run: bool = False) -> tuple[bool, str]:
        ok, detail, _pts, _boxes = self.evaluate_condition_targets(step, hwnd, dry_run)
        return ok, detail

    def evaluate_condition_targets(
        self, step: Step, hwnd: int | None, dry_run: bool = False
    ) -> tuple[bool, str, list[tuple[int, int]], list[tuple[int, int, int, int]]]:
        """判定 IF 条件并额外返回命中目标中心点坐标与外框（客户区坐标），供自动点击与画布标注使用。"""
        max_targets = 20 if getattr(step, "cond_click_all", False) else 1
        if step.cond_type == "image":
            tmpl = self._load_template(step.template)
            deadline = time.monotonic() + max(0.1, step.timeout_s)
            while True:
                self.interruptible_sleep(0)
                img, _ = self._grab(hwnd)
                found = match_template(img, tmpl, threshold=step.threshold, max_results=max(10, max_targets))
                if found:
                    use = found[:max_targets]
                    pts = [m.center for m in use]
                    boxes = [(m.x, m.y, m.w, m.h) for m in use]
                    return True, f"识别到模板 [{step.template}]（分数 {found[0].score:.3f}，坐标 {pts[0][0]},{pts[0][1]}）", pts, boxes
                if time.monotonic() >= deadline:
                    return False, f"超时未匹配到模板 [{step.template}]", [], []
                self.interruptible_sleep(0.35, dry_run=dry_run)

        kws = split_keywords(step.cond_keyword)
        if not kws:
            return False, "未设置关键词", [], []
        roi_t = None
        if step.cond_roi and len(step.cond_roi) == 4 and int(step.cond_roi[2]) > 0 and int(step.cond_roi[3]) > 0:
            roi_t = (int(step.cond_roi[0]), int(step.cond_roi[1]), int(step.cond_roi[2]), int(step.cond_roi[3]))
        deadline = time.monotonic() + max(0.1, step.timeout_s)
        while True:
            self.interruptible_sleep(0)
            ok, summary, hits, pts, boxes = self._scan_ocr_once(hwnd, roi_t, kws, step.cond_match_all, True)
            if ok:
                use_pts = pts[:max_targets]
                use_boxes = boxes[:max_targets]
                return True, f"识别到关键词 {hits}（画面文字：{summary[:50]}）", use_pts, use_boxes
            if time.monotonic() >= deadline:
                return False, f"超时未识别到目标词（实际画面文字：{summary[:60]}）", [], []
            self.interruptible_sleep(0.35, dry_run=dry_run)

    def _auto_click_condition_points(
        self, points: list[tuple[int, int]], step: Step, hwnd: int | None, settings: dict, dry_run: bool
    ) -> None:
        """IF 命中后自动点击识别到的目标位置（dry_run 只打日志绝不调用鼠标）。"""
        if not points:
            self.log("WARN", "已开启「识别到后自动点击」，但本次未获取到目标坐标，未执行点击")
            return
        img, cr = self._grab(hwnd)
        if settings.get("auto_activate_window", True) and hwnd and not dry_run:
            self.activate_fn(hwnd)
        use_pts = points[:20] if getattr(step, "cond_click_all", False) else points[:1]
        ox = int(getattr(step, "cond_click_offset_x", 0) or 0)
        oy = int(getattr(step, "cond_click_offset_y", 0) or 0)
        for idx, (px, py) in enumerate(use_pts):
            tx, ty = int(px + ox), int(py + oy)
            if dry_run:
                self.log("INFO", f"[试运行] IF 命中自动点击目标中心 ({tx}, {ty})")
            else:
                self.mouse.click_screen(cr.left + tx, cr.top + ty)
                self.log("INFO", f"IF 命中已自动点击目标位置 ({tx}, {ty})" + (f"（第 {idx + 1}/{len(use_pts)} 个）" if len(use_pts) > 1 else ""))
            if idx < len(use_pts) - 1:
                self.interruptible_sleep(0.25, dry_run=dry_run)

    # ---------- 单步执行 ----------
    def _run_step(self, step: Step, hwnd: int | None, settings: dict, dry_run: bool, task: MacroTask, depth: int = 0) -> None:
        if hwnd and self.get_client_rect_fn(hwnd) is None:
            raise StepFailed("目标游戏窗口已关闭或句柄失效")

        if settings.get("auto_activate_window", True) and hwnd and not dry_run and step.type in ("click", "key"):
            self.activate_fn(hwnd)

        if step.type == "wait":
            if dry_run:
                self.log("INFO", f"[试运行] 将等待 {step.interval:.2f} 秒")
            else:
                self.log("INFO", f"等待 {step.interval:.2f} 秒")
            self.interruptible_sleep(step.interval, dry_run=dry_run)
            return

        if step.type == "key":
            if dry_run:
                self.log("INFO", f"[试运行] 将按下按键 {step.key_name.upper()}")
            else:
                self.press_key_fn(step.key_name)
            self._interval_sleep(step, settings, dry_run)
            return

        if step.type == "click":
            img, cr = self._grab(hwnd)
            expected_x, expected_y = self._scaled_point(step, cr.width, cr.height, settings)
            tx, ty = expected_x, expected_y

            if step.use_template and step.template:
                tmpl = self._load_template(step.template)
                deadline = time.monotonic() + step.timeout_s
                found = None
                while True:
                    self.interruptible_sleep(0)
                    found = find_best_in_client(img, tmpl, expected_x, expected_y, step.search_radius, step.threshold)
                    if found is not None or time.monotonic() >= deadline:
                        break
                    self.interruptible_sleep(0.3, dry_run=dry_run)
                    img, cr = self._grab(hwnd)
                    expected_x, expected_y = self._scaled_point(step, cr.width, cr.height, settings)
                if found is not None:
                    tx, ty = found.center
                    self.log("INFO", f"找图定位 [{step.template}] 分数={found.score:.3f} → ({tx},{ty})")
                elif step.require_template:
                    raise StepFailed(f"超时 {step.timeout_s:.1f}s 未找到模板 [{step.template}]（找不到不盲点）")
                else:
                    self.log("WARN", f"未找到模板 [{step.template}]，按原坐标 ({expected_x},{expected_y}) 点击")

            if dry_run:
                self.log("INFO", f"[试运行] 将点击客户区坐标 ({tx}, {ty})")
            else:
                self.mouse.click_screen(cr.left + tx, cr.top + ty)
                self.log("INFO", f"已执行鼠标点击 → 客户区 ({tx}, {ty})")
            self._interval_sleep(step, settings, dry_run)
            return

        if step.type == "verify":
            deadline = time.monotonic() + step.timeout_s
            last_msg = ""
            while True:
                self.interruptible_sleep(0)
                img, cr = self._grab(hwnd)
                if step.verify_mode == "ocr_text":
                    items = self._run_ocr(img)
                    kw = re.sub(r"\s+", "", step.target_text)
                    all_c = re.sub(r"\s+", "", "".join(it.text for it in items))
                    hit = [it for it in items if kw and kw in re.sub(r"\s+", "", it.text)]
                    if hit or (kw and kw in all_c):
                        self.log("INFO", f"OCR 校验通过：识别到「{step.target_text}」")
                        self._interval_sleep(step, settings, dry_run)
                        return
                    last_msg = f"OCR 未出现关键词「{step.target_text}」"
                else:
                    tmpl = self._load_template(step.template)
                    found = match_template(img, tmpl, threshold=step.threshold, max_results=1)
                    if found:
                        self.log("INFO", f"图像校验通过：[{step.template}] 分数={found[0].score:.3f}")
                        self._interval_sleep(step, settings, dry_run)
                        return
                    last_msg = f"未匹配到图像 [{step.template}]"
                if time.monotonic() >= deadline:
                    raise StepFailed(f"校验超时 ({step.timeout_s:.1f}s)：{last_msg}")
                self.interruptible_sleep(0.5, dry_run=dry_run)
            return

        if step.type == "if_else":
            if depth >= MAX_NEST_DEPTH:
                raise StepFailed(f"IF 条件嵌套层数超过最大限制 ({MAX_NEST_DEPTH})，已安全中止")
            cond_desc = f"OCR关键词[{step.cond_keyword}]" if step.cond_type == "ocr_text" else f"模板图[{step.template}]"
            depth_tag = f"[IF第{depth + 1}层] " if depth > 0 else ""
            self.log("INFO", f"{depth_tag}IF 条件判定：{cond_desc}（最长等待 {step.timeout_s:.1f}s）…")
            ok, detail, points, _boxes = self.evaluate_condition_targets(step, hwnd, dry_run)
            if ok:
                if step.cond_auto_click:
                    self.log("SUCCESS", f"{depth_tag}IF 条件成立（{detail}） → 先自动点击命中目标，再执行 IF 分支")
                    self._auto_click_condition_points(points, step, hwnd, settings, dry_run)
                else:
                    self.log("SUCCESS", f"{depth_tag}IF 条件成立（{detail}） → 执行 IF 分支")
                branch = step.then_steps
                branch_label = "IF 分支"
            else:
                self.log("WARN", f"{depth_tag}IF 条件不成立（{detail}） → 走 ELSE 分支")
                branch = step.else_steps
                branch_label = "ELSE 分支"

            if branch:
                self.log("INFO", f"{depth_tag}开始执行 {branch_label}（共 {len(branch)} 项子步骤）")
                # 嵌套分支内步骤失败抛回父步骤，由父步骤重试/策略接管，避免嵌套无限重试
                self._run_flat_steps(branch, hwnd, settings, dry_run, task, depth + 1, policy_override="raise")
                self.log("INFO", f"{depth_tag}{branch_label}执行完毕")
            else:
                self.log("INFO", f"{depth_tag}{branch_label}设为「不执行」（未配置内容），直接跳过")
            self._interval_sleep(step, settings, dry_run)
            return

        if step.type == "run_macro":
            target = self.macro_loader(step.macro_name)
            if target is None:
                raise StepFailed(f"找不到名为「{step.macro_name}」的已保存宏文件")
            if depth >= MAX_NEST_DEPTH:
                raise StepFailed(f"宏嵌套调用超过最大层数 ({MAX_NEST_DEPTH})，可能存在互相循环调用，已中止")
            enabled_sub = [s for s in target.steps if s.enabled]
            self.log("INFO", f"开始调用子宏「{target.name}」（{len(enabled_sub)} 步）")
            if not enabled_sub:
                self.log("WARN", f"子宏「{target.name}」内没有启用的步骤，跳过")
                return
            self._run_flat_steps(enabled_sub, hwnd, settings, dry_run, task, depth + 1, policy_override="raise")
            self.log("SUCCESS", f"子宏「{target.name}」调用完成")
            self._interval_sleep(step, settings, dry_run)
            return

        raise StepFailed(f"未知步骤类型: {step.type}")

    def _run_flat_steps(
        self, steps: list[Step], hwnd: int | None, settings: dict, dry_run: bool, task: MacroTask, depth: int,
        policy_override: str | None = None, start_pos: int = 0,
    ) -> None:
        task_start = self.stats.get("task_start_mono") or time.monotonic()
        for pos in range(start_pos, len(steps)):
            step = steps[pos]
            if not step.enabled:
                continue
            if task.max_duration_s > 0 and (time.monotonic() - task_start) > task.max_duration_s:
                raise StepFailed(f"超过任务设定的最大运行时长 {task.max_duration_s:.0f} 秒")

            self.progress_info.update({"step_index": pos + 1, "total_steps": len(steps), "detail": step.describe()[:60]})

            for stry in range(task.step_retries + 1):
                try:
                    self._run_step(step, hwnd, settings, dry_run, task, depth)
                    self.stats["steps_done"] += 1
                    break
                except MacroAbort:
                    raise
                except StepFailed as e:
                    self.stats["retries"] += 1
                    if stry < task.step_retries:
                        self.log("WARN", f"第 {pos + 1} 步失败（{e}），原地重试 {stry + 1}/{task.step_retries}")
                        self.interruptible_sleep(0.4, dry_run=dry_run)
                    else:
                        policy = policy_override or task.on_error
                        if policy == "ignore":
                            self.log("WARN", f"按策略跳过失败步骤：{e}")
                            break  # 进入下一步
                        if policy == "raise":
                            raise StepFailed(str(e)) from e
                        if policy == "stop":
                            raise TaskFatal(f"第 {pos + 1} 步失败，按策略停止：{e}") from e
                        raise _PolicyFailure(pos, str(e), policy) from e

    # ---------- 顶层任务运行（保留旧宏恢复策略）----------
    def _save_fail_screenshot(self, hwnd: int | None, task_name: str) -> None:
        try:
            img, _ = self._grab(hwnd)
            ts = datetime.now().strftime("%H%M%S_%f")[:11]
            safe = "".join(ch for ch in task_name if ch.isalnum() or ch in ("_", "-"))[:20]
            imwrite_unicode(LOG_DIR / f"fail_{safe}_{ts}.png", img)
        except Exception:
            pass

    def run_task(
        self, task: MacroTask, hwnd: int | None, settings: dict, dry_run: bool = False, skip_countdown: bool = False
    ) -> dict:
        enabled_steps = [s for s in task.steps if s.enabled]
        if not enabled_steps:
            self.log("WARN", f"宏「{task.name}」没有启用的步骤，已跳过")
            return {"name": task.name, "status": "skipped", "message": "无启用步骤"}

        self.progress_info["macro_name"] = task.name
        self.log("INFO", f"===== 开始执行宏「{task.name}」（共 {len(enabled_steps)} 步{'，试运行不点击' if dry_run else ''}） =====")
        if settings.get("auto_activate_window", True) and hwnd and not dry_run:
            self.activate_fn(hwnd)

        delay = min(task.start_delay_s, 0.3) if dry_run else task.start_delay_s
        if delay > 0 and not skip_countdown:
            self.interruptible_sleep(delay, dry_run=dry_run)

        max_attempts = task.max_task_retries + 1
        for attempt in range(max_attempts):
            self.stats["task_start_mono"] = time.monotonic()
            pos_start = 0
            local_popups_recovery = 0
            completed = False
            while True:
                try:
                    self._run_flat_steps(enabled_steps, hwnd, settings, dry_run, task, 0, start_pos=pos_start)
                    completed = True
                    break
                except MacroAbort:
                    raise
                except TaskFatal:
                    self._save_fail_screenshot(hwnd, task.name)
                    raise
                except _PolicyFailure as pf:
                    self._save_fail_screenshot(hwnd, task.name)
                    if pf.policy == "close_popups":
                        if local_popups_recovery >= task.max_task_retries:
                            raise TaskFatal(f"弹窗清理重试已达上限，任务终止：{pf.message}") from pf
                        local_popups_recovery += 1
                        self.log("WARN", f"清理兜底弹窗后重试当前步骤（第 {local_popups_recovery} 次）：{pf.message}")
                        self.recovery.try_close_popups(settings, hwnd, dry_run=dry_run)
                        pos_start = pf.pos
                        continue
                    # goto_main：跳出当前 while，由下一个 attempt 从头重跑
                    if attempt < max_attempts - 1:
                        self.log("WARN", f"回主界面后从头重试（第 {attempt + 1}/{task.max_task_retries} 次）：{pf.message}")
                        self.recovery.goto_main(settings, hwnd, dry_run=dry_run)
                        break
                    raise TaskFatal(f"回主界面重跑 {task.max_task_retries} 次后仍失败：{pf.message}") from pf
                except StepFailed as e:
                    self._save_fail_screenshot(hwnd, task.name)
                    raise TaskFatal(f"宏执行中止：{e}") from e

            if completed:
                self.log("SUCCESS", f"宏「{task.name}」执行完成")
                return {"name": task.name, "status": "success"}

        raise TaskFatal(f"宏「{task.name}」超过最大恢复次数仍未完成")

    def run_tasks(self, tasks: list[MacroTask], hwnd: int | None, settings: dict, dry_run: bool = False) -> dict:
        self.reset_controls()
        self.stats = {"steps_done": 0, "retries": 0, "started_at": time.time()}
        self._tmpl_cache.clear()
        summary = {"total": len(tasks), "success": 0, "failed": 0, "aborted": False}
        try:
            for task in tasks:
                self.interruptible_sleep(0)
                res = self.run_task(task, hwnd, settings, dry_run=dry_run)
                if res.get("status") == "success":
                    summary["success"] += 1
            self.log("SUCCESS", f"任务执行结束：成功 {summary['success']}/{summary['total']}")
        except MacroAbort:
            summary["aborted"] = True
            self.log("WARN", "用户触发急停，已立即终止全部鼠标动作")
        except TaskFatal as e:
            summary["failed"] += 1
            self.log("ERROR", f"运行终止：{e}")
        except Exception as e:
            summary["failed"] += 1
            self.log("ERROR", f"运行发生异常已安全停止：{e}")
        return summary

    def run_batch(
        self,
        items: list[dict],
        hwnd: int | None,
        settings: dict,
        dry_run: bool = False,
        loop_count: int = 1,
        between_delay_s: float = 1.0,
        continue_on_error: bool = True,
    ) -> dict:
        """按 items 列表给出的顺序批量顺序执行宏（兼容旧平铺队列接口）。

        items 每项结构：{"name": "宏名称", "repeat": 1, "enabled": True}
        """
        groups = [{"name": "默认队列", "enabled": True, "repeat": 1, "items": list(items or [])}]
        return self.run_groups(
            groups, hwnd, settings, dry_run=dry_run, loop_count=loop_count,
            between_delay_s=between_delay_s, continue_on_error=continue_on_error,
        )

    def run_groups(
        self,
        groups: list[dict],
        hwnd: int | None,
        settings: dict,
        dry_run: bool = False,
        loop_count: int = 1,
        between_delay_s: float = 1.0,
        continue_on_error: bool = True,
    ) -> dict:
        """按「分组 → 组内宏」两层结构批量执行。

        groups 每项：{"name": "组名", "enabled": True, "repeat": 1, "items": [{"name", "repeat", "enabled"}]}
        执行顺序：外层整体循环 loop_count 次；每轮内按分组顺序执行，每个组执行 group.repeat 轮，
        组内再按宏顺序执行，每个宏执行 item.repeat 次。
        """
        self.reset_controls()
        self.stats = {"steps_done": 0, "retries": 0, "started_at": time.time()}
        self._tmpl_cache.clear()

        active_groups: list[tuple[str, int, list[tuple[str, int]]]] = []
        for gi, g in enumerate(groups or []):
            if not isinstance(g, dict) or not g.get("enabled", True):
                continue
            g_items = []
            for it in g.get("items", []) or []:
                if not isinstance(it, dict) or not it.get("enabled", True):
                    continue
                nm = str(it.get("name", "")).strip()
                if not nm:
                    continue
                g_items.append((nm, max(1, int(it.get("repeat", 1) or 1))))
            if not g_items:
                continue
            gname = str(g.get("name") or f"第 {gi + 1} 组")
            active_groups.append((gname, max(1, int(g.get("repeat", 1) or 1)), g_items))

        # 展开为顺序执行清单：(组名, 组内轮次, 组总轮数, 宏名)
        schedule: list[tuple[str, int, int, str]] = []
        for gname, grep, g_items in active_groups:
            for gr in range(grep):
                for nm, irep in g_items:
                    for _ in range(irep):
                        schedule.append((gname, gr + 1, grep, nm))

        total_runs = len(schedule) * max(1, int(loop_count))
        done_ok, failed_cnt, executed = 0, 0, 0
        if not schedule:
            self.log("WARN", "分组队列中没有已启用且非空的宏，未开始执行")
            return {"done": 0, "failed": 0, "executed": 0}
        self.log("INFO", f"===== 开始分组批量执行：启用 {len(active_groups)} 个组，单轮展开 {len(schedule)} 次，整体循环 {max(1, int(loop_count))} 轮（共 {total_runs} 次） =====")

        try:
            for loop_idx in range(max(1, int(loop_count))):
                for seq_idx, (gname, gr_now, gr_total, name) in enumerate(schedule):
                    if self.is_stop_requested():
                        raise MacroAbort()
                    executed += 1
                    self.progress_info.update({
                        "batch_pos": seq_idx + 1, "batch_total": len(schedule), "loop_idx": loop_idx + 1,
                        "group_name": gname, "group_round": gr_now, "group_rounds": gr_total,
                    })
                    task = self.macro_loader(name)
                    if task is None:
                        failed_cnt += 1
                        msg = f"组「{gname}」第 {seq_idx + 1} 项：未找到宏「{name}」，跳过"
                        if continue_on_error:
                            self.log("ERROR", msg)
                            continue
                        raise TaskFatal(msg)
                    gr_txt = f"组内第 {gr_now}/{gr_total} 轮 · " if gr_total > 1 else ""
                    self.log("INFO", f"—— 组「{gname}」{gr_txt}进度 [{seq_idx + 1}/{len(schedule)}]（总循环第 {loop_idx + 1} 轮）：执行「{name}」 ——")
                    try:
                        res = self.run_task(task, hwnd, settings, dry_run=dry_run, skip_countdown=True)
                        if res.get("status") == "success":
                            done_ok += 1
                        else:
                            self.log("INFO", f"宏「{name}」已跳过（无启用步骤）")
                    except MacroAbort:
                        raise
                    except TaskFatal as e:
                        failed_cnt += 1
                        self.log("ERROR", f"宏「{name}」执行失败：{e}")
                        if not continue_on_error:
                            raise
                    except RuntimeError as e:
                        # 截图黑屏/窗口句柄切换等运行时异常：按「失败后继续下一个」策略处理，不中断整批队列
                        failed_cnt += 1
                        self.log("ERROR", f"宏「{name}」运行异常（截图或窗口状态异常）：{e}")
                        if not continue_on_error:
                            raise TaskFatal(f"宏「{name}」运行异常，按设置停止：{e}") from e
                    if between_delay_s > 0 and executed < total_runs:
                        self.interruptible_sleep(between_delay_s, dry_run=dry_run)
            self.log("SUCCESS" if failed_cnt == 0 else "WARN", f"批量执行结束：成功 {done_ok} 次，失败 {failed_cnt} 次，共调度 {executed} 次")
        except MacroAbort:
            self.log("WARN", "批量执行被用户急停（F9）立即中止")
        except TaskFatal as e:
            self.log("ERROR", f"批量执行中止：{e}")
        except Exception as e:
            failed_cnt += 1
            self.log("ERROR", f"批量执行发生异常已安全停止：{e}")
        return {"done": done_ok, "failed": failed_cnt, "executed": executed}
