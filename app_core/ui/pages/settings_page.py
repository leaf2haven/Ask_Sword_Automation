"""大功能：设置与须知（窗口分辨率、日志自动弹出、自愿捐赠、使用教程、检查更新与免责声明）。"""
from __future__ import annotations

import re
import threading
import urllib.request
from pathlib import Path

from PySide6.QtCore import QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ...config import APP_VERSION, ROOT_DIR, save_settings
from ..theme import PALETTES, ASSETS_DIR
from ..widgets import STICKER_BIG_SIZE, ToggleSwitch, panel_card, sticker_label, title

GITHUB_URL = "https://github.com/leaf2haven/Ask_Sword_Automation"
# GitHub 远端 config.py 中的 APP_VERSION 常量作为版本真源：作者只需推送新版代码并改 APP_VERSION 即发布新版本，
# 无需手动创建 Release。首选 api.github.com Contents 接口（国内访问 raw.githubusercontent.com 常被重置而 api.github.com 稳定可达），
# 其后依次回退 raw 与 jsDelivr，任一源拿到版本号即成功。
UPDATE_CHECK_URLS = [
    "https://api.github.com/repos/leaf2haven/Ask_Sword_Automation/contents/app_core/config.py?ref=main",
    "https://raw.githubusercontent.com/leaf2haven/Ask_Sword_Automation/main/app_core/config.py",
    "https://cdn.jsdelivr.net/gh/leaf2haven/Ask_Sword_Automation@main/app_core/config.py",
]
TUTORIAL_FILE_PATH = ROOT_DIR / "docs" / "使用教程.md"


def parse_app_version_from_source(text: str) -> str | None:
    m = re.search(r'APP_VERSION\s*=\s*["\']([^"\']+)["\']', str(text or ""))
    return m.group(1).strip() if m else None


def version_tuple(v: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(v or ""))]
    return tuple(nums or [0])


def compare_versions(a: str, b: str) -> int:
    ta, tb = list(version_tuple(a)), list(version_tuple(b))
    n = max(len(ta), len(tb))
    ta += [0] * (n - len(ta))
    tb += [0] * (n - len(tb))
    return (ta > tb) - (ta < tb)


def fetch_remote_app_version(timeout: float = 6.0, urls: list[str] | None = None) -> str | None:
    import base64
    import json

    for url in (urls if urls is not None else UPDATE_CHECK_URLS):
        try:
            headers = {
                "User-Agent": "AskSwordHelper-UpdateChecker/1.0",
                "Cache-Control": "no-cache",
            }
            is_api = "api.github.com" in url
            if is_api:
                headers["Accept"] = "application/vnd.github+json"
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read(262144)
            if is_api:
                payload = json.loads(body.decode("utf-8", errors="ignore"))
                b64 = str(payload.get("content", "") or "").replace("\n", "").replace("\r", "")
                raw = base64.b64decode(b64).decode("utf-8", errors="ignore") if b64 else ""
            else:
                raw = body.decode("utf-8", errors="ignore")
            ver = parse_app_version_from_source(raw)
            if ver:
                return ver
        except Exception:
            continue
    return None

# 预设窗口分辨率：(显示标签, 宽, 高)
WINDOW_PRESETS = [
    ("640 × 640", 640, 640),
    ("800 × 640", 800, 640),
    ("960 × 680（默认）", 960, 680),
    ("1080 × 760", 1080, 760),
    ("1280 × 860", 1280, 860),
]


def _accordion_btn(text: str, checked: bool = False) -> QPushButton:
    b = QPushButton(f"{'▾' if checked else '▸'}  {text}")
    b.setProperty("accordion", True)
    b.setCheckable(True)
    b.setChecked(bool(checked))
    b.setMinimumHeight(48)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b._base_label = text  # type: ignore[attr-defined]
    return b


def _set_accordion_text(b, text: str, expanded: bool) -> None:
    b.setText(f"{'▾' if expanded else '▸'}  {text}")


