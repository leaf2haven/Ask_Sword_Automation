"""第 3 大功能：IF / ELSE 条件规则事件管理（Windows 设置式单页纵向滚动，从上到下分区）。

- 左侧一条一条罗列已保存的 IF 规则事件（增删改查，单击即载入内存编辑）；
- 分支支持：调用宏（含 IF 事件）、自定义动作（可视列表）、再嵌套一层 IF/ELSE、不执行；
- 提供「测试当前条件」（只判条件）与「试运行整条规则」（dry-run 预演全部分支动作，不点鼠标）两个验证入口；
- 保存后的规则是标准宏 JSON（steps=[if_else]），可直接加入批量队列或被子步骤调用。
"""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ...config import TEMPLATE_DIR
from ...engine.models import (
    MacroTask,
    Step,
    delete_if_rule_file,
    find_if_rule_file,
    find_macro_by_name,
    list_if_rules,
    list_macro_names,
)
from ...vision.ocr import OCR_SERVICE
from ..canvas import PreviewCanvas
from ..qt_utils import FunctionThread
from ..theme import PALETTES
from ..widgets import panel_card, STICKER_SMALL_SIZE, sep, sticker_label, sub, title

ROLE_RULE_NAME = Qt.ItemDataRole.UserRole
MAX_UI_NEST_DEPTH = 2  # 外层 IF 之下最多再在 UI 嵌套 2 层 IF（合计最多 3 层 IF，防止界面无限套娃）


def _fit_label(lbl: QLabel) -> QLabel:
    lbl.setWordWrap(True)
    lbl.setMinimumWidth(0)
    lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return lbl


def _combo_no_expand() -> QComboBox:
    cb = QComboBox()
    cb.setMinimumContentsLength(7)
    cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    cb.setMinimumWidth(0)
    return cb


