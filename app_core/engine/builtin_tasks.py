"""内置固定日常任务（纯 Python，仅外部截图 + OCR/模板匹配 + 模拟鼠标键盘）。

安全红线遵守：
- 绝不读取/写入游戏进程内存，绝不注入；
- 所有点击都通过 HumanMouse（模拟鼠标）发送，所有画面来自窗口独立截图 PrintWindow；
- 所有等待走 MacroExecutor.interruptible_sleep，且所有关键节点（截图/OCR/点击/循环入口）主动检查停止标志，
  F9 / 停止按钮触发后绝不继续点鼠标；
- dry_run=True 时只打日志与识别，绝不点击真实鼠标。

识别模板目录：templates/reference/灭星舟/识别模板/（中文命名，统一集中管理）。
"""
from __future__ import annotations

import re
import time
from contextlib import contextmanager
from pathlib import Path

import cv2
import numpy as np

from ..config import TEMPLATE_DIR
from ..vision.matcher import imread_unicode, match_template

# 内置固定任务注册表（后续开放洞府/宗门时把 implemented 改为 True 并注册执行函数即可）
MXZ_SUBTASKS = [
    {
        "key": "mxz_daqian",
        "name": "大千古界",
        "desc": "探索等阶挂机收益 + 快速探索（按实际剩余次数与道具情况自动完成）",
        "implemented": True,
    },
    {
        "key": "mxz_tianmo",
        "name": "天魔入侵 · 魔窟觅宝",
        "desc": "检查并勾选「跳过动画」→ 寻觅领取奖励直到剩余次数为 0（不点变灰按钮）",
        "implemented": True,
    },
    {
        "key": "mxz_idle",
        "name": "挂机收益领取（红袋 / 底蕴 / 储物袋）",
        "desc": "邪域、魔念深渊、星墟古地上方红袋 + 底部底蕴、储物袋黄圆浮标（修炼不动）",
        "implemented": True,
    },
]

BUILTIN_TASKS = [
    {
        "key": "mxz_daily",
        "name": "灭星舟 · 每日任务",
        "desc": "大功能总开关控制下方全部小任务；也可展开后单独勾选要执行的小任务",
        "implemented": True,
        "subtasks": MXZ_SUBTASKS,
    },
    {
        "key": "df_daily",
        "name": "洞府 · 每日必做",
        "desc": "内置固定任务（暂未开放，支持展开子任务列表）",
        "implemented": False,
        "subtasks": [],
    },
    {
        "key": "zm_daily",
        "name": "宗门 · 每日必做",
        "desc": "内置固定任务（暂未开放，支持展开子任务列表）",
        "implemented": False,
        "subtasks": [],
    },
]

# 同时登记子任务键，供 MainWindow 队列、灯色、参数读取统一按 builtin_key 调度
BUILTIN_MAP = {b["key"]: b for b in BUILTIN_TASKS}
for _parent_key, _subs in (("mxz_daily", MXZ_SUBTASKS),):
    for _sub in _subs:
        BUILTIN_MAP[_sub["key"]] = {
            **_sub,
            "name": f"灭星舟 · {_sub['name']}",
            "short_name": _sub["name"],
            "parent": _parent_key,
        }
BUILTIN_SUB_KEYS = tuple(s["key"] for s in MXZ_SUBTASKS)
MXZ_PARENT_KEY = "mxz_daily"

MXZ_TEMPLATE_DIR = TEMPLATE_DIR / "reference" / "灭星舟" / "识别模板"

# 参考客户区尺寸（灭星舟参考截图原图 1724×970）
REF_W, REF_H = 1724, 970


class BuiltinTaskError(Exception):
    """内置任务遇到无法继续的步骤异常。"""


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text or "")


