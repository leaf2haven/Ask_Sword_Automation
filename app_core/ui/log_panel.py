"""运行日志与步骤耗时面板：支持停靠在 APP 底部或独立为置顶悬浮窗（不被游戏遮挡）。

界面风格：仿 Windows 11 设置（扁平、少边框、细分隔线、低干扰按钮层级、可展开列表）。
"""
from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer, Signal
from .theme import PALETTES
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)


def set_win32_click_through(widget, enable: bool) -> None:
    """只切换 Windows 原生 WS_EX_TRANSPARENT 位，实现鼠标点击穿透到下层游戏窗口。

    切勿改动 WS_EX_LAYERED：半透明窗口的分层样式由 Qt setWindowOpacity 管理，手动删掉会导致黑底！
    """
    enable = bool(enable)
    if sys.platform != "win32":
        return
    try:
        import ctypes
        import ctypes.wintypes as w

        user32 = ctypes.windll.user32
        if not getattr(user32, "_asa_gwl_sig_ready", False):
            user32.GetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int]
            user32.GetWindowLongPtrW.restype = ctypes.c_longlong
            user32.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_longlong]
            user32.SetWindowLongPtrW.restype = ctypes.c_longlong
            user32.SetWindowPos.argtypes = [w.HWND, w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT]
            user32.SetWindowPos.restype = w.BOOL
            user32._asa_gwl_sig_ready = True
        hwnd = int(widget.winId())
        cur = int(user32.GetWindowLongPtrW(hwnd, -20))  # GWL_EXSTYLE
        new = (cur | 0x00000020) if enable else (cur & ~0x00000020)  # 只动 WS_EX_TRANSPARENT
        if new != cur:
            user32.SetWindowLongPtrW(hwnd, -20, new)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
        widget.update()
    except Exception:
        pass


