"""大功能一：宏录制与基础步骤编辑（左右两大区域，无嵌套小卡片）。"""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...config import TEMPLATE_DIR
from ...engine.models import (
    STEP_TYPE_LABELS,
    MacroTask,
    Step,
    list_macro_names,
    load_macro_from_file,
    list_macro_files,
)
from ...vision.matcher import imwrite_unicode
from ..canvas import PreviewCanvas
from ..theme import PALETTES
from ..widgets import EdgeDrawer, STICKER_SMALL_SIZE, sep, sticker_label, sub, title


class RecordPage(QWidget):
    def __init__(self, ctx, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.current_task = MacroTask(name="我的新宏", start_delay_s=1.0, on_error="ignore")
        self._source_path: Path | None = None
        self._loading = False

        self._live_timer = QTimer(self)
        self._live_timer.setInterval(600)
        self._live_timer.timeout.connect(self._tick_live)

        self._ui_mode = getattr(ctx, "_ui_theme", "dark") if getattr(ctx, "_ui_theme", "dark") in ("dark", "light") else "dark"
        root = QHBoxLayout(self)
        root.setContentsMargins(18, 14, 18, 14)
        root.setSpacing(16)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setHandleWidth(12)
        split.setChildrenCollapsible(False)

        # ===== 左：画面预览与打点（圆角卡片） =====
        left = QWidget()
        if hasattr(self.ctx, "register_card_widget"):
            self.ctx.register_card_widget(left)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(16, 12, 16, 14)
        ll.setSpacing(10)
        pv_title_row = QHBoxLayout()
        pv_title_row.setContentsMargins(0, 0, 0, 0)
        pv_title_row.addWidget(title("画面预览与打点"))
        pv_title_row.addWidget(sticker_label("嘿嘿.png", STICKER_SMALL_SIZE))
        pv_title_row.addStretch(1)
        ll.addLayout(pv_title_row)

        bar = QHBoxLayout()
        b_ref = QPushButton("刷新画面")
        b_ref.clicked.connect(self.refresh_preview)
        self.cb_live = QCheckBox("实时预览")
        self.cb_live.toggled.connect(self._toggle_live)
        self.cb_mode = QComboBox()
        self.cb_mode.addItem("十字光标打点", userData="point")
        self.cb_mode.addItem("连续快速打点", userData="rapid")
        self.cb_mode.addItem("拖拽框选做模板", userData="roi")
        self.cb_mode.currentIndexChanged.connect(self._mode_changed)
        bar.addWidget(b_ref)
        bar.addWidget(self.cb_live)
        bar.addWidget(self.cb_mode, 1)
        ll.addLayout(bar)

        self.canvas = PreviewCanvas(min_height=280)
        self.canvas.crosshairChanged.connect(self._on_crosshair)
        self.canvas.rapidClicked.connect(self._on_rapid)
        self.canvas.regionSelected.connect(self._on_roi)
        ll.addWidget(self.canvas, 1)

        bbar = QHBoxLayout()
        b_add_c = QPushButton("添加十字处点击")
        b_add_c.clicked.connect(self.add_crosshair_click)
        self.b_grec = QPushButton("● 在游戏里录制 (F10结束)")
        self.b_grec.setProperty("role", "primary")
        self.b_grec.clicked.connect(self._start_global_rec)
        bbar.addWidget(b_add_c)
        bbar.addWidget(self.b_grec, 1)
        ll.addLayout(bbar)

        self.lbl_hint = QLabel("打点只会先加入右侧列表，点击「保存宏」才会写入文件。")
        self.lbl_hint.setObjectName("mutedLabel")
        self.lbl_hint.setWordWrap(True)
        ll.addWidget(self.lbl_hint)
        left.setMinimumWidth(280)
        split.addWidget(left)

        # ===== 右：步骤编辑（圆角卡片 + 可展开参数面板，步骤列表占主要位置） =====
        right = QWidget()
        right.setMinimumWidth(0)
        if hasattr(self.ctx, "register_card_widget"):
            self.ctx.register_card_widget(right)
        rl = QVBoxLayout(right)
        rl.setContentsMargins(12, 12, 8, 14)
        rl.setSpacing(8)

        trow = QHBoxLayout()
        trow.setSpacing(8)
        trow.addWidget(title("宏步骤编辑"))
        trow.addStretch(1)
        self.b_params = QPushButton("参数 ▾")
        self.b_params.setCheckable(True)
        self.b_params.setMinimumHeight(30)
        self.b_params.setToolTip("点击展开 / 收起添加与修改步骤的参数面板（也可点最右侧小左箭头）")
        trow.addWidget(self.b_params)
        rl.addLayout(trow)

        r1 = QHBoxLayout()
        r1.setSpacing(6)
        self.cb_lib = QComboBox()
        self.cb_lib.setMinimumWidth(40)
        self.cb_lib.setMinimumContentsLength(3)
        self.cb_lib.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cb_lib.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.cb_lib.setToolTip("选择已有宏文件（下拉列表可查看完整名称）")
        b_load = QPushButton("载入")
        b_load.setStyleSheet("padding:5px 6px;")
        b_load.setToolTip("载入编辑选中的宏")
        b_load.clicked.connect(self.load_selected_macro)
        b_new = QPushButton("新建")
        b_new.setStyleSheet("padding:5px 6px;")
        b_new.clicked.connect(self.new_macro)
        b_save = QPushButton("保存宏")
        b_save.setStyleSheet("padding:5px 7px; font-weight:bold;")
        b_save.setProperty("role", "primary")
        b_save.clicked.connect(self.save_current)
        r1.addWidget(self.cb_lib, 1)
        r1.addWidget(b_load)
        r1.addWidget(b_new)
        r1.addWidget(b_save)
        rl.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(8)
        r2.addWidget(QLabel("宏名称："))
        self.ed_name = QLineEdit()
        self.ed_name.setMinimumWidth(60)
        r2.addWidget(self.ed_name, 1)
        rl.addLayout(r2)

        self.table = QTableWidget(0, 4)
        self.table.setMinimumWidth(0)
        self.table.setMinimumHeight(150)
        self.table.setStyleSheet("QTableWidget::item { padding:6px 4px; } QHeaderView::section { padding:7px 4px; }")
        self.table.setHorizontalHeaderLabels(["序", "类型", "动作内容", "间隔"])
        self.table.setToolTip("一条鼠标点击/等待事件占一行，按顺序罗列。选中某行后点上方「参数 ▾」可修改参数；IF/调用宏步骤请到「IF / ELSE」页添加")
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.horizontalHeader().setStretchLastSection(False)
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 28)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(1, 72)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(3, 56)
        self.table.itemSelectionChanged.connect(self._load_form_from_sel)
        rl.addWidget(self.table, 1)

        tb = QHBoxLayout()
        tb.setSpacing(6)
        for label, fn in (("上移", lambda: self.move_step(-1)), ("下移", lambda: self.move_step(1)), ("删除步骤", self.del_step)):
            b = QPushButton(label)
            b.clicked.connect(fn)
            tb.addWidget(b)
        tb.addStretch(1)
        rl.addLayout(tb)

        # ===== 抽屉参数面板：所有参数纵向分行排布，最小宽度小，绝不向右超出窗口 =====
        params = QWidget()
        params.setMinimumWidth(0)
        pl = QVBoxLayout(params)
        pl.setContentsMargins(14, 12, 14, 12)
        pl.setSpacing(8)
        pr_sub_row = QHBoxLayout()
        pr_sub_row.addWidget(sub("添加 / 修改选中步骤"))
        pr_sub_row.addWidget(sticker_label("乖巧.png", STICKER_SMALL_SIZE))
        pr_sub_row.addStretch(1)
        pl.addLayout(pr_sub_row)

        type_row = QHBoxLayout()
        type_row.setSpacing(8)
        type_row.addWidget(QLabel("类型:"))
        self.cb_type = QComboBox()
        self.cb_type.addItem("鼠标点击", userData="click")
        self.cb_type.addItem("固定等待", userData="wait")
        self.cb_type.addItem("键盘按键", userData="key")
        self.cb_type.addItem("视觉/OCR校验", userData="verify")
        self.cb_type.setMinimumWidth(0)
        self.cb_type.currentIndexChanged.connect(self._toggle_fields)
        type_row.addWidget(self.cb_type, 1)
        pl.addLayout(type_row)

        xy_row = QHBoxLayout()
        xy_row.setSpacing(6)
        self.lbl_x = QLabel("X:")
        self.lbl_y = QLabel("Y:")
        self.sp_x = QSpinBox(minimum=0, maximum=9999)
        self.sp_y = QSpinBox(minimum=0, maximum=9999)
        self.sp_x.setMinimumWidth(64)
        self.sp_y.setMinimumWidth(64)
        self.sp_x.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.sp_y.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        xy_row.addWidget(self.lbl_x)
        xy_row.addWidget(self.sp_x, 1)
        xy_row.addWidget(self.lbl_y)
        xy_row.addWidget(self.sp_y, 1)
        pl.addLayout(xy_row)

        int_row = QHBoxLayout()
        int_row.setSpacing(8)
        self.lbl_int = QLabel("间隔(s):")
        self.sp_int = QDoubleSpinBox(minimum=0.05, maximum=3600.0, value=0.5, singleStep=0.1)
        self.sp_int.setMinimumWidth(80)
        self.sp_int.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        int_row.addWidget(self.lbl_int)
        int_row.addWidget(self.sp_int, 1)
        pl.addLayout(int_row)

        tmpl_row = QHBoxLayout()
        tmpl_row.setSpacing(8)
        self.lbl_tmpl = QLabel("参考图:")
        self.cb_tmpl = QComboBox()
        self.cb_tmpl.setMinimumWidth(0)
        self.cb_tmpl.setMinimumContentsLength(6)
        self.cb_tmpl.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        tmpl_row.addWidget(self.lbl_tmpl)
        tmpl_row.addWidget(self.cb_tmpl, 1)
        pl.addLayout(tmpl_row)

        opts_row = QHBoxLayout()
        opts_row.setSpacing(12)
        self.cb_use = QCheckBox("找图纠偏")
        self.cb_req = QCheckBox("找不到不盲点")
        opts_row.addWidget(self.cb_use)
        opts_row.addWidget(self.cb_req)
        opts_row.addStretch(1)
        pl.addLayout(opts_row)

        verify_row = QHBoxLayout()
        verify_row.setSpacing(8)
        self.cb_vmode = QComboBox()
        self.cb_vmode.addItem("图像校验", userData="image")
        self.cb_vmode.addItem("OCR文字", userData="ocr_text")
        self.cb_vmode.setMinimumWidth(0)
        self.cb_vmode.setMaximumWidth(110)
        self.ed_text = QLineEdit()
        self.ed_text.setMinimumWidth(0)
        self.ed_text.setPlaceholderText("OCR关键词")
        verify_row.addWidget(self.cb_vmode)
        verify_row.addWidget(self.ed_text, 1)
        pl.addLayout(verify_row)

        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        key_row.addWidget(QLabel("按键:"))
        self.cb_key = QComboBox()
        self.cb_key.setMinimumWidth(0)
        for k in ("esc", "enter", "tab", "space"):
            self.cb_key.addItem(k.upper(), userData=k)
        key_row.addWidget(self.cb_key, 1)
        pl.addLayout(key_row)

        err_row = QHBoxLayout()
        err_row.setSpacing(8)
        err_row.addWidget(QLabel("失败后:"))
        self.cb_err = QComboBox()
        self.cb_err.addItem("跳过该步继续", userData="ignore")
        self.cb_err.addItem("停止运行", userData="stop")
        self.cb_err.addItem("回主界面重试", userData="goto_main")
        self.cb_err.setMinimumWidth(0)
        err_row.addWidget(self.cb_err, 1)
        pl.addLayout(err_row)
        pl.addWidget(sep())

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        b_add = QPushButton("+ 添加步骤")
        b_add.setProperty("role", "primary")
        b_add.setMinimumHeight(36)
        b_add.clicked.connect(self.add_step)
        b_upd = QPushButton("更新选中行")
        b_upd.setMinimumHeight(36)
        b_upd.clicked.connect(self.update_step)
        btn_row.addWidget(b_add, 1)
        btn_row.addWidget(b_upd, 1)
        pl.addLayout(btn_row)
        pl.addStretch(1)
        self._toggle_fields()

        self.drawer = EdgeDrawer(right, params, drawer_width=324, label="步骤参数", initially_open=False)
        self.b_params.toggled.connect(self.drawer.set_expanded)
        self.drawer.toggled.connect(self._on_drawer_toggled)
        right.setMinimumWidth(0)

        split.addWidget(self.drawer)
        split.setCollapsible(0, False)
        split.setCollapsible(1, False)
        split.setStretchFactor(0, 5)
        split.setStretchFactor(1, 4)
        self.split = split
        saved_sizes = getattr(self.ctx, "settings", {}).get("record_split_sizes")
        if isinstance(saved_sizes, list) and len(saved_sizes) == 2 and all(int(x) > 0 for x in saved_sizes):
            split.setSizes([int(saved_sizes[0]), int(saved_sizes[1])])
        else:
            split.setSizes([388, 332])
        split.splitterMoved.connect(self._on_split_moved)
        root.addWidget(split, 1)

        self.reload_library()
        self._load_ui(self.current_task)
        self.reload_templates()

    # ---------- 下拉与加载 ----------
    def _on_drawer_toggled(self, on: bool) -> None:
        self.b_params.blockSignals(True)
        self.b_params.setChecked(bool(on))
        self.b_params.blockSignals(False)
        self.b_params.setText("收起参数 ▴" if on else "参数 ▾")

    def apply_theme(self, mode: str) -> None:
        self._ui_mode = mode if mode in ("dark", "light") else "dark"
        self._refresh_table(self._sel_row())

    def _on_split_moved(self, _pos: int, _index: int) -> None:
        sizes = self.split.sizes()
        if sum(sizes) > 0 and isinstance(getattr(self.ctx, "settings", None), dict):
            self.ctx.settings["record_split_sizes"] = list(sizes)

    def reload_library(self) -> None:
        cur = self.cb_lib.currentData()
        self.cb_lib.blockSignals(True)
        self.cb_lib.clear()
        self.cb_lib.addItem("（选择要编辑的宏）", userData=None)
        for n in list_macro_names():
            self.cb_lib.addItem(n, userData=n)
        if cur:
            idx = self.cb_lib.findData(cur)
            if idx >= 0:
                self.cb_lib.setCurrentIndex(idx)
        self.cb_lib.blockSignals(False)
        self.cb_lib.setToolTip(f"当前：{self.cb_lib.currentText()}\n下拉列表可查看并选择其它宏文件")

    def reload_templates(self) -> None:
        cur = self.cb_tmpl.currentData()
        self.cb_tmpl.clear()
        self.cb_tmpl.addItem("（无）", userData="")
        for p in sorted(TEMPLATE_DIR.glob("*.png")):
            self.cb_tmpl.addItem(p.name, userData=p.name)
        if cur and self.cb_tmpl.findData(cur) >= 0:
            self.cb_tmpl.setCurrentIndex(self.cb_tmpl.findData(cur))

    def load_selected_macro(self) -> None:
        name = self.cb_lib.currentData()
        if not name:
            return
        self.load_macro_for_edit(name)

    def load_macro_for_edit(self, name: str) -> None:
        from ...engine.models import find_macro_by_name

        t = find_macro_by_name(name)
        if t is None:
            return
        self._source_path = None
        for p in list_macro_files():
            try:
                if load_macro_from_file(p).name == t.name:
                    self._source_path = p
                    break
            except Exception:
                pass
        self.current_task = t
        self._load_ui(t)
        self.ctx.log("INFO", f"已载入宏「{t.name}」（{len(t.steps)} 步），修改后点「保存宏」生效")

    def new_macro(self) -> None:
        self.current_task = MacroTask(name=f"新宏_{len(list_macro_names()) + 1}", start_delay_s=1.0, on_error="ignore")
        self._source_path = None
        self._load_ui(self.current_task)

    def _load_ui(self, t: MacroTask) -> None:
        self._loading = True
        self.ed_name.setText(t.name)
        idx = self.cb_err.findData(t.on_error)
        self.cb_err.setCurrentIndex(max(0, idx))
        self._loading = False
        self._refresh_table()

    def save_current(self) -> bool:
        self.current_task.name = self.ed_name.text().strip() or "未命名宏"
        self.current_task.on_error = self.cb_err.currentData()
        target = self.current_task.file_path()

        # 防误覆盖保护：若目标已存在且不是当前载入的来源文件，先询问
        if target.exists() and (self._source_path is None or target.resolve() != self._source_path.resolve()):
            ret = QMessageBox.question(
                self, "覆盖确认", f"文件「{target.name}」已存在且不是当前载入的宏，确定覆盖吗？"
            )
            if ret != QMessageBox.StandardButton.Yes:
                return False
        target.write_text(json.dumps(self.current_task.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        self._source_path = target
        self.reload_library()
        self.ctx.log("SUCCESS", f"已保存宏「{self.current_task.name}」（{len(self.current_task.steps)} 步）")
        return True

    # ---------- 表格与表单 ----------
    def _refresh_table(self, sel: int | None = None) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.current_task.steps))
        for r, s in enumerate(self.current_task.steps):
            vals = [str(r + 1), STEP_TYPE_LABELS.get(s.type, s.type), s.describe(), f"{s.interval:.2f}s"]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if not s.enabled:
                    it.setForeground(QColor("#94a3b8"))
                self.table.setItem(r, c, it)
        self.table.blockSignals(False)
        if sel is not None and 0 <= sel < len(self.current_task.steps):
            self.table.selectRow(sel)

    def _sel_row(self) -> int:
        rows = self.table.selectionModel().selectedRows()
        return rows[0].row() if rows else -1

    def _load_form_from_sel(self) -> None:
        r = self._sel_row()
        if r < 0 or r >= len(self.current_task.steps):
            return
        s = self.current_task.steps[r]
        self._loading = True
        if self.cb_type.findData(s.type) >= 0:
            self.cb_type.setCurrentIndex(self.cb_type.findData(s.type))
        self.sp_x.setValue(s.x)
        self.sp_y.setValue(s.y)
        self.sp_int.setValue(s.interval)
        if s.template:
            if self.cb_tmpl.findData(s.template) < 0:
                self.cb_tmpl.addItem(s.template, userData=s.template)
            self.cb_tmpl.setCurrentIndex(max(0, self.cb_tmpl.findData(s.template)))
        else:
            self.cb_tmpl.setCurrentIndex(0)
        self.cb_use.setChecked(s.use_template)
        self.cb_req.setChecked(s.require_template)
        self.cb_vmode.setCurrentIndex(max(0, self.cb_vmode.findData(s.verify_mode)))
        self.ed_text.setText(s.target_text)
        self.cb_key.setCurrentIndex(max(0, self.cb_key.findData(s.key_name)))
        self.canvas.set_crosshair(s.x, s.y)
        self._loading = False
        self._toggle_fields()

    def _toggle_fields(self) -> None:
        t = self.cb_type.currentData()
        is_click = t == "click"
        is_verify = t == "verify"
        is_key = t == "key"
        for w in (self.lbl_x, self.sp_x, self.lbl_y, self.sp_y):
            w.setVisible(is_click)
        for w in (self.lbl_tmpl, self.cb_tmpl):
            w.setVisible(is_click or is_verify)
        self.cb_use.setVisible(is_click)
        self.cb_req.setVisible(is_click)
        self.cb_vmode.setVisible(is_verify)
        self.ed_text.setVisible(is_verify)
        self.cb_key.setVisible(is_key)
        self.lbl_int.setText("等待(s):" if t == "wait" else "间隔(s):")

    def _build_step(self, t: str) -> Step:
        s = Step(type=t, interval=self.sp_int.value())
        if t == "click":
            s.x, s.y = self.sp_x.value(), self.sp_y.value()
            s.template = self.cb_tmpl.currentData() or ""
            s.use_template = self.cb_use.isChecked()
            s.require_template = self.cb_req.isChecked()
            if s.use_template and s.search_radius == 0:
                s.search_radius = 180
            try:
                _, cr = self.ctx.capture_current()
                s.base_w, s.base_h = cr.width, cr.height
            except Exception:
                pass
        elif t == "verify":
            s.verify_mode = self.cb_vmode.currentData()
            s.target_text = self.ed_text.text().strip()
            s.template = self.cb_tmpl.currentData() or ""
            s.timeout_s = 4.0
        elif t == "key":
            s.key_name = self.cb_key.currentData()
        return s

    def add_step(self) -> None:
        s = self._build_step(self.cb_type.currentData())
        self.current_task.steps.append(s)
        self._refresh_table(len(self.current_task.steps) - 1)
        self.ctx.log("INFO", f"已添加步骤：{s.describe()}")

    def update_step(self) -> None:
        r = self._sel_row()
        if r < 0:
            self.ctx.log("WARN", "请先在表格里选中一行再点更新")
            return
        old = self.current_task.steps[r]
        ns = self._build_step(old.type if old.type in ("click", "wait", "key", "verify") else self.cb_type.currentData())
        ns.id = old.id
        if old.type == "verify":
            ns.timeout_s = old.timeout_s
        if old.type == "click":
            ns.search_radius = old.search_radius
        self.current_task.steps[r] = ns
        self._refresh_table(r)

    def move_step(self, d: int) -> None:
        r, nr = self._sel_row(), self._sel_row() + d
        if 0 <= r < len(self.current_task.steps) and 0 <= nr < len(self.current_task.steps):
            a = self.current_task.steps
            a[r], a[nr] = a[nr], a[r]
            self._refresh_table(nr)

    def del_step(self) -> None:
        r = self._sel_row()
        if 0 <= r < len(self.current_task.steps):
            del self.current_task.steps[r]
            self._refresh_table(min(r, len(self.current_task.steps) - 1))

    # ---------- 画布与录制 ----------
    def _mode_changed(self) -> None:
        self.canvas.set_mode(self.cb_mode.currentData())

    def _on_crosshair(self, x: float, y: float) -> None:
        if self.canvas.mode == "point":
            self.sp_x.blockSignals(True)
            self.sp_y.blockSignals(True)
            self.sp_x.setValue(int(round(x)))
            self.sp_y.setValue(int(round(y)))
            self.sp_x.blockSignals(False)
            self.sp_y.blockSignals(False)

    def add_crosshair_click(self) -> None:
        pos = self.canvas.crosshair or (self.sp_x.value(), self.sp_y.value())
        self.sp_x.setValue(int(round(pos[0])))
        self.sp_y.setValue(int(round(pos[1])))
        self.cb_type.setCurrentIndex(0)
        s = self._build_step("click")
        self.current_task.steps.append(s)
        self._refresh_table(len(self.current_task.steps) - 1)
        self.ctx.log("INFO", f"已添加点击 ({s.x}, {s.y})")

    def _on_rapid(self, x: float, y: float, dt: float) -> None:
        interval = 0.5 if dt < 0 else min(max(dt - 0.15, 0.1), 10.0)
        s = Step(type="click", x=int(round(x)), y=int(round(y)), interval=round(interval, 2))
        try:
            _, cr = self.ctx.capture_current()
            s.base_w, s.base_h = cr.width, cr.height
        except Exception:
            pass
        self.current_task.steps.append(s)
        self._refresh_table(len(self.current_task.steps) - 1)

    def _on_roi(self, x: int, y: int, w: int, h: int) -> None:
        frame = self.canvas.frame_bgr
        if frame is None:
            return
        name, ok = QInputDialog.getText(self, "保存参考模板", "模板名称：", text=time.strftime("img_%H%M%S"))
        if ok and name.strip():
            safe = "".join(c for c in name.strip() if c not in '\\/:*?"<>|')
            imwrite_unicode(TEMPLATE_DIR / f"{safe}.png", frame[y : y + h, x : x + w].copy())
            self.reload_templates()
            self.ctx.log("SUCCESS", f"已保存参考模板 {safe}.png")

    def refresh_preview(self) -> None:
        try:
            img, _ = self.ctx.capture_current()
            self.canvas.set_frame(img)
        except Exception as e:
            self.lbl_hint.setText(str(e))

    def _toggle_live(self, checked: bool) -> None:
        if checked:
            self.refresh_preview()
            self._live_timer.start()
        else:
            self._live_timer.stop()

    def _tick_live(self) -> None:
        if self.isVisible() and not self.ctx.is_running():
            self.refresh_preview()

    def _start_global_rec(self) -> None:
        try:
            hwnd = self.ctx.resolve_run_hwnd()
            if not hwnd:
                QMessageBox.information(self, "请先绑定窗口", "请先绑定《问剑长生》游戏窗口。")
                return
        except Exception as e:
            QMessageBox.warning(self, "窗口未绑定", str(e))
            return
        self.cb_live.setChecked(False)
        self.ctx.start_global_recording(self)
        self.b_grec.setEnabled(False)
        self.lbl_hint.setText("正在游戏内录制…请正常点击操作，按 F10 结束。")
        self.canvas.mode = "view"

    def on_global_recording_finished(self, steps: list[Step]) -> None:
        self.b_grec.setEnabled(True)
        self.canvas.mode = "point"
        self.cb_mode.setCurrentIndex(0)
        self.current_task.steps.extend(steps)
        self._refresh_table(len(self.current_task.steps) - 1 if self.current_task.steps else None)
        self.lbl_hint.setText(f"本次录制新增 {len(steps)} 步（在内存列表中，点「保存宏」写入文件）")
        self.ctx.log("SUCCESS", f"全局录制生成 {len(steps)} 步")

    def showEvent(self, event) -> None:
        self.reload_library()
        self.reload_templates()
        if self.canvas.frame_bgr is None and self.ctx.bound_hwnd:
            self.refresh_preview()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        if self.cb_live.isChecked():
            self.cb_live.setChecked(False)
        super().hideEvent(event)
