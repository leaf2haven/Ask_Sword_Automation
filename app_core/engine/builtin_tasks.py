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
from ..vision.matcher import MatchResult, imread_unicode, match_template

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
        "desc": "修炼主页进闭关 → 聚灵石不足自动结束 → 一次统计凝露库存按优先级规划切换（可设 0 次只打开闭关主页查看）",
        "implemented": True,
    },
    {
        "key": "df_xiuwei",
        "name": "修为灵气球收集（滑动领取）",
        "desc": "进入修炼主页 → 角色上方累计修为灵气球用鼠标按住左键从左往右连续上下滑动、来回两次领完 → 回洞府主界面",
        "implemented": True,
    },
    {
        "key": "df_lilian",
        "name": "每日历练（前往日常与领奖开宝箱）",
        "desc": "洞府历练主页 → 按需完成宗门修葺/心法感悟/论剑台/宗门任务（下方可设修葺与刷新次数） → 连领首格已完成奖励 → 点亮金色宝箱开全部历练奖励 → 回洞府",
        "implemented": True,
    },
]

ZM_SUBTASKS = [
    {
        "key": "zm_xiushan",
        "name": "宗门修葺",
        "desc": "底部宗门 → 宗门大殿 → 右上修葺 → 按今日剩余次数补齐到设定目标次数（可设 0）→ 关弹窗再返回宗门主界面",
        "implemented": True,
    },
    {
        "key": "zm_task",
        "name": "宗门任务",
        "desc": "宗门主界面 → 宗门任务 → 自动接取紫及紫以上/一键领取/按设定刷新次数刷新/补接满 5 槽 → 返回宗门主界面",
        "implemented": True,
    },
]

SIGN_SUBTASKS = [
    {
        "key": "sign_changsheng",
        "name": "长生阁每日签到（星官赐福）",
        "desc": "右侧竖条找长生阁 → 星官赐福签到页点右上角带红点的奖励格 → 奖励窗关空白 → 左下返回灭星舟主页",
        "implemented": True,
    },
    {
        "key": "sign_yumo",
        "name": "御魔之境（领取奖励与报名明天）",
        "desc": "右侧竖条御魔之境 → 有蓝色领取先领并关奖励窗 → 点黄色报名参加明日活动 → 回灭星舟主页",
        "implemented": True,
    },
    {
        "key": "sign_ziwei",
        "name": "紫薇宝库免费奖励领取（只领不买）",
        "desc": "右侧竖条紫薇宝库 → 双卡领取 → 每日特惠发光宝箱 → 天命特惠发光宝箱 → 日/周礼包免费领 → 回主页（绝不点购买充值）",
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
        "desc": "大功能总开关控制下方全部小任务；也可展开后单独勾选要执行的小任务",
        "implemented": True,
        "subtasks": ZM_SUBTASKS,
    },
    {
        "key": "sign_daily",
        "name": "每日签到和领取",
        "desc": "长生阁每日签到、御魔之境奖励与报名、紫薇宝库免费奖励领取",
        "implemented": True,
        "subtasks": SIGN_SUBTASKS,
    },
]