class _CondFields(QWidget):
    """可复用的 IF 条件编辑控件（根条件与嵌套 IF 条件共用，保证参数逻辑完全一致）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.roi: list[int] | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        c_row = QHBoxLayout()
        c_row.setSpacing(6)
        c_row.addWidget(QLabel("方式:"))
        self.cb_cond_type = _combo_no_expand()
        self.cb_cond_type.addItem("OCR 识别文字", userData="ocr_text")
        self.cb_cond_type.addItem("识别图片模板", userData="image")
        self.cb_cond_type.currentIndexChanged.connect(self._toggle_cond_rows)
        c_row.addWidget(self.cb_cond_type, 1)
        c_row.addWidget(QLabel("等待(s):"))
        self.sp_timeout = QDoubleSpinBox(minimum=0.3, maximum=60.0, value=3.0, singleStep=0.5)
        self.sp_timeout.setMinimumWidth(62)
        self.sp_timeout.setMaximumWidth(84)
        self.sp_timeout.setToolTip("在这段时间内反复识别，识别到立即执行 IF；超时未识别到走 ELSE")
        c_row.addWidget(self.sp_timeout)
        root.addLayout(c_row)

        self.w_ocr_cond = QWidget()
        r_ocr = QHBoxLayout(self.w_ocr_cond)
        r_ocr.setContentsMargins(0, 0, 0, 0)
        r_ocr.setSpacing(6)
        r_ocr.addWidget(QLabel("关键词:"))
        self.ed_kw = QLineEdit()
        self.ed_kw.setMinimumWidth(0)
        self.ed_kw.setPlaceholderText("如 灭星舟 或 灭星舟,修炼")
        r_ocr.addWidget(self.ed_kw, 1)
        self.cb_match = QComboBox()
        self.cb_match.setMinimumContentsLength(4)
        self.cb_match.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_match.setMaximumWidth(110)
        self.cb_match.setToolTip("任一命中：识别到任意一个词即成立；全部命中：所有词都出现才成立")
        self.cb_match.addItem("任一命中", userData=False)
        self.cb_match.addItem("全部命中", userData=True)
        r_ocr.addWidget(self.cb_match)
        root.addWidget(self.w_ocr_cond)

        self.w_img_cond = QWidget()
        r_img = QHBoxLayout(self.w_img_cond)
        r_img.setContentsMargins(0, 0, 0, 0)
        r_img.setSpacing(6)
        r_img.addWidget(QLabel("模板:"))
        self.cb_tmpl = _combo_no_expand()
        r_img.addWidget(self.cb_tmpl, 1)
        r_img.addWidget(QLabel("阈值:"))
        self.sp_thresh = QDoubleSpinBox(minimum=0.4, maximum=0.99, value=0.85, singleStep=0.01)
        self.sp_thresh.setMaximumWidth(78)
        r_img.addWidget(self.sp_thresh)
        root.addWidget(self.w_img_cond)

        self.btn_auto_click = QPushButton()
        self.btn_auto_click.setCheckable(True)
        self.btn_auto_click.setMinimumHeight(36)
        self.btn_auto_click.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_auto_click.setToolTip(
            "开启后：IF 识别到文字或图片时，立即自动点击识别到的中心位置，不用手动摆十字光标。\n"
            "下方「条件成立时执行」仍会照常执行（若只想点击不想再跑宏，把下方分支设为「不执行」即可）。\n"
            "试运行模式下只打日志不会真的移动鼠标。"
        )
        self.btn_auto_click.toggled.connect(self._on_auto_click_toggled)
        root.addWidget(self.btn_auto_click)

        self.w_auto_opts = QWidget()
        aco = QHBoxLayout(self.w_auto_opts)
        aco.setContentsMargins(0, 0, 0, 0)
        aco.setSpacing(6)
        aco.addWidget(QLabel("X偏移:"))
        self.sp_ac_ox = QSpinBox(minimum=-500, maximum=500, value=0, singleStep=5)
        self.sp_ac_ox.setMinimumWidth(54)
        self.sp_ac_ox.setMaximumWidth(74)
        aco.addWidget(self.sp_ac_ox)
        aco.addWidget(QLabel("Y偏移:"))
        self.sp_ac_oy = QSpinBox(minimum=-500, maximum=500, value=0, singleStep=5)
        self.sp_ac_oy.setMinimumWidth(54)
        self.sp_ac_oy.setMaximumWidth(74)
        aco.addWidget(self.sp_ac_oy)
        self.cb_ac_all = QCheckBox("多个全点")
        self.cb_ac_all.setToolTip("默认只点第一个命中的目标；勾选后一次把所有命中目标都点一遍")
        aco.addWidget(self.cb_ac_all)
        aco.addStretch()
        root.addWidget(self.w_auto_opts)

        self.reload_templates()
        self._on_auto_click_toggled(False)
        self._toggle_cond_rows()

    def _toggle_cond_rows(self) -> None:
        is_ocr = self.cb_cond_type.currentData() == "ocr_text"
        self.w_ocr_cond.setVisible(is_ocr)
        self.w_img_cond.setVisible(not is_ocr)

    def _on_auto_click_toggled(self, checked: bool) -> None:
        self.w_auto_opts.setVisible(bool(checked))
        if checked:
            self.btn_auto_click.setText("✔ 已开启：识别到后自动点击目标")
            self.btn_auto_click.setStyleSheet(
                "background:#14532d; border:1px solid #22c55e; color:#bbf7d0; font-size:14px; font-weight:bold; border-radius:6px;"
            )
        else:
            self.btn_auto_click.setText("🖱 识别到后自动点击目标：关闭（点此开启）")
            self.btn_auto_click.setStyleSheet("font-size:14px; font-weight:bold;")

    def reload_templates(self) -> None:
        cur = self.cb_tmpl.currentData()
        self.cb_tmpl.blockSignals(True)
        self.cb_tmpl.clear()
        for p in sorted(TEMPLATE_DIR.glob("*.png")):
            self.cb_tmpl.addItem(p.name, userData=p.name)
        if cur and self.cb_tmpl.findData(cur) >= 0:
            self.cb_tmpl.setCurrentIndex(self.cb_tmpl.findData(cur))
        self.cb_tmpl.blockSignals(False)

    def fill_from_step(self, s: Step) -> None:
        self.cb_cond_type.setCurrentIndex(max(0, self.cb_cond_type.findData(s.cond_type)))
        self.sp_timeout.setValue(s.timeout_s)
        self.ed_kw.setText(s.cond_keyword)
        self.cb_match.setCurrentIndex(1 if s.cond_match_all else 0)
        if s.template:
            if self.cb_tmpl.findData(s.template) < 0:
                self.cb_tmpl.addItem(s.template, userData=s.template)
            self.cb_tmpl.setCurrentIndex(max(0, self.cb_tmpl.findData(s.template)))
        self.sp_thresh.setValue(s.threshold)
        self.roi = list(s.cond_roi) if s.cond_roi else None
        self.btn_auto_click.setChecked(bool(getattr(s, "cond_auto_click", False)))
        self._on_auto_click_toggled(self.btn_auto_click.isChecked())
        self.sp_ac_ox.setValue(int(getattr(s, "cond_click_offset_x", 0) or 0))
        self.sp_ac_oy.setValue(int(getattr(s, "cond_click_offset_y", 0) or 0))
        self.cb_ac_all.setChecked(bool(getattr(s, "cond_click_all", False)))
        self._toggle_cond_rows()

    def apply_to_step(self, s: Step) -> Step:
        s.timeout_s = self.sp_timeout.value()
        s.cond_type = self.cb_cond_type.currentData() or "ocr_text"
        s.cond_keyword = self.ed_kw.text().strip()
        s.cond_match_all = bool(self.cb_match.currentData())
        s.cond_roi = list(self.roi) if self.roi else []
        s.template = self.cb_tmpl.currentData() or self.cb_tmpl.currentText() or ""
        s.threshold = self.sp_thresh.value()
        s.cond_auto_click = self.btn_auto_click.isChecked()
        s.cond_click_offset_x = self.sp_ac_ox.value()
        s.cond_click_offset_y = self.sp_ac_oy.value()
        s.cond_click_all = self.cb_ac_all.isChecked()
        return s


class _BranchEditor(QWidget):
    """分支内容编辑器：执行宏（含 IF 事件）/ 自定义动作列表 / 再嵌套 IF 条件 / 不执行。

    不用卡片嵌套，嵌套 IF 用左侧一条蓝色竖线标识层级，字号保持清晰。
    """

    def __init__(self, on_cross_click, depth: int = 0, max_depth: int = MAX_UI_NEST_DEPTH, parent=None) -> None:
        super().__init__(parent)
        self._on_cross_click = on_cross_click
        self._depth = depth
        self._max_depth = max_depth
        self.steps: list[Step] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        r1 = QHBoxLayout()
        r1.setSpacing(6)
        self.cb_mode = QComboBox()
        self.cb_mode.addItem("执行已录制的宏", userData="macro")
        self.cb_mode.addItem("执行自定义动作", userData="steps")
        self._can_nest_if = depth < max_depth
        if self._can_nest_if:
            self.cb_mode.addItem("再嵌套 IF 条件", userData="if")
        self.cb_mode.addItem("不执行（跳过）", userData="none")
        self.cb_mode.setMinimumContentsLength(7)
        self.cb_mode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_macro = QComboBox()
        self.cb_macro.setMinimumWidth(0)
        self.cb_macro.setMinimumContentsLength(6)
        self.cb_macro.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_macro.setSizePolicy(QSizePolicy.Policy.MinimumExpanding, QSizePolicy.Policy.Fixed)
        r1.addWidget(self.cb_mode, 1)
        r1.addWidget(self.cb_macro, 1)
        outer.addLayout(r1)

        # 自定义动作模式：可视列表 + 明确增删按钮
        self.w_sub = QWidget()
        sl = QVBoxLayout(self.w_sub)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(5)
        self.lst_steps = QListWidget()
        self.lst_steps.setMinimumWidth(0)
        self.lst_steps.setMinimumHeight(62)
        self.lst_steps.setMaximumHeight(116)
        self.lst_steps.setToolTip("这里列出该分支每次按顺序执行的每个动作；双击某行可修改间隔/等待秒数")
        self.lst_steps.itemDoubleClicked.connect(self._edit_step_interval)
        sl.addWidget(self.lst_steps)

        sr = QHBoxLayout()
        sr.setSpacing(4)
        b1 = QPushButton("+十字处点击")
        b1.setToolTip("把右侧画布里十字光标所在位置加入一次点击（先把画布上的十字拖到目标位置）")
        b1.clicked.connect(self._add_click)
        b2 = QPushButton("+等待")
        b2.setToolTip("按右侧输入的秒数添加一个等待动作")
        b2.clicked.connect(self._add_wait)
        self.sp_wait = QDoubleSpinBox(minimum=0.1, maximum=120.0, value=1.0, singleStep=0.5)
        self.sp_wait.setMinimumWidth(52)
        self.sp_wait.setMaximumWidth(66)
        self.sp_wait.setToolTip("点击「+等待」加入的秒数")
        b3 = QPushButton("删选中")
        b3.setToolTip("删除下方列表里选中的那一个动作")
        b3.clicked.connect(self._del_selected)
        b4 = QPushButton("清空")
        b4.clicked.connect(self._clear)
        for _b in (b1, b2, b3, b4):
            _b.setStyleSheet("padding: 6px 9px;")
        sr.addWidget(b1)
        sr.addWidget(b2)
        sr.addWidget(self.sp_wait)
        sr.addWidget(b3)
        sr.addWidget(b4)
        sr.addStretch()
        sl.addLayout(sr)
        outer.addWidget(self.w_sub)

        # 嵌套 IF 模式：左侧蓝色竖线缩进展示（不是卡片框）
        self.w_if = None
        self.cond_fields = None
        self.then_nested = None
        self.else_nested = None
        if self._can_nest_if:
            self.w_if = QWidget()
            self.w_if.setStyleSheet("background: transparent; border-left: 2px solid #0284c7;")
            il = QVBoxLayout(self.w_if)
            il.setContentsMargins(8, 2, 0, 4)
            il.setSpacing(6)
            il.addWidget(sub("嵌套 IF 条件", "#38bdf8"))
            self.cond_fields = _CondFields()
            il.addWidget(self.cond_fields)
            il.addWidget(sub("嵌套条件成立时（IF）", "#22c55e"))
            self.then_nested = _BranchEditor(on_cross_click, depth + 1, max_depth)
            il.addWidget(self.then_nested)
            il.addWidget(sub("嵌套条件不成立时（ELSE）", "#f59e0b"))
            self.else_nested = _BranchEditor(on_cross_click, depth + 1, max_depth)
            il.addWidget(self.else_nested)
            outer.addWidget(self.w_if)

        self.cb_mode.currentIndexChanged.connect(self._sync_visibility)
        self._sync_visibility()

    def _sync_visibility(self) -> None:
        m = self.cb_mode.currentData()
        self.cb_macro.setVisible(m == "macro")
        self.w_sub.setVisible(m == "steps")
        if self.w_if is not None:
            self.w_if.setVisible(m == "if")

    def _reload_steps_list(self, sel_row: int = -1) -> None:
        self.lst_steps.clear()
        for i, s in enumerate(self.steps):
            self.lst_steps.addItem(QListWidgetItem(f"{i + 1}.  {s.describe()}"))
        if 0 <= sel_row < self.lst_steps.count():
            self.lst_steps.setCurrentRow(sel_row)

    def _add_click(self) -> None:
        x, y = self._on_cross_click()
        self.steps.append(Step(type="click", x=int(x), y=int(y), interval=0.5))
        self._reload_steps_list(len(self.steps) - 1)

    def _add_wait(self) -> None:
        self.steps.append(Step(type="wait", interval=float(self.sp_wait.value())))
        self._reload_steps_list(len(self.steps) - 1)

    def _del_selected(self) -> None:
        if not self.steps:
            return
        r = self.lst_steps.currentRow()
        if r < 0 or r >= len(self.steps):
            r = len(self.steps) - 1
        self.steps.pop(r)
        self._reload_steps_list(min(r, len(self.steps) - 1))

    def _clear(self) -> None:
        self.steps = []
        self._reload_steps_list()

    def _edit_step_interval(self, item: QListWidgetItem) -> None:
        r = self.lst_steps.row(item)
        if 0 <= r < len(self.steps):
            s = self.steps[r]
            val, ok = QInputDialog.getDouble(self, "修改间隔 / 等待秒数", f"动作：{s.describe()[:30]}\n间隔或等待秒数：", s.interval, 0.05, 3600.0, 2)
            if ok:
                s.interval = max(0.05, float(val))
                self._reload_steps_list(r)

    def fill(self, steps: list[Step]) -> None:
        steps = list(steps or [])
        none_idx = self.cb_mode.findData("none")
        if not steps:
            self.cb_mode.setCurrentIndex(none_idx)
            self.steps = []
        elif len(steps) == 1 and steps[0].type == "run_macro":
            self.cb_mode.setCurrentIndex(self.cb_mode.findData("macro"))
            nm = steps[0].macro_name
            if self.cb_macro.findData(nm) < 0:
                self.cb_macro.addItem(nm, userData=nm)
            self.cb_macro.setCurrentIndex(max(0, self.cb_macro.findData(nm)))
            self.steps = []
        elif len(steps) == 1 and steps[0].type == "if_else" and self._can_nest_if:
            self.cb_mode.setCurrentIndex(self.cb_mode.findData("if"))
            self.cond_fields.fill_from_step(steps[0])
            self.then_nested.fill(steps[0].then_steps)
            self.else_nested.fill(steps[0].else_steps)
        else:
            # 自定义动作列表；若已保存规则含复杂混合步骤/超深嵌套也原样保留，绝不丢数据
            self.cb_mode.setCurrentIndex(self.cb_mode.findData("steps"))
            self.steps = [Step.from_dict(s.to_dict()) for s in steps]
            self._reload_steps_list(0)
        self._sync_visibility()

    def build_steps(self) -> list[Step]:
        m = self.cb_mode.currentData()
        if m == "macro":
            nm = self.cb_macro.currentData() or self.cb_macro.currentText() or ""
            return [Step(type="run_macro", macro_name=nm, interval=0.5)] if nm else []
        if m == "steps":
            return [Step.from_dict(s.to_dict()) for s in self.steps]
        if m == "if" and self.cond_fields is not None:
            s = Step(type="if_else", interval=0.5)
            self.cond_fields.apply_to_step(s)
            s.then_steps = self.then_nested.build_steps()
            s.else_steps = self.else_nested.build_steps()
            return [s]
        return []

    def reload_macros(self) -> None:
        cur = self.cb_macro.currentData()
        self.cb_macro.blockSignals(True)
        self.cb_macro.clear()
        for n in list_macro_names():
            self.cb_macro.addItem(n, userData=n)
        if cur and self.cb_macro.findData(cur) >= 0:
            self.cb_macro.setCurrentIndex(self.cb_macro.findData(cur))
        elif cur and self.cb_macro.findText(cur) >= 0:
            self.cb_macro.setCurrentIndex(self.cb_macro.findText(cur))
        self.cb_macro.blockSignals(False)
        if self.then_nested is not None:
            self.then_nested.reload_macros()
            self.else_nested.reload_macros()

    def reload_templates(self) -> None:
        if self.cond_fields is not None:
            self.cond_fields.reload_templates()
            self.then_nested.reload_templates()
            self.else_nested.reload_templates()


class IfElsePage(QWidget):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self._ui_mode = getattr(ctx, "_ui_theme", "dark") if getattr(ctx, "_ui_theme", "dark") in ("dark", "light") else "dark"
        self._loaded_name: str | None = None
        self._loaded_path: Path | None = None
        self._loading = False
        self._threads: list[FunctionThread] = []
        self._live_timer = QTimer(self)
        self._live_timer.setInterval(700)
        self._live_timer.timeout.connect(self._tick_live)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 像 Windows 设置一样：整页只有一个纵向滚动区，从上到下分段展开，不并行三条竖栏
        self.page_scroll = QScrollArea()
        self.page_scroll.setWidgetResizable(True)
        self.page_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.page_scroll.setMinimumWidth(0)
        self.page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.page_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        page_w = QWidget()
        page_w.setMinimumWidth(0)
        ll = QVBoxLayout(page_w)
        ll.setContentsMargins(22, 14, 22, 20)
        ll.setSpacing(12)

        # ① IF 规则事件列表（倒角圆角面板框住）
        card_rules = panel_card(margins=(16, 14, 16, 14), spacing=10)
        cr_l = card_rules.layout()
        s1_head = QHBoxLayout()
        s1_head.setSpacing(8)
        s1_head.addWidget(title("IF 规则事件"))
        s1_head.addWidget(sticker_label("嘿嘿.png", STICKER_SMALL_SIZE))
        s1_head.addStretch()
        self.lbl_rule_count = QLabel("共 0 条 IF 规则")
        self.lbl_rule_count.setObjectName("mutedLabel")
        s1_head.addWidget(self.lbl_rule_count)
        s1_head.addSpacing(10)
        b_new = QPushButton("＋ 新建规则")
        b_new.setProperty("role", "primary")
        b_new.setMinimumHeight(38)
        b_new.clicked.connect(self.new_rule)
        b_del = QPushButton("删除规则")
        b_del.setMinimumHeight(38)
        b_del.setToolTip("删除选中规则对应的 .json 文件（会弹窗确认；只删 IF 规则文件，不动普通宏）")
        b_del.clicked.connect(self.delete_selected_rule)
        b_ref = QPushButton("刷新")
        b_ref.setMinimumHeight(38)
        b_ref.clicked.connect(lambda: self._refresh_all_lists())
        s1_head.addWidget(b_new)
        s1_head.addWidget(b_del)
        s1_head.addWidget(b_ref)
        cr_l.addLayout(s1_head)

        tip = _fit_label(QLabel("每条 IF 规则都是独立事件，可放进批量执行。单击下面任意一条，就在下方编辑区载入修改（只动内存）。"))
        tip.setObjectName("mutedLabel")
        cr_l.addWidget(tip)

        self.rule_list = QListWidget()
        self.rule_list.setMinimumWidth(0)
        self.rule_list.setAlternatingRowColors(True)
        self.rule_list.setMinimumHeight(90)
        self.rule_list.setMaximumHeight(158)
        self.rule_list.itemClicked.connect(self._on_rule_item_clicked)
        cr_l.addWidget(self.rule_list)
        ll.addWidget(card_rules)

        # ② 编辑当前规则条件与保存（倒角圆角面板框住名称、触发条件与测试参数）
        card_edit = panel_card(margins=(16, 14, 16, 14), spacing=10)
        ce_l = card_edit.layout()
        s2_head = QHBoxLayout()
        s2_head.setSpacing(12)
        s2_head.addWidget(title("编辑 IF 事件"))
        self.lbl_editing = _fit_label(QLabel(""))
        s2_head.addWidget(self.lbl_editing, 1)
        ce_l.addLayout(s2_head)

        nrow = QHBoxLayout()
        nrow.setSpacing(10)
        nrow.addWidget(QLabel("规则名称:"))
        self.ed_name = QLineEdit()
        self.ed_name.setMinimumWidth(120)
        self.ed_name.setMaximumWidth(460)
        self.ed_name.setMinimumHeight(34)
        self.ed_name.textChanged.connect(self._update_editing_label)
        nrow.addWidget(self.ed_name, 1)
        nrow.addStretch(1)
        b_save = QPushButton("保存 IF 规则")
        b_save.setProperty("role", "primary")
        b_save.setMinimumSize(140, 38)
        b_save.clicked.connect(self.save_rule)
        b_add_batch = QPushButton("保存并加入队列")
        b_add_batch.setMinimumSize(150, 38)
        b_add_batch.setToolTip("先保存这条 IF 规则，再把它作为事件追加到「批量执行」当前分组末尾")
        b_add_batch.clicked.connect(self.save_and_enqueue)
        nrow.addWidget(b_save)
        nrow.addWidget(b_add_batch)
        ce_l.addLayout(nrow)
        ce_l.addWidget(sep())

        ce_l.addWidget(sub("IF · 触发条件"))
        self.cond_root = _CondFields()
        w_cond_wrap = QWidget()
        w_cond_wrap.setMinimumWidth(0)
        w_cond_wrap.setMaximumWidth(820)
        w_cond_wrap.setStyleSheet("background: transparent; border: none;")
        cw = QHBoxLayout(w_cond_wrap)
        cw.setContentsMargins(0, 0, 0, 0)
        cw.addWidget(self.cond_root)
        cw.addStretch(1)
        ce_l.addWidget(w_cond_wrap)

        t_row = QHBoxLayout()
        t_row.setSpacing(10)
        b_test = QPushButton("测试当前条件")
        b_test.setProperty("role", "primary")
        b_test.setMinimumSize(140, 36)
        b_test.setToolTip("只判定上面的 IF 条件是否成立（在下方画布画框标注），不执行下面的 IF/ELSE 分支动作")
        b_test.clicked.connect(self.test_condition)
        b_dry = QPushButton("试运行整条规则")
        b_dry.setMinimumSize(160, 36)
        b_dry.setToolTip("预演整条 IF 规则：包含 IF/ELSE（含嵌套 IF）分支里的宏与自定义动作，全程不动真鼠标，步骤见底部运行日志")
        b_dry.clicked.connect(self.dry_run_rule)
        t_row.addWidget(b_test)
        t_row.addWidget(b_dry)
        self.lbl_test_res = _fit_label(QLabel("「测试当前条件」只判条件；要预演分支动作请点「试运行整条规则」（均不点真鼠标）"))
        self.lbl_test_res.setObjectName("mutedLabel")
        t_row.addWidget(self.lbl_test_res, 1)
        ce_l.addLayout(t_row)
        ll.addWidget(card_edit)

        # ③ 分支区：页面够宽，绿色 IF 与橙色 ELSE 左右并排各约一半（仍是同一个纵向页面内的一行）
        br_row = QHBoxLayout()
        br_row.setSpacing(36)
        tw = QWidget()
        if hasattr(self.ctx, "register_card_widget"):
            self.ctx.register_card_widget(tw)
        tv = QVBoxLayout(tw)
        tv.setContentsMargins(14, 12, 14, 14)
        tv.setSpacing(8)
        tv.addWidget(sub("条件成立时执行（IF）", "#22c55e"))
        self.then_editor = _BranchEditor(self.get_cross_pos)
        tv.addWidget(self.then_editor)
        tv.addStretch(1)
        ew = QWidget()
        if hasattr(self.ctx, "register_card_widget"):
            self.ctx.register_card_widget(ew)
        ev = QVBoxLayout(ew)
        ev.setContentsMargins(14, 12, 14, 14)
        ev.setSpacing(8)
        ev.addWidget(sub("条件不成立时执行（ELSE）", "#f59e0b"))
        self.else_editor = _BranchEditor(self.get_cross_pos)
        ev.addWidget(self.else_editor)
        ev.addStretch(1)
        br_row.addWidget(tw, 1)
        br_row.addWidget(ew, 1)
        ll.addLayout(br_row)

        # ④ 画面预览与折叠 OCR 辅助工具（倒角圆角面板框住）
        card_pv = panel_card(margins=(16, 14, 16, 14), spacing=10)
        cp_l = card_pv.layout()
        bar = QHBoxLayout()
        bar.setSpacing(10)
        bar.addWidget(title("画面预览与定位"))
        bar.addWidget(sticker_label("爱你.png", STICKER_SMALL_SIZE))
        bar.addStretch()
        b_ref_pv = QPushButton("刷新画面")
        b_ref_pv.clicked.connect(self.refresh_preview)
        self.cb_live = QCheckBox("实时预览")
        self.cb_live.toggled.connect(self._toggle_live)
        self.cb_cmode = QComboBox()
        self.cb_cmode.addItem("十字光标定位", userData="point")
        self.cb_cmode.addItem("拖拽框选 OCR 区域", userData="roi")
        self.cb_cmode.setMinimumContentsLength(9)
        self.cb_cmode.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_cmode.currentIndexChanged.connect(lambda _i: self.canvas.set_mode(self.cb_cmode.currentData()))
        b_clear_roi = QPushButton("清除框选区域")
        b_clear_roi.clicked.connect(self.clear_roi)
        bar.addWidget(b_ref_pv)
        bar.addWidget(self.cb_live)
        bar.addWidget(self.cb_cmode)
        bar.addWidget(b_clear_roi)
        cp_l.addLayout(bar)

        self.canvas = PreviewCanvas(min_height=270)
        self.canvas.setMaximumHeight(420)
        self.canvas.crosshairChanged.connect(self._on_cross)
        self.canvas.regionSelected.connect(self._on_roi)
        cp_l.addWidget(self.canvas)

        pos_row = QHBoxLayout()
        self.lbl_pos = _fit_label(QLabel("当前十字位置：(861, 484)"))
        self.lbl_pos.setObjectName("mutedLabel")
        self._cross = (861.0, 484.0)
        pos_hint = _fit_label(QLabel("提示：先把画面上的十字拖到目标按钮处，再到上方分支点「+十字处点击」"))
        pos_hint.setObjectName("mutedLabel")
        pos_row.addWidget(self.lbl_pos, 1)
        pos_row.addWidget(pos_hint, 1)
        cp_l.addLayout(pos_row)

        self.b_ocr_toggle = QPushButton("▸ 展开 OCR 文字识别辅助工具（看画面能识别出哪些词）")
        self.b_ocr_toggle.setCheckable(True)
        self.b_ocr_toggle.setMaximumWidth(430)
        self.b_ocr_toggle.toggled.connect(self._toggle_ocr_panel)
        cp_l.addWidget(self.b_ocr_toggle)

        self.w_ocr_panel = QWidget()
        self.w_ocr_panel.setStyleSheet("background: transparent; border: none;")
        wl = QVBoxLayout(self.w_ocr_panel)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(6)
        orow = QHBoxLayout()
        orow.setSpacing(10)
        self.b_ocr = QPushButton("识别画面文字")
        self.b_ocr.setProperty("role", "primary")
        self.b_ocr.clicked.connect(self.run_ocr)
        self.cb_ocr_roi = QCheckBox("只识别上方框选区域（更快）")
        self.cb_ocr_roi.setChecked(True)
        orow.addWidget(self.b_ocr)
        orow.addWidget(self.cb_ocr_roi)
        orow.addStretch(1)
        wl.addLayout(orow)
        self.ocr_box = QPlainTextEdit()
        self.ocr_box.setReadOnly(True)
        self.ocr_box.setMinimumHeight(90)
        self.ocr_box.setMaximumHeight(140)
        self.ocr_box.setPlaceholderText("点「识别画面文字」后逐行显示文字与中心坐标，选中文字复制到上方关键词框即可。")
        wl.addWidget(self.ocr_box)
        self.w_ocr_panel.setVisible(False)
        cp_l.addWidget(self.w_ocr_panel)
        ll.addWidget(card_pv)
        ll.addStretch(1)

        self.page_scroll.setWidget(page_w)
        root.addWidget(self.page_scroll)

        self.reload_templates()
        self.reload_rules()
        self.new_rule()

    # 兼容外部/测试直接访问根条件控件属性（代理到 self.cond_root）
    @property
    def _roi(self):
        return self.cond_root.roi

    @_roi.setter
    def _roi(self, val):
        self.cond_root.roi = val

    @property
    def cb_cond_type(self):
        return self.cond_root.cb_cond_type

    @property
    def sp_timeout(self):
        return self.cond_root.sp_timeout

    @property
    def ed_kw(self):
        return self.cond_root.ed_kw

    @property
    def cb_match(self):
        return self.cond_root.cb_match

    @property
    def cb_tmpl(self):
        return self.cond_root.cb_tmpl

    @property
    def sp_thresh(self):
        return self.cond_root.sp_thresh

    @property
    def btn_auto_click(self):
        return self.cond_root.btn_auto_click

    @property
    def sp_ac_ox(self):
        return self.cond_root.sp_ac_ox

    @property
    def sp_ac_oy(self):
        return self.cond_root.sp_ac_oy

    @property
    def cb_ac_all(self):
        return self.cond_root.cb_ac_all

    # ---------- 基础刷新与坐标 ----------
    def _toggle_ocr_panel(self, checked: bool) -> None:
        self.w_ocr_panel.setVisible(bool(checked))
        self.b_ocr_toggle.setText("▾ 收起 OCR 文字识别辅助工具" if checked else "▸ 展开 OCR 文字识别辅助工具（看画面能识别出哪些词）")

    def get_cross_pos(self) -> tuple[float, float]:
        if self.canvas.crosshair is not None:
            return self.canvas.crosshair
        return self._cross

    def _on_cross(self, x: float, y: float) -> None:
        self._cross = (x, y)
        self.lbl_pos.setText(f"十字：({int(round(x))}, {int(round(y))})")

    def _on_roi(self, x: int, y: int, w: int, h: int) -> None:
        self._roi = [x, y, w, h]
        self.lbl_pos.setText(f"OCR 区域：({x},{y}) {w}×{h}（已随规则记录）")

    def clear_roi(self) -> None:
        self._roi = None
        self.canvas.overlays = []
        self.canvas.update()
        self.lbl_pos.setText(f"十字：({int(round(self.get_cross_pos()[0]))}, {int(round(self.get_cross_pos()[1]))})（已恢复全屏识别）")

    def reload_templates(self) -> None:
        self.cond_root.reload_templates()
        self.then_editor.reload_templates()
        self.else_editor.reload_templates()

    # ---------- IF 规则事件列表（增删改查） ----------
    def reload_rules(self, select_name: str | None = None) -> None:
        keep = select_name or self._loaded_name
        cur_item = self.rule_list.currentItem()
        if keep is None and cur_item is not None:
            keep = cur_item.data(ROLE_RULE_NAME)
        self.rule_list.blockSignals(True)
        self.rule_list.clear()
        tasks = list_if_rules()
        selected_row = -1
        for i, t in enumerate(tasks):
            s = next((x for x in t.steps if x.type == "if_else"), None)
            brief = "IF 规则"
            if s is not None:
                cond = f"OCR「{s.cond_keyword}」" if s.cond_type == "ocr_text" else f"图[{s.template}]"
                nested_mark = " · 含嵌套" if any(x.type == "if_else" for x in s.then_steps + s.else_steps) else ""
                brief = cond + (" · 自动点" if s.cond_auto_click else "") + nested_mark
            w = QListWidgetItem(f"{t.name}      ——      {brief}")
            w.setData(ROLE_RULE_NAME, t.name)
            w.setToolTip(f"{t.name}\n{t.steps[0].describe() if t.steps else ''}\n（单击在下方载入编辑；可加入批量执行队列）")
            w.setSizeHint(QSize(200, 40))
            # 不再硬编码深色背景，交由主题交替行色与选中态渲染（浅色透白模式下不再出现黑色长条）
            w.setData(Qt.ItemDataRole.BackgroundRole, None)
            self.rule_list.addItem(w)
            if keep and t.name == keep:
                selected_row = i
        self.rule_list.blockSignals(False)
        self.lbl_rule_count.setText(f"共 {len(tasks)} 条 IF 规则事件")
        if selected_row >= 0:
            self.rule_list.setCurrentRow(selected_row)
        self.then_editor.reload_macros()
        self.else_editor.reload_macros()

    def _refresh_all_lists(self, select_name: str | None = None) -> None:
        self.reload_templates()
        self.reload_rules(select_name=select_name)
        bp = getattr(self.ctx, "batch_page", None)
        if bp is not None and hasattr(bp, "reload_library"):
            bp.reload_library()

    def _on_rule_item_clicked(self, item: QListWidgetItem) -> None:
        name = item.data(ROLE_RULE_NAME)
        if name:
            self.load_rule_by_name(name)

    def load_rule_by_name(self, name: str) -> bool:
        t = find_macro_by_name(name)
        if t is None:
            self.ctx.log("WARN", f"未找到 IF 规则「{name}」对应的文件")
            return False
        if_step = next((s for s in t.steps if s.type == "if_else"), None)
        if if_step is None:
            self.ctx.log("WARN", f"「{name}」不包含 IF/ELSE 步骤，不是 IF 规则事件")
            return False
        self._loading = True
        self._loaded_name = t.name
        self._loaded_path = find_if_rule_file(name)
        self._step_to_ui(Step.from_dict(if_step.to_dict()), t.name)
        self._loading = False
        self.rule_list.blockSignals(True)
        self.rule_list.clearSelection()
        for i in range(self.rule_list.count()):
            if self.rule_list.item(i).data(ROLE_RULE_NAME) == t.name:
                self.rule_list.setCurrentRow(i)
                break
        self.rule_list.blockSignals(False)
        self._update_editing_label()
        self.ctx.log("INFO", f"已载入 IF 规则「{t.name}」（仅内存编辑，点「保存 IF 规则」才写文件）")
        return True

    def load_selected_rule(self) -> None:
        item = self.rule_list.currentItem()
        if item is None:
            self.ctx.log("WARN", "请先在左侧列表单击一条 IF 规则，或点「＋ 新建规则」创建新规则")
            return
        self.load_rule_by_name(item.data(ROLE_RULE_NAME))

    def delete_selected_rule(self) -> bool:
        item = self.rule_list.currentItem()
        name = item.data(ROLE_RULE_NAME) if item is not None else (self._loaded_name or "")
        if not name:
            self.ctx.log("WARN", "请先在左侧列表选中要删除的 IF 规则")
            return False
        p = find_if_rule_file(name)
        if p is None:
            QMessageBox.information(self, "文件不存在", f"未在 macros/ 中找到规则「{name}」的文件，可能已被外部移除。")
            self.reload_rules()
            return False

        ret = QMessageBox.question(
            self,
            "确认删除 IF 规则文件",
            f"确定从磁盘删除这条 IF 规则文件吗？\n\n规则名称：{name}\n文件名：{p.name}\n\n"
            "只删除这一个 IF 规则 JSON 文件，不影响任何普通宏文件或模板图片。\n"
            "删除后不可恢复（若只是想不让它运行，建议到「批量执行」页从队列删除对应项）。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if ret != QMessageBox.StandardButton.Yes:
            return False

        try:
            deleted = delete_if_rule_file(name)
        except Exception as e:
            QMessageBox.warning(self, "删除失败", str(e))
            self.ctx.log("ERROR", f"删除 IF 规则失败：{e}")
            return False

        was_loaded = (self._loaded_name == name)
        if was_loaded:
            self._loaded_name = None
            self._loaded_path = None
            self._update_editing_label()
        self.reload_rules()
        bp = getattr(self.ctx, "batch_page", None)
        if bp is not None and hasattr(bp, "reload_library"):
            bp.reload_library()
        self.ctx.log("SUCCESS", f"已删除 IF 规则文件：{deleted.name}" + ("（编辑区内容仍保留在内存中）" if was_loaded else ""))
        return True

    # ---------- 表单与规则对象转换 ----------
    def _toggle_cond_rows(self) -> None:
        self.cond_root._toggle_cond_rows()

    def _on_auto_click_toggled(self, checked: bool) -> None:
        self.cond_root._on_auto_click_toggled(checked)

    def apply_theme(self, mode: str) -> None:
        self._ui_mode = mode if mode in ("dark", "light") else "dark"
        self._update_editing_label()

    def _update_editing_label(self, *args) -> None:
        p = PALETTES.get(getattr(self, "_ui_mode", "dark"), PALETTES["dark"])
        name_in_box = self.ed_name.text().strip()
        if self._loaded_name is None:
            self.lbl_editing.setText("状态：新规则（仅在内存，点「保存 IF 规则」才写文件）")
            self.lbl_editing.setStyleSheet(f"font-size:14px; font-weight:bold; color:{p['warn']};")
        elif name_in_box and name_in_box != self._loaded_name:
            self.lbl_editing.setText(f"状态：已改名称（保存将另存为新文件，原规则「{self._loaded_name}」保留不动）")
            self.lbl_editing.setStyleSheet(f"font-size:14px; font-weight:bold; color:{p['warn']};")
        else:
            self.lbl_editing.setText(f"状态：正在编辑已保存规则「{self._loaded_name}」（未点保存前不落盘）")
            self.lbl_editing.setStyleSheet(f"font-size:14px; font-weight:bold; color:{p['accent']};")

    def _step_to_ui(self, s: Step, rule_name: str) -> None:
        self.ed_name.setText(rule_name)
        self.cond_root.fill_from_step(s)
        self.then_editor.fill(s.then_steps)
        self.else_editor.fill(s.else_steps)
        self._update_editing_label()

    def _suggest_new_name(self) -> str:
        existing = {t.name for t in list_if_rules()}
        i = 1
        while f"新IF规则_{i}" in existing:
            i += 1
        return f"新IF规则_{i}"

    def new_rule(self) -> None:
        self._loaded_name = None
        self._loaded_path = None
        self._loading = True
        s = Step(
            type="if_else", cond_type="ocr_text", cond_keyword="灭星舟",
            timeout_s=3.0, interval=0.5,
            then_steps=[], else_steps=[],
        )
        self.rule_list.blockSignals(True)
        self.rule_list.clearSelection()
        self.rule_list.setCurrentItem(None)
        self.rule_list.blockSignals(False)
        self._loading = False
        self._step_to_ui(s, self._suggest_new_name())

    def _build_step_from_ui(self) -> Step:
        s = Step(type="if_else", interval=0.5)
        self.cond_root.apply_to_step(s)
        s.then_steps = self.then_editor.build_steps()
        s.else_steps = self.else_editor.build_steps()
        return s

    def save_rule(self) -> bool:
        name = self.ed_name.text().strip() or f"规则_{self.ed_kw.text().strip() or '未命名'}"
        self.ed_name.setText(name)
        target = MacroTask(name=name).file_path()

        is_same_file = self._loaded_path is not None and target.resolve() == self._loaded_path.resolve()
        if target.exists() and not is_same_file:
            ret = QMessageBox.question(
                self,
                "名称已存在",
                f"macros/ 下已存在名为「{name}」的宏/规则文件，但当前未载入该文件。\n确定覆盖它吗？\n"
                "（提示：点「取消」后改个新名字保存，可保留原文件不动）",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ret != QMessageBox.StandardButton.Yes:
                return False

        step = self._build_step_from_ui()
        task = MacroTask(
            name=name, steps=[step], start_delay_s=1.0, max_duration_s=120.0,
            step_retries=0, on_error="ignore", max_task_retries=0,
            remark="IF/ELSE 条件规则事件（可在批量执行或调用宏中直接运行）",
        )
        target.write_text(json.dumps(task.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        self._loaded_name = name
        self._loaded_path = target
        self._update_editing_label()
        self._refresh_all_lists(select_name=name)
        self.ctx.log("SUCCESS", f"IF 规则事件「{name}」已保存（可直接加入批量队列执行）：{step.describe()}")
        return True

    def save_and_enqueue(self) -> None:
        if self.save_rule():
            name = self.ed_name.text().strip()
            self.ctx.add_to_batch(name)
            self.ctx.log("INFO", f"已将 IF 事件「{name}」加入「批量执行」队列，与其他宏一起排队执行")

    # ---------- 条件测试与整条试运行 ----------
    def _make_test_executor(self):
        from ...drivers.mouse import HumanMouse
        from ...drivers.win32 import get_client_rect, activate_window
        from ...engine.runner import MacroExecutor

        ex = MacroExecutor(
            capture=self.ctx.capture, mouse=HumanMouse(), log_fn=self.ctx.log,
            get_client_rect_fn=get_client_rect, activate_fn=activate_window, press_key_fn=lambda k: None,
            ocr_fn=lambda img, roi=None: OCR_SERVICE.recognize(img, roi=roi),
        )
        return ex

    def test_condition(self) -> None:
        step = self._build_step_from_ui()
        hwnd = self.ctx.resolve_run_hwnd()
        self.lbl_test_res.setText("正在识别当前画面（OCR 约 1~3 秒，不执行分支）…")
        self.lbl_test_res.setStyleSheet("font-size:14px; color:#38bdf8;")

        def _job():
            return self._make_test_executor().evaluate_condition_targets(step, hwnd, dry_run=True)

        th = FunctionThread(_job, self)
        self._threads.append(th)

        def _done(res):
            ok, detail, points, boxes = res
            branch_name = "IF 条件成立" if ok else "IF 条件不成立"
            extra = ""
            if ok and step.cond_auto_click and points:
                shown = ", ".join(
                    f"({px + step.cond_click_offset_x}, {py + step.cond_click_offset_y})" for px, py in points[:5]
                )
                extra = f"\n自动点击目标：{shown}（测试不真点）"
            branch_cnt = len(step.then_steps if ok else step.else_steps)
            extra += f"\n该分支已配 {branch_cnt} 个子步骤（点「试运行整条规则」可预演它们）" if branch_cnt else "\n该分支当前为「不执行」"
            self.lbl_test_res.setText(f"{branch_name}：{detail}{extra}")
            self.lbl_test_res.setStyleSheet(
                "font-size:14px; font-weight:bold; color:#22c55e;" if ok else "font-size:14px; font-weight:bold; color:#f59e0b;"
            )
            if ok and boxes:
                try:
                    img, _ = self.ctx.capture_current()
                    self.canvas.set_frame(img)
                    ov = [{"rect": b, "color": (34, 197, 94), "label": "命中", "thick": 2} for b in boxes]
                    if step.cond_auto_click:
                        for px, py in points:
                            cx, cy = px + step.cond_click_offset_x, py + step.cond_click_offset_y
                            ov.append({"rect": (cx - 8, cy - 8, 16, 16), "color": (245, 158, 11), "label": "将点击", "thick": 3})
                    self.canvas.overlays = ov
                    self.canvas.update()
                except Exception:
                    pass

        th.done.connect(_done)
        th.failed.connect(lambda err: (self.lbl_test_res.setText(f"条件测试失败：{err}"), self.ctx.log("ERROR", f"条件测试失败：{err}")))
        th.finished.connect(lambda: self._threads.remove(th) if th in self._threads else None)
        th.start()

    def dry_run_rule(self) -> None:
        """试运行整条规则（含 THEN/ELSE/嵌套 IF 分支预演），全程不点击真鼠标，过程写入底部运行日志。"""
        step = self._build_step_from_ui()
        hwnd = self.ctx.resolve_run_hwnd()
        name = self.ed_name.text().strip() or "未命名IF规则"
        task = MacroTask(
            name=name, steps=[step], start_delay_s=0.0, max_duration_s=120.0,
            step_retries=0, on_error="ignore", max_task_retries=0,
        )
        settings = dict(getattr(self.ctx, "settings", {}))
        settings["auto_activate_window"] = False
        self.lbl_test_res.setText("正在后台预演整条规则（含分支动作，不点真鼠标）…")
        self.lbl_test_res.setStyleSheet("font-size:14px; font-weight:bold; color:#38bdf8;")
        self.ctx.log("INFO", f"—— 开始试运行整条 IF 规则「{name}」（不会点击真鼠标，下方日志展示每一步）——")

        def _job():
            ex = self._make_test_executor()
            summary = ex.run_tasks([task], hwnd=hwnd, settings=settings, dry_run=True)
            return summary, ex.stats.get("steps_done", 0)

        th = FunctionThread(_job, self)
        self._threads.append(th)

        def _done(res):
            _summary, steps_done = res
            self.lbl_test_res.setText(f"预演完成：共预演执行 {steps_done} 个子动作步骤（含分支与嵌套 IF），未点鼠标；每一步详情请看下方「运行日志」")
            self.lbl_test_res.setStyleSheet("font-size:14px; font-weight:bold; color:#22c55e;")

        th.done.connect(_done)
        th.failed.connect(lambda err: (self.lbl_test_res.setText(f"试运行失败：{err}"), self.ctx.log("ERROR", f"试运行整条规则失败：{err}")))
        th.finished.connect(lambda: self._threads.remove(th) if th in self._threads else None)
        th.start()

    # ---------- OCR 辅助工具 ----------
    def run_ocr(self) -> None:
        try:
            img, _ = self.ctx.capture_current()
        except Exception as e:
            QMessageBox.warning(self, "截图失败", str(e))
            return
        roi = tuple(self._roi) if (self.cb_ocr_roi.isChecked() and self._roi) else None
        self.canvas.set_frame(img)
        overlays = []
        if roi:
            overlays.append({"rect": roi, "color": (56, 189, 248), "label": "OCR 区域"})
        self.canvas.overlays = overlays
        self.canvas.update()

        self.b_ocr.setEnabled(False)
        self.b_ocr.setText("识别中…")
        self.ocr_box.setPlainText("正在识别画面文字（首次需加载模型约 2~3 秒）…")

        def _job():
            return OCR_SERVICE.recognize(img, roi=roi)

        th = FunctionThread(_job, self)
        self._threads.append(th)

        def _done(items):
            self.b_ocr.setEnabled(True)
            self.b_ocr.setText("识别画面文字")
            lines = [f"{i + 1:2d}. {it.text}  （置信 {it.score:.2f}，中心 {it.center_x},{it.center_y}）" for i, it in enumerate(items)]
            self.ocr_box.setPlainText("\n".join(lines) if lines else "当前区域未识别到文字")
            all_ov = [{"rect": it.bbox_xywh, "color": (148, 163, 184), "label": "", "thick": 1} for it in items]
            self.canvas.overlays = all_ov + overlays
            self.canvas.update()
            self.ctx.log("SUCCESS", f"OCR 识别完成：共识别 {len(items)} 段文字")

        def _fail(err):
            self.b_ocr.setEnabled(True)
            self.b_ocr.setText("识别画面文字")
            self.ocr_box.setPlainText(f"识别失败：{err}")

        th.done.connect(_done)
        th.failed.connect(_fail)
        th.finished.connect(lambda: self._threads.remove(th) if th in self._threads else None)
        th.start()

    def refresh_preview(self) -> None:
        try:
            img, _ = self.ctx.capture_current()
            self.canvas.set_frame(img)
        except Exception as e:
            self.lbl_pos.setText(str(e))

    def _toggle_live(self, checked: bool) -> None:
        if checked:
            self.refresh_preview()
            self._live_timer.start()
        else:
            self._live_timer.stop()

    def _tick_live(self) -> None:
        if self.isVisible() and not self.ctx.is_running():
            self.refresh_preview()

    def showEvent(self, event) -> None:
        self.reload_templates()
        self.reload_rules()
        if self.canvas.frame_bgr is None and self.ctx.bound_hwnd:
            self.refresh_preview()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        if self.cb_live.isChecked():
            self.cb_live.setChecked(False)
        super().hideEvent(event)