class MxzDailyRunner:
    """灭星舟板块每日挂机收益一键任务。"""

    def __init__(self, executor, template_dir: Path | None = None, ocr_fn=None) -> None:
        self.executor = executor
        self.capture = executor.capture
        self.mouse = executor.mouse
        self.ocr_fn = ocr_fn or executor.ocr_fn
        self.log = executor.log
        self.template_dir = Path(template_dir or MXZ_TEMPLATE_DIR)
        self._tpl_cache: dict[str, np.ndarray] = {}
        self._last_cr = None
        self._dry_run = False
        self._interval_scale: float = 1.0      # 内置等待时间缩放倍率（任务参数面板可调）
        self._post_click_sleep: float = 0.35   # 每次点击后的固定间隔秒数（任务参数面板可调）
        self._user_ocr_roi_ref: tuple[int, int, int, int] | None = None  # 参考分辨率 1724x970 下的自定义 OCR 区域
        self._roi_fallback_logged: bool = False
        self._task_key: str = "mxz_daily"
        self._perf = {"ocr_s": 0.0, "sleep_s": 0.0, "grab_s": 0.0, "ocr_n": 0}  # 累计计时器（供步骤耗时构成拆解）
        # 统一跳过/关闭弹窗点：窗口左下角返回小图标位置（竖条内部，避开竖条外灰色区域；登录公告黑底此处也有效）
        self._blank_pt_ref = (640, 922)
        # 收益详情弹窗（探索收益/深渊收益等）实测关闭点：弹窗面板下缘下方空白位
        self._reward_close_pt_ref = (862, 885)

    # ---------- 基础工具与急停控制 ----------
    def _check_stop(self) -> None:
        """每次关键动作前检查停止标志；已停止时立即抛 MacroAbort 中止整个任务。"""
        checker = getattr(self.executor, "is_stop_requested", None)
        if callable(checker) and checker():
            from .runner import MacroAbort

            raise MacroAbort()

    def _sx_sy(self, cr) -> tuple[float, float]:
        return cr.width / REF_W, cr.height / REF_H

    def _ref_to_client(self, x: float, y: float, cr) -> tuple[int, int]:
        sx, sy = self._sx_sy(cr)
        return int(round(x * sx)), int(round(y * sy))

    def _scale_roi(self, roi: tuple[int, int, int, int] | None, cr) -> tuple[int, int, int, int] | None:
        if roi is None:
            return None
        sx, sy = self._sx_sy(cr)
        return (int(roi[0] * sx), int(roi[1] * sy), max(1, int(roi[2] * sx)), max(1, int(roi[3] * sy)))

    def _sleep(self, seconds: float, dry_run: bool = False, scale: bool = True) -> None:
        self._check_stop()
        if scale and seconds > 0.2 and self._interval_scale != 1.0:
            seconds = max(0.1, seconds * self._interval_scale)
        t0 = time.perf_counter()
        self.executor.interruptible_sleep(seconds, dry_run=dry_run)
        self._perf["sleep_s"] += time.perf_counter() - t0
        self._check_stop()

    def _grab(self, hwnd: int | None):
        self._check_stop()
        t0 = time.perf_counter()
        if hwnd:
            img, cr = self.capture.grab_client(hwnd)
        else:
            img, cr = self.capture.grab_screen()
        self._perf["grab_s"] += time.perf_counter() - t0
        self._check_stop()
        self._last_cr = cr
        return img, cr

    # ---------- 步骤耗时统计与条件轮询 ----------
    @contextmanager
    def _measure(self, label: str):
        """测量一段步骤的总耗时，并拆解其中 OCR、固定等待、截图、其余动作的耗时占比。"""
        self._check_stop()
        t0 = time.perf_counter()
        s0 = dict(self._perf)
        status = "完成"
        try:
            yield
        except BaseException as e:
            from .runner import MacroAbort
            status = "已停止" if isinstance(e, MacroAbort) else "异常中断"
            raise
        finally:
            dur = time.perf_counter() - t0
            ocr = max(0.0, self._perf["ocr_s"] - s0["ocr_s"])
            slp = max(0.0, self._perf["sleep_s"] - s0["sleep_s"])
            grab = max(0.0, self._perf["grab_s"] - s0["grab_s"])
            other = max(0.0, dur - ocr - slp - grab)
            try:
                from ..logger import LOG_BUS
                LOG_BUS.publish_event(
                    {
                        "type": "step_end",
                        "task_key": self._task_key,
                        "label": label,
                        "dur": round(dur, 3),
                        "ocr_s": round(ocr, 3),
                        "sleep_s": round(slp, 3),
                        "grab_s": round(grab, 3),
                        "other_s": round(other, 3),
                        "status": status,
                    },
                    file_line=f"【步骤耗时】[{self._task_key}] {label}：总 {dur:.2f}s（OCR {ocr:.2f}s / 等待 {slp:.2f}s / 截图 {grab:.2f}s / 其他 {other:.2f}s）{status}",
                )
            except Exception:
                pass

    def _run_timed(self, label: str, fn, *args, **kwargs):
        with self._measure(label):
            return fn(*args, **kwargs)

    def _poll_until(self, hwnd, pred, timeout: float, dry_run: bool, interval: float = 0.25) -> bool:
        """条件满足立即返回（替代固定睡满 1.6s 再确认）：每 interval 秒截图检查一次目标特征是否出现。"""
        deadline = time.monotonic() + timeout
        first = True
        while True:
            self._check_stop()
            if not first:
                self._sleep(min(interval, max(0.03, deadline - time.monotonic())), dry_run=dry_run, scale=False)
            first = False
            img, cr = self._grab(hwnd)
            if pred(img, cr):
                return True
            if time.monotonic() >= deadline:
                return False

    def _merge_user_ocr_roi(self, roi, img_w: int, img_h: int):
        """若用户在任务参数里启用了限定 OCR 区域，则只在该区域（或请求 ROI 与该区域的交集）内跑 OCR，显著缩小识别耗时。"""
        if self._user_ocr_roi_ref is None:
            return roi
        rx, ry, rw, rh = self._user_ocr_roi_ref
        sx, sy = img_w / REF_W, img_h / REF_H
        urx, ury = int(round(rx * sx)), int(round(ry * sy))
        urw, urh = max(8, int(round(rw * sx))), max(8, int(round(rh * sy)))
        if roi is None:
            return (max(0, urx), max(0, ury), urw, urh)
        ox, oy, ow, oh = roi
        x1, y1 = max(ox, urx), max(oy, ury)
        x2, y2 = min(ox + ow, urx + urw), min(oy + oh, ury + urh)
        if x2 - x1 >= 12 and y2 - y1 >= 12:
            return (int(x1), int(y1), int(x2 - x1), int(y2 - y1))
        # 用户框选的区域与当前特殊弹窗查找区域完全不相交时，回退原区域保证任务不断链
        if not self._roi_fallback_logged:
            self.log("INFO", "当前查找位置不在框选的 OCR 区域内，临时按原区域识别以保证流程正常（其余位置均限定在框选区域）")
            self._roi_fallback_logged = True
        return roi

    def _ocr(self, img: np.ndarray, roi: tuple[int, int, int, int] | None = None) -> list:
        self._check_stop()
        if self.ocr_fn is None:
            raise BuiltinTaskError("OCR 服务未配置，无法运行灭星舟任务")
        roi = self._merge_user_ocr_roi(roi, img.shape[1], img.shape[0])
        t0 = time.perf_counter()
        try:
            try:
                items = self.ocr_fn(img, roi=roi)
            except TypeError:
                if roi:
                    x, y, w, h = roi
                    items = self.ocr_fn(img[max(0, y):y + h, max(0, x):x + w])
                else:
                    items = self.ocr_fn(img)
        finally:
            self._perf["ocr_s"] += time.perf_counter() - t0
            self._perf["ocr_n"] += 1
        self._check_stop()
        return items

    def _ocr_full(self, img, cr) -> list:
        return self._ocr(img, None)

    def _click(self, cx: float, cy: float, cr, hwnd: int | None, dry_run: bool, desc: str = "") -> None:
        self._check_stop()
        cx_i, cy_i = int(round(cx)), int(round(cy))
        tag = desc or "目标"
        if dry_run:
            self.log("INFO", f"[试运行] 将点击 {tag} → 客户区 ({cx_i}, {cy_i})")
        else:
            # 先把窗口置前，再【重新读取】窗口客户区实时屏幕坐标，杜绝窗口恢复后 left/top 偏移导致点歪
            act_checker = getattr(self.executor, "settings_auto_activate", None)
            auto_act = act_checker(hwnd) if callable(act_checker) else True
            base_left, base_top = cr.left, cr.top
            if auto_act and hwnd:
                self.executor.activate_fn(hwnd)
            self._check_stop()
            if hwnd and callable(getattr(self.executor, "get_client_rect_fn", None)):
                try:
                    fresh = self.executor.get_client_rect_fn(hwnd)
                    if fresh is not None and not getattr(fresh, "is_minimized", False):
                        base_left, base_top = fresh.left, fresh.top
                except Exception:
                    pass
            sx, sy = int(base_left) + cx_i, int(base_top) + cy_i
            self._check_stop()
            self.mouse.click_screen(sx, sy)
            self.log("INFO", f"已点击 {tag} → 客户区 ({cx_i}, {cy_i})，屏幕坐标 ({sx}, {sy})")
        self._sleep(self._post_click_sleep, dry_run=dry_run, scale=False)

    def _click_ref(self, x: float, y: float, cr, hwnd, dry_run: bool, desc: str) -> None:
        cx, cy = self._ref_to_client(x, y, cr)
        self._click(cx, cy, cr, hwnd, dry_run, desc)

    def _click_blank_close(self, cr, hwnd, dry_run: bool, desc: str = "点击空白区域关闭弹窗") -> None:
        self._click_ref(self._blank_pt_ref[0], self._blank_pt_ref[1], cr, hwnd, dry_run, desc)

    def _tpl(self, fname: str) -> np.ndarray | None:
        if fname in self._tpl_cache:
            return self._tpl_cache[fname]
        p = self.template_dir / fname
        if not p.exists():
            self.log("WARN", f"识别模板缺失：{p.name}（将尝试 OCR 兜底）")
            self._tpl_cache[fname] = None
            return None
        arr = imread_unicode(p)
        self._tpl_cache[fname] = arr
        return arr

    def _find_tpl(self, img: np.ndarray, fname: str, threshold: float = 0.88, roi=None):
        self._check_stop()
        t = self._tpl(fname)
        if t is None:
            return None
        found = match_template(img, t, threshold=threshold, max_results=1, roi=roi)
        return found[0] if found else None

    @staticmethod
    def _find_text(items: list, keywords) -> tuple[object | None, str]:
        if isinstance(keywords, str):
            keywords = [keywords]
        for kw in keywords:
            kc = _compact(kw)
            if not kc:
                continue
            for it in items:
                if kc in _compact(getattr(it, "text", "")):
                    return it, kw
        return None, ""

    @classmethod
    def _has_text(cls, items: list, keywords) -> bool:
        it, _ = cls._find_text(items, keywords)
        return it is not None

    def _find_label_xy(self, items: list, keywords, cr, max_w_ref: float = 120) -> tuple[int, int] | None:
        """在 OCR 结果里定位短标签坐标；兼容多个相邻标签被 OCR 合并成一个大框的情况（按字数比例推算子标签位置）。"""
        if isinstance(keywords, str):
            keywords = [keywords]
        sx, _ = self._sx_sy(cr)
        max_w = max_w_ref * sx
        # 优先精确短框（如「储物袋」单独识别出来）
        for kw in keywords:
            kc = _compact(kw)
            for it in items:
                if kc and kc in _compact(getattr(it, "text", "")):
                    box = getattr(it, "box", None)
                    bw = 0.0
                    if box and len(box) >= 2:
                        xs = [p[0] for p in box]
                        bw = max(xs) - min(xs)
                    if bw == 0 or bw <= max_w:
                        return int(it.center_x), int(it.center_y)
        # 合并大框按字符占比推算（如「洞府灭星舟宗门」中的「灭星舟」）
        for kw in keywords:
            kc = _compact(kw)
            for it in items:
                tc = _compact(getattr(it, "text", ""))
                idx = tc.find(kc) if kc else -1
                if idx >= 0:
                    box = getattr(it, "box", None)
                    if box and len(box) >= 2:
                        xs = [p[0] for p in box]
                        frac = (idx + len(kc) / 2.0) / max(1, len(tc))
                        lx = min(xs) + frac * (max(xs) - min(xs))
                        return int(round(lx)), int(it.center_y)
                    return int(it.center_x), int(it.center_y)
        return None

    # ---------- 灭星舟主页识别与切换 ----------
    def _back_arrow_match(self, img, cr):
        return self._find_tpl(img, "返回箭头_大千古界.png", threshold=0.78, roi=self._scale_roi((560, 860, 200, 110), cr))

    def _reward_popup_open(self, img, cr) -> bool:
        """判断收益详情弹窗是否仍在打开：先看按钮模板（含变灰 0.72），再看顶部标题 OCR（兼容 0 道年时按钮完全隐藏的窗口）。"""
        roi = self._scale_roi((700, 560, 330, 310), cr)
        if self._find_tpl(img, "一键收取按钮_储物袋.png", threshold=0.72, roi=roi) is not None:
            return True
        if self._find_tpl(img, "领取按钮_金色.png", threshold=0.72, roi=roi) is not None:
            return True
        items = self._ocr(img, roi=self._scale_roi((620, 95, 500, 95), cr))
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if "收益" in t or "储物袋" in t:
                return True
        return False

    def _close_reward_popup(self, hwnd, dry_run: bool, max_rounds: int = 4) -> bool:
        """领取后可靠关闭收益详情弹窗：优先点弹窗左下返回箭头（实机验证关闭深渊收益并停在灭星舟主页，弹窗消费该次点击），
        每次点击前都先确认弹窗确实还开着，一旦关闭立即停止，绝不空点底栏或遮罩。"""
        close_candidates = [
            (640, 922),                 # 左下「返回」箭头位置（用户录制宏同样用 638,927 关收益窗，实机验证有效）
            self._reward_close_pt_ref,  # (862, 885) 备选（仅在上一步弹窗仍开着时才会执行）
            (640, 922),
            self._reward_close_pt_ref,
        ]
        for rnd in range(max_rounds):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if not self._reward_popup_open(img, cr):
                return True
            px, py = close_candidates[min(rnd, len(close_candidates) - 1)]
            self._click_ref(px, py, cr, hwnd, dry_run, "关闭收益窗口（第 %d 次）" % (rnd + 1))
            self._sleep(0.75, dry_run=dry_run)
        img, cr = self._grab(hwnd)
        still = self._reward_popup_open(img, cr)
        if still:
            self.log("WARN", "收益窗口多次尝试后仍未关闭，将交由回主页逻辑恢复")
        return not still

    def _click_mxz_tab(self, img, cr, hwnd, dry_run: bool) -> None:
        """点击底部七大功能栏中的「灭星舟」图标：底栏图标模板优先（实机匹配分 0.99），避免 OCR 合并标签误判。"""
        m = self._find_tpl(img, "灭星舟底栏图标.png", threshold=0.80, roi=self._scale_roi((700, 840, 440, 120), cr))
        if m is not None:
            self._click(m.center[0], m.center[1], cr, hwnd, dry_run, "底部「灭星舟」图标（模板 %.2f）" % m.score)
            return
        roi = self._scale_roi((int(REF_W * 0.42), int(REF_H * 0.91), int(REF_W * 0.20), int(REF_H * 0.08)), cr)
        items = self._ocr(img, roi=roi)
        pos = self._find_label_xy(items, ["灭星舟"], cr, max_w_ref=110)
        if pos is not None:
            self._click(pos[0], pos[1], cr, hwnd, dry_run, "底部「灭星舟」文字标签")
            return
        self._click_ref(927, 880, cr, hwnd, dry_run, "底部「灭星舟」图标（参考坐标）")

    def _is_mxz_main_scene(self, img, cr) -> bool:
        """判断当前是否已处于灭星舟主界面（主场景里同时能看到邪域/大千古界等标签）。"""
        roi = self._scale_roi((820, 260, 740, 420), cr)  # x 820..1560, y 260..680
        items = self._ocr(img, roi=roi)
        has_daqian = self._has_text(items, "大千古界")
        has_xy = self._has_text(items, "邪域")
        has_sy = self._has_text(items, "魔念深渊")
        return (has_daqian and (has_xy or has_sy)) or (has_xy and has_sy)

    def ensure_mxz_main(self, hwnd, dry_run: bool, attempts: int = 3) -> bool:
        """回到灭星舟主界面：优先处理左下返回箭头（全屏子系统无底部七栏）、残留收益弹窗，最后才点底栏灭星舟。"""
        for i in range(attempts):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_mxz_main_scene(img, cr):
                return True

            m_back = self._back_arrow_match(img, cr)
            if m_back is not None:
                self.log("INFO", f"当前处于全屏子系统页面，点击左下角「返回」箭头退出（第 {i + 1} 次）…")
                self._click(m_back.center[0], m_back.center[1], cr, hwnd, dry_run, "子系统左下角「返回」箭头")
                self._sleep(1.2, dry_run=dry_run)
                continue

            if self._reward_popup_open(img, cr):
                self.log("INFO", "检测到残留收益弹窗遮挡，先关闭收益弹窗…")
                self._close_reward_popup(hwnd, dry_run, max_rounds=2)
                continue

            self.log("INFO", f"当前不在灭星舟主界面，点击底部「灭星舟」切换返回（第 {i + 1} 次）…")
            self._click_mxz_tab(img, cr, hwnd, dry_run)
            self._sleep(1.1, dry_run=dry_run)

        self._check_stop()
        img, cr = self._grab(hwnd)
        ok = self._is_mxz_main_scene(img, cr)
        if not ok:
            self.log("WARN", "多次切换后仍未完全确认灭星舟主界面，继续按识别结果执行后续步骤")
        return ok

    # ---------- 第 1 步：公告弹窗 ----------
    def step1_close_announcements(self, hwnd, dry_run: bool) -> None:
        self._run_timed("公告检查与主页复位", self._step1_close_announcements_impl, hwnd, dry_run)

    def _step1_close_announcements_impl(self, hwnd, dry_run: bool) -> None:
        self.log("INFO", "—— 第 1 步：检查并关闭游戏公告弹窗 ——")
        max_rounds = 12
        closed = 0
        for rnd in range(1, max_rounds + 1):
            self._sleep(0, dry_run=dry_run)
            img, cr = self._grab(hwnd)
            # 公告「前往查看/本周不再提醒」与「点击空白处关闭」提示都在底部条带（y≈876~922），
            # 只 OCR 窄底条（约 0.1s）即可覆盖，避免大高区域 OCR 花 1~2.3s
            items = self._ocr(img, roi=self._scale_roi((580, 830, 560, 140), cr))
            all_txt = "".join(_compact(getattr(it, "text", "")) for it in items)
            has_blank_hint = any(k in all_txt for k in ("点击空白处关闭", "点击空白处", "空白处关闭", "点击屏幕任意处关闭", "点击任意处关闭"))
            # 像「前往查看 / 关闭后本周不再提醒」这类公告弹窗（黑底大字，点空白关闭）
            is_notice_modal = ("前往查看" in all_txt) and ("关闭后本周不再提醒" in all_txt or "本周不再提醒" in all_txt)

            if has_blank_hint or is_notice_modal:
                why = "识别到「点击空白处关闭」提示文字" if has_blank_hint else "识别到公告弹窗（前往查看/不再提醒）"
                self.log("INFO", f"第 {rnd} 轮：{why}，点击安全空白处关闭")
                self._click_blank_close(cr, hwnd, dry_run, "空白处关闭公告")
                closed += 1
                self._sleep(0.9, dry_run=dry_run)
                continue
            self.log("SUCCESS", f"公告弹窗检查完成：共处理 {closed} 个弹窗，当前无待关闭公告弹窗")
            break
        else:
            self.log("WARN", f"公告弹窗清理已达最大轮数 ({max_rounds})，继续执行后续步骤")

        self.ensure_mxz_main(hwnd, dry_run, attempts=3)

    # ---------- 第 2 步：邪域 / 魔念深渊 / 星墟古地 红袋子挂机收益 ----------
    def _label_pos_above_scene(self, img, cr, title: str, aliases: tuple[str, ...], ref_label_xy: tuple[int, int]) -> tuple[int, int]:
        roi = self._scale_roi((int(REF_W * 0.50), int(REF_H * 0.28), int(REF_W * 0.42), int(REF_H * 0.45)), cr)
        items = self._ocr(img, roi=roi)
        pos = self._find_label_xy(items, list(aliases), cr, max_w_ref=130)
        if pos is not None:
            return pos[0], pos[1]
        fx, fy = self._ref_to_client(ref_label_xy[0], ref_label_xy[1], cr)
        self.log("WARN", f"OCR 未找到「{title}」文字标签，使用参考位置 ({fx}, {fy}) 上方区域检测红袋子")
        return fx, fy

    def _portal_icon_center(self, img, cr, tpl_name: str, lx: int, ly: int, ref_portal_xy: tuple[int, int]) -> tuple[int, int]:
        """用用户提供的传送门图标模板在参考位置附近定位入口图标中心（不同动画帧分数约 0.61~0.86，取 0.45 阈值）。"""
        rx, ry = self._ref_to_client(ref_portal_xy[0], ref_portal_xy[1], cr)
        roi = self._scale_roi((ref_portal_xy[0] - 55, ref_portal_xy[1] - 55, 110, 110), cr)
        if (self.template_dir / tpl_name).exists():
            m = self._find_tpl(img, tpl_name, threshold=0.45, roi=roi)
            if m is not None:
                return int(m.center[0]), int(m.center[1])
        # 兜底：图标中心在文字标签正上方约 45px 处
        return int(lx), int(ly - 45 * self._sx_sy(cr)[1])

    def _detect_red_bag_above(self, img, cr, px: int, py: int, title: str = "") -> tuple[int, int] | None:
        """用用户裁取的 `红色袋子.png` 模板识别传送门图标正上方的红包袋。

        实测数据：有红包袋图钉时三处匹配分数约 0.648 / 0.861 / 0.993；
        领取收益后整个红包袋图钉消失，原位置最高仅 0.417（其他背景处最高 < 0.54）。
        因此阈值取 0.58，并在传送门图标上方限定小 ROI 内搜索，稳定区分有无红袋。
        """
        tname = "红色袋子.png"
        tpath = self.template_dir / tname
        if not tpath.exists() and (self.template_dir / "红袋子图标.png").exists():
            tname = "红袋子图标.png"
            tpath = self.template_dir / tname

        sx, sy = self._sx_sy(cr)
        if tpath.exists():
            t = self._tpl(tname)
            if t is not None:
                rx = int(round(px - 85 * sx))
                ry = int(round(py - 135 * sy))
                rw = int(round(170 * sx))
                rh = int(round(140 * sy))
                rx = max(0, min(img.shape[1] - rw, rx))
                ry = max(0, min(img.shape[0] - rh, ry))
                m = match_template(img, t, threshold=0.58, max_results=1, roi=(rx, ry, rw, rh))
                return m[0].center if m else None

        # 模板文件缺失时的像素兜底（兼容旧测试）
        lx, ly = int(px), int(py + 75 * sy)
        x1, x2 = max(0, int(lx - 85 * sx)), min(img.shape[1], int(lx + 85 * sx))
        y1, y2 = max(0, int(ly - 168 * sy)), min(img.shape[0], int(ly - 24 * sy))
        sub = img[y1:y2, x1:x2]
        if sub.size == 0:
            return None
        hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
        mask = cv2.bitwise_or(cv2.inRange(hsv, (0, 170, 150), (8, 255, 255)), cv2.inRange(hsv, (172, 170, 150), (180, 255, 255)))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        n, _lab, stats, cent = cv2.connectedComponentsWithStats(mask)
        cands = []
        for i in range(1, n):
            bw, bh, area = int(stats[i][2]), int(stats[i][3]), int(stats[i][4])
            if bw >= 30 * sx and bh >= 28 * sy and area >= 460 * sx * sy and 0.5 <= bw / max(1, bh) <= 2.0:
                gx, gy = x1 + int(cent[i][0]), y1 + int(cent[i][1])
                cands.append((abs(gx - lx), gx, gy))
        if not cands:
            return None
        cands.sort(key=lambda c: c[0])
        return (cands[0][1], cands[0][2])

    def _claim_reward_popup(self, hwnd, dry_run: bool) -> int:
        """在挂机收益弹窗里点击「一键收取 / 领取」（只点金色启用按钮，变灰后阈值不匹配自动停止）。"""
        clicks = 0
        roi_btn = self._scale_roi((700, 560, 330, 310), self._last_cr) if self._last_cr else None
        for attempt in range(3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            roi_btn = self._scale_roi((700, 560, 330, 310), cr)

            m_bag = self._find_tpl(img, "一键收取按钮_储物袋.png", threshold=0.90, roi=roi_btn)
            if m_bag is not None:
                self._click(m_bag.center[0], m_bag.center[1], cr, hwnd, dry_run, f"「一键收取」按钮(模板 {m_bag.score:.2f})")
                clicks += 1
                self._sleep(0.9, dry_run=dry_run)
                continue

            m_gold = self._find_tpl(img, "领取按钮_金色.png", threshold=0.90, roi=roi_btn)
            if m_gold is not None:
                self._click(m_gold.center[0], m_gold.center[1], cr, hwnd, dry_run, f"金色「领取」按钮(模板 {m_gold.score:.2f})")
                clicks += 1
                self._sleep(0.9, dry_run=dry_run)
                continue

            # OCR 兜底：额外用 R-B 色差排除变灰按钮（金色按钮 R-B 显著为正，灰按钮接近 0）
            items = self._ocr(img, roi=self._scale_roi((700, 600, 330, 270), cr))
            for it in items:
                t = _compact(getattr(it, "text", ""))
                if t in ("一键收取", "一键领取", "领取") or (len(t) <= 4 and ("领取" in t or "收取" in t)):
                    bx, by = int(it.center_x), int(it.center_y)
                    patch = img[max(0, by - 12):min(img.shape[0], by + 12), max(0, bx - 40):min(img.shape[1], bx + 40)]
                    if patch.size:
                        b_mean = float(patch[:, :, 0].mean())
                        r_mean = float(patch[:, :, 2].mean())
                        if (r_mean - b_mean) > 25.0:
                            self._click(bx, by, cr, hwnd, dry_run, f"「{it.text}」按钮(OCR)")
                            clicks += 1
                            self._sleep(0.9, dry_run=dry_run)
                            break
            break
        return clicks

    def step2_collect_red_bags(self, hwnd, dry_run: bool) -> None:
        self.log("INFO", "—— 第 2 步：识别邪域、魔念深渊、星墟古地上方红色袋子并领取挂机收益 ——")
        # (名称, 别名, 传送门图标模板, 参考文字坐标, 参考图标中心坐标)
        targets = [
            ("邪域", ("邪域",), "邪域.png", (1127, 627), (1128, 573)),
            ("魔念深渊", ("魔念深渊",), "深渊.png", (1343, 615), (1343, 572)),
            ("星墟古地", ("星墟古地", "星墟谷地"), "星墟古地.png", (1443, 500), (1444, 458)),
        ]
        claimed_cnt = 0
        need_main_check = True  # 只有中间发生过真实点击才可能离开主页，没点击则不重复跑主页 OCR
        for title, aliases, portal_tpl, ref_label_xy, ref_portal_xy in targets:
            self._check_stop()
            if need_main_check:
                self.ensure_mxz_main(hwnd, dry_run, attempts=2)
            clicks, did_click = self._run_timed(
                f"红袋检查与领取 · {title}",
                self._process_portal_bag, hwnd, dry_run, title, aliases, portal_tpl, ref_label_xy, ref_portal_xy,
            )
            claimed_cnt += clicks
            if did_click:
                need_main_check = True
            else:
                need_main_check = False
        if need_main_check:
            self.ensure_mxz_main(hwnd, dry_run, attempts=2)
        self.log("SUCCESS", f"第 2 步完成：共点击收益领取按钮 {claimed_cnt} 次")

    def _process_portal_bag(self, hwnd, dry_run: bool, title: str, aliases, portal_tpl: str, ref_label_xy, ref_portal_xy) -> tuple[int, bool]:
        img, cr = self._grab(hwnd)
        roi_p = self._scale_roi((ref_portal_xy[0] - 55, ref_portal_xy[1] - 55, 110, 110), cr)
        pm = self._find_tpl(img, portal_tpl, threshold=0.45, roi=roi_p) if (self.template_dir / portal_tpl).exists() else None
        if pm is not None:
            px, py = int(pm.center[0]), int(pm.center[1])
        else:
            lx, ly = self._label_pos_above_scene(img, cr, title, aliases, ref_label_xy)
            px, py = self._portal_icon_center(img, cr, portal_tpl, lx, ly, ref_portal_xy)
        bag_pt = self._detect_red_bag_above(img, cr, px, py, title)
        if bag_pt is None:
            self.log("INFO", f"「{title}」上方未识别到红色袋子（挂机时间不足或已领取），跳过")
            self._sleep(0.15, dry_run=dry_run)
            return 0, False
        bx, by = bag_pt
        self.log("INFO", f"「{title}」上方识别到红色袋子（中心 {bx}, {by}），点击袋子领取收益")
        self._click(bx, by, cr, hwnd, dry_run, f"{title}上方红袋子")
        self._sleep(1.0, dry_run=dry_run)
        claimed = self._claim_reward_popup(hwnd, dry_run)
        self._close_reward_popup(hwnd, dry_run)
        return claimed, True

    # ---------- 第 3 步：底部黄圆图标（底蕴、储物袋，不动修炼） ----------
    def step3_collect_yellow_rewards(self, hwnd, dry_run: bool) -> None:
        self.log("INFO", "—— 第 3 步：识别底部黄色图标收益（先底蕴，再储物袋；修炼不动） ——")
        targets = [
            ("底蕴", ("底蕴",)),
            ("储物袋", ("储物袋",)),
        ]
        need_main_check = True
        for title, kws in targets:
            self._check_stop()
            if need_main_check:
                self.ensure_mxz_main(hwnd, dry_run, attempts=2)
            _, did_click = self._run_timed(
                f"黄圆浮标收益 · {title}（修炼不动）", self._process_yellow_bubble, hwnd, dry_run, title, kws,
            )
            need_main_check = bool(did_click)
        self.ensure_mxz_main(hwnd, dry_run, attempts=2)
        self.log("SUCCESS", "第 3 步完成：底蕴与储物袋处理完毕（修炼未动）")

    def _process_yellow_bubble(self, hwnd, dry_run: bool, title: str, kws) -> tuple[int, bool]:
        img, cr = self._grab(hwnd)
        roi = self._scale_roi((620, 640, 480, 115), cr)
        items = self._ocr(img, roi=roi)
        pos = self._find_label_xy(items, list(kws), cr, max_w_ref=120)
        if pos is None:
            # 黄圆浮标只在有挂机产出时浮现（实机可能已消失），识别不到绝不盲点参考坐标
            self.log("INFO", f"底部未识别到「{title}」黄色圆形图标（当前未浮现或已领取），跳过不盲点")
            self._sleep(0.15, dry_run=dry_run)
            return 0, False

        lx, ly = pos
        _, sy = self._sx_sy(cr)
        icon_y = ly - int(38 * sy)
        self._click(lx, icon_y, cr, hwnd, dry_run, f"{title}黄色圆形图标")
        self._sleep(1.0, dry_run=dry_run)
        n = self._claim_reward_popup(hwnd, dry_run)
        if n == 0:
            self.log("INFO", f"「{title}」窗口中未找到可领取按钮（可能已领过），直接关闭窗口")
        self._close_reward_popup(hwnd, dry_run)
        self.ensure_mxz_main(hwnd, dry_run, attempts=2)
        return n, True

    # ---------- 第 4 步：大千古界（探索等阶收益 + 三次快速探索） ----------
    def _daqian_ocr_items(self, img, cr) -> list:
        roi = self._scale_roi((680, 680, 460, 220), cr)
        return self._ocr(img, roi=roi)

    def _is_in_daqian(self, img, cr) -> bool:
        # 提速：优先用图标模板判断（毫秒级），找不到再走 OCR
        roi_rapid = self._scale_roi((880, 680, 310, 210), cr)
        roi_chest = self._scale_roi((680, 620, 370, 280), cr)
        if self._find_rapid_icon(img, cr) is not None:
            return True
        if self._find_tpl(img, "探索等阶宝箱_大千古界.png", threshold=0.72, roi=roi_chest) is not None:
            return True
        items = self._daqian_ocr_items(img, cr)
        return self._has_text(items, "探索等阶") or self._has_text(items, "快速探索")

    def _enter_daqian(self, hwnd, dry_run: bool) -> bool:
        for attempt in range(3):
            self._check_stop()
            self.ensure_mxz_main(hwnd, dry_run, attempts=2)
            img, cr = self._grab(hwnd)
            roi = self._scale_roi((int(REF_W * 0.47), int(REF_H * 0.27), int(REF_W * 0.22), int(REF_H * 0.17)), cr)
            items = self._ocr(img, roi=roi)
            pos = self._find_label_xy(items, ["大千古界"], cr, max_w_ref=140)
            _, sy = self._sx_sy(cr)
            if pos is not None:
                # 实机验证：文字标签上方 35px 的蓝色浮岛圆环处一次点进
                cx, cy = pos[0], pos[1] - int(35 * sy)
            else:
                cx, cy = self._ref_to_client(972, 332, cr)
            self._click(cx, cy, cr, hwnd, dry_run, "「大千古界」浮岛入口")
            # 条件轮询：一旦识别到大千古界特征立即继续，不再固定睡满 1.6s
            if self._poll_until(hwnd, self._is_in_daqian, timeout=2.2, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「大千古界」系统界面")
                return True
            self.log("WARN", f"点击后未确认进入大千古界，重试第 {attempt + 1} 次…")
        return False

    def _find_rapid_icon(self, img, cr):
        """定位大千古界「快速探索」圆形图标（优先用户新模板 大千古界快速探索.png，兼容旧模板）。"""
        roi = self._scale_roi((880, 680, 310, 210), cr)
        m_new = self._find_tpl(img, "大千古界快速探索.png", threshold=0.80, roi=roi)
        if m_new is not None:
            # 该模板下方含「快速探索」文字，圆形图标中心位于模板左上偏下约 (0.34w, 0.26h) 处（实机对应 (1033,783)）
            return (m_new.x + int(round(m_new.w * 0.34)), m_new.y + int(round(m_new.h * 0.26)))
        m_old = self._find_tpl(img, "快速探索图标_大千古界.png", threshold=0.78, roi=roi)
        if m_old is not None:
            return m_old.center
        return None

    def _is_daqian_home(self, img, cr) -> bool:
        if not self._is_in_daqian(img, cr):
            return False
        icon = self._find_rapid_icon(img, cr)
        chest = self._find_tpl(img, "探索等阶宝箱_大千古界.png", threshold=0.65, roi=self._scale_roi((680, 620, 370, 280), cr))
        return icon is not None or chest is not None

    def _is_reward_overlay(self, img, cr) -> bool:
        """识别竖屏「恭喜获得 / 点击空白处关闭」结算奖励弹窗是否覆盖在界面上。"""
        its1 = self._ocr(img, roi=self._scale_roi((620, 130, 480, 110), cr))
        if self._has_text(its1, "恭喜获得") or self._has_text(its1, "恭喜"):
            return True
        its2 = self._ocr(img, roi=self._scale_roi((620, 890, 480, 70), cr))
        return self._has_text(its2, "点击空白处")

    def _read_rapid_left(self, img, cr) -> int | None:
        items = self._ocr(img, roi=self._scale_roi((880, 795, 330, 110), cr))
        joined = _compact("".join(getattr(x, "text", "") for x in items))
        m = re.search(r"(\d)\s*/\s*3", joined)
        return int(m.group(1)) if m else None

    def _ensure_daqian_home(self, hwnd, dry_run: bool) -> bool:
        for _ in range(3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_reward_overlay(img, cr):
                self._click_blank_close(cr, hwnd, dry_run, "关闭残留结算弹窗（左下返回图标）")
                self._sleep(0.8, dry_run=dry_run)
                continue
            if self._is_daqian_home(img, cr):
                return True
            if self._reward_popup_open(img, cr):
                self._close_reward_popup(hwnd, dry_run, max_rounds=2)
                continue
            img_m, cr_m = self._grab(hwnd)
            if self._is_mxz_main_scene(img_m, cr_m):
                break
            m_cfm = self._find_tpl(img_m, "确认按钮_金色.png", threshold=0.85, roi=self._scale_roi((780, 540, 380, 180), cr_m))
            if m_cfm is not None:
                self._click_blank_close(cr_m, hwnd, dry_run, "关闭残留确认弹窗（左下返回图标）")
                self._sleep(0.7, dry_run=dry_run)
                continue
            self._click_blank_close(cr_m, hwnd, dry_run, "点击左下返回图标位清理残留弹窗")
            self._sleep(0.7, dry_run=dry_run)
        return self._enter_daqian(hwnd, dry_run)

    def step4_daqian_gujie(self, hwnd, dry_run: bool) -> None:
        self.log("INFO", "—— 第 4 步：大千古界（探索等阶挂机收益 + 快速探索） ——")
        if not self._run_timed("进入大千古界", self._enter_daqian, hwnd, dry_run):
            self.log("ERROR", "未能进入「大千古界」，跳过第 4 步")
            self.ensure_mxz_main(hwnd, dry_run, attempts=2)
            return

        self._run_timed("探索等阶宝箱领取与关窗", self._do_daqian_chest, hwnd, dry_run)
        self._run_timed_rapid(hwnd, dry_run)
        self._run_timed("大千古界返回灭星舟主页", self._leave_daqian_to_main, hwnd, dry_run)

    def _do_daqian_chest(self, hwnd, dry_run: bool) -> None:
        # 4.1 探索等阶宝箱 → 领取挂机收益
        self.log("INFO", "4.1 点击「探索等阶」宝箱领取挂机收益")
        img, cr = self._grab(hwnd)
        chest = self._find_tpl(img, "探索等阶宝箱_大千古界.png", threshold=0.60, roi=self._scale_roi((680, 620, 370, 280), cr))
        if chest is not None:
            self._click(chest.center[0], chest.center[1], cr, hwnd, dry_run, "「探索等阶」宝箱(模板)")
        else:
            items = self._daqian_ocr_items(img, cr)
            it, _ = self._find_text(items, "探索等阶")
            if it is not None:
                self._click(it.center_x, it.center_y - int(65 * (cr.height / REF_H)), cr, hwnd, dry_run, "「探索等阶」文字上方宝箱")
            else:
                self._click_ref(863, 752, cr, hwnd, dry_run, "「探索等阶」宝箱(参考坐标)")
        self._sleep(1.1, dry_run=dry_run)
        n = self._claim_reward_popup(hwnd, dry_run)
        self.log("INFO", f"探索等阶挂机收益领取点击次数：{n}" if n else "探索收益窗口未发现可点领取按钮，直接关闭窗口")
        self._close_reward_popup(hwnd, dry_run)

    def _run_timed_rapid(self, hwnd, dry_run: bool) -> None:
        # 4.2 快速探索：准备阶段与每一次探索分别计时（互不重叠）
        self.log("INFO", "4.2 开始执行「快速探索」（按今日实际剩余次数与道具情况自动完成）")
        prep_ok, left0 = self._run_timed("快速探索准备与次数读取", self._rapid_prepare, hwnd, dry_run)
        if not prep_ok:
            return
        if left0 == 0:
            self.log("INFO", "识别到快速探索剩余次数为 0/3，跳过快速探索")
            return
        target = min(3, left0) if left0 is not None else 3
        self.log("INFO", f"当前快速探索目标完成次数：{target} 次（识别剩余 {left0 if left0 is not None else '未知'} 次）")
        done_rapid = 0
        fails_no_confirm = 0
        attempt_no = 0
        max_attempts = target + 3
        while done_rapid < target and attempt_no < max_attempts:
            self._check_stop()
            attempt_no += 1
            action, done_rapid, fails_no_confirm = self._run_timed(
                f"快速探索第 {done_rapid + 1} 次（确认+结算关窗）",
                self._do_one_rapid, hwnd, dry_run, done_rapid + 1, target, done_rapid, fails_no_confirm,
            )
            if action == "break":
                break

        self.log("INFO", f"快速探索阶段结束：实际完成有效快速探索 {done_rapid} 次")

    def _rapid_prepare(self, hwnd, dry_run: bool) -> tuple[bool, int | None]:
        if not self._ensure_daqian_home(hwnd, dry_run):
            self.log("WARN", "大千古界主页未就绪，跳过快速探索阶段")
            return False, None
        img_init, cr_init = self._grab(hwnd)
        left0 = self._read_rapid_left(img_init, cr_init)
        return True, left0

    def _do_one_rapid(self, hwnd, dry_run: bool, i: int, target: int, done_rapid: int, fails_no_confirm: int) -> tuple[str, int, int]:
        if not self._ensure_daqian_home(hwnd, dry_run):
            self.log("WARN", "无法回到大千古界主界面，提前结束快速探索")
            return "break", done_rapid, fails_no_confirm

        img0, cr0 = self._grab(hwnd)
        before_left = self._read_rapid_left(img0, cr0)
        if before_left == 0:
            self.log("INFO", "快速探索剩余次数已为 0/3，结束快速探索")
            return "break", done_rapid, fails_no_confirm

        rapid_pt = self._find_rapid_icon(img0, cr0)
        if rapid_pt is not None:
            self._click(rapid_pt[0], rapid_pt[1], cr0, hwnd, dry_run, f"快速探索图标(第 {i} 次有效执行尝试)")
        else:
            self._click_ref(1033, 783, cr0, hwnd, dry_run, f"快速探索图标(参考坐标，第 {i} 次)")
        self._sleep(0.8, dry_run=dry_run)

        clicked_confirm = False
        blocked_by_overlay = False
        deadline = time.monotonic() + 4.0
        while True:
            self._check_stop()
            img_c, cr_c = self._grab(hwnd)
            if self._is_reward_overlay(img_c, cr_c):
                self._click_blank_close(cr_c, hwnd, dry_run, "关闭残留结算窗后再重试快速探索")
                self._sleep(0.7, dry_run=dry_run)
                blocked_by_overlay = True
                break

            c_items = self._ocr(img_c, roi=self._scale_roi((700, 530, 330, 90), cr_c))
            all_ctxt = "".join(_compact(getattr(x, "text", "")) for x in c_items)
            if re.search(r"剩余次数[:：]?0/3", all_ctxt):
                self.log("INFO", "确认弹窗显示今日剩余次数为 0，结束快速探索")
                self._click_blank_close(cr_c, hwnd, dry_run, "关闭弹窗（左下返回图标）")
                blocked_by_overlay = True
                break

            m_cfm = self._find_tpl(img_c, "确认按钮_金色.png", threshold=0.88, roi=self._scale_roi((780, 540, 380, 180), cr_c))
            if m_cfm is not None:
                self._click(m_cfm.center[0], m_cfm.center[1], cr_c, hwnd, dry_run, f"快速探索「确认」按钮(第 {i} 次)")
                clicked_confirm = True
                break
            ocr_items = self._ocr(img_c, roi=self._scale_roi((600, 540, 540, 200), cr_c))
            for oit in ocr_items:
                t = _compact(getattr(oit, "text", ""))
                if t == "确认" or (t.endswith("确认") and "取消" not in t and len(t) <= 3):
                    self._click(oit.center_x, oit.center_y, cr_c, hwnd, dry_run, f"「确认」按钮(OCR，第 {i} 次)")
                    clicked_confirm = True
                    break
            if clicked_confirm or time.monotonic() >= deadline:
                break
            self._sleep(0.3, dry_run=dry_run)

        if not clicked_confirm:
            if blocked_by_overlay:
                return "continue", done_rapid, fails_no_confirm
            fails_no_confirm += 1
            if fails_no_confirm >= 2:
                self.log("INFO", "连续未弹出快速探索确认窗口（今日次数已用完或无快速探索道具），正常结束快速探索")
                return "break", done_rapid, fails_no_confirm
            self.log("WARN", "未识别到快速探索确认弹窗，点左下返回图标位清理后重试一次")
            img_f, cr_f = self._grab(hwnd)
            self._click_blank_close(cr_f, hwnd, dry_run, "清理未识别弹窗（左下返回图标）")
            return "continue", done_rapid, fails_no_confirm

        fails_no_confirm = 0
        settle_deadline = time.monotonic() + 6.0
        while True:
            self._check_stop()
            img_s, cr_s = self._grab(hwnd)
            if self._is_reward_overlay(img_s, cr_s):
                break
            if time.monotonic() >= settle_deadline:
                break
            self._sleep(0.3, dry_run=dry_run)

        img_end, cr_end = self._grab(hwnd)
        self._click_blank_close(cr_end, hwnd, dry_run, f"第 {i} 次快速探索后点左下返回图标位置跳过结算弹窗")
        for _close_try in range(3):
            self._sleep(0.6, dry_run=dry_run)
            im_chk, cr_chk = self._grab(hwnd)
            if not self._is_reward_overlay(im_chk, cr_chk):
                break
            self._click_blank_close(cr_chk, hwnd, dry_run, "结算窗仍未关闭，再点左下返回图标位")

        im_after, cr_after = self._grab(hwnd)
        after_left = self._read_rapid_left(im_after, cr_after)
        if before_left is not None and after_left is not None and after_left >= before_left:
            self.log("WARN", f"快速探索后剩余次数未减少（仍为 {after_left}），本次不计入完成，重试")
            return "continue", done_rapid, fails_no_confirm
        done_rapid += 1
        self.log("SUCCESS", f"已完成 {done_rapid}/{target} 次快速探索（当前剩余 {after_left if after_left is not None else '未知'} 次）")
        if after_left == 0:
            return "break", done_rapid, fails_no_confirm
        return "done", done_rapid, fails_no_confirm

    def _leave_daqian_to_main(self, hwnd, dry_run: bool) -> None:
        # 返回灭星舟主界面（模板优先识别左下返回箭头，避免每轮多次大区域 OCR）
        self.log("INFO", "返回灭星舟主界面…")
        img_r, cr_r = self._grab(hwnd)
        if self._is_reward_overlay(img_r, cr_r):
            self._click_blank_close(cr_r, hwnd, dry_run, "关闭残留结算弹窗（左下返回图标）")
        self._close_reward_popup(hwnd, dry_run, max_rounds=2)
        reached_main = False
        for _ in range(3):
            self._check_stop()
            img_b, cr_b = self._grab(hwnd)
            if self._is_mxz_main_scene(img_b, cr_b):
                reached_main = True
                break
            m_back = self._back_arrow_match(img_b, cr_b)
            if m_back is not None:
                self._click(m_back.center[0], m_back.center[1], cr_b, hwnd, dry_run, "大千古界左下角「返回」箭头")
                # 页面离开大千古界（文字标签消失）即继续，不每级死等主页
                reached_main = self._poll_until(hwnd, lambda im, cr: self._is_mxz_main_scene(im, cr), timeout=1.4, dry_run=dry_run, interval=0.25)
                if reached_main:
                    break
            else:
                break
        if not reached_main:
            self.ensure_mxz_main(hwnd, dry_run, attempts=3)

    # ---------- 第 5 步：天魔入侵 · 魔窟觅宝 ----------
    def _is_in_tianmo(self, img, cr) -> bool:
        items = self._ocr(img, roi=self._scale_roi((590, 0, 300, 80), cr))
        return self._has_text(items, "天魔入侵")

    def _is_in_moku(self, img, cr) -> bool:
        items = self._ocr(img, roi=self._scale_roi((590, 0, 300, 80), cr))
        return self._has_text(items, "魔窟觅宝")

    def _enter_tianmo(self, hwnd, dry_run: bool) -> bool:
        for attempt in range(3):
            self._check_stop()
            self.ensure_mxz_main(hwnd, dry_run, attempts=2)
            img, cr = self._grab(hwnd)
            roi = self._scale_roi((1440, 480, 240, 160), cr)
            m = self._find_tpl(img, "天魔入侵图标.png", threshold=0.80, roi=roi) if (self.template_dir / "天魔入侵图标.png").exists() else None
            if m is not None:
                self._click(m.center[0], m.center[1], cr, hwnd, dry_run, f"「天魔入侵」入口图标(模板 {m.score:.2f})")
            else:
                items = self._ocr(img, roi=roi)
                pos = self._find_label_xy(items, ["天魔入侵"], cr, max_w_ref=110)
                if pos is not None:
                    self._click(pos[0], pos[1] - int(32 * self._sx_sy(cr)[1]), cr, hwnd, dry_run, "「天魔入侵」入口图标(文字上方)")
                else:
                    self._click_ref(1541, 570, cr, hwnd, dry_run, "「天魔入侵」入口图标(参考坐标)")
            if self._poll_until(hwnd, self._is_in_tianmo, timeout=2.2, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「天魔入侵」系统界面")
                return True
            self.log("WARN", f"点击后未确认进入天魔入侵，重试第 {attempt + 1} 次…")
        return False

    def _enter_moku(self, hwnd, dry_run: bool) -> bool:
        for attempt in range(3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_in_moku(img, cr):
                return True
            if not self._is_in_tianmo(img, cr):
                if not self._enter_tianmo(hwnd, dry_run):
                    return False
                img, cr = self._grab(hwnd)
            roi = self._scale_roi((1010, 130, 180, 100), cr)
            m = self._find_tpl(img, "魔窟觅宝图标.png", threshold=0.80, roi=roi) if (self.template_dir / "魔窟觅宝图标.png").exists() else None
            if m is not None:
                self._click(m.center[0], m.center[1], cr, hwnd, dry_run, f"「魔窟觅宝」入口图标(模板 {m.score:.2f})")
            else:
                items = self._ocr(img, roi=self._scale_roi((1010, 120, 180, 120), cr))
                pos = self._find_label_xy(items, ["魔窟觅宝"], cr, max_w_ref=110)
                if pos is not None:
                    self._click(pos[0], pos[1] - int(26 * self._sx_sy(cr)[1]), cr, hwnd, dry_run, "「魔窟觅宝」入口图标(文字上方)")
                else:
                    self._click_ref(1091, 170, cr, hwnd, dry_run, "「魔窟觅宝」入口图标(参考坐标)")
            if self._poll_until(hwnd, self._is_in_moku, timeout=2.2, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「魔窟觅宝」界面")
                return True
            self.log("WARN", f"点击后未确认进入魔窟觅宝，重试第 {attempt + 1} 次…")
        return False

    def _skip_anim_checked(self, img, cr) -> bool:
        """判断右上角「跳过动画」小圆圈是否已打勾：已勾选内部有鲜绿色对勾像素（实测 118+ 像素 vs 未勾选 0 像素）。"""
        roi = self._scale_roi((1020, 35, 32, 32), cr)
        x1, y1, rw, rh = roi
        sub = img[max(0, y1):min(img.shape[0], y1 + rh), max(0, x1):min(img.shape[1], x1 + rw)]
        if sub.size == 0:
            return False
        hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
        gmask = cv2.inRange(hsv, (35, 55, 55), (95, 255, 255))
        sx, sy = self._sx_sy(cr)
        return int((gmask > 0).sum()) >= int(40 * sx * sy)

    def _ensure_skip_anim(self, hwnd, dry_run: bool) -> None:
        for _ in range(2):
            img, cr = self._grab(hwnd)
            if self._skip_anim_checked(img, cr):
                self.log("INFO", "「跳过动画」已处于打勾状态，无需点击")
                return
            self._click_ref(1035, 50, cr, hwnd, dry_run, "「跳过动画」左侧小圆圈（打勾）")
            self._sleep(0.6, dry_run=dry_run)
        img, cr = self._grab(hwnd)
        if not self._skip_anim_checked(img, cr):
            self.log("WARN", "尝试勾选「跳过动画」后仍未确认绿勾，继续执行（弹窗关闭逻辑会自动兜底）")

    def _moku_remaining(self, img, cr) -> int | None:
        items = self._ocr(img, roi=self._scale_roi((780, 740, 138, 46), cr))
        joined = _compact("".join(getattr(x, "text", "") for x in items))
        # 只取「剩余次数」之后的数字（避开右侧 ? 帮助图标），且最多 7 次：若 OCR 粘连出 >7 的数（如 33）取首位
        idx = joined.find("次")
        tail = joined[idx + 1:] if idx >= 0 else joined
        m = re.search(r"\d+", tail)
        if not m:
            m = re.search(r"\d+", joined)
        if not m:
            return None
        s = m.group(0)
        val = int(s)
        if val > 7 and len(s) > 1:
            val = int(s[0])
        return val

    def _find_gold_xunmi(self, img, cr):
        """寻找金色「寻觅」按钮中心（阈值 0.95 + 色彩饱和度校验，绝不点变灰按钮）。"""
        tname = "天魔入侵-魔窟觅宝-寻觅按钮.png"
        if not (self.template_dir / tname).exists():
            return None
        m = self._find_tpl(img, tname, threshold=0.95, roi=self._scale_roi((740, 770, 250, 80), cr))
        if m is None:
            return None
        patch = img[max(0, m.y):min(img.shape[0], m.y + m.h), max(0, m.x):min(img.shape[1], m.x + m.w)]
        if patch.size:
            hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
            if float(hsv[:, :, 1].mean()) < 50.0:
                return None
        return int(m.center[0]), int(m.center[1])

    def step5_tianmo_moku(self, hwnd, dry_run: bool) -> None:
        self.log("INFO", "—— 第 5 步：天魔入侵 · 魔窟觅宝（勾选跳过动画 + 寻觅至次数用完） ——")
        if not self._run_timed("进入天魔入侵与魔窟觅宝", self._enter_moku, hwnd, dry_run):
            self.log("ERROR", "未能进入「魔窟觅宝」，跳过第 5 步并回主页")
            self.ensure_mxz_main(hwnd, dry_run, attempts=3)
            return

        self._run_timed("检查跳过动画勾选", self._ensure_skip_anim, hwnd, dry_run)
        used = 0
        max_attempts = 11  # 最多 7 次初始次数 + 容错余量，绝不死循环
        attempt = 0
        while attempt < max_attempts:
            self._check_stop()
            attempt += 1
            action, used = self._run_timed(
                f"寻觅第 {used + 1} 次（领取+关窗+核对次数）", self._do_one_xunmi, hwnd, dry_run, used,
            )
            if action == "break":
                break

        self.log("INFO", f"魔窟觅宝阶段结束：本次共完成 {used} 次有效寻觅")
        self._run_timed("退出魔窟觅宝返回主页", self._leave_moku_to_main, hwnd, dry_run)
        self.log("SUCCESS", "「天魔入侵 · 魔窟觅宝」子任务完成，已回到灭星舟主界面")

    def _do_one_xunmi(self, hwnd, dry_run: bool, used: int) -> tuple[str, int]:
        img, cr = self._grab(hwnd)
        if self._is_reward_overlay(img, cr):
            self._click_blank_close(cr, hwnd, dry_run, "关闭魔窟觅宝残留奖励弹窗（左下返回图标）")
            self._sleep(0.6, dry_run=dry_run)
            return "continue", used
        if not self._is_in_moku(img, cr):
            self.log("WARN", "当前不在魔窟觅宝界面，尝试重新进入…")
            if not self._enter_moku(hwnd, dry_run):
                return "break", used
            return "continue", used

        rem = self._moku_remaining(img, cr)
        if rem == 0:
            self.log("INFO", "魔窟觅宝剩余次数为 0，本轮觅宝已结束")
            return "break", used
        gold_pt = self._find_gold_xunmi(img, cr)
        if gold_pt is None:
            self.log("INFO", f"「寻觅」按钮已变灰或不可点击（识别剩余 {rem if rem is not None else '未知'} 次），结束魔窟觅宝")
            return "break", used

        self._click(gold_pt[0], gold_pt[1], cr, hwnd, dry_run, f"「寻觅」金色按钮(第 {used + 1} 次)")
        deadline = time.monotonic() + 8.0
        while True:
            self._check_stop()
            ims, crs = self._grab(hwnd)
            if self._is_reward_overlay(ims, crs):
                break
            if time.monotonic() >= deadline:
                break
            self._sleep(0.35, dry_run=dry_run)

        im0, cr0 = self._grab(hwnd)
        self._click_blank_close(cr0, hwnd, dry_run, f"第 {used + 1} 次寻觅后点左下返回图标关闭奖励窗口")
        for _ in range(3):
            self._sleep(0.6, dry_run=dry_run)
            imc, crc = self._grab(hwnd)
            if not self._is_reward_overlay(imc, crc):
                break
            self._click_blank_close(crc, hwnd, dry_run, "奖励窗口未关闭，再点左下返回图标位")

        im_after, cr_after = self._grab(hwnd)
        if not self._is_in_moku(im_after, cr_after):
            self.log("WARN", "关闭奖励窗口后已离开魔窟觅宝页面，结束剩余寻觅（已完成部分有效）")
            return "break", used
        after_rem = self._moku_remaining(im_after, cr_after)
        if rem is not None and after_rem is not None:
            if after_rem >= rem:
                self.log("WARN", f"寻觅后剩余次数未减少（仍为 {after_rem}），可能道具不足或已达上限，结束魔窟觅宝")
                return "break", used
            used += 1
            self.log("SUCCESS", f"魔窟觅宝第 {used} 次完成（剩余次数 {rem} → {after_rem}）")
        else:
            used += 1
            self.log("SUCCESS", f"魔窟觅宝第 {used} 次寻觅完成（当前剩余识别值 {after_rem}）")
        return "done", used

    def _leave_moku_to_main(self, hwnd, dry_run: bool) -> None:
        # 逐级返回：魔窟觅宝 → 天魔入侵 → 灭星舟主界面
        # 每级点击左下返回箭头后只等「本层左上角小标题消失」（300×80 窄 ROI 约 0.04s/次），一离开立刻下一层
        reached_main = False
        for _ in range(5):
            self._check_stop()
            img_b, cr_b = self._grab(hwnd)
            in_moku = self._is_in_moku(img_b, cr_b)
            in_tm = False if in_moku else self._is_in_tianmo(img_b, cr_b)
            if not in_moku and not in_tm:
                if self._is_mxz_main_scene(img_b, cr_b):
                    reached_main = True
                break
            self._click_blank_close(cr_b, hwnd, dry_run, "点击左下返回图标退出子界面")
            if in_moku:
                self._poll_until(hwnd, lambda im, cr: not self._is_in_moku(im, cr), timeout=1.5, dry_run=dry_run, interval=0.22)
            elif in_tm:
                self._poll_until(hwnd, lambda im, cr: not self._is_in_tianmo(im, cr), timeout=1.5, dry_run=dry_run, interval=0.22)
        if not reached_main:
            self.ensure_mxz_main(hwnd, dry_run, attempts=3)


def _configure_mxz_runner(executor, settings: dict, dry_run: bool) -> MxzDailyRunner:
    runner = MxzDailyRunner(executor)
    runner._dry_run = dry_run
    tp = dict(settings.get("task_params") or {})
    try:
        runner._interval_scale = max(0.15, min(3.0, float(tp.get("interval_scale", 1.0) or 1.0)))
    except Exception:
        runner._interval_scale = 1.0
    try:
        runner._post_click_sleep = max(0.05, min(3.0, float(tp.get("post_click_sleep", 0.35) or 0.35)))
    except Exception:
        runner._post_click_sleep = 0.35
    raw_roi = tp.get("ocr_roi")
    if tp.get("ocr_roi_enabled") and isinstance(raw_roi, (list, tuple)) and len(raw_roi) == 4 and int(raw_roi[2]) > 8 and int(raw_roi[3]) > 8:
        runner._user_ocr_roi_ref = (int(raw_roi[0]), int(raw_roi[1]), int(raw_roi[2]), int(raw_roi[3]))
        runner.log("INFO", f"已启用限定 OCR 识别区域 {runner._user_ocr_roi_ref}（优先在该区域找文字以加快识别）")
    if runner._interval_scale != 1.0 or runner._post_click_sleep != 0.35:
        runner.log("INFO", f"应用任务点击参数：点击后间隔 {runner._post_click_sleep:.2f}s，内置等待倍率 {runner._interval_scale:.2f}，鼠标移动 {settings.get('move_duration')}s")
    return runner


def run_builtin_task(builtin_key: str, executor, hwnd: int | None, settings: dict, dry_run: bool = False) -> dict:
    """执行指定的内置任务或内置子任务（供 MacroRunnerThread 后台调用）。"""
    from .runner import MacroAbort

    # 绑定 settings 供 activate 判断
    executor.settings_auto_activate = lambda _h: bool(settings.get("auto_activate_window", True)) and not dry_run

    if builtin_key in ("mxz_daily",) + BUILTIN_SUB_KEYS:
        runner = _configure_mxz_runner(executor, settings, dry_run)
        runner._task_key = builtin_key
        title = BUILTIN_MAP[builtin_key]["name"]
        runner.log("INFO", f"========== 开始内置任务：{title} ==========")
        try:
            if builtin_key == "mxz_daily":
                # 兼容整体入口：一次跑完整五步
                runner.step1_close_announcements(hwnd, dry_run)
                runner._check_stop()
                runner.step2_collect_red_bags(hwnd, dry_run)
                runner._check_stop()
                runner.step3_collect_yellow_rewards(hwnd, dry_run)
                runner._check_stop()
                runner.step4_daqian_gujie(hwnd, dry_run)
                runner._check_stop()
                runner.step5_tianmo_moku(hwnd, dry_run)
            elif builtin_key == "mxz_daqian":
                runner.step1_close_announcements(hwnd, dry_run)
                runner._check_stop()
                runner.step4_daqian_gujie(hwnd, dry_run)
            elif builtin_key == "mxz_tianmo":
                runner.step1_close_announcements(hwnd, dry_run)
                runner._check_stop()
                runner.step5_tianmo_moku(hwnd, dry_run)
            elif builtin_key == "mxz_idle":
                runner.step1_close_announcements(hwnd, dry_run)
                runner._check_stop()
                runner.step2_collect_red_bags(hwnd, dry_run)
                runner._check_stop()
                runner.step3_collect_yellow_rewards(hwnd, dry_run)
                runner.ensure_mxz_main(hwnd, dry_run, attempts=2)
                runner.log("SUCCESS", "「挂机收益领取（红袋 / 底蕴 / 储物袋）」子任务完成，已回到灭星舟主界面")
            runner._check_stop()
        except MacroAbort:
            runner.log("WARN", "任务已被手动停止（F9 / 停止按钮），立即停止后续所有操作与点击")
            return {"done": 0, "failed": 0, "executed": 0, "aborted": True, "builtin_key": builtin_key}
        return {"done": 1, "failed": 0, "executed": 1, "builtin_key": builtin_key}

    meta = BUILTIN_MAP.get(builtin_key)
    name = meta["name"] if meta else builtin_key
    raise BuiltinTaskError(f"内置任务「{name}」尚未开放执行")