# 同时登记子任务键，供 MainWindow 队列、灯色、参数读取统一按 builtin_key 调度
BUILTIN_MAP = {b["key"]: b for b in BUILTIN_TASKS}
for _parent_key, _parent_title, _subs in (
    ("mxz_daily", "灭星舟", MXZ_SUBTASKS),
    ("df_daily", "洞府", DF_SUBTASKS),
    ("zm_daily", "宗门", ZM_SUBTASKS),
    ("sign_daily", "每日签到", SIGN_SUBTASKS),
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
ZM_SUB_KEYS = tuple(s["key"] for s in ZM_SUBTASKS)
SIGN_SUB_KEYS = tuple(s["key"] for s in SIGN_SUBTASKS)
BUILTIN_SUB_KEYS = MXZ_SUB_KEYS + DF_SUB_KEYS + ZM_SUB_KEYS + SIGN_SUB_KEYS
MXZ_PARENT_KEY = "mxz_daily"

MXZ_TEMPLATE_DIR = TEMPLATE_DIR / "reference" / "灭星舟" / "识别模板"
DF_TEMPLATE_DIR = TEMPLATE_DIR / "reference" / "洞府" / "识别模板"
ZM_TEMPLATE_DIR = TEMPLATE_DIR / "reference" / "宗门" / "识别模板"

# 参考客户区尺寸（灭星舟参考截图原图 1724×970）
REF_W, REF_H = 1724, 970

# 模板匹配失败时的统一 OCR 文字兜底配置：
#   keywords: 候选文字标签（按优先级依次匹配，支持别名，兼容「图标相同文字不同 / 图标不同文字相同」）；
#   dy:       点击位置相对文字中心的纵向偏移（参考分辨率像素，负值=点文字上方图标中心，0=直接点文字本身）；
#   max_w:    允许命中的标签最大宽度（参考像素），避免误点长句说明文字；
#   pad_bottom: 在原模板搜索 ROI 底部额外扩展的参考像素，防止「只裁图标不含文字」的 ROI 把下方标签裁掉。
TEMPLATE_OCR_FALLBACK: dict[str, dict] = {
    "恭喜获得标题.png": {"keywords": ["恭喜获得", "获得奖励"], "dy": 0, "max_w": 260},
    "返回图标1.png": {"keywords": ["返回"], "dy": -16, "max_w": 110},
    "确认按钮.png": {"keywords": ["确认", "确定"], "dy": 0, "max_w": 100},
    "灭星舟底栏图标.png": {"keywords": ["灭星舟"], "dy": -14, "max_w": 100},
    "一键收取按钮_储物袋.png": {"keywords": ["一键收取", "一键领取"], "dy": 0, "max_w": 140},
    "领取按钮.png": {"keywords": ["领取"], "dy": 0, "max_w": 100},
    "探索等阶宝箱_大千古界.png": {"keywords": ["探索等阶", "探索等级"], "dy": -54, "max_w": 130},
    "大千古界-快速探索图标.png": {"keywords": ["快速探索"], "dy": -40, "max_w": 115},
    "天魔入侵图标.png": {"keywords": ["天魔入侵"], "dy": -32, "max_w": 115},
    "魔窟觅宝图标.png": {"keywords": ["魔窟觅宝"], "dy": -26, "max_w": 115},
    "天魔入侵-魔窟觅宝-寻觅按钮.png": {"keywords": ["寻觅"], "dy": 0, "max_w": 90},
    "云尾助手-执行计划按钮.png": {"keywords": ["执行计划"], "dy": 0, "max_w": 125},
    "云尾助手.png": {"keywords": ["云尾助手"], "dy": -34, "max_w": 120},
    "洞天-一键收货按钮.png": {"keywords": ["一键收货"], "dy": 0, "max_w": 125},
    "洞府-魂幡图标.png": {"keywords": ["魂幡"], "dy": -40, "max_w": 85},
    "洞府-神秘罗盘图标.png": {"keywords": ["神秘罗盘"], "dy": -36, "max_w": 115},
    "宗门系统-宗门大殿右上角修葺按钮.png": {"keywords": ["修葺"], "dy": 0, "max_w": 90},
    "御魔之境-领取按钮.png": {"keywords": ["领取"], "dy": 0, "max_w": 100},
    "御魔之境-报名参加按钮.png": {"keywords": ["报名参加"], "dy": 0, "max_w": 125},
}

# 未列入上表的模板：剥掉模块前缀与「图标/按钮/模板」等通用后缀推导默认 OCR 关键词（视觉小图标专用除外）
_TPL_OCR_STRIP_PREFIXES = (
    "天魔入侵-", "魔窟觅宝-", "炼丹炼器助手板块-", "御魔之境-", "大千古界-",
    "宗门系统-", "洞府-", "洞天-", "云尾助手-", "灭星舟-",
)
_TPL_OCR_STRIP_SUFFIXES = ("小人图标", "图标", "按钮", "模板")


def _derive_tpl_ocr_keywords(fname: str) -> list[str]:
    stem = Path(str(fname)).stem.strip()
    for pre in _TPL_OCR_STRIP_PREFIXES:
        if stem.startswith(pre) and len(stem) > len(pre):
            stem = stem[len(pre):]
            break
    changed = True
    while changed:
        changed = False
        for suf in _TPL_OCR_STRIP_SUFFIXES:
            if stem.endswith(suf) and len(stem) > len(suf):
                stem = stem[:-len(suf)]
                changed = True
    stem = stem.rstrip("0123456789").strip("_-")
    # 纯图形小件（如红袋子、小人徽章）没有可靠文字标签，不强行 OCR 乱猜
    if not stem or stem in ("红色袋子", "红袋子"):
        return []
    return [stem]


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
        # 统一跳过/关闭弹窗点：窗口左下角返回小图标位置（页面返回导航用）
        self._blank_pt_ref = (640, 922)
        # 奖励弹窗专用关窗真空白点：实测定格测量「恭喜获得」等奖励窗底部的半透明返回箭头图标占 x=614~655、y=906~946，
        # 旧点 (640,922) 正中该箭头热区导致点击被按钮吞掉关不掉窗！(602,955) 为竖屏窄条内左下角纯黑空白，远离箭头与提示文字。
        self._reward_blank_pt_ref = (602, 955)
        self._reward_blank_alt_ref = (604, 878)  # 备用真空白位（返回箭头正上方左侧空白），仅在首点多次无效时交替补点
        # 收益详情弹窗（探索收益/深渊收益等）实测关闭点：弹窗面板下缘下方空白位
        self._reward_close_pt_ref = (862, 885)
        # 全局弹窗/公告防护（用户全局规则）：任何任务点击前发现遮挡弹窗先点左下角位置关闭
        self._popup_guard_enabled = True
        self._popup_guard_busy = False
        # 公告关窗连续失败计数与冷却（防两侧黑色画布吞点击时陷入无限点空白死循环）
        self._ann_guard_fail_streak = 0
        self._ann_guard_cooldown_until = 0.0

    # ---------- 全局弹窗防护 ----------
    def _find_guard_popup_kind(self, img, cr) -> str | None:
        """快速判断当前是否有需要关掉的公告/广告/残留奖励弹窗；正常页面返回 None。"""
        # 1) 「恭喜获得」奖励窗标题毫秒级模板（残留奖励窗挡住按钮时也统一关掉）
        if self._find_tpl(img, "恭喜获得标题.png", threshold=0.80, roi=self._scale_roi((620, 125, 490, 130), cr)) is not None:
            return "奖励结算弹窗"
        # 2) 底部公告/广告提示区一次小 OCR：覆盖「点击空白(区域)关闭」「今日/本周不再提醒」「前往查看」等弹窗特征
        all_txt = self._ocr_text_in(img, cr, (560, 690, 620, 279))
        has_popup_hint = (
            ("点击空白" in all_txt and ("关闭" in all_txt or "消失" in all_txt))
            or any(k in all_txt for k in ("空白区域关闭", "空白处关闭", "任意处关闭", "点击屏幕任意处", "不再提醒", "前往查看"))
        )
        if not has_popup_hint:
            return None
        # 保护任务自身的确认对话框：带「取消」按钮的是交互确认框（如快速探索确认、修葺/刷新确认），绝不在这里关掉
        if self._find_cancel_btn(img, cr) is not None:
            return None
        return "公告/广告弹窗"

    # ---------- 公告弹窗关窗策略（兼容两侧黑色无效画布竖条布局 bug） ----------
    def _detect_black_side_canvas(self, img, cr) -> tuple[int, int]:
        """检测画面左右两侧的纯黑/近黑无效画布宽度（客户区像素）。

        正常灭星舟主页左边缘 x=35 为彩色场景（粉色云海 R/B 高），不会判定为黑画布；
        当游戏出现竖状长条布局 bug 时两侧被纯黑遮罩画布覆盖，黑画布会吞掉鼠标点击。
        """
        try:
            sx, sy = self._sx_sy(cr)
            y0, y1 = max(0, int(70 * sy)), min(img.shape[0], int(cr.height * 0.94))
            band = img[y0:y1:6, :, :]
            if band.size == 0:
                return 0, 0
            maxch = band.max(axis=2)
            col_p95 = np.percentile(maxch, 95, axis=0)  # 整列绝大多数像素都很暗才算画布，忽略偶发亮点
            black = col_p95 < 24.0
            left_w = 0
            while left_w < len(black) and black[left_w]:
                left_w += 1
            right_w = 0
            while right_w < len(black) and black[len(black) - 1 - right_w]:
                right_w += 1
            return int(left_w), int(right_w)
        except Exception:
            return 0, 0

    def _announcement_back_pos(self, img, cr, variant: int = 0) -> tuple[int, int, str]:
        """返回竖状长条类手机布局左下角「返回」位置（客户区像素）及来源说明。

        优先级：匹配到的返回箭头图标中心 → 按两侧黑画布宽度推算的竖条内左下返回点 → 竖屏参考返回点 (639,923)。
        该位置在弹窗外左下，距离「不再提醒」勾选框（约 x≥755）与「前往查看」按钮（x≥800）均有充足安全距离。
        """
        sx, sy = self._sx_sy(cr)
        m = self._find_tpl(img, "返回图标1.png", threshold=0.85, roi=self._scale_roi((0, 860, 780, 110), cr), ocr_fallback=False)
        if m is not None:
            return int(m.center[0]), int(m.center[1]), "返回箭头图标(模板匹配)"

        lw, rw = self._detect_black_side_canvas(img, cr)
        if lw >= int(110 * sx) and lw < int(cr.width * 0.38):
            strip_w = max(200, cr.width - lw - rw)
            bx = int(round(lw + max(26 * sx, min(78 * sx, strip_w * 0.092))))
            by = int(round(923 * sy))
            if variant % 3 == 1:
                bx += int(round(16 * sx))
            elif variant % 3 == 2:
                by = int(round(932 * sy))
            return int(bx), int(by), f"竖条布局左下返回位(按左侧黑画布 {lw}px 推算)"
        bx = int(round((635 + (14 if variant % 3 == 1 else (-12 if variant % 3 == 2 else 0))) * sx))
        by = int(round((923 + (8 if variant % 3 == 2 else 0)) * sy))
        return bx, by, "竖状长条参考左下返回位"

    def _sanitize_ann_point(self, img, cr, tx: int, ty: int) -> tuple[int, int]:
        """OCR 安全护栏：确保兜底点击点不落在「不再提醒/提醒/前往查看」等文字或勾选框上（左移避开）。"""
        try:
            sx, sy = self._sx_sy(cr)
            items = self._ocr(img, roi=self._scale_roi((420, 820, 820, 145), cr))
            for it in items:
                t = _compact(getattr(it, "text", ""))
                if not any(k in t for k in ("不再提醒", "今日不再", "本周不再", "提醒", "前往查看", "前往报名")):
                    continue
                box = getattr(it, "box", None)
                xs = [int(p[0]) for p in box] if box else []
                x_left = min(xs) if xs else int(getattr(it, "center_x", 860)) - 70
                it_cy = int(getattr(it, "center_y", ty))
                # 勾选框在文字左侧约 32px；点击点若靠近文字左缘/勾选框或高度重合，向左移到勾选框左侧至少 115px 处
                danger_left = x_left - int(58 * sx)
                if abs(ty - it_cy) < int(38 * sy) and tx > danger_left - int(105 * sx):
                    lw, _ = self._detect_black_side_canvas(img, cr)
                    min_x = max(lw + int(22 * sx), int(15 * sx))
                    new_tx = max(min_x, x_left - int(185 * sx))
                    if new_tx != tx:
                        tx = int(new_tx)
        except Exception:
            pass
        return int(tx), int(ty)

    def _click_ann_back_fallback(self, img, cr, hwnd, dry_run: bool, variant: int = 0) -> None:
        bx, by, how = self._announcement_back_pos(img, cr, variant=variant)
        bx, by = self._sanitize_ann_point(img, cr, bx, by)
        self.log("INFO", f"采用兜底策略：点击{how} ({bx},{by}) 关闭公告（避开勾选框与两侧黑画布）")
        self._click_fast(bx, by, cr, hwnd, dry_run, f"{how}关闭公告", post_sleep=0.2)

    def _run_global_popup_guard(self, hwnd, dry_run: bool) -> None:
        """全局规则：任务过程中出现弹窗公告/广告遮挡先关弹窗再继续；若两侧黑画布吞掉左下空白点击，自动改点竖条左下返回位。"""
        if not self._popup_guard_enabled or self._popup_guard_busy or dry_run or not hwnd:
            return
        prev = self._popup_guard_busy
        self._popup_guard_busy = True
        blank_tries = 0
        try:
            for layer in range(8):
                self._check_stop()
                if time.monotonic() < self._ann_guard_cooldown_until:
                    # 冷却期间只放行奖励结算窗快速关闭，公告判定直接跳过以防卡死任务
                    img, cr = self._grab(hwnd)
                    if self._find_tpl(img, "恭喜获得标题.png", threshold=0.80, roi=self._scale_roi((620, 125, 490, 130), cr)) is None:
                        return
                    kind = "奖励结算弹窗"
                else:
                    img, cr = self._grab(hwnd)
                    kind = self._find_guard_popup_kind(img, cr)
                if kind is None:
                    if self._ann_guard_fail_streak > 0:
                        self.log("INFO", "全局弹窗防护：公告弹窗已成功关闭，恢复正常任务流程")
                    self._ann_guard_fail_streak = 0
                    return
                sx, sy = self._sx_sy(cr)
                if kind == "公告/广告弹窗":
                    # 前 2 击仍点原左下安全位 (35,800)：兼容「叠了多层公告，关掉一层下面还有一层」的正常情况
                    if self._ann_guard_fail_streak == 0 and blank_tries < 2:
                        blank_tries += 1
                        tx, ty = int(round(35 * sx)), int(round(800 * sy))
                        self.log("WARN", f"全局弹窗防护：检测到{kind}遮挡界面，先点左下安全空白 ({tx},{ty}) 关闭（第 {blank_tries} 击）")
                        self._click_fast(tx, ty, cr, hwnd, dry_run, f"全局防护点左下安全位关闭{kind}", post_sleep=0.2)
                        gone = self._poll_until(hwnd, lambda im, c: self._find_guard_popup_kind(im, c) != "公告/广告弹窗", timeout=0.65, dry_run=dry_run, interval=0.2)
                        if gone:
                            self._ann_guard_fail_streak = 0
                        continue

                    # 左下空白连点无效或已记录失败：改点竖状长条左下返回位
                    reason = "之前空白位尝试未关闭该公告" if self._ann_guard_fail_streak > 0 else "左下安全空白连点 2 次未关闭公告（疑似黑画布吞点击）"
                    self.log("WARN", f"全局弹窗防护：{reason}，改点竖状长条左下角返回位置关闭公告")
                    self._click_ann_back_fallback(img, cr, hwnd, dry_run, variant=max(0, self._ann_guard_fail_streak - 1))
                    gone = self._poll_until(hwnd, lambda im, c: self._find_guard_popup_kind(im, c) != "公告/广告弹窗", timeout=0.8, dry_run=dry_run, interval=0.2)
                    if gone:
                        self._ann_guard_fail_streak = 0
                        continue
                    self._ann_guard_fail_streak += 1
                    if self._ann_guard_fail_streak >= 12:
                        self._ann_guard_cooldown_until = time.monotonic() + 20.0
                        self.log("WARN", "公告弹窗连续 12 次兜底尝试仍未关闭（可能为特殊界面文字误判或游戏异常），公告防护进入 20 秒冷却避免阻塞任务，继续执行原操作")
                        return
                    continue

                # 奖励结算窗：保持左下真空白 (602,955) 关闭策略
                tx, ty = self._reward_blank_pt_ref[0] * sx, self._reward_blank_pt_ref[1] * sy
                self.log("WARN", f"全局弹窗防护：检测到{kind}遮挡界面，点击左下真空白 ({int(round(tx))},{int(round(ty))}) 关闭（第 {layer + 1} 层）")
                self._click_fast(tx, ty, cr, hwnd, dry_run, f"全局防护点左下安全位关闭{kind}", post_sleep=0.2)
                self._poll_until(hwnd, lambda im, c: self._find_guard_popup_kind(im, c) is None, timeout=0.8, dry_run=dry_run, interval=0.2)
            self.log("WARN", "全局弹窗防护：连续处理多层后仍可能存在残留遮挡，继续尝试当前操作")
        finally:
            self._popup_guard_busy = prev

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

    def _ocr_text_in(self, img, cr, ref_roi: tuple[int, int, int, int]) -> str:
        items = self._ocr(img, roi=self._scale_roi(ref_roi, cr))
        return "".join(_compact(getattr(x, "text", "")) for x in items)

    def _click(self, cx: float, cy: float, cr, hwnd: int | None, dry_run: bool, desc: str = "") -> None:
        self._check_stop()
        if self._popup_guard_enabled and not self._popup_guard_busy and not dry_run and hwnd:
            self._run_global_popup_guard(hwnd, dry_run)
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

    def _click_fast(self, cx: float, cy: float, cr, hwnd, dry_run: bool, desc: str = "", post_sleep: float = 0.12) -> None:
        """与 _click 同样的实时原点与激活保护，但点完后只短停 post_sleep（用于奖励窗连续点空白快关）。"""
        self._check_stop()
        if self._popup_guard_enabled and not self._popup_guard_busy and not dry_run and hwnd:
            self._run_global_popup_guard(hwnd, dry_run)
            self._check_stop()
        cx_i, cy_i = int(round(cx)), int(round(cy))
        if dry_run:
            self.log("INFO", f"[试运行] 将快速点击 {desc or '目标'} → ({cx_i}, {cy_i})")
            return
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
        self._check_stop()
        self.mouse.click_screen(int(base_left) + cx_i, int(base_top) + cy_i)
        self.log("INFO", f"已点击 {desc or '目标'} → ({cx_i}, {cy_i})")
        self._sleep(post_sleep, dry_run=dry_run, scale=False)

    def _click_ref(self, x: float, y: float, cr, hwnd, dry_run: bool, desc: str) -> None:
        cx, cy = self._ref_to_client(x, y, cr)
        self._click(cx, cy, cr, hwnd, dry_run, desc)

    def _click_blank_close(self, cr, hwnd, dry_run: bool, desc: str = "点击空白区域关闭弹窗") -> None:
        self._click_ref(self._blank_pt_ref[0], self._blank_pt_ref[1], cr, hwnd, dry_run, desc)

    def _click_reward_blank(self, cr, hwnd, dry_run: bool, desc: str = "点左下角空白处关闭奖励弹窗", alt: bool = False) -> None:
        """只用于关闭奖励弹窗：点击弹窗外左下角纯空白处，绝不碰半透明返回箭头热区或奖励面板本体。"""
        rx, ry = self._reward_blank_alt_ref if alt else self._reward_blank_pt_ref
        sx, sy = self._sx_sy(cr)
        self._click_fast(int(round(rx * sx)), int(round(ry * sy)), cr, hwnd, dry_run, desc, post_sleep=0.12)

    def _tpl(self, fname: str) -> np.ndarray | None:
        """统一模板查找：当前 runner 目录 → 灭星舟识别模板 → 洞府识别模板 → templates 根目录（跨任务通用小图标/按钮）。"""
        if fname in self._tpl_cache:
            return self._tpl_cache[fname]
        candidates = (
            self.template_dir / fname,
            MXZ_TEMPLATE_DIR / fname,
            DF_TEMPLATE_DIR / fname,
            ZM_TEMPLATE_DIR / fname,
            TEMPLATE_DIR / fname,
        )
        p = next((c for c in candidates if c.exists()), None)
        if p is None:
            self.log("WARN", f"识别模板缺失：{fname}（将尝试 OCR 兜底）")
            self._tpl_cache[fname] = None
            return None
        arr = imread_unicode(p)
        self._tpl_cache[fname] = arr
        return arr

    def _find_tpl(self, img: np.ndarray, fname: str, threshold: float = 0.88, roi=None, ocr_fallback: bool = False):
        """统一模板匹配入口：默认纯模板匹配（状态判定零额外 OCR 开销、不误判弹窗）；
        对需要「图标不同但文字相同」兜底的点击目标，传 ocr_fallback=True 后，模板未命中或模板缺失时自动走 OCR 文字定位点击点。

        返回统一的 MatchResult（.center 即推荐点击位置），调用方无需改动点击逻辑。
        """
        self._check_stop()
        t = self._tpl(fname)
        if t is not None:
            found = match_template(img, t, threshold=threshold, max_results=1, roi=roi)
            if found:
                return found[0]
        if not ocr_fallback or self.ocr_fn is None:
            return None
        pos_info = self._find_tpl_ocr_pos(img, fname, roi=roi)
        if pos_info is None:
            return None
        cx, cy, _kw = pos_info
        sx, sy = img.shape[1] / REF_W, img.shape[0] / REF_H
        bw, bh = max(8, int(round(80 * sx))), max(8, int(round(34 * sy)))
        mx, my = int(cx) - bw // 2, int(cy) - bh // 2
        sc = round(min(0.95, max(0.80, float(threshold))), 4)
        return MatchResult(x=mx, y=my, w=bw, h=bh, score=sc)

    def _find_tpl_ocr_pos(self, img: np.ndarray, fname: str, roi=None, keywords=None, dy_ref=None):
        """模板 OCR 兜底核心：在原搜索 ROI（适度向下扩展以容纳图标下方文字）内识别文字并计算点击点。

        返回 (click_x, click_y, matched_kw)（客户区像素），找不到返回 None；日志按模板名 4s 节流防刷屏。
        """
        self._check_stop()
        if self.ocr_fn is None:
            return None
        spec = TEMPLATE_OCR_FALLBACK.get(fname) or {}
        kws = keywords if keywords is not None else spec.get("keywords")
        if not kws:
            kws = _derive_tpl_ocr_keywords(fname)
        if isinstance(kws, str):
            kws = [kws]
        kws = [k for k in kws if k]
        if not kws:
            return None
        dy = float(dy_ref if dy_ref is not None else spec.get("dy", 0))
        max_w_ref = float(spec.get("max_w", 160))
        sx, sy = img.shape[1] / REF_W, img.shape[0] / REF_H
        ih, iw = img.shape[:2]

        ocr_roi = None
        if roi is not None:
            rx, ry, rw, rh = [int(v) for v in roi]
            pad_x = max(4, int(round(16 * sx)))
            pad_top = max(2, int(round(8 * sy)))
            pad_bot = max(8, int(round(float(spec.get("pad_bottom", 68)) * sy)))
            x1 = max(0, rx - pad_x)
            y1 = max(0, ry - pad_top)
            x2 = min(iw, rx + max(1, rw) + pad_x)
            y2 = min(ih, ry + max(1, rh) + pad_bot)
            if x2 - x1 >= 8 and y2 - y1 >= 8:
                ocr_roi = (x1, y1, x2 - x1, y2 - y1)
        try:
            items = self._ocr(img, roi=ocr_roi)
        except Exception as exc:
            if type(exc).__name__ == "MacroAbort":
                raise
            return None
        if not items:
            return None

        # 第一遍优先精确等值短词（防止「领取」误命中「一键领取」、「确认」误命中整句提示）；
        # 第二遍再用通用短标签定位（兼容 OCR 合并相邻文字框时按比例推算子标签中心）。
        exact_kws = {_compact(k) for k in kws if _compact(k)}
        chosen = None
        matched_kw = kws[0]
        # 1a) 严格全等短词优先于包含匹配（确保「领取」优先于「一键领取」、「确认」优先于「确认执行」）
        for kw in kws:
            kc = _compact(kw)
            for it in items:
                tc = _compact(getattr(it, "text", ""))
                box = getattr(it, "box", None)
                bw = (max(p[0] for p in box) - min(p[0] for p in box)) if box and len(box) >= 2 else 0.0
                if tc and tc == kc and (bw <= 0 or bw <= max_w_ref * sx):
                    chosen = it
                    matched_kw = kw
                    break
            if chosen is not None:
                break
        # 1b) 严格等值未命中时，再接受前后仅多 1~2 字的短标签
        if chosen is None:
            for kw in kws:
                kc = _compact(kw)
                for it in items:
                    tc = _compact(getattr(it, "text", ""))
                    box = getattr(it, "box", None)
                    bw = (max(p[0] for p in box) - min(p[0] for p in box)) if box and len(box) >= 2 else 0.0
                    if tc and kc and len(tc) <= len(kc) + 2 and kc in tc and (bw <= 0 or bw <= max_w_ref * sx):
                        chosen = it
                        matched_kw = kw
                        break
                if chosen is not None:
                    break
        if chosen is None:
            import types as _types
            fake_cr = _types.SimpleNamespace(width=iw, height=ih)
            pos = self._find_label_xy(items, kws, fake_cr, max_w_ref=max_w_ref)
            if pos is None:
                return None
            lx, ly = int(pos[0]), int(pos[1])
        else:
            lx, ly = int(chosen.center_x), int(chosen.center_y)
            # 若框内混入了前后少量字符，借用 _find_label_xy 的比例细分让落点更准
            if _compact(getattr(chosen, "text", "")) not in exact_kws:
                import types as _types
                fake_cr = _types.SimpleNamespace(width=iw, height=ih)
                sub = self._find_label_xy([chosen], [matched_kw], fake_cr, max_w_ref=max_w_ref)
                if sub is not None:
                    lx, ly = int(sub[0]), int(sub[1])

        cx = max(0, min(iw - 1, int(round(lx))))
        cy = max(0, min(ih - 1, int(round(ly + dy * sy))))
        now = time.monotonic()
        last_map = getattr(self, "_ocr_fb_log_ts", None)
        if last_map is None:
            last_map = {}
            self._ocr_fb_log_ts = last_map
        if now - float(last_map.get(fname, 0.0)) >= 4.0:
            last_map[fname] = now
            self.log("INFO", f"模板「{fname}」未匹配成功，已通过 OCR 文字「{matched_kw}」定位点击点 ({cx}, {cy})")
        return (cx, cy, matched_kw)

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
    def _back_arrow_match(self, img, cr, roi=None):
        """统一用根目录 `返回图标1.png` 匹配左下返回箭头（竖屏 (639,923) 与横屏 (50,923) 均 0.996~1.0，普通主页 0 误配）。"""
        search_roi = roi if roi is not None else self._scale_roi((0, 860, 780, 110), cr)
        return self._find_tpl(img, "返回图标1.png", threshold=0.85, roi=search_roi)

    def _reward_popup_open(self, img, cr) -> bool:
        """判断收益详情弹窗是否仍在打开：高阈值启用按钮模板（防把确认框蓝取消/金确认误配成收益钮）+ 标题 OCR。"""
        roi = self._scale_roi((700, 540, 420, 340), cr)
        # 注意阈值必须 ≥0.90：0.72 下「一键收取」模板会把确认框蓝取消钮配到 0.82、「领取」模板会把金确认钮配到 0.79！
        # 变灰按钮即使模板低分漏掉，也有下方标题「收益/储物袋」OCR 兜底识别，不会漏判已打开的收益面板。
        for fname in ("一键收取按钮_储物袋.png", "领取按钮.png"):
            m = self._find_tpl(img, fname, threshold=0.90, roi=roi)
            if m is not None and self._btn_is_enabled_color(img, int(m.center[0]), int(m.center[1])):
                return True
        items = self._ocr(img, roi=self._scale_roi((620, 95, 500, 95), cr))
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if "收益" in t or "储物袋" in t:
                return True
        return False

    def _find_cancel_btn(self, img, cr):
        """在模态弹窗左下取消按钮区找「取消」按钮（蓝/灰蓝可点），返回 (cx, cy) 或 None。"""
        items = self._ocr(img, roi=self._scale_roi((610, 500, 250, 210), cr))
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if t == "取消" or (t.endswith("取消") and len(t) <= 4):
                return (int(it.center_x), int(it.center_y))
        return None

    def _dismiss_modal_confirm_if_open(self, hwnd, img, cr, dry_run: bool, desc: str = "关闭确认弹窗(点取消)") -> bool:
        """若当前开着带「取消/确认(确定)」双按钮的模态确认框，点「取消」关闭并返回 True。

        这类模态确认框点窗外空白 (640,922) 无效，绝不能拿点空白关奖励窗的方式去关它。
        """
        c_pos = self._find_cancel_btn(img, cr)
        if c_pos is not None and self._find_dialog_confirm_btn(img, cr) is not None:
            self._click(c_pos[0], c_pos[1], cr, hwnd, dry_run, desc)
            self._poll_until(hwnd, lambda im, c: self._find_cancel_btn(im, c) is None, timeout=1.5, dry_run=dry_run, interval=0.15)
            return True
        return False

    def _find_dialog_confirm_btn(self, img, cr):
        """统一识别确认弹窗右侧金色确认按钮（返回带 .center 的对象或 None）。

        - 「确定」字样直接匹配根目录 `templates/确认按钮.png`（实测云尾/修葺确定钮 0.82，非弹窗页 <0.45）；
        - 「确认」字样（如快速探索弹窗）在右侧 ROI 用 OCR 精确读「确认」+ 金色启用颜色兜底；
        - 只在右侧 ROI (x≥850) 搜索，物理避开左侧蓝色「取消」按钮。
        """
        sx, sy = self._sx_sy(cr)
        roi_cfm = self._scale_roi((850, 490, 260, 200), cr)
        m_dq = self._find_tpl(img, "确认按钮.png", threshold=0.78, roi=roi_cfm)
        if m_dq is not None and self._btn_is_enabled_color(img, int(m_dq.center[0]), int(m_dq.center[1])):
            return m_dq
        items = self._ocr(img, roi=self._scale_roi((850, 500, 260, 190), cr))
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if t in ("确认", "确定") or (len(t) <= 4 and (t.endswith("确认") or t.endswith("确定")) and "取消" not in t):
                cx, cy = int(it.center_x), int(it.center_y)
                if self._btn_is_enabled_color(img, cx, cy):
                    import types as _t
                    return _t.SimpleNamespace(center=(cx, cy), score=float(getattr(it, "score", 1.0)), x=cx - 60, y=cy - 25, w=120, h=50)
        return None

    def _park_mouse(self, cr, hwnd, ref_xy: tuple[int, int] = (700, 500)) -> None:
        """把鼠标移离刚点过的功能图标，避免悬停发光改变图标外观导致下一轮模板匹配掉分。"""
        try:
            mx, my = self._ref_to_client(ref_xy[0], ref_xy[1], cr)
            self.mouse.move_to(int(cr.left) + mx, int(cr.top) + my, duration=0.08)
        except Exception:
            pass

    def _close_reward_popup(self, hwnd, dry_run: bool, max_rounds: int = 5) -> bool:
        """统一委托给 close_reward_window_fast：同时处理挂机收益详情窗与它上方叠出的「恭喜获得」奖励窗。"""
        return self.close_reward_window_fast(hwnd, dry_run, context="关闭收益窗口", max_rounds=max(5, max_rounds))

    def _btn_is_enabled_color(self, img, cx: int, cy: int) -> bool:
        """按钮中心区域是否金色或蓝色启用态（避开右上角红点/「已满」角标）：金色 R-B>20，蓝色 B-R>25，灰色通道差≈0 排除。"""
        patch = img[max(0, cy - 10):min(img.shape[0], cy + 10), max(0, cx - 30):min(img.shape[1], cx + 30)]
        if patch.size == 0:
            return False
        b_mean = float(patch[:, :, 0].mean())
        r_mean = float(patch[:, :, 2].mean())
        return ((r_mean - b_mean) > 20.0 and r_mean > 90.0) or ((b_mean - r_mean) > 25.0 and b_mean > 100.0)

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

    # ---------- 游戏启动 / 登录 / 进入主界面 就绪门 ----------
    def _is_game_entry_screen(self, img, cr) -> bool:
        """判断是否已进入游戏内主场景（含灭星舟主页带公告弹窗的状态）；启动器/登录页/加载页一律 False。

        实测特征（1723×969 客户区）：
        - 登录页左上是「游戏版本：V…」、中下是「踏入仙途」、底部是备案文字（不含「灭星舟」）；
        - 启动器（Qt663QWindowIcon）底栏 OCR 为空；
        - 进入游戏后左上是「大乘中期·十七重 39.90%」，灭星舟带公告弹窗时底部弹窗含「不再提醒」或「点击空白…关闭」，
          灭星舟或洞府主页底栏含「灭星舟」。统一满足其一即视为已进入游戏，后续弹窗交给 step1 安全关闭。
        """
        top_txt = self._ocr_text_in(img, cr, (10, 0, 230, 45))
        if "期" in top_txt and ("重" in top_txt or "%" in top_txt) and "版本" not in top_txt:
            return True
        bt_txt = self._ocr_text_in(img, cr, (480, 890, 740, 70))
        if "灭星舟" in bt_txt:
            return True
        if self._back_arrow_match(img, cr) is not None:
            return True
        bm_txt = self._ocr_text_in(img, cr, (560, 700, 620, 269))
        if "踏入仙途" not in bm_txt and ("不再提醒" in bm_txt or ("点击空白" in bm_txt and "关闭" in bm_txt)):
            return True
        return False

    def ensure_game_ready(self, hwnd: int | None, settings: dict | None = None, dry_run: bool = False) -> int | None:
        """在灭星舟/洞府等任何日常点击前调用：确保游戏已启动并通过登录页进入灭星舟主界面。

        - 只点击明确识别到的「启动游戏」「踏入仙途」（及资源更新「确认」）按钮，其余加载/过渡画面绝不点鼠标；
        - 启动游戏会销毁 Qt 启动器句柄并创建新的 UnityWndClass 句柄，循环内每次自动重发现游戏窗口；
        - 进入灭星舟主界面（含弹窗）后才返回新 hwnd 并发出 game_ready 事件（UI 收到后才开始正式计时与建任务行）；
        - 超时或手动停止返回 None / 抛 MacroAbort，绝不带病执行日常步骤。
        """
        from ..drivers.win32 import (
            find_game_window, get_class_name, is_minimized, is_window, restore_window_no_activate,
        )

        settings = settings or {}
        try:
            timeout_s = max(30.0, min(600.0, float(settings.get("game_ready_timeout_s", 240) or 240)))
        except Exception:
            timeout_s = 240.0
        deadline = time.monotonic() + timeout_s

        cur_hwnd = int(hwnd) if hwnd else 0
        last_launch_click = -999.0
        last_login_click = -999.0
        last_notice_click = -999.0
        last_wait_log = -999.0
        last_align_check = -999.0
        login_clicks = 0
        launch_clicks = 0
        prev_hwnd_seen = cur_hwnd
        ever_real_window = bool(cur_hwnd and is_window(cur_hwnd))
        start_tpl = None
        sp = next((p for p in (TEMPLATE_DIR / "启动游戏按钮.png", TEMPLATE_DIR / "启动游戏.png") if p.exists()), None)
        if sp is not None:
            start_tpl = imread_unicode(str(sp))
        confirm_tpl = None
        cp = next((p for p in (TEMPLATE_DIR / "确认按钮.png", TEMPLATE_DIR / "确认.png") if p.exists()), None)
        if cp is not None:
            confirm_tpl = imread_unicode(str(cp))

        self.log("INFO", "【游戏就绪检查】确认游戏已启动并进入灭星舟主界面（未就绪前不执行任何日常点击与计时）…")
        for _it in range(240):
            self._check_stop()
            now = time.monotonic()
            if now >= deadline:
                break

            # 1) 解析当前应盯的窗口句柄：仅当传入句柄是真实 OS 窗口时才跟踪启动器→新 Unity 窗口切换；
            #    离线仿真虚拟句柄（非真实 OS 窗口）始终沿用原 hwnd，绝不触碰真实电脑上的游戏窗口。
            cur_is_real = bool(cur_hwnd and is_window(cur_hwnd))
            if cur_is_real:
                ever_real_window = True
            target_hwnd = cur_hwnd
            if ever_real_window:
                cur_cls = get_class_name(cur_hwnd) if cur_is_real else ""
                cur_is_qt_launcher = bool(cur_is_real and cur_cls and cur_cls != "UnityWndClass")
                if not cur_is_real or cur_is_qt_launcher or not target_hwnd:
                    try:
                        found = find_game_window()
                    except Exception:
                        found = None
                    if found and found.get("hwnd"):
                        fh = int(found["hwnd"])
                        if not target_hwnd or cur_is_qt_launcher and found.get("class_name") == "UnityWndClass" or get_class_name(fh) == "UnityWndClass" and get_class_name(target_hwnd) != "UnityWndClass":
                            target_hwnd = fh
            if target_hwnd != prev_hwnd_seen and target_hwnd:
                self.log("INFO", f"【游戏就绪检查】检测到目标游戏窗口句柄更新：{prev_hwnd_seen} → {target_hwnd}（启动器切换为游戏窗口）")
                prev_hwnd_seen = target_hwnd
            cur_hwnd = target_hwnd

            if ever_real_window:
                if not target_hwnd or not is_window(target_hwnd):
                    if now - last_wait_log >= 8:
                        self.log("INFO", "【游戏就绪检查】正在等待启动器或游戏窗口出现…")
                        last_wait_log = now
                    self._sleep(1.5, dry_run=dry_run, scale=False)
                    continue

                if is_minimized(target_hwnd):
                    restore_window_no_activate(target_hwnd)
                    self._sleep(0.5, dry_run=dry_run, scale=False)
                    continue

                # 窗口防遮挡自动归位：确保客户区完整落在屏幕工作区内（顶边对齐/慢速拖动），避免后续点击被屏幕边缘截断
                if not dry_run and bool(settings.get("auto_align_game_window", True)) and now - last_align_check >= 2.0:
                    last_align_check = now
                    try:
                        from ..drivers.win32 import ensure_game_window_visible

                        ensure_game_window_visible(target_hwnd, log_fn=self.log)
                    except Exception:
                        pass

            try:
                img, cr = self._grab(target_hwnd)
            except Exception as e:
                if now - last_wait_log >= 8:
                    self.log("INFO", f"【游戏就绪检查】游戏窗口正在启动/重绘（{type(e).__name__}），原地等待不点击…")
                    last_wait_log = now
                self._sleep(1.0, dry_run=dry_run, scale=False)
                continue

            # 2) 已进入游戏主界面（含灭星舟带弹窗）→ 就绪放行
            if self._is_game_entry_screen(img, cr):
                self.log("SUCCESS", f"【游戏就绪检查】已确认进入游戏主界面（句柄 {target_hwnd}），正式开始任务计时与执行")
                from ..logger import LOG_BUS
                LOG_BUS.publish_event({"type": "game_ready", "builtin_key": self._task_key, "hwnd": int(target_hwnd)})
                return int(target_hwnd)

            if dry_run:
                self.log("WARN", "【游戏就绪检查】试运行时游戏尚未进入主界面，试运行不执行点击启动/登录，直接返回")
                return int(target_hwnd)

            is_unity_now = (not ever_real_window) or get_class_name(target_hwnd) == "UnityWndClass"

            # 3a) 资源更新提示框（资源已更新 → 点确认）
            if now - last_notice_click >= 3.0 and "资源已更新" in self._ocr_text_in(img, cr, (520, 180, 680, 260)):
                m_cfm = None
                if confirm_tpl is not None:
                    from ..vision.matcher import match_template as _mt
                    ms = _mt(img, confirm_tpl, threshold=0.78, max_results=1, roi=self._scale_roi((560, 380, 620, 320), cr))
                    m_cfm = ms[0] if ms else None
                if m_cfm is not None:
                    self._click(m_cfm.center[0], m_cfm.center[1], cr, target_hwnd, dry_run, "资源已更新提示「确认」按钮")
                else:
                    it_c = next((x for x in self._ocr(img, roi=self._scale_roi((680, 450, 380, 220), cr)) if "确认" in _compact(getattr(x, "text", ""))), None)
                    if it_c is not None:
                        self._click(it_c.center_x, it_c.center_y, cr, target_hwnd, dry_run, "资源已更新「确认」(OCR)")
                    else:
                        self._click_ref(860, 610, cr, target_hwnd, dry_run, "资源已更新「确认」(参考坐标)")
                last_notice_click = now
                self._sleep(1.5, dry_run=dry_run, scale=False)
                continue

            # 3b) 启动器界面上的「启动游戏」按钮（模板精准匹配，冷却 20s 防止重复点击）
            if start_tpl is not None and (not is_unity_now or "启动游戏" in self._ocr_text_in(img, cr, (1100, 720, 560, 220))):
                roi_s = self._scale_roi((1050, 680, 600, 260), cr)
                ms_list = match_template(img, start_tpl, threshold=0.85, max_results=1, roi=roi_s)
                ms_s = ms_list[0] if ms_list else None
                if ms_s is None and not is_unity_now:
                    ms_all = match_template(img, start_tpl, threshold=0.90, max_results=1)
                    ms_s = ms_all[0] if ms_all else None
                if ms_s is None:
                    # 启动器「启动游戏」按钮外观不同时走 OCR 文字兜底
                    try:
                        its_s = self._ocr(img, roi=roi_s)
                        it_s, _ = self._find_text(its_s, ["启动游戏", "开始游戏"])
                        if it_s is not None:
                            import types as _t
                            ms_s = _t.SimpleNamespace(center=(int(it_s.center_x), int(it_s.center_y)), score=0.9)
                    except Exception:
                        pass
                if ms_s is not None and now - last_launch_click >= 20.0 and launch_clicks < 4:
                    self._click(ms_s.center[0], ms_s.center[1], cr, target_hwnd, dry_run, f"启动器「启动游戏」按钮(模板 {ms_s.score:.2f})")
                    last_launch_click = time.monotonic()
                    launch_clicks += 1
                    self.log("INFO", "已在启动器点击「启动游戏」，等待游戏加载并进入登录页（加载期间绝不点击空白区）…")
                    self._sleep(2.0, dry_run=dry_run, scale=False)
                    continue

            # 3c) 登录页「踏入仙途」按钮（OCR 精准定位按钮窄带，绝不点服务器栏或空白处）
            if is_unity_now:
                it_r = None
                for band in ((560, 775, 560, 100), (480, 735, 720, 180)):
                    its = self._ocr(img, roi=self._scale_roi(band, cr))
                    it_r = next((x for x in its if "踏入仙途" in _compact(getattr(x, "text", ""))), None)
                    if it_r is not None:
                        break
                if it_r is not None and now - last_login_click >= 4.0 and login_clicks < 10:
                    self._click(it_r.center_x, it_r.center_y, cr, target_hwnd, dry_run, f"登录页「踏入仙途」按钮(OCR {getattr(it_r, 'score', 0):.2f})")
                    last_login_click = time.monotonic()
                    login_clicks += 1
                    self.log("INFO", "已点击「踏入仙途」，等待进入灭星舟主界面…")
                    self._sleep(2.0, dry_run=dry_run, scale=False)
                    continue

            # 3d) 加载/闪屏/过渡画面：绝不乱点，原地轮询等待
            if now - last_wait_log >= 10:
                self.log("INFO", "【游戏就绪检查】当前处于游戏加载/登录过渡画面，原地等待不点击鼠标…")
                last_wait_log = now
            self._sleep(1.0, dry_run=dry_run, scale=False)

        self.log("ERROR", "【游戏就绪检查】等待进入游戏主界面超时，未执行任何日常任务点击，本次任务安全终止")
        return None

    # ---------- 第 1 步：公告弹窗 ----------
    # 弹窗外安全空白点（竖屏游戏主体居中 x≈588~1135；同时避开左上角 x≈10~215,y≈52~138 的「帝骨将至」活动卡片和左侧 y>460 菜单图标）
    SAFE_OUTSIDE_CLICKS = ((35, 300), (45, 390))

    def _announcement_modal_info(self, img, cr) -> tuple[bool, str]:
        """识别灭星舟主页上的公告/横幅/结算类模态弹窗（兼容「点击空白区域关闭」「关闭后本周不再提醒」等）。"""
        all_txt = self._ocr_text_in(img, cr, (560, 690, 620, 279))
        bt_txt = self._ocr_text_in(img, cr, (480, 890, 740, 70))
        bottom_bar_visible = ("灭星舟" in bt_txt and ("功法" in bt_txt or "聚仙城" in bt_txt))
        has_blank_hint = (
            ("点击空白" in all_txt and ("关闭" in all_txt or "消失" in all_txt))
            or any(k in all_txt for k in ("点击空白处", "空白处关闭", "空白区域关闭", "任意处关闭", "点击屏幕任意处"))
        )
        has_remind = "不再提醒" in all_txt  # 同时覆盖「今日不再提醒」「关闭后本周不再提醒」
        has_go = any(k in all_txt for k in ("前往查看", "前往报名")) and not bottom_bar_visible
        is_modal = has_blank_hint or has_remind or has_go
        return is_modal, all_txt[:50]

    def step1_close_announcements(self, hwnd, dry_run: bool) -> None:
        self._run_timed("公告检查与主页复位", self._step1_close_announcements_impl, hwnd, dry_run)

    def _step1_close_announcements_impl(self, hwnd, dry_run: bool) -> None:
        self.log("INFO", "—— 第 1 步：检查并关闭游戏公告弹窗（先点弹窗外安全空白；若连续点击无效则改点竖条左下返回位） ——")
        max_rounds = 14
        fail_streak = 0
        # step1 本身就是关公告专用流程，执行期间挂起全局弹窗防护避免重复 OCR 与交叉点击
        prev_busy = self._popup_guard_busy
        self._popup_guard_busy = True
        try:
            for rnd in range(1, max_rounds + 1):
                self._check_stop()
                img, cr = self._grab(hwnd)
                is_modal, sig = self._announcement_modal_info(img, cr)
                if not is_modal:
                    self._ann_guard_fail_streak = 0
                    break

                # 原策略：先点弹窗外左侧安全空白 (35,300)/(45,390)；绝不触碰「不再提醒」勾选框。
                # 若连续点击 2 次都没反应（弹窗仍在），判定可能遇到两侧黑画布吞点击的游戏 bug，改点竖状长条左下返回位。
                if fail_streak < 2:
                    pt = self.SAFE_OUTSIDE_CLICKS[fail_streak % len(self.SAFE_OUTSIDE_CLICKS)]
                    self.log("INFO", f"第 {rnd} 轮：识别到公告弹窗（{sig or '弹窗外遮罩'}），点击弹窗外安全空白点 {pt}")
                    self._click_ref(pt[0], pt[1], cr, hwnd, dry_run, "弹窗外安全空白处关闭公告")
                else:
                    self.log("WARN", f"第 {rnd} 轮：原空白位已连续点击 {fail_streak} 次未生效，切换为点击竖状长条左下角返回位置关闭公告")
                    self._click_ann_back_fallback(img, cr, hwnd, dry_run, variant=fail_streak)

                self._sleep(0.85, dry_run=dry_run, scale=False)
                # 重新检查弹窗：已消失或底部核心文案已变化（去掉倒计时数字，说明旧层关掉露出了新一层）都视为点击有效；
                # 只有「弹窗仍在且核心文案完全没变」才说明这一击没反应（如两侧黑画布吞点击），累计失败连击。
                import re as _re

                cur_core = _re.sub(r"\d+", "", sig or "")
                img_after, cr_after = self._grab(hwnd)
                still_modal, after_sig = self._announcement_modal_info(img_after, cr_after)
                after_core = _re.sub(r"\d+", "", after_sig or "")
                if not still_modal:
                    fail_streak = 0
                    self._ann_guard_fail_streak = 0
                elif cur_core and after_core and cur_core != after_core:
                    fail_streak = 0
                else:
                    fail_streak += 1
            else:
                self.log("WARN", f"公告弹窗清理已达最大轮数 ({max_rounds})，停止继续点击并回灭星舟主页复位")
        finally:
            self._popup_guard_busy = prev_busy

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
            m = self._find_tpl(img, tpl_name, threshold=0.45, roi=roi, ocr_fallback=False)
            if m is not None:
                return int(m.center[0]), int(m.center[1])
        # 兜底：图标中心在文字标签正上方约 45px 处
        return int(lx), int(ly - 45 * self._sx_sy(cr)[1])

    def _detect_red_bag_above(self, img, cr, px: int, py: int, title: str = "") -> tuple[int, int] | None:
        """红袋识别：宽容不裁边 ROI + 模板阈值 0.50 + 位置带约束 + 中心 R-B 红色均值校验，取最高分候选。

        实机数据：三处真红袋模板分均在 0.65~0.99（星墟实测 0.699~0.864），背景假匹配最高仅 0.417~0.44。
        旧实现把 ROI 卡在 py-135~py+5，传送门匹配点稍偏上就会裁掉袋子边缘导致模板无法返回，且阈值 0.58 偏紧。
        新实现放宽 ROI 为 x±105、y 上方 165 至下方 5（袋子模板框完整落入），阈值 0.50 并叠加 R-B>20 排除紫蓝背景。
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
                rx = max(0, int(round(px - 105 * sx)))
                ry = max(0, int(round(py - 165 * sy)))
                rw = min(img.shape[1] - rx, int(round(210 * sx)))
                rh = min(img.shape[0] - ry, int(round(170 * sy)))
                if rw > 40 and rh > 40:
                    ms = match_template(img, t, threshold=0.50, max_results=8, roi=(rx, ry, rw, rh))
                    valid = []
                    for m in ms:
                        gx, gy = int(m.center[0]), int(m.center[1])
                        if not (35 * sy <= py - gy <= 145 * sy and abs(gx - px) <= 60 * sx):
                            continue
                        patch = img[max(0, gy - 16):min(img.shape[0], gy + 16), max(0, gx - 16):min(img.shape[1], gx + 16)].astype(np.int32)
                        rb_diff = float(patch[:, :, 2].mean() - patch[:, :, 0].mean())
                        if rb_diff > 20.0:
                            valid.append((float(m.score), gx, gy))
                    if valid:
                        valid.sort(key=lambda v: v[0], reverse=True)
                        sc, bx, by = valid[0]
                        if title:
                            self.log("INFO", f"「{title}」红袋识别确认：中心 ({bx},{by})，模板分 {sc:.3f}")
                        return (bx, by)
                return None

        # 模板文件缺失时的像素兜底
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

    def _find_claimable_btn(self, img, cr) -> tuple[int, int, str] | None:
        """找挂机收益面板里可点的「一键收取 / 一键领取 / 领取」按钮（蓝/金启用色校验，灰钮与带角标漏分都不怕）。"""
        roi_btn = self._scale_roi((660, 520, 420, 360), cr)
        m_bag = self._find_tpl(img, "一键收取按钮_储物袋.png", threshold=0.82, roi=roi_btn)
        if m_bag is not None and self._btn_is_enabled_color(img, int(m_bag.center[0]), int(m_bag.center[1])):
            return int(m_bag.center[0]), int(m_bag.center[1]), f"一键收取(模板 {m_bag.score:.2f})"

        m_gold = self._find_tpl(img, "领取按钮.png", threshold=0.86, roi=roi_btn)
        if m_gold is not None and self._btn_is_enabled_color(img, int(m_gold.center[0]), int(m_gold.center[1])):
            return int(m_gold.center[0]), int(m_gold.center[1]), f"领取(统一模板 {m_gold.score:.2f})"

        items = self._ocr(img, roi=roi_btn)
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if t in ("一键收取", "一键领取", "一键炼取", "领取") or (len(t) <= 4 and ("领取" in t or "收取" in t) and not any(k in t for k in ("再", "未", "已", "去"))):
                bx, by = int(it.center_x), int(it.center_y)
                if self._btn_is_enabled_color(img, bx, by):
                    return bx, by, f"{it.text}(OCR)"
        return None

    def _claim_reward_popup(self, hwnd, dry_run: bool) -> int:
        """在挂机收益弹窗里点击「领取 / 一键收取」。

        关键鲁棒性：面板弹出动画初期按钮可能暂未渲染或仍在淡入，没读到按钮绝不立刻放弃关窗——
        首击前重试最多约 2.8s；成功点击后按钮变灰/消失或弹出「恭喜获得」即停止重找。
        """
        clicks = 0
        no_btn_streak = 0
        for _attempt in range(14):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_reward_overlay(img, cr) and (clicks > 0 or self._find_tpl(img, "恭喜获得标题.png", threshold=0.80, roi=self._scale_roi((620, 125, 490, 130), cr)) is not None):
                break
            btn = self._find_claimable_btn(img, cr)
            if btn is None:
                no_btn_streak += 1
                if clicks > 0 and no_btn_streak >= 2:
                    break
                if clicks == 0 and no_btn_streak >= 7:
                    self.log("WARN", "收益面板打开约 3s 后仍无可点领取按钮（可能本次收益为 0 或已领过），交由关窗处理")
                    break
                if not self._reward_popup_open(img, cr) and no_btn_streak >= 3:
                    break
                self._sleep(0.35, dry_run=dry_run, scale=False)
                continue
            no_btn_streak = 0
            bx, by, label = btn
            self._click_fast(bx, by, cr, hwnd, dry_run, label, post_sleep=0.25)
            clicks += 1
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

    def _locate_portal_for_bag(self, img, cr, title: str, aliases, portal_tpl: str, ref_label_xy, ref_portal_xy) -> tuple[int, int]:
        roi_p = self._scale_roi((ref_portal_xy[0] - 65, ref_portal_xy[1] - 65, 130, 130), cr)
        pm = self._find_tpl(img, portal_tpl, threshold=0.40, roi=roi_p, ocr_fallback=False) if (self.template_dir / portal_tpl).exists() else None
        if pm is not None:
            sx, sy = self._sx_sy(cr)
            rx_ref, ry_ref = self._ref_to_client(*ref_portal_xy, cr)
            if abs(pm.center[0] - rx_ref) <= 28 * sx and abs(pm.center[1] - ry_ref) <= 28 * sy:
                return int(pm.center[0]), int(pm.center[1])
        lx, ly = self._label_pos_above_scene(img, cr, title, aliases, ref_label_xy)
        px, py = self._portal_icon_center(img, cr, portal_tpl, lx, ly, ref_portal_xy)
        # 兜底也限制在参考传送门位置附近，避免 OCR 合并标签把 py 拉偏导致袋子偏离位置带
        sx, sy = self._sx_sy(cr)
        rx_ref, ry_ref = self._ref_to_client(*ref_portal_xy, cr)
        return (max(int(rx_ref - 25 * sx), min(int(rx_ref + 25 * sx), int(px))),
                max(int(ry_ref - 25 * sy), min(int(ry_ref + 25 * sy), int(py))))

    def _process_portal_bag(self, hwnd, dry_run: bool, title: str, aliases, portal_tpl: str, ref_label_xy, ref_portal_xy) -> tuple[int, bool]:
        """处理单个固定传送门上方红袋：每轮任务每处【最多点击袋子图标 1 次】，绝不重复回头。

        用户实机确认：点击红袋领取收益后，上方的红色袋子图标【不一定会消失】！
        因此严禁用「袋子图标还在不在」来判断是否已领过；三个固定位置（邪域、魔念深渊、星墟古地）
        由 step2_collect_red_bags 顺序各访问 1 次，访问过即永不回头，保证单次运行红袋点击次数严格 ≤ 3。
        """
        img, cr = self._grab(hwnd)
        px, py = self._locate_portal_for_bag(img, cr, title, aliases, portal_tpl, ref_label_xy, ref_portal_xy)
        bag_pt = self._detect_red_bag_above(img, cr, px, py, title)
        if bag_pt is None:
            self.log("INFO", f"「{title}」上方未识别到红色袋子，跳过该处（不再重试）")
            self._sleep(0.1, dry_run=dry_run)
            return 0, False

        bx, by = bag_pt
        self.log("INFO", f"「{title}」上方识别到红色袋子（中心 {bx}, {by}），本次仅点击 1 次领取收益")
        self._click(bx, by, cr, hwnd, dry_run, f"{title}上方红袋子（本轮唯一点击）")
        opened = self._poll_until(hwnd, self._reward_popup_open, timeout=2.8, dry_run=dry_run, interval=0.25)
        if opened:
            claimed = self._claim_reward_popup(hwnd, dry_run)
            self._close_reward_popup(hwnd, dry_run)
            self.ensure_mxz_main(hwnd, dry_run, attempts=2)
            self.log("INFO", f"「{title}」红袋处理完毕（面板领取点击 {claimed} 次），不再检查袋子图标是否消失，继续下一处")
            return max(claimed, 1), True

        # 若弹出的直接是「恭喜获得」奖励窗而非详情面板，也顺手关干净再回主页
        im_o, cr_o = self._grab(hwnd)
        if self._is_reward_overlay(im_o, cr_o):
            self.close_reward_window_fast(hwnd, dry_run, context=f"{title}红袋直接弹出奖励窗")
            self.ensure_mxz_main(hwnd, dry_run, attempts=2)
            self.log("SUCCESS", f"「{title}」红袋点击后直接弹出奖励窗并已关闭领取，继续下一处")
            return 1, True

        self.log("WARN", f"「{title}」点击红袋后未弹出收益窗口，按单次上限不再补点该袋子，直接继续下一处（保证三处总点击 ≤3）")
        return 0, True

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
        self._poll_until(hwnd, self._reward_popup_open, timeout=2.5, dry_run=dry_run, interval=0.2)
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
        """定位大千古界「快速探索」圆形图标：匹配用户新裁的 `大千古界-快速探索图标.png`（图标+文字一体，88×102）。

        实测该模板在主页匹配分 1.0（左上角 (1006,757)），圆形图标圆心在模板左上角向右 0.403w、向下 0.417h 处，
        即主页参考坐标 (1041, 800)（已用像素圆心标注图核对正中心，避开下方「3/3快速探索」文字）。
        """
        roi = self._scale_roi((900, 680, 350, 260), cr)
        m = self._find_tpl(img, "大千古界-快速探索图标.png", threshold=0.80, roi=roi)
        if m is not None:
            return (int(round(m.x + m.w * 0.403)), int(round(m.y + m.h * 0.417)))
        return None

    def _is_daqian_home(self, img, cr) -> bool:
        # 任何奖励弹窗/结算详情窗还开着时都绝不视作可点击主页，杜绝下一轮在奖励窗面板上点快速探索图标
        if self._is_reward_overlay(img, cr) or self._reward_popup_open(img, cr):
            return False
        if not self._is_in_daqian(img, cr):
            return False
        icon = self._find_rapid_icon(img, cr)
        chest = self._find_tpl(img, "探索等阶宝箱_大千古界.png", threshold=0.65, roi=self._scale_roi((680, 620, 370, 280), cr))
        return icon is not None or chest is not None

    def _is_reward_overlay(self, img, cr) -> bool:
        """识别「恭喜获得 / 点击空白(处|区域)关闭」等逐条罗列型奖励弹窗。

        速度优先：先用「恭喜获得标题.png」模板做毫秒级匹配（实测真弹窗分 0.995~1.0、普通主页 <0.5），
        匹配不到再跑一次底部提示小 ROI OCR（兼容标题为「胜/获得奖励」的结算窗）。
        """
        m_t = self._find_tpl(img, "恭喜获得标题.png", threshold=0.78, roi=self._scale_roi((620, 125, 490, 130), cr))
        if m_t is not None:
            return True
        its2 = self._ocr(img, roi=self._scale_roi((620, 890, 480, 70), cr))
        if self._has_text(its2, "点击空白") or self._has_text(its2, "空白区域关闭") or self._has_text(its2, "空白处关闭"):
            return True
        its1 = self._ocr(img, roi=self._scale_roi((620, 130, 480, 110), cr))
        return self._has_text(its1, "恭喜") or self._has_text(its1, "获得奖励")

    def close_reward_window_fast(self, hwnd, dry_run: bool, context: str = "", max_rounds: int = 6, wait_appear: float = 0.0) -> bool:
        # 关窗过程自身的点击屏蔽全局弹窗防护，防止奖励窗被提前关掉后在底层页面上多点返回位
        prev = self._popup_guard_busy
        self._popup_guard_busy = True
        try:
            return self._close_reward_window_fast_impl(hwnd, dry_run, context=context, max_rounds=max_rounds, wait_appear=wait_appear)
        finally:
            self._popup_guard_busy = prev

    def _close_reward_window_fast_impl(self, hwnd, dry_run: bool, context: str = "", max_rounds: int = 6, wait_appear: float = 0.0) -> bool:
        """快速关闭逐条罗列的奖励弹窗：第一次点空白把奖励列表刷完，第二次点空白真正关闭。

        - 点击位置统一在左下角真空白处 `(602,955)`（弹窗外左下纯空白，绝不压半透明返回箭头图标 (640,922) 或奖励面板本体）；
        - `wait_appear>0` 用于刚点完结算按钮的时刻：奖励窗淡入初期文字半透明会漏检，给最长 wait_appear 秒等它真正出现，绝不因首帧没检到就直接放行；
        - 每次认为已关闭时再隔 0.15s 复查一次（overlay 与详情窗都没了才算真关闭），绝不带着未关奖励窗去点下一次功能图标。
        """
        t_start = time.monotonic()
        appeared = False

        def _really_closed() -> bool:
            im_c, cr_c = self._grab(hwnd)
            return not self._is_reward_overlay(im_c, cr_c) and not self._reward_popup_open(im_c, cr_c)

        for rnd_idx in range(max_rounds):
            self._check_stop()
            img, cr = self._grab(hwnd)
            has_overlay = self._is_reward_overlay(img, cr)
            has_detail = self._reward_popup_open(img, cr)
            if not has_overlay and not has_detail:
                if not appeared and wait_appear > 0 and (time.monotonic() - t_start) < wait_appear:
                    self._sleep(0.15, dry_run=dry_run, scale=False)
                    continue
                return True
            appeared = True

            use_alt = rnd_idx >= 4 and (rnd_idx % 2 == 1)
            if has_detail and not has_overlay:
                self._click_reward_blank(cr, hwnd, dry_run, f"{context}：点左下空白处关闭收益详情窗", alt=use_alt)
                self._poll_until(hwnd, lambda im, c: not self._reward_popup_open(im, c) or self._is_reward_overlay(im, c), timeout=1.0, dry_run=dry_run, interval=0.12)
                continue

            # 第 1 击：点左下真空白处刷完/展开全部奖励列表（有些单页窗这一击也会直接关闭）
            self._click_reward_blank(cr, hwnd, dry_run, f"{context}：第 1 次点左下角空白处（刷完奖励列表）", alt=use_alt)
            if self._poll_until(hwnd, lambda im, c: not self._is_reward_overlay(im, c), timeout=0.4, dry_run=dry_run, interval=0.12):
                self._sleep(0.15, dry_run=dry_run, scale=False)
                if _really_closed():
                    return True
                continue

            # 第 2 击：仍点左下真空白处正式关闭奖励窗
            self._check_stop()
            im2, cr2 = self._grab(hwnd)
            if not self._is_reward_overlay(im2, cr2):
                continue
            self._click_reward_blank(cr2, hwnd, dry_run, f"{context}：第 2 次点左下角空白处（正式关闭奖励窗）", alt=use_alt)
            if self._poll_until(hwnd, lambda im, c: not self._is_reward_overlay(im, c), timeout=1.2, dry_run=dry_run, interval=0.14):
                self._sleep(0.15, dry_run=dry_run, scale=False)
                if _really_closed():
                    return True

        im_end, cr_end = self._grab(hwnd)
        ok = not self._is_reward_overlay(im_end, cr_end) and not self._reward_popup_open(im_end, cr_end)
        if not ok:
            self.log("WARN", f"{context}：奖励窗多轮后仍未关闭（已设上限防误点，交由后续回主页恢复）")
        return ok

    def _read_rapid_left(self, img, cr) -> int | None:
        """读取「快速探索」标签上的 `剩余/上限` 数字（如 3/3快速探索、2/5快速探索），兼容任意分母。

        只解析包含「快速探索」（或紧邻快速探索图标正下方 x≈1033 且自带 `数字/数字`）的那一条 OCR 文本，
        绝不把 ROI 内左侧无关计时器数字（如实测会混入的 `：93`）拼进来导致读成 `93/3`。
        """
        items = self._ocr(img, roi=self._scale_roi((900, 805, 310, 105), cr))
        sx, _ = self._sx_sy(cr)
        # 优先：同一 OCR 条目中既有 快速探索 又有 x/y 数字
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if "快速探索" in t or "速探索" in t:
                m = re.search(r"(\d+)\s*/\s*(\d+)", t)
                if m:
                    return int(m.group(1))
        # 次优：圆心正下方 x 在 990~1075 之间且带斜杠的数字串
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if abs(it.center_x - 1033 * sx) <= 45 * sx:
                m = re.search(r"(\d+)\s*/\s*(\d+)", t)
                if m:
                    return int(m.group(1))
        return None

    def _ensure_daqian_home(self, hwnd, dry_run: bool) -> bool:
        for _ in range(3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_reward_overlay(img, cr):
                self.close_reward_window_fast(hwnd, dry_run, context="清理大千古界残留结算窗")
                continue
            if self._is_daqian_home(img, cr):
                return True
            if self._reward_popup_open(img, cr):
                self._close_reward_popup(hwnd, dry_run, max_rounds=2)
                continue
            img_m, cr_m = self._grab(hwnd)
            if self._is_mxz_main_scene(img_m, cr_m):
                break
            if self._dismiss_modal_confirm_if_open(hwnd, img_m, cr_m, dry_run, "点「取消」关闭残留模态确认框"):
                self._sleep(0.3, dry_run=dry_run)
                continue
            m_cfm = self._find_dialog_confirm_btn(img_m, cr_m)
            if m_cfm is not None:
                self._dismiss_modal_confirm_if_open(hwnd, img_m, cr_m, dry_run, "点「取消」关闭确认框")
                self._sleep(0.3, dry_run=dry_run)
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

    def _direct_tap(self, cx: int, cy: int, cr, hwnd, dry_run: bool, desc: str = "") -> None:
        """大千古界专用直线落指：直接点客户区 (cx,cy) 一次，不触发全局弹窗防护重复扫屏、不来回搬鼠标，鼠标轨迹干净利落。"""
        if dry_run or not hwnd:
            self.log("INFO", f"[试运行] {desc or '点击'} → 客户区 ({int(cx)}, {int(cy)})")
            return
        self.mouse.click_screen(int(cr.left) + int(cx), int(cr.top) + int(cy))
        if desc:
            self.log("INFO", f"已点击 {desc} → 客户区 ({int(cx)}, {int(cy)})")

    def _rapid_reward_overlay_open(self, img, cr) -> bool:
        """快速探索/探索收益奖励弹窗轻量判据：毫秒级「恭喜获得」标题模板 + 底部「点击空白…」单次小条 OCR（不跑多区域大 OCR）。"""
        m = self._find_tpl(img, "恭喜获得标题.png", threshold=0.78, roi=self._scale_roi((620, 125, 490, 130), cr))
        if m is not None:
            return True
        txt = self._ocr_text_in(img, cr, (600, 890, 560, 72))
        return (
            ("点击空白" in txt and ("关闭" in txt or "消失" in txt))
            or "空白区域关闭" in txt
            or "空白处关闭" in txt
        )

    def _close_rapid_reward_strict(self, hwnd, dry_run: bool, context: str, wait_appear: float = 3.0, max_clicks: int = 8) -> bool:
        """奖励弹窗专用直线关窗：弹窗开着时只点左下角空白处 (602,955) 直到关闭，绝不点在面板/返回箭头图标上，绝不乱移鼠标。"""
        prev = self._popup_guard_busy
        self._popup_guard_busy = True  # 关窗期间屏蔽全局防护，防止重复扫屏与多余移动
        try:
            t0 = time.monotonic()
            appeared = False
            while time.monotonic() - t0 < wait_appear:
                self._check_stop()
                im, cr = self._grab(hwnd)
                if self._rapid_reward_overlay_open(im, cr):
                    appeared = True
                    break
                self._sleep(0.2, dry_run=dry_run, scale=False)
            if not appeared:
                im, cr = self._grab(hwnd)
                return not self._rapid_reward_overlay_open(im, cr)

            for click_no in range(1, max_clicks + 1):
                self._check_stop()
                im, cr = self._grab(hwnd)
                if not self._rapid_reward_overlay_open(im, cr):
                    self._sleep(0.2, dry_run=dry_run, scale=False)
                    im2, cr2 = self._grab(hwnd)
                    if not self._rapid_reward_overlay_open(im2, cr2):
                        self.log("INFO", f"{context}：已点左下角空白处关闭奖励弹窗（共点击 {click_no - 1} 次）")
                        return True
                    continue
                bx, by = self._reward_blank_pt_ref
                sx, sy = self._sx_sy(cr)
                self._direct_tap(int(round(bx * sx)), int(round(by * sy)), cr, hwnd, dry_run,
                                 f"{context}：点左下角空白处(第 {click_no} 击)")
                self._sleep(0.38, dry_run=dry_run, scale=False)

            im_end, cr_end = self._grab(hwnd)
            ok = not self._rapid_reward_overlay_open(im_end, cr_end)
            if not ok:
                self.log("WARN", f"{context}：多次点击左下空白后奖励弹窗仍未关闭")
            return ok
        finally:
            self._popup_guard_busy = prev

    def _do_daqian_chest(self, hwnd, dry_run: bool) -> None:
        # 4.1 直线顺序：点下方探索等级宝箱 → 点「领取」（可点才有）→ 点左下角空白关奖励弹窗 → 回大千古界主页
        self.log("INFO", "4.1 探索等级挂机收益：点宝箱 → 点领取 → 左下空白关奖励弹窗")
        im0, cr0 = self._grab(hwnd)
        if self._rapid_reward_overlay_open(im0, cr0):
            self._close_rapid_reward_strict(hwnd, dry_run, context="探索宝箱前残留奖励弹窗", wait_appear=0.3, max_clicks=4)
        im0, cr0 = self._grab(hwnd)
        if self._reward_popup_open(im0, cr0):
            bx, by = self._reward_blank_pt_ref
            sx, sy = self._sx_sy(cr0)
            self._direct_tap(int(round(bx * sx)), int(round(by * sy)), cr0, hwnd, dry_run, "点左下角空白关闭残留收益面板")
            self._sleep(0.4, dry_run=dry_run, scale=False)

        im_c, cr_c = self._grab(hwnd)
        chest = self._find_tpl(im_c, "探索等阶宝箱_大千古界.png", threshold=0.60, roi=self._scale_roi((680, 620, 370, 280), cr_c))
        if chest is not None:
            cx_c, cy_c = int(chest.center[0]), int(chest.center[1])
        else:
            items_c = self._ocr(im_c, roi=self._scale_roi((680, 660, 370, 160), cr_c))
            it, _ = self._find_text(items_c, "探索等阶")
            if it is not None:
                cx_c, cy_c = int(it.center_x), int(it.center_y - 65 * self._sx_sy(cr_c)[1])
            else:
                cx_c, cy_c = 863, 752
        self._direct_tap(cx_c, cy_c, cr_c, hwnd, dry_run, "下方「探索等级/探索等阶」宝箱")

        # 等收益面板打开
        self._poll_until(hwnd, self._reward_popup_open, timeout=2.5, dry_run=dry_run, interval=0.2)
        im_p, cr_p = self._grab(hwnd)
        # 在收益面板按钮区域找可点的黄色/蓝色「领取」按钮（实测位于 (862,807)，兼容 (861,652) 布局）
        btn_items = self._ocr(im_p, roi=self._scale_roi((750, 570, 230, 285), cr_p))
        lq_it = next(
            (x for x in btn_items
             if "领取" in _compact(getattr(x, "text", "")) and len(_compact(getattr(x, "text", ""))) <= 4
             and self._btn_is_enabled_color(im_p, int(x.center_x), int(x.center_y))),
            None,
        )
        if lq_it is not None:
            self._direct_tap(int(lq_it.center_x), int(lq_it.center_y), cr_p, hwnd, dry_run, "探索收益面板「领取」按钮")
            # 领取后弹出奖励弹窗 → 点左下角空白处关闭
            self._close_rapid_reward_strict(hwnd, dry_run, context="探索收益领取奖励弹窗", wait_appear=2.5, max_clicks=6)
        else:
            self.log("INFO", "探索收益面板当前无可点的「领取」按钮（收益未产出或已领），直接关闭面板")

        # 点领取后若收益详情面板还开着，只点 1 次左下角空白关闭它回到主页（详情窗关闭只需 1 击）
        im_d, cr_d = self._grab(hwnd)
        if self._reward_popup_open(im_d, cr_d):
            bx, by = self._reward_blank_pt_ref
            sx_d, sy_d = self._sx_sy(cr_d)
            self._direct_tap(int(round(bx * sx_d)), int(round(by * sy_d)), cr_d, hwnd, dry_run, "点左下角空白关闭探索收益详情面板")
            self._sleep(0.35, dry_run=dry_run, scale=False)

        im_f, cr_f = self._grab(hwnd)
        if not self._is_in_daqian(im_f, cr_f):
            self._enter_daqian(hwnd, dry_run)

    def _run_timed_rapid(self, hwnd, dry_run: bool) -> None:
        # 4.2 严格按用户流程直线循环：主页检测快速探索并读次数 → 点快速探索 → 点黄色确认 → 点左下空白关奖励窗，直到次数用完
        self.log("INFO", "4.2 快速探索：先回主页确认无奖励窗并读取剩余次数")
        prep_ok, left0 = self._rapid_prepare(hwnd, dry_run)
        if not prep_ok:
            return
        if left0 == 0:
            self.log("INFO", "大千古界主页显示快速探索剩余次数已为 0，跳过快速探索（无需点灰色确认钮）")
            return

        target = max(0, min(12, int(left0))) if left0 is not None else 3
        self.log("INFO", f"主页识别到快速探索剩余 {target} 次，开始逐次消耗…")
        done = 0
        no_progress_streak = 0
        max_attempts = target + 4

        for attempt in range(1, max_attempts + 1):
            self._check_stop()
            if done >= target:
                break
            im_h, cr_h = self._grab(hwnd)
            if self._rapid_reward_overlay_open(im_h, cr_h):
                self._close_rapid_reward_strict(hwnd, dry_run, context="下一轮快速探索前残留奖励弹窗")
                im_h, cr_h = self._grab(hwnd)
            if not self._is_in_daqian(im_h, cr_h):
                self.log("WARN", "当前不在大千古界页面，重新进入大千古界")
                if not self._enter_daqian(hwnd, dry_run):
                    break
                im_h, cr_h = self._grab(hwnd)

            cur_left = self._read_rapid_left(im_h, cr_h)
            if cur_left == 0:
                self.log("INFO", "主页快速探索剩余次数已为 0，全部消耗完毕")
                break
            before_left = cur_left if cur_left is not None else (target - done)

            rapid_pt = self._find_rapid_icon(im_h, cr_h)
            if rapid_pt is None:
                its_l = self._ocr(im_h, roi=self._scale_roi((920, 795, 280, 120), cr_h))
                lab = next((x for x in its_l if "快速探索" in _compact(getattr(x, "text", ""))), None)
                if lab is not None:
                    rapid_pt = (int(lab.center_x), int(lab.center_y - 43 * self._sx_sy(cr_h)[1]))
            if rapid_pt is None:
                self.log("WARN", "主页未能定位到快速探索按钮，停止本轮以防乱点")
                break

            self._direct_tap(rapid_pt[0], rapid_pt[1], cr_h, hwnd, dry_run, f"快速探索按钮(第 {done + 1} 次)")

            # 等待待确认框：黄色确认则点；灰色确认或剩余 0 则点蓝色「取消」退出并结束
            clicked_confirm = False
            cancel_and_end = False
            t_c0 = time.monotonic()
            while time.monotonic() - t_c0 < 4.0:
                self._check_stop()
                im_c, cr_c = self._grab(hwnd)
                if self._rapid_reward_overlay_open(im_c, cr_c):
                    clicked_confirm = True  # 未弹确认直接出奖励窗的极少数情况
                    break
                info = self._read_rapid_confirm_dialog(im_c, cr_c)
                if info["is_dialog"]:
                    grey_or_zero = (
                        info["left_in_dialog"] == 0
                        or (info["confirm_pos"] is not None and not info["confirm_enabled"])
                        or info["confirm_pos"] is None
                    )
                    if grey_or_zero:
                        self.log("INFO", f"待确认框确认按钮已变灰/剩余次数 {info['left_in_dialog']}，点击蓝色「取消」退出待确认页并结束")
                        cp = info["cancel_pos"]
                        self._direct_tap(cp[0], cp[1], cr_c, hwnd, dry_run, "待确认框蓝色「取消」按钮")
                        self._sleep(0.5, dry_run=dry_run, scale=False)
                        cancel_and_end = True
                        break
                    cx_y, cy_y = info["confirm_pos"]
                    self._direct_tap(cx_y, cy_y, cr_c, hwnd, dry_run, "待确认框黄色「确认」按钮")
                    clicked_confirm = True
                    break
                self._sleep(0.2, dry_run=dry_run, scale=False)

            if cancel_and_end:
                break
            if not clicked_confirm:
                im_x, cr_x = self._grab(hwnd)
                info_x = self._read_rapid_confirm_dialog(im_x, cr_x)
                if info_x["is_dialog"]:
                    cp_x = info_x["cancel_pos"]
                    self._direct_tap(cp_x[0], cp_x[1], cr_x, hwnd, dry_run, "超时未响应待确认框点「取消」退出")
                    self._sleep(0.4, dry_run=dry_run, scale=False)
                no_progress_streak += 1
                self.log("WARN", f"第 {attempt} 轮未识别到可点的黄色确认按钮（连续异常 {no_progress_streak} 次）")
                if no_progress_streak >= 2:
                    break
                continue

            self._close_rapid_reward_strict(hwnd, dry_run, context=f"第 {done + 1} 次快速探索奖励弹窗", wait_appear=3.0, max_clicks=8)

            # 若奖励窗下方还叠着探索收益详情面板，同样只点左下空白关闭
            im_d, cr_d = self._grab(hwnd)
            if self._reward_popup_open(im_d, cr_d):
                bx, by = self._reward_blank_pt_ref
                sx_d, sy_d = self._sx_sy(cr_d)
                self._direct_tap(int(round(bx * sx_d)), int(round(by * sy_d)), cr_d, hwnd, dry_run, "点左下角空白关闭残留收益详情面板")
                self._sleep(0.3, dry_run=dry_run, scale=False)

            done += 1
            im_n, cr_n = self._grab(hwnd)
            after_left = self._read_rapid_left(im_n, cr_n)
            if after_left is not None and before_left is not None and after_left >= before_left:
                no_progress_streak += 1
                self.log("WARN", f"第 {attempt} 轮点确认后剩余次数未减少（{before_left}→{after_left}）")
                if no_progress_streak >= 2:
                    self.log("WARN", "连续 2 次次数未减少，结束快速探索防止无效重复点击")
                    break
            else:
                no_progress_streak = 0
                self.log("SUCCESS", f"快速探索已完成 {done}/{target} 次（当前剩余 {after_left if after_left is not None else '未知'} 次）")
            if after_left == 0:
                self.log("INFO", "快速探索次数已全部用完")
                break

        self.log("INFO", f"快速探索阶段结束：实际完成 {done} 次快速探索")

    def _has_rapid_feature(self, img, cr) -> bool:
        """判断当前账号大千古界主页是否拥有「快速探索」功能按钮（有些用户没有此功能）。"""
        if self._find_rapid_icon(img, cr) is not None:
            return True
        its = self._ocr(img, roi=self._scale_roi((920, 795, 280, 120), cr))
        return any("快速探索" in _compact(getattr(x, "text", "")) or "速探索" in _compact(getattr(x, "text", "")) for x in its)

    def _rapid_prepare(self, hwnd, dry_run: bool) -> tuple[bool, int | None]:
        """快速探索前直线准备：回大千古界主页、确保无奖励弹窗遮挡、检测有无快速探索按钮并读剩余次数。"""
        im0, cr0 = self._grab(hwnd)
        if self._rapid_reward_overlay_open(im0, cr0):
            self._close_rapid_reward_strict(hwnd, dry_run, context="快速探索前残留奖励弹窗", wait_appear=0.3, max_clicks=4)
        im1, cr1 = self._grab(hwnd)
        if not self._is_in_daqian(im1, cr1):
            if not self._enter_daqian(hwnd, dry_run):
                self.log("WARN", "大千古界主页未就绪，跳过快速探索阶段")
                return False, None
            im1, cr1 = self._grab(hwnd)
        if not self._has_rapid_feature(im1, cr1):
            self.log("INFO", "大千古界主页未检测到「快速探索」按钮（该账号未开启此功能），跳过快速探索")
            return False, None
        return True, self._read_rapid_left(im1, cr1)

    def _read_rapid_confirm_dialog(self, img, cr) -> dict:
        """一次小区域 OCR 读取快速探索待确认框：取消/确认中心、确认是否黄色可点、框内剩余次数（灰钮不再误点）。"""
        items = self._ocr(img, roi=self._scale_roi((650, 495, 430, 190), cr))
        cancel_pos, confirm_pos = None, None
        left_in_dialog = None
        all_txt = ""
        for it in items:
            t = _compact(getattr(it, "text", ""))
            all_txt += t
            if t == "取消" or (t.endswith("取消") and len(t) <= 4):
                cancel_pos = (int(it.center_x), int(it.center_y))
            elif t in ("确认", "确定") or (t.endswith("确认") and len(t) <= 4 and "取消" not in t):
                confirm_pos = (int(it.center_x), int(it.center_y))
            m = re.search(r"剩余次数\s*[:：]?\s*(\d+)", t)
            if m:
                left_in_dialog = int(m.group(1))
        is_dialog = ("剩余次数" in all_txt) or ("取消" in all_txt and confirm_pos is not None)
        sx, sy = self._sx_sy(cr)
        confirm_enabled = self._btn_is_enabled_color(img, confirm_pos[0], confirm_pos[1]) if confirm_pos is not None else False
        return {
            "is_dialog": is_dialog,
            "cancel_pos": cancel_pos or (int(round(742 * sx)), int(round(622 * sy))),
            "confirm_pos": confirm_pos,
            "confirm_enabled": confirm_enabled,
            "left_in_dialog": left_in_dialog,
        }

    def _leave_daqian_to_main(self, hwnd, dry_run: bool) -> None:
        # 返回灭星舟主界面（模板优先识别左下返回箭头，避免每轮多次大区域 OCR）
        self.log("INFO", "返回灭星舟主界面…")
        img_r, cr_r = self._grab(hwnd)
        if self._rapid_reward_overlay_open(img_r, cr_r):
            self._close_rapid_reward_strict(hwnd, dry_run, context="离开大千古界前关闭残留奖励窗", wait_appear=0.3, max_clicks=4)
        im_d, cr_d = self._grab(hwnd)
        if self._reward_popup_open(im_d, cr_d):
            bx, by = self._reward_blank_pt_ref
            sx_d, sy_d = self._sx_sy(cr_d)
            self._direct_tap(int(round(bx * sx_d)), int(round(by * sy_d)), cr_d, hwnd, dry_run, "点左下空白关残留收益面板")
            self._sleep(0.3, dry_run=dry_run, scale=False)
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
        m = self._find_tpl(img, tname, threshold=0.95, roi=self._scale_roi((740, 770, 250, 80), cr), ocr_fallback=True)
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
            self.close_reward_window_fast(hwnd, dry_run, context="魔窟觅宝残留奖励窗")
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
        self._poll_until(hwnd, self._is_reward_overlay, timeout=8.0, dry_run=dry_run, interval=0.2)
        self.close_reward_window_fast(hwnd, dry_run, context=f"魔窟觅宝第 {used + 1} 次")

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

    # _tpl 统一使用 MxzDailyRunner 的多目录查找（自动兼容灭星舟目录、洞府目录与 templates 根目录通用模板）

    # ---------- 轻量状态识别（小 ROI OCR，单次约 0.03~0.06s） ----------
    def _ocr_text_in(self, img, cr, ref_roi: tuple[int, int, int, int]) -> str:
        items = self._ocr(img, roi=self._scale_roi(ref_roi, cr))
        return "".join(_compact(getattr(x, "text", "")) for x in items)

    def _yunwei_home_open(self, img, cr) -> bool:
        return "云尾助手" in self._ocr_text_in(img, cr, (590, 95, 400, 70))

    def _yunwei_has_done_badge(self, img, cr, mod: str, ref_y: int) -> bool:
        """识别云尾主页指定模块右侧是否有「执行完成」小人图标（表示上次跑完未查看结果，内部会出现「再次炼丹/再次炼器/再次执行」）。

        实测炼丹卡片底色比炼器深，同一「执行完成」模板在炼丹卡上仅 0.916 分（炼器 1.00，执行中约 0.879），
        单靠 0.93 阈值会把炼丹「执行完成」漏成 False。改为两级判定：
        1. 先用 0.85 低阈值匹配小人图标定位候选徽章；没有小人图标直接 False（零额外 OCR）；
        2. 模板分 ≥0.93 直接判定完成；0.85~0.93 之间再对徽章底部文字条做一次小 ROI OCR，
           读到「执行完成」判 True，读到「执行中」判 False，双保险不误判。
        客户区图标圆心约为 x=1029, y=ref_y+14。
        """
        cy_ref = ref_y + 14
        roi_icon = self._scale_roi((1029 - 75, cy_ref - 54, 150, 108), cr)
        m = self._find_tpl(img, "炼丹炼器助手板块-执行完成小人图标.png", threshold=0.85, roi=roi_icon, ocr_fallback=False)
        if m is None:
            return False
        if m.score >= 0.93:
            self.log("INFO", f"「{mod}」右侧识别到「执行完成」小人图标（模板分 {m.score:.2f}），进入后将点击「再次执行/再次炼丹/再次炼器」")
            return True
        label_txt = self._ocr_text_in(img, cr, (965, ref_y + 32, 130, 34))
        if "执行完成" in label_txt:
            self.log("INFO", f"「{mod}」右侧识别到「执行完成」徽章（模板分 {m.score:.2f} + OCR「{label_txt}」），进入后将点击「再次执行/再次炼丹/再次炼器」")
            return True
        if "执行中" in label_txt:
            self.log("INFO", f"「{mod}」右侧徽章为「执行中」（模板分 {m.score:.2f}），不当作执行完成处理")
        return False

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
        """判断底部按钮状态：ready=执行计划 / running=中止计划执行中 / reexec=再次执行 / done=再次购买等已完成 / unknown。"""
        items = self._ocr(img, roi=self._scale_roi((740, 775, 250, 115), cr))
        btn_txt = "".join(_compact(getattr(x, "text", "")) for x in items)
        pm = self._plan_match(img, cr, 0.92)
        btn_it = next(
            (x for x in items if any(k in _compact(getattr(x, "text", "")) for k in ("执行计划", "再次", "中止", "执行完成"))),
            None,
        )
        if btn_it is not None:
            center = (int(btn_it.center_x), int(btn_it.center_y))
        elif pm is not None:
            center = pm.center
        else:
            center = self._ref_to_client(861, 850, cr)
        if "再次执行" in btn_txt:
            return "reexec", btn_txt, center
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
            return "done", btn_txt or "", pm_low.center
        return "unknown", btn_txt, center

    def _find_confirm_btn(self, img, cr):
        return self._find_dialog_confirm_btn(img, cr)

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
            m_back = self._back_arrow_match(img, cr)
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
            m = self._find_tpl(img, "云尾助手.png", threshold=0.50, roi=self._scale_roi((1520, 170, 200, 170), cr), ocr_fallback=True)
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

    def _click_confirm_loop(self, hwnd, dry_run: bool, mod: str) -> str:
        """在已弹出执行确认框的前提下点击金色「确定」直到确认框关闭，返回 started / blocked_unclaimed / no_confirm。"""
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
                im_after, cr_after = self._grab(hwnd)
                if self._is_unclaimed_block_dialog(im_after, cr_after):
                    self.log("WARN", f"「{mod}」确认执行后弹出「有未领取奖励请先领取」告示，关闭告示并回洞府补领成品")
                    self._dismiss_unclaimed_block_dialog(hwnd, dry_run)
                    return "blocked_unclaimed"
                return "started"
            self.log("WARN", f"{mod}确认弹窗第 {attempt} 次点击后仍未关闭，重试")

        self.log("WARN", f"{mod}确认弹窗多次点击后未关闭，点击左下返回位置退出该确认框以防卡住")
        img_e, cr_e = self._grab(hwnd)
        self._click_blank_close(cr_e, hwnd, dry_run, "关闭未响应的确认弹窗")
        self._sleep(0.5, dry_run=dry_run)
        return "no_confirm"

    def _run_module_start(self, hwnd, dry_run: bool, mod: str, force_reexec: bool = False) -> str:
        """点击「执行计划」或云尾卡片为「执行完成」时的「再次执行」→ 若按钮变为黄色「执行计划」再点一次 → 点金色「确定」后才退出。

        规则要点（用户实机确认）：
        - 点「再次执行/再次炼丹/再次炼器」后按钮会变成黄色「执行计划」，并不会立刻执行；必须再点一次「执行计划」正式开始；
        - 每步点击后都轮询确认框 / 执行中状态 / 结算奖励窗，只有计划真正启动（或明确提交确认）才返回 started/running 让上层离开页面。
        坊市/商人的「再次购买」绝不点击。
        """
        img, cr = self._grab(hwnd)
        st, btxt, bcenter = self._btn_state(img, cr)
        want_reexec = force_reexec or mod in ("炼丹助手", "炼器助手")
        is_reexec_click = False
        if st == "done":
            if force_reexec and mod in ("炼丹助手", "炼器助手") and ("再次" in btxt or not btxt):
                label_b = btxt or "再次执行"
                self.log("INFO", f"「{mod}」按钮为「{label_b}」（上次炼制已完成未查看结果），点击该按钮准备重跑")
                st = "reexec"
                btxt = btxt or ("再次炼丹" if mod == "炼丹助手" else "再次炼器")
            else:
                self.log("INFO", f"「{mod}」按钮当前为「{btxt}」，今日计划已执行过，不重复点击再次购买，跳过")
                return "already_done"
        if st == "reexec" and not want_reexec:
            self.log("INFO", f"「{mod}」按钮当前为「{btxt}」，非炼丹炼器助手不自动点再次执行，跳过")
            return "already_done"
        if st == "running":
            self.log("INFO", f"「{mod}」当前已在执行中（按钮「{btxt}」），接续处理")
            return "running"
        if st != "ready" and st != "reexec":
            if force_reexec and mod in ("炼丹助手", "炼器助手") and "购买" not in btxt:
                self.log("WARN", f"「{mod}」按钮文字 OCR 不完整（识别为「{btxt or '空'}」），依据「执行完成」徽章按金钮位置点击")
                st = "reexec"
                btxt = btxt or "再次执行"
            else:
                self.log("WARN", f"「{mod}」未明确识别到「执行计划/再次执行」按钮（按钮区识别文字：{btxt or '空'}），为避免误点跳过")
                return "not_found"

        is_reexec_click = (st == "reexec")
        click_label = btxt if is_reexec_click else "执行计划"

        # 最多推进 3 次金钮点击（再次执行 → 执行计划 → 必要时补点执行计划），只有真正启动才退出循环返回
        for gold_round in range(1, 4):
            self._check_stop()
            im_b, cr_b = self._grab(hwnd)
            if not self._current_yunwei_module(im_b, cr_b) or self._current_yunwei_module(im_b, cr_b) != mod:
                self.log("WARN", f"「{mod}」金钮点击前不在该模块页（可能被遮挡退出），中止本轮")
                return "no_confirm"

            self._click(bcenter[0], bcenter[1], cr, hwnd, dry_run, f"{mod}「{click_label}」金色按钮(第 {gold_round} 步)")
            # 等待点击后的响应：确认框 / 未领取告示 / 奖励窗 / 按钮变成执行计划 / 开始执行
            self._poll_until(
                hwnd,
                lambda im, c: self._is_confirm_open(im, c) or self._is_unclaimed_block_dialog(im, c) or self._is_reward_overlay(im, c),
                timeout=2.2, dry_run=dry_run, interval=0.18,
            )
            im_chk0, cr_chk0 = self._grab(hwnd)
            if self._is_unclaimed_block_dialog(im_chk0, cr_chk0):
                self.log("WARN", f"「{mod}」点击后弹出「有未领取奖励请先领取后再试」告示，先关闭告示准备回洞府补领成品")
                self._dismiss_unclaimed_block_dialog(hwnd, dry_run)
                return "blocked_unclaimed"
            if self._is_confirm_open(im_chk0, cr_chk0):
                return self._click_confirm_loop(hwnd, dry_run, mod)
            if self._is_reward_overlay(im_chk0, cr_chk0):
                self.log("INFO", f"「{mod}」点击「{click_label}」后弹出结算奖励窗，点左下返回位快速关闭并视为已处理")
                self.close_reward_window_fast(hwnd, dry_run, context=f"{mod}再次执行结算窗")
                return "started"

            im2, cr2 = self._grab(hwnd)
            st2, btxt2, bc2 = self._btn_state(im2, cr2)
            if st2 == "running":
                self.log("INFO", f"「{mod}」未弹确认框但按钮已变为执行中（{btxt2}），计划已正式启动")
                return "running"

            if st2 == "ready" and is_reexec_click:
                # 核心规则：「再次执行」只是把按钮切换成黄色「执行计划」，必须再点一次「执行计划」才开始正式执行！
                self.log("INFO", f"「{mod}」点击「{click_label}」后按钮已变为黄色「{btxt2 or '执行计划'}」，继续点击该按钮正式执行计划")
                is_reexec_click = False
                click_label = "执行计划"
                bcenter = bc2
                continue

            if st2 == "ready" and not is_reexec_click:
                # 刚点的是「执行计划」但确认框还没弹出（动画/加载慢）：再等最多 2 秒看是否弹确认框或直接执行
                got = self._poll_until(
                    hwnd,
                    lambda im, c: self._is_confirm_open(im, c) or self._btn_state(im, c)[0] == "running" or self._is_reward_overlay(im, c),
                    timeout=2.0, dry_run=dry_run, interval=0.2,
                )
                if got:
                    im3, cr3 = self._grab(hwnd)
                    if self._is_confirm_open(im3, cr3):
                        return self._click_confirm_loop(hwnd, dry_run, mod)
                    if self._is_reward_overlay(im3, cr3):
                        self.close_reward_window_fast(hwnd, dry_run, context=f"{mod}执行计划结算窗")
                        return "started"
                    if self._btn_state(im3, cr3)[0] == "running":
                        return "running"
                # 仍未响应：只有底部确实存在金色可点按钮时才补点；若已变成「暂无可炼制丹药」空计划页（无金钮）则绝不盲点
                im4, cr4 = self._grab(hwnd)
                _st4, _txt4, bc4 = self._btn_state(im4, cr4)
                plan_txt_all = self._ocr_text_in(im4, cr4, (650, 480, 430, 210))
                has_gold_btn = self._btn_is_enabled_color(im4, int(bc4[0]), int(bc4[1])) or self._plan_match(im4, cr4, 0.70) is not None
                if "暂无可" in plan_txt_all and not has_gold_btn:
                    self.log("INFO", f"「{mod}」当前清单已显示无可执行项目（上次计划已跑完/已提交），无金钮可点，安全收尾退出")
                    return "already_done"
                if not has_gold_btn:
                    self.log("WARN", f"「{mod}」底部未检测到金色可点按钮（当前 OCR：{_txt4 or '空'}），为避免盲点空处直接收尾返回")
                    return "no_confirm"
                bcenter = bc4
                self.log("WARN", f"「{mod}」点击执行计划后暂未出现确认窗口（当前按钮「{_txt4}」），确认有金钮后补点一次")
                continue

            if st2 == "done":
                # 若点完再次执行直接变完成态（例如材料已耗尽或计划空），不反复空点
                self.log("INFO", f"「{mod}」点击后按钮变为「{btxt2}」，不再重试")
                return "already_done"
            self.log("WARN", f"「{mod}」点击「{click_label}」后按钮状态为「{st2}」（文字：{btxt2 or '未知'}）")
            if not is_reexec_click:
                return "no_confirm"
            im_u, cr_u = self._grab(hwnd)
            st_u, txt_u, bc_u = self._btn_state(im_u, cr_u)
            # 仅当底部仍有真实金色按钮时才允许进入「执行计划」补点，绝不往空白区盲点
            has_gold_u = self._btn_is_enabled_color(im_u, int(bc_u[0]), int(bc_u[1])) or self._plan_match(im_u, cr_u, 0.70) is not None
            if not has_gold_u:
                self.log("INFO", f"「{mod}」点击「{click_label}」后底部已无金色按钮（当前文字：{txt_u or '空'}，计划已消耗/清单为空），安全收尾退出")
                return "already_done"
            is_reexec_click = False
            click_label = "执行计划"
            bcenter = bc_u

        im_f, cr_f = self._grab(hwnd)
        st_f = self._btn_state(im_f, cr_f)[0]
        if st_f == "running":
            return "running"
        self.log("WARN", f"「{mod}」多步推进后仍未确认计划正式开启（当前按钮状态：{st_f}）")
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

    # ---------- 丹炉 / 炼器炉成品领取与「未领取奖励」告示恢复 ----------
    # (显示名, 洞府地图图标客户区参考坐标 x, y, 内部页面顶部标题关键字)
    FURNACE_CHECKS = (("丹炉", 1010, 420, "炼丹"), ("炼器炉（器鼎）", 725, 420, "炼器"))

    def _is_furnace_page(self, img, cr, title_kw: str) -> bool:
        if self._is_dongfu_main(img, cr) or self._yunwei_home_open(img, cr):
            return False
        t = self._ocr_text_in(img, cr, (590, 8, 230, 62))
        return title_kw in t

    def _find_furnace_claim_btn(self, img, cr) -> tuple[int, int] | None:
        """在炼丹/炼器页找真正可点的「领取」按钮：模板或 OCR 精确标签 + 非灰按钮颜色校验（绝不碰获取材料/炼制）。"""
        roi = self._scale_roi((700, 540, 410, 350), cr)  # x 700..1110，避开左下 x=640 的返回箭头
        pm = self._find_tpl(img, "领取按钮.png", threshold=0.80, roi=roi)
        if pm is not None and self._btn_is_enabled_color(img, int(pm.center[0]), int(pm.center[1])):
            return int(pm.center[0]), int(pm.center[1])
        items = self._ocr(img, roi=roi)
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if t in ("领取", "一键领取", "领取奖励", "收取", "一键收取"):
                cx, cy = int(it.center_x), int(it.center_y)
                patch = img[max(0, cy - 12):min(img.shape[0], cy + 12), max(0, cx - 36):min(img.shape[1], cx + 36)]
                if patch.size:
                    b_mean = float(patch[:, :, 0].mean())
                    g_mean = float(patch[:, :, 1].mean())
                    r_mean = float(patch[:, :, 2].mean())
                    # 金色按钮 R-B>25，蓝/绿启用按钮色通道差也明显；灰色禁用按钮通道接近不点
                    if max(r_mean - b_mean, b_mean - r_mean) > 20.0 and max(b_mean, g_mean, r_mean) > 70.0:
                        return (cx, cy)
        return None

    def _congrats_overlay_open(self, img, cr) -> bool:
        t1 = self._ocr_text_in(img, cr, (680, 165, 380, 85))
        if "恭喜获得" in t1 or ("恭喜" in t1 and "获得" in t1):
            return True
        t2 = self._ocr_text_in(img, cr, (680, 895, 380, 60))
        return "点击空白" in t2 or "空白处关闭" in t2

    def _close_congrats_if_open(self, hwnd, dry_run: bool, ctx: str) -> None:
        for _ in range(3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if not self._congrats_overlay_open(img, cr):
                return
            # 仅在确认「恭喜获得」奖励弹窗开着时点击空白关闭；炼丹/炼器页普通状态下 (640,922) 是返回箭头，绝不乱点
            self._click_ref(640, 922, cr, hwnd, dry_run, f"{ctx}：点空白关闭恭喜获得奖励窗")
            self._poll_until(hwnd, lambda im, c: not self._congrats_overlay_open(im, c), timeout=2.0, dry_run=dry_run, interval=0.2)

    def collect_furnace_finished_rewards(self, hwnd, dry_run: bool) -> int:
        """进入洞府主页后先检查丹炉和炼器炉（器鼎）里是否有已炼好可领取的成品：有才点领取并安全关奖励窗，没有原样退回。"""
        claimed_places = 0
        for label_name, ix, iy, title_kw in self.FURNACE_CHECKS:
            self._check_stop()
            if not self.ensure_dongfu_main(hwnd, dry_run, max_steps=8):
                self.log("WARN", f"未能回到洞府主界面，跳过「{label_name}」成品预检查")
                return claimed_places
            im0, cr0 = self._grab(hwnd)
            self._click_ref(ix, iy, cr0, hwnd, dry_run, f"洞府地图「{label_name}」图标（成品预检）")
            entered = self._poll_until(hwnd, lambda im, c, kw=title_kw: self._is_furnace_page(im, c, kw), timeout=3.2, dry_run=dry_run, interval=0.25)
            if not entered:
                self.log("WARN", f"点击「{label_name}」后未进入内部页，安全退回洞府主页继续下一处")
                self.ensure_dongfu_main(hwnd, dry_run, max_steps=6)
                continue

            for sub_try in range(2):
                im1, cr1 = self._grab(hwnd)
                btn = self._find_furnace_claim_btn(im1, cr1)
                if btn is None:
                    if sub_try == 0:
                        self.log("INFO", f"「{label_name}」内当前无可领取成品按钮（可能正在炼制中），不点击炼制/获取材料，直接返回")
                    break
                self._click(btn[0], btn[1], cr1, hwnd, dry_run, f"{label_name}内成品「领取」按钮")
                self._sleep(0.55, dry_run=dry_run, scale=False)
                self._close_congrats_if_open(hwnd, dry_run, f"{label_name}领取成品后")
                claimed_places += 1
                im2, cr2 = self._grab(hwnd)
                if not self._is_furnace_page(im2, cr2, title_kw):
                    break

            # 点左下返回箭头回洞府主页（确认离开炉子内部页）
            for _ in range(2):
                im_b, cr_b = self._grab(hwnd)
                if self._is_dongfu_main(im_b, cr_b):
                    break
                if self._congrats_overlay_open(im_b, cr_b):
                    self._close_congrats_if_open(hwnd, dry_run, "返回前收尾")
                    continue
                self._click_ref(640, 922, cr_b, hwnd, dry_run, f"从「{label_name}」左下返回箭头回洞府主页")
                self._poll_until(hwnd, self._is_dongfu_main, timeout=2.5, dry_run=dry_run, interval=0.25)
            self.ensure_dongfu_main(hwnd, dry_run, max_steps=6)

        level = "SUCCESS" if claimed_places else "INFO"
        self.log(level, f"丹炉与炼器炉成品预检查完成：本次共领取 {claimed_places} 处成品奖励")
        return claimed_places

    def _is_unclaimed_block_dialog(self, img, cr) -> bool:
        t = self._ocr_text_in(img, cr, (560, 190, 620, 380))
        return ("未领取" in t and ("领取后" in t or "先领取" in t)) or ("请先领取后再试" in t)

    def _dismiss_unclaimed_block_dialog(self, hwnd, dry_run: bool) -> bool:
        for _ in range(2):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if not self._is_unclaimed_block_dialog(img, cr):
                return True
            items = self._ocr(img, roi=self._scale_roi((640, 430, 450, 300), cr))
            it = next((x for x in items if _compact(getattr(x, "text", "")) in ("确定", "确认")), None)
            if it is not None:
                self._click(it.center_x, it.center_y, cr, hwnd, dry_run, "「有未领取奖励」告示「确定」按钮")
            else:
                self._click_ref(860, 600, cr, hwnd, dry_run, "「有未领取奖励」告示确定位置(参考)")
            self._poll_until(hwnd, lambda im, c: not self._is_unclaimed_block_dialog(im, c), timeout=2.2, dry_run=dry_run, interval=0.2)
        im_end, cr_end = self._grab(hwnd)
        return not self._is_unclaimed_block_dialog(im_end, cr_end)

    def run_yunwei_daily(self, hwnd, dry_run: bool) -> bool:
        self.log("INFO", "—— 洞府 · 云尾助手：坊市/商人/炼丹/炼器 四大助手计划 ——")
        self._run_timed("丹炉与炼器炉成品预检查领取", self.collect_furnace_finished_rewards, hwnd, dry_run)

        ok_open = self._run_timed("打开云尾助手主页", self.step1_open_yunwei, hwnd, dry_run)
        if not ok_open:
            self.log("ERROR", "未能打开「云尾助手」，跳过本次洞府小任务并尝试回到洞府主界面")
            self._run_timed("返回洞府主界面", self._finish_return_dongfu, hwnd, dry_run)
            return False

        for mod, ref_y, need_wait in self.MODULES:
            self._check_stop()
            # 进入模块前先在云尾主页检查该板块右侧是否有「执行完成」小人图标
            self._ensure_yunwei_home(hwnd, dry_run)
            im_home, cr_home = self._grab(hwnd)
            has_done_badge = self._yunwei_has_done_badge(im_home, cr_home, mod, ref_y)
            entered = self._run_timed(f"进入{mod}", self._enter_module, hwnd, dry_run, mod, ref_y)
            if not entered:
                self.log("WARN", f"未能进入「{mod}」，跳过该模块继续下一个")
                self._run_timed(f"返回云尾主页（{mod}跳过）", self._back_to_yunwei_home, hwnd, dry_run)
                continue
            outcome = self._run_timed(f"{mod}：执行计划并确定", self._run_module_start, hwnd, dry_run, mod, has_done_badge)
            if outcome == "blocked_unclaimed":
                # 兜底自愈：回洞府领取丹炉/炼器炉成品后重新打开云尾重试一次（只重试一次，绝不死循环）
                self.log("WARN", f"「{mod}」被未领取成品奖励拦截，自动回洞府补领成品后重试一次…")
                self._back_to_yunwei_home(hwnd, dry_run)
                self._run_timed("恢复：返回洞府主界面", self._finish_return_dongfu, hwnd, dry_run)
                self._run_timed(f"恢复：补领丹炉/炼器炉成品（{mod}）", self.collect_furnace_finished_rewards, hwnd, dry_run)
                if self._run_timed("恢复：重新打开云尾助手", self.step1_open_yunwei, hwnd, dry_run) and self._run_timed(
                    f"恢复：重新进入{mod}", self._enter_module, hwnd, dry_run, mod, ref_y
                ):
                    outcome = self._run_timed(f"{mod}：补领成品后重试执行计划", self._run_module_start, hwnd, dry_run, mod, has_done_badge)
                    self.log("INFO" if outcome in ("started", "running", "already_done") else "WARN", f"「{mod}」恢复重试结果：{outcome}")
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
        return self._find_tpl(img, "洞天-一键收货按钮.png", threshold=0.78, roi=self._scale_roi(self.HARVEST_ROI, cr), ocr_fallback=True)

    def _close_reward_overlay_if_open(self, hwnd, dry_run: bool, context: str, max_rounds: int = 3) -> bool:
        """仅在确认奖励弹窗还开着时才点空白，并用二连击（刷完列表→正式关闭）快速关窗。"""
        return self.close_reward_window_fast(hwnd, dry_run, context=context, max_rounds=max(5, max_rounds))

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

    HF_ICON_TPL = "洞府-魂幡图标.png"
    LUOPAN_ICON_TPL = "洞府-神秘罗盘图标.png"
    HF_ICON_TH = 0.73    # 实机实测该模板在洞府主页匹配分 0.770~0.847，阈值 0.73 稳定不漏检（背景误配远低于此）
    LUOPAN_TH = 0.85     # 实机实测神秘罗盘模板匹配分 0.998+

    def _find_hf_entry_icon(self, img, cr):
        """定位洞府主界面「魂幡」入口：图标模板优先；模板失配时用「魂幡」文字 OCR 定位其上方图标（绝不写死坐标盲点）。"""
        m = self._find_tpl(img, self.HF_ICON_TPL, threshold=self.HF_ICON_TH, roi=self._scale_roi((350, 300, 950, 520), cr), ocr_fallback=False)
        if m is None:
            # 洞府地图横向平移时扩大到整个游戏画面内容区再找一次模板
            m = self._find_tpl(img, self.HF_ICON_TPL, threshold=self.HF_ICON_TH, roi=self._scale_roi((60, 150, 1600, 700), cr), ocr_fallback=False)
        if m is None:
            # 用户图标外观不同导致模板失配：OCR 找「魂幡」文字并点文字上方图标位置（不盲点固定坐标）
            pos_info = self._find_tpl_ocr_pos(img, self.HF_ICON_TPL, roi=self._scale_roi((60, 150, 1600, 700), cr))
            if pos_info is not None:
                cx, cy, _kw = pos_info
                sx, sy = img.shape[1] / REF_W, img.shape[0] / REF_H
                bw, bh = max(8, int(round(80 * sx))), max(8, int(round(34 * sy)))
                m = MatchResult(x=int(cx) - bw // 2, y=int(cy) - bh // 2, w=bw, h=bh, score=round(self.HF_ICON_TH, 4))
        return m

    def _find_luopan_icon(self, img, cr):
        """纯模板定位洞府主界面「神秘罗盘」图标（辅助区分建筑，避免把魂幡与罗盘混淆）。"""
        return self._find_tpl(img, self.LUOPAN_ICON_TPL, threshold=self.LUOPAN_TH, roi=self._scale_roi((60, 100, 1600, 760), cr), ocr_fallback=False)

    def _enter_hf_home(self, hwnd, dry_run: bool) -> bool:
        self.ensure_dongfu_main(hwnd, dry_run)
        for attempt in range(1, 4):
            self._check_stop()
            img, cr = self._grab(hwnd)
            m_hf = self._find_hf_entry_icon(img, cr)
            m_lp = self._find_luopan_icon(img, cr)
            if m_hf is not None:
                # 直接点击魂幡图标模板中心（实测旗帜主体正中，一击进入魂幡主页）；神秘罗盘位置只作区分日志绝不点击
                lp_note = f"，神秘罗盘图标另在 ({m_lp.center[0]},{m_lp.center[1]})" if m_lp is not None else ""
                self.log("INFO", f"识别到「魂幡」入口位置 ({m_hf.center[0]},{m_hf.center[1]})（置信 {m_hf.score:.3f}{lp_note}，图标模板或文字 OCR），点击该位置")
                self._click(m_hf.center[0], m_hf.center[1], cr, hwnd, dry_run, "洞府主界面「魂幡」入口(模板/OCR定位)")
            else:
                self.log("WARN", f"第 {attempt} 次未在洞府主页通过模板或「魂幡」文字匹配到魂幡入口，按规则不执行固定坐标盲点")
            if self._poll_until(hwnd, self._in_hf_home, timeout=4.0, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「魂幡」系统主页")
                return True
            if m_hf is None:
                self._sleep(0.6, dry_run=dry_run, scale=False)
                continue
            self.log("WARN", f"第 {attempt} 次点击魂幡模板图标后未确认进入魂幡主页，重新识别模板重试")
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
                mb = self._back_arrow_match(img, cr, roi=self._scale_roi((0, 860, 160, 110), cr))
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

    def _open_nsl_modal(self, hwnd, dry_run: bool) -> bool:
        img0, cr0 = self._grab(hwnd)
        if not self._is_nsl_modal_open(img0, cr0):
            self._click_ref(self.NINGSHEN_BOX_REF[0], self.NINGSHEN_BOX_REF[1], cr0, hwnd, dry_run, "闭关聚灵石数字上方的凝神露放置窗口")
        if self._poll_until(hwnd, self._is_nsl_modal_open, timeout=3.5, dry_run=dry_run, interval=0.2):
            return True
        self.log("WARN", "未能打开「选择凝神露」窗口，点取消位置清理遮罩后按不额外选露继续")
        im, cr = self._grab(hwnd)
        self._click_fast(int(self.CANCEL_NSL_REF[0] * cr.width / REF_W), int(self.CANCEL_NSL_REF[1] * cr.height / REF_H), cr, hwnd, dry_run, "关闭未识别凝神露弹窗", post_sleep=0.2)
        return False

    def _nsl_card_centers(self, img, cr) -> dict[str, int]:
        sx, _ = self._sx_sy(cr)
        items = self._ocr(img, roi=self._scale_roi((605, 450, 520, 65), cr))
        out = {}
        for key, (card_name, ref_cx, _) in self.NSL_CARDS.items():
            it = next((x for x in items if card_name in _compact(getattr(x, "text", ""))), None)
            out[key] = int(it.center_x) if it is not None else int(round(ref_cx * sx))
        return out

    def _read_stock_digit_in_card(self, img, cx: int, cr) -> int | None:
        sx, sy = self._sx_sy(cr)
        x1, y1 = int(cx - 2 * sx), int(435 * sy)
        w, h = int(42 * sx), int(25 * sy)
        # 先常规小区域 OCR（离线仿真友好），读不到再用纯白像素二值化 OCR（实机数字压在瓶身花纹上时最稳）
        items = self._ocr(img, roi=(max(0, x1), max(0, y1), w, h))
        nums = []
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if re.fullmatch(r"\d{1,4}", t):
                nums.append((float(getattr(it, "score", 0.5)), int(t)))
        if nums:
            nums.sort(reverse=True)
            return nums[0][1]

        sub = img[max(0, y1):min(img.shape[0], y1 + h), max(0, x1):min(img.shape[1], x1 + w)]
        if sub.size == 0:
            return None
        b, g, r = sub[:, :, 0], sub[:, :, 1], sub[:, :, 2]
        white = ((b > 192) & (g > 192) & (r > 192)).astype(np.uint8) * 255
        n, lab, stats, _ = cv2.connectedComponentsWithStats(white)
        clean = np.zeros_like(white)
        for idx in range(1, n):
            if int(stats[idx][4]) >= 3:
                clean[lab == idx] = 255
        inv = 255 - clean
        inv = cv2.copyMakeBorder(inv, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=255)
        big = cv2.resize(inv, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
        try:
            b_items = self.ocr_fn(big, roi=None) if self.ocr_fn else self._ocr(big, roi=None)
        except Exception:
            return None
        b_nums = []
        for it in b_items:
            t = _compact(getattr(it, "text", ""))
            if re.fullmatch(r"\d{1,4}", t):
                b_nums.append((float(getattr(it, "score", 0.5)), int(t)))
        if b_nums:
            b_nums.sort(reverse=True)
            return b_nums[0][1]
        return None

    def _read_nsl_stocks_and_current(self, img, cr) -> tuple[dict[str, int], str | None]:
        centers = self._nsl_card_centers(img, cr)
        _, sy = self._sx_sy(cr)
        stocks: dict[str, int] = {}
        cur_selected = None
        for key in ("green", "blue", "purple"):
            cx = centers[key]
            cy = int(round(533 * sy))
            sx, _ = self._sx_sy(cr)
            lack = self._ocr_text_in(img, cr, (int(cx - 48 * sx), int(514 * sy), int(96 * sx), int(40 * sy)))
            if "余量不足" in lack:
                stocks[key] = 0
            else:
                val = self._read_stock_digit_in_card(img, cx, cr)
                # 图标存在且无「余量不足」但数字未读出时，保守按有货处理（真正耗尽时确定关不了窗会自动换下一档）
                stocks[key] = val if val is not None else 20
            if self._circle_is_green(img, cx, cy):
                cur_selected = key
        return stocks, cur_selected

    def _plan_ningshenlu_sequence(self, stocks: dict[str, int], max_sessions: int) -> list[str | None]:
        rem = {k: max(0, int(stocks.get(k, 0))) for k in ("purple", "blue", "green")}

        def _take(order):
            for k in order:
                if rem[k] > 0:
                    rem[k] -= 1
                    return k
            return None

        plan = [_take(self.FIRST_ORDER)]
        plan.extend(_take(self.LATER_ORDER) for _ in range(max(0, max_sessions - 1)))
        return plan

    def _apply_nsl_in_open_modal(self, hwnd, dry_run: bool, want_key: str | None, fallback_keys: list[str], cur_applied: str | None) -> str | None:
        """「选择凝神露」弹窗已打开时：按计划选用目标档并点确定关闭；目标不可用回退 fallback，全不可用点取消。"""
        order = ([want_key] if want_key else []) + [k for k in fallback_keys if k != want_key]
        for key in order:
            self._check_stop()
            card_name, _, label_nice = self.NSL_CARDS[key]
            img, cr = self._grab(hwnd)
            if not self._is_nsl_modal_open(img, cr):
                return key if cur_applied is None else cur_applied
            centers = self._nsl_card_centers(img, cr)
            sx, sy = self._sx_sy(cr)
            cx = centers[key]
            cy = int(round(533 * sy))
            lack = self._ocr_text_in(img, cr, (int(cx - 48 * sx), int(514 * sy), int(96 * sx), int(40 * sy)))
            if "余量不足" in lack:
                self.log("INFO", f"「{label_nice}」显示余量不足，跳过该档")
                continue

            if not self._circle_is_green(img, cx, cy):
                self._click_fast(cx, cy, cr, hwnd, dry_run, f"{label_nice}下方勾选圆圈", post_sleep=0.2)
                im_chk, _ = self._grab(hwnd)
                if not self._circle_is_green(im_chk, cx, cy):
                    self.log("WARN", f"「{label_nice}」点击后未变绿，尝试下一档")
                    continue

            self._click_fast(int(self.CONFIRM_NSL_REF[0] * sx), int(self.CONFIRM_NSL_REF[1] * sy), cr, hwnd, dry_run, "选择凝神露「确定」", post_sleep=0.15)
            closed_ok = self._poll_until(hwnd, lambda im, c: not self._is_nsl_modal_open(im, c), timeout=1.8, dry_run=dry_run, interval=0.18)
            if not closed_ok:
                im_r, cr_r = self._grab(hwnd)
                if self._is_nsl_modal_open(im_r, cr_r):
                    self._click_fast(int(self.CONFIRM_NSL_REF[0] * sx), int(self.CONFIRM_NSL_REF[1] * sy), cr_r, hwnd, dry_run, "凝神露「确定」补点", post_sleep=0.15)
                    closed_ok = self._poll_until(hwnd, lambda im, c: not self._is_nsl_modal_open(im, c), timeout=1.2, dry_run=dry_run, interval=0.18)
            if closed_ok:
                self.log("SUCCESS", f"已选用「{label_nice}」作为当前闭关加成材料")
                return key
            self.log("WARN", f"「{label_nice}」点确定后窗口未关闭（库存可能不足），尝试下一档")

        # 所有档位都不可用 → 点取消，不改变原有已选材料
        im_c, cr_c = self._grab(hwnd)
        if self._is_nsl_modal_open(im_c, cr_c):
            sx, sy = self._sx_sy(cr_c)
            self.log("INFO", "可用凝神露已耗尽，点击「取消」关闭材料窗，直接继续放入聚灵石闭关")
            self._click_fast(int(self.CANCEL_NSL_REF[0] * sx), int(self.CANCEL_NSL_REF[1] * sy), cr_c, hwnd, dry_run, "选择凝神露「取消」", post_sleep=0.2)
            self._poll_until(hwnd, lambda im, c: not self._is_nsl_modal_open(im, c), timeout=1.5, dry_run=dry_run, interval=0.18)
        return cur_applied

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

        # 2) 快速收球新规则：像修炼主页收集挂机修为收益一样，按住左键在灵气球空域来回蛇形滑动快速收集，
        #    不再点完主球后原地干等小球慢慢吸附；滑 2 个来回仍有个别主球未爆时精准补点该主球后再滑一轮。
        for rnd in range(1, 4):
            self._check_stop()
            im, cr = self._grab(hwnd)
            if not self._has_orb_prompt(im, cr):
                self._sleep(0.25, dry_run=dry_run, scale=False)
                self.log("SUCCESS", f"{label}完成：灵气球已全部收集，底部闭关按钮已恢复")
                return True

            self.log("INFO", f"{label}收球第 {rnd} 轮：开始像修炼主页一样按住左键来回滑动收集灵气球…")
            for s_idx in range(2):
                self._check_stop()
                im_s, cr_s = self._grab(hwnd)
                if not self._has_orb_prompt(im_s, cr_s):
                    break
                self._do_biguan_orb_swipe(hwnd, dry_run, f"{label}第 {rnd} 轮第 {s_idx + 1} 个来回")

            # 滑动本身只需约 1~2s，收完短轮询确认提示消失即可进入下一轮/收尾
            gone = self._poll_until(hwnd, lambda i2, c2: not self._has_orb_prompt(i2, c2), timeout=1.8, dry_run=dry_run, interval=0.2)
            if gone:
                self._sleep(0.2, dry_run=dry_run, scale=False)
                self.log("SUCCESS", f"{label}完成：滑动快速收集灵气球完毕，底部闭关按钮已恢复")
                return True

        im_end, cr_end = self._grab(hwnd)
        still = self._has_orb_prompt(im_end, cr_end)
        if still:
            self.log("WARN", f"{label}等待多轮后灵气球提示仍未消失，为防卡死先收尾返回")
        return not still

    # 闭关灵气球空域滑动轨迹（与修炼主页一致的蛇形往返折线，参考分辨率 1724×970）
    BIGUAN_ORB_SWIPE_XS_REF = (630, 695, 760, 825, 890, 955, 1020, 1085)
    BIGUAN_ORB_SWIPE_Y_TOP_REF = 118
    BIGUAN_ORB_SWIPE_Y_BOT_REF = 342

    def _do_biguan_orb_swipe(self, hwnd, dry_run: bool, label: str) -> None:
        """在闭关灵气球空域执行一次左→右→左连续上下蛇形滑动。"""
        self._check_stop()
        if dry_run:
            self.log("INFO", f"[试运行] {label}：模拟按住左键来回滑动收集灵气球")
            return
        im, cr = self._grab(hwnd)
        act_checker = getattr(self.executor, "settings_auto_activate", None)
        if callable(act_checker) and act_checker(hwnd) and hwnd:
            try:
                self.executor.activate_fn(hwnd)
                fresh = self.executor.get_client_rect_fn(hwnd)
                if fresh is not None and not getattr(fresh, "is_minimized", False):
                    cr = fresh
            except Exception:
                pass
        sx, sy = self._sx_sy(cr)
        xs = [int(round(x * sx)) for x in self.BIGUAN_ORB_SWIPE_XS_REF]
        y_top = int(round(self.BIGUAN_ORB_SWIPE_Y_TOP_REF * sy))
        y_bot = int(round(self.BIGUAN_ORB_SWIPE_Y_BOT_REF * sy))
        seq_x = xs + list(reversed(xs))
        pts: list[tuple[int, int]] = [(xs[0], y_top)]
        for k, x in enumerate(seq_x):
            y = y_bot if k % 2 == 0 else y_top
            if pts:
                px, py = pts[-1]
                pts.append(((px + x) // 2, (py + y) // 2))
            pts.append((x, y))
        pts_screen = [(int(cr.left) + cx, int(cr.top) + cy) for cx, cy in pts]
        drag_fn = getattr(self.mouse, "drag_path", None)
        if callable(drag_fn):
            drag_fn(pts_screen, speed_px_s=2600.0)
        else:
            for px, py in pts_screen[::4]:
                self.mouse.click_screen(int(px), int(py))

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
            max_sessions = max(0, min(20, int(max_sessions)))
        except Exception:
            max_sessions = self.DEFAULT_MAX_SESSIONS
        self.log("INFO", f"—— 洞府 · 闭关任务（设置次数 {max_sessions} 次：首次紫露优先，第 2 次起蓝露优先、无蓝选绿、无露直接闭关；聚灵石不足自动提前结束） ——")
        ok_enter = self._run_timed("进入修炼主页与闭关页", self._prepare_biguan_entry, hwnd, dry_run)
        if not ok_enter:
            self.log("ERROR", "未能进入「闭关」页面，跳过本次闭关小任务并回洞府主界面")
            self._run_timed("闭关：返回洞府主界面", self._finish_biguan_to_main, hwnd, dry_run)
            return False

        # 0 次：只点开闭关主页面（已完成），不进行任何闭关/选露/聚灵石操作，结束并回洞府主界面
        if max_sessions == 0:
            self.log("INFO", "闭关次数设置为 0：已打开闭关主页面，不进行闭关，任务结束并返回洞府主界面")
            self._run_timed("闭关(0次)：返回洞府主界面", self._finish_biguan_to_main, hwnd, dry_run)
            self.log("SUCCESS", "「洞府 · 闭关修炼（聚灵石与凝神露）」子任务结束（0 次模式，未消耗材料）")
            return True

        # 若上次被手动停止时正处于跳动画/收灵气球阶段，先把残留灵气球免费收完（不消耗聚灵石与凝神露）
        im0, cr0 = self._grab(hwnd)
        if self._has_orb_prompt(im0, cr0) or self._in_skip_animation(im0, cr0):
            self.log("INFO", "检测到上次停留在跳动画/灵气球阶段，先免费收完残留灵气球再开始计划次数")
            self._run_animation_and_collect_orbs(hwnd, dry_run, 0)

        # 首次打开一次凝神露窗口：统计紫/蓝/绿库存并生成全部次数的计划，当场选好第 1 次材料并关闭
        # 开局先校验一次聚灵石：若已不足则不打开材料窗、不改用户已选材料，直接结束回洞府
        st_init = self._read_juling_stone(hwnd, dry_run)
        if st_init is not None and st_init[0] < st_init[1]:
            self.log("WARN", f"聚灵石开局即不足（拥有 {st_init[0]} < 消耗 {st_init[1]}），不打开凝神露窗，直接返回")
            self._run_timed("闭关：返回洞府主界面", self._finish_biguan_to_main, hwnd, dry_run)
            return True

        stocks = {"purple": 0, "blue": 0, "green": 0}
        cur_applied = None
        plan = self._plan_ningshenlu_sequence(stocks, max_sessions)
        self._run_timed("首次统计凝神露库存与选露", self._init_nsl_plan_once, hwnd, dry_run, plan, max_sessions)
        # _init_nsl_plan_once 把 cur_applied 存到实例临时属性供循环使用
        cur_applied = getattr(self, "_nsl_cur_applied", None)
        plan = getattr(self, "_nsl_plan", plan)
        self._nsl_cur_applied = None
        self._nsl_plan = None

        done_sessions = 0
        for i in range(1, max_sessions + 1):
            self._check_stop()
            if not self._enter_biguan_page(hwnd, dry_run):
                self.log("WARN", "无法确认回到闭关页面，停止后续闭关")
                break

            # 先校验聚灵石，不足直接结束，绝不白动凝神露
            st = self._read_juling_stone(hwnd, dry_run)
            if st is not None:
                have, cost = st
                self.log("INFO", f"当前聚灵石读数：拥有 {have} / 本次闭关消耗 {cost}")
                if have < cost:
                    self.log("WARN", f"聚灵石数量不足（拥有 {have} < 本次消耗 {cost}），不可继续闭关，结束闭关任务并返回")
                    break
            else:
                self.log("INFO", "聚灵石数字未直接读出（可能已提前放入槽位），按按钮状态继续尝试")

            # 只在「计划要用蓝/绿露 且 与当前游戏已选材料不同」时才重开材料窗切换；其余情况直接沿用，不重开！
            want = plan[i - 1]
            need_switch = (want is not None and want != cur_applied)
            if need_switch:
                def _do_switch(_h, _d, w=want, ca=cur_applied):
                    if not self._open_nsl_modal(_h, _d):
                        return ca
                    return self._apply_nsl_in_open_modal(_h, _d, w, ["blue", "green"], ca)
                cur_applied = self._run_timed(f"第{i}次闭关：切换凝神露材料", _do_switch, hwnd, dry_run)
            else:
                nice_cur = self.NSL_CARDS[cur_applied][2] if cur_applied in self.NSL_CARDS else "当前已选材料"
                self.log("INFO", f"第 {i} 次沿用已选凝神露（{nice_cur}）或无露直接闭关，不重开材料窗")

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
            self._sleep(0.35, dry_run=dry_run, scale=False)

        self.log("INFO", f"闭关任务共完成 {done_sessions} 次闭关")
        self._run_timed("闭关：返回洞府主界面", self._finish_biguan_to_main, hwnd, dry_run)
        self.log("SUCCESS", "「洞府 · 闭关修炼（聚灵石与凝神露）」子任务结束，已回到洞府主界面")
        return True

    def _init_nsl_plan_once(self, hwnd, dry_run: bool, plan_unused: list, max_sessions: int) -> None:
        self._nsl_cur_applied = None
        self._nsl_plan = self._plan_ningshenlu_sequence({"purple": 0, "blue": 0, "green": 0}, max_sessions)
        if not self._open_nsl_modal(hwnd, dry_run):
            return
        im, cr = self._grab(hwnd)
        stocks, cur_sel = self._read_nsl_stocks_and_current(im, cr)
        cur_applied = cur_sel
        plan = self._plan_ningshenlu_sequence(stocks, max_sessions)
        cnt_p, cnt_b, cnt_g = plan.count("purple"), plan.count("blue"), plan.count("green")
        cnt_none = plan.count(None)
        self.log("INFO", f"凝神露库存统计：紫 {stocks['purple']}、蓝 {stocks['blue']}、绿 {stocks['green']}；"
                        f"计划 {max_sessions} 次分配：紫 {cnt_p} 次、蓝 {cnt_b} 次、绿 {cnt_g} 次、不额外选露 {cnt_none} 次（仅切换材料时重开窗口）")
        want0 = plan[0]
        cur_applied = self._apply_nsl_in_open_modal(hwnd, dry_run, want0, list(self.FIRST_ORDER), cur_applied)
        self._nsl_cur_applied = cur_applied
        self._nsl_plan = plan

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


class DailyLilianRunner(BiguanRunner):
    """洞府板块 · 每日历练任务（4 个指定前往任务 + 首格队列领奖励 + 发光宝箱一键开全部历练奖励）。"""

    LILIAN_CHEST_REF = ((766, 210), (848, 210), (930, 210), (1010, 210), (1092, 210))
    FIRST_CARD_BTN_REF = (665, 478)
    ZM_CHECKBOX_REF = (612, 851)
    ZM_DROPDOWN_REF = (781, 851)

    # ---------- 每日历练主页进出与滚动 ----------
    def _in_lilian_home(self, img, cr) -> bool:
        return "每日历练" in self._ocr_text_in(img, cr, (590, 8, 260, 60))

    def _enter_lilian_from_dongfu(self, hwnd, dry_run: bool) -> bool:
        if not self.ensure_dongfu_main(hwnd, dry_run, max_steps=10):
            self.log("WARN", "未能完全确认洞府主界面，仍尝试点击「历练」入口")
        for attempt in range(2):
            self._check_stop()
            im0, cr0 = self._grab(hwnd)
            if self._in_lilian_home(im0, cr0):
                return True
            items = self._ocr(im0, roi=self._scale_roi((440, 320, 480, 220), cr0))
            it = next((x for x in items if _compact(getattr(x, "text", "")) == "历练"), None) or next(
                (x for x in items if "历练" in _compact(getattr(x, "text", "")) and len(_compact(getattr(x, "text", ""))) <= 5), None
            )
            _, sy = self._sx_sy(cr0)
            if it is not None:
                self._click(it.center_x, it.center_y - int(round(39 * sy)), cr0, hwnd, dry_run, "洞府地图「历练」建筑入口")
            else:
                self._click_ref(580, 418, cr0, hwnd, dry_run, "洞府地图「历练」入口(参考坐标)")
            if self._poll_until(hwnd, self._in_lilian_home, timeout=3.5, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「每日历练」主页面")
                return True
            self.log("WARN", f"第 {attempt + 1} 次点击「历练」未确认进入每日历练页，重试")
        return False

    def _lilian_scroll(self, hwnd, dry_run: bool, delta_dir: str = "up") -> None:
        """列表向上滑（delta_dir='up' 显示下方被遮挡卡片）或向下拉回顶部（'down'）。用鼠标按住拖动实现。"""
        if dry_run:
            return
        im, cr = self._grab(hwnd)
        sx, sy = self._sx_sy(cr)
        act_checker = getattr(self.executor, "settings_auto_activate", None)
        if callable(act_checker) and act_checker(hwnd) and hwnd:
            self.executor.activate_fn(hwnd)
            try:
                fresh = self.executor.get_client_rect_fn(hwnd)
                if fresh is not None and not getattr(fresh, "is_minimized", False):
                    cr = fresh
            except Exception:
                pass
        # 页面很短：向上滑一次（约 330px 行程）即可把底部被遮挡的第 3 行卡片全部显示出来，无需多次反复滑
        if delta_dir == "up":
            p0, p1 = (860 * sx, 800 * sy), (860 * sx, 470 * sy)
        else:
            p0, p1 = (860 * sx, 470 * sy), (860 * sx, 800 * sy)
        mx = (p0[0] + p1[0]) / 2.0
        pts_client = [(p0[0], p0[1]), (mx, (p0[1] + p1[1]) / 2.0), (p1[0], p1[1])]
        pts_screen = [(int(cr.left) + int(x), int(cr.top) + int(y)) for x, y in pts_client]
        drag_fn = getattr(self.mouse, "drag_path", None)
        if callable(drag_fn):
            drag_fn(pts_screen, speed_px_s=2200.0)
        else:
            wfn = getattr(self.mouse, "scroll_lilian", None)
            if callable(wfn):
                wfn(1 if delta_dir == "up" else -1)
        self._lilian_is_scrolled = (delta_dir == "up")
        self._sleep(0.35, dry_run=dry_run, scale=False)

    def _lilian_scroll_to_top(self, hwnd, dry_run: bool) -> None:
        if getattr(self, "_lilian_is_scrolled", False):
            self._lilian_scroll(hwnd, dry_run, "down")
            self._lilian_is_scrolled = False

    def _find_card_info(self, hwnd, dry_run: bool, card_kw: str) -> tuple[str, int, int]:
        """在每日历练网格中找指定卡片下方的按钮（返回 ('领取'/'前往'/'已领取', bx, by)，找不到返回 ('', 0, 0)）。

        默认就在当前位置先查一次（无需先拉回顶部）；找不到按钮（底部第 3 行遮挡）只向上滑一次即可全部显示。
        """
        for attempt in range(2):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_reward_overlay(img, cr):
                self.close_reward_window_fast(hwnd, dry_run, context="找历练卡片前关奖励窗")
                continue
            items = self._ocr(img, roi=self._scale_roi((590, 300, 540, 575), cr))
            lbl = None
            for it in items:
                t = _compact(getattr(it, "text", ""))
                if t == card_kw:
                    lbl = it
                    break
            if lbl is None:
                for it in items:
                    t = _compact(getattr(it, "text", ""))
                    if card_kw in t and len(t) <= len(card_kw) + 2:
                        lbl = it
                        break
            if lbl is not None:
                sx, sy = self._sx_sy(cr)
                lx, ly = int(lbl.center_x), int(lbl.center_y)
                btn_exp_y = ly + int(round(83 * sy))
                btns = []
                for it in items:
                    t = _compact(getattr(it, "text", ""))
                    if t in ("领取", "前往", "已领取"):
                        if abs(it.center_x - lx) <= 70 * sx and abs(it.center_y - btn_exp_y) <= 28 * sy:
                            btns.append(it)
                if btns:
                    b = min(btns, key=lambda x: abs(x.center_y - btn_exp_y))
                    bt = _compact(b.text)
                    if int(b.center_y) <= int(855 * sy):
                        return bt, int(b.center_x), int(b.center_y)
            # 目标在下方被遮挡 → 只向上滑一次把下方卡片全部显示出来（不多滑、不反复滑）
            if attempt < 1:
                self.log("INFO", f"「{card_kw}」卡片当前在下方遮挡区，向上滑动一次显示下方任务…")
                self._lilian_scroll(hwnd, dry_run, "up")
        return "", 0, 0

    def _return_to_lilian(self, hwnd, dry_run: bool) -> bool:
        for _ in range(4):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._in_lilian_home(img, cr):
                return True
            if self._is_reward_overlay(img, cr):
                self.close_reward_window_fast(hwnd, dry_run, context="返回历练前关奖励窗")
                continue
            self._click_fast(int(640 * cr.width / REF_W), int(922 * cr.height / REF_H), cr, hwnd, dry_run, "点左下返回箭头回每日历练", post_sleep=0.3)
            if self._poll_until(hwnd, self._in_lilian_home, timeout=2.0, dry_run=dry_run, interval=0.25):
                return True
            # 某些面板需要点弹窗外空白才关闭（宗门修葺提示）
            self._click_fast(int(35 * cr.width / REF_W), int(300 * cr.height / REF_H), cr, hwnd, dry_run, "点弹窗外空白尝试回每日历练", post_sleep=0.25)
            if self._poll_until(hwnd, self._in_lilian_home, timeout=1.8, dry_run=dry_run, interval=0.25):
                return True
        return self._enter_lilian_from_dongfu(hwnd, dry_run)

    # ---------- 子任务 1：宗门修葺 ----------
    def _is_xiushan_page(self, img, cr) -> bool:
        if self._in_lilian_home(img, cr):
            return False
        t = self._ocr_text_in(img, cr, (700, 745, 340, 110))
        return ("修葺" in t) or ("免费修葺" in t and "次数" in t)

    def _find_confirm_ok_pos(self, img, cr) -> tuple[int, int] | None:
        """通用确认/告示弹窗右侧金色确定按钮定位（绝不点左侧取消，也不点右上不再提醒）。"""
        mc = self._find_confirm_btn(img, cr)
        if mc is not None:
            return int(mc.center[0]), int(mc.center[1])
        items = self._ocr(img, roi=self._scale_roi((820, 480, 290, 220), cr))
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if t in ("确定", "确认") and self._btn_is_enabled_color(img, int(it.center_x), int(it.center_y)):
                return int(it.center_x), int(it.center_y)
        return None

    def _read_xiushan_rem(self, img, cr) -> tuple[int, int] | None:
        """读取修葺按钮下方 `今日剩余次数：R/T`（实机位置 (862,832)，如 9/10），返回 (剩余 R, 上限 T)。"""
        txt = self._ocr_text_in(img, cr, (680, 808, 370, 52))
        m = re.search(r"(\d+)\s*/\s*(\d+)", txt)
        if m:
            r, t = int(m.group(1)), int(m.group(2))
            if 0 <= r <= 99 and 0 < t <= 99:
                return r, t
        return None

    def _exec_xiushan_on_page(self, hwnd, dry_run: bool, xiushan_count: int, scope_label: str = "宗门修葺") -> int:
        """在已打开的宗门修葺页面上按【今日目标总次数】执行补修（每日历练与宗门大任务共用同一规则）。

        用户规则：先看「今日剩余次数 R/T」算今日已修次数 done = T - R。
        例如用户已手动修 1 次显示 9/10，设定修葺次数为 3 → 还需补修 3 - 1 = 2 次（修到 7/10 即停）；
        若设定次数 ≤ 今日已修次数或设定为 0 → 一次修葺都不点。
        """
        target = max(0, min(10, int(xiushan_count)))
        rem0 = None
        for _ in range(3):
            im0, cr0 = self._grab(hwnd)
            rem0 = self._read_xiushan_rem(im0, cr0)
            if rem0 is not None:
                break
            self._sleep(0.3, dry_run=dry_run, scale=False)

        if target == 0:
            self.log("INFO", f"{scope_label}：修葺次数设为 0，仅查看不修葺")
            return 0
        if rem0 is not None:
            r0, t0 = rem0
            done_today = max(0, t0 - r0)
            need = max(0, target - done_today)
            self.log("INFO", f"{scope_label}：今日剩余 {r0}/{t0}（已修 {done_today} 次），设定今日目标 {target} 次 → 本次还需补修 {need} 次")
            if need == 0:
                self.log("INFO", f"{scope_label}：今日已修 {done_today} 次已达到设定目标 {target} 次，不再额外消耗资源修葺")
                return 0
        else:
            need = target
            self.log("WARN", f"{scope_label}：未读出今日剩余次数文本，按最多 {need} 次上限保守执行并在每轮前复查")

        done_rep = 0
        for k in range(1, need + 1):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if not self._is_xiushan_page(img, cr):
                self.log("WARN", f"{scope_label}：修葺面板已离开，停止继续修葺")
                break
            cur_rem = self._read_xiushan_rem(img, cr)
            prev_r = None
            if cur_rem is not None:
                prev_r, cur_t = cur_rem
                cur_done = max(0, cur_t - prev_r)
                if prev_r <= 0:
                    self.log("INFO", f"{scope_label}：今日剩余修葺次数已为 0/ {cur_t}，停止修葺")
                    break
                if cur_done >= target:
                    self.log("INFO", f"{scope_label}：复查今日已修 {cur_done} 次已达到目标 {target} 次，提前结束不再多修")
                    break

            items = self._ocr(img, roi=self._scale_roi((740, 750, 250, 66), cr))
            b_it = next((x for x in items if _compact(getattr(x, "text", "")) in ("免费修葺", "修葺")), None)
            btn_cx, btn_cy = (int(b_it.center_x), int(b_it.center_y)) if b_it is not None else self._ref_to_client(861, 793, cr)
            is_free = b_it is not None and "免费" in _compact(b_it.text)
            self._click_fast(btn_cx, btn_cy, cr, hwnd, dry_run, f"{scope_label}「{'免费修葺' if is_free else '修葺'}」按钮(本次第 {k}/{need} 次补修)", post_sleep=0.2)
            # 免费修葺无弹窗；付费修葺弹仙玉确认窗 → 点金色「确定」，绝不碰右上「今日不再提醒」圆圈
            has_cfm = self._poll_until(hwnd, lambda im, c: self._find_confirm_ok_pos(im, c) is not None, timeout=1.3, dry_run=dry_run, interval=0.18)
            if has_cfm:
                im_c, cr_c = self._grab(hwnd)
                cpos = self._find_confirm_ok_pos(im_c, cr_c)
                if cpos is not None:
                    self._click_fast(cpos[0], cpos[1], cr_c, hwnd, dry_run, "宗门修葺待确认窗金色「确定」", post_sleep=0.2)
                    self._poll_until(hwnd, lambda im, c: self._find_confirm_ok_pos(im, c) is None, timeout=1.8, dry_run=dry_run, interval=0.18)

            # 闭环核对剩余次数是否减少（减少才算本次修葺生效；若未变化最多宽限一轮，防无响应狂点）
            def _rem_dropped(im, c, _prev=prev_r):
                rr = self._read_xiushan_rem(im, c)
                return rr is not None and _prev is not None and rr[0] < _prev

            decreased = self._poll_until(hwnd, _rem_dropped, timeout=1.5, dry_run=dry_run, interval=0.2) if prev_r is not None else True
            done_rep += 1
            if prev_r is not None and not decreased:
                self.log("WARN", f"{scope_label}：第 {k} 次点击后剩余次数未减少（仍 {prev_r}），为防连续扣费异常立即停止本次修葺")
                break

        self.log("INFO", f"{scope_label}：本次实际补修 {done_rep} 次完成")
        return done_rep

    def run_xiushan_flow(self, hwnd, dry_run: bool, xiushan_count: int) -> None:
        self.log("INFO", f"—— 每日历练 · 宗门修葺（今日目标修葺次数 {xiushan_count}，0 次仅查看） ——")
        status, bx, by = self._find_card_info(hwnd, dry_run, "宗门修葺")
        if status != "前往":
            self.log("INFO", f"「宗门修葺」卡片当前按钮为「{status or '未识别'}」，无需点前往，交由后续统一领奖")
            return
        self._click_fast(bx, by, cr0 := self._last_cr, hwnd, dry_run, "宗门修葺卡片「前往」按钮", post_sleep=0.3)
        if not self._poll_until(hwnd, self._is_xiushan_page, timeout=3.5, dry_run=dry_run, interval=0.25):
            self.log("WARN", "点击宗门修葺「前往」后未确认进入宗门修葺页，回每日历练继续下一项")
            self._return_to_lilian(hwnd, dry_run)
            return

        self._exec_xiushan_on_page(hwnd, dry_run, xiushan_count, scope_label="每日历练·修葺")

        # 关闭修葺面板回到每日历练（点左下返回箭头优先，失败点弹窗外安全空白）
        for _ in range(3):
            self._check_stop()
            im1, cr1 = self._grab(hwnd)
            if self._in_lilian_home(im1, cr1):
                break
            self._click_fast(int(640 * cr1.width / REF_W), int(922 * cr1.height / REF_H), cr1, hwnd, dry_run, "宗门修葺左下返回回每日历练", post_sleep=0.3)
            if self._poll_until(hwnd, self._in_lilian_home, timeout=2.0, dry_run=dry_run, interval=0.25):
                break
            self._click_fast(int(35 * cr1.width / REF_W), int(300 * cr1.height / REF_H), cr1, hwnd, dry_run, "点修葺面板外空白关闭", post_sleep=0.25)
            self._poll_until(hwnd, self._in_lilian_home, timeout=2.0, dry_run=dry_run, interval=0.25)
        self._return_to_lilian(hwnd, dry_run)

    # ---------- 子任务 2：心法感悟 ----------
    def _is_xinfa_page(self, img, cr) -> bool:
        if self._in_lilian_home(img, cr):
            return False
        t = self._ocr_text_in(img, cr, (600, 730, 500, 100))
        return "感悟一次" in t or ("心法感悟" in self._ocr_text_in(img, cr, (590, 8, 230, 60)) and "感悟十次" in t)

    def _find_xinfa_orbs(self, img, cr) -> list[tuple[int, int]]:
        sx, sy = self._sx_sy(cr)
        # 在角色头顶灵气球固定空域（y 145..262）霍夫圆检测
        x1, y1, w, h = int(620 * sx), int(145 * sy), int(480 * sx), int(117 * sy)
        roi_img = img[max(0, y1):min(img.shape[0], y1 + h), max(0, x1):min(img.shape[1], x1 + w)]
        pts: list[tuple[int, int]] = []
        if roi_img.size > 0 and roi_img.shape[0] > 20 and roi_img.shape[1] > 50:
            gray = cv2.cvtColor(roi_img, cv2.COLOR_BGR2GRAY)
            blur = cv2.GaussianBlur(gray, (5, 5), 1.2)
            cs = cv2.HoughCircles(blur, cv2.HOUGH_GRADIENT, dp=1.2, minDist=int(90 * min(sx, sy)), param1=60, param2=26, minRadius=int(32 * sx), maxRadius=int(55 * sx))
            if cs is not None:
                for x, y, r in cs[0]:
                    pts.append((int(x1 + x), int(y1 + y)))
        # 球内下方数字标签 OCR 兜底（点数字也落在球体内）
        o_items = self._ocr(img, roi=self._scale_roi((620, 180, 480, 115), cr))
        for it in o_items:
            t = _compact(getattr(it, "text", ""))
            if re.fullmatch(r"\d{1,4}", t):
                gx, gy = int(it.center_x), int(it.center_y) - int(30 * sy)
                if not any(abs(gx - px) < 42 and abs(gy - py) < 42 for px, py in pts):
                    pts.append((gx, int(it.center_y)))
        return pts

    def run_xinfa_flow(self, hwnd, dry_run: bool) -> None:
        self.log("INFO", "—— 每日历练 · 心法感悟（消耗 1 灵泉果感悟一次并收灵气球） ——")
        status, bx, by = self._find_card_info(hwnd, dry_run, "心法感悟")
        if status != "前往":
            self.log("INFO", f"「心法感悟」卡片当前按钮为「{status or '未识别'}」，不进入感悟（已完成或已有领取）")
            return
        im0, cr0 = self._grab(hwnd)
        self._click_fast(bx, by, cr0, hwnd, dry_run, "心法感悟卡片「前往」按钮", post_sleep=0.3)
        if not self._poll_until(hwnd, self._is_xinfa_page, timeout=3.5, dry_run=dry_run, interval=0.25):
            self.log("WARN", "未确认进入心法感悟主页，返回每日历练继续下一项")
            self._return_to_lilian(hwnd, dry_run)
            return

        im1, cr1 = self._grab(hwnd)
        cnt_txt = self._ocr_text_in(im1, cr1, (640, 720, 195, 45))
        m = re.search(r"(\d+)\s*/\s*(\d+)", cnt_txt)
        have = int(m.group(1)) if m else None
        cost = int(m.group(2)) if m else 1
        if have is not None and have < max(1, cost):
            self.log("WARN", f"灵泉果数量不足（当前读数 {cnt_txt}），跳过本次心法感悟并返回每日历练")
            self._return_to_lilian(hwnd, dry_run)
            return
        self.log("INFO", f"灵泉果读数「{cnt_txt or '未直接读出，默认尝试一次'}」，点击左下「感悟一次」")
        items = self._ocr(im1, roi=self._scale_roi((620, 750, 230, 70), cr1))
        b_it = next((x for x in items if "感悟一次" in _compact(getattr(x, "text", ""))), None)
        px, py = (int(b_it.center_x), int(b_it.center_y)) if b_it is not None else self._ref_to_client(722, 786, cr1)
        self._click(px, py, cr1, hwnd, dry_run, "左下蓝色「感悟一次」按钮")

        # 等灵气球弹出并点击全部灵气球（本页球无需点空白关窗）
        self._poll_until(hwnd, lambda im, c: len(self._find_xinfa_orbs(im, c)) > 0, timeout=4.0, dry_run=dry_run, interval=0.25)
        for rnd in range(1, 7):
            self._check_stop()
            im_o, cr_o = self._grab(hwnd)
            pts = self._find_xinfa_orbs(im_o, cr_o)
            if not pts:
                self.log("SUCCESS", f"心法感悟灵气球已全部收集（第 {rnd - 1} 轮收完）")
                break
            self.log("INFO", f"心法感悟第 {rnd} 轮：点击 {len(pts)} 个感悟灵气球…")
            for ox, oy in pts:
                self._fast_sweep_click(ox, oy, cr_o, hwnd)
                self._sleep(0.12, dry_run=dry_run, scale=False)
            self._sleep(0.35, dry_run=dry_run, scale=False)
        self._return_to_lilian(hwnd, dry_run)

    # ---------- 子任务 3：论剑台挑战 ----------
    def _is_lunjian_page(self, img, cr) -> bool:
        if self._in_lilian_home(img, cr):
            return False
        t = self._ocr_text_in(img, cr, (740, 790, 240, 95))
        return "寻找对手" in t or "免费挑战次数" in t

    def _is_lunjian_battle_end(self, img, cr) -> bool:
        if self._is_lunjian_page(img, cr):
            return False
        btxt = self._ocr_text_in(img, cr, (660, 830, 410, 75))
        if "返回论剑大会" in btxt:
            return True
        htxt = self._ocr_text_in(img, cr, (660, 905, 410, 60))
        return "点击空白" in htxt and ("获得奖励" in self._ocr_text_in(img, cr, (660, 610, 380, 60)) or "论剑积分" in self._ocr_text_in(img, cr, (640, 520, 460, 80)))

    def run_lunjian_flow(self, hwnd, dry_run: bool) -> None:
        self.log("INFO", "—— 每日历练 · 论剑台挑战（最多 1 场免费挑战，点挑战后直接点底部洞府速回历练） ——")
        status, bx, by = self._find_card_info(hwnd, dry_run, "论剑台挑战")
        if status != "前往":
            self.log("INFO", f"「论剑台挑战」卡片当前按钮为「{status or '未识别'}」，跳过挑战")
            return
        im0, cr0 = self._grab(hwnd)
        self._click_fast(bx, by, cr0, hwnd, dry_run, "论剑台挑战卡片「前往」按钮", post_sleep=0.3)
        self._poll_until(hwnd, self._is_lunjian_page, timeout=4.5, dry_run=dry_run, interval=0.3)

        # 可能弹出公告弹窗：只点弹窗外安全空白 (35,300) 关闭，不碰勾选框
        for _ in range(4):
            self._check_stop()
            im_a, cr_a = self._grab(hwnd)
            if self._is_reward_overlay(im_a, cr_a):
                self.close_reward_window_fast(hwnd, dry_run, context="论剑台进入奖励窗")
                continue
            is_mod, _sig = self._announcement_modal_info(im_a, cr_a)
            if not is_mod:
                break
            sx, sy = self._sx_sy(cr_a)
            self.log("INFO", "论剑台弹出了公告弹窗，点左外侧安全空白关闭…")
            self._click_fast(int(35 * sx), int(300 * sy), cr_a, hwnd, dry_run, "关闭论剑台公告安全空白", post_sleep=0.3)
            self._sleep(0.4, dry_run=dry_run, scale=False)

        im1, cr1 = self._grab(hwnd)
        if not self._is_lunjian_page(im1, cr1):
            # 若刚进的是对手选择或其他页，先关闭返回论剑台主页尝试
            self.log("WARN", "当前未识别到论剑台主页「寻找对手」按钮，尝试安全恢复后回每日历练")
            self._return_to_lilian(hwnd, dry_run)
            return

        cnt_txt = self._ocr_text_in(im1, cr1, (700, 765, 320, 50))
        m = re.search(r"免费挑战次数[:：]?\s*(\d+)", cnt_txt)
        free_left = int(m.group(1)) if m else None
        if free_left is not None and free_left <= 0:
            self.log("INFO", "论剑台免费挑战次数已为 0，跳过挑战并回每日历练")
            self._enter_lilian_from_dongfu(hwnd, dry_run)
            return

        # 点击「寻找对手」→ 在三个对手框中选第一个「挑战」按钮
        items = self._ocr(im1, roi=self._scale_roi((740, 795, 240, 85), cr1))
        it_s = next((x for x in items if "寻找对手" in _compact(getattr(x, "text", ""))), None)
        sx_c, sy_c = (it_s.center_x, it_s.center_y) if it_s is not None else self._ref_to_client(861, 836, cr1)
        self._click(sx_c, sy_c, cr1, hwnd, dry_run, "论剑台「寻找对手」蓝色按钮")

        def _opp_open(im, c):
            return bool(self._ocr(im, roi=self._scale_roi((950, 300, 170, 540), c))) and (
                "选择对手" in self._ocr_text_in(im, c, (650, 95, 260, 65))
                or any("挑战" in _compact(getattr(x, "text", "")) for x in self._ocr(im, roi=self._scale_roi((950, 300, 170, 540), c)))
            )

        if self._poll_until(hwnd, _opp_open, timeout=3.5, dry_run=dry_run, interval=0.25):
            im_o, cr_o = self._grab(hwnd)
            opts = [x for x in self._ocr(im_o, roi=self._scale_roi((950, 300, 170, 540), cr_o)) if "挑战" in _compact(getattr(x, "text", ""))]
            if opts:
                top = min(opts, key=lambda x: x.center_y)
                self._click(top.center_x, top.center_y, cr_o, hwnd, dry_run, "对手选择框第一个「挑战」按钮")
            else:
                self._click_ref(1024, 372, cr_o, hwnd, dry_run, "第一个对手「挑战」(参考坐标)")
        else:
            self.log("WARN", "未弹出对手选择框，尝试回洞府再进每日历练")
            self._enter_lilian_from_dongfu(hwnd, dry_run)
            return

        # 用户新规则：点挑战后不必等战斗动画结束与结算窗，直接点击底部「洞府」按钮回洞府主页，再回每日历练做后续操作
        self._sleep(0.8, dry_run=dry_run, scale=False)
        back_ok = False
        for _try in range(5):
            self._check_stop()
            im_b, cr_b = self._grab(hwnd)
            # 若因设备极快已弹出结算窗遮挡底栏，先点左下返回位关掉再点底部洞府
            if self._is_lunjian_battle_end(im_b, cr_b) or self._is_reward_overlay(im_b, cr_b):
                self.close_reward_window_fast(hwnd, dry_run, context="论剑台结算窗(速回兜底)")
                self._sleep(0.4, dry_run=dry_run, scale=False)
                continue
            sx_b, sy_b = self._sx_sy(cr_b)
            its_bot = self._ocr(im_b, roi=self._scale_roi((760, 885, 200, 75), cr_b))
            it_df = next(
                (x for x in its_bot if "洞府" in _compact(getattr(x, "text", "")) and len(_compact(getattr(x, "text", ""))) <= 4),
                None,
            )
            if it_df is not None:
                self._click_fast(int(it_df.center_x), int(it_df.center_y - 6 * sy_b), cr_b, hwnd, dry_run,
                                 "挑战后直接点底部「洞府」按钮回洞府", post_sleep=0.2)
            else:
                bx_r, by_r = self._ref_to_client(852, 914, cr_b)
                self._click_fast(bx_r, by_r, cr_b, hwnd, dry_run, "挑战后点底部「洞府」参考位置回洞府(852,914)", post_sleep=0.2)
            if self._poll_until(hwnd, self._is_dongfu_main, timeout=2.0, dry_run=dry_run, interval=0.25):
                back_ok = True
                break
            self._sleep(0.4, dry_run=dry_run, scale=False)

        if not back_ok:
            self.log("WARN", "论剑挑战后点底部洞府暂未确认回到洞府主页，交由统一恢复链路回洞府")
            self.ensure_dongfu_main(hwnd, dry_run, max_steps=8)

        # 从洞府进入每日历练主页进行接下来的操作
        self._run_timed("论剑台速回：洞府→历练回每日历练", self._enter_lilian_from_dongfu, hwnd, dry_run)

    # ---------- 子任务 4：宗门任务 ----------
    def _is_zm_task_page(self, img, cr) -> bool:
        return "宗门任务" in self._ocr_text_in(img, cr, (590, 8, 260, 60)) and not self._in_lilian_home(img, cr)

    def _zm_auto_checked(self, img, cr) -> bool:
        sx, sy = self._sx_sy(cr)
        cx, cy = int(self.ZM_CHECKBOX_REF[0] * sx), int(self.ZM_CHECKBOX_REF[1] * sy)
        r = max(4, int(10 * min(sx, sy)))
        patch = img[max(0, cy - r):min(img.shape[0], cy + r), max(0, cx - r):min(img.shape[1], cx + r)]
        if patch.size == 0:
            return True
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        return int((cv2.inRange(hsv, (55, 80, 50), (105, 255, 255)) > 0).sum()) >= 30

    def _setup_zm_auto_and_filter(self, hwnd, dry_run: bool) -> None:
        # 1) 左下「自动接取」未勾选才勾选（绿勾已存在绝不重复点防止反选）
        img, cr = self._grab(hwnd)
        sx, sy = self._sx_sy(cr)
        if self._zm_auto_checked(img, cr):
            self.log("INFO", "宗门任务左下「自动接取」已是勾选状态")
        else:
            self._click_fast(int(self.ZM_CHECKBOX_REF[0] * sx), int(self.ZM_CHECKBOX_REF[1] * sy), cr, hwnd, dry_run, "宗门任务左下「自动接取」勾选框", post_sleep=0.25)
            im_c, cr_c = self._grab(hwnd)
            self.log("INFO" if self._zm_auto_checked(im_c, cr_c) else "WARN", "已点击「自动接取」并验证勾选状态")

        # 2) 条件筛选下拉：点展开 → 选第 2 个条件（紫及紫以上）→ 若列表未自动收起再点下拉按钮收起
        im_d, cr_d = self._grab(hwnd)
        self._click_fast(int(self.ZM_DROPDOWN_REF[0] * cr_d.width / REF_W), int(self.ZM_DROPDOWN_REF[1] * cr_d.height / REF_H), cr_d, hwnd, dry_run, "筛选条件下拉按钮（展开列表）", post_sleep=0.25)

        def _list_open(im, c):
            t = self._ocr_text_in(im, c, (700, 630, 200, 200))
            return ("以上" in t and ("蓝" in t or "橙" in t or "红" in t))

        if self._poll_until(hwnd, _list_open, timeout=2.5, dry_run=dry_run, interval=0.2):
            im_o, cr_o = self._grab(hwnd)
            opts = []
            for it in self._ocr(im_o, roi=self._scale_roi((700, 630, 200, 200), cr_o)):
                t = _compact(getattr(it, "text", ""))
                if "以上" in t and int(it.center_y) < int(838 * cr_o.height / REF_H):
                    opts.append((int(it.center_y), int(it.center_x), t))
            opts.sort(key=lambda x: x[0])
            target = opts[1] if len(opts) >= 2 else next((o for o in opts if "紫" in o[2]), (None, None, None))
            if target[0] is not None:
                self._click_fast(target[1], target[0], cr_o, hwnd, dry_run, f"筛选列表第 2 项「{target[2]}」(第2档紫及紫以上)", post_sleep=0.2)
            im_n, cr_n = self._grab(hwnd)
            if _list_open(im_n, cr_n):
                # 列表还开着：按用户提示再点下面的下拉按钮关闭列表
                self._click_fast(int(self.ZM_DROPDOWN_REF[0] * cr_n.width / REF_W), int(self.ZM_DROPDOWN_REF[1] * cr_n.height / REF_H), cr_n, hwnd, dry_run, "收起筛选条件下拉列表", post_sleep=0.2)
        else:
            self.log("WARN", "点击筛选下拉后未识别到选项列表（可能原本已打开或位置偏移），按原状态继续")

    def _claim_zm_completed_first(self, hwnd, dry_run: bool) -> None:
        # 先点右下黄色圆「一键领取」收所有已完成任务；无圆钮则点行内黄色「领取」
        for _ in range(6):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if not self._is_zm_task_page(img, cr):
                break
            circle_items = self._ocr(img, roi=self._scale_roi((995, 660, 130, 120), cr))
            if any("一键" in _compact(getattr(x, "text", "")) for x in circle_items) or any("一键领取" in _compact(getattr(x, "text", "")) for x in self._ocr(img, roi=self._scale_roi((980, 130, 130, 660), cr))):
                cx, cy = self._ref_to_client(1058, 733, cr)
                self._click_fast(cx, cy, cr, hwnd, dry_run, "宗门任务右下黄色「一键领取」圆钮", post_sleep=0.25)
                self._poll_until(hwnd, self._is_reward_overlay, timeout=2.2, dry_run=dry_run, interval=0.2)
                self.close_reward_window_fast(hwnd, dry_run, context="宗门任务一键领取")
                continue
            row_items = [x for x in self._ocr(img, roi=self._scale_roi((980, 125, 125, 650), cr)) if _compact(getattr(x, "text", "")) == "领取" and self._btn_is_enabled_color(img, int(x.center_x), int(x.center_y))]
            if row_items:
                top = min(row_items, key=lambda x: x.center_y)
                self._click_fast(top.center_x, top.center_y, cr, hwnd, dry_run, "宗门任务行内「领取」按钮", post_sleep=0.2)
                self._poll_until(hwnd, self._is_reward_overlay, timeout=2.0, dry_run=dry_run, interval=0.2)
                self.close_reward_window_fast(hwnd, dry_run, context="宗门任务行内领取")
                continue
            break

    def run_zm_task_flow(self, hwnd, dry_run: bool, refresh_count: int) -> None:
        refresh_count = max(0, min(10, int(refresh_count)))
        self.log("INFO", f"—— 每日历练 · 宗门任务（刷新次数设定 {refresh_count}，刷完补接剩余任务至 5 槽满） ——")
        status, bx, by = self._find_card_info(hwnd, dry_run, "宗门任务")
        if status != "前往":
            self.log("INFO", f"「宗门任务」卡片当前按钮为「{status or '未识别'}」，跳过宗门任务进入（交由统一领奖）")
            return
        im0, cr0 = self._grab(hwnd)
        self._click_fast(bx, by, cr0, hwnd, dry_run, "宗门任务卡片「前往」按钮", post_sleep=0.3)
        if not self._poll_until(hwnd, self._is_zm_task_page, timeout=4.0, dry_run=dry_run, interval=0.25):
            self.log("WARN", "未确认进入宗门任务主界面，返回每日历练继续下一项")
            self._return_to_lilian(hwnd, dry_run)
            return

        self._exec_zm_task_on_page(hwnd, dry_run, refresh_count)
        # 点返回回到每日历练主页（宗门任务规则是直接回历练主页）
        self._return_to_lilian(hwnd, dry_run)

    def _zm_row_quality(self, img, cr, btn_cy: int) -> str:
        """按宗门任务行左侧丝带纯底色 HSV 判别品质：橙/黄/紫/蓝/绿。

        实测参考图丝带色带（ref x≈603~614，无图标纯底色区）：
        橙 H≈4(S≈99,V≈235)、黄 H≈22(S≈117)、紫 H≈141(S≈69)、蓝 H≈109(S≈70)、绿 H≈84(S≈79)。
        """
        sx, sy = self._sx_sy(cr)
        x1, x2 = int(round(602 * sx)), int(round(617 * sx))
        y1 = max(0, int(round(btn_cy - 20 * sy)))
        y2 = min(img.shape[0], int(round(btn_cy + 20 * sy)))
        patch = img[y1:y2, max(0, x1):min(img.shape[1], x2)]
        if patch.size == 0:
            return "unknown"
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        h = float(np.median(hsv[:, :, 0]))
        s = float(np.median(hsv[:, :, 1]))
        v = float(np.median(hsv[:, :, 2]))
        if s < 38 or v < 110:
            return "unknown"  # 灰底或模拟器无底色的区域不误判为高品质任务
        if 126 <= h <= 158:
            return "purple"
        if 15 <= h <= 34:
            return "yellow"
        if h < 15 or h >= 165:
            return "orange"  # 橙/橙红（红色系同样在紫之上）
        if 98 <= h <= 124:
            return "blue"
        if 60 <= h < 98:
            return "green"
        return "unknown"

    def _accept_initial_purple_zm_tasks(self, hwnd, dry_run: bool) -> int:
        """一键领取后、设置筛选与刷新之前：先查看初始 5 个宗门任务，把紫及紫以上（紫/黄/橙/红）的「接取」先接取。

        每个初始槽位最多只点一次，绝不误点蓝/绿任务，也不因点击后补出新的任务而无限接下去。
        """
        img, cr = self._grab(hwnd)
        items = self._ocr(img, roi=self._scale_roi((965, 125, 150, 650), cr))
        jies = []
        for it in items:
            t = _compact(getattr(it, "text", ""))
            if "接取" in t and len(t) <= 4 and self._btn_is_enabled_color(img, int(it.center_x), int(it.center_y)):
                if not any(abs(int(it.center_y) - y0) < 28 for _x0, y0 in jies):
                    jies.append((int(it.center_x), int(it.center_y)))
        jies.sort(key=lambda p: p[1])
        if not jies:
            self.log("INFO", "宗门初始 5 槽当前没有可点的「接取」任务（可能全部已在挂机/已完成）")
            return 0

        quality_map = {"purple": "紫", "yellow": "黄", "orange": "橙", "blue": "蓝", "green": "绿", "unknown": "未知"}
        plan = []
        summary = []
        for bx, by in jies:
            q = self._zm_row_quality(img, cr, by)
            summary.append(quality_map.get(q, q))
            if q in ("purple", "yellow", "orange"):
                plan.append((bx, by, quality_map.get(q, q)))
        self.log("INFO", f"宗门初始 {len(jies)} 个可接任务丝带品质从左到右/上到下为：[{', '.join(summary)}]，其中紫及以上 {len(plan)} 个先手动接取")

        accepted = 0
        for bx, by, qname in plan:
            self._check_stop()
            im2, cr2 = self._grab(hwnd)
            if not self._is_zm_task_page(im2, cr2):
                break
            # 确认该初始行位置仍是可点的「接取」按钮才点（防位置已变空或已被自动接走）
            its2 = self._ocr(im2, roi=self._scale_roi((965, 125, 150, 650), cr2))
            cur = next(
                (x for x in its2
                 if abs(int(x.center_y) - by) < 28 and abs(int(x.center_x) - bx) < 40
                 and "接取" in _compact(getattr(x, "text", "")) and len(_compact(getattr(x, "text", ""))) <= 4
                 and self._btn_is_enabled_color(im2, int(x.center_x), int(x.center_y))),
                None,
            )
            if cur is None:
                continue
            self._click_fast(int(cur.center_x), int(cur.center_y), cr2, hwnd, dry_run,
                             f"初始高品质宗门任务「接取」（{qname}色丝带，刷新前先接取）", post_sleep=0.25)
            accepted += 1
        if accepted:
            self.log("SUCCESS", f"刷新前已优先接取 {accepted} 个初始紫及以上（紫/黄/橙）宗门任务，避免被刷新刷掉")
        return accepted

    def _exec_zm_task_on_page(self, hwnd, dry_run: bool, refresh_count: int) -> None:
        """在已打开的宗门任务主界面上执行共享逻辑（每日历练与宗门大任务完全一致）。"""
        refresh_count = max(0, min(10, int(refresh_count)))
        # 用户新规则顺序：先一键领取已完成 → 看初始 5 槽把紫及以上先接取 → 再设自动接取与紫及以上筛选 → 再刷新
        self._claim_zm_completed_first(hwnd, dry_run)
        self._accept_initial_purple_zm_tasks(hwnd, dry_run)
        self._setup_zm_auto_and_filter(hwnd, dry_run)

        # 按设定次数刷新（第 1 次免费无确认窗，第 2 次起若有资源确认窗点金色确定；自动接取会接走紫及以上）
        for k in range(1, refresh_count + 1):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if not self._is_zm_task_page(img, cr):
                break
            items = self._ocr(img, roi=self._scale_roi((950, 815, 190, 65), cr))
            b_it = next((x for x in items if "刷新" in _compact(getattr(x, "text", ""))), None)
            if b_it is None:
                self.log("INFO", f"右下角未识别到「刷新」按钮（5 槽已满或不可刷新），在第 {k} 次前结束刷新")
                break
            free_label = self._ocr_text_in(img, cr, (950, 795, 190, 38))
            expect_free = ("免费" in free_label) or (k == 1)
            self._click_fast(int(b_it.center_x), int(b_it.center_y), cr, hwnd, dry_run, f"宗门任务「{b_it.text}」刷新按钮(第 {k} 次)", post_sleep=0.25)
            timeout_cf = 1.0 if expect_free else 2.2
            has_cf = self._poll_until(hwnd, lambda im, c: self._find_confirm_ok_pos(im, c) is not None, timeout=timeout_cf, dry_run=dry_run, interval=0.2)
            if has_cf:
                im_c, cr_c = self._grab(hwnd)
                cp = self._find_confirm_ok_pos(im_c, cr_c)
                if cp is not None:
                    self._click_fast(cp[0], cp[1], cr_c, hwnd, dry_run, "宗门任务刷新资源确认「确定」", post_sleep=0.2)
                    self._poll_until(hwnd, lambda im, c: self._find_confirm_ok_pos(im, c) is None, timeout=1.6, dry_run=dry_run, interval=0.2)
            # 给自动接取留出结算时间
            self._sleep(0.4, dry_run=dry_run, scale=False)

        # 刷新结束后：只要还有没被接取的「接取」按钮，不论品质都把它接取，直到 5 个槽位全部进入挂机
        accepted = 0
        for _ in range(18):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if not self._is_zm_task_page(img, cr):
                break
            items = self._ocr(img, roi=self._scale_roi((965, 125, 150, 650), cr))
            jies = []
            for it in items:
                t = _compact(getattr(it, "text", ""))
                if "接取" in t and len(t) <= 4 and self._btn_is_enabled_color(img, int(it.center_x), int(it.center_y)):
                    jies.append((int(it.center_y), int(it.center_x)))
            if not jies:
                self.log("INFO", f"宗门任务 5 个槽位已全部接取进入挂机状态（本次手动补接 {accepted} 次）")
                break
            jies.sort(key=lambda p: p[0])
            self._click_fast(jies[0][1], jies[0][0], cr, hwnd, dry_run, "补接剩余宗门任务「接取」按钮", post_sleep=0.25)
            accepted += 1
        self._sleep(0.3, dry_run=dry_run, scale=False)

    # ---------- 第 5 步：队列领取已完成任务 + 点亮宝箱开全部历练奖励 ----------
    def _is_gold_lq_at(self, img, cx: int, cy: int) -> bool:
        """零 OCR 纯像素校验 `(cx,cy)` 是否为黄色可领「领取」按钮（金色 R-B>28；蓝色「前往」与灰色「已领取」一律 False，绝不误点前往）。"""
        patch = img[max(0, cy - 10):min(img.shape[0], cy + 10), max(0, cx - 26):min(img.shape[1], cx + 26)]
        if patch.size == 0:
            return False
        b_m = float(patch[:, :, 0].mean())
        r_m = float(patch[:, :, 2].mean())
        g_m = float(patch[:, :, 1].mean())
        return (r_m - b_m) > 28.0 and r_m > 100.0 and g_m > 70.0

    def _scan_gold_lq_points(self, im_g, cr_g) -> list[tuple[int, int]]:
        """一次 OCR 找出当前可见的黄色「领取」按钮位置（按从上到下排序）。"""
        sxg, _ = self._sx_sy(cr_g)
        items_g = self._ocr(im_g, roi=self._scale_roi((590, 400, 540, 465), cr_g))
        pts: list[tuple[int, int]] = []
        for it in items_g:
            if _compact(getattr(it, "text", "")) != "领取":
                continue
            bx, by = int(it.center_x), int(it.center_y)
            if not self._is_gold_lq_at(im_g, bx, by):
                continue
            if not any(abs(bx - px) < 36 * sxg and abs(by - py) < 30 for px, py in pts):
                pts.append((bx, by))
        pts.sort(key=lambda p: (p[1], p[0]))
        return pts

    def claim_lilian_rewards_and_chests(self, hwnd, dry_run: bool) -> None:
        if not self._in_lilian_home(*self._grab(hwnd)):
            if not self._enter_lilian_from_dongfu(hwnd, dry_run):
                self.log("ERROR", "无法进入每日历练主页面领取奖励")
                return
        self._lilian_scroll_to_top(hwnd, dry_run)

        # 用户新规则：先统计本轮有多少个黄色「领取」按钮，然后只在【第一个（最上方）领取按钮的固定位置】
        # 连续点击该次数（领完一个后面的会补位上来），绝不拿旧坐标列表逐位置乱点导致误点「前往」。
        # 每次落指前做零 OCR 的金色像素校验：位置若变成蓝「前往」/灰按钮立刻停手重新扫描，零 OCR 防误点且速度快。
        claims = 0
        act_checker = getattr(self.executor, "settings_auto_activate", None)

        claim_batches = 0
        bottom_checked = 0
        zero_click_passes = 0
        while claim_batches < 12:
            self._check_stop()
            img, cr = self._grab(hwnd)
            if not self._in_lilian_home(img, cr):
                if self._is_reward_overlay(img, cr) or self._reward_popup_open(img, cr):
                    self.close_reward_window_fast(hwnd, dry_run, context="历练领奖遮挡奖励窗")
                    continue
                self.log("WARN", "当前不在每日历练主页，先重新进入再领取")
                if not self._enter_lilian_from_dongfu(hwnd, dry_run):
                    break
                self._lilian_scroll_to_top(hwnd, dry_run)
                continue

            def _bg_lum(im_g, cr_g) -> float:
                sxg, syg = self._sx_sy(cr_g)
                rx, ry = int(482 * sxg), int(300 * syg)
                rw, rh = max(8, int(85 * sxg)), max(8, int(340 * syg))
                patch = im_g[max(0, ry):min(im_g.shape[0], ry + rh), max(0, rx):min(im_g.shape[1], rx + rw)]
                if patch.size == 0:
                    return -1.0
                return float(cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY).mean())

            bg_l0 = _bg_lum(img, cr)
            pts = self._scan_gold_lq_points(img, cr)
            if not pts:
                # 非弹窗状态下的空领取帧直接走滑动/收尾，不额外跑弹窗 OCR
                if bottom_checked == 0 and not getattr(self, "_lilian_is_scrolled", False):
                    bottom_checked += 1
                    self.log("INFO", "顶部可见位置暂无黄色「领取」按钮，向上轻滑一次检查下方被遮挡的任务…")
                    self._lilian_scroll(hwnd, dry_run, "up")
                    continue
                break

            ax, ay = int(pts[0][0]), int(pts[0][1])
            n_count = len(pts)
            if callable(act_checker) and act_checker(hwnd) and hwnd and not dry_run:
                try:
                    self.executor.activate_fn(hwnd)
                except Exception:
                    pass

            self.log("INFO", f"本轮统计到 {n_count} 个黄色「领取」按钮，固定点第一个领取位置 ({ax},{ay}) 连续领取（不逐位置乱点）…")
            clicked_this_pass = 0
            saw_popup = False
            max_inner_rounds = n_count + 12  # 给补位动画与偶发关窗留出非点击等待帧，不额外盲点坐标
            prev_guard = self._popup_guard_enabled
            self._popup_guard_enabled = False  # 内层已做金钮像素+弹窗提示自校验，关闭全局防护 OCR 避免每击多跑一次 OCR
            try:
                for k in range(max_inner_rounds):
                    self._check_stop()
                    if clicked_this_pass >= n_count:
                        break
                    im_k, cr_k = self._grab(hwnd)
                    # 弹窗防护：恭喜获得模板（零 OCR）或底部「点击空白…」单次小 OCR（约 20ms）命中即停手关窗，绝不在弹窗上点锚点
                    if self._find_tpl(im_k, "恭喜获得标题.png", threshold=0.80, roi=self._scale_roi((620, 125, 490, 130), cr_k)) is not None:
                        saw_popup = True
                        break
                    bot_hint = self._ocr_text_in(im_k, cr_k, (600, 895, 520, 65))
                    if "点击空白" in bot_hint or "空白处关闭" in bot_hint or "空白区域关闭" in bot_hint:
                        saw_popup = True
                        break
                    # 零 OCR 金色按钮像素校验：只有固定位置仍是黄色金钮才点；若正在补位滑动先短等一帧复查
                    if not self._is_gold_lq_at(im_k, ax, ay):
                        self._sleep(0.28, dry_run=dry_run, scale=False)
                        im_k2, cr_k2 = self._grab(hwnd)
                        if not self._is_gold_lq_at(im_k2, ax, ay):
                            break  # 首格已不再是黄色领取，退出内层重新 OCR 统计，绝不点旧位置！
                        im_k, cr_k = im_k2, cr_k2

                    self._click_fast(ax, ay, cr_k, hwnd, dry_run, "固定第一个「领取」位置领取", post_sleep=0.22)
                    clicked_this_pass += 1
                    claims += 1
            finally:
                self._popup_guard_enabled = prev_guard

            if saw_popup or clicked_this_pass > 0:
                im_p, cr_p = self._grab(hwnd)
                if saw_popup or self._is_reward_overlay(im_p, cr_p):
                    self.close_reward_window_fast(hwnd, dry_run, context="历练定点领取奖励弹窗")
                    self._sleep(0.25, dry_run=dry_run, scale=False)
                    continue

            claim_batches += 1
            self.log("INFO", f"第 {claim_batches} 轮定点领取结束：点击 {clicked_this_pass}/{n_count} 次，累计领取点击 {claims} 次")
            self._sleep(0.3, dry_run=dry_run, scale=False)
            if clicked_this_pass == 0:
                zero_click_passes += 1
                if zero_click_passes >= 2:
                    self.log("WARN", "连续两轮首格固定位置未检测到可点的黄色「领取」按钮，安全结束领取（绝不改点其它旧位置）")
                    break
            else:
                zero_click_passes = 0

        self.log("INFO", f"每日历练任务奖励队列领取完成，本次共点击领取 {claims} 笔")

        # 打开上方发光金色宝箱（历练值达到解锁档位的宝箱）
        self._lilian_scroll_to_top(hwnd, dry_run)
        im_c, cr_c = self._grab(hwnd)
        lit = self._lit_chests(im_c, cr_c)
        if lit:
            cx, cy = lit[0]  # 点最左边一个发光宝箱即可领所有已达到档位的奖励
            self.log("INFO", f"检测到 {len(lit)} 个已点亮发光宝箱，点击第一个发光宝箱 ({cx},{cy}) 领取全部历练宝箱奖励…")
            self._click(cx, cy, cr_c, hwnd, dry_run, "历练值已点亮金色宝箱")
            self._poll_until(hwnd, self._is_reward_overlay, timeout=2.5, dry_run=dry_run, interval=0.2)
            self.close_reward_window_fast(hwnd, dry_run, context="每日历练宝箱奖励（刷完列表再关闭）")
        else:
            self.log("INFO", "当前历练值尚未点亮可开启的金色宝箱，跳过开宝箱步骤")

        # 最后点左下角「返回」回到洞府主页面（先轮询等本页离开再交给回洞府恢复，避免过渡途中连点两次返回）
        im_b, cr_b = self._grab(hwnd)
        if not self._is_dongfu_main(im_b, cr_b) and self._in_lilian_home(im_b, cr_b):
            self._click_fast(int(640 * cr_b.width / REF_W), int(922 * cr_b.height / REF_H), cr_b, hwnd, dry_run, "每日历练左下角「返回」回洞府主页面", post_sleep=0.3)
            self._poll_until(hwnd, lambda im, c: not self._in_lilian_home(im, c), timeout=2.5, dry_run=dry_run, interval=0.25)
        self.ensure_dongfu_main(hwnd, dry_run)

    def _lit_chests(self, img, cr) -> list[tuple[int, int]]:
        sx, sy = self._sx_sy(cr)
        lit = []
        for rx, ry in self.LILIAN_CHEST_REF:
            cx, cy = int(round(rx * sx)), int(round(ry * sy))
            box = img[max(0, cy - 24):min(img.shape[0], cy + 24), max(0, cx - 24):min(img.shape[1], cx + 24)]
            if box.size == 0:
                continue
            hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)
            gold_px = int((cv2.inRange(hsv, (12, 100, 165), (42, 255, 255)) > 0).sum())
            mean_v = float(hsv[:, :, 2].mean())
            # 实机测得：未点亮宝箱 meanV≈150 / gold≈530；点亮宝箱 meanV≈205~226 / gold≈1200~1350
            if mean_v >= 180.0 and gold_px >= 850:
                lit.append((cx, cy))
        return lit

    def run_lilian_daily(self, hwnd, dry_run: bool, xiushan_count: int = 1, zm_refresh_count: int = 1) -> bool:
        self.log("INFO", f"—— 洞府 · 每日历练任务（修葺次数 {xiushan_count}，宗门刷新次数 {zm_refresh_count}） ——")
        ok_in = self._run_timed("进入每日历练主页面", self._enter_lilian_from_dongfu, hwnd, dry_run)
        if not ok_in:
            self.log("ERROR", "未能进入每日历练主页面，跳过本次小任务")
            return False

        self._run_timed("历练日常 1/4：宗门修葺", self.run_xiushan_flow, hwnd, dry_run, xiushan_count)
        self._run_timed("历练日常 2/4：心法感悟", self.run_xinfa_flow, hwnd, dry_run)
        self._run_timed("历练日常 3/4：论剑台挑战", self.run_lunjian_flow, hwnd, dry_run)
        self._run_timed("历练日常 4/4：宗门任务", self.run_zm_task_flow, hwnd, dry_run, zm_refresh_count)
        self._run_timed("领取历练任务奖励与开启宝箱", self.claim_lilian_rewards_and_chests, hwnd, dry_run)
        self.log("SUCCESS", "「洞府 · 每日历练」子任务完成")
        return True


class ZongmenDailyRunner(DailyLilianRunner):
    """宗门大任务执行器：宗门修葺、宗门任务两个独立子任务，规则与每日历练同源共享。

    实机坐标与行为（2026-12-29 验证）：
    - 底部七大功能「宗门」图标客户区参考 `(995, 885)`；宗门主界面特征：场景标签含「宗门大殿」(860,499) 与「宗门任务」(775,611)。
    - 宗门大殿：点标签上方 42px 图标 `(860,457)` 进入；右上蓝色「修葺」模板 `宗门系统-宗门大殿右上角修葺按钮.png` 匹配 `(1047,203)` 分 1.0。
    - 修葺弹卡：按钮 `(862,794)`，下方「今日剩余次数 R/10」`(862,832)`；点 `(640,922)` 关弹卡回大殿主页，再点左下返回箭头 `(639,923)` 回宗门主界面。
    - 宗门任务：点标签上方 40px 图标 `(775,572)` 进入；任务页内点左下返回箭头 `(637,919)` 直接回宗门主界面。
    """

    DADIAN_XS_BTN_TPL = "宗门系统-宗门大殿右上角修葺按钮.png"

    # ---------- 页面状态识别 ----------
    def _dadian_xs_btn_match(self, img, cr):
        return self._find_tpl(img, self.DADIAN_XS_BTN_TPL, threshold=0.85, roi=self._scale_roi((950, 150, 190, 110), cr))

    def _is_dadian_page(self, img, cr) -> bool:
        """宗门大殿主页（未打开修葺弹窗状态）。"""
        if self._is_xiushan_page(img, cr):
            return False
        if self._dadian_xs_btn_match(img, cr) is not None:
            return True
        lv_txt = self._ocr_text_in(img, cr, (640, 165, 420, 80))
        path_txt = self._ocr_text_in(img, cr, (600, 230, 500, 50))
        return ("宗门等级" in lv_txt or "建设度" in lv_txt) and "提升途径" in path_txt

    def _is_zongmen_main(self, img, cr) -> bool:
        """宗门主界面（大地图场景，非大殿/任务/修葺页）。"""
        if self._is_xiushan_page(img, cr) or self._is_zm_task_page(img, cr) or self._is_dadian_page(img, cr):
            return False
        # 快速排除灭星舟主界面：灭星舟场景标签是 大千古界/邪域 等，没有 宗门大殿 标签
        sc = self._ocr_text_in(img, cr, (550, 330, 700, 420))
        return ("宗门大殿" in sc or "大殿" in sc) and any(k in sc for k in ("宗门任务", "宗门丹炉", "宗门秘藏", "宗门底蕴"))

    # ---------- 导航与收尾 ----------
    def enter_zongmen_main(self, hwnd, dry_run: bool) -> bool:
        for _step in range(10):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_zongmen_main(img, cr):
                return True
            if self._is_xiushan_page(img, cr):
                self._click_fast(int(640 * cr.width / REF_W), int(922 * cr.height / REF_H), cr, hwnd, dry_run, "点左下 (640,922) 关闭修葺弹窗", post_sleep=0.3)
                self._sleep(0.4, dry_run=dry_run)
                continue
            if self._is_dadian_page(img, cr) or self._is_zm_task_page(img, cr):
                mb = self._back_arrow_match(img, cr)
                if mb is not None:
                    self._click(mb.center[0], mb.center[1], cr, hwnd, dry_run, "点左下返回箭头回宗门主界面")
                else:
                    self._click_ref(640, 922, cr, hwnd, dry_run, "点左下返回参考位回宗门主界面")
                self._sleep(0.6, dry_run=dry_run)
                continue
            # 其它页面：有底部七大功能栏则直接点「宗门」图标；没有底栏则先点返回/空白退回主场景
            bottom_txt = self._ocr_text_in(img, cr, (480, 890, 740, 70))
            if any(k in bottom_txt for k in ("功法", "灭星舟", "洞府", "宗门")):
                self._click_ref(995, 885, cr, hwnd, dry_run, "底部七大功能「宗门」图标")
                if self._poll_until(hwnd, self._is_zongmen_main, timeout=2.8, dry_run=dry_run, interval=0.25):
                    return True
                continue
            mb2 = self._back_arrow_match(img, cr)
            if mb2 is not None:
                self._click(mb2.center[0], mb2.center[1], cr, hwnd, dry_run, "子页面左下返回箭头退回主场景")
            else:
                self._click_ref(640, 922, cr, hwnd, dry_run, "点左下返回位退出子面板")
            self._sleep(0.6, dry_run=dry_run)
        ok = self._is_zongmen_main(*self._grab(hwnd))
        if not ok:
            self.log("WARN", "多次尝试后仍未确认处于宗门主界面")
        return ok

    def enter_zongmen_dadian(self, hwnd, dry_run: bool) -> bool:
        if not self.enter_zongmen_main(hwnd, dry_run):
            return False
        for attempt in range(1, 3):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if self._is_dadian_page(img, cr):
                return True
            items = self._ocr(img, roi=self._scale_roi((680, 440, 360, 120), cr))
            it = next((x for x in items if "宗门大殿" in _compact(getattr(x, "text", ""))), None)
            if it is not None:
                self._click(it.center_x, it.center_y - int(42 * (cr.height / REF_H)), cr, hwnd, dry_run, "宗门主界面「宗门大殿」图标")
            else:
                self._click_ref(860, 457, cr, hwnd, dry_run, "宗门大殿图标(参考坐标)")
            if self._poll_until(hwnd, self._is_dadian_page, timeout=3.5, dry_run=dry_run, interval=0.25):
                self.log("INFO", "已进入「宗门大殿」主页")
                return True
            self.log("WARN", f"第 {attempt} 次进入宗门大殿未确认成功，回宗门主界面重试")
            self.enter_zongmen_main(hwnd, dry_run)
        return False

    def _open_dadian_xiushan_modal(self, hwnd, dry_run: bool) -> bool:
        if not self.enter_zongmen_dadian(hwnd, dry_run):
            self.log("ERROR", "未能进入「宗门大殿」主页，无法打开右上修葺面板")
            return False
        img, cr = self._grab(hwnd)
        m = self._dadian_xs_btn_match(img, cr)
        if m is not None:
            self._click(m.center[0], m.center[1], cr, hwnd, dry_run, f"宗门大殿右上「修葺」蓝按钮(模板 {m.score:.2f})")
        else:
            its = self._ocr(img, roi=self._scale_roi((950, 170, 190, 70), cr))
            it = next((x for x in its if _compact(getattr(x, "text", "")) == "修葺"), None)
            if it is not None:
                self._click(it.center_x, it.center_y, cr, hwnd, dry_run, "宗门大殿右上「修葺」蓝按钮(OCR)")
            else:
                self._click_ref(1047, 203, cr, hwnd, dry_run, "宗门大殿右上「修葺」蓝按钮(参考坐标)")

        def _xs_modal_ready(im, c):
            return self._is_xiushan_page(im, c) and "次数" in self._ocr_text_in(im, c, (680, 808, 370, 52))

        if self._poll_until(hwnd, _xs_modal_ready, timeout=3.5, dry_run=dry_run, interval=0.25):
            self.log("INFO", "已打开宗门大殿「修葺」面板")
            return True
        # 二次补点一次修葺入口按钮（首次点击可能被页面切换动画吞掉）
        im2, cr2 = self._grab(hwnd)
        m2 = self._dadian_xs_btn_match(im2, cr2)
        if m2 is not None:
            self._click(m2.center[0], m2.center[1], cr2, hwnd, dry_run, "补点宗门大殿右上「修葺」按钮")
            return bool(self._poll_until(hwnd, _xs_modal_ready, timeout=3.0, dry_run=dry_run, interval=0.25))
        return False

    def _finish_dadian_xiushan_to_zm_main(self, hwnd, dry_run: bool) -> None:
        """按用户指定路径收尾：先点左下 (640,922) 关闭修葺界面 → 再点左下返回箭头回宗门主界面。"""
        for _ in range(4):
            self._check_stop()
            im, cr = self._grab(hwnd)
            if not self._is_xiushan_page(im, cr):
                break
            # 若残留确认弹窗先点取消，避免模态拦截空白点击
            if self._dismiss_modal_confirm_if_open(hwnd, im, cr, dry_run, "点「取消」关闭残留修葺确认框"):
                continue
            self._click_fast(int(640 * cr.width / REF_W), int(922 * cr.height / REF_H), cr, hwnd, dry_run, "修葺完成点左下 (640,922) 关闭修葺界面", post_sleep=0.3)
            self._poll_until(hwnd, lambda im2, c: not self._is_xiushan_page(im2, c), timeout=1.6, dry_run=dry_run, interval=0.22)

        for _ in range(4):
            self._check_stop()
            im1, cr1 = self._grab(hwnd)
            if self._is_zongmen_main(im1, cr1):
                self.log("SUCCESS", "宗门修葺收尾完成，已回到宗门主界面")
                return
            mb = self._back_arrow_match(im1, cr1)
            if mb is not None:
                self._click(mb.center[0], mb.center[1], cr1, hwnd, dry_run, "大殿主页左下「返回」按钮回宗门主界面")
            else:
                self._click_ref(639, 923, cr1, hwnd, dry_run, "大殿主页左下返回按钮(参考坐标)")
            if self._poll_until(hwnd, self._is_zongmen_main, timeout=2.2, dry_run=dry_run, interval=0.25):
                self.log("SUCCESS", "宗门修葺收尾完成，已回到宗门主界面")
                return
            # 若回到的是其它场景，交给通用宗门主界面导航兜底
            if self.enter_zongmen_main(hwnd, dry_run):
                self.log("SUCCESS", "宗门修葺收尾完成，已回到宗门主界面")
                return

    def run_zm_xiushan_daily(self, hwnd, dry_run: bool, xiushan_count: int = 3) -> bool:
        self.log("INFO", f"—— 宗门 · 宗门修葺（设定今日目标次数 {xiushan_count}，按今日已修次数自动补齐） ——")
        if not self._run_timed("进入宗门主界面", self.enter_zongmen_main, hwnd, dry_run):
            self.log("ERROR", "未能进入宗门主界面，跳过本次宗门修葺任务")
            return False
        ok_modal = self._run_timed("进入宗门大殿并打开修葺面板", self._open_dadian_xiushan_modal, hwnd, dry_run)
        if ok_modal:
            self._run_timed("宗门修葺：核对今日剩余次数并补修", self._exec_xiushan_on_page, hwnd, dry_run, xiushan_count, "宗门·修葺")
        else:
            self.log("WARN", "未能打开宗门修葺面板，直接收尾回宗门主界面")
        self._run_timed("修葺收尾：关修葺界面并回宗门主界面", self._finish_dadian_xiushan_to_zm_main, hwnd, dry_run)
        self.log("SUCCESS", "「宗门 · 宗门修葺」子任务结束")
        return True

    def _return_zm_task_to_zongmen_main(self, hwnd, dry_run: bool) -> None:
        for _ in range(4):
            self._check_stop()
            im, cr = self._grab(hwnd)
            if self._is_zongmen_main(im, cr):
                self.log("SUCCESS", "宗门任务收尾完成，已回到宗门主界面")
                return
            if self._is_reward_overlay(im, cr):
                self.close_reward_window_fast(hwnd, dry_run, context="宗门任务返回前关残留奖励窗")
                continue
            mb = self._back_arrow_match(im, cr)
            if mb is not None:
                self._click(mb.center[0], mb.center[1], cr, hwnd, dry_run, "宗门任务页左下返回按钮回宗门主界面")
            else:
                self._click_ref(640, 922, cr, hwnd, dry_run, "宗门任务页左下返回位")
            if self._poll_until(hwnd, self._is_zongmen_main, timeout=2.2, dry_run=dry_run, interval=0.25):
                self.log("SUCCESS", "宗门任务收尾完成，已回到宗门主界面")
                return
        self.enter_zongmen_main(hwnd, dry_run)

    def run_zm_task_from_zongmen_daily(self, hwnd, dry_run: bool, refresh_count: int = 1) -> bool:
        self.log("INFO", f"—— 宗门 · 宗门任务（刷新次数设定 {refresh_count}，逻辑与每日历练宗门任务一致） ——")
        if not self._run_timed("进入宗门主界面", self.enter_zongmen_main, hwnd, dry_run):
            self.log("ERROR", "未能进入宗门主界面，跳过本次宗门任务")
            return False

        def _enter_zmtask(_h, _d):
            for attempt in range(1, 3):
                im, cr = self._grab(hwnd)
                if self._is_zm_task_page(im, cr):
                    return True
                items = self._ocr(im, roi=self._scale_roi((600, 540, 360, 140), cr))
                it = next((x for x in items if _compact(getattr(x, "text", "")) == "宗门任务"), None)
                if it is not None:
                    self._click(it.center_x, it.center_y - int(40 * (cr.height / REF_H)), cr, hwnd, dry_run, "宗门主界面「宗门任务」图标")
                else:
                    self._click_ref(775, 572, cr, hwnd, dry_run, "宗门任务图标(参考坐标)")
                if self._poll_until(hwnd, self._is_zm_task_page, timeout=3.5, dry_run=dry_run, interval=0.25):
                    return True
                self.log("WARN", f"第 {attempt} 次点击宗门任务图标未确认进入，重试")
            return self._is_zm_task_page(*self._grab(hwnd))

        ok_task = self._run_timed("从宗门主界面进入宗门任务页", _enter_zmtask, hwnd, dry_run)
        if ok_task:
            self._run_timed("宗门任务：接取设置/领奖/刷新/补接满", self._exec_zm_task_on_page, hwnd, dry_run, refresh_count)
        else:
            self.log("WARN", "未能进入宗门任务页，直接回宗门主界面")
        self._run_timed("宗门任务收尾回宗门主界面", self._return_zm_task_to_zongmen_main, hwnd, dry_run)
        self.log("SUCCESS", "「宗门 · 宗门任务」子任务结束")
        return True


class SignInDailyRunner(MxzDailyRunner):
    """「每日签到和领取」大任务执行器：长生阁签到、御魔之境领取与报名、紫薇宝库免费奖励。

    实测要点（2026-12-29 验证）：
    - 右侧竖条图标随活动动态上下移动：长生阁/御魔之境白色文字 OCR 稳定（客户区标签 x≈1671），图标点击中心 = 标签中心正上方约 38px。
    - 紫薇宝库黄色字 OCR 不稳，用 `紫薇宝库-含右上角红点.png` 左上 `[:44,:46]` 纯图标核心（不含红点与文字）匹配，有无红点都 0.99~1.0。
    - 星官赐福签到格：5 列卡片，红点为规整圆点（19×19、填充率 0.66），卡片中心在红点左下约 (-40, +55) 处；避开底部功能 tab 与赐福1次按钮。
    - 御魔按钮模板实测分：领取 0.853（th 0.80），报名参加 0.732（干扰页 ≤0.53，th 0.68），均叠加蓝/金启用颜色与 OCR 校验。
    - 紫薇宝库左侧菜单固定 y：双卡 479、每日特惠 564、天命特惠 649、日礼包 734、周礼包 819（x=627）。
      点亮宝箱检测 `(1045:1125, 255:330)`：亮金 meanV≈201/金像素≈3067，灰蓝宝箱 meanV≈138/金像素≈272。
      双卡圆形领取在 x≈1060（y≈551/815）；日/周礼包免费「领取」在 (787,705)，付费钮均为数字价格，绝不点数字价格钮。
    """

    ZW_LEFT_MENU = (
        ("双卡", (627, 479)),
        ("每日特惠", (627, 564)),
        ("天命特惠", (627, 649)),
        ("日礼包", (627, 734)),
        ("周礼包", (627, 819)),
    )

    # ---------- 右侧竖条入口定位 ----------
    def _right_strip_label_icon_point(self, img, cr, label_kw: str) -> tuple[int, int] | None:
        items = self._ocr(img, roi=self._scale_roi((1560, 50, 164, 860), cr))
        exact = [x for x in items if _compact(getattr(x, "text", "")) == label_kw]
        cand = exact or [x for x in items if label_kw in _compact(getattr(x, "text", "")) and len(_compact(getattr(x, "text", ""))) <= len(label_kw) + 2]
        if not cand:
            return None
        it = min(cand, key=lambda x: abs(x.center_x - 1671 * (cr.width / REF_W)))
        _, sy = self._sx_sy(cr)
        return (int(round(it.center_x)), int(round(it.center_y - 38 * sy)))

    def _zw_entry_point(self, img, cr) -> tuple[int, int] | None:
        t = self._tpl("紫薇宝库-含右上角红点.png")
        if t is not None:
            icon_core = t[:44, :46]  # 纯图标核心：避开右上角红点（有无红点都能 0.99+ 匹配）与下方文字
            ms = match_template(img, icon_core, threshold=0.85, max_results=1, roi=self._scale_roi((1590, 40, 134, 860), cr))
            if ms:
                return (int(ms[0].center[0]), int(ms[0].center[1]))
        # 图标外观不同时统一走 OCR 文字兜底：按右侧竖条「紫薇宝库」文字标签定位其上方图标
        pt = self._right_strip_label_icon_point(img, cr, "紫薇宝库")
        if pt is not None:
            self.log("INFO", f"「紫薇宝库」图标模板未匹配，已通过 OCR 文字定位右侧入口图标 ({pt[0]}, {pt[1]})")
        return pt

    def _enter_right_strip_page(self, hwnd, dry_run: bool, mode: str, label_kw: str, ready_pred, page_nice_name: str) -> bool:
        for attempt in range(1, 4):
            self._check_stop()
            self.ensure_mxz_main(hwnd, dry_run, attempts=2)
            img, cr = self._grab(hwnd)
            pt = self._zw_entry_point(img, cr) if mode == "template_zw" else self._right_strip_label_icon_point(img, cr, label_kw)
            if pt is None:
                self.log("WARN", f"右侧竖条第 {attempt} 次未定位到「{label_kw}」图标（可能当日未开放），刷新重试…")
                self._sleep(0.8, dry_run=dry_run)
                continue
            self._click(pt[0], pt[1], cr, hwnd, dry_run, f"右侧竖条「{label_kw}」图标 ({pt[0]},{pt[1]})")
            if self._poll_until(hwnd, ready_pred, timeout=4.0, dry_run=dry_run, interval=0.25):
                self.log("INFO", f"已进入「{page_nice_name}」页面")
                return True
            self.log("WARN", f"第 {attempt} 次点击「{label_kw}」后未确认进入目标页，回灭星舟主页重试")
        return False

    # ---------- 子任务 1：长生阁（星官赐福每日签到） ----------
    def _is_xingguan_page(self, img, cr) -> bool:
        top_t = self._ocr_text_in(img, cr, (590, 8, 310, 65))
        if "星官赐福" in top_t or "星官" in top_t:
            return True
        mid_t = self._ocr_text_in(img, cr, (740, 440, 250, 70))
        return "赐福1次" in mid_t or "赐福" in mid_t and "星官" in top_t

    def _signin_red_dot_cells(self, img, cr) -> list[tuple[int, int, int, int]]:
        """在 5 列签到奖励格区域找右上角小红点（规整圆点），返回 (卡片点击x, 点击y, 红点x, 红点y)。"""
        rx, ry, rw, rh = self._scale_roi((595, 500, 535, 365), cr)
        x1, y1 = max(0, rx), max(0, ry)
        x2, y2 = min(img.shape[1], rx + rw), min(img.shape[0], ry + rh)
        sub = img[y1:y2, x1:x2]
        if sub.size == 0:
            return []
        hsv = cv2.cvtColor(sub, cv2.COLOR_BGR2HSV)
        red_mask = cv2.bitwise_or(
            cv2.inRange(hsv, (0, 150, 120), (10, 255, 255)),
            cv2.inRange(hsv, (170, 150, 120), (180, 255, 255)),
        )
        n, _lab, stats, cent = cv2.connectedComponentsWithStats(red_mask)
        sx, sy = self._sx_sy(cr)
        out = []
        for s, c in zip(stats[1:], cent[1:]):
            bw, bh, area = int(s[2]), int(s[3]), int(s[4])
            if area < 85 * sx * sy:
                continue
            if not (11 * sx <= bw <= 26 * sx and 11 * sy <= bh <= 26 * sy):
                continue
            if not (0.72 <= bw / max(1, bh) <= 1.38) or (area / float(max(1, bw * bh))) < 0.52:
                continue
            gx, gy = x1 + float(c[0]), y1 + float(c[1])
            # 红点在矩形格右上角，格子中心在红点的左下方（实测偏移 -40, +55 落在卡片图标正中）
            cx, cy = int(round(gx - 40 * sx)), int(round(gy + 55 * sy))
            if 605 * sx <= cx <= 1125 * sx and 530 * sy <= cy <= 862 * sy:
                out.append((cx, cy, int(round(gx)), int(round(gy))))
        out.sort(key=lambda p: (p[3], p[2]))
        return out

    def run_changsheng_signin(self, hwnd, dry_run: bool) -> bool:
        self.log("INFO", "—— 每日签到和领取 · 长生阁每日签到（星官赐福红点奖励格） ——")

        def _enter(_h, _d):
            return self._enter_right_strip_page(hwnd, dry_run, "label", "长生阁", self._is_xingguan_page, "星官赐福（每日签到）")

        ok_enter = self._run_timed("回灭星舟主页并进入长生阁签到页", _enter, hwnd, dry_run)
        if ok_enter:
            def _sign_cells(_h, _d):
                claimed_rounds = 0
                for rnd in range(1, 6):
                    self._check_stop()
                    im, cr = self._grab(hwnd)
                    if self._is_reward_overlay(im, cr):
                        self.close_reward_window_fast(hwnd, dry_run, context="签到页残留奖励窗")
                        continue
                    if not self._is_xingguan_page(im, cr):
                        break
                    cells = self._signin_red_dot_cells(im, cr)
                    if not cells:
                        self.log("INFO", "星官赐福签到格中已无右上角红点（今日已签到或无待领签到奖励）")
                        break
                    cx, cy, dx, dy = cells[0]
                    self.log("INFO", f"第 {rnd} 轮发现 {len(cells)} 个带红点签到格，点击首个红点格（红点 {dx},{dy} → 点击 {cx},{cy}）")
                    self._click(cx, cy, cr, hwnd, dry_run, "签到奖励格（右上角带红点）")
                    self._poll_until(hwnd, self._is_reward_overlay, timeout=3.0, dry_run=dry_run, interval=0.18)
                    self.close_reward_window_fast(hwnd, dry_run, context=f"第 {rnd} 次签到奖励弹窗")
                    self._sleep(0.3, dry_run=dry_run, scale=False)
                    claimed_rounds += 1
                self.log("SUCCESS", f"长生阁签到操作完成，本次点击红点签到格 {claimed_rounds} 次")

            self._run_timed("点击右上角红点签到格并关奖励窗", _sign_cells, hwnd, dry_run)
        else:
            self.log("WARN", "未能进入「星官赐福」签到页（右侧竖条可能今日无长生阁入口）")

        def _finish(_h, _d):
            im, cr = self._grab(hwnd)
            if not self._is_mxz_main_scene(im, cr):
                mb = self._back_arrow_match(im, cr)
                if mb is not None:
                    self._click(mb.center[0], mb.center[1], cr, hwnd, dry_run, "签到页左下返回箭头回灭星舟主页")
                else:
                    self._click_ref(640, 922, cr, hwnd, dry_run, "签到页左下返回位置回灭星舟主页")
                self._poll_until(hwnd, self._is_mxz_main_scene, timeout=2.8, dry_run=dry_run, interval=0.25)
            self.ensure_mxz_main(hwnd, dry_run, attempts=3)
            self.log("SUCCESS", "长生阁签到子任务结束，已回到灭星舟主页")

        self._run_timed("签到收尾回灭星舟主页", _finish, hwnd, dry_run)
        return True

    # ---------- 子任务 2：御魔之境（领取 + 报名参加明天） ----------
    def _is_yumo_page(self, img, cr) -> bool:
        return "御魔之境" in self._ocr_text_in(img, cr, (560, 8, 250, 65))

    def _find_yumo_button(self, img, cr, kind: str):
        roi = self._scale_roi((700, 730, 330, 160), cr)
        if kind == "lingqu":
            m = self._find_tpl(img, "御魔之境-领取按钮.png", threshold=0.80, roi=roi)
            if m is not None and self._btn_is_enabled_color(img, int(m.center[0]), int(m.center[1])):
                return (int(m.center[0]), int(m.center[1]), f"蓝色「领取」按钮(模板 {m.score:.2f})")
            its = self._ocr(img, roi=self._scale_roi((720, 750, 290, 130), cr))
            for it in its:
                if _compact(getattr(it, "text", "")) == "领取" and self._btn_is_enabled_color(img, int(it.center_x), int(it.center_y)):
                    return (int(it.center_x), int(it.center_y), "「领取」按钮(OCR)")
            return None
        # 报名参加：先确认底部不是纯「已报名」状态
        bot_txt = self._ocr_text_in(img, cr, (700, 750, 330, 130))
        if "已报名" in bot_txt and "报名参加" not in bot_txt:
            return None
        m2 = self._find_tpl(img, "御魔之境-报名参加按钮.png", threshold=0.68, roi=roi)
        if m2 is not None and self._btn_is_enabled_color(img, int(m2.center[0]), int(m2.center[1])):
            return (int(m2.center[0]), int(m2.center[1]), f"黄色「报名参加」按钮(模板 {m2.score:.2f})")
        for it in self._ocr(img, roi=self._scale_roi((700, 750, 330, 130), cr)):
            if _compact(getattr(it, "text", "")) == "报名参加" and self._btn_is_enabled_color(img, int(it.center_x), int(it.center_y)):
                return (int(it.center_x), int(it.center_y), "「报名参加」按钮(OCR)")
        return None

    def _is_wenjianmeng_page(self, img, cr) -> bool:
        return "问剑盟" in self._ocr_text_in(img, cr, (590, 8, 320, 65))

    def _find_wjm_yumo_card(self, im, cr):
        """在问剑盟下方「今日活动」卡片列表区找御魔之境卡片矩形中心（严格排除上方周历表 y<440 的同名标签）。

        返回 (卡片点击x, 点击y) 客户区像素；未找到返回 None。
        """
        sx, sy = self._sx_sy(cr)
        items = self._ocr(im, roi=self._scale_roi((590, 482, 550, 375), cr))
        for it in items:
            t = _compact(getattr(it, "text", ""))
            y_ref = it.center_y / max(1e-6, sy)
            if not (492 <= y_ref <= 848):
                continue
            if ("御魔之境" in t) or ("御魔" in t) or ("魔之境" in t):
                return int(round(860 * sx)), int(it.center_y)
        return None

    def _gentle_drag_wjm_list(self, hwnd, dry_run: bool, direction: str = "down_view") -> None:
        """在问剑盟「今日活动」列表区做一次约 95px 的轻滑。

        direction="down_view"：鼠标向上轻拖（y 740→645），让下方活动卡片滚动进入视野；
        direction="up_view"：鼠标向下轻拖（y 585→680），往回看上面的卡片。
        """
        if dry_run:
            return
        im, cr = self._grab(hwnd)
        sx, sy = self._sx_sy(cr)
        x_c = int(round(850 * sx))
        if direction == "down_view":
            y1, y2 = int(round(740 * sy)), int(round(645 * sy))
        else:
            y1, y2 = int(round(585 * sy)), int(round(680 * sy))
        p1 = (int(cr.left) + x_c, int(cr.top) + y1)
        p2 = (int(cr.left) + x_c, int(cr.top) + y2)
        drag_fn = getattr(self.mouse, "drag_path", None)
        if callable(drag_fn):
            drag_fn([p1, ((p1[0] + p2[0]) // 2, (p1[1] + p2[1]) // 2), p2], speed_px_s=480.0)
        self._park_mouse(cr, hwnd, (1200, 700))

    def _try_click_wjm_yumo_card(self, hwnd, dry_run: bool) -> bool:
        im_c, cr_c = self._grab(hwnd)
        pt = self._find_wjm_yumo_card(im_c, cr_c)
        if pt is None:
            return False
        self._click(pt[0], pt[1], cr_c, hwnd, dry_run, f"问剑盟列表「御魔之境」活动矩形卡片({pt[0]},{pt[1]})")
        if self._poll_until(hwnd, self._is_yumo_page, timeout=3.5, dry_run=dry_run, interval=0.25):
            self.log("SUCCESS", "已通过问剑盟活动列表成功进入「御魔之境」主页")
            return True
        return False

    def _enter_yumo_via_wenjianmeng(self, hwnd, dry_run: bool) -> bool:
        """右侧竖条没有御魔入口时：进「问剑盟」→ 轻滑下方「今日活动」列表识别御魔之境矩形卡片并点击进入。"""
        for open_try in range(2):
            self._check_stop()
            self.ensure_mxz_main(hwnd, dry_run, attempts=3)
            im, cr = self._grab(hwnd)
            pt = self._right_strip_label_icon_point(im, cr, "问剑盟")
            if pt is not None:
                self._click(pt[0], pt[1], cr, hwnd, dry_run, "右侧竖条「问剑盟」图标")
            else:
                self._click_ref(1671, 224, cr, hwnd, dry_run, "右侧竖条「问剑盟」参考图标位")
            if self._poll_until(hwnd, self._is_wenjianmeng_page, timeout=4.0, dry_run=dry_run, interval=0.25):
                break
        if not self._is_wenjianmeng_page(*self._grab(hwnd)):
            self.log("WARN", "未能进入「问剑盟」主页，御魔兜底入口本次不可用")
            return False

        self.log("INFO", "已进入「问剑盟」主页，开始在下方「今日活动」列表轻滑查找「御魔之境」活动卡片…")
        self._sleep(0.4, dry_run=dry_run)
        # 先直接看当前可见区（防止御魔本就在首屏）
        if self._try_click_wjm_yumo_card(hwnd, dry_run):
            return True
        # 第一遍：轻滑向下查看后续活动卡片（小步长 95px 防跳过与边缘文字误读）
        for _ in range(14):
            self._check_stop()
            self._gentle_drag_wjm_list(hwnd, dry_run, "down_view")
            self._sleep(0.5, dry_run=dry_run, scale=False)
            im_s, cr_s = self._grab(hwnd)
            if self._is_yumo_page(im_s, cr_s):
                return True
            if not self._is_wenjianmeng_page(im_s, cr_s):
                break
            if self._try_click_wjm_yumo_card(hwnd, dry_run):
                return True

        # 第二遍：若进入问剑盟时列表不在最顶部导致正向未覆盖首屏，往回轻滑向上再仔细找一遍
        for _ in range(14):
            self._check_stop()
            im_b, cr_b = self._grab(hwnd)
            if not self._is_wenjianmeng_page(im_b, cr_b):
                break
            self._gentle_drag_wjm_list(hwnd, dry_run, "up_view")
            self._sleep(0.5, dry_run=dry_run, scale=False)
            if self._try_click_wjm_yumo_card(hwnd, dry_run):
                return True

        self.log("WARN", "在问剑盟「今日活动」列表中滑到底再滑回顶部仍未找到可进入的「御魔之境」卡片")
        return False

    def _enter_yumo_strip_once(self, hwnd, dry_run: bool) -> bool:
        self.ensure_mxz_main(hwnd, dry_run, attempts=2)
        img, cr = self._grab(hwnd)
        pt = self._right_strip_label_icon_point(img, cr, "御魔之境")
        if pt is None:
            return False
        self._click(pt[0], pt[1], cr, hwnd, dry_run, f"右侧竖条「御魔之境」图标 ({pt[0]},{pt[1]})")
        return self._poll_until(hwnd, self._is_yumo_page, timeout=4.0, dry_run=dry_run, interval=0.25)

    def run_yumo_daily(self, hwnd, dry_run: bool) -> bool:
        self.log("INFO", "—— 每日签到和领取 · 御魔之境（领取奖励 + 报名参加明日活动） ——")

        def _enter(_h, _d):
            if self._enter_yumo_strip_once(hwnd, dry_run):
                return True
            self.log("INFO", "右侧竖状功能栏未出现「御魔之境」入口（可能被新活动入口挤到下方隐藏），启用「问剑盟」活动列表兜底进入…")
            return self._enter_yumo_via_wenjianmeng(hwnd, dry_run)

        if self._run_timed("回灭星舟主页并进入御魔之境", _enter, hwnd, dry_run):
            def _claim_step(_h, _d):
                clicks = 0
                for _ in range(3):
                    self._check_stop()
                    im, cr = self._grab(hwnd)
                    if not self._is_yumo_page(im, cr):
                        break
                    btn = self._find_yumo_button(im, cr, "lingqu")
                    if btn is None:
                        break
                    self._click(btn[0], btn[1], cr, hwnd, dry_run, f"御魔之境{btn[2]}")
                    self._poll_until(hwnd, self._is_reward_overlay, timeout=3.0, dry_run=dry_run, interval=0.18)
                    self.close_reward_window_fast(hwnd, dry_run, context="御魔之境领取奖励弹窗")
                    self._sleep(0.3, dry_run=dry_run, scale=False)
                    clicks += 1
                self.log("INFO" if clicks else "INFO", f"御魔之境「领取」点击完成：本次共点击 {clicks} 次" if clicks else "御魔之境当前无「领取」按钮（未参加活动或无奖励）")

            self._run_timed("御魔之境：领取可领奖励并关窗", _claim_step, hwnd, dry_run)

            def _signup_step(_h, _d):
                for attempt in range(1, 3):
                    self._check_stop()
                    im, cr = self._grab(hwnd)
                    if not self._is_yumo_page(im, cr):
                        return
                    btn = self._find_yumo_button(im, cr, "baoming")
                    if btn is None:
                        self.log("INFO", "御魔之境当前无需点击「报名参加」（已报名或按钮未启用）")
                        return
                    self._click(btn[0], btn[1], cr, hwnd, dry_run, f"御魔之境{btn[2]}（参加明日活动）")
                    # 兼容可能弹出的确认框（点确定）或奖励窗（关闭），轮询按钮状态变化
                    for _ in range(8):
                        self._sleep(0.25, dry_run=dry_run, scale=False)
                        im2, cr2 = self._grab(hwnd)
                        cp = self._find_confirm_ok_pos_for_yumo(im2, cr2)
                        if cp is not None:
                            self._click(cp[0], cp[1], cr2, hwnd, dry_run, "御魔报名确认弹窗「确定」")
                            self._sleep(0.3, dry_run=dry_run, scale=False)
                            continue
                        if self._is_reward_overlay(im2, cr2):
                            self.close_reward_window_fast(hwnd, dry_run, context="御魔报名/领取奖励窗")
                            continue
                        if self._find_yumo_button(im2, cr2, "baoming") is None:
                            self.log("SUCCESS", "御魔之境已成功点击「报名参加」明日活动（按钮状态已变化）")
                            return
                    self.log("WARN", f"第 {attempt} 次点击「报名参加」后按钮仍在，{'再试一次' if attempt < 2 else '按当前状态继续收尾'}")

            self._run_timed("御魔之境：点击报名参加明日活动", _signup_step, hwnd, dry_run)
        else:
            self.log("WARN", "未能进入「御魔之境」主页")

        def _finish(_h, _d):
            im, cr = self._grab(hwnd)
            if not self._is_mxz_main_scene(im, cr):
                mb = self._back_arrow_match(im, cr)
                if mb is not None:
                    self._click(mb.center[0], mb.center[1], cr, hwnd, dry_run, "御魔之境左下返回箭头回灭星舟主页")
                else:
                    self._click_ref(639, 923, cr, hwnd, dry_run, "御魔之境左下返回按钮回灭星舟主页")
                self._poll_until(hwnd, lambda im, c: self._is_mxz_main_scene(im, c) or self._is_wenjianmeng_page(im, c), timeout=2.8, dry_run=dry_run, interval=0.25)
            # 若是从问剑盟进来的，返回键会先回到问剑盟主页，再退一层确保回到灭星舟路径
            im_w, cr_w = self._grab(hwnd)
            if self._is_wenjianmeng_page(im_w, cr_w):
                mb_w = self._back_arrow_match(im_w, cr_w)
                if mb_w is not None:
                    self._click(mb_w.center[0], mb_w.center[1], cr_w, hwnd, dry_run, "问剑盟左下返回箭头退出问剑盟")
                else:
                    self._click_ref(639, 922, cr_w, hwnd, dry_run, "问剑盟左下返回位退出问剑盟")
                self._sleep(0.6, dry_run=dry_run)
            self.ensure_mxz_main(hwnd, dry_run, attempts=4)
            self.log("SUCCESS", "御魔之境子任务结束，已回到灭星舟主页")

        self._run_timed("御魔之境收尾回灭星舟主页", _finish, hwnd, dry_run)
        return True

    def _find_confirm_ok_pos_for_yumo(self, img, cr):
        if self._find_cancel_btn(img, cr) is None:
            return None
        m = self._find_dialog_confirm_btn(img, cr)
        if m is not None and self._btn_is_enabled_color(img, int(m.center[0]), int(m.center[1])):
            return int(m.center[0]), int(m.center[1])
        return None

    # ---------- 子任务 3：紫薇宝库（五步免费奖励，绝不购买充值） ----------
    def _is_ziwei_page(self, img, cr) -> bool:
        t = self._ocr_text_in(img, cr, (610, 10, 200, 55))
        return "宝库" in t and ("微" in t or "紫" in t)

    def _zw_click_left_tab(self, hwnd, dry_run: bool, tab_key: str, ref_xy: tuple[int, int]) -> bool:
        for _attempt in range(2):
            self._check_stop()
            img, cr = self._grab(hwnd)
            if not self._is_ziwei_page(img, cr):
                # 若弹了遮挡弹窗先尝试关弹窗
                self._click_blank_close(cr, hwnd, dry_run, "紫薇宝库页内异常先点左下尝试恢复")
                self._sleep(0.4, dry_run=dry_run)
                img, cr = self._grab(hwnd)
                if not self._is_ziwei_page(img, cr):
                    return False
            # 只在左侧菜单窄列 x 588..670 内找标签，绝不点中间内容卡片里的同名文字
            items = self._ocr(img, roi=self._scale_roi((588, int(ref_xy[1] - 24), 82, 48), cr))
            hit = next((x for x in items if _compact(getattr(x, "text", "")) == tab_key), None)
            if hit is not None:
                self._click(hit.center_x, hit.center_y, cr, hwnd, dry_run, f"紫薇宝库左侧菜单「{tab_key}」")
            else:
                self._click_ref(ref_xy[0], ref_xy[1], cr, hwnd, dry_run, f"紫薇宝库左侧菜单「{tab_key}」(参考位置)")
            self._sleep(1.0, dry_run=dry_run, scale=False)
            im_c, cr_c = self._grab(hwnd)
            if self._is_ziwei_page(im_c, cr_c):
                return True
        return self._is_ziwei_page(*self._grab(hwnd))

    def _zw_lit_chest_center(self, img, cr) -> tuple[int, int] | None:
        sx, sy = self._sx_sy(cr)
        rx, ry, rw, rh = self._scale_roi((1045, 255, 80, 75), cr)
        box = img[max(0, ry):min(img.shape[0], ry + rh), max(0, rx):min(img.shape[1], rx + rw)]
        if box.size == 0:
            return None
        hsv = cv2.cvtColor(box, cv2.COLOR_BGR2HSV)
        gold_px = int((cv2.inRange(hsv, (12, 100, 165), (42, 255, 255)) > 0).sum())
        mean_v = float(hsv[:, :, 2].mean())
        # 实测：点亮发光金宝箱 meanV≈201.6 / gold≈3067；灰蓝宝箱 meanV≈137.8 / gold≈272
        if mean_v >= 178.0 and gold_px >= int(round(1500 * sx * sy)):
            cx, cy = self._ref_to_client(1087, 292, cr)
            return (cx, cy)
        return None

    def run_ziwei_vault(self, hwnd, dry_run: bool) -> bool:
        self.log("INFO", "—— 每日签到和领取 · 紫薇宝库（五步只领免费奖励，严禁购买充值） ——")

        def _enter(_h, _d):
            return self._enter_right_strip_page(hwnd, dry_run, "template_zw", "紫薇宝库", self._is_ziwei_page, "紫薇宝库")

        ok_enter = self._run_timed("回灭星舟主页并进入紫薇宝库", _enter, hwnd, dry_run)
        if ok_enter:
            # 第一步：双卡（月卡/永久卡右侧圆形领取，只点精确「领取」文字）
            def _step1(_h, _d):
                if not self._zw_click_left_tab(hwnd, dry_run, "双卡", (627, 479)):
                    self.log("WARN", "未能切到「双卡」标签，跳过双卡步骤")
                    return
                total = 0
                for _ in range(4):
                    self._check_stop()
                    im, cr = self._grab(hwnd)
                    its = self._ocr(im, roi=self._scale_roi((990, 450, 125, 440), cr))
                    lq = [x for x in its if _compact(getattr(x, "text", "")) == "领取" and self._btn_is_enabled_color(im, int(x.center_x), int(x.center_y))]
                    lq.sort(key=lambda x: x.center_y)
                    if not lq:
                        self.log("INFO", f"双卡页领取检查完成（本次共领取 {total} 张卡奖励，其余未开通/已领的不动）")
                        return
                    b = lq[0]
                    self._click(b.center_x, b.center_y, cr, hwnd, dry_run, "双卡页圆形「领取」按钮")
                    self._poll_until(hwnd, self._is_reward_overlay, timeout=2.5, dry_run=dry_run, interval=0.18)
                    self.close_reward_window_fast(hwnd, dry_run, context="紫薇宝库双卡领取奖励窗")
                    self._sleep(0.3, dry_run=dry_run, scale=False)
                    total += 1

            self._run_timed("紫薇宝库 1/5：双卡领取", _step1, hwnd, dry_run)

            # 第二步 & 第三步：每日特惠、天命特惠右上角发光金宝箱
            for idx, tab_key, nice in ((2, "每日特惠", "每日特惠"), (3, "天命特惠", "天命特惠")):
                def _make_chest_step(k=tab_key, label=nice):
                    def _run(_h, _d):
                        ref = dict(self.ZW_LEFT_MENU)[k]
                        if not self._zw_click_left_tab(hwnd, dry_run, k, ref):
                            self.log("WARN", f"未能切到「{k}」标签，跳过{label}宝箱")
                            return
                        for attempt in range(2):
                            im, cr = self._grab(hwnd)
                            pt = self._zw_lit_chest_center(im, cr)
                            if pt is None:
                                self.log("INFO", f"{label}右上角当前为灰色宝箱（已领或未解锁），跳过")
                                return
                            self._click(pt[0], pt[1], cr, hwnd, dry_run, f"{label}右上角发光金色宝箱")
                            self._poll_until(hwnd, self._is_reward_overlay, timeout=2.5, dry_run=dry_run, interval=0.18)
                            self.close_reward_window_fast(hwnd, dry_run, context=f"{label}宝箱奖励弹窗")
                            self._sleep(0.3, dry_run=dry_run, scale=False)
                            # 领完通常变灰，最多复核一轮即可
                            im2, _ = self._grab(hwnd)
                            if self._zw_lit_chest_center(im2, cr) is None:
                                self.log("SUCCESS", f"{label}发光宝箱奖励已领取并关闭弹窗")
                                return
                    return _run

                self._run_timed(f"紫薇宝库 {idx}/5：{tab_key}发光宝箱", _make_chest_step(), hwnd, dry_run)

            # 第四步 & 第五步：日礼包、周礼包免费「领取」
            for idx, tab_key in ((4, "日礼包"), (5, "周礼包")):
                def _make_gift_step(k=tab_key):
                    def _run(_h, _d):
                        ref = dict(self.ZW_LEFT_MENU)[k]
                        if not self._zw_click_left_tab(hwnd, dry_run, k, ref):
                            self.log("WARN", f"未能切到「{k}」标签，跳过{k}免费奖励")
                            return
                        for _ in range(2):
                            self._check_stop()
                            im, cr = self._grab(hwnd)
                            its = self._ocr(im, roi=self._scale_roi((670, 480, 440, 410), cr))
                            lq = [x for x in its if _compact(getattr(x, "text", "")) == "领取" and self._btn_is_enabled_color(im, int(x.center_x), int(x.center_y))]
                            if not lq:
                                self.log("INFO", f"{k}页无「领取」按钮（免费奖励已领过），直接跳过")
                                return
                            # 优先免费礼包位 (787,705) 附近的「领取」
                            rx_c, ry_c = self._ref_to_client(787, 705, cr)
                            b = min(lq, key=lambda x: (abs(x.center_x - rx_c) + abs(x.center_y - ry_c)))
                            self._click(b.center_x, b.center_y, cr, hwnd, dry_run, f"{k}免费礼包「领取」按钮")
                            self._poll_until(hwnd, self._is_reward_overlay, timeout=2.5, dry_run=dry_run, interval=0.18)
                            self.close_reward_window_fast(hwnd, dry_run, context=f"{k}免费礼包奖励窗")
                            self._sleep(0.3, dry_run=dry_run, scale=False)
                    return _run

                self._run_timed(f"紫薇宝库 {idx}/5：{tab_key}免费奖励", _make_gift_step(), hwnd, dry_run)
        else:
            self.log("WARN", "未能在右侧竖条定位进入「紫薇宝库」，跳过该小任务")

        def _finish(_h, _d):
            im, cr = self._grab(hwnd)
            if not self._is_mxz_main_scene(im, cr):
                mb = self._back_arrow_match(im, cr)
                if mb is not None:
                    self._click(mb.center[0], mb.center[1], cr, hwnd, dry_run, "紫薇宝库左下角「返回」图标回灭星舟主页")
                else:
                    self._click_ref(640, 922, cr, hwnd, dry_run, "紫薇宝库左下返回位回灭星舟主页")
                self._poll_until(hwnd, self._is_mxz_main_scene, timeout=2.8, dry_run=dry_run, interval=0.25)
            self.ensure_mxz_main(hwnd, dry_run, attempts=3)
            self.log("SUCCESS", "紫薇宝库子任务结束，已回到灭星舟主页")

        self._run_timed("紫薇宝库收尾回灭星舟主页", _finish, hwnd, dry_run)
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

    # 所有内置日常任务统一前置「游戏就绪门」：先确保游戏已启动并通过「踏入仙途」进入灭星舟主界面（含弹窗状态），
    # 在此之前只点明确识别到的启动器「启动游戏」和登录页「踏入仙途」按钮，加载/登录过渡画面绝不点鼠标。
    if BUILTIN_MAP.get(builtin_key, {}).get("implemented", False):
        pre_runner = _configure_mxz_runner(executor, settings, dry_run)
        pre_runner._task_key = builtin_key
        try:
            ready_hwnd = pre_runner.ensure_game_ready(hwnd, settings, dry_run)
        except MacroAbort:
            pre_runner.log("WARN", "在游戏启动/登录等待阶段被手动停止（F9 / 停止按钮），未执行任何日常任务点击")
            return {"done": 0, "failed": 0, "executed": 0, "aborted": True, "builtin_key": builtin_key}
        if ready_hwnd is None:
            return {"done": 0, "failed": 1, "executed": 0, "builtin_key": builtin_key}
        hwnd = ready_hwnd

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
            bg_count = max(0, min(20, int(tp_bg.get("biguan_count", BiguanRunner.DEFAULT_MAX_SESSIONS))))
        except Exception:
            bg_count = BiguanRunner.DEFAULT_MAX_SESSIONS
        try:
            runner.run_biguan_daily(hwnd, dry_run, max_sessions=bg_count)
            runner._check_stop()
        except MacroAbort:
            runner.log("WARN", "任务已被手动停止（F9 / 停止按钮），立即停止后续所有操作与点击")
            return {"done": 0, "failed": 0, "executed": 0, "aborted": True, "builtin_key": builtin_key}
        return {"done": 1, "failed": 0, "executed": 1, "builtin_key": builtin_key}

    if builtin_key == "df_lilian":
        runner = _configure_mxz_runner(executor, settings, dry_run, runner=DailyLilianRunner(executor))
        runner._task_key = builtin_key
        title = BUILTIN_MAP[builtin_key]["name"]
        runner.log("INFO", f"========== 开始内置任务：{title} ==========")
        tp_ll = settings.get("task_params") or {}
        try:
            xs_cnt = max(0, min(10, int(tp_ll.get("xiushan_count", 1))))
        except Exception:
            xs_cnt = 1
        try:
            rf_cnt = max(0, min(10, int(tp_ll.get("zm_refresh_count", 1))))
        except Exception:
            rf_cnt = 1
        try:
            runner.run_lilian_daily(hwnd, dry_run, xiushan_count=xs_cnt, zm_refresh_count=rf_cnt)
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

    if builtin_key in ("zm_xiushan", "zm_task", "zm_daily"):
        runner = _configure_mxz_runner(executor, settings, dry_run, runner=ZongmenDailyRunner(executor))
        runner._task_key = builtin_key
        tp_zm = dict(settings.get("task_params") or {})
        try:
            xs_cnt = max(0, min(10, int(tp_zm.get("xiushan_count", 3 if builtin_key != "zm_daily" else 3))))
        except Exception:
            xs_cnt = 3
        try:
            rf_cnt = max(0, min(10, int(tp_zm.get("zm_refresh_count", 1))))
        except Exception:
            rf_cnt = 1
        title = BUILTIN_MAP[builtin_key]["name"]
        runner.log("INFO", f"========== 开始内置任务：{title} ==========")
        try:
            if builtin_key == "zm_xiushan":
                runner.run_zm_xiushan_daily(hwnd, dry_run, xs_cnt)
            elif builtin_key == "zm_task":
                runner.run_zm_task_from_zongmen_daily(hwnd, dry_run, rf_cnt)
            else:
                runner.run_zm_xiushan_daily(hwnd, dry_run, xs_cnt)
                runner.run_zm_task_from_zongmen_daily(hwnd, dry_run, rf_cnt)
            runner._check_stop()
        except MacroAbort:
            runner.log("WARN", "任务已被手动停止（F9 / 停止按钮），立即停止后续所有操作与点击")
            return {"done": 0, "failed": 0, "executed": 0, "aborted": True, "builtin_key": builtin_key}
        return {"done": 1, "failed": 0, "executed": 1, "builtin_key": builtin_key}

    if builtin_key in ("sign_changsheng", "sign_yumo", "sign_ziwei", "sign_daily"):
        runner = _configure_mxz_runner(executor, settings, dry_run, runner=SignInDailyRunner(executor))
        runner._task_key = builtin_key
        title = BUILTIN_MAP[builtin_key]["name"]
        runner.log("INFO", f"========== 开始内置任务：{title} ==========")
        try:
            if builtin_key == "sign_changsheng":
                runner.run_changsheng_signin(hwnd, dry_run)
            elif builtin_key == "sign_yumo":
                runner.run_yumo_daily(hwnd, dry_run)
            elif builtin_key == "sign_ziwei":
                runner.run_ziwei_vault(hwnd, dry_run)
            else:
                runner.run_changsheng_signin(hwnd, dry_run)
                runner.run_yumo_daily(hwnd, dry_run)
                runner.run_ziwei_vault(hwnd, dry_run)
            runner._check_stop()
        except MacroAbort:
            runner.log("WARN", "任务已被手动停止（F9 / 停止按钮），立即停止后续所有操作与点击")
            return {"done": 0, "failed": 0, "executed": 0, "aborted": True, "builtin_key": builtin_key}
        return {"done": 1, "failed": 0, "executed": 1, "builtin_key": builtin_key}

    meta = BUILTIN_MAP.get(builtin_key)
    name = meta["name"] if meta else builtin_key
    raise BuiltinTaskError(f"内置任务「{name}」尚未开放执行")