class SettingsPage(QWidget):
    # 后台线程完成检查后通过 Qt 信号回主线程更新界面（参数：远端版本字符串，空串表示检查失败）
    _update_check_done = Signal(str)

    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._checking_update = False
        self.last_update_state = "idle"
        self.remote_version: str | None = None
        self._ui_mode = getattr(ctx, "_ui_theme", "light") if getattr(ctx, "_ui_theme", "light") in ("dark", "light") else "light"

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.page_scroll = QScrollArea()
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.page_scroll.setMinimumWidth(0)
        self.page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        page_w = QWidget()
        page_w.setMinimumWidth(0)
        ll = QVBoxLayout(page_w)
        ll.setContentsMargins(22, 14, 22, 24)
        ll.setSpacing(12)

        # 顶部一行小提示 + 角落小贴纸（静态装饰）
        intro_row = QHBoxLayout()
        intro_row.setSpacing(10)
        intro_lbl = QLabel("在这里调整窗口尺寸与日志行为，也可以随手给作者投喂一颗糖 (｡･ω･｡)")
        intro_lbl.setObjectName("mutedLabel")
        intro_lbl.setWordWrap(True)
        intro_lbl.setMinimumWidth(0)
        intro_row.addWidget(intro_lbl, 1)
        ll.addLayout(intro_row)

        # 软件版本卡：显示当前版本号（仅作者明确要求更换版本时才更新），右侧配统一大档贴纸
        ver_card = QFrame()
        ver_card.setProperty("panel", True)
        ver_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        vc_l = QHBoxLayout(ver_card)
        vc_l.setContentsMargins(16, 10, 14, 10)
        vc_l.setSpacing(12)
        vc_txt = QVBoxLayout()
        vc_txt.setSpacing(5)
        ver_top = QHBoxLayout()
        ver_top.setSpacing(10)
        lbl_ver_cap = QLabel("当前软件版本")
        lbl_ver_cap.setStyleSheet("font-size:14px; font-weight:bold; background:transparent;")
        self.lbl_version_badge = QLabel(f"v{APP_VERSION}")
        self.lbl_version_badge.setToolTip(f"当前软件版本号：{APP_VERSION}（仅在作者明确更换版本时更新）")
        self.lbl_version_badge.setFixedHeight(30)
        self.lbl_version_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_version_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        ver_top.addWidget(lbl_ver_cap)
        ver_top.addWidget(self.lbl_version_badge, 0)
        ver_top.addStretch(1)
        vc_txt.addLayout(ver_top)
        lbl_ver_note = QLabel("版本号由作者统一维护，仅在发布新版本时更新")
        lbl_ver_note.setObjectName("mutedLabel")
        lbl_ver_note.setWordWrap(True)
        lbl_ver_note.setMinimumWidth(0)
        vc_txt.addWidget(lbl_ver_note)

        # 检查更新按钮与结果展示行（版本卡内部下方）
        upd_row = QHBoxLayout()
        upd_row.setSpacing(10)
        self.btn_check_update = QPushButton("检查更新")
        self.btn_check_update.setProperty("role", "primary")
        self.btn_check_update.setMinimumHeight(32)
        self.btn_check_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_check_update.setToolTip("连接 GitHub 仓库对比最新发布版本号（启动时也会自动静默检查一次）")
        self.btn_check_update.clicked.connect(lambda _c=False: self.check_update(silent=False))
        upd_row.addWidget(self.btn_check_update, 0)
        self.lbl_update_status = QLabel("启动时会自动静默检查 GitHub 新版本，也可点此手动检查")
        self.lbl_update_status.setObjectName("mutedLabel")
        self.lbl_update_status.setWordWrap(True)
        self.lbl_update_status.setMinimumWidth(0)
        self.lbl_update_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.lbl_update_status.setOpenExternalLinks(True)
        upd_row.addWidget(self.lbl_update_status, 1)
        vc_txt.addLayout(upd_row)
        vc_l.addLayout(vc_txt, 1)
        vc_l.addWidget(sticker_label("乖巧.png", STICKER_BIG_SIZE), 0)
        ll.addWidget(ver_card)
        self._update_check_done.connect(self._on_update_check_result)

        # ===== 1. 横长条：窗口大小设置（点击展开/收回） =====
        self.b_bar_win = _accordion_btn("窗口大小设置", checked=False)
        self.b_bar_win.toggled.connect(self._toggle_win_body)
        ll.addWidget(self.b_bar_win)

        self.w_win_body = panel_card(margins=(16, 14, 16, 14), spacing=10)
        wl = self.w_win_body.layout()

        srow = QHBoxLayout()
        srow.setSpacing(8)
        # 二级列表选择按钮：普通圆角按钮
        self.b_preset = QPushButton("窗口分辨率 ▾")
        self.b_preset.setCheckable(True)
        self.b_preset.setChecked(False)
        self.b_preset.setMinimumHeight(34)
        self.b_preset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.b_preset.setToolTip("点击展开预设窗口分辨率列表；选择一项后自动填入宽高并收回列表")
        self.b_preset.toggled.connect(self._on_preset_btn_toggled)
        srow.addWidget(self.b_preset)

        srow.addWidget(QLabel("宽:"))
        self.sp_win_w = QSpinBox(minimum=480, maximum=2560)
        self.sp_win_w.setValue(int(getattr(ctx, "width", lambda: 960)()))
        self.sp_win_w.setFixedWidth(108)
        self.sp_win_w.setToolTip("自定义窗口宽度（像素），修改后点右侧「应用」生效")
        srow.addWidget(self.sp_win_w)

        srow.addWidget(QLabel("高:"))
        self.sp_win_h = QSpinBox(minimum=480, maximum=1800)
        self.sp_win_h.setValue(int(getattr(ctx, "height", lambda: 680)()))
        self.sp_win_h.setFixedWidth(108)
        self.sp_win_h.setToolTip("自定义窗口高度（像素），修改后点右侧「应用」生效")
        srow.addWidget(self.sp_win_h)

        self.b_apply_size = QPushButton("应用")
        self.b_apply_size.setProperty("role", "primary")
        self.b_apply_size.setMinimumHeight(34)
        self.b_apply_size.setCursor(Qt.CursorShape.PointingHandCursor)
        self.b_apply_size.clicked.connect(self.apply_custom_size)
        srow.addWidget(self.b_apply_size)
        srow.addStretch(1)
        wl.addLayout(srow)

        # 预设分辨率二级列表：默认收起，位于左按钮下方
        self.preset_list = QListWidget()
        self.preset_list.setMinimumWidth(0)
        self.preset_list.setFixedWidth(236)
        for label_txt, w, h in WINDOW_PRESETS:
            it = QListWidgetItem(label_txt)
            it.setData(Qt.ItemDataRole.UserRole, (w, h))
            it.setSizeHint(__import__("PySide6.QtCore", fromlist=["QSize"]).QSize(200, 34))
            self.preset_list.addItem(it)
        self.preset_list.setFixedHeight(len(WINDOW_PRESETS) * 36 + 12)
        self.preset_list.itemClicked.connect(self._on_preset_clicked)
        self.preset_list.setVisible(False)
        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.addWidget(self.preset_list)
        preset_row.addStretch(1)
        wl.addLayout(preset_row)

        self.lbl_size_msg = QLabel(f"提示：选择预设分辨率会自动填入宽高并立即调整窗口；也可以手动输入宽高后点「应用」。当前窗口：{ctx.width()} × {ctx.height()}")
        self.lbl_size_msg.setObjectName("mutedLabel")
        self.lbl_size_msg.setWordWrap(True)
        self.lbl_size_msg.setMinimumWidth(0)
        wl.addWidget(self.lbl_size_msg)
        self.w_win_body.setVisible(False)
        ll.addWidget(self.w_win_body)

        # ===== 2. 日志弹出开关（右滑动按钮） =====
        log_card = QFrame()
        log_card.setProperty("panel", True)
        log_card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        log_l = QHBoxLayout(log_card)
        log_l.setContentsMargins(16, 12, 16, 12)
        log_l.setSpacing(12)
        log_txt_col = QVBoxLayout()
        log_txt_col.setSpacing(3)
        lbl_auto_title = QLabel("点击一键执行时弹出日志窗口")
        lbl_auto_title.setStyleSheet("font-size:14px; font-weight:bold; background:transparent;")
        lbl_auto_sub = QLabel("开启后点击「一键执行」，会自动弹出独立置顶的运行日志小窗口显示实时运行日志。")
        lbl_auto_sub.setObjectName("mutedLabel")
        lbl_auto_sub.setWordWrap(True)
        lbl_auto_sub.setMinimumWidth(0)
        log_txt_col.addWidget(lbl_auto_title)
        log_txt_col.addWidget(lbl_auto_sub)
        log_l.addLayout(log_txt_col, 1)
        self.sw_auto_log = ToggleSwitch(checked=bool(getattr(ctx, "settings", {}).get("auto_pop_log_on_run", True)))
        self.sw_auto_log.setToolTip("打开：一键执行时自动弹出置顶的运行日志小窗口；关闭：保持当前日志窗口状态不变")
        self.sw_auto_log.toggled.connect(self._on_auto_log_toggled)
        log_l.addWidget(self.sw_auto_log, 0)
        ll.addWidget(log_card)

        # ===== 3. 横长条：自愿捐赠（点击展开收款二维码与贴纸） =====
        self.b_bar_donate = _accordion_btn("自愿捐赠 · 请作者吃颗糖", checked=False)
        self.b_bar_donate.toggled.connect(self._toggle_donate_body)
        ll.addWidget(self.b_bar_donate)

        self.w_donate_body = panel_card(margins=(18, 16, 18, 16), spacing=12)
        dl = self.w_donate_body.layout()
        qr_row = QHBoxLayout()
        qr_row.setSpacing(18)
        qr_row.setAlignment(Qt.AlignmentFlag.AlignCenter)
        qr_row.addStretch(1)
        self.st_left = sticker_label("谢谢老板.png", STICKER_BIG_SIZE)
        self.lbl_qr = QLabel()
        self.lbl_qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        qr_pm = QPixmap(str(ASSETS_DIR / "donation_qr.png"))
        # 展示尺寸适中清晰，二维码像素无损缩放（文件本身不做二次有损压缩）
        self.lbl_qr.setPixmap(qr_pm.scaledToWidth(236, Qt.TransformationMode.SmoothTransformation))
        self.lbl_qr.setStyleSheet("background: transparent; border: none;")
        qr_row.addWidget(self.st_left)
        qr_row.addWidget(self.lbl_qr)
        self.st_right = sticker_label("道友对我真好.png", STICKER_BIG_SIZE)
        qr_row.addWidget(self.st_right)
        qr_row.addStretch(1)
        dl.addLayout(qr_row)

        self.lbl_donate_thanks = QLabel("谢谢道友支持，请你吃糖糖~ 您的支持是开源作者的最大动力 (๑˘ ³˘)♡")
        self.lbl_donate_thanks.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_donate_thanks.setWordWrap(True)
        self.lbl_donate_thanks.setStyleSheet("font-size:14px; font-weight:bold; background:transparent;")
        dl.addWidget(self.lbl_donate_thanks)
        tip_qr = QLabel("（支付宝扫码自愿捐赠，完全自愿，不影响任何功能使用）")
        tip_qr.setObjectName("mutedLabel")
        tip_qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dl.addWidget(tip_qr)
        self.w_donate_body.setVisible(False)
        ll.addWidget(self.w_donate_body)

        # ===== 3.5 横长条：使用教程（内容读自外部可编辑文档 docs/使用教程.md） =====
        self.b_bar_tutorial = _accordion_btn("使用教程", checked=False)
        self.b_bar_tutorial.toggled.connect(self._toggle_tutorial_body)
        ll.addWidget(self.b_bar_tutorial)

        self.w_tutorial_body = panel_card(margins=(16, 14, 16, 14), spacing=10)
        tl = self.w_tutorial_body.layout()
        t_head = QHBoxLayout()
        t_head.setSpacing(10)
        self.lbl_tutorial_path = QLabel(f"教程内容来自外部文档：docs/{TUTORIAL_FILE_PATH.name}（可直接用记事本编辑后点右侧刷新）")
        self.lbl_tutorial_path.setObjectName("mutedLabel")
        self.lbl_tutorial_path.setWordWrap(True)
        self.lbl_tutorial_path.setMinimumWidth(0)
        t_head.addWidget(self.lbl_tutorial_path, 1)
        self.b_reload_tutorial = QPushButton("重新读取教程")
        self.b_reload_tutorial.setMinimumHeight(32)
        self.b_reload_tutorial.setCursor(Qt.CursorShape.PointingHandCursor)
        self.b_reload_tutorial.clicked.connect(self.load_tutorial)
        t_head.addWidget(self.b_reload_tutorial, 0)
        tl.addLayout(t_head)

        self.tutorial_view = QTextBrowser()
        self.tutorial_view.setOpenExternalLinks(False)
        self.tutorial_view.setMinimumHeight(380)
        self.tutorial_view.setMaximumHeight(460)
        self.tutorial_view.setMinimumWidth(0)
        self.tutorial_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.tutorial_view.setFixedHeight(420)
        tl.addWidget(self.tutorial_view)
        self.w_tutorial_body.setVisible(False)
        ll.addWidget(self.w_tutorial_body)

        # ===== 4. 免责声明与开源仓库 =====
        disc_card = panel_card(margins=(18, 14, 18, 16), spacing=9)
        cl = disc_card.layout()
        head_row = QHBoxLayout()
        head_row.addWidget(title("免责声明与开源说明"))
        head_row.addStretch(1)
        head_row.addWidget(sticker_label("严肃.png", STICKER_BIG_SIZE))
        cl.addLayout(head_row)

        disclaimer_items = [
            ("1. 学习用途", "本项目仅用于 Python / PySide6 界面开发与 Windows 自动化技术的学习研究，并已在 GitHub 上免费开源分享。"),
            ("2. 非商业与版权", "请自觉尊重开源协议，不要用于商业售卖、收费代练或非法牟利；软件涉及的游戏图标、表情包与画面素材版权归原游戏厂商所有，仅供交流学习使用，如涉及侵权请联系删除。"),
            ("3. 使用风险自负", "本软件通过模拟鼠标键盘与图像识别自动运行，请使用者自行遵守游戏用户协议与当地法律法规；使用自动化脚本存在账号处罚、数据异常等潜在风险，作者不对因使用本软件造成的账号封禁、虚拟物品或财产损失承担任何责任。"),
            ("4. 现状提供", "软件按「现状」提供，不保证所有功能在任何分辨率或游戏版本下始终准确无误。正式挂机前建议先用「试运行」熟悉规则，并自行备份宏配置。"),
            ("5. 理性交流", "欢迎到 GitHub Issues 反馈 Bug 与建议；本项目为个人业余时间维护，不提供实时客服或强制更新义务。"),
        ]
        self._disc_labels = []
        for head, body in disclaimer_items:
            lb = QLabel(f"{head}：{body}")
            lb.setWordWrap(True)
            lb.setMinimumWidth(0)
            lb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            cl.addWidget(lb)
            self._disc_labels.append(lb)

        cl.addSpacing(4)
        # 底部左栏紧凑排链接与 star 请求，右侧配一只 120px 委屈求 Star 贴纸
        gh_star_row = QHBoxLayout()
        gh_star_row.setSpacing(12)
        gh_left_col = QVBoxLayout()
        gh_left_col.setSpacing(8)
        gh_row = QHBoxLayout()
        gh_row.setSpacing(8)
        self.lbl_gh_icon = QLabel()
        self.lbl_gh_icon.setFixedSize(24, 24)
        self.lbl_gh_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_gh_icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.lbl_gh_icon.setStyleSheet("background: transparent; border: none;")
        self.lbl_gh_url = QLabel()
        self.lbl_gh_url.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.lbl_gh_url.setOpenExternalLinks(True)
        self.lbl_gh_url.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lbl_gh_url.setToolTip("点击在默认浏览器打开 GitHub 开源仓库")
        gh_row.addWidget(self.lbl_gh_icon, 0)
        gh_row.addWidget(self.lbl_gh_url, 0)
        gh_row.addStretch(1)
        gh_left_col.addLayout(gh_row)

        self.lbl_star = QLabel("请给我的项目点个 star 好吗？ (๑˘ ³˘)♡")
        self.lbl_star.setWordWrap(True)
        self.lbl_star.setStyleSheet("font-size:14px; font-weight:bold; background:transparent;")
        gh_left_col.addWidget(self.lbl_star)
        gh_star_row.addLayout(gh_left_col, 1)
        gh_star_row.addWidget(sticker_label("委屈.png", STICKER_BIG_SIZE), 0)
        cl.addLayout(gh_star_row)
        ll.addWidget(disc_card)
        ll.addStretch(1)

        self.page_scroll.setWidget(page_w)
        root.addWidget(self.page_scroll, 1)

        self.apply_theme(self._ui_mode)

    # ---------- 交互与逻辑 ----------
    def _toggle_win_body(self, on: bool) -> None:
        self.w_win_body.setVisible(bool(on))
        _set_accordion_text(self.b_bar_win, "窗口大小设置", bool(on))
        if not on and self.b_preset.isChecked():
            self.b_preset.setChecked(False)

    def _on_preset_btn_toggled(self, on: bool) -> None:
        self.preset_list.setVisible(bool(on))
        self.b_preset.setText("窗口分辨率 ▴" if on else "窗口分辨率 ▾")

    def _on_preset_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, (tuple, list)) and len(data) == 2:
            w, h = int(data[0]), int(data[1])
            self.sp_win_w.setValue(w)
            self.sp_win_h.setValue(h)
            # 选择分辨率后立即应用一次，随后自动收回二级列表
            self.apply_window_size(w, h)
        self.b_preset.setChecked(False)

    def apply_custom_size(self) -> None:
        self.apply_window_size(int(self.sp_win_w.value()), int(self.sp_win_h.value()))

    def apply_window_size(self, w: int, h: int) -> bool:
        ctx = self.ctx
        min_w = max(600, int(getattr(ctx, "minimumWidth", lambda: 600)()))
        min_h = max(480, int(getattr(ctx, "minimumHeight", lambda: 480)()))
        w = max(min_w, min(int(w), 2560))
        h = max(min_h, min(int(h), 1800))
        self.sp_win_w.setValue(w)
        self.sp_win_h.setValue(h)
        if ctx.isMinimized():
            ctx.showNormal()
        ctx.resize(w, h)

        def _report():
            self.lbl_size_msg.setText(
                f"已应用窗口尺寸（当前实际 {ctx.width()} × {ctx.height()}）。如需微调可直接改上方宽高后点「应用」。"
            )

        QTimer.singleShot(0, _report)
        return True

    def _on_auto_log_toggled(self, on: bool) -> None:
        if not hasattr(self.ctx, "settings"):
            return
        self.ctx.settings["auto_pop_log_on_run"] = bool(on)
        try:
            save_settings(self.ctx.settings)
        except Exception:
            pass

    def _toggle_donate_body(self, on: bool) -> None:
        self.w_donate_body.setVisible(bool(on))
        _set_accordion_text(self.b_bar_donate, "自愿捐赠 · 请作者吃颗糖", bool(on))

    def _toggle_tutorial_body(self, on: bool) -> None:
        self.w_tutorial_body.setVisible(bool(on))
        _set_accordion_text(self.b_bar_tutorial, "使用教程", bool(on))
        if on:
            self.load_tutorial()

    def open_tutorial(self) -> None:
        """供顶部「使用教程」按钮调用：跳转到设置与须知页并展开使用教程横条、滚动到可见位置。"""
        if self.b_bar_tutorial.isChecked():
            self.b_bar_tutorial.setChecked(True)
            self.load_tutorial()
        else:
            self.b_bar_tutorial.setChecked(True)

        def _scroll_to_tutorial():
            try:
                sb = self.page_scroll.verticalScrollBar()
                sb.setValue(max(0, self.b_bar_tutorial.mapTo(self.page_scroll.widget(), QPoint(0, 0)).y() - 24))
                self.page_scroll.ensureWidgetVisible(self.b_bar_tutorial, 10, 40)
            except Exception:
                pass

        QTimer.singleShot(40, _scroll_to_tutorial)

    def load_tutorial(self) -> None:
        p = TUTORIAL_FILE_PATH
        try:
            if not p.exists():
                p2 = Path.cwd() / "docs" / "使用教程.md"
                if p2.exists():
                    p = p2
            if p.exists():
                md = p.read_text(encoding="utf-8-sig")
                if hasattr(self.tutorial_view, "setMarkdown"):
                    self.tutorial_view.setMarkdown(md)
                else:
                    self.tutorial_view.setPlainText(md)
            else:
                msg = f"未找到教程文档：{p}\n请在 docs 文件夹下新建「使用教程.md」并写入教程内容后点击「重新读取教程」。"
                self.tutorial_view.setPlainText(msg)
        except Exception as e:
            self.tutorial_view.setPlainText(f"读取教程文档失败：{e}")

    # ---------- GitHub 版本检查 ----------
    def check_update(self, silent: bool = False, fetcher=None) -> bool:
        """检查 GitHub 上 config.py 的 APP_VERSION 是否与本地一致；后台线程请求不卡 UI，失败仅显示在标签不弹窗。"""
        if self._checking_update:
            return False
        self._checking_update = True
        self.last_update_state = "checking"
        self.btn_check_update.setEnabled(False)
        self.btn_check_update.setText("检查中…")
        self._apply_update_label_style("muted")
        self.lbl_update_status.setText("正在连接 GitHub 获取最新版本信息…")

        fetch_fn = fetcher or fetch_remote_app_version

        def _worker():
            try:
                ver = fetch_fn()
            except Exception:
                ver = None
            self._update_check_done.emit(str(ver or ""))

        threading.Thread(target=_worker, daemon=True, name="UpdateCheckThread").start()
        return True

    def _on_update_check_result(self, remote_ver: str) -> None:
        self._checking_update = False
        self.btn_check_update.setEnabled(True)
        self.btn_check_update.setText("检查更新")
        remote_ver = (remote_ver or "").strip()
        if not remote_ver:
            self.remote_version = None
            self.last_update_state = "fail"
            self._apply_update_label_style("warn")
            self.lbl_update_status.setText("检查更新失败（可能是当前网络无法连接 GitHub，不影响正常使用，可稍后点「检查更新」重试）")
            return
        self.remote_version = remote_ver
        cmp_res = compare_versions(remote_ver, APP_VERSION)
        if cmp_res > 0:
            self.last_update_state = "new"
            self._apply_update_label_style("new")
            self.lbl_update_status.setText(
                f'发现新版本 v{remote_ver}！当前为 v{APP_VERSION}，请前往 GitHub 获取最新开源代码：'
                f'<a href="{GITHUB_URL}" style="color:#22c55e; text-decoration:underline; font-weight:bold;">{GITHUB_URL}</a>'
            )
        else:
            self.last_update_state = "latest"
            self._apply_update_label_style("ok")
            self.lbl_update_status.setText(f"当前已是最新版本（本地 v{APP_VERSION} / 远端 v{remote_ver}）")

    def _apply_update_label_style(self, kind: str) -> None:
        p = PALETTES[self._ui_mode]
        color = p["muted"]
        if kind == "ok":
            color = "#16a34a" if self._ui_mode == "light" else "#4ade80"
        elif kind == "new":
            color = "#16a34a" if self._ui_mode == "light" else "#4ade80"
        elif kind == "warn":
            color = "#d97706" if self._ui_mode == "light" else "#fbbf24"
        self.lbl_update_status.setStyleSheet(f"font-size:12px; background:transparent; color:{color};")

    def apply_theme(self, mode: str) -> None:
        self._ui_mode = mode if mode in ("dark", "light") else "light"
        p = PALETTES[self._ui_mode]
        icon_name = "github_icon_dark.png" if self._ui_mode == "dark" else "github_icon_light.png"
        pm = QPixmap(str(ASSETS_DIR / icon_name))
        if not pm.isNull():
            self.lbl_gh_icon.setPixmap(pm.scaled(20, 20, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self.lbl_gh_url.setText(
            f'<a href="{GITHUB_URL}" style="color:{p["accent"]}; text-decoration:underline; font-weight:bold;">{GITHUB_URL}</a>'
        )
        self.lbl_gh_url.setStyleSheet(f'font-size:14px; font-weight:bold; background:transparent; color:{p["accent"]};')
        self.lbl_version_badge.setStyleSheet(
            f"background:{p['accent_bg']}; color:#ffffff; font-size:15px; font-weight:bold; "
            "border-radius:8px; padding:2px 14px;"
        )
        for lb in self._disc_labels:
            lb.setStyleSheet(f"color:{p['text']}; font-size:13px; background:transparent;")
        self.tutorial_view.setStyleSheet(
            f"QTextBrowser {{ background:{p['input_bg']}; color:{p['text']}; border:1px solid {p['border']}; "
            "border-radius:8px; padding:12px 14px; font-size:14px; line-height:150%; }}"
        )
        self._apply_update_label_style({"new": "new", "latest": "ok", "fail": "warn"}.get(self.last_update_state, "muted"))
