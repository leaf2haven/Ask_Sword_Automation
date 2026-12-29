"""大功能：设置与须知（窗口分辨率、日志自动弹出、自愿捐赠、免责声明与开源链接）。"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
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
    QVBoxLayout,
    QWidget,
)

from ...config import APP_VERSION, save_settings
from ..theme import PALETTES, ASSETS_DIR
from ..widgets import STICKER_BIG_SIZE, ToggleSwitch, panel_card, sticker_label, title

GITHUB_URL = "https://github.com/leaf2haven/Ask_Sword_Automation"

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
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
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
        vc_l.addLayout(vc_txt, 1)
        vc_l.addWidget(sticker_label("乖巧.png", STICKER_BIG_SIZE), 0)
        ll.addWidget(ver_card)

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
        lbl_auto_sub = QLabel("开启后点击「一键执行」，若底部日志收起或日志窗口被隐藏，会自动弹出展开运行日志。")
        lbl_auto_sub.setObjectName("mutedLabel")
        lbl_auto_sub.setWordWrap(True)
        lbl_auto_sub.setMinimumWidth(0)
        log_txt_col.addWidget(lbl_auto_title)
        log_txt_col.addWidget(lbl_auto_sub)
        log_l.addLayout(log_txt_col, 1)
        self.sw_auto_log = ToggleSwitch(checked=bool(getattr(ctx, "settings", {}).get("auto_pop_log_on_run", True)))
        self.sw_auto_log.setToolTip("打开：一键执行时自动弹出日志窗口；关闭：保持当前日志显示状态不变")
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

        self.lbl_star = QLabel("请给我的项目点个 star 好吗？ 拜托拜托啦~ (｡•́︿•̀｡) ✨")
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