def _fmt_clock(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    m = int(seconds // 60)
    s = seconds - m * 60
    return f"{m:02d}:{s:04.1f}"


class RunLogPanel(QWidget):
    """可复用日志控件（同一实例在底部容器与独立悬浮窗之间重挂载，日志与列表不丢失）。"""

    def __init__(self, controller, parent=None) -> None:
        super().__init__(parent)
        self.ctx = controller
        self.setObjectName("logPanelRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._mode = "docked"  # docked / floating / hidden_float / hidden_dock
        self._body_visible = True
        self._task_rows: dict[int, QTreeWidgetItem] = {}
        self._task_meta: dict[int, dict] = {}
        self._summary_rows: dict[int, QTreeWidgetItem] = {}
        self._active_seq: int | None = None
        self._steps_expanded = True
        self._ui_mode = "dark"
        self._last_end_status = ""

        settings = getattr(controller, "settings", {}) or {}
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 7, 8, 8)
        root.setSpacing(5)

        # ===== 极简顶栏：左侧计时（紧凑）+状态灯，右侧「停止(F9) / 用时 / 弹出|收回 / 收起 / 设置」 =====
        top = QHBoxLayout()
        top.setSpacing(3)
        self.lbl_total_time = QLabel("00:00.0")
        self.lbl_total_time.setToolTip("本次运行总用时（从游戏就绪进入场景开始计时）")
        f = QFont("Segoe UI", 13, QFont.Weight.Bold)
        f.setFamilies(["Segoe UI", "Microsoft YaHei UI"])
        self.lbl_total_time.setFont(f)
        self.lbl_total_time.setStyleSheet("color:#60cdff; font-weight:bold; font-size:14px; background:transparent;")
        top.addWidget(self.lbl_total_time)
        # 计时器右侧：当前任务状态圆形指示灯（正在执行亮绿色圆灯，悬停显示详细状态文字；不占顶栏文字宽度）
        self.task_state_dot = QLabel()
        self.task_state_dot.setFixedSize(14, 14)
        top.addSpacing(2)
        top.addWidget(self.task_state_dot)
        top.addSpacing(2)
        top.addStretch(1)
        self._badge_text = "空闲"
        self._set_task_badge("空闲", "#64748b")

        # 顶部醒目 F9 停止按钮：一键执行弹出日志后用户可直接在这里立刻停止鼠标动作
        self.b_stop = QPushButton("停止(F9)")
        self.b_stop.setCursor(Qt.CursorShape.PointingHandCursor)
        self.b_stop.setMinimumHeight(26)
        self.b_stop.setToolTip("立即停止当前任务并清空执行队列（等同于键盘 F9 / 任务页全部停止）")
        self.b_stop.clicked.connect(lambda _c=False: self.ctx.stop_run())
        self._style_stop_btn()
        top.addWidget(self.b_stop)

        self.b_toggle_tasks = QPushButton("用时 ▾")
        self.b_toggle_tasks.setCheckable(True)
        self.b_toggle_tasks.setChecked(False)
        self._style_subtle_btn(self.b_toggle_tasks)
        self.b_toggle_tasks.setToolTip("展开 / 收起「各任务用时」小列表")
        self.b_toggle_tasks.toggled.connect(self._on_task_list_toggled)
        top.addWidget(self.b_toggle_tasks)

        self.b_pop = QPushButton("弹出")
        self._style_subtle_btn(self.b_pop)
        self.b_pop.setToolTip("弹出为游戏上方的独立半透明置顶窗口；独立模式下点击收回 APP 底部")
        self.b_pop.clicked.connect(self._on_pop_or_dock)
        top.addWidget(self.b_pop)

        self.b_toggle_log = QPushButton("收起")
        self._style_subtle_btn(self.b_toggle_log)
        self.b_toggle_log.setToolTip("收起 / 展开下方内容（只留顶栏极简小条）")
        self.b_toggle_log.clicked.connect(self.toggle_body)
        top.addWidget(self.b_toggle_log)

        self.b_settings = QPushButton("设置")
        self.b_settings.setCheckable(True)
        self._style_subtle_btn(self.b_settings)
        self.b_settings.setToolTip("窗口设置：隐藏、收回原位、最小化、大小、透明度等")
        self.b_settings.toggled.connect(self.w_settings_toggle)
        top.addWidget(self.b_settings)
        root.addLayout(top)

        # 极简状态小行：仅在任务运行或暂停时显示，平时隐藏不占高度
        self.w_substatus = QWidget()
        self.w_substatus.setStyleSheet("background:transparent;")
        ss_l = QHBoxLayout(self.w_substatus)
        ss_l.setContentsMargins(2, 0, 2, 0)
        ss_l.setSpacing(10)
        self.lbl_active_task = QLabel("空闲")
        self.lbl_active_task.setStyleSheet("color:#60cdff; font-size:12px; background:transparent;")
        self.lbl_run_info = QLabel("")
        self.lbl_run_info.setObjectName("mutedLabel")
        self.lbl_run_info.setStyleSheet("color:#a8a8a8; font-size:12px; background:transparent;")
        ss_l.addWidget(self.lbl_active_task)
        ss_l.addWidget(self.lbl_run_info, 1)
        self.w_substatus.setVisible(False)
        root.addWidget(self.w_substatus)

        # ===== 紧凑窗口设置面板（小正方形内也不超宽） =====
        self.w_win_settings = QFrame()
        self.w_win_settings.setStyleSheet("QFrame#logWinSettings { background:#26272b; border:1px solid #3a3c42; border-radius:6px; } QLabel { background:transparent; font-size:12px; }")
        self.w_win_settings.setObjectName("logWinSettings")
        ws_l = QVBoxLayout(self.w_win_settings)
        ws_l.setContentsMargins(8, 8, 8, 8)
        ws_l.setSpacing(6)

        # 2×2 紧凑按钮网格
        ws_grid_l = QHBoxLayout()
        ws_grid_l.setSpacing(6)
        self.b_s_hide = QPushButton("隐藏窗口")
        self.b_s_hide.setToolTip("隐藏日志窗口；APP 最下方保留恢复小工具条")
        self.b_s_hide.clicked.connect(lambda: self.ctx.hide_log_window())
        self.b_s_dock = QPushButton("安置回 APP 底部")
        self.b_s_dock.setToolTip("安置回 APP 原先最下方的位置（并收起为小横条）")
        self.b_s_dock.clicked.connect(lambda: self._dock_back_to_app())
        for b in (self.b_s_hide, self.b_s_dock):
            self._style_subtle_btn(b)
            ws_grid_l.addWidget(b, 1)
        ws_l.addLayout(ws_grid_l)

        ws_grid_l2 = QHBoxLayout()
        ws_grid_l2.setSpacing(6)
        self.b_s_min = QPushButton("最小化")
        self.b_s_min.setToolTip("最小化独立日志窗口（从 Windows 任务栏重新点开）")
        self.b_s_min.clicked.connect(lambda: self.ctx.minimize_log_window())
        self.b_s_pop = QPushButton("弹出独立窗口")
        self.b_s_pop.clicked.connect(lambda: self.ctx.pop_log_panel())
        for b in (self.b_s_min, self.b_s_pop):
            self._style_subtle_btn(b)
            ws_grid_l2.addWidget(b, 1)
        ws_l.addLayout(ws_grid_l2)

        # 窗口大小设置：宽 × 高（数字框） + 快捷预设
        size_row = QHBoxLayout()
        size_row.setSpacing(5)
        lbl_sz = QLabel("大小")
        self.sp_float_w = QSpinBox()
        self.sp_float_w.setRange(280, 1200)
        self.sp_float_w.setSingleStep(20)
        self.sp_float_w.setValue(int(settings.get("log_float_size", [400, 400])[0]) if isinstance(settings.get("log_float_size"), list) and len(settings.get("log_float_size")) == 2 else 400)
        self.sp_float_w.setMinimumWidth(72)
        self.sp_float_w.setMaximumWidth(78)
        self.sp_float_w.setStyleSheet("QSpinBox { padding:2px 3px; font-size:12px; }")
        self.sp_float_w.setToolTip("小窗口宽度（像素）")
        lbl_x = QLabel("×")
        self.sp_float_h = QSpinBox()
        self.sp_float_h.setRange(240, 1000)
        self.sp_float_h.setSingleStep(20)
        self.sp_float_h.setValue(int(settings.get("log_float_size", [400, 400])[1]) if isinstance(settings.get("log_float_size"), list) and len(settings.get("log_float_size")) == 2 else 400)
        self.sp_float_h.setMinimumWidth(72)
        self.sp_float_h.setMaximumWidth(78)
        self.sp_float_h.setStyleSheet("QSpinBox { padding:2px 3px; font-size:12px; }")
        self.sp_float_h.setToolTip("小窗口高度（像素）")
        self.cb_float_preset = QComboBox()
        self.cb_float_preset.addItem("预设尺寸", None)
        self.cb_float_preset.addItem("小正方形 340", (340, 340))
        self.cb_float_preset.addItem("标准方形 400", (400, 400))
        self.cb_float_preset.addItem("大正方形 460", (460, 460))
        self.cb_float_preset.setMinimumWidth(98)
        self.cb_float_preset.setMaximumWidth(122)
        self.cb_float_preset.setToolTip("快捷选择正方形尺寸")
        size_row.addWidget(lbl_sz)
        size_row.addWidget(self.sp_float_w)
        size_row.addWidget(lbl_x)
        size_row.addWidget(self.sp_float_h)
        size_row.addWidget(self.cb_float_preset, 1)
        ws_l.addLayout(size_row)

        def _on_size_spin():
            w, h = int(self.sp_float_w.value()), int(self.sp_float_h.value())
            if hasattr(self.ctx, "set_log_float_size"):
                self.ctx.set_log_float_size(w, h)

        def _on_size_preset(idx):
            val = self.cb_float_preset.itemData(idx)
            if isinstance(val, tuple) and len(val) == 2:
                self.sp_float_w.blockSignals(True)
                self.sp_float_h.blockSignals(True)
                self.sp_float_w.setValue(int(val[0]))
                self.sp_float_h.setValue(int(val[1]))
                self.sp_float_w.blockSignals(False)
                self.sp_float_h.blockSignals(False)
                _on_size_spin()

        self.sp_float_w.valueChanged.connect(lambda _v: _on_size_spin())
        self.sp_float_h.valueChanged.connect(lambda _v: _on_size_spin())
        self.cb_float_preset.activated.connect(_on_size_preset)

        # 透明度滑块（半透明可见下层游戏，告别纯黑遮挡）
        op_row = QHBoxLayout()
        op_row.setSpacing(6)
        lbl_op = QLabel("透明度")
        self.sl_float_opacity = QSlider(Qt.Orientation.Horizontal)
        self.sl_float_opacity.setRange(45, 100)
        init_op = float(settings.get("log_float_opacity", 0.88) or 0.88)
        self.sl_float_opacity.setValue(max(45, min(100, int(round(init_op * 100)))))
        self.lbl_float_op = QLabel(f"{self.sl_float_opacity.value()}%")
        self.lbl_float_op.setMinimumWidth(32)
        self.lbl_float_op.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.sl_float_opacity.valueChanged.connect(self._on_opacity_slider)
        op_row.addWidget(lbl_op)
        op_row.addWidget(self.sl_float_opacity, 1)
        op_row.addWidget(self.lbl_float_op)
        ws_l.addLayout(op_row)

        cb_style = "QCheckBox { font-size:12px; spacing:5px; background:transparent; color:#e8e8e8; }"
        self.cb_topmost = QCheckBox("置顶（不被游戏窗口覆盖）")
        self.cb_topmost.setStyleSheet(cb_style)
        self.cb_topmost.setChecked(bool(settings.get("log_topmost", True)))
        self.cb_topmost.toggled.connect(lambda on: self.ctx.set_log_topmost(on))
        self.cb_passthrough = QCheckBox("运行时鼠标穿透（不挡脚本点击）")
        self.cb_passthrough.setStyleSheet(cb_style)
        self.cb_passthrough.setToolTip("脚本运行时点击直接穿过本窗口落到游戏；暂停或结束后恢复可点")
        self.cb_passthrough.setChecked(bool(settings.get("log_auto_passthrough", True)))
        self.cb_passthrough.toggled.connect(lambda on: self.ctx.set_log_auto_passthrough(on))
        self.cb_show_comp = QCheckBox("显示「耗时构成」列（不勾时鼠标悬停也可看）")
        self.cb_show_comp.setStyleSheet(cb_style)
        self.cb_show_comp.toggled.connect(lambda on: self.step_tree.setColumnHidden(2, not on))
        for c in (self.cb_topmost, self.cb_passthrough, self.cb_show_comp):
            ws_l.addWidget(c)
        self.w_win_settings.setVisible(False)
        root.addWidget(self.w_win_settings)

        # ===== 可折叠主体：任务用时小列表 + 精简工具行 + 双列耗时树 =====
        self.w_body = QWidget()
        self.w_body.setStyleSheet("background:transparent;")
        body_l = QVBoxLayout(self.w_body)
        body_l.setContentsMargins(0, 0, 0, 0)
        body_l.setSpacing(4)

        self.w_task_times = QTreeWidget()
        self.w_task_times.setColumnCount(3)
        self.w_task_times.setHeaderLabels(["任务", "用时", "状态"])
        self.w_task_times.setRootIsDecorated(False)
        self.w_task_times.setAlternatingRowColors(False)
        self.w_task_times.setUniformRowHeights(True)
        self.w_task_times.setMaximumHeight(120)
        self.w_task_times.setMinimumHeight(60)
        self.w_task_times.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.w_task_times.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.w_task_times.header().resizeSection(1, 68)
        self.w_task_times.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.w_task_times.header().resizeSection(2, 64)
        self._style_tree(self.w_task_times)
        self.w_task_times.setVisible(False)
        body_l.addWidget(self.w_task_times)

        vbar = QHBoxLayout()
        vbar.setSpacing(5)
        self.b_view_steps = QPushButton("计时")
        self.b_view_steps.setCheckable(True)
        self.b_view_steps.setChecked(True)
        self.b_view_steps.setToolTip("步骤计时视图")
        self._style_subtle_btn(self.b_view_steps)
        self.b_view_raw = QPushButton("日志")
        self.b_view_raw.setCheckable(True)
        self.b_view_raw.setToolTip("详细文字日志视图")
        self._style_subtle_btn(self.b_view_raw)
        self.b_view_steps.clicked.connect(lambda: self._switch_view(0))
        self.b_view_raw.clicked.connect(lambda: self._switch_view(1))
        self.b_expand_steps = QPushButton("展开")
        self._style_subtle_btn(self.b_expand_steps)
        self.b_expand_steps.setToolTip("展开或收起所有任务的步骤列表")
        self.b_expand_steps.clicked.connect(self._toggle_all_steps)
        self.b_clear = QPushButton("清空")
        self._style_subtle_btn(self.b_clear)
        self.b_clear.clicked.connect(self.clear_records)
        vbar.addWidget(self.b_view_steps)
        vbar.addWidget(self.b_view_raw)
        vbar.addWidget(self.b_expand_steps)
        vbar.addStretch()
        vbar.addWidget(self.b_clear)
        body_l.addLayout(vbar)

        self.stack = QStackedWidget()
        self.step_tree = QTreeWidget()
        self.step_tree.setColumnCount(3)
        self.step_tree.setHeaderLabels(["任务 / 步骤", "用时", "耗时构成"])
        self.step_tree.setRootIsDecorated(True)
        self.step_tree.setItemsExpandable(True)
        self.step_tree.setIndentation(14)
        self.step_tree.setAlternatingRowColors(False)
        self.step_tree.setUniformRowHeights(True)
        self.step_tree.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.step_tree.header().setStretchLastSection(False)
        self.step_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.step_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.step_tree.header().resizeSection(1, 68)
        self.step_tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        self.step_tree.header().resizeSection(2, 300)
        self.step_tree.setColumnHidden(2, True)  # 默认双列精简展示，设置里可勾出第三列
        self._style_tree(self.step_tree)
        self.step_tree.itemExpanded.connect(self._sync_expand_btn_text)
        self.step_tree.itemCollapsed.connect(self._sync_expand_btn_text)
        self.stack.addWidget(self.step_tree)

        self.log_box = QPlainTextEdit()
        self.log_box.setObjectName("logBox")
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(600)
        self.stack.addWidget(self.log_box)
        body_l.addWidget(self.stack, 1)

        self.w_body.setVisible(True)
        root.addWidget(self.w_body, 1)
        self.step_tree.setColumnWidth(1, 74)
        self._refresh_mode_buttons()

    def _set_task_badge(self, text: str, color: str) -> None:
        self._badge_text = text
        ring = "#86efac" if (text == "运行" and self._ui_mode == "dark") else color
        self.task_state_dot.setStyleSheet(f"background:{color}; border-radius:7px; border:2px solid {ring};")
        self.task_state_dot.setToolTip(f"当前任务状态：{text}（绿灯=正在执行 / 蓝灯=已完成 / 黄灯=已停止 / 红灯=失败 / 灰灯=空闲）")

    def _apply_badge_state(self, is_running: bool) -> None:
        if is_running:
            self._set_task_badge("运行", "#22c55e")
            return
        st = self._last_end_status
        if st == "已完成":
            self._set_task_badge("完成", "#38bdf8")
        elif "停止" in st:
            self._set_task_badge("停止", "#f59e0b")
        elif st == "失败":
            self._set_task_badge("失败", "#ef4444")
        else:
            self._set_task_badge("空闲", "#64748b")

    # ---------- 样式小工具 ----------
    @staticmethod
    def _style_subtle_btn(b: QPushButton, mode: str = "dark") -> None:
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setMinimumHeight(26)
        p = PALETTES.get(mode, PALETTES["dark"])
        sel_bg = "#0f3a52" if mode == "dark" else "#e0f0ff"
        b.setStyleSheet(
            f"QPushButton {{ background:{p['card_alt']}; border:1px solid {p['border']}; border-radius:5px; "
            f"padding:2px 4px; font-size:12px; font-weight:normal; color:{p['text']}; }}"
            f"QPushButton:hover {{ background:{p['btn_hover']}; border-color:{p['btn_hover_border']}; }}"
            f"QPushButton:pressed {{ background:{p['bg']}; }}"
            f"QPushButton:checked {{ background:{sel_bg}; border-color:{p['accent']}; color:{p['accent']}; }}"
            f"QPushButton:disabled {{ color:{p['muted']}; background:{p['card_alt']}; border-color:{p['border']}; }}"
        )

    def _style_stop_btn(self) -> None:
        self.b_stop.setStyleSheet(
            "QPushButton { background:#dc2626; border:1px solid #b91c1c; border-radius:5px; "
            "padding:2px 4px; font-size:12px; font-weight:bold; color:#ffffff; }"
            "QPushButton:hover { background:#ef4444; border-color:#ef4444; }"
            "QPushButton:pressed { background:#b91c1c; }"
        )

    @staticmethod
    def _style_tree(t: QTreeWidget, mode: str = "dark") -> None:
        p = PALETTES.get(mode, PALETTES["dark"])
        t.setStyleSheet(
            f"QTreeWidget {{ background:{p['input_bg']}; border:1px solid {p['border']}; border-radius:6px; "
            f"font-size:12px; color:{p['text']}; outline:none; }}"
            "QTreeWidget::item { padding:3px 4px; min-height:20px; border:none; }"
            f"QTreeWidget::item:hover {{ background:{p['card_alt']}; }}"
            f"QTreeWidget::item:selected {{ background:{p['select']}; color:#ffffff; }}"
            "QTreeWidget::branch { background:transparent; }"
            f"QHeaderView::section {{ background:{p['card_alt']}; color:{p['muted']}; border:none; "
            f"border-bottom:1px solid {p['border']}; padding:4px 6px; font-weight:normal; font-size:12px; }}"
        )

    def apply_theme(self, mode: str) -> None:
        """切换深/浅主题时同步面板内联样式，避免浅色模式下残留深色块或浅灰字。"""
        self._ui_mode = mode if mode in ("dark", "light") else "dark"
        p = PALETTES[self._ui_mode]
        self.setStyleSheet(f"#logPanelRoot {{ background:{p['card']}; }}")
        if hasattr(self, "stack"):
            self.stack.setStyleSheet("background:transparent;")
        # 顶栏文字颜色
        self.lbl_total_time.setStyleSheet(f"color:{p['accent']}; font-weight:bold; font-size:14px; background:transparent;")
        self.lbl_active_task.setStyleSheet(f"color:{p['accent']}; font-size:12px; background:transparent;")
        self.lbl_run_info.setStyleSheet(f"color:{p['muted']}; font-size:12px; background:transparent;")
        self.w_substatus.setStyleSheet("background:transparent;")
        self.w_win_settings.setStyleSheet(f"QFrame#logWinSettings {{ background:{p['card_alt']}; border:1px solid {p['border']}; border-radius:8px; }} QLabel {{ background:transparent; font-size:12px; color:{p['text']}; }}")
        for b in (self.b_toggle_tasks, self.b_pop, self.b_toggle_log, self.b_settings, self.b_view_steps, self.b_view_raw, self.b_expand_steps, self.b_clear):
            self._style_subtle_btn(b, self._ui_mode)
        self._style_stop_btn()
        for b in self.w_win_settings.findChildren(QPushButton):
            self._style_subtle_btn(b, self._ui_mode)
        self._style_tree(self.w_task_times, self._ui_mode)
        self._style_tree(self.step_tree, self._ui_mode)
        # 重刷当前状态灯颜色（保留圆灯尺寸不变撑宽顶栏）
        cur_col = "#22c55e" if self._active_seq is not None else ("#38bdf8" if self._badge_text == "完成" else ("#f59e0b" if self._badge_text == "停止" else ("#ef4444" if self._badge_text == "失败" else "#64748b")))
        self._set_task_badge(self._badge_text, cur_col)
        # 顶栏「总用时」标签颜色
        for lbl in self.findChildren(QLabel):
            if lbl.text() == "总用时":
                lbl.setStyleSheet(f"color:{p['muted']}; font-size:12px; background:transparent;")

    # ---------- 模式与按钮状态 ----------
    def _apply_height_constraints(self) -> None:
        """根据展开/收起状态设置高度约束：收起时去掉 180px 最小高度限制，压缩成仅保留顶栏的小横条。"""
        is_docked = self._mode in ("docked", "hidden_dock")
        settings_open = bool(hasattr(self, "b_settings") and self.b_settings.isChecked())
        if self._body_visible or settings_open:
            self.setMaximumHeight(16777215)
            if settings_open and not self._body_visible:
                self.setMinimumHeight(260 if not is_docked else 210)
                self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum if is_docked else QSizePolicy.Policy.Expanding)
            elif is_docked:
                # 停靠模式按内容最小高度自适应，绝不硬压高度导致子控件重叠；主内容区内部自带滚动
                self.setMinimumHeight(180)
                self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            else:
                self.setMinimumHeight(120)
                self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        else:
            self.setMinimumHeight(0)
            # 顶部横条约 44px（运行中若显示子状态行约 64px），用 Maximum 策略让宿主高度随 sizeHint 收缩，不再残留大片空白
            self.setMaximumHeight(68)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.updateGeometry()
        pw = self.parentWidget()
        if pw is not None and pw.objectName() == "bottomLogHost":
            pw.updateGeometry()
            pw.setMinimumHeight(0)
            if not self._body_visible and not settings_open:
                pw.setMaximumHeight(68)
            else:
                pw.setMaximumHeight(16777215)
            pw.adjustSize()

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self._apply_height_constraints()
        self.step_tree.setColumnWidth(1, 74)
        self._refresh_mode_buttons()

    def _refresh_mode_buttons(self) -> None:
        is_docked = self._mode == "docked" or self._mode == "hidden_dock"
        self.b_pop.setText("弹出" if is_docked else "收回")
        self.b_s_dock.setEnabled(not is_docked)
        self.b_s_pop.setEnabled(is_docked)
        self.b_s_min.setEnabled(not is_docked)
        self.cb_topmost.setEnabled(True)

    def w_settings_toggle(self, on: bool) -> None:
        # 设置面板在小正方形内直接替换下方内容区显示（而非挤压步骤树），关闭后完整还原原视图
        if on:
            if self.b_toggle_tasks.isChecked():
                self.b_toggle_tasks.setChecked(False)
            self.w_body.setVisible(False)
            self.w_win_settings.setVisible(True)
        else:
            self.w_win_settings.setVisible(False)
            self.w_body.setVisible(self._body_visible)
            self.step_tree.setColumnWidth(1, 74)
        self._apply_height_constraints()

    def _on_task_list_toggled(self, on: bool) -> None:
        if on and self.b_settings.isChecked():
            self.b_settings.setChecked(False)  # 打开任务用时小列表时自动收起窗口设置
        self.w_task_times.setVisible(on)
        self.b_toggle_tasks.setText(f"用时({len(self._summary_rows)}) ▴" if self._summary_rows and on else ("用时 ▴" if on else "用时 ▾"))

    def _on_pop_or_dock(self) -> None:
        if self._mode in ("docked", "hidden_dock"):
            self.ctx.pop_log_panel()
        else:
            self._dock_back_to_app()

    def _dock_back_to_app(self) -> None:
        """把小窗口收回 APP 底部停靠，并让 APP 内运行日志处于「收起」小横条状态。"""
        self.b_settings.setChecked(False)
        self.ctx.dock_log_panel(persist=False)
        self.set_body_visible(False)
        if hasattr(self.ctx, "_save_log_prefs"):
            self.ctx._save_log_prefs()

    def toggle_body(self) -> None:
        self.set_body_visible(not self._body_visible)

    def set_body_visible(self, on: bool) -> None:
        self._body_visible = bool(on)
        self.w_body.setVisible(self._body_visible)
        self.b_toggle_log.setText("收起" if self._body_visible else "展开")
        self._apply_height_constraints()
        # 独立悬浮窗收起时也把悬浮窗压成小横条，展开时恢复合适高度
        if self._mode == "floating":
            pw = self.parentWidget()
            if pw is not None and pw.objectName() == "floatLogRoot":
                if not self._body_visible and not self.b_settings.isChecked():
                    QTimer.singleShot(0, lambda w=pw: w.resize(w.width(), max(54, self.sizeHint().height() + 4)))
                else:
                    QTimer.singleShot(0, lambda w=pw: w.resize(w.width(), max(w.height(), 280)))

    def _switch_view(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        self.b_view_steps.blockSignals(True)
        self.b_view_raw.blockSignals(True)
        self.b_view_steps.setChecked(idx == 0)
        self.b_view_raw.setChecked(idx == 1)
        self.b_view_steps.blockSignals(False)
        self.b_view_raw.blockSignals(False)
        self.b_expand_steps.setVisible(idx == 0)

    def _sync_expand_btn_text(self, *_args) -> None:
        any_expanded = any(it.isExpanded() for it in self._task_rows.values())
        self.b_expand_steps.setText("收起" if any_expanded else "展开")

    def _toggle_all_steps(self) -> None:
        any_expanded = any(it.isExpanded() for it in self._task_rows.values())
        expand = not any_expanded
        self._steps_expanded = expand
        for it in self._task_rows.values():
            it.setExpanded(expand)
        self.b_expand_steps.setText("收起" if expand else "展开")

    # ---------- 任务与步骤耗时数据接口（由 MainWindow 在 GUI 线程调用） ----------
    def batch_reset(self) -> None:
        self.step_tree.clear()
        self.w_task_times.clear()
        self._task_rows.clear()
        self._task_meta.clear()
        self._summary_rows.clear()
        self._active_seq = None
        self._steps_expanded = True
        self.b_expand_steps.setText("展开")
        self.lbl_total_time.setText("00:00.0")
        self.lbl_active_task.setText("空闲")
        self._last_end_status = ""
        self._set_task_badge("空闲", "#64748b")
        self.b_toggle_tasks.setText("用时 ▾")
        self.w_substatus.setVisible(False)

    def clear_records(self) -> None:
        self.batch_reset()
        self.log_box.clear()

    def task_started(self, seq: int, task_key: str, name: str) -> None:
        # 同一批次里其它任务默认收起，当前任务展开显示实时步骤
        for other_seq, it in self._task_rows.items():
            if other_seq != seq:
                it.setExpanded(False)
        item = QTreeWidgetItem(self.step_tree, [name, "0.00s", "执行中…"])
        f = item.font(0)
        f.setBold(True)
        item.setFont(0, f)
        item.setForeground(2, QColor("#60cdff"))
        item.setData(0, Qt.ItemDataRole.UserRole, task_key)
        item.setExpanded(True)
        self.step_tree.scrollToItem(item)

        srow = QTreeWidgetItem(self.w_task_times, [name, "0.00s", "执行中"])
        self.w_task_times.scrollToItem(srow)

        self._task_rows[seq] = item
        self._summary_rows[seq] = srow
        self._task_meta[seq] = {"key": task_key, "name": name, "state": "running", "dur": 0.0}
        self._active_seq = seq
        self._last_end_status = ""
        self._set_task_badge("运行", "#22c55e")
        self.b_toggle_tasks.setText(f"用时({len(self._summary_rows)}) ▴" if self.b_toggle_tasks.isChecked() else "用时 ▾")
        self.w_substatus.setVisible(True)

    def task_finished(self, seq: int, dur_s: float, status: str) -> None:
        item = self._task_rows.get(seq)
        meta = self._task_meta.get(seq)
        if meta is not None:
            meta["state"] = "done"
            meta["dur"] = float(dur_s)
        if item is not None:
            item.setText(1, f"{dur_s:.2f}s")
            item.setText(2, status)
            color = "#22c55e" if status == "完成" else ("#f59e0b" if "停止" in status else "#ef4444")
            item.setForeground(2, QColor(color))
            # 任务完成后自动收起步骤，保持列表精简；点击左侧箭头即可展开看每一步
            item.setExpanded(False)
            self.b_expand_steps.setText("展开")
        srow = self._summary_rows.get(seq)
        if srow is not None:
            srow.setText(1, f"{dur_s:.2f}s")
            srow.setText(2, status)
        if self._active_seq == seq:
            self._active_seq = None
        self._last_end_status = status
        # 若无其它正在执行的任务，立即切换状态灯到完成/停止/失败状态
        any_running = any(m.get("state") == "running" for m in self._task_meta.values())
        if not any_running:
            self._apply_badge_state(False)

    def step_finished(self, ev: dict) -> None:
        if ev.get("type") != "step_end":
            return
        tkey = str(ev.get("task_key") or "")
        # 严格按任务 key 归属：先找正在运行的同 key 任务，找不到再回落到最近一个同 key 的已完成任务
        # （后台线程收尾阶段发出的最后一步事件可能晚一拍到达，绝不能串到下一个正在运行的不同任务下！）
        target_seq = None
        for seq in reversed(list(self._task_meta.keys())):
            meta = self._task_meta[seq]
            if meta["key"] == tkey and meta["state"] == "running":
                target_seq = seq
                break
        if target_seq is None:
            for seq in reversed(list(self._task_meta.keys())):
                if self._task_meta[seq]["key"] == tkey:
                    target_seq = seq
                    break
        if target_seq is None:
            # 兼容脱离 MainWindow 队列直接运行内置任务的情况
            target_seq = -1 - len(self._task_rows)
            item = QTreeWidgetItem(self.step_tree, [f"{tkey or '内置任务'}", "—", "直接运行"])
            self._task_rows[target_seq] = item
            self._task_meta[target_seq] = {"key": tkey, "name": tkey, "state": "running", "dur": 0.0}
        parent = self._task_rows.get(target_seq)
        if parent is None:
            return

        dur = float(ev.get("dur", 0.0))
        ocr = float(ev.get("ocr_s", 0.0))
        slp = float(ev.get("sleep_s", 0.0))
        grab = float(ev.get("grab_s", 0.0))
        other = float(ev.get("other_s", 0.0))
        st = str(ev.get("status", "完成"))
        breakdown = f"OCR {ocr:.2f}s · 等待 {slp:.2f}s · 其他 {other:.2f}s"
        child = QTreeWidgetItem(parent, [str(ev.get("label", "步骤")), f"{dur:.2f}s", breakdown])
        child.setToolTip(0, f"{ev.get('label', '')}\n总耗时 {dur:.2f}s = OCR {ocr:.2f}s + 固定/轮询等待 {slp:.2f}s + 截图 {grab:.2f}s + 点击与图像处理 {other:.2f}s")
        child.setToolTip(2, f"截图 {grab:.2f}s；其余（点击、模板匹配等）约 {other:.2f}s")
        if st != "完成":
            child.setForeground(2, QColor("#f59e0b" if "停止" in st else "#ef4444"))
        # 最多保留每个任务最近 200 个步骤行，避免长跑内存膨胀
        while parent.childCount() > 200:
            parent.removeChild(parent.childAt(0))
        if self._steps_expanded and meta_state_running(self._task_meta.get(target_seq)):
            parent.setExpanded(True)

    def _on_opacity_slider(self, val: int) -> None:
        self.lbl_float_op.setText(f"{int(val)}%")
        if hasattr(self.ctx, "set_log_float_opacity"):
            self.ctx.set_log_float_opacity(float(val) / 100.0)

    def tick_clock(self, total_s: float, active_name: str, active_s: float | None, is_running: bool) -> None:
        self.lbl_total_time.setText(_fmt_clock(total_s))
        if is_running and active_name:
            self.lbl_active_task.setText("运行")
        else:
            self.lbl_active_task.setText("")
        self.w_substatus.setVisible(bool(is_running or self.lbl_run_info.text()))
        self._apply_badge_state(is_running)
        if self._active_seq is not None and active_s is not None:
            meta = self._task_meta.get(self._active_seq)
            if meta is not None and meta["state"] == "running":
                it = self._task_rows.get(self._active_seq)
                srow = self._summary_rows.get(self._active_seq)
                if it is not None:
                    it.setText(1, f"{active_s:.2f}s")
                if srow is not None:
                    srow.setText(1, f"{active_s:.2f}s")

    def append_raw_log(self, level: str, msg: str) -> None:
        import time as _t
        self.log_box.appendPlainText(f"[{_t.strftime('%H:%M:%S')}] [{level}] {msg}")


def meta_state_running(meta: dict | None) -> bool:
    return bool(meta and meta.get("state") == "running")


class FloatingLogWindow(QWidget):
    """独立置顶日志窗口：带系统标题栏（最小化、最大化、收回按钮）与任务栏入口，不被游戏窗口覆盖。

    右上角系统「关闭(X)」按钮不退出也不隐藏窗口，效果等同于顶栏「收回」（收回到 APP 底部并收起为小横条）。
    """

    def __init__(self, controller) -> None:
        super().__init__(None)
        self.ctx = controller
        self.setWindowTitle("运行日志")
        from .widgets import load_app_icon
        self.setWindowIcon(load_app_icon())
        flags = (
            Qt.WindowType.Window
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowCloseButtonHint
        )
        self.setWindowFlags(flags)
        # 默认小正方形 + 半透明（通过 setWindowOpacity 分层合成，不会像改原生样式那样黑底）
        self.setMinimumSize(280, 240)
        self.resize(400, 400)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setObjectName("floatLogRoot")
        self.setStyleSheet("#floatLogRoot { background:#202124; }")
        op = float(controller.settings.get("log_float_opacity", 0.88) or 0.88)
        self.setWindowOpacity(max(0.45, min(1.0, op)))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

    def apply_theme(self, mode: str) -> None:
        bg = PALETTES.get(mode, PALETTES["dark"])["card"]
        self.setStyleSheet(f"#floatLogRoot {{ background:{bg}; }}")

    def set_content(self, w: QWidget) -> None:
        lay = self.layout()
        while lay.count() > 0:
            item = lay.takeAt(0)
            old = item.widget()
            if old is not None and old is not w:
                old.setParent(None)
        lay.addWidget(w)
        w.show()

    def set_topmost(self, on: bool) -> None:
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(on))

    def set_click_through(self, on: bool) -> None:
        set_win32_click_through(self, on)

    def geometry_list(self) -> list[int]:
        g = self.geometry()
        return [int(g.x()), int(g.y()), int(g.width()), int(g.height())]

    def closeEvent(self, event) -> None:
        if getattr(self.ctx, "_main_closing", False):
            event.accept()
            return
        # 点右上角系统叉号：不隐藏、不退出，行为与「收回」按钮完全一致（收回到 APP 底部并折叠为小横条）
        event.ignore()
        lp = getattr(self.ctx, "log_panel", None)
        if lp is not None and hasattr(lp, "_dock_back_to_app"):
            lp._dock_back_to_app()
        elif hasattr(self.ctx, "dock_log_panel"):
            self.ctx.dock_log_panel(persist=False)
