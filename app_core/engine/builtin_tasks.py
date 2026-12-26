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

DF_SUBTASKS = [
    {
        "key": "df_yunwei",
        "name": "云尾助手（四大助手计划）",
        "desc": "坊市、商人执行计划并等待完成；炼丹、炼器启动后不等待炼完直接下一项；最后返回洞府主界面",
        "implemented": True,
    },
    {
        "key": "df_dongtian",
        "name": "洞天收益与宝典领取",
        "desc": "洞天主页右下黄圆「一键收获」有才领并点空白关闭 → 右上「洞天宝典」每日一键领取（已领取跳过）→ 回洞府主界面",
        "implemented": True,
    },
    {
        "key": "df_yinshen",
        "name": "阴神玉页每日领取",
        "desc": "进入洞府阴神主页 → 右上「阴神玉页」每日一键领取（已领取无反应自动返回）→ 回到洞府主界面",
        "implemented": True,
    },
    {
        "key": "df_hunfan",
        "name": "魂幡炼魂塔收益与放入",
        "desc": "炼魂塔右上角有「领取加速」则领 → 点最上方已炼化魂魄全领奖励 → 右下黄色「一键放入」补魂 → 回洞府主界面",
        "implemented": True,
    },
    {
        "key": "df_biguan",
        "name": "闭关修炼（聚灵石与凝神露）",
        "desc": "修炼主页进闭关 → 聚灵石不足自动结束 → 首次紫/蓝/绿、后续蓝/绿凝神露 → 跳动画点主灵气球、等小球自动吸附（默认 6 次，可在下方调整）",
        "implemented": True,
    },
    {
        "key": "df_xiuwei",
        "name": "修为灵气球收集（滑动领取）",
        "desc": "进入修炼主页 → 角色上方累计修为灵气球用鼠标按住左键从左往右连续上下滑动、来回两次领完 → 回洞府主界面",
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
        "desc": "大功能总开关控制下方全部小任务；也可展开后单独勾选要执行的小任务",
        "implemented": True,
        "subtasks": DF_SUBTASKS,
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
for _parent_key, _parent_title, _subs in (
    ("mxz_daily", "灭星舟", MXZ_SUBTASKS),
    ("df_daily", "洞府", DF_SUBTASKS),
):
    for _sub in _subs:
        BUILTIN_MAP[_sub["key"]] = {
            **_sub,
            "name": f"{_parent_title} · {_sub['name']}",
            "short_name": _sub["name"],
            "parent": _parent_key,
        }
MXZ_SUB_KEYS = tuple(s["key"] for s in MXZ_SUBTASKS)
DF_SUB_KEYS = tuple(s["key"] for s in DF_SUBTASKS)
BUILTIN_SUB_KEYS = MXZ_SUB_KEYS + DF_SUB_KEYS
MXZ_PARENT_KEY = "mxz_daily"

MXZ_TEMPLATE_DIR = TEMPLATE_DIR / "reference" / "灭星舟" / "识别模板"
DF_TEMPLATE_DIR = TEMPLATE_DIR / "reference" / "洞府" / "识别模板"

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


class DongfuDailyRunner(MxzDailyRunner):
    """洞府板块 · 云尾助手四大助手每日计划（坊市/商人等待完成，炼丹/炼器启动后不等炼完）。"""

    # (模块显示名, 云尾主页卡片参考 y 坐标, 是否原地等待执行完成)
    MODULES = [
        ("坊市助手", 240, True),
        ("商人助手", 355, True),
        ("炼丹助手", 470, False),
        ("炼器助手", 586, False),
    ]
    WAIT_BUY_TIMEOUT_S = 90.0  # 坊市/商人等待完成业务超时秒数（不随参数缩放缩短，防止误判）

    def __init__(self, executor, template_dir=None, ocr_fn=None) -> None:
        super().__init__(executor, template_dir=template_dir or DF_TEMPLATE_DIR, ocr_fn=ocr_fn)

    def _tpl(self, fname: str) -> np.ndarray | None:
        """优先在洞府识别模板目录找；共用模板（如确认按钮、返回箭头、灭星舟底栏）自动回退到灭星舟目录。"""
        if fname in self._tpl_cache:
            return self._tpl_cache[fname]
        p = self.template_dir / fname
        if not p.exists() and (MXZ_TEMPLATE_DIR / fname).exists():
            p = MXZ_TEMPLATE_DIR / fname
        if not p.exists():
            self.log("WARN", f"识别模板缺失：{fname}（将尝试 OCR 兜底）")
            self._tpl_cache[fname] = None
            return None
        arr = imread_unicode(p)
        self._tpl_cache[fname] = arr
        return arr

    # ---------- 轻量状态识别（小 ROI OCR，单次约 0.03~0.06s） ----------
    def _ocr_text_in(self, img, cr, ref_roi: tuple[int, int, int, int]) -> str:
        items = self._ocr(img, roi=self._scale_roi(ref_roi, cr))
        return "".join(_compact(getattr(x, "text", "")) for x in items)

    def _yunwei_home_open(self, img, cr) -> bool:
        return "云尾助手" in self._ocr_text_in(img, cr, (590, 95, 400, 70))

    def _current_yunwei_module(self, img, cr) -> str | None:
        """当前位于哪个云尾子助手模块页（不在模块页返回 None）。"""
        txt = self._ocr_text_in(img, cr, (680, 195, 240, 55))
        for mod, _, _ in self.MODULES:
            if mod in txt:
                return mod
        return None

    def _plan_match(self, img, cr, threshold: float = 0.92):
        return self._find_tpl(
            img, "云尾助手-执行计划按钮.png", threshold=threshold,
            roi=self._scale_roi((760, 775, 205, 120), cr),
        )

    def _btn_state(self, img, cr) -> tuple[str, str, tuple[int, int]]:
        """判断底部按钮状态：ready=执行计划可点 / running=中止计划执行中 / done=再次购买或再次炼丹已完成 / unknown。"""
        btn_txt = self._ocr_text_in(img, cr, (770, 775, 190, 105))
        pm = self._plan_match(img, cr, 0.92)
        center = pm.center if pm is not None else self._ref_to_client(861, 853, cr)
        if any(k in btn_txt for k in ("再次购买", "再次炼丹", "再次炼器", "执行完成")):
            return "done", btn_txt, center
        if "中止计划" in btn_txt:
            return "running", btn_txt, center
        if "执行计划" in btn_txt or pm is not None:
            return "ready", btn_txt, center
        # OCR 未读出按钮字时按低分模板分兜底：完成态约 0.60，执行中约 0.82
        pm_low = self._find_tpl(
            img, "云尾助手-执行计划按钮.png", threshold=0.55,
            roi=self._scale_roi((760, 775, 205, 120), cr),
        )
        if pm_low is not None and pm_low.score < 0.70:
            return "done", btn_txt or "再次执行", pm_low.center
        return "unknown", btn_txt, center

    def _find_confirm_btn(self, img, cr):
        return self._find_tpl(
            img, "确认按钮_金色.png", threshold=0.88,
            roi=self._scale_roi((880, 500, 230, 120), cr),
        )

    def _is_confirm_open(self, img, cr) -> bool:
        if self._find_confirm_btn(img, cr) is not None:
            return True
        return "确认按该计划执行" in self._ocr_text_in(img, cr, (640, 230, 450, 260))

    def _is_dongfu_main(self, img, cr) -> bool:
        if self._yunwei_home_open(img, cr):
            return False
        if self._current_yunwei_module(img, cr) is not None:
            return False
        main_txt = self._ocr_text_in(img, cr, (480, 330, 980, 420))
        if not any(k in main_txt for k in ("历练", "洞天", "识海")):
            return False
        bottom_txt = self._ocr_text_in(img, cr, (480, 890, 740, 70))
        return "灭星舟" in bottom_txt and any(k in bottom_txt for k in ("聚仙城", "宗门", "功法"))

    # ---------- 页面导航与恢复 ----------
    def ensure_dongfu_main(self, hwnd, dry_run: bool, max_steps: int = 12) -> bool:
        for _ in range(max_steps):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_dongfu_main(img, cr):
                return True
            if self._yunwei_home_open(img, cr) or self._current_yunwei_module(img, cr) is not None:
                self._click_blank_close(cr, hwnd, dry_run, "点击左下返回图标退出云尾助手界面")
                self._sleep(0.8, dry_run=dry_run)
                continue
            m_back = self._find_tpl(img, "返回箭头_大千古界.png", threshold=0.78, roi=self._scale_roi((560, 860, 200, 110), cr))
            if m_back is not None:
                self._click(m_back.center[0], m_back.center[1], cr, hwnd, dry_run, "左下角「返回」箭头退出子页面")
                self._sleep(0.8, dry_run=dry_run)
                continue
            bottom_items = self._ocr(img, roi=self._scale_roi((480, 890, 740, 70), cr))
            mx_it, _ = self._find_text(bottom_items, "灭星舟")
            if mx_it is not None:
                # 「洞府」位于底部「灭星舟」左侧约 72px（七栏等距约 73px）
                cx = mx_it.center_x - int(round(72 * (cr.width / REF_W)))
                self._click(cx, self._ref_to_client(0, 885, cr)[1], cr, hwnd, dry_run, "底部「洞府」标签")
                self._sleep(1.0, dry_run=dry_run)
                continue
            self._click_blank_close(cr, hwnd, dry_run, "清理残留弹窗（左下返回位置）")
            self._sleep(0.7, dry_run=dry_run)
        img, cr = self._grab(hwnd)
        ok = self._is_dongfu_main(img, cr)
        if not ok:
            self.log("WARN", "多次尝试后未能完全确认回到洞府主界面")
        return ok

    def _ensure_yunwei_home(self, hwnd, dry_run: bool) -> bool:
        for _ in range(3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._yunwei_home_open(img, cr):
                return True
            self._click_blank_close(cr, hwnd, dry_run, "点击左下返回图标回到云尾助手主页")
            if self._poll_until(hwnd, self._yunwei_home_open, timeout=2.0, dry_run=dry_run, interval=0.25):
                return True
        return self._yunwei_home_open(*self._grab(hwnd))

    def step1_open_yunwei(self, hwnd, dry_run: bool) -> bool:
        self.log("INFO", "1. 回到洞府主界面并点击右侧「云尾助手」入口")
        if not self.ensure_dongfu_main(hwnd, dry_run):
            self.log("WARN", "未完全确认处于洞府主界面，仍尝试定位云尾助手入口")
        for attempt in range(1, 4):
            self._check_stop()
            img, cr = self._grab(hwnd)
            m = self._find_tpl(img, "云尾助手.png", threshold=0.50, roi=self._scale_roi((1520, 170, 200, 170), cr))
            if m is not None:
                self._click(m.center[0], m.center[1], cr, hwnd, dry_run, f"「云尾助手」小人图标(模板 {m.score:.2f})")
            else:
                self._click_ref(1682, 255, cr, hwnd, dry_run, "「云尾助手」入口(参考坐标)")
            if self._poll_until(hwnd, self._yunwei_home_open, timeout=4.0, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「云尾助手」主页")
                return True
            self.log("WARN", f"第 {attempt} 次点击云尾助手入口未打开面板，重试")
        return False

    def _enter_module(self, hwnd, dry_run: bool, mod: str, ref_y: int) -> bool:
        if not self._ensure_yunwei_home(hwnd, dry_run):
            self.log("WARN", "未回到云尾助手主页，尝试重新打开云尾助手")
            if not self.step1_open_yunwei(hwnd, dry_run):
                return False
        for attempt in range(1, 3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            items = self._ocr(img, roi=self._scale_roi((590, 180, 540, 560), cr))
            hit = None
            for it in items:
                if mod in _compact(getattr(it, "text", "")):
                    hit = it
                    break
            if hit is not None:
                self._click(hit.center_x, hit.center_y, cr, hwnd, dry_run, f"云尾主页「{mod}」卡片")
            else:
                self._click_ref(714, ref_y, cr, hwnd, dry_run, f"云尾主页「{mod}」卡片(参考坐标)")
            if self._poll_until(
                hwnd, lambda im, cr2, m=mod: self._current_yunwei_module(im, cr2) == m,
                timeout=3.5, dry_run=dry_run, interval=0.25,
            ):
                self.log("INFO", f"已进入「{mod}」板块")
                return True
            self.log("WARN", f"第 {attempt} 次进入「{mod}」未确认成功，返回重试")
            self._back_to_yunwei_home(hwnd, dry_run)
        return False

    def _run_module_start(self, hwnd, dry_run: bool, mod: str) -> str:
        """点击「执行计划」并在提示框点金色「确定」；绝不点左侧蓝色取消或「再次购买/再次炼丹」重复消耗。"""
        img, cr = self._grab(hwnd)
        st, btxt, bcenter = self._btn_state(img, cr)
        if st == "done":
            self.log("INFO", f"「{mod}」按钮当前为「{btxt}」，今日计划已执行过，不重复点击再次购买/炼丹，跳过")
            return "already_done"
        if st == "running":
            self.log("INFO", f"「{mod}」当前已在执行中（按钮「{btxt}」），接续处理")
            return "running"
        if st != "ready":
            self.log("WARN", f"「{mod}」未明确识别到「执行计划」按钮（按钮区识别文字：{btxt or '空'}），为避免误点跳过")
            return "not_found"

        self._click(bcenter[0], bcenter[1], cr, hwnd, dry_run, f"{mod}「执行计划」金色按钮")
        has_cfm = self._poll_until(hwnd, self._is_confirm_open, timeout=3.5, dry_run=dry_run, interval=0.2)
        if not has_cfm:
            img2, cr2 = self._grab(hwnd)
            st2, btxt2, _ = self._btn_state(img2, cr2)
            if st2 == "running":
                self.log("INFO", f"「{mod}」未弹确认框但已直接开始执行")
                return "running"
            if st2 == "done":
                return "already_done"
            self.log("WARN", f"「{mod}」点击执行计划后未出现确认窗口（当前按钮：{btxt2 or '未知'}）")
            return "no_confirm"

        img_c, cr_c = self._grab(hwnd)
        summary = self._ocr_text_in(img_c, cr_c, (660, 325, 410, 120))
        if summary:
            self.log("INFO", f"{mod}确认提示：{summary}")

        for attempt in range(1, 4):
            self._check_stop()
            img_d, cr_d = self._grab(hwnd)
            mc = self._find_confirm_btn(img_d, cr_d)
            if mc is not None:
                self._click(mc.center[0], mc.center[1], cr_d, hwnd, dry_run, f"{mod}确认弹窗右侧金色「确定」按钮")
            else:
                self._click_ref(993, 554, cr_d, hwnd, dry_run, f"{mod}确认弹窗「确定」(参考坐标)")
            if self._poll_until(hwnd, lambda im, cr2: not self._is_confirm_open(im, cr2), timeout=2.8, dry_run=dry_run, interval=0.2):
                self._sleep(0.5, dry_run=dry_run)
                return "started"
            self.log("WARN", f"{mod}确认弹窗第 {attempt} 次点击后仍未关闭，重试")

        self.log("WARN", f"{mod}确认弹窗多次点击后未关闭，点击左下返回位置退出该确认框以防卡住")
        img_e, cr_e = self._grab(hwnd)
        self._click_blank_close(cr_e, hwnd, dry_run, "关闭未响应的确认弹窗")
        self._sleep(0.5, dry_run=dry_run)
        return "no_confirm"

    def _wait_buy_finished(self, hwnd, dry_run: bool, mod: str) -> bool:
        deadline = time.monotonic() + self.WAIT_BUY_TIMEOUT_S
        retried = False
        while True:
            self._check_stop()
            img, cr = self._grab(hwnd)
            st, btxt, _ = self._btn_state(img, cr)
            if st == "done":
                self.log("SUCCESS", f"「{mod}」已执行完成（按钮已变为「{btxt}」）")
                return True
            if st == "ready" and not retried:
                retried = True
                self.log("WARN", f"「{mod}」按钮仍显示「执行计划」，可能上次确认未生效，补点一次执行计划")
                self._run_module_start(hwnd, dry_run, mod)
            if time.monotonic() >= deadline:
                self.log("WARN", f"「{mod}」等待 {int(self.WAIT_BUY_TIMEOUT_S)}s 仍未完成（可能次数较多），不再原地死等，返回继续后续任务")
                return False
            self._sleep(0.6, dry_run=dry_run, scale=False)

    def _confirm_background_started(self, hwnd, dry_run: bool, mod: str) -> None:
        img, cr = self._grab(hwnd)
        st, btxt, _ = self._btn_state(img, cr)
        if st in ("running", "done"):
            self.log("SUCCESS", f"「{mod}」计划已启动/完成（当前按钮：{btxt}），按规则不在此等待长时间炼制，直接继续下一项")
        else:
            self.log("INFO", f"「{mod}」已提交执行指令，按规则不在该页等待炼制完成，直接继续下一项")

    def _back_to_yunwei_home(self, hwnd, dry_run: bool) -> bool:
        for _ in range(3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._yunwei_home_open(img, cr):
                return True
            self._click_blank_close(cr, hwnd, dry_run, "点击左下返回图标返回云尾助手主页")
            if self._poll_until(hwnd, self._yunwei_home_open, timeout=2.2, dry_run=dry_run, interval=0.25):
                return True
        return False

    def _finish_return_dongfu(self, hwnd, dry_run: bool) -> None:
        img, cr = self._grab(hwnd)
        if self._yunwei_home_open(img, cr):
            self._click_blank_close(cr, hwnd, dry_run, "从云尾助手主页点击左下返回图标回洞府主界面")
            self._poll_until(hwnd, lambda im, cr2: not self._yunwei_home_open(im, cr2), timeout=2.2, dry_run=dry_run, interval=0.25)
        self.ensure_dongfu_main(hwnd, dry_run)

    def run_yunwei_daily(self, hwnd, dry_run: bool) -> bool:
        self.log("INFO", "—— 洞府 · 云尾助手：坊市/商人/炼丹/炼器 四大助手计划 ——")
        ok_open = self._run_timed("打开云尾助手主页", self.step1_open_yunwei, hwnd, dry_run)
        if not ok_open:
            self.log("ERROR", "未能打开「云尾助手」，跳过本次洞府小任务并尝试回到洞府主界面")
            self._run_timed("返回洞府主界面", self._finish_return_dongfu, hwnd, dry_run)
            return False

        for mod, ref_y, need_wait in self.MODULES:
            self._check_stop()
            entered = self._run_timed(f"进入{mod}", self._enter_module, hwnd, dry_run, mod, ref_y)
            if not entered:
                self.log("WARN", f"未能进入「{mod}」，跳过该模块继续下一个")
                self._run_timed(f"返回云尾主页（{mod}跳过）", self._back_to_yunwei_home, hwnd, dry_run)
                continue
            outcome = self._run_timed(f"{mod}：执行计划并确定", self._run_module_start, hwnd, dry_run, mod)
            if outcome in ("started", "running"):
                if need_wait:
                    self._run_timed(f"{mod}：等待执行完成", self._wait_buy_finished, hwnd, dry_run, mod)
                else:
                    self._run_timed(f"{mod}：确认已启动（不等待炼完）", self._confirm_background_started, hwnd, dry_run, mod)
            self._run_timed(f"返回云尾主页（{mod}）", self._back_to_yunwei_home, hwnd, dry_run)

        self._run_timed("返回洞府主界面", self._finish_return_dongfu, hwnd, dry_run)
        self.log("SUCCESS", "「洞府 · 云尾助手（四大助手计划）」子任务完成，已回到洞府主界面")
        return True


class DongtianRunner(DongfuDailyRunner):
    """洞府板块 · 洞天每日任务（一键收获挂机收益 + 洞天宝典每日领取）。"""

    # 右上角「洞天宝典」图标参考中心（标签「洞天宝典」在其下方约 (1098,225)）
    BAODIAN_ICON_REF = (1088, 198)
    # 洞天宝典内蓝色「一键领取」按钮参考中心
    CLAIM_ALL_REF = (717, 827)
    # 一键收获黄色圆钮检测 ROI（有黄圆按钮模板分 ~1.0，领完消失后 <0.30）
    HARVEST_ROI = (990, 650, 145, 140)

    # ---------- 轻量页面特征识别 ----------
    def _in_dongtian_home(self, img, cr) -> bool:
        if self._yunwei_home_open(img, cr):
            return False
        txt = self._ocr_text_in(img, cr, (640, 10, 260, 55))
        return "琳琅洞天" in txt or "洞天" in txt.replace("宝典", "")

    def _in_baodian(self, img, cr) -> bool:
        # OCR 有时把标题旁问号图标读成「洞天宝典？」，用子串包含判断
        return "洞天宝典" in self._ocr_text_in(img, cr, (600, 0, 360, 65))

    def _is_reward_overlay(self, img, cr) -> bool:
        """洞天/宝典领取后的「恭喜获得」奖励弹窗（小长条 OCR 约 0.05s）。"""
        t1 = self._ocr_text_in(img, cr, (680, 165, 380, 85))
        if "恭喜获得" in t1 or "恭喜" in t1 and "获得" in t1:
            return True
        t2 = self._ocr_text_in(img, cr, (680, 900, 380, 60))
        return "点击空白" in t2 or "空白处关闭" in t2

    def _find_harvest_btn(self, img, cr):
        return self._find_tpl(img, "洞天-一键收货按钮.png", threshold=0.78, roi=self._scale_roi(self.HARVEST_ROI, cr))

    def _close_reward_overlay_if_open(self, hwnd, dry_run: bool, context: str, max_rounds: int = 3) -> bool:
        """仅在确认奖励弹窗还开着时才点 (640,922)，避免在普通页面上误退子系统。"""
        for _ in range(max_rounds):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if not self._is_reward_overlay(img, cr):
                return True
            self._click_blank_close(cr, hwnd, dry_run, f"{context}：点空白处关闭奖励弹窗")
            self._poll_until(hwnd, lambda im, cr2: not self._is_reward_overlay(im, cr2), timeout=1.8, dry_run=dry_run, interval=0.2)
        img, cr = self._grab(hwnd)
        return not self._is_reward_overlay(img, cr)

    # ---------- 洞天入口与宝典入口 ----------
    def _enter_dongtian_home(self, hwnd, dry_run: bool) -> bool:
        if not self.ensure_dongfu_main(hwnd, dry_run):
            self.log("WARN", "未能完全确认在洞府主界面，仍尝试定位「琳琅洞天」入口")
        for attempt in range(1, 3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            items = self._ocr(img, roi=self._scale_roi((480, 330, 980, 420), cr))
            label = None
            for it in items:
                t = _compact(getattr(it, "text", ""))
                if "琳琅洞天" in t:
                    label = it
                    break
            if label is None:
                for it in items:
                    if "洞天" in _compact(getattr(it, "text", "")):
                        label = it
                        break
            _, sy = self._sx_sy(cr)
            if label is not None:
                # 洞天入口为标签正上方的发光树形门户图标（约标签上方 62px），点击图标中心最稳
                click_x, click_y = label.center_x, label.center_y - int(round(62 * sy))
                desc = "洞府主界面「琳琅洞天」门户图标"
            else:
                click_x, click_y = self._ref_to_client(935, 625, cr)
                desc = "洞府主界面「琳琅洞天」入口(参考坐标)"
            self._click(click_x, click_y, cr, hwnd, dry_run, desc)
            if self._poll_until(hwnd, self._in_dongtian_home, timeout=4.0, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「洞天」主界面")
                return True
            self.log("WARN", f"第 {attempt} 次点击进入洞天未确认成功，重试")
        return False

    def _enter_baodian(self, hwnd, dry_run: bool) -> bool:
        img0, cr0 = self._grab(hwnd)
        if self._in_baodian(img0, cr0):
            return True
        if not self._in_dongtian_home(img0, cr0):
            if not self._enter_dongtian_home(hwnd, dry_run):
                return False
        for attempt in range(1, 3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            items = self._ocr(img, roi=self._scale_roi((1010, 195, 130, 65), cr))
            it_label, _ = self._find_text(items, "洞天宝典")
            if it_label is not None:
                _, sy = self._sx_sy(cr)
                # 文字标签上方图标中心（实测约 (1088,198)）
                self._click(it_label.center_x - int(round(10 * (cr.width / REF_W))), it_label.center_y - int(round(27 * sy)), cr, hwnd, dry_run, "右上角「洞天宝典」图标")
            else:
                self._click_ref(self.BAODIAN_ICON_REF[0], self.BAODIAN_ICON_REF[1], cr, hwnd, dry_run, "右上角「洞天宝典」图标(参考坐标)")
            if self._poll_until(hwnd, self._in_baodian, timeout=4.0, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「洞天宝典」界面")
                return True
            self.log("WARN", f"第 {attempt} 次点击洞天宝典图标未确认进入，重试")
        return False

    # ---------- 两项核心操作 ----------
    def _step_harvest_idle_reward(self, hwnd, dry_run: bool) -> None:
        img, cr = self._grab(hwnd)
        mh = self._find_harvest_btn(img, cr)
        if mh is None:
            self.log("INFO", "洞天右下角未识别到黄色圆形「一键收获」按钮（挂机收益暂不可领取或已领过），跳过收货")
            self._sleep(0.15, dry_run=dry_run)
            return
        self.log("INFO", f"识别到洞天右下角「一键收获」黄色按钮（匹配分 {mh.score:.2f}，位置 {mh.center}），点击领取挂机收益")
        self._click(mh.center[0], mh.center[1], cr, hwnd, dry_run, "洞天右下角黄色「一键收获」按钮")
        got_popup = self._poll_until(hwnd, self._is_reward_overlay, timeout=4.5, dry_run=dry_run, interval=0.25)
        if got_popup:
            self._close_reward_overlay_if_open(hwnd, dry_run, "一键收获")
            self._sleep(0.3, dry_run=dry_run)
            self.log("SUCCESS", "洞天挂机收益已领取，奖励弹窗已点空白关闭")
        else:
            self.log("INFO", "点击「一键收获」后未弹出奖励窗口（收益可能已被领完），不额外乱点页面")

    def _red_dot_pixels(self, img, cr) -> int:
        """洞天宝典「一键领取」按钮右上角红点像素计数（未领实测 ~229，领完为 0）。"""
        sx, sy = self._sx_sy(cr)
        x1, y1 = int(round(790 * sx)), int(round(780 * sy))
        x2, y2 = int(round(830 * sx)), int(round(820 * sy))
        x2, y2 = min(img.shape[1], x2), min(img.shape[0], y2)
        if x2 - x1 < 5 or y2 - y1 < 5:
            return 0
        import cv2

        hsv = cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
        mask = cv2.bitwise_or(cv2.inRange(hsv, (0, 150, 140), (10, 255, 255)), cv2.inRange(hsv, (170, 150, 140), (180, 255, 255)))
        return int((mask > 0).sum())

    def _do_baodian_claim(self, hwnd, dry_run: bool) -> None:
        img, cr = self._grab(hwnd)
        red_cnt = self._red_dot_pixels(img, cr)
        sx, sy = self._sx_sy(cr)
        min_red = int(round(40 * sx * sy))
        if red_cnt >= min_red:
            self.log("INFO", f"「洞天宝典」一键领取右上角有红点（红像素 {red_cnt}，今日奖励未领取），点击「一键领取」")
            wait_timeout = 4.5
        else:
            self.log("INFO", f"「一键领取」右上角无红点（红像素 {red_cnt}，可能今日已领取）；按规则点击一次验证，已领取时无反应")
            wait_timeout = 2.4

        bx, by = self._ref_to_client(self.CLAIM_ALL_REF[0], self.CLAIM_ALL_REF[1], cr)
        self._click(bx, by, cr, hwnd, dry_run, "洞天宝典左下蓝色「一键领取」按钮")

        got = self._poll_until(hwnd, self._is_reward_overlay, timeout=wait_timeout, dry_run=dry_run, interval=0.22)
        if got:
            ok_close = self._close_reward_overlay_if_open(hwnd, dry_run, "洞天宝典一键领取")
            self._sleep(0.3, dry_run=dry_run)
            if ok_close:
                self.log("SUCCESS", "洞天宝典每日奖励已领取并点空白关闭弹窗")
            else:
                self.log("WARN", "洞天宝典奖励弹窗未完全关闭，收尾阶段将继续处理")
        else:
            self.log("INFO", "点击「一键领取」后无奖励弹窗反应，确认今日已领取过或暂无可领奖励")

    def _finish_dongtian_to_main(self, hwnd, dry_run: bool) -> None:
        # 从洞天宝典/洞天主页逐级点左下返回图标退出到洞府主界面（每次点击前确认仍在这两层页面，绝不多点误切底栏）
        for _ in range(5):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_reward_overlay(img, cr):
                self._click_blank_close(cr, hwnd, dry_run, "清理残留奖励弹窗")
                self._sleep(0.4, dry_run=dry_run)
                continue
            in_bd = self._in_baodian(img, cr)
            in_dt = False if in_bd else self._in_dongtian_home(img, cr)
            if in_bd or in_dt:
                self._click_blank_close(cr, hwnd, dry_run, "点击左下返回图标退出洞天/宝典页面")
                self._poll_until(
                    hwnd,
                    (lambda im, cr2: not self._in_baodian(im, cr2)) if in_bd else (lambda im, cr2: not self._in_dongtian_home(im, cr2)),
                    timeout=2.2, dry_run=dry_run, interval=0.25,
                )
                continue
            break
        self.ensure_dongfu_main(hwnd, dry_run)

    def run_dongtian_daily(self, hwnd, dry_run: bool) -> bool:
        self.log("INFO", "—— 洞府 · 洞天任务（右下一键收获 + 右上洞天宝典每日领取） ——")
        entered = self._run_timed("识别并进入洞天", self._enter_dongtian_home, hwnd, dry_run)
        if not entered:
            self.log("ERROR", "未能进入「洞天」界面，跳过洞天本次任务并返回洞府主界面")
            self._run_timed("返回洞府主界面", self._finish_dongtian_to_main, hwnd, dry_run)
            return False

        self._run_timed("洞天：检查右下一键收获并领取", self._step_harvest_idle_reward, hwnd, dry_run)
        bd_entered = self._run_timed("洞天：进入右上洞天宝典", self._enter_baodian, hwnd, dry_run)
        if bd_entered:
            self._run_timed("洞天宝典：领取每日一键奖励", self._do_baodian_claim, hwnd, dry_run)
        else:
            self.log("WARN", "未能进入「洞天宝典」，跳过宝典每日领取步骤")
        self._run_timed("洞天：返回洞府主界面", self._finish_dongtian_to_main, hwnd, dry_run)
        self.log("SUCCESS", "「洞府 · 洞天收益与宝典领取」子任务完成，已回到洞府主界面")
        return True


class YinshenRunner(DongtianRunner):
    """洞府板块 · 阴神系统任务（阴神主页右上「阴神玉页」每日一键领取后回洞府主界面）。"""

    YINSHEN_ICON_REF = (1151, 440)
    YUYE_ICON_REF = (1091, 100)
    CLAIM_ALL_REF = (717, 827)
    RED_ROI = (796, 786, 38, 38)  # 玉页一键领取右上角红点中心 (816,804)，未领约 228 像素、领完为 0

    def _in_yuye(self, img, cr) -> bool:
        return "阴神玉页" in self._ocr_text_in(img, cr, (600, 0, 360, 65))

    def _in_yinshen_home(self, img, cr) -> bool:
        if self._in_yuye(img, cr):
            return False
        t = self._ocr_text_in(img, cr, (640, 10, 200, 55))
        if "阴神" in t:
            return True
        return "阴神之力" in self._ocr_text_in(img, cr, (600, 55, 240, 45))

    def _yuye_red_pixels(self, img, cr) -> int:
        sx, sy = self._sx_sy(cr)
        x1, y1 = int(round(self.RED_ROI[0] * sx)), int(round(self.RED_ROI[1] * sy))
        w, h = int(round(self.RED_ROI[2] * sx)), int(round(self.RED_ROI[3] * sy))
        x2, y2 = min(img.shape[1], x1 + w), min(img.shape[0], y1 + h)
        if x2 - x1 < 5 or y2 - y1 < 5:
            return 0
        import cv2

        hsv = cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
        mask = cv2.bitwise_or(cv2.inRange(hsv, (0, 150, 140), (10, 255, 255)), cv2.inRange(hsv, (170, 150, 140), (180, 255, 255)))
        return int((mask > 0).sum())

    def _enter_yinshen_home(self, hwnd, dry_run: bool) -> bool:
        self.ensure_dongfu_main(hwnd, dry_run)
        for attempt in range(1, 3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            items = self._ocr(img, roi=self._scale_roi((400, 350, 1150, 500), cr))
            label = next((it for it in items if _compact(getattr(it, "text", "")) == "阴神"), None)
            if label is None:
                label = next((it for it in items if "阴神" in _compact(getattr(it, "text", "")) and len(_compact(it.text)) <= 8), None)
            _, sy = self._sx_sy(cr)
            if label is not None:
                self._click(label.center_x, label.center_y - int(round(27 * sy)), cr, hwnd, dry_run, "洞府主界面「阴神」建筑图标")
            else:
                self._click_ref(self.YINSHEN_ICON_REF[0], self.YINSHEN_ICON_REF[1], cr, hwnd, dry_run, "洞府主界面「阴神」入口(参考坐标)")
            if self._poll_until(hwnd, self._in_yinshen_home, timeout=4.0, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「阴神」系统主页")
                return True
            self.log("WARN", f"第 {attempt} 次点击进入阴神主页未确认成功，重试")
        return False

    def _enter_yuye(self, hwnd, dry_run: bool) -> bool:
        img0, cr0 = self._grab(hwnd)
        if self._in_yuye(img0, cr0):
            return True
        if not self._in_yinshen_home(img0, cr0):
            if not self._enter_yinshen_home(hwnd, dry_run):
                return False
        for attempt in range(1, 3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            items = self._ocr(img, roi=self._scale_roi((980, 70, 180, 100), cr))
            it, _ = self._find_text(items, "阴神玉页")
            _, sy = self._sx_sy(cr)
            if it is not None:
                self._click(it.center_x, it.center_y - int(round(32 * sy)), cr, hwnd, dry_run, "阴神主页右上角「阴神玉页」图标")
            else:
                self._click_ref(self.YUYE_ICON_REF[0], self.YUYE_ICON_REF[1], cr, hwnd, dry_run, "右上角「阴神玉页」图标(参考坐标)")
            if self._poll_until(hwnd, self._in_yuye, timeout=4.0, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「阴神玉页」界面")
                return True
            self.log("WARN", f"第 {attempt} 次点击阴神玉页图标未确认进入，重试")
        return False

    def _claim_yuye_daily(self, hwnd, dry_run: bool) -> None:
        img, cr = self._grab(hwnd)
        red_cnt = self._yuye_red_pixels(img, cr)
        sx, sy = self._sx_sy(cr)
        min_red = int(round(40 * sx * sy))
        if red_cnt >= min_red:
            self.log("INFO", f"「阴神玉页」一键领取有红点（红像素 {red_cnt}，今日未领取），点击「一键领取」")
            timeout = 4.5
        else:
            self.log("INFO", f"「阴神玉页」一键领取无红点（红像素 {red_cnt}，可能已领取）；按规则点一次验证（已领取时无反应）")
            timeout = 2.4

        bx, by = self._ref_to_client(self.CLAIM_ALL_REF[0], self.CLAIM_ALL_REF[1], cr)
        self._click(bx, by, cr, hwnd, dry_run, "阴神玉页左下蓝色「一键领取」按钮")
        got = self._poll_until(hwnd, self._is_reward_overlay, timeout=timeout, dry_run=dry_run, interval=0.22)
        if got:
            # 只有确认奖励弹窗开着才点 (640,922) 关窗；无弹窗时 (640,922) 是页面返回箭头，绝不多点
            self._close_reward_overlay_if_open(hwnd, dry_run, "阴神玉页一键领取")
            self._sleep(0.3, dry_run=dry_run)
            self.log("SUCCESS", "阴神玉页每日奖励已领取并点空白处关闭弹窗")
        else:
            self.log("INFO", "点击「阴神玉页」一键领取后无奖励弹窗，确认今日已领取（接下来走正常返回按钮退出）")

    def _finish_yinshen_to_main(self, hwnd, dry_run: bool) -> None:
        for _ in range(5):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_reward_overlay(img, cr):
                self._close_reward_overlay_if_open(hwnd, dry_run, "阴神玉页收尾")
                continue
            if self._in_yuye(img, cr):
                self._click_blank_close(cr, hwnd, dry_run, "阴神玉页左下「返回」回阴神主页")
                self._poll_until(hwnd, lambda im, cr2: not self._in_yuye(im, cr2), timeout=2.2, dry_run=dry_run, interval=0.25)
                continue
            if self._in_yinshen_home(img, cr):
                self._click_blank_close(cr, hwnd, dry_run, "阴神主页左下「返回」回洞府主界面")
                self._poll_until(hwnd, lambda im, cr2: not self._in_yinshen_home(im, cr2), timeout=2.2, dry_run=dry_run, interval=0.25)
                continue
            break
        self.ensure_dongfu_main(hwnd, dry_run)

    def run_yinshen_daily(self, hwnd, dry_run: bool) -> bool:
        self.log("INFO", "—— 洞府 · 阴神任务（阴神主页 → 右上阴神玉页每日领取 → 回洞府主页） ——")
        entered = self._run_timed("识别并进入阴神主页", self._enter_yinshen_home, hwnd, dry_run)
        if not entered:
            self.log("ERROR", "未能进入「阴神」主页，跳过本次阴神小任务并回洞府主界面")
            self._run_timed("阴神：返回洞府主界面", self._finish_yinshen_to_main, hwnd, dry_run)
            return False

        yuye_ok = self._run_timed("阴神：进入右上阴神玉页", self._enter_yuye, hwnd, dry_run)
        if yuye_ok:
            self._run_timed("阴神玉页：每日一键领取", self._claim_yuye_daily, hwnd, dry_run)
        else:
            self.log("WARN", "未能进入「阴神玉页」，跳过每日领取直接返回")
        self._run_timed("阴神：返回洞府主界面", self._finish_yinshen_to_main, hwnd, dry_run)
        self.log("SUCCESS", "「洞府 · 阴神玉页每日领取」子任务完成，已回到洞府主界面")
        return True


class HunfanRunner(DongtianRunner):
    """洞府板块 · 魂幡系统任务（炼魂塔加速奖励 + 已炼化魂魄领取 + 一键放入新魂魄）。"""

    HF_ENTRY_ICON_REF = (716, 583)
    LHT_ICON_REF = (853, 462)
    AUTO_PLACE_REF = (994, 813)
    HF_BACK_REF = (51, 922)

    def _in_hf_home(self, img, cr) -> bool:
        # 魂幡主页是横屏全屏场景，右下角有蓝色「魂册」圆钮，左下有 (51,922) 返回箭头
        txt = self._ocr_text_in(img, cr, (1500, 770, 210, 160))
        if "魂册" in txt:
            return True
        return "养魂阵" in self._ocr_text_in(img, cr, (600, 220, 560, 260))

    def _in_lht(self, img, cr) -> bool:
        t = self._ocr_text_in(img, cr, (590, 5, 260, 60))
        return "炼魂塔" in t

    def _enter_hf_home(self, hwnd, dry_run: bool) -> bool:
        self.ensure_dongfu_main(hwnd, dry_run)
        for attempt in range(1, 3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            items = self._ocr(img, roi=self._scale_roi((400, 350, 1150, 500), cr))
            label = next((it for it in items if _compact(getattr(it, "text", "")) == "魂幡"), None)
            if label is None:
                label = next((it for it in items if "魂幡" in _compact(getattr(it, "text", "")) and len(_compact(it.text)) <= 8), None)
            _, sy = self._sx_sy(cr)
            if label is not None:
                # 洞府主界面地图可能横向平移，始终按标签实时位置点上方建筑图标（约 44px）
                self._click(label.center_x, label.center_y - int(round(44 * sy)), cr, hwnd, dry_run, "洞府主界面「魂幡」建筑图标")
            else:
                self._click_ref(self.HF_ENTRY_ICON_REF[0], self.HF_ENTRY_ICON_REF[1], cr, hwnd, dry_run, "洞府主界面「魂幡」入口(参考坐标)")
            if self._poll_until(hwnd, self._in_hf_home, timeout=4.0, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「魂幡」系统主页")
                return True
            self.log("WARN", f"第 {attempt} 次点击进入魂幡主页未确认成功，重试")
        return False

    def _enter_lht(self, hwnd, dry_run: bool) -> bool:
        img0, cr0 = self._grab(hwnd)
        if self._in_lht(img0, cr0):
            return True
        if not self._in_hf_home(img0, cr0):
            if not self._enter_hf_home(hwnd, dry_run):
                return False
        for attempt in range(1, 3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            items = self._ocr(img, roi=self._scale_roi((600, 300, 600, 350), cr))
            it, _ = self._find_text(items, "炼魂塔")
            _, sy = self._sx_sy(cr)
            if it is not None:
                self._click(it.center_x, it.center_y - int(round(48 * sy)), cr, hwnd, dry_run, "魂幡主页中央「炼魂塔」图标")
            else:
                self._click_ref(self.LHT_ICON_REF[0], self.LHT_ICON_REF[1], cr, hwnd, dry_run, "炼魂塔入口(参考坐标)")
            if self._poll_until(hwnd, self._in_lht, timeout=4.0, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「炼魂塔」界面")
                return True
            self.log("WARN", f"第 {attempt} 次点击进入炼魂塔未确认成功，重试")
        return False

    def _step_claim_speed(self, hwnd, dry_run: bool) -> None:
        """右上角挂机/加速奖励：只有识别到「领取加速」字样才可领取，未显示则直接跳过。"""
        img, cr = self._grab(hwnd)
        items = self._ocr(img, roi=self._scale_roi((985, 165, 190, 65), cr))
        it, _ = self._find_text(items, "领取加速")
        if it is None:
            self.log("INFO", "炼魂塔右上角未显示「领取加速」（当前账号无加速奖励可领），跳过")
            return
        self._click(it.center_x, it.center_y, cr, hwnd, dry_run, "炼魂塔右上角「领取加速」按钮")
        # 加速领取可能直接生效不弹奖励窗，也可能弹恭喜获得：只有确认奖励弹窗开着才点关窗
        got = self._poll_until(hwnd, self._is_reward_overlay, timeout=2.2, dry_run=dry_run, interval=0.25)
        if got:
            self._close_reward_overlay_if_open(hwnd, dry_run, "领取加速奖励")
        self.log("SUCCESS", "炼魂塔右上角加速奖励已处理完成")

    def _step_claim_refined_souls(self, hwnd, dry_run: bool) -> None:
        img, cr = self._grab(hwnd)
        items = self._ocr(img, roi=self._scale_roi((560, 60, 600, 760), cr))
        yhl = [it for it in items if "已炼化" in _compact(getattr(it, "text", ""))]
        if not yhl:
            self.log("INFO", "炼魂塔下方所有魂魄均未显示「已炼化」，当前没有已炼化好的魂魄奖励可领取，跳过")
            return
        top = min(yhl, key=lambda x: x.center_y)
        _, sy = self._sx_sy(cr)
        # 点击最上面那个显示已炼化的魂魄图标（名称上方约 38px），领取全部已炼化魂魄奖励
        self._click(top.center_x, top.center_y - int(round(38 * sy)), cr, hwnd, dry_run, f"最上方「已炼化」魂魄（{top.text} 上方图标）")
        got = self._poll_until(hwnd, self._is_reward_overlay, timeout=4.5, dry_run=dry_run, interval=0.25)
        if got:
            self._close_reward_overlay_if_open(hwnd, dry_run, "炼化魂魄收益")
            self._sleep(0.3, dry_run=dry_run)
            self.log("SUCCESS", "已炼化魂魄挂机奖励已全部领取并点空白关闭奖励弹窗")
        else:
            self.log("INFO", "点击最上方已炼化魂魄后未出现奖励弹窗（可能瞬间领完或无弹窗样式），继续下一步")

    def _step_auto_place_souls(self, hwnd, dry_run: bool) -> None:
        img, cr = self._grab(hwnd)
        items = self._ocr(img, roi=self._scale_roi((860, 765, 260, 95), cr))
        it = next((x for x in items if "键放入" in _compact(getattr(x, "text", ""))), None)
        if it is not None:
            self._click(it.center_x, it.center_y, cr, hwnd, dry_run, "炼魂塔右下角黄色「一键放入」按钮")
        else:
            self._click_ref(self.AUTO_PLACE_REF[0], self.AUTO_PLACE_REF[1], cr, hwnd, dry_run, "炼魂塔右下角黄色「一键放入」(参考坐标)")
        self._sleep(1.2, dry_run=dry_run)
        # 若弹出确认框则点确定（实测一般直接放入无弹窗）
        im2, cr2 = self._grab(hwnd)
        mc = self._find_confirm_btn(im2, cr2)
        if mc is not None:
            self._click(mc.center[0], mc.center[1], cr2, hwnd, dry_run, "放入魂魄确认「确定」按钮")
            self._sleep(0.8, dry_run=dry_run)
        im3, cr3 = self._grab(hwnd)
        its3 = self._ocr(im3, roi=self._scale_roi((600, 60, 500, 740), cr3))
        yhl_now = sum(1 for x in its3 if "已炼化" in _compact(getattr(x, "text", "")))
        self.log("INFO", f"炼魂塔「一键放入」已点击（当前塔内已炼化待领数为 {yhl_now}，槽位已进入新一轮炼化）")

    def _finish_hunfan_to_main(self, hwnd, dry_run: bool) -> None:
        # 1) 若在炼魂塔页，点返回回魂幡主页
        for _ in range(3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._in_lht(img, cr):
                self._click_blank_close(cr, hwnd, dry_run, "炼魂塔左下返回回魂幡主页")
                self._poll_until(hwnd, lambda im, cr2: not self._in_lht(im, cr2), timeout=2.5, dry_run=dry_run, interval=0.25)
                continue
            break
        # 2) 若在魂幡主页（横屏全屏场景），其返回箭头在最左下角约 (51,922)，用全屏模板精准定位
        for _ in range(4):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_dongfu_main(img, cr):
                break
            if self._in_hf_home(img, cr):
                mb = self._find_tpl(img, "返回箭头_大千古界.png", threshold=0.75, roi=self._scale_roi((0, 860, 140, 110), cr))
                if mb is not None:
                    self._click(mb.center[0], mb.center[1], cr, hwnd, dry_run, "魂幡主页最左下角「返回」箭头")
                else:
                    self._click_ref(self.HF_BACK_REF[0], self.HF_BACK_REF[1], cr, hwnd, dry_run, "魂幡主页左下返回(参考坐标)")
                self._poll_until(hwnd, self._is_dongfu_main, timeout=2.8, dry_run=dry_run, interval=0.25)
                continue
            break
        self.ensure_dongfu_main(hwnd, dry_run)

    def run_hunfan_daily(self, hwnd, dry_run: bool) -> bool:
        self.log("INFO", "—— 洞府 · 魂幡任务（炼魂塔加速 + 已炼化魂魄领取 + 一键放入） ——")
        if not self._run_timed("识别并进入炼魂塔", self._enter_hf_home, hwnd, dry_run) or not self._run_timed("魂幡主页进入炼魂塔", self._enter_lht, hwnd, dry_run):
            self.log("ERROR", "未能进入「炼魂塔」，跳过本次魂幡小任务并回洞府主界面")
            self._run_timed("魂幡：返回洞府主界面", self._finish_hunfan_to_main, hwnd, dry_run)
            return False

        self._run_timed("炼魂塔：检查并领取加速奖励", self._step_claim_speed, hwnd, dry_run)
        # 领完加速若弹窗未退或不在塔内，幂等确保还在炼魂塔再领魂魄
        self._run_timed("炼魂塔：领取最上方已炼化魂魄", self._claim_souls_guarded, hwnd, dry_run)
        self._run_timed("炼魂塔：一键放入新魂魄", self._auto_place_guarded, hwnd, dry_run)
        self._run_timed("魂幡：返回洞府主界面", self._finish_hunfan_to_main, hwnd, dry_run)
        self.log("SUCCESS", "「洞府 · 魂幡炼魂塔收益与放入」子任务完成，已退出魂幡回到洞府主界面")
        return True

    def _claim_souls_guarded(self, hwnd, dry_run: bool) -> None:
        img, cr = self._grab(hwnd)
        if not self._in_lht(img, cr):
            self._enter_lht(hwnd, dry_run)
        self._step_claim_refined_souls(hwnd, dry_run)

    def _auto_place_guarded(self, hwnd, dry_run: bool) -> None:
        img, cr = self._grab(hwnd)
        if not self._in_lht(img, cr):
            self._enter_lht(hwnd, dry_run)
        self._step_auto_place_souls(hwnd, dry_run)


class BiguanRunner(DongtianRunner):
    """洞府板块 · 闭关任务（聚灵石校验 + 凝神露按优先级选择 + 跳动画收灵气球，次数可配置，默认最多 6 次）。"""

    DEFAULT_MAX_SESSIONS = 6

    XIULIAN_PLATFORM_REF = (968, 482)
    BIGUAN_TAB_REF = (1074, 910)
    NINGSHEN_BOX_REF = (785, 698)
    YJFR_BTN_REF = (865, 789)
    START_BG_REF = (861, 788)
    CANCEL_NSL_REF = (728, 622)
    CONFIRM_NSL_REF = (995, 623)

    # 三个凝神露档位：名称关键词用于 OCR 定位卡片、下方勾选圆圈参考 x、品质名
    NSL_CARDS = {
        "purple": ("极品凝神露", 925, "紫色(极品)凝神露"),
        "blue": ("上品凝神露", 798, "蓝色(上品)凝神露"),
        "green": ("中品凝神露", 671, "绿色(中品)凝神露"),
    }
    FIRST_ORDER = ["purple", "blue", "green"]
    LATER_ORDER = ["blue", "green"]

    def _is_xiulian_page(self, img, cr) -> bool:
        # 修炼主页/闭关主页共同特征：顶部境界标题（如 大乘中期【十六重/二十重】）与底部右下 修炼/闭关 标签
        top = self._ocr_text_in(img, cr, (600, 10, 480, 60))
        if "重" not in top and "境" not in top and "期" not in top:
            return False
        tabs = self._ocr(img, roi=self._scale_roi((930, 895, 230, 75), cr))
        texts = [_compact(getattr(x, "text", "")) for x in tabs]
        return any("闭关" in t for t in texts) or any(t == "修炼" for t in texts)

    def _is_biguan_page(self, img, cr) -> bool:
        if not self._is_xiulian_page(img, cr):
            return False
        t = self._ocr_text_in(img, cr, (600, 55, 360, 45))
        return "闭关基础修为" in t

    def _enter_xiulian_home(self, hwnd, dry_run: bool) -> bool:
        img0, cr0 = self._grab(hwnd)
        if self._is_xiulian_page(img0, cr0):
            return True
        self.ensure_dongfu_main(hwnd, dry_run)
        for attempt in range(1, 3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            # 洞府主界面正中间的修炼打坐平台（位于器鼎与丹炉之间、识海下方；地图横移时取 器鼎 与 丹炉 标签中点偏下最稳）
            items = self._ocr(img, roi=self._scale_roi((450, 330, 1050, 450), cr))
            qd = next((x for x in items if "器鼎" in _compact(getattr(x, "text", ""))), None)
            dl = next((x for x in items if "丹炉" in _compact(getattr(x, "text", ""))), None)
            xl_it = next((x for x in items if _compact(getattr(x, "text", "")) == "修炼"), None)
            sx, _ = self._sx_sy(cr)
            if xl_it is not None:
                cx, cy = xl_it.center_x, xl_it.center_y - int(round(22 * (cr.height / REF_H)))
            elif qd is not None and dl is not None:
                # 器鼎和丹炉分列修炼平台两侧，中间修炼台图标在两者水平中点附近
                cx = int(round((qd.center_x + dl.center_x) / 2.0))
                cy = int(round((qd.center_y + dl.center_y) / 2.0))
            else:
                cx, cy = self._ref_to_client(self.XIULIAN_PLATFORM_REF[0], self.XIULIAN_PLATFORM_REF[1], cr)
            self._click(cx, cy, cr, hwnd, dry_run, "洞府主界面正中间「修炼」平台")
            if self._poll_until(hwnd, self._is_xiulian_page, timeout=4.0, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「修炼」主页")
                return True
            self.log("WARN", f"第 {attempt} 次点击进入修炼主页未确认成功，重试")
        return False

    def _enter_biguan_page(self, hwnd, dry_run: bool) -> bool:
        img0, cr0 = self._grab(hwnd)
        if self._is_biguan_page(img0, cr0):
            return True
        if not self._is_xiulian_page(img0, cr0):
            if not self._enter_xiulian_home(hwnd, dry_run):
                return False
        for attempt in range(1, 3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            items = self._ocr(img, roi=self._scale_roi((930, 885, 230, 85), cr))
            it = next((x for x in items if _compact(getattr(x, "text", "")) == "闭关"), None)
            _, sy = self._sx_sy(cr)
            if it is not None:
                self._click(it.center_x, it.center_y - int(round(22 * sy)), cr, hwnd, dry_run, "修炼主页右下「闭关」圆钮")
            else:
                self._click_ref(self.BIGUAN_TAB_REF[0], self.BIGUAN_TAB_REF[1], cr, hwnd, dry_run, "修炼主页右下「闭关」(参考坐标)")
            if self._poll_until(hwnd, self._is_biguan_page, timeout=3.5, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「闭关」页面")
                return True
            self.log("WARN", f"第 {attempt} 次进入闭关页未确认成功，重试")
        return False

    def _read_juling_stone(self, hwnd, dry_run: bool) -> tuple[int, int] | None:
        """读取一键放入按钮上方的「拥有/本次消耗」聚灵石数字（约 y=744，避开上方材料库存 y=712）。"""
        img, cr = self._grab(hwnd)
        items = self._ocr(img, roi=self._scale_roi((765, 726, 215, 38), cr))
        joined = "".join(_compact(getattr(x, "text", "")) for x in items)
        m = re.search(r"(\d+)\s*/\s*(\d+)", joined)
        if m:
            have, cost = int(m.group(1)), int(m.group(2))
            if cost > 0:
                return have, cost
        return None

    # ---------- 凝神露选择 ----------
    def _is_nsl_modal_open(self, img, cr) -> bool:
        return "选择凝神露" in self._ocr_text_in(img, cr, (600, 295, 380, 65))

    def _circle_is_green(self, img, cx: int, cy: int) -> bool:
        sx, sy = img.shape[1] / REF_W, img.shape[0] / REF_H
        r = max(3, int(round(5 * min(sx, sy))))
        x1, x2 = max(0, int(cx) - r), min(img.shape[1], int(cx) + r + 1)
        y1, y2 = max(0, int(cy) - r), min(img.shape[0], int(cy) + r + 1)
        if x2 <= x1 or y2 <= y1:
            return False
        hsv = cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
        green_px = int((cv2.inRange(hsv, (55, 60, 50), (105, 255, 255)) > 0).sum())
        return green_px >= 50

    def _select_ningshenlu(self, hwnd, dry_run: bool, session_index: int) -> None:
        """session_index=1 优先紫→蓝→绿；2..6 优先蓝→绿；都没有则点取消直接闭关。"""
        order = self.FIRST_ORDER if session_index == 1 else self.LATER_ORDER
        nice_order = "、".join(self.NSL_CARDS[k][2] for k in order)
        self.log("INFO", f"第 {session_index} 次闭关凝神露优先级：{nice_order}（都没有则取消直接闭关）")

        img0, cr0 = self._grab(hwnd)
        if self._is_nsl_modal_open(img0, cr0):
            pass  # 已打开
        else:
            self._click_ref(self.NINGSHEN_BOX_REF[0], self.NINGSHEN_BOX_REF[1], cr0, hwnd, dry_run, "闭关聚灵石数字上方的凝神露放置窗口")
        if not self._poll_until(hwnd, self._is_nsl_modal_open, timeout=3.5, dry_run=dry_run, interval=0.2):
            self.log("WARN", "未能打开「选择凝神露」窗口，关闭遮罩后直接继续放入聚灵石")
            im, cr = self._grab(hwnd)
            self._click_ref(self.CANCEL_NSL_REF[0], self.CANCEL_NSL_REF[1], cr, hwnd, dry_run, "关闭未识别的凝神露弹窗(参考取消位)")
            self._sleep(0.5, dry_run=dry_run)
            return

        chosen_ok = False
        for key in order:
            self._check_stop()
            card_name, ref_cx, label_nice = self.NSL_CARDS[key]
            img, cr = self._grab(hwnd)
            items = self._ocr(img, roi=self._scale_roi((605, 450, 520, 65), cr))
            it = next((x for x in items if card_name in _compact(getattr(x, "text", ""))), None)
            sx, sy = self._sx_sy(cr)
            cx = it.center_x if it is not None else int(round(ref_cx * sx))
            cy = int(round(533 * sy))

            # 检查卡片下方是否显示「余量不足」（有红字余量不足说明库存为 0 或无勾选圈）
            lack_txt = self._ocr_text_in(img, cr, (cx - int(48 * sx), int(516 * sy), int(96 * sx), int(36 * sy)))
            if "余量不足" in lack_txt:
                self.log("INFO", f"「{label_nice}」显示余量不足，跳过该档")
                continue

            circle_green = self._circle_is_green(img, cx, cy)
            if circle_green:
                self.log("INFO", f"「{label_nice}」小圆圈已是绿色（已选中状态），无需重复点击")
            else:
                self._click(cx, cy, cr, hwnd, dry_run, f"{label_nice}下方灰色勾选小圆圈")
                self._sleep(0.35, dry_run=dry_run)
                im_chk, _ = self._grab(hwnd)
                circle_green = self._circle_is_green(im_chk, cx, cy)
                if circle_green:
                    self.log("INFO", f"「{label_nice}」小圆圈已成功点成绿色")
                else:
                    self.log("WARN", f"「{label_nice}」点击小圆圈后未变绿（可能余量不足），尝试下一档")
                    continue

            # 只有点击「确定」后弹窗真正关闭，才算选露成功；若库存瞬间耗尽点确定无反应，继续尝试下一档
            self._click_ref(self.CONFIRM_NSL_REF[0], self.CONFIRM_NSL_REF[1], cr, hwnd, dry_run, "选择凝神露金色「确定」按钮")
            closed_ok = self._poll_until(hwnd, lambda im, cr2: not self._is_nsl_modal_open(im, cr2), timeout=2.2, dry_run=dry_run, interval=0.2)
            if not closed_ok:
                im_r, cr_r = self._grab(hwnd)
                self._click_ref(self.CONFIRM_NSL_REF[0], self.CONFIRM_NSL_REF[1], cr_r, hwnd, dry_run, "选择凝神露「确定」(补点)")
                closed_ok = self._poll_until(hwnd, lambda im, cr2: not self._is_nsl_modal_open(im, cr2), timeout=1.8, dry_run=dry_run, interval=0.2)
            if closed_ok:
                self._sleep(0.4, dry_run=dry_run)
                self.log("SUCCESS", f"已确认选用「{label_nice}」作为本次闭关加成材料")
                return
            self.log("WARN", f"「{label_nice}」点击确定后窗口未关闭（可能库存不足），继续尝试下一优先级材料")
            self._sleep(0.3, dry_run=dry_run)

        # 三档都不可用：按用户规则点击「取消」退出，直接放入聚灵石闭关
        self.log("INFO", "可选凝神露均已无库存（余量不足），点击「取消」不额外选露，直接放入聚灵石闭关")
        self._click_ref(self.CANCEL_NSL_REF[0], self.CANCEL_NSL_REF[1], cr, hwnd, dry_run, "选择凝神露「取消」按钮")
        self._poll_until(hwnd, lambda im, cr2: not self._is_nsl_modal_open(im, cr2), timeout=2.5, dry_run=dry_run, interval=0.2)
        self._sleep(0.3, dry_run=dry_run)

    # ---------- 聚灵石与开始闭关 ----------
    def _place_stones_and_start(self, hwnd, dry_run: bool) -> bool:
        """点击一键放入聚灵石直到出现「开始闭关」金色按钮，然后点击开始闭关。返回 False 表示无法开始。"""
        img0, cr0 = self._grab(hwnd)
        # 若当前已是开始闭关按钮说明已放好
        if "开始闭关" in self._ocr_text_in(img0, cr0, (755, 758, 235, 65)):
            self._click_ref(self.START_BG_REF[0], self.START_BG_REF[1], cr0, hwnd, dry_run, "闭关「开始闭关」金色按钮")
            return True

        # 执行一键放入并轮询「开始闭关」按钮出现
        self._click_ref(self.YJFR_BTN_REF[0], self.YJFR_BTN_REF[1], cr0, hwnd, dry_run, "闭关「一键放入」聚灵石按钮")
        ok_placed = self._poll_until(hwnd, self._has_start_btn, timeout=4.5, dry_run=dry_run, interval=0.25)
        if not ok_placed:
            # 可能是聚灵石不足（一键放入没反应），检查数量
            st_info = self._read_juling_stone(hwnd, dry_run)
            if st_info and st_info[0] < st_info[1]:
                self.log("WARN", f"聚灵石不足（{st_info[0]}/{st_info[1]}），无法继续闭关")
            else:
                self.log("WARN", f"点击一键放入后未出现「开始闭关」按钮（当前聚灵石读数 {st_info}）")
            return False
        im2, cr2 = self._grab(hwnd)
        self._click_ref(self.START_BG_REF[0], self.START_BG_REF[1], cr2, hwnd, dry_run, "闭关「开始闭关」金色按钮")
        return True

    def _has_start_btn(self, img, cr) -> bool:
        return "开始闭关" in self._ocr_text_in(img, cr, (755, 758, 235, 65))

    # ---------- 动画跳过与灵气球收集 ----------
    def _in_skip_animation(self, img, cr) -> bool:
        t = self._ocr_text_in(img, cr, (680, 825, 360, 65))
        return "跳过" in t

    def _has_orb_prompt(self, img, cr) -> bool:
        t = self._ocr_text_in(img, cr, (640, 745, 450, 62))
        return "灵气球" in t or "触碰收集" in t

    def _fast_sweep_click(self, cx: int, cy: int, cr, hwnd) -> None:
        self._check_stop()
        base_left, base_top = cr.left, cr.top
        act_checker = getattr(self.executor, "settings_auto_activate", None)
        if callable(act_checker) and act_checker(hwnd) and hwnd:
            self.executor.activate_fn(hwnd)
            try:
                fresh = self.executor.get_client_rect_fn(hwnd)
                if fresh is not None and not getattr(fresh, "is_minimized", False):
                    base_left, base_top = fresh.left, fresh.top
            except Exception:
                pass
        old_dur = getattr(self.mouse, "move_duration", None)
        try:
            if old_dur is not None:
                self.mouse.move_duration = min(float(old_dur), 0.04)
            self.mouse.click_screen(int(base_left) + int(cx), int(base_top) + int(cy))
        finally:
            if old_dur is not None:
                self.mouse.move_duration = old_dur

    _ORB_LABEL_EXCLUDE = (
        "重", "境", "期", "修为", "突破", "剩余", "时间", "分钟", "小时", "天",
        "灵气球", "触碰", "收集", "当前", "点击", "跳过", "速度", "基础", "闭关", "修炼",
    )

    def _find_main_orb_centers(self, img, cr) -> list[tuple[int, int]]:
        """用主灵气球内部短文字标签的中心定位主球（不盲扫空域，避免矩阵式乱点）。"""
        items = self._ocr(img, roi=self._scale_roi((595, 95, 535, 320), cr))
        pts: list[tuple[int, int]] = []
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if not (2 <= len(t) <= 5):
                continue
            if any(ch.isdigit() for ch in t) or any(sym in t for sym in ("%", "万", "?", "？")):
                continue
            if any(k in t for k in self._ORB_LABEL_EXCLUDE):
                continue
            cx, cy = int(it.center_x), int(it.center_y)
            if not any(abs(cx - px) < 32 and abs(cy - py) < 32 for px, py in pts):
                pts.append((cx, cy))
        return pts

    def _run_animation_and_collect_orbs(self, hwnd, dry_run: bool, session_index: int) -> bool:
        label = f"第 {session_index} 次闭关" if session_index > 0 else "残留灵气球收尾"
        # 1) 等待跳过动画提示出现，然后点击跳过按钮结束动画
        self._poll_until(hwnd, self._in_skip_animation, timeout=7.0, dry_run=dry_run, interval=0.25)
        for _ in range(3):
            self._check_stop()
            im, cr = self._grab(hwnd)
            if self._has_orb_prompt(im, cr):
                break
            if self._in_skip_animation(im, cr):
                self._click_ref(861, 863, cr, hwnd, dry_run, "闭关动画下方「点击跳过」按钮")
            elif not self._has_orb_prompt(im, cr):
                self._click_ref(861, 863, cr, hwnd, dry_run, "动画期点击「点击跳过」位置")
            if self._poll_until(hwnd, self._has_orb_prompt, timeout=2.5, dry_run=dry_run, interval=0.2):
                break
            self._sleep(0.5, dry_run=dry_run)

        # 2) 主灵气球数量随机（可能多于 3 个）：只点识别到的主球；爆裂的小灵气球会自动吸附，
        #    因此点完主球后原地等待提示消失，绝不再做一行一行的矩阵扫点。
        for rnd in range(1, 4):
            self._check_stop()
            im, cr = self._grab(hwnd)
            if not self._has_orb_prompt(im, cr):
                self._sleep(0.3, dry_run=dry_run, scale=False)
                self.log("SUCCESS", f"{label}完成：灵气球已全部收集，底部闭关按钮已恢复")
                return True

            pts = self._find_main_orb_centers(im, cr)
            if pts:
                for cx, cy in pts:
                    self._fast_sweep_click(cx, cy, cr, hwnd)
                    self._sleep(0.12, dry_run=dry_run, scale=False)
                self.log("INFO", f"{label}收球第 {rnd} 轮：点击了 {len(pts)} 个主灵气球，原地等待小灵气球自动吸附…")
            else:
                self.log("INFO", f"{label}收球第 {rnd} 轮：未识别到剩余主球，原地等待小灵气球自动吸附…")

            # 点完主球只等待，不矩阵扫点；若超时后提示仍在（有新主球或漏识别），下一轮再按新识别位置轻补点
            wait_s = 5.5 if rnd == 1 else 3.5
            gone = self._poll_until(hwnd, lambda i2, c2: not self._has_orb_prompt(i2, c2), timeout=wait_s, dry_run=dry_run, interval=0.45)
            if gone:
                self._sleep(0.3, dry_run=dry_run, scale=False)
                self.log("SUCCESS", f"{label}完成：灵气球已全部收集，底部闭关按钮已恢复")
                return True

        im_end, cr_end = self._grab(hwnd)
        still = self._has_orb_prompt(im_end, cr_end)
        if still:
            self.log("WARN", f"{label}等待多轮后灵气球提示仍未消失，为防卡死先收尾返回")
        return not still

    def _finish_biguan_to_main(self, hwnd, dry_run: bool) -> None:
        for _ in range(4):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_reward_overlay(img, cr):
                self._close_reward_overlay_if_open(hwnd, dry_run, "闭关收尾")
                continue
            if self._is_xiulian_page(img, cr) or self._is_biguan_page(img, cr):
                self._click_blank_close(cr, hwnd, dry_run, "修炼/闭关页左下返回回洞府主界面")
                self._poll_until(hwnd, lambda im, cr2: not (self._is_xiulian_page(im, cr2) or self._is_biguan_page(im, cr2)), timeout=2.5, dry_run=dry_run, interval=0.25)
                continue
            break
        self.ensure_dongfu_main(hwnd, dry_run)

    def run_biguan_daily(self, hwnd, dry_run: bool, max_sessions: int = DEFAULT_MAX_SESSIONS) -> bool:
        try:
            max_sessions = max(1, min(20, int(max_sessions)))
        except Exception:
            max_sessions = self.DEFAULT_MAX_SESSIONS
        self.log("INFO", f"—— 洞府 · 闭关任务（计划最多 {max_sessions} 次：首次紫露优先，第 2 次起蓝露优先，聚灵石不足自动提前结束） ——")
        ok_enter = self._run_timed("进入修炼主页与闭关页", self._prepare_biguan_entry, hwnd, dry_run)
        if not ok_enter:
            self.log("ERROR", "未能进入「闭关」页面，跳过本次闭关小任务并回洞府主界面")
            self._run_timed("闭关：返回洞府主界面", self._finish_biguan_to_main, hwnd, dry_run)
            return False

        # 若上次被手动停止时正处于跳动画/收灵气球阶段，先把残留灵气球免费收完（不消耗聚灵石与凝神露）
        im0, cr0 = self._grab(hwnd)
        if self._has_orb_prompt(im0, cr0) or self._in_skip_animation(im0, cr0):
            self.log("INFO", "检测到上次停留在跳动画/灵气球阶段，先免费收完残留灵气球再开始计划次数")
            self._run_animation_and_collect_orbs(hwnd, dry_run, 0)

        done_sessions = 0
        for i in range(1, max_sessions + 1):
            self._check_stop()
            # 每轮先确保在闭关主页（灵气球收完后本就在闭关主页，幂等 0.05s 确认）
            if not self._enter_biguan_page(hwnd, dry_run):
                self.log("WARN", "无法确认回到闭关页面，停止后续闭关")
                break

            # 聚灵石拥有数量检查（槽位未放聚灵石时上方显示 have/cost）
            st = self._read_juling_stone(hwnd, dry_run)
            if st is not None:
                have, cost = st
                self.log("INFO", f"当前聚灵石读数：拥有 {have} / 本次闭关消耗 {cost}")
                if have < cost:
                    self.log("WARN", f"聚灵石数量不足（拥有 {have} < 本次消耗 {cost}），不可继续闭关，结束闭关任务并返回")
                    break
            else:
                self.log("INFO", "聚灵石数字未直接读出（可能已提前放入槽位），按按钮状态继续尝试")

            self._run_timed(f"第{i}次闭关：选择凝神露", self._select_ningshenlu, hwnd, dry_run, i)
            # 选完露回到闭关页，再次校验聚灵石（防止选露期间状态变化）
            im_c, cr_c = self._grab(hwnd)
            if self._is_nsl_modal_open(im_c, cr_c):
                self._click_ref(self.CANCEL_NSL_REF[0], self.CANCEL_NSL_REF[1], cr_c, hwnd, dry_run, "关闭残留凝神露窗口")

            started = self._run_timed(f"第{i}次闭关：放入聚灵石并开始", self._place_stones_and_start, hwnd, dry_run)
            if not started:
                self.log("WARN", f"第 {i} 次闭关未能成功点击「开始闭关」（聚灵石可能不足），结束剩余闭关")
                break
            ok_one = self._run_timed(f"第{i}次闭关：跳动画与收灵气球", self._run_animation_and_collect_orbs, hwnd, dry_run, i)
            done_sessions += 1
            if not ok_one:
                break
            self._sleep(0.5, dry_run=dry_run)

        self.log("INFO", f"闭关任务共完成 {done_sessions} 次闭关")
        self._run_timed("闭关：返回洞府主界面", self._finish_biguan_to_main, hwnd, dry_run)
        self.log("SUCCESS", "「洞府 · 闭关修炼（聚灵石与凝神露）」子任务结束，已回到洞府主界面")
        return True

    def _prepare_biguan_entry(self, hwnd, dry_run: bool) -> bool:
        return self._enter_xiulian_home(hwnd, dry_run) and self._enter_biguan_page(hwnd, dry_run)


class XiuweiRunner(BiguanRunner):
    """洞府板块 · 修为灵气球收集（修炼主页角色上方灵气球，按住左键连续上下往返滑动领取）。"""

    # 角色上方灵气球空域（ref 1724×970 坐标：竖屏主体 x≈588~1135，顶部境界标题在 y<75，角色光环 y>360）
    ORB_AIR_ROI_REF = (595, 100, 535, 255)
    # 连续上下往返滑动的列位置与上下折返高度（列间距 65px，远小于灵气球直径，斜向蛇形路径可覆盖整个空域）
    SWIPE_XS_REF = (630, 695, 760, 825, 890, 955, 1020, 1085)
    SWIPE_Y_TOP_REF = 118
    SWIPE_Y_BOT_REF = 338

    def _enter_xiuwei_home(self, hwnd, dry_run: bool) -> bool:
        if not self._enter_xiulian_home(hwnd, dry_run):
            return False
        # 确保停在「修炼」标签而非「闭关」标签
        im, cr = self._grab(hwnd)
        if self._is_biguan_page(im, cr):
            items = self._ocr(im, roi=self._scale_roi((930, 895, 140, 75), cr))
            it = next((x for x in items if _compact(getattr(x, "text", "")) == "修炼"), None)
            sx, _ = self._sx_sy(cr)
            if it is not None:
                self._click(it.center_x, it.center_y - int(round(10 * sx)), cr, hwnd, dry_run, "修炼页底部「修炼」标签")
            else:
                self._click_ref(973, 910, cr, hwnd, dry_run, "修炼页底部「修炼」标签(参考坐标)")
            self._poll_until(hwnd, lambda im2, cr2: not self._is_biguan_page(im2, cr2), timeout=3.0, dry_run=dry_run, interval=0.25)
        return True

    def _count_xw_orbs(self, img, cr) -> int:
        """估算角色上方尚未收集的修为灵气球数量（球内常见「8139.00万」数值或「贪/嗔/痴」单字）。"""
        items = self._ocr(img, roi=self._scale_roi(self.ORB_AIR_ROI_REF, cr))
        n = 0
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if not t:
                continue
            if ("万" in t and any(ch.isdigit() for ch in t)) or re.fullmatch(r"\d{3,}(\.\d+)?", t):
                n += 1
            elif all(ch in "贪嗔痴" for ch in t) and len(t) <= 3:
                n += 1
        return n

    def _build_round_client_points(self, cr) -> list[tuple[int, int]]:
        """构造一个完整「来回」（左→右→左）的连续上下蛇形折线（客户区像素坐标）。"""
        sx, sy = self._sx_sy(cr)
        xs = [int(round(x * sx)) for x in self.SWIPE_XS_REF]
        y_top, y_bot = int(round(self.SWIPE_Y_TOP_REF * sy)), int(round(self.SWIPE_Y_BOT_REF * sy))
        # 16 个列访问点形成左→右→左的连续 V 形斜线往复（先下到左列底，再斜上/斜下穿插）
        seq_x = xs + list(reversed(xs))
        pts: list[tuple[int, int]] = [(xs[0], y_top)]
        for k, x in enumerate(seq_x):
            y = y_bot if k % 2 == 0 else y_top
            # 两折点之间加一个中点，让折线路径更平滑贴合
            if pts:
                px, py = pts[-1]
                pts.append(((px + x) // 2, (py + y) // 2))
            pts.append((x, y))
        return pts

    def _do_xw_swipe_round(self, hwnd, dry_run: bool, label: str) -> None:
        self._check_stop()
        if dry_run:
            self.log("INFO", f"[试运行] {label}：模拟按住左键从左往右连续上下滑动一个来回")
            return
        im, cr = self._grab(hwnd)
        act_checker = getattr(self.executor, "settings_auto_activate", None)
        if callable(act_checker) and act_checker(hwnd) and hwnd:
            self.executor.activate_fn(hwnd)
            try:
                fresh = self.executor.get_client_rect_fn(hwnd)
                if fresh is not None and not getattr(fresh, "is_minimized", False):
                    cr = fresh
            except Exception:
                pass
        pts_client = self._build_round_client_points(cr)
        pts_screen = [(int(cr.left) + cx, int(cr.top) + cy) for cx, cy in pts_client]
        drag_fn = getattr(self.mouse, "drag_path", None)
        if callable(drag_fn):
            drag_fn(pts_screen, speed_px_s=2400.0)
        else:
            # 兜底：不支持长按拖动的模拟驱动按折线关键点依次移动点击（仅用于测试桩）
            for px, py in pts_screen[::4]:
                self.mouse.click_screen(int(px), int(py))

    def _finish_xiuwei_to_main(self, hwnd, dry_run: bool) -> None:
        self._close_reward_overlay_if_open(hwnd, dry_run, "修为收集收尾")
        for _ in range(4):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_reward_overlay(img, cr):
                self._close_reward_overlay_if_open(hwnd, dry_run, "修为收集收尾")
                continue
            if self._is_xiulian_page(img, cr):
                self._click_ref(640, 922, cr, hwnd, dry_run, "修炼主页左下返回箭头回洞府主界面")
                self._poll_until(hwnd, lambda im, cr2: not self._is_xiulian_page(im, cr2), timeout=2.5, dry_run=dry_run, interval=0.25)
                continue
            break
        self.ensure_dongfu_main(hwnd, dry_run)

    def run_xiuwei_daily(self, hwnd, dry_run: bool) -> bool:
        self.log("INFO", "—— 洞府 · 修为灵气球收集任务（左→右连续上下往返滑动领取） ——")
        ok_enter = self._run_timed("进入修炼主页", self._enter_xiuwei_home, hwnd, dry_run)
        if not ok_enter:
            self.log("ERROR", "未能进入「修炼」主页，跳过修为收集并回洞府主界面")
            self._run_timed("修为收集：返回洞府主界面", self._finish_xiuwei_to_main, hwnd, dry_run)
            return False

        self._close_reward_overlay_if_open(hwnd, dry_run, "修为收集前")
        im0, cr0 = self._grab(hwnd)
        before_cnt = self._count_xw_orbs(im0, cr0)
        self.log("INFO", f"修炼主页角色上方当前识别到约 {before_cnt} 个修为灵气球标签，开始按住左键从左往右连续上下滑动、来回两次")

        def _swipe_stage(_h, _d):
            # 固定来回两次即可领完存量灵气球；修为球随时间持续新生，不做无限补滑
            for r in (1, 2):
                self._check_stop()
                self._do_xw_swipe_round(hwnd, dry_run, f"第 {r} 次来回滑动")
                self._sleep(0.35, dry_run=dry_run, scale=False)
            self._sleep(0.5, dry_run=dry_run, scale=False)
            self._close_reward_overlay_if_open(hwnd, dry_run, "修为滑动收球")

        self._run_timed("修为灵气球：标准来回两次滑动", _swipe_stage, hwnd, dry_run)
        self.log("SUCCESS", f"修为灵气球标准来回两次滑动完成（收球前识别标签 {before_cnt} 个）")

        self._run_timed("修为收集：返回洞府主界面", self._finish_xiuwei_to_main, hwnd, dry_run)
        self.log("SUCCESS", "「洞府 · 修为灵气球收集」子任务结束，已回到洞府主界面")
        return True


def _configure_mxz_runner(executor, settings: dict, dry_run: bool, runner: MxzDailyRunner | None = None) -> MxzDailyRunner:
    runner = runner if runner is not None else MxzDailyRunner(executor)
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

    if builtin_key in ("df_daily", "df_yunwei"):
        runner = _configure_mxz_runner(executor, settings, dry_run, runner=DongfuDailyRunner(executor))
        runner._task_key = builtin_key
        title = BUILTIN_MAP[builtin_key]["name"]
        runner.log("INFO", f"========== 开始内置任务：{title} ==========")
        try:
            runner.run_yunwei_daily(hwnd, dry_run)
            runner._check_stop()
        except MacroAbort:
            runner.log("WARN", "任务已被手动停止（F9 / 停止按钮），立即停止后续所有操作与点击")
            return {"done": 0, "failed": 0, "executed": 0, "aborted": True, "builtin_key": builtin_key}
        return {"done": 1, "failed": 0, "executed": 1, "builtin_key": builtin_key}

    if builtin_key == "df_yinshen":
        runner = _configure_mxz_runner(executor, settings, dry_run, runner=YinshenRunner(executor))
        runner._task_key = builtin_key
        title = BUILTIN_MAP[builtin_key]["name"]
        runner.log("INFO", f"========== 开始内置任务：{title} ==========")
        try:
            runner.run_yinshen_daily(hwnd, dry_run)
            runner._check_stop()
        except MacroAbort:
            runner.log("WARN", "任务已被手动停止（F9 / 停止按钮），立即停止后续所有操作与点击")
            return {"done": 0, "failed": 0, "executed": 0, "aborted": True, "builtin_key": builtin_key}
        return {"done": 1, "failed": 0, "executed": 1, "builtin_key": builtin_key}

    if builtin_key == "df_hunfan":
        runner = _configure_mxz_runner(executor, settings, dry_run, runner=HunfanRunner(executor))
        runner._task_key = builtin_key
        title = BUILTIN_MAP[builtin_key]["name"]
        runner.log("INFO", f"========== 开始内置任务：{title} ==========")
        try:
            runner.run_hunfan_daily(hwnd, dry_run)
            runner._check_stop()
        except MacroAbort:
            runner.log("WARN", "任务已被手动停止（F9 / 停止按钮），立即停止后续所有操作与点击")
            return {"done": 0, "failed": 0, "executed": 0, "aborted": True, "builtin_key": builtin_key}
        return {"done": 1, "failed": 0, "executed": 1, "builtin_key": builtin_key}

    if builtin_key == "df_biguan":
        runner = _configure_mxz_runner(executor, settings, dry_run, runner=BiguanRunner(executor))
        runner._task_key = builtin_key
        title = BUILTIN_MAP[builtin_key]["name"]
        runner.log("INFO", f"========== 开始内置任务：{title} ==========")
        tp_bg = settings.get("task_params") or {}
        try:
            bg_count = max(1, min(20, int(tp_bg.get("biguan_count", BiguanRunner.DEFAULT_MAX_SESSIONS))))
        except Exception:
            bg_count = BiguanRunner.DEFAULT_MAX_SESSIONS
        try:
            runner.run_biguan_daily(hwnd, dry_run, max_sessions=bg_count)
            runner._check_stop()
        except MacroAbort:
            runner.log("WARN", "任务已被手动停止（F9 / 停止按钮），立即停止后续所有操作与点击")
            return {"done": 0, "failed": 0, "executed": 0, "aborted": True, "builtin_key": builtin_key}
        return {"done": 1, "failed": 0, "executed": 1, "builtin_key": builtin_key}

    if builtin_key == "df_xiuwei":
        runner = _configure_mxz_runner(executor, settings, dry_run, runner=XiuweiRunner(executor))
        runner._task_key = builtin_key
        title = BUILTIN_MAP[builtin_key]["name"]
        runner.log("INFO", f"========== 开始内置任务：{title} ==========")
        try:
            runner.run_xiuwei_daily(hwnd, dry_run)
            runner._check_stop()
        except MacroAbort:
            runner.log("WARN", "任务已被手动停止（F9 / 停止按钮），立即停止后续所有操作与点击")
            return {"done": 0, "failed": 0, "executed": 0, "aborted": True, "builtin_key": builtin_key}
        return {"done": 1, "failed": 0, "executed": 1, "builtin_key": builtin_key}

    if builtin_key == "df_dongtian":
        runner = _configure_mxz_runner(executor, settings, dry_run, runner=DongtianRunner(executor))
        runner._task_key = builtin_key
        title = BUILTIN_MAP[builtin_key]["name"]
        runner.log("INFO", f"========== 开始内置任务：{title} ==========")
        try:
            runner.run_dongtian_daily(hwnd, dry_run)
            runner._check_stop()
        except MacroAbort:
            runner.log("WARN", "任务已被手动停止（F9 / 停止按钮），立即停止后续所有操作与点击")
            return {"done": 0, "failed": 0, "executed": 0, "aborted": True, "builtin_key": builtin_key}
        return {"done": 1, "failed": 0, "executed": 1, "builtin_key": builtin_key}

    if builtin_key in ("mxz_daily",) + MXZ_SUB_KEYS:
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
